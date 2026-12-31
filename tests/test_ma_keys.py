"""blendertk keyed-values test (``_replays.py``): every common value a scene keys (a lens, a
light, a material, a shape key, a custom property) is keyed in the ``.ma`` it is written as and
comes back with its own keys, twice over, no frame of it baked.

Run: blender --background --factory-startup --python blendertk/tests/test_ma_keys.py

Added: 2026-12-21.
"""

import logging
import os
import shutil
import sys
import tempfile
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
MONO = os.path.dirname(REPO)
for p in (REPO, os.path.join(MONO, "pythontk")):
    if p not in sys.path:
        sys.path.insert(0, p)

import bpy  # noqa: E402
import pythontk as ptk  # noqa: E402 -- after the sibling paths above

from blendertk.anim_utils._anim_utils import AnimUtils  # noqa: E402
from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge  # noqa: E402
from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport  # noqa: E402
from blendertk.mat_utils._mat_utils import MatUtils  # noqa: E402

lines = []
tmp = tempfile.mkdtemp(prefix="btk_ma_keys_")
FIRST, LAST = 1, 20
HELD = ("objects", "meshes", "cameras", "lights", "shape_keys", "materials", "node_groups")
LIT = ("type", "shape", "normalize", "energy", "exposure", "size", "size_y", "angle", "shadow_soft_size", "use_temperature", "temperature")


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail and not cond else ''}")


def add(name, data):
    obj = bpy.data.objects.new(name, data)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def key(block, path, *values):
    """Key *path* of *block* from the first of two *values* to the second, a curve between."""
    for frame, value in zip((FIRST, LAST), values):
        if path[0] == "[":
            block[path[2:-2]] = value
        else:
            setattr(block, path, value)
        block.keyframe_insert(path, frame=frame)


def played():
    """``{curve: (keys, how the first moves on, its value at three frames)}`` of all that plays."""
    rows = {}
    for coll in HELD:
        for block in getattr(bpy.data, coll):
            for owner in filter(None, (block, getattr(block, "node_tree", None))):
                for curve in AnimUtils.get_fcurves(owner):
                    keys = curve.keyframe_points
                    said = tuple(round(curve.evaluate(frame), 3) for frame in (1, 7, 15))
                    rows[f"{coll}:{block.name}:{curve.data_path}[{curve.array_index}]"] = (len(keys), keys[0].interpolation, said)
    return rows


def lit():
    def said(value):
        return round(value, 4) if isinstance(value, float) else value

    return {
        light.name: ([said(getattr(light, name, None)) for name in LIT if name != "size_y" or getattr(light, "shape", "") == "ELLIPSE"], {name: said(value) for name, value in light.items()})
        for light in bpy.data.lights
    }


def scene():
    """One of each value a person keys, by two keys."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    here = bpy.context.scene
    here.frame_start, here.frame_end = FIRST, LAST
    bpy.ops.mesh.primitive_cube_add(size=1)
    cube = bpy.context.object
    cube.name = "cube"
    cube.shape_key_add(name="Basis")
    up = cube.shape_key_add(name="up")
    up.data[0].co.z += 1
    key(up, "value", 0.0, 1.0)
    key(cube, '["mine"]', 0.0, 2.0)
    # A property a rigger keys, its tangents set by hand: by a name Maya respells, one part of
    # a vector, and on a bone. Its curve came back smooth, whatever its handles said (fixed
    # 2026-12-21).
    arm = add("arm", bpy.data.armatures.new("arm"))
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="EDIT")
    arm.data.edit_bones.new("hand").tail = (0, 1, 0)
    bpy.ops.object.mode_set(mode="OBJECT")
    # One of a row of two, and of four: Maya keys no part of an array, so they stayed behind.
    rows = {"tint": [0.25, 0.0, 0.75], "pair": [0.25, 0.0], "quad": [0.25, 0.0, 0.75, 1.0]}
    cube["unkeyed"] = [0.5, 1.5]
    for holder, name, at in ((cube, "foot roll", -1), (cube, "tint", 1), (cube, "pair", 1), (cube, "quad", 1), (arm.pose.bones["hand"], "curl", -1)):
        holder[name] = 0.0 if at < 0 else rows[name]
        for frame, value in ((FIRST, 0.0), (LAST, 3.0)):
            holder[name] = value if at < 0 else [rows[name][0], value, *rows[name][2:]]
            holder.keyframe_insert(f'["{name}"]', index=at, frame=frame)
    for owner in (cube, arm):
        for curve in AnimUtils.get_fcurves(owner):
            if curve.data_path.endswith(('["foot roll"]', '["tint"]', '["pair"]', '["quad"]', '["curl"]')):
                first, last = curve.keyframe_points
                first.handle_right_type = last.handle_left_type = "FREE"
                first.handle_right, last.handle_left = (9, 2.5), (12, 0.5)
    key(cube, "hide_viewport", False, True)
    key(cube, "hide_render", False, True)
    paint = bpy.data.materials.new("paint")
    MatUtils.get_node_tree(paint, create=True)
    cube.data.materials.append(paint)
    shader = paint.node_tree.nodes["Principled BSDF"]
    for name, *values in (
        ("Base Color", (1, 0, 0, 1), (0, 0, 1, 1)),
        ("Roughness", 0.1, 0.9),
        ("Metallic", 0.0, 1.0),
        ("Alpha", 1.0, 0.2),
        ("Emission Strength", 0.0, 3.0),
    ):
        key(shader.inputs[name], "default_value", *values)
    # A map that slides over the surface, and one that grows on it as well (2026-12-22: each
    # stood still).
    for name, moves in (("belt", ("Location",)), ("ripple", ("Location", "Scale"))):
        worn = bpy.data.materials.new(name)
        MatUtils.get_node_tree(worn, create=True)
        plate = add(f"{name}_plate", cube.data.copy())
        plate.data.materials.clear()
        plate.data.materials.append(worn)
        tree = worn.node_tree
        uvs, placer, image = (tree.nodes.new(f"ShaderNode{kind}") for kind in ("TexCoord", "Mapping", "TexImage"))
        path = os.path.join(tmp, f"{name}_BaseColor.png")
        if not os.path.exists(path):
            pixels = bpy.data.images.new(name, 4, 4)
            pixels.filepath_raw, pixels.file_format = path, "PNG"
            pixels.save()
        image.image = bpy.data.images.load(path)
        tree.links.new(uvs.outputs["UV"], placer.inputs["Vector"])
        tree.links.new(placer.outputs["Vector"], image.inputs["Vector"])
        tree.links.new(image.outputs["Color"], tree.nodes["Principled BSDF"].inputs["Base Color"])
        for move in moves:
            key(placer.inputs[move], "default_value", (0.0, 0.0, 0.0) if move == "Location" else (1.0, 1.0, 1.0), (2.0, 0.5, 0.0) if move == "Location" else (3.0, 2.0, 1.0))
    lens = add("cam", bpy.data.cameras.new("cam")).data
    lens.dof.use_dof = True
    key(lens.dof, "focus_distance", 2.0, 5.0)
    key(lens.dof, "aperture_fstop", 2.0, 8.0)
    for name, *values in (("lens", 35.0, 80.0), ("clip_end", 100.0, 500.0), ("shift_x", 0.0, 0.2), ("sensor_width", 36.0, 24.0)):
        key(lens, name, *values)
    lamps = {}
    for name, kind in (("point", "POINT"), ("spot", "SPOT"), ("plate", "AREA"), ("disk", "AREA"), ("oval", "AREA"), ("sun", "SUN"), ("flat", "SUN"), ("bare", "POINT"), ("arnolds", "AREA"), ("warm", "POINT")):
        lamps[name] = add(name, bpy.data.lights.new(name, kind)).data
        key(lamps[name], "energy", 10.0, 50.0)
        key(lamps[name], "color", (1, 1, 1), (1, 0, 0))
    for name in ("plate", "disk", "oval"):
        key(lamps[name], "size", 0.5, 2.0)
    for name in ("point", "spot"):
        key(lamps[name], "shadow_soft_size", 0.1, 0.6)
    key(lamps["spot"], "spot_size", 0.5, 1.2)
    key(lamps["spot"], "spot_blend", 0.1, 0.8)
    lamps["disk"].shape = lamps["arnolds"].shape = "DISK"
    lamps["oval"].shape = "ELLIPSE"
    lamps["arnolds"][ptk.MaLightTable.NODE_TYPE] = "aiAreaLight"
    key(lamps["arnolds"], "exposure", 0.0, 2.0)
    # Its size beside its object's, which plays: each its own (Bug, fixed 2026-12-30: the size was left out).
    swells = add("swells", bpy.data.lights.new("swells", "AREA"))
    swells.data.size = 0.5
    key(swells, "scale", (1, 1, 1), (2, 2, 2))
    lamps["flat"].normalize = lamps["bare"].normalize = False
    lamps["flat"].angle, lamps["bare"].shadow_soft_size = 0.5, 0.0
    lamps["warm"].use_temperature, lamps["warm"].temperature = True, 3000.0
    lamps["warm"].color = (0.2, 0.5, 1.0)
    for data in (cube.data, lens, lamps["point"]):
        key(data, '["mine"]', 0.5, 2.5)
    here.frame_set(FIRST)


def trip(path):
    MayaBridge().write_transfer(path)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    MayaSceneImport(log_level="ERROR").import_scene(path, rig_mode="rig", use_cache=False)


try:
    logging.disable(logging.WARNING)
    scene()
    keyed, lights = played(), lit()
    rows = {name: list(bpy.data.objects["cube"][name]) for name in ("tint", "pair", "quad", "unkeyed")}
    check("the scene keys all it means to", len(keyed) > 60, len(keyed))
    for count, trips in enumerate(("once", "twice")):
        path = os.path.join(tmp, f"{trips}.ma")
        trip(path)
        now = played()
        for name in sorted(set(keyed) | set(now)):
            check(f"{trips}: {name}", keyed.get(name) == now.get(name), (keyed.get(name), now.get(name)))
        now = {name: list(bpy.data.objects["cube"].get(name) or ()) for name in rows}
        check(f"{trips}: each row of numbers is one property", all(len(now[name]) == len(rows[name]) and all(abs(a - b) < 1e-5 for a, b in zip(now[name], rows[name])) for name in rows), (rows, now))
        now = lit()
        for name in sorted(set(lights) | set(now)):
            check(f"{trips}: the light {name}", lights.get(name) == now.get(name), (lights.get(name), now.get(name)))
        said = ptk.MaReading(path)
        check(f"{trips}: the lights are the file's alone", len(said.lights()) == len(lights) and not said.said.carries(ptk.HandoffManifest.LIGHTS))
        values = ptk.MaEval(said.text)
        curves = {node.name: len(values.run(node, "keyTimeValue", 2)) // 2 for node in said.text.nodes.values() if node.type.startswith("animCurveT")}
        check(f"{trips}: no frame is baked", curves and max(curves.values()) == 2, {name: count for name, count in curves.items() if count != 2})

    # An area light whose object's size plays beside its own: Maya has one place for the two, and the log names it.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.scene.frame_start, bpy.context.scene.frame_end = FIRST, LAST
    both = add("both", bpy.data.lights.new("both", "AREA"))
    key(both, "scale", (1, 1, 1), (2, 2, 2))
    key(both.data, "size", 0.5, 2.0)
    bpy.context.scene.frame_set(FIRST)
    bridge, told = MayaBridge(), []
    bridge.logger.warning = lambda text, *_more: told.append(str(text))
    bridge.write_transfer(path)
    check("a size of its own that Maya has no place for is named", ["both" in line and "stay behind" in line for line in told] == [True], told)
    values = ptk.MaEval(ptk.MaText.load(path))
    ends = [(values.go(frame), round(values.three(values.scene.find("both")[0], "scale")[0], 4))[1] for frame in (FIRST, LAST)]
    check("and stands as it is where the file opens", ends == [25.0, 50.0], ends)

except Exception as e:
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())
finally:
    logging.disable(logging.NOTSET)
    shutil.rmtree(tmp, ignore_errors=True)

ok = all(line.startswith("OK") for line in lines)
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
