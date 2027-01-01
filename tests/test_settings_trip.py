# !/usr/bin/python
# coding=utf-8
"""What a scene made in Blender is set to goes to Maya and back, twice, by name where Maya has
no word for it, and what cannot is said.

A case is a function here (:func:`case`): it makes a scene and gives what reads the settings it
is about, which hold the same after each lap. What it is told of the file (*maya*) and of the
log (*said*) is held beside. The scene playing the same is ``test_blender_scene_trip.py``'s.

Run: blender -b --factory-startup --python blendertk/tests/test_settings_trip.py [-- portrait ...]

Added: 2026-12-24
"""

import gzip
import logging
import math
import os
import re
import shutil
import sys
import tempfile
import traceback
import wave

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
for _repo in ("pythontk", "uitk", "blendertk"):
    sys.path.insert(0, os.path.join(ROOT, _repo))

lines, CASES = [], {}


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}" + (f" -- {detail}" if detail != "" and not cond else ""))


def case(maya=None, said=(), unsaid=(), **expected):
    """A case, by its function's name. *maya*: what reads the file (a ``ptk.MaText``) and what
    it gives on each lap; *said*, *unsaid*: what the log of the first lap has to hold, and what
    no lap's may; *expected*: what a setting is home as, where that is not what it was."""

    def wrap(make):
        CASES[make.__name__] = make, maya, said, unsaid, expected
        return make

    return wrap


def link(name, data=None, **settings):
    obj = bpy.data.objects.new(name, data)
    bpy.context.scene.collection.objects.link(obj)
    for setting, value in settings.items():
        setattr(obj, setting, value)
    return obj


def sheet(name, count=3, **settings):
    """A mesh of *count* by *count* faces, not flat."""
    mesh, row = bpy.data.meshes.new(name), count + 1
    points = [(x / count, y / count, 0.1 * ((x * 7 + y * 3) % 5)) for y in range(row) for x in range(row)]
    mesh.from_pydata(points, [], [(at, at + 1, at + row + 1, at + row) for y in range(count) for at in range(y * row, y * row + count)])
    return link(name, mesh, **settings)


def of(name):
    return bpy.data.objects[name]


def held(text, node, *plugs):
    """What the file says each of *plugs* of *node* is, its type's own where it says nothing."""
    values, found = ptk.MaEval(text), text.find(node)
    return tuple(values.get(found[0], plug) for plug in plugs) if found else None


def rounded(*numbers):
    return tuple(round(number, 4) for number in numbers)


# ---------------------------------------------------------------- the scene
def image():
    render = bpy.context.scene.render
    return (render.resolution_x, render.resolution_y, *rounded(render.pixel_aspect_x / render.pixel_aspect_y))


def of_maya(text):
    return rounded(*held(text, "defaultResolution", "width", "height", "deviceAspectRatio"))


def framed(width, height, across=1.0, up=1.0):
    """A camera in an image of that size: what reads it."""
    render = bpy.context.scene.render
    render.resolution_x, render.resolution_y, render.pixel_aspect_x, render.pixel_aspect_y = width, height, across, up
    link("eye", bpy.data.cameras.new("eye"))
    return lambda: {"image": image(), "fit": of("eye").data.sensor_fit}


@case(maya=(of_maya, (1080.0, 1920.0, 0.5625)))
def portrait():
    """Bug, fixed 2026-12-24: the size of the image stayed behind, so an upright shot was framed
    as a wide one."""
    return framed(1080, 1920)


@case(maya=(of_maya, (720.0, 576.0, 1.3333)))
def pixels_that_are_wide():
    return framed(720, 576, 16.0, 15.0)


@case(maya=(of_maya, (720.0, 480.0, 1.35)))
def pixels_that_are_tall():
    return framed(720, 480, 1.0, 1.1111111)


@case(maya=(lambda text: (of_maya(text)[:2], sorted(text.file_info)), ((960.0, 540.0), ["application", "product", "upAxis", "version"])))
def the_image_a_scene_starts_with():
    """The size an app starts with was chosen by nobody: each arrives as the other's, unsaid."""
    return framed(1920, 1080)


@case(maya=(of_maya, (960.0, 540.0, 1.7778)))
def the_image_maya_starts_with():
    """One a person chose that the other app would take for nobody's comes back all the same."""
    return framed(960, 540)


def keys_of(name):
    return {(curve.data_path, curve.array_index): [rounded(*point.co) for point in curve.keyframe_points] for curve in AnimUtils.get_fcurves([of(name)])}


@case(maya=(lambda text: (text.units["time"], rounded(*held(text, "time1", "outTime"))[0] / 375.0), ("16fps", 1.0)), said=("17",))
def a_rate_maya_has_none_of():
    """Bug, fixed 2026-12-24: 17 frames a second were stated as a unit Maya has not: it opened
    the file at 24, and so the keys apart from their frames' seconds, unsaid."""
    render = bpy.context.scene.render
    render.fps = 17
    odd, reads = link("odd"), link("reads")
    for frame, value in ((1, 0.0), (9, 1.0), (24, 0.25)):
        odd.location.x = value
        odd.keyframe_insert("location", index=0, frame=frame)
    driver = reads.driver_add("location", 2).driver
    driver.expression = "frame * 0.1"

    def look():
        bpy.context.scene.frame_set(12)
        at = of("odd").matrix_world.translation.x, of("reads").matrix_world.translation.z
        bpy.context.scene.frame_set(1)
        return {"rate": round(render_rate(), 4), "keys": keys_of("odd"), "at 12": tuple(round(value, 3) for value in at)}

    return look


def render_rate():
    render = bpy.context.scene.render
    return render.fps / render.fps_base


# ---------------------------------------------------------------- meshes many objects share
def smooth_by_angle(obj, angle=0.5):
    """What Shade Auto Smooth adds to *obj*."""
    group = bpy.data.node_groups.get("Smooth by Angle")
    if group is None:
        path = os.path.join(bpy.utils.system_resource("DATAFILES"), "assets", "nodes", "geometry_nodes_essentials.blend")
        if not os.path.isfile(path):
            path = os.path.join(bpy.utils.system_resource("DATAFILES"), "assets", "geometry_nodes", "smooth_by_angle.blend")
        with bpy.data.libraries.load(path, link=False) as (_held, into):
            into.node_groups = ["Smooth by Angle"]
        group = bpy.data.node_groups["Smooth by Angle"]
    modifier = obj.modifiers.new("Smooth by Angle", "NODES")
    modifier.node_group, modifier.use_pin_to_last = group, True
    smoothed_to(modifier, angle)
    obj.data.shade_smooth()


def smoothed_to(modifier, angle):
    from blendertk.node_utils._node_groups import NodeInputs

    NodeInputs(modifier)["Angle"] = angle
    modifier.id_data.update_tag()


def copies(obj, count=4):
    for at in range(1, count):
        copy = obj.copy()
        copy.name, copy.location = f"copy{at}", (1.5 * at, 0, 0)
        bpy.context.scene.collection.objects.link(copy)

    def look():
        objects = [held for held in bpy.context.scene.objects if held.type == "MESH"]
        graph = bpy.context.evaluated_depsgraph_get()
        shown = {tuple(round(value, 3) for normal in held.evaluated_get(graph).data.corner_normals for value in normal.vector) for held in objects}
        return {"objects": len(objects), "meshes": len({held.data for held in objects}), "shaded": sorted(shown)}

    return look


def meshes(text):
    return sum(node.type == "mesh" for node in text.nodes.values())


@case(maya=(meshes, 1))
def copies_of_one_mesh():
    return copies(sheet("prop"))


@case(maya=(meshes, 1))
def copies_with_sharp_edges():
    prop = sheet("prop")
    prop.data.shade_smooth()
    for at in (3, 8, 11):
        prop.data.edges[at].use_edge_sharp = True
    return copies(prop)


@case(maya=(meshes, 1))
def copies_smoothed_by_angle():
    """Bug, fixed 2026-12-24: Shade Auto Smooth on what many objects share made each a mesh of
    its own, ten times the file."""
    prop = sheet("prop")
    smooth_by_angle(prop)
    return copies(prop)


@case(maya=(meshes, 2), meshes=2)
def copies_smoothed_apart():
    """Two that are smoothed by two angles are two meshes."""
    prop = sheet("prop")
    smooth_by_angle(prop)
    look = copies(prop)
    for name in ("copy1", "copy3"):
        smoothed_to(of(name).modifiers[0], 3.0)
    return look


# ---------------------------------------------------------------- materials
def painted(name, **maps):
    """A mesh that wears a new material *name*, each of *maps* an image on its channel:
    ``{input of the shader: what the image passes}``."""
    material = bpy.data.materials.new(name)
    tree = MatUtils.get_node_tree(material, create=True)
    shader, nodes = tree.nodes["Principled BSDF"], {}
    sheet(f"wears {name}").data.materials.append(material)
    of(f"wears {name}").data.uv_layers.new(name="UVMap")
    for at, (called, passes) in enumerate(maps.items()):
        path = os.path.join(tmp, f"{name}_{called}.png")
        image = bpy.data.images.new(f"{name}_{called}", 4, 4)
        image.filepath_raw, image.file_format = path, "PNG"
        image.save()
        if passes:
            image.colorspace_settings.name = "Non-Color"
        node = nodes[called] = tree.nodes.new("ShaderNodeTexImage")
        node.image, source = image, node.outputs["Color"]
        if passes:
            between = nodes[passes] = tree.nodes.new(passes)
            tree.links.new(source, between.inputs["Height" if passes == "ShaderNodeBump" else "Color"])
            source = between.outputs["Normal"]
        tree.links.new(source, shader.inputs["Normal" if passes else called.replace("_", " ")])
    return material, nodes


def worn(name):
    """What the nodes behind the shader of *name* are set to, by their type; its own colors."""
    from blendertk.node_utils._node_utils import NodeUtils

    material, out = bpy.data.materials[name], {}
    for node in material.node_tree.nodes:
        if node.bl_idname in ("ShaderNodeTexImage", "ShaderNodeNormalMap", "ShaderNodeBump"):
            own = {prop.identifier for prop in node.bl_rna.properties if prop.type != "POINTER"} - set(bpy.types.ShaderNode.bl_rna.properties.keys())
            numbers = {held.name: round(held.default_value, 5) for held in node.inputs if held.type == "VALUE" and not held.is_linked and not held.hide_value}
            image = os.path.basename(node.image.filepath) if getattr(node, "image", None) else ""
            out[node.bl_idname, image] = {**{word: getattr(node, word) for word in sorted(own)}, **numbers}
    return {"nodes": out, "viewport": rounded(*material.diffuse_color), "properties": sorted(NodeUtils.given_properties(material.keys()))}


def seen_in_maya(text):
    """What Maya's own nodes say of the maps, in the order they are made."""
    values = ptk.MaEval(text)
    asked = {"file": ("filterType", "defaultColor"), "place2dTexture": ("wrapU", "wrapV", "mirrorU", "mirrorV"), "bump2d": ("bumpInterp", "bumpDepth")}
    plain = {"file": (3, (0.5, 0.5, 0.5)), "place2dTexture": (True, True, False, False), "bump2d": (1, 1.0)}
    held = [(node.type, tuple(round(value, 5) if isinstance(value, float) else value for value in (values.get(node, plug) for plug in asked[node.type]))) for node in text.nodes.values() if node.type in asked]
    return [(kind, value) for kind, value in held if value != plain[kind]]


@case(maya=(seen_in_maya, [("place2dTexture", (False, False, False, False)), ("file", (0, (0.0, 0.0, 0.0))), ("place2dTexture", (True, True, True, True))]), said=("projection", "Strength"), unsaid=("wrapU", "mirrorU", "cut off"))
def how_a_map_is_seen():
    """Bug, fixed 2026-12-24: an image's Closest and Clip, and the strength of a Normal Map,
    were lost, unsaid."""
    _material, nodes = painted("Told", Base_Color=None, Roughness=None, normal="ShaderNodeNormalMap")
    nodes["Base_Color"].interpolation, nodes["Base_Color"].extension = "Closest", "CLIP"
    nodes["Roughness"].extension, nodes["Roughness"].projection, nodes["Roughness"].projection_blend = "MIRROR", "BOX", 0.25
    nodes["ShaderNodeNormalMap"].inputs["Strength"].default_value = 0.6
    return lambda: worn("Told")


@case(maya=(seen_in_maya, [("bump2d", (0, 0.4))]), said=("Distance", "displacement: "))
def how_deep_a_bump_is():
    """Bug, fixed 2026-12-24: the strength of a Bump came home as 1; a Displacement was lost, unsaid."""
    material, nodes = painted("Deep", height="ShaderNodeBump")
    bump = nodes["ShaderNodeBump"]
    bump.inputs["Strength"].default_value, bump.inputs["Distance"].default_value, bump.invert = 0.4, 0.02, True
    lifted = material.node_tree.nodes.new("ShaderNodeDisplacement")
    material.node_tree.links.new(lifted.outputs[0], material.node_tree.nodes["Material Output"].inputs["Displacement"])
    return lambda: worn("Deep")


def laid_apart(name):
    """How each map of *name* is seen, how it lies, and how many nodes stand behind them all."""
    from blendertk.mat_utils.mat_manifest import MatManifest

    material = bpy.data.materials[name]
    maps, nodes = {stated["channel"]: stated for stated in MatManifest.reading(material)["maps"]}, MatManifest.map_nodes(material)
    shown = {channel: (held["image"].interpolation, held["image"].extension, held["image"].projection, maps[channel].get("uv")) for channel, held in nodes.items()}
    kinds = [node.bl_idname[len("ShaderNode") :] for node in material.node_tree.nodes]
    return {**shown, "nodes": {kind: kinds.count(kind) for kind in ("TexImage", "Mapping")}}


def placements(text):
    """``[how many place2dTexture and file nodes, what the maps of each material show]`` in Maya."""
    reads = ptk.MaMaterials(ptk.MaTextScene(text))
    seen = {node.name: reads.seen(node) for node in text.nodes.values() if node.type == "standardSurface" and not node.default}
    return [[len([node for node in text.nodes.values() if node.type == kind]) for kind in ("place2dTexture", "file")], seen]


def on_one_mapping(name, turns=False, **extensions):
    """A material *name* whose maps lie by one Mapping node, each past its edges as said; the
    Mapping keyed where it *turns*."""
    material, nodes = painted(name, **dict.fromkeys(extensions))
    tree = material.node_tree
    placed, surface = tree.nodes.new("ShaderNodeMapping"), tree.nodes.new("ShaderNodeTexCoord")
    placed.inputs["Scale"].default_value = (2.0, 1.0, 1.0)
    tree.links.new(surface.outputs["UV"], placed.inputs["Vector"])
    for called, extension in extensions.items():
        nodes[called].extension = extension
        tree.links.new(placed.outputs["Vector"], nodes[called].inputs["Vector"])
    for frame, along in ((1, 0.0), (24, 1.0)) if turns else ():
        placed.inputs["Location"].default_value[0] = along
        placed.inputs["Location"].keyframe_insert("default_value", index=0, frame=frame)
    return material


@case(maya=(placements, [[2, 2], {"Edged": {"roughness": {"beyond": "clip"}}}]), unsaid=("cut off", "left out"))
def one_map_of_a_mapping_clipped():
    """Bug, fixed 2026-12-24: of two images on one Mapping, one set to Clip had both clipped."""
    on_one_mapping("Edged", Base_Color="REPEAT", Roughness="CLIP")
    return lambda: laid_apart("Edged")


@case(maya=(placements, [[2, 2], {"Both": {"baseColor": {"beyond": "mirror"}, "roughness": {"beyond": "clip"}}}]))
def one_map_mirrored_and_one_clipped():
    """Bug, fixed 2026-12-24: of two images on one Mapping, one Mirror and one Clip, neither was."""
    on_one_mapping("Both", Base_Color="MIRROR", Roughness="CLIP")
    return lambda: laid_apart("Both")


@case(maya=(placements, [[1, 2], {"Alike": {"baseColor": {"beyond": "clip"}, "roughness": {"beyond": "clip"}}}]))
def maps_of_a_mapping_clipped_alike():
    on_one_mapping("Alike", Base_Color="CLIP", Roughness="CLIP")
    return lambda: laid_apart("Alike")


@case()
def maps_that_move_together_seen_apart():
    """One Mapping that plays moves each image it lays, however each is seen."""
    on_one_mapping("Moves", turns=True, Base_Color="REPEAT", Roughness="CLIP")

    def look():
        from blendertk.mat_utils.mat_manifest import MatManifest

        found = {}
        for frame in (1, 12, 24):
            bpy.context.scene.frame_set(frame)
            maps = MatManifest.reading(bpy.data.materials["Moves"])["maps"]
            found[frame] = {stated["channel"]: rounded(*(stated.get("uv") or {}).get("offset", (0.0, 0.0))) for stated in maps}
        bpy.context.scene.frame_set(1)
        return {**laid_apart("Moves"), "played": found}

    return look


def pictures(text):
    """``{material: [how many placements lay its maps or are worked out of one that does, what of
    each is keyed]}`` in Maya, by the names the file gives a placement's own numbers."""
    reads, found = ptk.MaMaterials(ptk.MaTextScene(text)), {}
    for shader in text.nodes.values():
        if shader.type != "standardSurface" or shader.default:
            continue
        placers = {node.id: node for image in reads.network(shader) if image.type == "file" for node in (reads._placer(image), reads._layer(image))}
        keyed = {plug for node in placers.values() for plug, (uid, _out) in node.sources.items() if text.nodes[uid].type.startswith("animCurveT")}
        found[shader.name] = [len(placers), sorted(keyed)]
    return found


STILL = {
    "Small": ((2.0, 0.5), 0.0, (-0.25, 0.1)),
    "Turned": ((3.0, 3.0), 30.0, (-1.0, -0.5)),
    "Flipped": ((-2.0, 2.0), 200.0, (0.5, 0.75)),
    "Upright": ((2.0, 0.5), 90.0, (0.5, -0.25)),
}


def lay(material, scale, turn, along):
    placed = next(node for node in material.node_tree.nodes if node.bl_idname == "ShaderNodeMapping")
    placed.inputs["Scale"].default_value, placed.inputs["Location"].default_value = (*scale, 1.0), (*along, 0.0)
    placed.inputs["Rotation"].default_value[2] = math.radians(turn)
    return placed


@case(maya=(pictures, {name: [1, []] for name in STILL}), unsaid=("cut off", "left out"))
def pictures_placed_on_the_uvs():
    """Bug, fixed 2026-12-24: a clipped image that its Mapping scales, turns or moves was cut in
    Maya where the UVs end, tiled inside them."""
    for name, lies in STILL.items():
        lay(on_one_mapping(name, Base_Color="CLIP"), *lies)
    return lambda: {name: laid_apart(name) for name in STILL}


@case(maya=(pictures, {"Sheared": [1, []]}), said=("baseColor: cut off", "file1: cut off"))
def a_picture_that_is_sheared():
    lay(on_one_mapping("Sheared", Base_Color="CLIP"), (2.0, 0.5), 30.0, (0.25, 0.0))
    return lambda: laid_apart("Sheared")


@case(maya=(placements, [[2, 2], {"Second": {"roughness": {"beyond": "clip"}}}]), unsaid=("cut off", "left out"))
def a_picture_on_another_uv_set():
    """The UV set a Mapping reads is that of each placement it is in Maya."""
    material = on_one_mapping("Second", Base_Color="REPEAT", Roughness="CLIP")
    of("wears Second").data.uv_layers.new(name="decals")
    placed = lay(material, (2.0, 2.0), 30.0, (-0.25, 0.5))
    named = material.node_tree.nodes.new("ShaderNodeUVMap")
    named.uv_map = "decals"
    material.node_tree.links.new(named.outputs["UV"], placed.inputs["Vector"])
    return lambda: laid_apart("Second")


MOVING = {"Slides": [1, ["translateFrameU"]], "Spins": [2, ["rotateUV"]], "Grows": [2, ["repeatU", "repeatV"]], "Beside": [2, []], "Driven": [1, []], "Led": [2, []]}


@case(maya=(pictures, MOVING), unsaid=("cut off", "left out", "sampled", "baked", "still"))
def pictures_that_move():
    """Bug, fixed 2026-12-24: said to be cut where the UVs end. What moves one stays as it was
    set: keys stay keys (one moved once it is turned, on the expression that says so), and what
    drives one drives it."""
    dial = link("dial")
    dial.location = (0.25, 0.0, 0.5)
    for frame, up in ((1, 0.5), (24, 2.5)):
        dial.location[2] = up
        dial.keyframe_insert("location", index=2, frame=frame)
    materials = {name: on_one_mapping(name, **({"Base_Color": "REPEAT", "Roughness": "CLIP"} if name == "Beside" else {"Base_Color": "CLIP"})) for name in MOVING}
    for name, word, index, keys in (
        ("Slides", "Location", 0, ((1, 0.0), (9, 0.75), (24, -1.0))),
        ("Spins", "Rotation", 2, ((1, 0.0), (24, 3.0))),
        ("Grows", "Scale", 0, ((1, 1.0), (24, 4.0))),
        ("Grows", "Scale", 1, ((1, 1.0), (24, 4.0))),
        ("Beside", "Location", 0, ((1, 0.0), (24, 1.0))),
    ):
        placed = lay(materials[name], (2.0, 2.0), 30.0, (-0.25, 0.5))
        for frame, value in keys:
            placed.inputs[word].default_value[index] = value
            placed.inputs[word].keyframe_insert("default_value", index=index, frame=frame)
    for name, word, index in (("Driven", "Location", 0), ("Led", "Scale", 0), ("Led", "Scale", 1)):
        curve = lay(materials[name], (2.0, 2.0), 30.0, (-0.25, 0.5)).inputs[word].driver_add("default_value", index)
        read = curve.driver.variables.new()
        read.name, read.type, read.targets[0].id = "up", "TRANSFORMS", dial
        read.targets[0].transform_type, read.targets[0].transform_space = "LOC_Z", "LOCAL_SPACE"
        curve.driver.expression = "up"

    def look():
        from blendertk.mat_utils.mat_manifest import MatManifest

        found, scene = {}, bpy.context.scene
        for name in MOVING:
            material = bpy.data.materials[name]
            tree, plays = material.node_tree, {}
            for frame in (1, 5, 13, 24):
                scene.frame_set(frame)
                bpy.context.view_layer.update()
                plays[frame] = [rounded(*(lies.get("scale") or (1, 1)), *(lies.get("offset") or (0, 0)), lies.get("rotation") or 0.0) for lies in [MatManifest.reading(material.evaluated_get(bpy.context.evaluated_depsgraph_get()))["maps"][0].get("uv") or {}]]
            curves = AnimUtils._slot_fcurves(tree.animation_data.action, tree.animation_data.action_slot) if tree.animation_data and tree.animation_data.action else ()
            moving = {(curve.array_index, tuple(rounded(*point.co) for point in curve.keyframe_points)) for curve in curves if len({round(point.co[1], 4) for point in curve.keyframe_points}) > 1}
            found[name] = {"plays": plays, "keys": moving, "driven": len(tree.animation_data.drivers) if tree.animation_data else 0}
        scene.frame_set(1)
        return found

    return look


@case(maya=(lambda text: placements(text)[0], [2, 2]))
def one_image_seen_two_ways():
    """Bug, fixed 2026-12-24: one file read by two Image Textures, one of them Closest, or
    projected from a Box, came home as one node that was so for both."""
    material, nodes = painted("Packed", Roughness=None, Metallic=None)
    tree = material.node_tree
    nodes["Metallic"].image = nodes["Roughness"].image
    for called, part in (("Roughness", "Green"), ("Metallic", "Blue")):
        nodes[called].image.colorspace_settings.name = "Non-Color"
        split = tree.nodes.new("ShaderNodeSeparateColor")
        tree.links.new(nodes[called].outputs["Color"], split.inputs["Color"])
        tree.links.new(split.outputs[part], tree.nodes["Principled BSDF"].inputs[called])
    nodes["Metallic"].interpolation, nodes["Roughness"].projection = "Closest", "BOX"
    return lambda: laid_apart("Packed")


@case(maya=(lambda text: placements(text)[0], [1, 1]), said=("projection",))
def one_image_of_two_maps():
    """What is said of an image two maps read is said of each: it is one node at home too."""
    material, nodes = painted("Read twice", Roughness=None)
    tree, image = material.node_tree, nodes["Roughness"]
    image.image.colorspace_settings.name = "Non-Color"
    split = tree.nodes.new("ShaderNodeSeparateColor")
    tree.links.new(image.outputs["Color"], split.inputs["Color"])
    for called, part in (("Roughness", "Green"), ("Metallic", "Blue")):
        tree.links.new(split.outputs[part], tree.nodes["Principled BSDF"].inputs[called])
    image.projection, image.extension = "BOX", "CLIP"
    return lambda: laid_apart("Read twice")


@case(maya=(lambda text: sorted(node.name for node in text.nodes.values() if "materialDiffuseColor" in node.added), ["Apart", "Unset"]))
def viewport_colors():
    """Bug, fixed 2026-12-24: a viewport color a person set to the material's own was lost. One
    that is its shader's says nothing: a landing draws each in its shader's color."""
    for name, own, shown in (("Same", (0.8, 0.2, 0.1, 1.0), (0.8, 0.2, 0.1, 1.0)), ("Apart", (0.8, 0.2, 0.1, 1.0), (0.0, 1.0, 0.0, 0.5)), ("Unset", (0.8, 0.2, 0.1, 1.0), None)):
        material, _nodes = painted(name)
        material.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = own
        if shown:
            material.diffuse_color = shown
    return lambda: {name: worn(name)["viewport"] for name in ("Same", "Apart", "Unset")}


# ---------------------------------------------------------------- shape keys
def keyed_sheet(*names, rest="Basis"):
    """A mesh of a shape key of each of *names*, each moving points of its own."""
    face = sheet("face")
    face.shape_key_add(name=rest, from_mix=False)
    for at, name in enumerate(names):
        key = face.shape_key_add(name=name, from_mix=False)
        for point in range(at, len(key.points), 3):
            key.points[point].co.z += 0.2 + 0.1 * at
    return face, face.data.shape_keys.key_blocks


def keys_look():
    face = of("face")
    held = face.data.shape_keys
    drawn = face.evaluated_get(bpy.context.evaluated_depsgraph_get()).data.vertices
    out = {"block": held.name, "drawn": [rounded(*point.co) for point in drawn]}
    for key in held.key_blocks:
        out[key.name] = {"range": rounded(key.slider_min, key.slider_max), "value": rounded(key.value)[0], "to": key.relative_key.name, "locked": key.lock_shape, "mute": key.mute, "points": [rounded(point.co.z)[0] for point in key.points]}
    return out


def aliases(text):
    blend = next(node for node in text.nodes.values() if node.type == "blendShape")
    return blend.name, sorted(word for word in ptk.MaEval(text).stored(blend, "attributeAliasList")[1] if not word.startswith("weight[") and not word.isdigit())


@case(maya=(aliases, ("face_shapes", ["Smile_L", "_1st_smile", "brow_up"])))
def names_of_shape_keys():
    """Bug, fixed 2026-12-24: a shape key's dots and spaces came home as ``_``."""
    _face, keys = keyed_sheet("Smile.L", "1st smile", "brow_up", rest="Rest")
    keys["Smile.L"].id_data.name = "face.shapes"
    keys["1st smile"].value, keys["brow_up"].value = 0.5, 1.0
    return keys_look


@case()
def settings_of_shape_keys():
    """Bug, fixed 2026-12-24: a key relative to another became one of the Basis, and each
    slider ran from 0 to 1."""
    _face, keys = keyed_sheet("wide.open", "corner", "tip")
    keys["corner"].relative_key, keys["tip"].relative_key = keys["wide.open"], keys["corner"]
    keys["wide.open"].slider_min, keys["wide.open"].slider_max, keys["wide.open"].value = -2.0, 3.0, 1.5
    keys["corner"].value, keys["tip"].lock_shape, keys["tip"].value = 0.75, True, 0.25
    return keys_look


@case(unsaid=("keyed", "baked"))
def names_of_driven_shape_keys():
    """Two names Maya spells alike, each driven by a number of its own: live, and theirs still."""
    face, keys = keyed_sheet("smile.L", "smile L", "tip.up")
    keys["tip.up"].relative_key = keys["smile L"]
    face["pull"] = 0.5
    for name, much in (("smile.L", "pull"), ("smile L", "pull * 0.5")):
        curve = keys[name].driver_add("value")
        read = curve.driver.variables.new()
        read.name, read.targets[0].id, read.targets[0].data_path = "pull", face, '["pull"]'
        curve.driver.expression = much

    def look():
        held = of("face").data.shape_keys
        plays = {curve.data_path: [target.data_path for read in curve.driver.variables for target in read.targets] for curve in held.animation_data.drivers}
        return {**keys_look(), "plays": plays}

    return look


@case()
def shape_keys_told_from_each_other():
    """Nothing says where either stands: each is home told from the rest, drawn as it was."""
    _face, keys = keyed_sheet("one", "two")
    keys["one"].relative_key, keys["two"].relative_key = keys["two"], keys["one"]
    keys["one"].value = 0.75
    return lambda: {"drawn": keys_look()["drawn"]}


# ---------------------------------------------------------------- bones and objects
def bones(**heads):
    """An armature of a bone of each name, each of its head."""
    rig = link("rig", bpy.data.armatures.new("rig"))
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode="EDIT")
    for name, head in heads.items():
        bone = rig.data.edit_bones.new(name)
        bone.head, bone.tail = head, (head[0], head[1], head[2] + 0.4)
    bpy.ops.object.mode_set(mode="OBJECT")
    return rig


@case()
def bones_that_bend_nothing():
    """Bug, fixed 2026-12-24: a control bone came home as one that deforms, its fourth lock off."""
    rig = bones(bend=(0, 0, 0), control=(1, 0, 0), locked=(2, 0, 0))
    rig.data.bones["control"].use_deform = False
    held = rig.pose.bones["locked"]
    held.lock_rotation, held.lock_rotation_w, held.lock_rotations_4d = (True, True, True), True, True
    link("free").lock_rotation_w = True
    mesh = sheet("skinned")
    for name in ("bend", "locked"):
        mesh.vertex_groups.new(name=name).add(range(8) if name == "bend" else range(8, 16), 1.0, "REPLACE")
    mesh.modifiers.new("Armature", "ARMATURE").object = rig
    return lambda: {
        **{bone.name: (bone.bone.use_deform, tuple(bone.lock_rotation), bone.lock_rotation_w, bone.lock_rotations_4d) for bone in of("rig").pose.bones},
        "free": of("free").lock_rotation_w,
        "skinned": [tuple(getattr(of("skinned"), name)) for name in ("lock_location", "lock_rotation", "lock_scale")],
    }


@case()
def properties_that_are_described():
    """Bug, fixed 2026-12-24: what a person wrote of a custom property was lost."""
    held = link("held")
    held["reach"], held["word"], held["on"], held["tint"] = 0.5, "left", True, (0.1, 0.2, 0.3)
    for name in ("reach", "word", "on", "tint"):
        held.id_properties_ui(name).update(description=f"What {name} is for: 10%; \"all\" of it")
    return lambda: {name: (of("held").id_properties_ui(name).as_dict().get("description"), type(of("held")[name]).__name__) for name in ("reach", "word", "on", "tint")}


@case(unsaid=(r"[1-9]\d* node\(s\) left to the bake",))
def properties_named_alike():
    """Bug, fixed 2026-12-30: of properties whose names Maya spells alike one alone went home, unsaid."""
    arm, reads = link("arm"), link("reads")
    for name, value in (("arm length", 1.5), ("arm_length", 2.5), ("arm-length", 3.5), ("arm_length_", 4.5)):
        arm[name] = value
    driver = reads.driver_add("location", 2).driver
    variable = driver.variables.new()
    variable.targets[0].id, variable.targets[0].data_path = arm, '["arm-length"]'
    driver.expression = variable.name
    own = lambda: sorted(value for name, value in of("arm").items() if isinstance(value, float))  # noqa: E731

    def up():
        bpy.context.view_layer.update()
        return round(of("reads").matrix_world.translation.z, 4)

    return lambda: {"numbers": own(), "up": up()}


@case(maya=(lambda text: [held(text, name, "sharedData") for name in ("one", "two")], [("lamp",), ("lamp",)]))
def lights_of_one_data():
    """Bug, fixed 2026-12-24: a light's data two objects share came home as two."""
    data = bpy.data.lights.new("lamp", "POINT")
    for frame, energy in ((1, 40.0), (12, 90.0)):
        data.energy = energy
        data.keyframe_insert("energy", frame=frame)
    link("one", data), link("two", data, location=(1, 0, 0))
    link("alone", bpy.data.lights.new("lamp2", "POINT"))

    def look():
        lamp = of("two").data
        return {"shared": of("one").data == lamp, "alone": of("alone").data.users, "energy": [round(key.co[1], 2) for curve in AnimUtils.get_fcurves([lamp]) for key in curve.keyframe_points]}

    return look


@case()
def cameras_of_one_data():
    data = bpy.data.cameras.new("eye")
    data.lens = 35.0
    link("one", data), link("two", data, location=(1, 0, 0))
    return lambda: {"shared": of("one").data == of("two").data, "lens": round(of("two").data.lens, 3)}


@case(maya=(meshes, 1))
def a_material_on_the_object():
    """Bug, fixed 2026-12-24: a material a slot takes from the object made the mesh a second copy."""
    one = sheet("one")
    for name in ("Red", "Blue"):
        MatUtils.get_node_tree(bpy.data.materials.new(name), create=True)
    one.data.materials.append(bpy.data.materials["Red"])
    two = link("two", one.data, location=(2, 0, 0))
    two.material_slots[0].link, two.material_slots[0].material = "OBJECT", bpy.data.materials["Blue"]
    return lambda: {
        "shared": of("one").data == of("two").data,
        "slots": [(slot.link, slot.material.name) for name in ("one", "two") for slot in of(name).material_slots],
        "data": [material.name for material in of("one").data.materials],
    }


@case()
def a_lattice_of_a_size():
    data = bpy.data.lattices.new("cage")
    cage = link("cage", data, location=(0.5, 0.5, 0.2), scale=(1.5, 1.4, 1.2))
    data.points_u, data.points_v, data.points_w = 3, 2, 2  # held by an object, as made by hand
    data.points[1].co_deform.z += 0.2
    bent = sheet("bent")
    bent.modifiers.new("Lattice", "LATTICE").object = cage
    for frame, stiff in ((1, 0.25), (12, 1.0)):  # Bug, fixed 2026-12-30: what a lattice's data holds of its own was lost
        data["stiff"] = stiff
        data.keyframe_insert('["stiff"]', frame=frame)

    def look():
        held = of("cage")
        drawn = of("bent").evaluated_get(bpy.context.evaluated_depsgraph_get()).data.vertices
        own = {name: [rounded(*key.co) for curve in AnimUtils.get_fcurves([held.data]) if curve.data_path == f'["{name}"]' for key in curve.keyframe_points] for name in held.data.keys()}
        return {"scale": rounded(*held.scale), "corner": rounded(*held.data.points[0].co), "drawn": [rounded(*point.co) for point in drawn], "own": own}

    return look


# ---------------------------------------------------------------- named, or no longer lost
def hidden_by(name):
    """``{a flag of an object: its keys, its driver, or how it stands}``, and its eye."""
    held, plays = of(name), of(name).animation_data
    driven = {curve.data_path: curve.driver.expression for curve in plays.drivers} if plays else {}
    out = {flag: driven.get(flag) or keys_of(name).get((flag, 0)) or getattr(held, flag) for flag in ("hide_viewport", "hide_render")}
    return {**out, "eye": held.hide_get()}


def rendered_of(text):
    """``{an object: whether Maya renders its mesh}``."""
    return {name: held(text, f"{name}Shape", "primaryVisibility")[0] for name in ("viewed", "never_rendered", "never_viewed", "wholly")}


@case(
    maya=(rendered_of, {"viewed": 1, "never_rendered": 0, "never_viewed": 1, "wholly": 1}),
    said=(r"6 objects \(viewed, rendered, never_viewed, each and 2 more\) are shown and hidden there in the view and in renders alike: a node of Maya's has one switch to key for both \(as a render hides it here, as the view hides it here\)",),
    unsaid=("wholly", "never_rendered", "closed", "stays behind", "aked"),
    each={"hide_viewport": [(1.0, 0.0), (10.0, 1.0)], "hide_render": [(1.0, 0.0), (10.0, 1.0)], "eye": False},
)
def hidden_in_one_alone():
    """Bug, fixed 2026-12-30: keys that hide in the view alone, or in renders alone, came home as
    keys of both, and nothing said that Maya hides the two together. Then the switch that stands still
    was lost beside the one that plays: a guide that is never rendered was, on every frame. A driver of
    one came home as one of both, or as keys."""
    view, render, still = "hide_viewport", "hide_render", {"never_rendered": "hide_render", "never_viewed": "hide_viewport"}
    names = {"viewed": [view], "rendered": [render], "never_rendered": [view], "never_viewed": [render], "each": [view, render], "wholly": [view, render], "closed": [view, render]}
    for name, flags in names.items():
        obj = sheet(name)
        for at, flag in enumerate(flags):
            for frame, hidden in ((1, False), (10, True)):
                frame += 4 * at * (name == "each")
                setattr(obj, flag, hidden)
                obj.keyframe_insert(flag, frame=frame)
        if name in still:
            setattr(obj, still[name], True)
    of("closed").hide_set(True)
    dial = link("dial")
    for frame, x in ((1, 0.0), (10, 1.0)):
        dial.location.x = x
        dial.keyframe_insert("location", index=0, frame=frame)
    for name, flag in (("driven_view", view), ("driven_render", render)):
        driver = sheet(name).driver_add(flag).driver
        read = driver.variables.new()
        read.name, read.targets[0].id, read.targets[0].data_path, driver.expression = "v", dial, "location.x", "v > 0.5"

    def look():
        out = {name: hidden_by(name) for name in (*names, "driven_view", "driven_render")}
        for name in ("driven_view", "driven_render"):  # what it computes, however it is spelled
            out[name] = {flag: "driven" if isinstance(value, str) else value for flag, value in out[name].items()}
            seen = []
            for frame in (1, 4, 10):
                bpy.context.scene.frame_set(frame)
                seen.append((of(name).hide_viewport, of(name).hide_render))
            out[name]["seen"] = seen
        bpy.context.scene.frame_set(1)
        return out

    return look


@case(unsaid=(r"[1-9]\d* node\(s\) left to the bake", "is keyed"))
def one_data_of_two_that_a_driver_sets():
    """Bug, fixed 2026-12-30: the second object of a light's data, or a camera's, that a driver sets
    stood still in Maya, and came home baked."""
    dial = link("dial")
    for frame, x in ((1, 0.0), (20, 4.0)):
        dial.location.x = x
        dial.keyframe_insert("location", index=0, frame=frame)
    for data, path, expression in ((bpy.data.lights.new("lamp", "POINT"), "energy", "50 + v * 100"), (bpy.data.cameras.new("eye"), "lens", "35 + v")):
        for at, name in enumerate(("one", "two")):
            link(f"{data.name}_{name}", data, location=(at, 0, 0))
        driver = data.driver_add(path).driver
        read = driver.variables.new()
        read.name, read.targets[0].id, read.targets[0].data_path, driver.expression = "v", dial, "location.x", expression

    def look():
        out = {}
        for name, path in (("lamp", "energy"), ("eye", "lens")):
            held = [of(f"{name}_{which}").data for which in ("one", "two")]
            out[name] = held[0] == held[1], [curve.data_path for curve in held[1].animation_data.drivers]
            for frame in (1, 20):
                bpy.context.scene.frame_set(frame)
                out[name, frame] = [round(getattr(data, path), 2) for data in held]
        return out

    return look


@case(said=(r"2 objects \(copy1, copy2\) part from others of one mesh.*Subdivision",), meshes=2)
def copies_subdivided_apart():
    """Bug, fixed 2026-12-30: that copies as smooth as each other are parted from the rest was unsaid."""
    prop = sheet("prop")
    prop.data.shade_smooth()
    prop.modifiers.new("Subdivision", "SUBSURF").use_limit_surface = False
    look = copies(prop, 5)
    for name in ("copy1", "copy2"):
        of(name).modifiers[0].levels = 2
    return lambda: {"meshes": look()["meshes"]}


def followed(name, size, kind="BEZIER", weights=(1.0, 1.0)):
    """A cart along a curve of one span, *size* long, that turns back on itself: a Bezier one, or the same as a
    NURBS one, its two middle points of those *weights*."""
    data = bpy.data.curves.new(name, "CURVE")
    data.dimensions = "3D"
    (line, cart) = data.splines.new(kind), link(f"{name}_cart")
    if kind == "NURBS":
        line.points.add(3)
        line.order_u, line.use_endpoint_u = 4, True
        for point, x, y, weight in zip(line.points, (0.0, 0.0, size, size), (0.0, size / 2, size / 2, 0.0), (1.0, *weights, 1.0)):
            point.co = (x, y, 0.0, weight)
    else:
        line.bezier_points.add(1)
        for point, x in zip(line.bezier_points, (0.0, size)):
            point.handle_left_type = point.handle_right_type = "FREE"
            point.co, point.handle_left, point.handle_right = (x, 0, 0), (x, size / 2, 0), (x, size / 2, 0)
    ride = cart.constraints.new("FOLLOW_PATH")
    ride.target, ride.use_fixed_location = link(name, data), True
    for frame, along in ((1, 0.0), (20, 1.0)):
        ride.offset_factor = along
        ride.keyframe_insert("offset_factor", frame=frame)


@case(said=(r"3 curves \(bow, drift, road\) run rounder in Maya than here.*\(4 cm, 5 cm\)",), unsaid=("lane", "loop"))
def a_path_in_few_steps():
    """Bugs, fixed 2026-12-30: what runs along a wide curve in a few straight steps was told by
    nothing to run beside them in Maya; one no person sees the steps of has nothing said of it. Then
    a NURBS curve was told of as a sixth as far off, or not, and none by its points' weights: 4.1 cm
    off the first two are, 4.5 the third."""
    followed("road", 8.0), followed("bow", 8.0, "NURBS"), followed("drift", 4.0, "NURBS", (6.0, 0.5))
    followed("lane", 0.5), followed("loop", 0.5, "NURBS")
    return lambda: {name: of(name).data.resolution_u for name in ("road", "bow", "drift", "lane", "loop")}


def corners_of_sets(text):
    """``{a UV or color set of the mesh: how many corners of each face it has}``, in Maya's file."""
    mesh = ptk.MaMesh.of(ptk.MaEval(text), text.find("partShape")[0])
    return {name: [sum(corner >= 0 for corner in face or ()) for face in faces] for name, _points, faces in (*mesh.uv_sets, *mesh.color_sets)}


@case(maya=(corners_of_sets, {"map1": [4, 4, 0, 4, 4, 4, 4, 4, 4], "second": [0, 0, 0, 0, 4, 4, 4, 0, 0], "paint": [4, 4, 4, 4, 0, 1, 1, 4, 0]}), unsaid=("stays? behind", "UV"))
def corners_a_set_leaves_out():
    """Bugs, fixed 2026-12-30: a face Maya's map leaves out is one point of Blender's, and came home as that; then
    a face laid on that point, as a palette's corner swatch is, came home as left out; and one a color set leaves out,
    or a corner of one, came home white. A set that holds nothing but its name (``bare``; each mesh of Maya's has one) is no map here."""
    with gzip.open(os.path.join(ROOT, "pythontk", "tests", "fixtures", "ma_sets_in_part.ma.gz")) as packed, open(os.path.join(tmp, "in_part.ma"), "wb") as plain:
        shutil.copyfileobj(packed, plain)
    MayaSceneImport().import_scene(os.path.join(tmp, "in_part.ma"))

    def look():
        mesh = of("part").data
        return {**{held.name: [rounded(*at.vector) for at in held.uv] for held in mesh.uv_layers}, **{held.name: [rounded(*at.color_srgb) for at in held.data] for held in mesh.color_attributes}}

    return look


@case(maya=(corners_of_sets, {"map1": [4] * 9}))
def a_swatch_at_the_corner_of_a_map():
    """Bug, fixed 2026-12-30: a face whose corners a person laid on one point at 0, 0 came home without a place."""
    sheet("part").data.uv_layers.new(name="map1")
    for corner, held in enumerate(of("part").data.uv_layers["map1"].uv):
        held.vector = (0.0, 0.0) if 8 <= corner < 12 else (corner % 5 / 5.0, 0.25 + corner % 3 / 4.0)
    return lambda: {"map": [rounded(*held.vector) for held in of("part").data.uv_layers["map1"].uv]}


@case(said=(r"1 constraint \(held\.Action\) crosses switched off, without what it would play \(open_door\)",))
def a_constraint_switched_off():
    """Bug, fixed 2026-12-30: the action of an Action that is off stayed behind unsaid."""
    ride = sheet("held").constraints.new("ACTION")
    ride.action, ride.target, ride.mute = bpy.data.actions.new("open_door"), link("dial"), True
    return lambda: {"kept": [(con.type, con.mute, con.target.name) for con in of("held").constraints]}


@case(said=("1 scene .* at a Unit Scale of 1.*0.01",), scale=1.0, wide=1.0)
def a_scene_of_a_unit_scale():
    """Bug, fixed 2026-12-30: a scene of another Unit Scale came home at 1, unsaid."""
    bpy.context.scene.unit_settings.scale_length = 0.01
    sheet("crate", scale=(100.0, 100.0, 100.0))

    def look():
        bpy.context.view_layer.update()
        return {"scale": round(bpy.context.scene.unit_settings.scale_length, 4), "wide": round(of("crate").dimensions.x, 4)}

    return look


@case(unsaid=("Rig diverged",), much=(1.0, 3.0), rides=(1.0, 3.0), led=(0.5, 1.5), mode=(1, ["fk", "ik"]), reach=(0.0, 8.0))
def what_a_skinned_curve_is_given():
    """Bug, fixed 2026-12-30: a curve a skin bends is built anew here, and what was given to its shape was lost, keys, wires and
    all, and what was said of its node's own (a choice's words, its limits)."""
    said = (
        ('createNode transform -n "ski";', '\taddAttr -ln "mode" -en "fk:ik" -at "enum";', '\taddAttr -ln "reach" -min 0 -max 8 -at "double";', '\tsetAttr ".mode" 1;'),
        ('createNode nurbsCurve -n "skiShape" -p "ski";', '\taddAttr -ln "much" -at "double";', '\taddAttr -ln "led" -at "double";'),
    )
    more = """createNode transform -n "rides";
createNode animCurveTU -n "muchKeys";
	setAttr -s 2 ".ktv[0:1]" 1 1 10 3;
createNode multDoubleLinear -n "half";
	setAttr ".i2" 0.5;
connectAttr "muchKeys.o" "skiShape.much";
connectAttr "skiShape.much" "rides.ty";
connectAttr "rides.ty" "half.i1";
connectAttr "half.o" "skiShape.led";
"""
    with gzip.open(os.path.join(ROOT, "pythontk", "tests", "fixtures", "ma_curve_bends.ma.gz"), "rt") as packed:
        text = packed.read()
    for at, *lines in said:
        text = text.replace(at, "\n".join((at, *lines)))
    path = os.path.join(tmp, "given.ma")
    with open(path, "w") as file:
        file.write(text + more)
    MayaSceneImport().import_scene(path)

    def look():
        obj, scene, out = of("ski"), bpy.context.scene, {}
        for frame in (1, 10):
            scene.frame_set(frame)
            data = obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).data
            for name, now in (("much", data.get("much")), ("led", data.get("led")), ("rides", of("rides").matrix_world.translation.z * 100.0)):
                out[name] = (*out.get(name, ()), now if now is None else round(now, 4))
        kept = {name: obj.id_properties_ui(name).as_dict() for name in ("mode", "reach")}
        return {**out, "mode": (obj["mode"], [item[1] for item in kept["mode"].get("items") or ()]), "reach": (kept["reach"].get("min"), kept["reach"].get("max"))}

    return look


@case(stands=[0.0672, -0.2588, 0.0376])
def joints_under_an_uneven_size():
    """Bug, fixed 2026-12-30: what hangs under a joint that turns in a still offset parent matrix of an uneven size
    set that size aside with the joint's own, of which it has none: 3 cm off (the place measured in Maya 2025)."""
    said = ["//Maya ASCII 2025 scene", 'requires maya "2025";', "currentUnit -l centimeter -a degree -t film;"]
    for at, (place, plug, turn) in enumerate((("0 0 20", "rz", 40), ("3 0 0.5", "ry", -30), ("3 0 -0.5", "", 0))):
        said += [f'createNode joint -n "lop{at}"' + (f' -p "lop{at - 1}";' if at else ";"), f'\tsetAttr ".t" -type "double3" {place};']
        said += ['\tsetAttr ".opm" -type "matrix" 1.5 0 0 0 0 1 0 0 0 0 1.2 0 0 0 0 1;'] if not at else [f'connectAttr "lop{at - 1}.s" "lop{at}.is";']
        said += [f'createNode animCurveTA -n "turn{at}";', '\tsetAttr ".tan" 18;', f'\tsetAttr -s 2 ".ktv[0:1]" 1 0 10 {turn};', f'connectAttr "turn{at}.o" "lop{at}.{plug}";'] if plug else []
    path = os.path.join(tmp, "lop.ma")
    with open(path, "w") as file:
        file.write("\n".join(said) + "\n")
    MayaSceneImport().import_scene(path)

    def look():
        bpy.context.scene.frame_set(10)
        (rig,) = (obj for obj in bpy.data.objects if obj.type == "ARMATURE")
        return {"stands": [round(float(v), 4) for v in (rig.matrix_world @ rig.pose.bones["lop2"].matrix).translation]}

    return look


@case(unsaid=("on the scene",))
def a_scene_worked_in_meters():
    """Bug, fixed 2026-12-30: what we note on a scene ourselves, the unit it was worked in, the size of its image
    and our tools' private store, was told of at home as a person's property that stays behind."""
    path = os.path.join(tmp, "worked.ma")
    with open(path, "w") as file:
        file.write('//Maya ASCII 2025 scene\nrequires maya "2025";\ncurrentUnit -l meter -a degree -t film;\ncreateNode transform -n "held";\n\tsetAttr ".t" -type "double3" 0.01 0 0;\n')
    MayaSceneImport().import_scene(path)
    bpy.context.scene["data_internal"], bpy.context.scene["imageSize"] = {"kept": 1}, "960x540"
    return lambda: {"noted": bpy.context.scene.get("linearUnit"), "stands": rounded(*of("held").location)}


@case(said=(r"1 sound \(silent\) stays behind, muted",), heard=[("Voice Over", 6, 14, 5)])
def sounds_that_are_cut_or_muted():
    """Bug, fixed 2026-12-30: a strip cut at its head came home from the start of its file, and a
    muted one stayed behind unsaid."""
    link("stage")
    path = os.path.join(tmp, "voice.wav")
    with wave.open(path, "wb") as sound:
        sound.setnchannels(1), sound.setsampwidth(2), sound.setframerate(8000)
        sound.writeframes(bytes(2 * 8000 * 2))
    strips = bpy.context.scene.sequence_editor_create().strips
    voice, silent = (strips.new_sound(name, path, channel, 1) for channel, name in enumerate(("Voice Over", "silent"), 1))
    voice.frame_offset_start, voice.frame_final_duration, silent.mute = 5, 8, True

    def look():
        held = sorted(bpy.context.scene.sequence_editor.strips_all, key=lambda strip: strip.name)
        return {"heard": [(strip.name, strip.frame_final_start, strip.frame_final_end, int(strip.frame_offset_start)) for strip in held if not strip.mute]}

    return look


@case(said=("delta rotation and scale",), turned=((0.3794, 0.6729, 0.2822), (0.0, 0.0, 0.0), (1.0, 1.0, 1.0)), sized=((0.0, 0.0, 0.0), (0.0, 0.0, 0.0), (2.0, 3.0, 0.5)))
def delta_transforms():
    """Bug, fixed 2026-12-24: Maya has one set of channels, so a delta rotation and scale land
    in them: unsaid. What they are used for here is Maya's (an orient, the up axis)."""
    for name, settings in {
        "moved": {"delta_location": (1.0, 2.0, 3.0), "location": (0.5, 0.0, 0.0)},
        "turned": {"delta_rotation_euler": (0.3, 0.2, 0.1), "rotation_euler": (0.0, 0.5, 0.0)},
        "sized": {"delta_scale": (2.0, 1.0, 0.5), "scale": (1.0, 3.0, 1.0)},
    }.items():
        sheet(name, **settings)

    def look():
        out = {name: (rounded(*of(name).rotation_euler), rounded(*of(name).delta_rotation_euler), rounded(*of(name).scale)) for name in ("turned", "sized")}
        return {**out, "moved": rounded(*of("moved").location, *of("moved").delta_location), "stand": [[rounded(*row) for row in of(name).matrix_world] for name in ("moved", "turned", "sized")]}

    return look


@case(said=("no parent of Maya's.*points of coat", "the path of route"))
def hung_on_points_and_paths():
    """Bug, fixed 2026-12-27: what hangs from points of a mesh, or runs along the path its parent is,
    lands as a key a frame, unsaid."""
    coat = sheet("coat")
    for name, kind, points in (("button", "VERTEX", (5, 0, 0)), ("badge", "VERTEX_3", (5, 6, 9))):
        held = link(name)
        held.parent, held.parent_type, held.parent_vertices = coat, kind, points
    route = link("route", bpy.data.curves.new("route", "CURVE"))
    route.data.dimensions, route.data.use_path = "3D", True
    route.data.splines.new("POLY").points.add(1)
    route.data.splines[0].points[1].co = (4.0, 0.0, 0.0, 1.0)
    for frame, at in ((1, 0.0), (24, 100.0)):
        route.data.eval_time = at
        route.data.keyframe_insert("eval_time", frame=frame)
    link("cabin").parent = route
    return lambda: {"button": rounded(*of("button").matrix_world.translation)}


@case(said=(r"slider\.location.* past its own limits",), unsaid=(r"whole\.location.* past its own limits",))
def read_past_its_limit():
    """Bug, fixed 2026-12-27: a driver that reads a control's channel where its keys go past its own
    limits reads less in Maya, whose limits hold what a reader is given too, unsaid."""
    board = link("board")
    for name, most in (("slider", 1.0), ("whole", 2.0)):  # the second is keyed within
        knob = link(name, parent=board)
        for frame, at in ((1, 0.0), (24, 1.5)):
            knob.location[0] = at
            knob.keyframe_insert("location", index=0, frame=frame)
        limit = knob.constraints.new("LIMIT_LOCATION")
        limit.owner_space, limit.use_max_x, limit.max_x = "LOCAL", True, most
        face = sheet(f"{name}_face")
        face.shape_key_add(name="Basis")
        smile = face.shape_key_add(name="Smile")
        smile.data[0].co.z += 0.5
        variable = (curve := smile.driver_add("value")).driver.variables.new()
        variable.name, variable.targets[0].id, variable.targets[0].data_path = "x", knob, "location[0]"
        curve.driver.expression = "x * 0.5"
    return lambda: {name: rounded(of(name).constraints[0].max_x) for name in ("slider", "whole")}


@case(said=("picture .*stays behind.*plate",))
def a_picture_in_a_view():
    """Bug, fixed 2026-12-24: the picture behind a camera was left out, unsaid."""
    eye = link("eye", bpy.data.cameras.new("eye"))
    eye.data.show_background_images = True
    eye.data.background_images.new().image = bpy.data.images.new("plate", 4, 4)
    return lambda: {"lens": of("eye").data.lens}


@case(maya=(lambda text: sorted(node.name for node in text.nodes.values() if node.type == "transform" and node.name.startswith(("hard", "shader", "defaultLight"))), ["defaultLightList2", "hardwareRenderGlobals1", "shaderGlow2"]))
def names_maya_keeps():
    """Bug, fixed 2026-12-24: an object named as a node every scene of Maya's has could not be
    made there."""
    for name in ("hardwareRenderGlobals", "defaultLightList1", "shaderGlow1"):
        link(name, location=(1, 0, 0))
    return lambda: {"names": sorted(obj.name for obj in bpy.data.objects)}


# ---------------------------------------------------------------- what the log says of a rig
def skinned(name, rig, *groups):
    """A cylinder *rig* bends, each of *groups* the vertices of an equal part of it."""
    bpy.ops.mesh.primitive_cylinder_add(radius=0.1, depth=2, vertices=12, location=(0, 0, 1))
    mesh = bpy.context.object
    mesh.name, mesh.parent = name, rig
    mesh.modifiers.new("Armature", "ARMATURE").object = rig
    for at, group in enumerate(groups):
        mesh.vertex_groups.new(name=group).add([v.index for v in mesh.data.vertices if (v.co.z >= 0) == (at == 0)], 1.0, "REPLACE")
    return mesh


def played_points(*names):
    out = {}
    for frame in (1, 12, 24):
        bpy.context.scene.frame_set(frame)
        for name in names:
            held = of(name).evaluated_get(bpy.context.evaluated_depsgraph_get())
            out[name, frame] = [tuple(round(value, 3) + 0.0 for value in held.matrix_world @ point.co) for point in held.data.vertices]
    bpy.context.scene.frame_set(1)
    return out


@case(unsaid=("Rig failed", r"[1-9]\d* node\(s\) left to the bake"))
def a_leg_of_a_rig():
    """Bug, fixed 2026-12-24: the log said the skin of a mesh of two materials failed, which
    the file holds."""
    rig = bones(hip=(0, 0, 2), knee=(0, -0.1, 1))
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode="EDIT")
    hip, knee = rig.data.edit_bones["hip"], rig.data.edit_bones["knee"]
    hip.tail, knee.tail, knee.parent, knee.use_connect = knee.head, (0, 0, 0), hip, True
    bpy.ops.object.mode_set(mode="OBJECT")
    goal = link("foot")
    for frame, height in ((1, 0.0), (12, 0.5), (24, 0.0)):
        goal.location.z = height
        goal.keyframe_insert("location", index=2, frame=frame)
    pole = link("pole", location=(0, -2, 1))
    held = rig.pose.bones["knee"].constraints.new("IK")
    held.target, held.pole_target, held.chain_count, held.pole_angle = goal, pole, 2, -1.5707963
    leg = skinned("leg", rig, "hip", "knee")
    for name in ("Skin", "Boot"):
        leg.data.materials.append(bpy.data.materials.new(name))
    for face in leg.data.polygons:
        face.material_index = face.center.z < 0
    return lambda: played_points("leg")


@case(unsaid=("Rig failed",))
def an_overridden_character():
    """Bug, fixed 2026-12-24: each linked original of an overridden character, which stands in
    no scene, was said to fail."""
    rig = bones(low=(0, 0, 0), high=(0, 0, 1))
    skinned("body", rig, "high", "low")
    control = link("control", location=(1, 0, 0))
    held = rig.pose.bones["high"].constraints.new("COPY_ROTATION")
    held.target = control
    hero = bpy.data.collections.new("hero")
    for name in ("rig", "body", "control"):
        hero.objects.link(of(name))
    path = os.path.join(tmp, "hero.blend")
    bpy.data.libraries.write(path, {hero})
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.scene.frame_start, bpy.context.scene.frame_end = 1, 24
    with bpy.data.libraries.load(path, link=True) as (_there, here):
        here.collections = ["hero"]
    whole = link("whole")
    whole.instance_type, whole.instance_collection = "COLLECTION", bpy.data.collections["hero"]
    bpy.context.view_layer.update()
    bpy.data.collections["hero"].override_hierarchy_create(bpy.context.scene, bpy.context.view_layer, reference=whole)
    bpy.data.objects.remove(whole)
    own = {obj.name: obj for obj in bpy.context.scene.objects}
    for frame, turn in ((1, 0.0), (24, 1.0)):
        own["control"].rotation_euler.y = turn
        own["control"].keyframe_insert("rotation_euler", frame=frame)

    def look():
        out = {}
        for frame in (1, 12, 24):
            bpy.context.scene.frame_set(frame)
            for obj in bpy.context.scene.objects:
                if obj.type == "MESH":
                    held = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
                    out["body", frame] = [tuple(round(value, 3) + 0.0 for value in held.matrix_world @ point.co) for point in held.data.vertices]
        bpy.context.scene.frame_set(1)
        return out

    return look


# ---------------------------------------------------------------- words
#: A letter of each: in code page 1252, in none of Windows' Western ones, beyond the first 65,536.
WORDS = "caf\u00e9 \u2603\u2602 \u0141\u00f3d\u017a \U0001f600"


@case(said=("" if os.name != "nt" else "code page",))
def letters():
    """Bug, fixed 2026-12-24: a letter outside the system's code page arrived as a question mark."""
    obj = link(WORDS)
    obj["note"], obj[WORDS] = WORDS, 2.5
    paint = bpy.data.materials.new(WORDS)
    sheet("wears").data.materials.append(paint)

    def look():
        named = next((held for held in bpy.context.scene.objects if held.type == "EMPTY"), {})
        return {"name": getattr(named, "name", None), "held": (named.get("note"), named.get(WORDS)), "worn": of("wears").data.materials[0].name}

    return look


tmp = tempfile.mkdtemp(prefix="btk_settings_trip_")
try:
    import bpy
    import pythontk as ptk

    from blendertk.anim_utils._anim_utils import AnimUtils
    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport
    from blendertk.mat_utils._mat_utils import MatUtils

    class Heard(logging.Handler):
        """What the log says while a scene crosses."""

        def __init__(self):
            super().__init__(logging.INFO)
            self.held = []

        def emit(self, record):
            self.held.append(record.getMessage())

    def heard(worker, work, *args, **kwargs):
        """What *worker* logs while its *work* runs."""
        hearer = Heard()
        worker.logger.addHandler(hearer)
        try:
            getattr(worker, work)(*args, **kwargs)
        finally:
            worker.logger.removeHandler(hearer)
        return list(dict.fromkeys(hearer.held))

    asked = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else CASES  # some alone
    for name, (make, maya, said, unsaid, expected) in ((name, CASES[name]) for name in asked):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.context.scene.frame_start, bpy.context.scene.frame_end = 1, 24
        bridge, look = MayaBridge(), make()
        bpy.context.view_layer.update()
        try:
            was = look()
            want = {**was, **expected}
            for lap in (1, 2):
                at, path = f"{name}, lap {lap}", os.path.join(tmp, f"{name}{lap}.ma")
                told = heard(bridge, "write_transfer", path, params={"RIG_MODE": "rig"})
                if not os.path.isfile(path):
                    raise OSError(f"no file: {told}")
                if lap == 1:
                    check(f"{at}: the save leaves the scene as it was", look() == was, look())
                if maya is not None:
                    found = maya[0](ptk.MaText.load(path))
                    check(f"{at}: Maya's file says it", found == maya[1], found)
                bpy.ops.wm.read_factory_settings(use_empty=True)
                told += heard(MayaSceneImport(), "import_scene", path)
                now = look()
                apart = {key: (value, now.get(key)) for key, value in want.items() if now.get(key) != value}
                check(f"{at}: home as it was", not apart, apart)
                for word in said if lap == 1 else ():
                    check(f"{at}: the log says {word!r}", any(re.search(word, line) for line in told), told)
                for word in unsaid:
                    check(f"{at}: the log says nothing of {word!r}", not any(re.search(word, line) for line in told), [line for line in told if re.search(word, line)])
        except Exception:  # noqa: BLE001 - one case of many
            lines.append(f"FAIL {name}: raised -- " + traceback.format_exc().replace("\n", " | ")[-700:])
except Exception:
    lines.append("FAIL raised -- " + traceback.format_exc().replace("\n", " | "))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\n".join(lines))
failed = [line for line in lines if line.startswith("FAIL")]
print(f"===RESULT: {'FAIL' if failed or not lines else 'PASS'}===")
