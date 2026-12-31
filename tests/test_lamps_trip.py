# coding=utf-8
"""A light is a node as any other, there and back, twice: it shows and hides as its shape, its node and
what holds it do, whatever frame the file opens at; it is as large as its node, whose scale plays; and
what it is set to that no renderer reads is kept.

The scene is one Maya wrote, held to what Maya gave each number
(``pythontk/tests/fixtures/ma_lamps.ma.gz`` and ``.json.gz``).

Run: blender -b --factory-startup --python blendertk/tests/test_lamps_trip.py
"""

import gzip
import json
import logging
import os
import shutil
import sys
import tempfile
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
for _repo in ("pythontk", "uitk", "blendertk"):
    sys.path.insert(0, os.path.join(ROOT, _repo))

#: The area lights whose size and whose node's are two things: the object is as large as the node along
#: its Z, evenly, and the plate is the rest; and what each is keyed on, its object and its data (one that
#: starts at no size is no light there: its object keeps it).
PLATED = ("deep", "grows", "wide")
GROWN = [("scale", 0, 2), ("scale", 1, 2), ("scale", 2, 2)]
PLAYS = {"deep": [[], []], "grows": [[], [("size", 0, 2)]], "pops": [GROWN[:2], []], "wide": [GROWN, []], "apart": [GROWN[::2], []], "bound": [[], []]}

lines = []


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}" + (f" -- {detail}" if detail != "" and not cond else ""))


tmp = tempfile.mkdtemp(prefix="btk_lamps_")
try:
    import bpy
    import numpy as np
    import pythontk as ptk

    import blendertk as btk
    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport

    fixture = os.path.join(ROOT, "pythontk", "tests", "fixtures", "ma_lamps")
    path = os.path.join(tmp, "lamps.ma")
    with gzip.open(fixture + ".ma.gz", "rb") as packed, open(path, "wb") as plain:
        shutil.copyfileobj(packed, plain)
    with gzip.open(fixture + ".json.gz", "rt", encoding="utf-8") as held:
        truth = json.load(held)
    lamps = list(truth["shown"]["1"])

    def axes(matrix):
        return [float(np.linalg.norm(np.reshape(matrix, (4, 4))[axis][:3])) for axis in range(3)]

    def filed(file):
        """``(what a file shows, stands and holds otherwise than Maya did, each thing fed by other than it was)``."""
        values, off = ptk.MaEval(ptk.MaText.load(file)), {}
        text, fed = values.scene, {}
        for frame, said in truth["frames"].items():
            values.go(float(frame))
            for name, want in said.items():
                node = text.find(name.split(".")[0])[0]
                attr = name.split(".")[1] if "." in name else ""
                got = values.world(node) if not attr else values.get(node, attr)
                if name == "squashed":  # which no light of the other app is: it stands where it did
                    got, want = got[12:15], want[12:15]
                far = 9e9 if got is None else float(np.abs(np.subtract(np.ravel(got).astype("f8"), np.ravel(want))).max())
                if far > 1e-3:
                    off[frame, name] = got if attr else far
            for name in lamps:
                at, on = text.find(f"{name}Shape")[0], True
                while at is not None:
                    on, at = on and bool(values.get(at, "visibility")), text.nodes[at.parents[0]] if at.parents else None
                if on != truth["shown"][frame][name]:
                    off[frame, name, "shown"] = on
        for plug, count in truth["keys"].items():
            node, attr = plug.split(".")
            source = text.find(node)[0].sources.get(attr)
            curve = text.nodes[source[0]] if source else None
            if curve is None or not curve.is_time_curve or len(values.key_curve(curve, 24.0).keys) != count:
                fed[plug] = curve and (curve.type, len(values.key_curve(curve, 24.0).keys) if curve.is_time_curve else 0)
        for plug in ("shapeDrivenShape.visibility", "nodeDriven.visibility", "heldDriven.visibility", "both.visibility", "ledShape.intensity"):
            node, attr = plug.split(".")
            source = text.find(node)[0].sources.get(attr)
            if source is None or text.nodes[source[0]].is_time_curve:
                fed[plug] = source and text.nodes[source[0]].type
        return off, fed

    check("the file is read as Maya plays it", filed(path) == ({}, {}), filed(path))
    # No other app keys what a light's level is a measure of: it stays as it is where the file opens, and the log names it.
    still, opens = "bareShape.aiNormalize", truth["frames"]["1"]
    for said in truth["frames"].values():
        said.update({plug: opens[plug] for plug in opens if plug.startswith("bareShape.")})
    del truth["keys"][still]
    told = []

    class Heard(logging.Handler):
        def emit(self, record):
            told.append(record.getMessage())

    ptk.MaReading.logger.addHandler(Heard())
    file = path
    for trip in ("once", "twice"):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(file, rig_mode="rig", use_cache=False)
        off, sized, plates = {}, {}, {}
        for frame, said in truth["frames"].items():
            bpy.context.scene.frame_set(int(frame))
            graph = bpy.context.evaluated_depsgraph_get()
            for name in lamps:
                obj = bpy.data.objects[name]
                if (obj.hide_render, obj.hide_viewport) != (not truth["shown"][frame][name],) * 2:
                    off[frame, name] = obj.hide_viewport, obj.hide_render
                if obj.hide_viewport or name == "squashed":
                    continue
                seen, want = obj.evaluated_get(graph), axes(said[name])
                scale = [axis.length * 100.0 for axis in seen.matrix_world.to_3x3().col]
                if not np.allclose(scale, [want[2]] * 3 if name in PLATED else want, atol=1e-3):
                    sized[frame, name] = scale, want
                if obj.data.type == "AREA":
                    plate = [scale[0] * seen.data.size, scale[1] * (seen.data.size if seen.data.shape == "SQUARE" else seen.data.size_y)]
                    if not np.allclose(plate, [2.0 * want[0], 2.0 * want[1]], atol=1e-3):
                        plates[frame, name] = plate, want
        named = [line for line in told if "aiNormalize" in line]
        check(f"{trip}: what Blender cannot play is named", len(named) == (trip == "once") and all("bare" in line for line in named), named)
        told.clear()
        check(f"{trip}: a light shows and hides where Maya shows and hides it", not off, off)
        check(f"{trip}: its object is as large as its node, each way, or as along the Z where the plate says the rest", not sized, sized)
        plays = {}
        for name in PLAYS:
            obj = bpy.data.objects[name]
            plays[name] = [sorted((curve.data_path, curve.array_index, len(curve.keyframe_points)) for curve in btk.AnimUtils.get_fcurves(held) if curve.data_path.startswith(("size", "scale"))) for held in (obj, obj.data)]
        check(f"{trip}: a size alone is keyed as a person keys one, and one that goes with its node's on that", plays == PLAYS, plays)
        check(f"{trip}: an area's plate is as large as Maya's as its node's scale plays", not plates, plates)
        cone = [axis.length * 100.0 for axis in bpy.data.objects["squashed"].matrix_world.to_3x3().col]
        check(f"{trip}: a spot no cone of which is squashed there is even here", np.ptp(cone) < 1e-3, cone)
        for home in (1, 12):
            bpy.context.scene.frame_set(home)
            file = os.path.join(tmp, f"{trip}_{home}.ma")
            MayaBridge().write_transfer(file, params={"RIG_MODE": "rig"})
            off, fed = filed(file)
            check(f"{trip}: sent from frame {home}, it shows, stands and holds what it did", not off, off)
            check(f"{trip}: sent from frame {home}, by the keys and the drivers it had", not fed, fed)

    # ---- hidden in renders alone, which no light of Maya's has a switch for: it lights none there
    bpy.data.objects["cone"].hide_render = True
    file = os.path.join(tmp, "unrendered.ma")
    MayaBridge().write_transfer(file, params={"RIG_MODE": "rig"})
    values = ptk.MaEval(ptk.MaText.load(file))
    node, shape = (values.scene.find(name)[0] for name in ("cone", "coneShape"))
    check("one hidden in renders alone is, by its shape, hidden there", (bool(values.get(node, "visibility")), bool(values.get(shape, "visibility"))) == (True, False))
    bpy.ops.wm.read_factory_settings(use_empty=True)
    MayaSceneImport().import_scene(file, rig_mode="rig", use_cache=False)
    cone = bpy.data.objects["cone"]
    check("and hidden in renders alone again", (cone.hide_viewport, cone.hide_render) == (False, True), (cone.hide_viewport, cone.hide_render))
    cone.hide_render = False
    MayaBridge().write_transfer(file, params={"RIG_MODE": "rig"})
    values = ptk.MaEval(ptk.MaText.load(file))
    check("shown again here, it is shown there", bool(values.get(values.scene.find("coneShape")[0], "visibility")))
except Exception as e:  # noqa: BLE001 - the suite reports it
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

ok = all(line.startswith("OK") for line in lines)
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
