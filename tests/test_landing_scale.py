# coding=utf-8
"""A Maya scene landed at a scale of its own (*Apply Unit Scale* off keeps its numbers, a centimeter
one Blender unit) is that scene, larger or smaller: its lights light it as they did, and what holds
its objects holds them. All of it stands as it does in a scene whose unit is that small, which
``test_scene_unit_trip.py`` holds to Maya.

Run: blender -b --factory-startup --python blendertk/tests/test_landing_scale.py
"""

import gzip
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


#: A card lit from above and seen from higher up; two objects a constraint each holds off a control that moves.
SCENE = """//Maya ASCII 2025 scene
requires maya "2025";
requires "mtoa" "5.4";
currentUnit -l centimeter -a degree -t film;
createNode transform -n "card";
createNode mesh -n "cardShape" -p "card";
    setAttr -s 4 ".vt[0:3]" -100 0 100 100 0 100 100 0 -100 -100 0 -100;
    setAttr -s 4 ".ed[0:3]" 0 1 0 1 2 0 2 3 0 3 0 0;
    setAttr -s 1 ".fc[0]" -type "polyFaces" f 4 0 1 2 3;
createNode transform -n "lamp";
    setAttr ".t" -type "double3" 0 150 0;
    setAttr ".r" -type "double3" -90 0 0;
    setAttr ".s" -type "double3" 30 30 30;
%s
createNode transform -n "eye";
    setAttr ".t" -type "double3" 0 300 0;
    setAttr ".r" -type "double3" -90 0 0;
createNode camera -n "eyeShape" -p "eye";
    setAttr -k off ".v";
    setAttr ".rnd" yes;
    setAttr ".fcp" 10000;
createNode transform -n "ctrl";
createNode transform -n "held";
createNode parentConstraint -n "held_by" -p "held";
    setAttr ".tg[0].tot" -type "double3" 30 10 0;
createNode transform -n "at";
createNode pointConstraint -n "at_by" -p "at";
    setAttr ".o" -type "double3" 0 50 0;
createNode animCurveTL -n "ctrl_tx";
    setAttr -s 2 ".ktv[0:1]"  1 0 24 100;
createNode script -n "sceneConfigurationScriptNode";
    setAttr ".b" -type "string" "playbackOptions -min 1 -max 24 -ast 1 -aet 24 ";
connectAttr "ctrl_tx.o" "ctrl.tx";
connectAttr "ctrl.t" "held_by.tg[0].tt";
connectAttr "ctrl.r" "held_by.tg[0].tr";
connectAttr "ctrl.pm" "held_by.tg[0].tpm";
connectAttr "held_by.ct" "held.t";
connectAttr "held_by.cr" "held.r";
connectAttr "ctrl.t" "at_by.tg[0].tt";
connectAttr "ctrl.pm" "at_by.tg[0].tpm";
connectAttr "at_by.ct" "at.t";
select -ne :time1;
    setAttr ".o" 1;
"""
LAMP = 'createNode {} -n "lampShape" -p "lamp";\n    setAttr -k off ".v";\n    setAttr ".intensity" {};'
#: What lights the card: one of each way a level is worked out. The last one's plays.
LAMPS = {
    "a point light": LAMP.format("pointLight", 20) + '\n    setAttr ".de" 2;',
    "an area light": LAMP.format("aiAreaLight", 200) + '\n    setAttr ".normalize" yes;',
    "one as strong as it is large": LAMP.format("aiAreaLight", 2) + '\n    setAttr ".normalize" no;',
    "one that plays": LAMP.format("aiAreaLight", 200)
    + '\ncreateNode animCurveTU -n "lamp_in";\n    setAttr -s 2 ".ktv[0:1]"  1 200 24 800;\nconnectAttr "lamp_in.o" "lampShape.intensity";',
}

tmp = tempfile.mkdtemp(prefix="btk_landing_scale_")
try:
    import bpy
    import numpy as np

    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport

    def written(name, text):
        path = os.path.join(tmp, f"{name}.ma")
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        return path

    def land(path, scale=1.0, unit=1.0):
        """The scene of *path* in a new one whose unit is *unit* meters, landed at *scale*."""
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.context.scene.unit_settings.scale_length = unit
        MayaSceneImport(log_level="ERROR").import_payload(path, scale=scale)

    def picture():
        """How bright what the camera sees is, on the frames 1 and 24."""
        scene, seen = bpy.context.scene, []
        scene.render.engine, scene.cycles.samples, scene.cycles.use_denoising = "CYCLES", 8, False
        scene.render.resolution_x = scene.render.resolution_y = 8
        scene.view_settings.view_transform = "Raw"
        scene.render.image_settings.file_format = "OPEN_EXR"
        scene.render.filepath = os.path.join(tmp, "seen.exr")
        for frame in (1, 24):
            scene.frame_set(frame)
            bpy.ops.render.render(write_still=True)
            image = bpy.data.images.load(scene.render.filepath)
            seen.append(float(np.array(image.pixels[:]).reshape(-1, 4)[:, :3].mean()))
            bpy.data.images.remove(image)
        return seen

    def stands(scale):
        """Where the two that are held stand on those frames, at a scale of 1, and what holds each."""
        out = {}
        for frame in (1, 24):
            bpy.context.scene.frame_set(frame)
            graph = bpy.context.evaluated_depsgraph_get()
            for name in ("held", "at"):
                out[name, frame] = [round(v / scale, 4) + 0.0 for v in bpy.data.objects[name].evaluated_get(graph).matrix_world.translation]
        return out, [con.type for name in ("held", "at") for con in bpy.data.objects[name].constraints]

    def numbers(held, said, out, seen):
        """Every number *held*, a part of a data-block told as *said*, is set to, into *out*."""
        for prop in held.bl_rna.properties:
            if prop.identifier in ("rna_type", "original", "id_data", "session_uid", "unit_settings"):
                continue
            value, at = getattr(held, prop.identifier, None), f"{said}.{prop.identifier}"
            if prop.type in ("BOOLEAN", "INT", "FLOAT"):
                out[at] = np.array(value, "f8").ravel()
            elif prop.type == "POINTER" and value is not None and not isinstance(value, bpy.types.ID):
                part(value, at, out, seen)
            elif prop.type == "COLLECTION" and not isinstance(prop.fixed_type, bpy.types.ID):
                for i, one in enumerate(value or ()):
                    if one is not None and not isinstance(one, bpy.types.ID):
                        part(one, f"{at}[{i}]", out, seen)

    def part(held, said, out, seen):
        if held.as_pointer() not in seen:  # an owner a part points back at
            numbers(held, said, out, {*seen, held.as_pointer()})

    def whole():
        """``{what: its numbers}`` of every data-block a landing makes."""
        out = {}
        for held in bpy.data.user_map():
            if isinstance(held, (bpy.types.Object, bpy.types.Light, bpy.types.Camera, bpy.types.Action, bpy.types.Curve, bpy.types.Mesh, bpy.types.Armature, bpy.types.NodeTree, bpy.types.Key)):
                said = f"{type(held).__name__} {held.name}"
                numbers(held, said, out, {held.as_pointer()})
                for name, value in held.items():
                    if isinstance(value, (int, float)):
                        out[f"{said}[{name!r}]"] = np.array([value], "f8")
        return out

    def apart(one, other):
        """What the two do not hold alike."""
        far = sorted(set(one) ^ set(other))
        for at in set(one) & set(other):
            a, b = one[at], other[at]
            if a.shape != b.shape or not np.allclose(a, b, rtol=1e-4, atol=1e-5):
                far.append(f"{at}: {a[:3]} {b[:3]}")
        return far

    # ---- what a picture shows and where a constraint stands
    # Bugs, fixed 2026-12-28: the lights came at the size and power of a scene that is not scaled,
    # which left a larger one dark (a hundredfold, 10,000 times), and each rig came baked, held
    # against where Maya has it at the size it no longer was.
    for name, lamp in LAMPS.items():
        path = written(name.replace(" ", "_"), SCENE % lamp)
        land(path)
        lit, (at, held) = picture(), stands(1.0)
        check(f"{name}: it lights the card", min(lit) > 0.0 and held == ["CHILD_OF", "COPY_LOCATION"], (lit, held))
        if "plays" in name:
            check(f"{name}: brighter as it does", lit[1] > 3.0 * lit[0], lit)
        for scale in (100.0, 0.01):
            land(path, scale)
            check(f"{name}: at a scale of {scale:g} the picture is the same", np.allclose(picture(), lit, rtol=1e-2), (picture(), lit))
            check(f"{name}: at a scale of {scale:g} each is held where it was", stands(scale) == (at, held), (stands(scale), at, held))
    # A bake lands it still, and builds its lights after.
    path = written("still", SCENE % LAMPS["an area light"])
    seen = []
    for scale in (1.0, 100.0):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        engine = MayaSceneImport(log_level="ERROR")
        still = engine.land_still(path, scale=scale)
        engine.build_lights(still["manifest"], still["objects"], still["nodes"], scale=scale)
        bpy.context.scene.camera = bpy.data.objects["eye"]
        seen.append(picture())
    check("a bake's landing is lit the same at any scale", np.allclose(*seen, rtol=1e-2) and min(seen[0]) > 0.0, seen)

    # ---- everything else, by the scene it is the same as
    fixtures = ("ma_limb_stretched", "ma_paths_over", "ma_hung_splines", "ma_driven_numbers", "ma_curve_points", "ma_clusters")
    folder = os.path.join(ROOT, "pythontk", "tests", "fixtures")
    for name in fixtures:
        source = os.path.join(folder, f"{name}.ma.gz")
        if not os.path.isfile(source):
            check(f"{name} is there", False)
            continue
        path = written(name, gzip.open(source, "rt", encoding="utf-8").read())
        land(path, unit=0.01)
        small = whole()
        land(path, scale=100.0)
        far = apart(small, whole())
        check(f"{name}: at a scale of 100 all is as in a scene whose unit is a centimeter", not far and len(small) > 100, (len(far), len(small), far[:12]))
except Exception:
    lines.append("FAIL the suite ran -- " + traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\n".join(lines))
bad = [line for line in lines if line.startswith("FAIL")]
print(f"===RESULT: {'FAIL' if bad else 'PASS'}=== ({len(lines) - len(bad)}/{len(lines)})")
sys.stdout.flush()
os._exit(1 if bad else 0)
