# coding=utf-8
"""What a rig moves of a map, a light and a camera, there and back: where the map lies (slid,
turned, under a turn), its tint, a number its shader holds in another unit, a light's level and
cone, a camera's lens. Each plays live and nothing is baked; what a person keyed keeps its keys.

Two scenes: one Maya wrote, held to what Maya gave each number
(``pythontk/tests/fixtures/ma_driven_maps.ma.gz`` and ``.json.gz``), and one made here as a
person would, with orders Maya's own placement has no number for.

Run: blender -b --factory-startup --python blendertk/tests/test_driven_maps_trip.py
"""

import gzip
import json
import math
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


tmp = tempfile.mkdtemp(prefix="btk_driven_maps_")
try:
    import bpy
    import pythontk as ptk

    from blendertk.anim_utils._anim_utils import AnimUtils
    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
    from blendertk.mat_utils._mat_utils import MatUtils
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport

    UVS = ((0.0, 0.0), (0.9, 0.0), (0.3, 0.8))
    FRAMES = (1, 6, 12, 18, 24)

    def lies(node, u, v):
        """Where of its image *node* reads the surface's *u*, *v*, worked out from the numbers of
        the nodes before it: a Mapping scales, turns and moves; a Vector Rotate turns about its
        center."""
        socket = node.inputs.get("Vector")
        if socket is None or not socket.is_linked:
            return u, v
        by = socket.links[0].from_node
        u, v = lies(by, u, v)
        held = {s.name: s.default_value for s in by.inputs if s.enabled}
        if by.type == "MAPPING":
            (x, y, _z), angle, (w, h, _d) = held["Location"], held["Rotation"][2], held["Scale"]
            u, v, about = u * w, v * h, (0.0, 0.0)
        elif by.type == "VECTOR_ROTATE":
            (x, y, _z), angle = held["Center"], held["Angle"]
            u, v = u - x, v - y
        else:
            return u, v
        cos, sin = math.cos(angle), math.sin(angle)
        return u * cos - v * sin + x, u * sin + v * cos + y

    def play(say):
        """``{frame: what *say* gives of the scene as it is drawn there}``."""
        found = {}
        for frame in FRAMES:
            bpy.context.scene.frame_set(frame)
            found[frame] = say(bpy.context.evaluated_depsgraph_get())
        return found

    def image_of(tree, name=None):
        return tree.nodes[name] if name else next(n for n in tree.nodes if n.type == "TEX_IMAGE")

    def off(one, two, near):
        """Each number two readings of a scene hold apart by more than *near*."""
        flat = lambda held: [v for part in held for v in flat(part)] if isinstance(held, (list, tuple)) else [held]  # noqa: E731
        return {(f, k): (one[f][k], two[f].get(k)) for f in one for k in one[f] if any(not abs(a - b) <= near for a, b in zip(flat(one[f][k]), flat(two[f][k])))}

    def moved():
        """``(what drivers set, {what keys set: how many})`` of each material's tree, light and
        camera: ``(its name, the data path, the index)``."""
        blocks = {**{m.name: m.node_tree for m in bpy.data.materials if m.node_tree}, **{b.name: b for held in (bpy.data.lights, bpy.data.cameras) for b in held}}
        driven = {(name, fc.data_path, fc.array_index) for name, block in blocks.items() if block.animation_data for fc in block.animation_data.drivers}
        keyed = {(name, fc.data_path, fc.array_index): len(fc.keyframe_points) for name, block in blocks.items() for fc in AnimUtils.get_fcurves(block)}
        return driven, keyed

    def rig(file):
        """What each record of a file's rig sets of a map, a shader, a light and a camera and how,
        and the keys each curve in time holds."""
        reading, told = ptk.MaReading(file), {}
        for record in reading.graph()["records"]:
            if any(word in str(record["target"]) for word in (".uv.", ".tint.", ".value", ".stated.")):
                params = {key: round(value, 5) if isinstance(value, float) else value for key, value in record["params"].items()}
                told[record["target"]] = record["op"], sorted(source["plug"] for source in record["sources"]), params
        text = ptk.MaText.load(file)
        scene = ptk.MaTextScene(text)
        return told, {node.name: len(scene.keys(node)) for node in text.nodes.values() if node.type.startswith("animCurveT")}

    # ------------------------------------------------------------------ a scene Maya wrote
    fixture = os.path.join(ROOT, "pythontk", "tests", "fixtures", "ma_driven_maps")
    path = os.path.join(tmp, "driven_maps.ma")
    with gzip.open(fixture + ".ma.gz", "rb") as packed, open(path, "wb") as plain:
        shutil.copyfileobj(packed, plain)
    with gzip.open(fixture + ".json.gz", "rt", encoding="utf-8") as held:
        truth = {int(frame): said for frame, said in json.load(held)["frames"].items()}
    #: Where Blender holds each light's and camera's number, and what that is times here.
    HELD = {
        "sunShape.intensity": ("sun", "energy", 1.0), "spotShape.coneAngle": ("spot", "spot_size", math.radians(1.0)),
        "camShape.focalLength": ("cam1", "lens", 1.0), "camShape.fStop": ("cam1", "dof.aperture_fstop", 1.0),
        "camShape.nearClipPlane": ("cam1", "clip_start", 0.01), "camShape.horizontalFilmAperture": ("cam1", "sensor_width", 25.4),
    }  # fmt: skip

    def stands(graph):
        """What the landed scene gives each number the fixture states, in Maya's unit."""
        trees = {m.name: m.evaluated_get(graph).node_tree for m in bpy.data.materials if m.node_tree}
        by_image = {node.name: node for tree in trees.values() for node in tree.nodes if node.type == "TEX_IMAGE"}
        said = {f"{name}_p": [lies(by_image[f"{name}_f"], u, v) for u, v in UVS] for name in (p[:-2] for p in truth[1]["uv"])}
        for name in ("tinted", "glows"):
            over = by_image[f"{name}_f"].outputs["Color"].links[0].to_node
            said.update({f"{name}_f.{word}{c}": over.inputs[at].default_value[i] for at, word in ((1, "colorGain"), (2, "colorOffset")) for i, c in enumerate("RGB")})
        said["fades_f.alphaGain"] = by_image["fades_f"].outputs["Alpha"].links[0].to_node.inputs[1].default_value
        shaders = {name: next(n for n in tree.nodes if n.type == "BSDF_PRINCIPLED") for name, tree in trees.items()}
        said["shiny.specular"] = shaders["shiny"].inputs["Specular IOR Level"].default_value * 2.0
        said["weighed.base"] = [shaders["weighed"].inputs["Base Color"].default_value[i] / part for i, part in enumerate((0.8, 0.4, 0.2))]
        for plug, (name, at, times) in HELD.items():
            said[plug] = bpy.data.objects[name].evaluated_get(graph).data.path_resolve(at) / times
        level = bpy.data.objects["spot"].evaluated_get(graph).data.energy
        said["spotShape.intensity"] = level / LEVEL if LEVEL else level
        return said

    want = {frame: {**said["uv"], **{plug: [v] * 3 if plug == "weighed.base" else v for plug, v in said["numbers"].items()}} for frame, said in truth.items()}
    sent = rig(path)
    check("the file's rig sets nineteen numbers past its tree", len(sent[0]) == 19, sorted(sent[0]))
    check("and the log names none of them", not any(f"{name}." in said for said in ptk.MaReading(path).unread() for name in ("reel_f", "fades_f", "shiny")), ptk.MaReading(path).unread())
    for trip in ("once", "twice"):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(path, rig_mode="rig", use_cache=False)
        LEVEL = None
        LEVEL = play(stands)[1]["spotShape.intensity"] / want[1]["spotShape.intensity"]  # a watt is another unit: its level at one frame says it
        apart = off(want, play(stands), 1e-4)
        check(f"{trip}: every number plays as in Maya", not apart, apart)
        driven, keyed = moved()
        check(f"{trip}: what the rig moves is driven", len(driven) == 22, sorted(driven))
        check(f"{trip}: and only what a person keyed is keyed, by its own two keys", {name for name, _path, _i in keyed} == {"turned", "glows"} and set(keyed.values()) == {2} and not driven & set(keyed), keyed)
        turned = image_of(bpy.data.materials["turned"].node_tree).inputs["Vector"].links[0].from_node
        slid = image_of(bpy.data.materials["slid"].node_tree).inputs["Vector"].links[0].from_node
        check(f"{trip}: a map that turns has a Vector Rotate, one that slides its Mapping alone", (turned.type, slid.type) == ("VECTOR_ROTATE", "MAPPING"))
        shared = bpy.data.materials["shared1"].node_tree
        check(f"{trip}: two images one placement lays share one Mapping", [n.type for n in shared.nodes].count("MAPPING") == 1)
        path = os.path.join(tmp, f"{trip}.ma")
        MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
        back = rig(path)
        # The Principled BSDF has no base weight: it comes home as the color it makes.
        weighed = {target: record for target, record in back[0].items() if target.startswith("/weighed.")}
        check(f"{trip}: a base weight comes home as three live numbers", sorted(weighed) == [f"/weighed.base_color.value.{axis}" for axis in "xyz"], weighed)
        rest = [{target: record for target, record in held.items() if not target.startswith("/weighed.")} for held in (sent[0], back[0])]
        check(f"{trip}: every other record returns as it was sent", rest[0] == rest[1], {t: (rest[0].get(t), rest[1].get(t)) for t in {*rest[0], *rest[1]} if rest[0].get(t) != rest[1].get(t)})
        check(f"{trip}: and no curve, and no key, more", back[1] == sent[1], (back[1], sent[1]))

    # ------------------------------------------------------------------ a scene made here
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, 24
    ctl = bpy.data.objects.new("ctl", None)
    scene.collection.objects.link(ctl)
    for name, last in (("slide", 1.5), ("turn", math.pi / 2.0), ("red", 0.75)):
        for frame, value in ((1, 0.0), (24, last)):
            ctl[name] = value
            ctl.keyframe_insert(f'["{name}"]', frame=frame)

    def drive(owner, at, index, prop, expression="v"):
        fc = owner.driver_add(at, index) if index is not None else owner.driver_add(at)
        var = fc.driver.variables.new()
        var.name = "v"
        var.targets[0].id, var.targets[0].data_path = ctl, f'["{prop}"]'
        fc.driver.expression = expression

    def mapped(name, location=(0.1, 0.2, 0.0), turn=0.0, scale=(1.0, 1.0, 1.0), about=None):
        """A material whose base color map a Mapping lays, and a Vector Rotate *about* a point."""
        mat = bpy.data.materials.new(name)
        MatUtils.get_node_tree(mat, create=True)
        tree = mat.node_tree
        image, mapping = tree.nodes.new("ShaderNodeTexImage"), tree.nodes.new("ShaderNodeMapping")
        image.image = bpy.data.images.get("belt") or bpy.data.images.new("belt", 4, 4)
        image.image.filepath = "C:/textures/belt.png"
        for socket, value in (("Location", location), ("Rotation", (0.0, 0.0, turn)), ("Scale", scale)):
            mapping.inputs[socket].default_value = value
        tree.links.new(tree.nodes.new("ShaderNodeTexCoord").outputs["UV"], mapping.inputs["Vector"])
        tree.links.new(image.outputs["Color"], next(n for n in tree.nodes if n.type == "BSDF_PRINCIPLED").inputs["Base Color"])
        laid, rotate = mapping, None
        if about:
            laid = rotate = tree.nodes.new("ShaderNodeVectorRotate")
            rotate.rotation_type = "Z_AXIS"
            rotate.inputs["Center"].default_value = (*about, 0.0)
            tree.links.new(mapping.outputs["Vector"], rotate.inputs["Vector"])
        tree.links.new(laid.outputs["Vector"], image.inputs["Vector"])
        mesh = bpy.data.meshes.new(f"{name}_mesh")
        mesh.from_pydata([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], [], [(0, 1, 2, 3)])
        mesh.uv_layers.new(name="UVMap")
        mesh.materials.append(mat)
        scene.collection.objects.link(bpy.data.objects.new(f"{name}_geo", mesh))
        return tree, image, mapping, rotate

    _tree, _image, by, _rotate = mapped("turns", scale=(2.0, 3.0, 1.0))  # about the corner, and then moved
    drive(by.inputs["Rotation"], "default_value", 2, "turn")
    _tree, _image, by, _rotate = mapped("both")
    drive(by.inputs["Location"], "default_value", 0, "slide")
    drive(by.inputs["Rotation"], "default_value", 2, "turn")
    _tree, _image, by, _rotate = mapped("slants", turn=math.radians(30.0))
    drive(by.inputs["Location"], "default_value", 0, "slide")
    _tree, _image, by, _rotate = mapped("square", turn=math.radians(90.0), scale=(2.0, 3.0, 1.0))
    drive(by.inputs["Location"], "default_value", 1, "slide")
    _tree, _image, _by, rotate = mapped("swings", about=(0.25, 0.75))
    drive(rotate.inputs["Angle"], "default_value", None, "turn")
    _tree, _image, by, _rotate = mapped("keyed")
    for frame, angle in ((1, 0.0), (24, math.radians(120.0))):
        by.inputs["Rotation"].default_value[2] = angle
        by.inputs["Rotation"].keyframe_insert("default_value", index=2, frame=frame)
    tree, image, _by, _rotate = mapped("tinted")
    mix = tree.nodes.new("ShaderNodeMix")
    mix.data_type, mix.blend_type = "RGBA", "MULTIPLY"
    held = {socket.identifier: socket for socket in mix.inputs}
    held["Factor_Float"].default_value, held["B_Color"].default_value = 1.0, (1.0, 1.0, 1.0, 1.0)  # even now, and its red alone driven
    tree.links.new(image.outputs["Color"], held["A_Color"])
    tree.links.new(next(s for s in mix.outputs if s.identifier == "Result_Color"), next(n for n in tree.nodes if n.type == "BSDF_PRINCIPLED").inputs["Base Color"])
    drive(held["B_Color"], "default_value", 0, "red", "1 - v")
    sun = bpy.data.lights.new("sun", "SUN")
    cam = bpy.data.cameras.new("cam")
    for data in (sun, cam):
        scene.collection.objects.link(bpy.data.objects.new(data.name, data))
    drive(sun, "energy", None, "slide", "v + 1")
    drive(cam, "lens", None, "red", "v * 40 + 35")
    MADE = ("turns", "both", "slants", "square", "swings", "keyed", "tinted")

    def made(graph):
        """Where each map of the scene made here lies, its tint, its sun and its camera."""
        trees = {name: bpy.data.materials[name].evaluated_get(graph).node_tree for name in MADE}
        said = {name: [lies(image_of(tree), u, v) for u, v in UVS] for name, tree in trees.items()}
        over = image_of(trees["tinted"]).outputs["Color"].links[0].to_node
        said["tint"] = list(next(s for s in over.inputs if s.identifier in ("B_Color", "Vector_001") and s.enabled).default_value)[:3]
        return {**said, "sun": bpy.data.lights["sun"].evaluated_get(graph).energy, "cam": bpy.data.cameras["cam"].evaluated_get(graph).lens}

    first, before = play(made), None
    for trip in ("home", "home again"):
        path = os.path.join(tmp, f"{trip.replace(' ', '_')}.ma")
        MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
        told = rig(path)
        check(f"{trip}: each number a driver sets is a record of what it reads", len(told[0]) == 9 and all(len(record[1]) == 1 for record in told[0].values()), told[0])
        check(f"{trip}: the turn a person keyed keeps its two keys, and nothing else is keyed", [n for name, n in told[1].items() if not name.startswith("ctl")] == [2], told[1])
        check(f"{trip}: the file holds what the last held", before in (None, told), told)
        before = told
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(path, rig_mode="rig", use_cache=False)
        apart = off(first, play(made), 1e-4)
        check(f"{trip}: every map lies as it did, and every number plays", not apart, apart)
        check(f"{trip}: nothing driven is keyed", len(moved()[0]) == 9 and not moved()[0] & set(moved()[1]), moved())
except Exception as e:  # noqa: BLE001 - the suite reports it
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

ok = all(line.startswith("OK") for line in lines)
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
