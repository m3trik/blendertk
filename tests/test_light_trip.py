# coding=utf-8
"""A light there and back, twice: each setting only Maya has of it, what a person gave it with what is
said of that, its keys and what drives it ride by name, as a mesh's or a camera's do.

The scene is one Maya wrote, held to what Maya gave each number
(``pythontk/tests/fixtures/ma_lit.ma.gz`` and ``.json.gz``).

Run: blender -b --factory-startup --python blendertk/tests/test_light_trip.py
"""

import gzip
import json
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


tmp = tempfile.mkdtemp(prefix="btk_lit_")
try:
    import bpy
    import pythontk as ptk

    from blendertk.anim_utils._anim_utils import AnimUtils
    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport
    from blendertk.node_utils.properties import Properties

    fixture = os.path.join(ROOT, "pythontk", "tests", "fixtures", "ma_lit")
    path = os.path.join(tmp, "lit.ma")
    with gzip.open(fixture + ".ma.gz", "rb") as packed, open(path, "wb") as plain:
        shutil.copyfileobj(packed, plain)
    with gzip.open(fixture + ".json.gz", "rt", encoding="utf-8") as held:
        truth = {int(frame): said for frame, said in json.load(held).items()}

    def played(file):
        """``{(frame, plug): (what the file gives, Maya's)}`` of each number the file gives otherwise."""
        values, off = ptk.MaEval(ptk.MaText.load(file)), {}
        for frame, said in truth.items():
            values.go(float(frame))
            for plug, want in said.items():
                name, attr = plug.split(".")
                node = values.scene.find(name)[0]
                attr = values.scene.long(node, attr) or attr
                got = values.get(node, attr)
                if got is None or abs(float(got) / values.unit(node, attr) - want) > 1e-4:
                    off[frame, plug] = got, want
        return off

    def rig(file):
        """``{what each record sets: what it reads}``, and the keys in time, of a file."""
        records = {r["target"]: sorted(s["plug"] for s in r["sources"]) for r in ptk.MaReading(file).graph()["records"] if r["shape"] == "channel"}
        curves = [node for node in ptk.MaText.load(file).nodes.values() if node.type.startswith("animCurveT")]
        return records, sorted(sorted(f"{file_node.name}.{into}" for file_node, into in _fed(file, node)) for node in curves)

    def _fed(file, curve):
        scene = ptk.MaText.load(file)
        return [(scene.nodes[uid], into) for uid, into in scene.nodes[curve.id].outs.get("output", ())]

    check("the file is read as Maya plays it", not played(path), played(path))
    sent = rig(path)
    for trip in ("once", "twice"):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(path, rig_mode="rig", use_cache=False)
        data = {name: bpy.data.objects[name].data for name in ("spot", "bulb", "sun", "panel", "keyed", "wired", "worked", "gate", "blink")}
        check(f"{trip}: each is a light", {name: getattr(held, "type", None) for name, held in data.items()} == dict.fromkeys(data, "SPOT") | dict.fromkeys(("bulb", "gate", "blink"), "POINT") | {"sun": "SUN", "panel": "AREA"})
        spot = data["spot"]
        check(f"{trip}: its settings ride", (spot.get("barnDoors"), spot.get("leftBarnDoor"), spot.get("dropoff"), [round(v, 6) for v in spot.get("shadowColor", ())]) == (True, 10.0, 3.0, [0.2, 0.0, 0.4]), dict(spot))
        check(f"{trip}: what its statement says rides by no name", not {name for held in data.values() for name in held.keys()} & {"color", "intensity", "coneAngle", "aiExposure", "aiNormalize", "emitSpecular_"}, {name: list(held.keys()) for name, held in data.items()})
        about = Properties.about(spot, "gain") if "gain" in spot.keys() else {}
        check(f"{trip}: what a person gave it keeps its limits, its default and its description", {word: about.get(word) for word in ("min", "max", "default", "description")} == {"min": 0.0, "max": 5.0, "default": 2.0, "description": "How strong it is"}, about)
        check(f"{trip}: and its choices", "mood" in spot.keys() and [tuple(item) for item in Properties.about(spot, "mood").get("items", ())] == [(0, "calm"), (4, "warm"), (9, "cold")])
        check(f"{trip}: a share switched off lights with none", (data["bulb"].diffuse_factor, data["bulb"].specular_factor, data["sun"].specular_factor) == (0.0, 1.0, 0.0))
        driven = {(name, fc.data_path) for name, held in data.items() for fc in (held.animation_data.drivers if held.animation_data else ())}
        keyed = {(name, fc.data_path) for name, held in data.items() for fc in AnimUtils.get_fcurves(held)}
        check(f"{trip}: what a control drives is driven", driven == {("wired", '["dropoff"]'), ("worked", '["fogIntensity"]'), ("worked", '["lift"]'), ("gate", "diffuse_factor")}, driven)
        check(f"{trip}: and only what is keyed in Maya is keyed", keyed == {("bulb", '["beat"]'), ("keyed", '["dropoff"]'), ("blink", '["visibility"]')}, keyed)
        off = {}
        for frame, said in truth.items():
            bpy.context.scene.frame_set(frame)
            graph = bpy.context.evaluated_depsgraph_get()
            now = {plug: bpy.data.objects[plug.split("Shape")[0]].evaluated_get(graph).data for plug in ("keyedShape.dropoff", "wiredShape.dropoff", "workedShape.fogIntensity", "workedShape.lift", "bulbShape.beat")}
            got = {plug: held.get(plug.split(".")[1]) for plug, held in now.items()}
            got["gate"] = bpy.data.objects["gate"].evaluated_get(graph).data.diffuse_factor
            got["blink"] = not bpy.data.objects["blink"].evaluated_get(graph).hide_viewport
            got["box"] = bpy.data.objects["box"].evaluated_get(graph).matrix_world.translation.z * 100.0
            want = {**{plug: said[plug] for plug in now}, "gate": said["gateShape.emitDiffuse"] * 0.5, "blink": said["blinkShape.visibility"], "box": said["box.ty"]}
            off.update({(frame, name): (got[name], want[name]) for name in want if got[name] is None or abs(float(got[name]) - want[name]) > 1e-3})
        check(f"{trip}: each number plays as in Maya", not off, off)
        path = os.path.join(tmp, f"{trip}.ma")
        MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
        gone = played(path)
        # Which of the two takes the light away is one number in Blender: it is driven at the share.
        gone = {at: values for at, values in gone.items() if not at[1].startswith("gateShape.")}
        check(f"{trip}: every number comes home", not gone, gone)
        check(f"{trip}: the same records return, and no key more", rig(path) == sent, (rig(path), sent))
        read = ptk.MaEval(ptk.MaText.load(path))
        extra = {name: sorted(read.scene.find(f"{name}Shape")[0].added) for name in ("spot", "bulb", "sun", "panel")}
        check(f"{trip}: none is given an attribute it had not", not {name for held in extra.values() for name in held if not name.startswith("ai")} - {"gain", "mood", "note", "gain_description", "beat"}, extra)

    # A person who gives the light its share back in Blender has it in Maya too.
    bpy.data.objects["bulb"].data.diffuse_factor = 0.75
    path = os.path.join(tmp, "raised.ma")
    MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
    read = ptk.MaEval(ptk.MaText.load(path))
    bulb = read.scene.find("bulbShape")[0]
    check("a share given back in Blender lights in Maya", (bool(read.get(bulb, "emitDiffuse")), round(read.get(bulb, "aiDiffuse"), 6)) == (True, 0.75), (read.get(bulb, "emitDiffuse"), read.get(bulb, "aiDiffuse")))

    # Bug, fixed 2026-12-30: an area light with limits on its size came home a fiftieth of it, and
    # less each time: Blender's stands at a size of 1, and the limits its node has held that.
    # Bug, fixed 2026-12-30: one as wide as it is long at the last frame alone stayed a square of its width at the others.
    # "holds" has something under it.
    lamps = {"still": None, "grows": 6, "evens": 3, "holds": 6}
    path, limits = os.path.join(tmp, "sized.ma"), '''\tsetAttr ".mnsl" -type "double3" 0.5 0.5 -1;\n\tsetAttr ".mxsl" -type "double3" 4 4 1;\n''' + "".join(f"\tsetAttr \".{end}\" yes;\n" for end in ("msxe", "xsxe", "msye", "xsye"))
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write('//Maya ASCII 2025 scene\nrequires maya "2025";\ncurrentUnit -l centimeter -a degree -t film;\n')
        for name, most in lamps.items():
            fh.write(f'createNode transform -n "{name}";\n\tsetAttr ".s" -type "double3" 2 3 1;\n{limits}createNode areaLight -n "{name}Shape" -p "{name}";\n')
            if most:
                fh.write(f'createNode animCurveTU -n "{name}Wide";\n\tsetAttr ".tan" 2;\n\tsetAttr -s 2 ".ktv[0:1]"  1 1 11 {most};\nconnectAttr "{name}Wide.o" "{name}.sx";\n')
        fh.write('createNode transform -n "under" -p "holds";\n')

    def sizes(file):
        """``{a light: ([its size as Maya has it at three frames], its limits)}``."""
        values, out = ptk.MaEval(ptk.MaText.load(file)), {}
        for name in lamps:
            node, seen = values.scene.find(name)[0], []
            for frame in (1.0, 6.0, 11.0):
                values.go(frame)
                seen.append([round(sum(v * v for v in row) ** 0.5, 4) for row in (values.world(node)[0:3], values.world(node)[4:7])])
            out[name] = seen, {channel: tuple(None if end is None else round(end, 4) for end in ends) for channel, ends in values.limits(node).items()}
        return out

    want = sizes(path)
    check("limits hold a light's size", want["grows"][0] == [[1.0, 3.0], [3.5, 3.0], [4.0, 3.0]], want)
    for trip in ("once", "twice"):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(path, rig_mode="rig", use_cache=False)
        plates = []
        for frame in (1, 6, 11):
            bpy.context.scene.frame_set(frame)
            graph = bpy.context.evaluated_depsgraph_get()
            for name in lamps:
                seen = bpy.data.objects[name].evaluated_get(graph)
                scale = seen.matrix_world.to_scale()
                plates.append([round(seen.data.size * scale.x * 50.0, 4), round(seen.data.size_y * scale.y * 50.0, 4)])
        check(f"{trip}: a light of a limited size is as large as Maya's", plates == [want[name][0][at] for at in range(3) for name in lamps], plates)
        path = os.path.join(tmp, f"sized_{trip}.ma")
        MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
        home = sizes(path)
        check(f"{trip}: and comes home so, within its limits", home == want, (home, want))

    # Bug, fixed 2026-12-30: a limit set in Blender on the scale of an area light's object held the light's size in Maya, unsaid.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.collection.objects.link(bpy.data.objects.new("plate", bpy.data.lights.new("plate", "AREA")))
    plate = bpy.data.objects["plate"]
    plate.data.size, held = 6.0, plate.constraints.new("LIMIT_SCALE")
    held.use_max_x, held.max_x, held.owner_space = True, 2.0, "LOCAL"
    path = os.path.join(tmp, "plate.ma")
    MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
    values = ptk.MaEval(ptk.MaText.load(path))
    node = values.scene.find("plate")[0]
    check("a limit of a light's object in Blender leaves its size in Maya", (round(values.three(node, "scale")[0], 4), values.limits(node)) == (300.0, {}), (values.three(node, "scale"), values.limits(node)))
except Exception as e:  # noqa: BLE001 - the suite reports it
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

ok = all(line.startswith("OK") for line in lines)
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
