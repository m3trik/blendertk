"""The timeline's markers there and back: each is a Time Slider bookmark in Maya, and each of
Maya's bookmarks a marker here.

A marker holds a name, a frame and a camera; a bookmark a name, a range, a color and a rank.
What one app has no place for rides beside it, and comes back.

Run: blender --background --factory-startup --python blendertk/tests/test_marker_trip.py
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


MADE = b"""//Maya ASCII 2025ff04 scene
requires maya "2025ff04";
requires -nodeType "timeSliderBookmark" "timeSliderBookmark" "Version 1.0, unsupported - cut 202409190718";
currentUnit -l centimeter -a degree -t film;
createNode transform -n "box";
createNode timeSliderBookmark -n "walk";
\tsetAttr ".nm" -type "string" "Walk A";
\tsetAttr ".c" -type "float3" 1 0.5 0 ;
\tsetAttr ".tst" 5;
\tsetAttr ".tsp" 13;
\tsetAttr ".prty" 2;
createNode timeSliderBookmark -n "again";
\tsetAttr ".nm" -type "string" "Walk A";
\tsetAttr ".c" -type "float3" 0 0.5 1 ;
\tsetAttr ".tst" 20;
\tsetAttr ".tsp" 24;
createNode timeSliderBookmark -n "hit";
\tsetAttr ".nm" -type "string" "hit";
\tsetAttr ".tst" 9;
\tsetAttr ".tsp" 9;
"""

tmp = tempfile.mkdtemp(prefix="btk_marker_trip_")
try:
    import bpy
    import pythontk as ptk

    from blendertk.env_utils.ma_file._markers import Markers
    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport

    def bookmarks(path):
        text = ptk.MaText.load(path)
        return [{**row, "camera": getattr(row["camera"], "name", None)} for row in ptk.MaBookmarks.read(text, ptk.MaEval(text))]

    def markers():
        return sorted((m.frame, m.name, getattr(m.camera, "name", None)) for m in bpy.context.scene.timeline_markers)

    def bring(path):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(path)

    # ---- made in Maya ---------------------------------------------------------------------------
    source = os.path.join(tmp, "made.ma")
    with open(source, "wb") as out:
        out.write(MADE)
    was = bookmarks(source)
    for lap in (1, 2):
        bring(source)
        check(f"lap {lap}: each bookmark is a marker where it starts", markers() == [(5, "Walk A", None), (9, "hit", None), (20, "Walk A", None)], markers())
        check(f"lap {lap}: only what a marker cannot hold rides on the scene", len(bpy.context.scene.get(Markers.PROP) or ()) == 2, bpy.context.scene.get(Markers.PROP))
        source = os.path.join(tmp, f"home{lap}.ma")
        MayaBridge().write_transfer(source, params={"RIG_MODE": "rig"})
        check(f"lap {lap}: home as they were", bookmarks(source) == was, bookmarks(source))
    MayaSceneImport().import_scene(source)
    check("brought in again, none is there twice", len(markers()) == 3, markers())

    bring(source)
    held = {(m.frame, m.name): m for m in bpy.context.scene.timeline_markers}
    held[5, "Walk A"].frame = 7  # moved
    held[20, "Walk A"].name = "Run"  # renamed
    bpy.context.scene.timeline_markers.remove(held[9, "hit"])
    source = os.path.join(tmp, "edited.ma")
    MayaBridge().write_transfer(source, params={"RIG_MODE": "rig"})
    edited = [{**was[0], "start": 7.0, "stop": 15.0}, {**was[2], "name": "Run"}]
    check("one moved takes its stop along, one renamed keeps its range, one removed is gone", bookmarks(source) == edited, bookmarks(source))

    # ---- made in Blender ------------------------------------------------------------------------
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    for name in ("wide", "close up"):
        scene.collection.objects.link(bpy.data.objects.new(name, bpy.data.cameras.new(name)))
    for name, frame, camera in (("start", 1, None), ("cut", 12, "close up"), ("back", 30, "wide")):
        scene.timeline_markers.new(name, frame=frame).camera = bpy.data.objects.get(camera or "")
    was = markers()
    for lap in (1, 2):
        path = os.path.join(tmp, f"away{lap}.ma")
        MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
        rows = [(row["name"], row["start"], row["stop"]) for row in bookmarks(path)]
        check(f"Blender's, lap {lap}: each marker is a bookmark of one frame", rows == [("start", 1.0, 1.0), ("cut", 12.0, 12.0), ("back", 30.0, 30.0)], rows)
        bring(path)
        check(f"Blender's, lap {lap}: home as they left, each with the camera it switches to", markers() == was, markers())
        check(f"Blender's, lap {lap}: and nothing beside them", Markers.PROP not in bpy.context.scene.keys(), list(bpy.context.scene.keys()))
    said = []
    bridge = MayaBridge()
    bridge.logger.warning = lambda line, *_args: said.append(str(line))
    bridge.write_transfer(os.path.join(tmp, "whole.ma"), params={"RIG_MODE": "rig"})
    check("that Maya switches no camera at one is said", sum("switches no camera" in line for line in said) == 1, said)
    MayaBridge().write_transfer(os.path.join(tmp, "part.ma"), [bpy.data.objects["wide"]], params={"RIG_MODE": "rig"})
    check("a part of the scene takes no markers", bookmarks(os.path.join(tmp, "part.ma")) == [], bookmarks(os.path.join(tmp, "part.ma")))
except Exception:
    lines.append("FAIL raised -- " + traceback.format_exc().replace("\n", " | "))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\n".join(lines))
failed = [line for line in lines if line.startswith("FAIL")]
print(f"===RESULT: {'FAIL' if failed or not lines else 'PASS'}===")
