"""blendertk.mat_utils.shader_templates -- a material's graph saved as a
``ptk.MaterialGraph`` document and built again, headless test.
Run: blender --background --factory-startup --python blendertk/tests/test_shader_templates.py

The audit graph holds one of everything a round trip once lost: a ramp's
stops, a curve's points, a constant's value, a group's own tree and interface
(a panel in it, two nodes sharing it), the names of nodes and their labels and
frames, a tiled image, two images of one map type, the material's own settings
and custom properties, and sockets that share a name. Each is read back off
the REBUILT graph through Blender's own API, and the two captures are compared
whole (``ptk.MaterialGraph.diff``).

A template saved before the document had a version (links by socket position)
is published data: the literal one below must still build.
"""

import json
import logging
import os
import sys
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
MONO = os.path.dirname(REPO)
for p in (REPO, os.path.join(MONO, "pythontk")):
    if p not in sys.path:
        sys.path.insert(0, p)

lines = []


def check(name, cond, detail=""):
    lines.append(
        f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail else ''}"
    )


def near(a, b, tolerance=1e-5):
    return all(abs(x - y) <= tolerance for x, y in zip(a, b)) and len(a) == len(b)


#: A template as the store wrote it before the document had a version: nodes by
#: ``bl_idname``, unlinked inputs and links by socket position.
OLDER_FORM = {
    "nodes": [
        {
            "name": "Principled BSDF",
            "bl_idname": "ShaderNodeBsdfPrincipled",
            "location": [0.0, 0.0],
            "props": {"distribution": "GGX"},
            "inputs": {"1": 0.75, "2": 0.25},
        },
        {
            "name": "Image Texture",
            "bl_idname": "ShaderNodeTexImage",
            "location": [-300.0, 0.0],
            "props": {"extension": "CLIP"},
            "map_type": "Base_Color",
            "colorspace": "sRGB",
        },
        {"name": "Material Output", "bl_idname": "ShaderNodeOutputMaterial", "location": [300.0, 0.0]},
    ],
    "links": [
        {"from_node": "Image Texture", "from_socket": 0, "to_node": "Principled BSDF", "to_socket": 0},
        {"from_node": "Principled BSDF", "from_socket": 0, "to_node": "Material Output", "to_socket": 0},
    ],
}

store = None
try:
    import bpy
    import blendertk as btk
    import pythontk as ptk
    from blendertk.mat_utils.shader_templates.graph_collector import GraphCollector
    from blendertk.mat_utils.shader_templates.graph_restorer import GraphRestorer

    store = ptk.TempArtifacts("btk_shader_templates", policy="scoped")
    folder = store.dir_path()

    def png(name, sub=""):
        path = os.path.join(folder, sub, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        gen = bpy.data.images.new("_gen", 4, 4)
        gen.filepath_raw = path
        gen.file_format = "PNG"
        gen.save()
        bpy.data.images.remove(gen)
        return path.replace("\\", "/")

    def socket(sockets, identifier):
        return next(s for s in sockets if s.identifier == identifier)

    def audit_material():
        """One of everything the audit measured, wired into one material."""
        material = bpy.data.materials.new("Audit")
        material.use_backface_culling = True
        material.diffuse_color = (0.2, 0.4, 0.6, 1.0)
        material["owner"] = "art"
        material["revision"] = 7
        tree = btk.MatUtils.get_node_tree(material, create=True)
        tree.nodes.clear()
        new = tree.nodes.new

        surface = new("ShaderNodeBsdfPrincipled")
        surface.name = "surface"
        surface.subsurface_method = "BURLEY"
        surface.inputs["Coat Weight"].default_value = 0.5
        surface.inputs["Roughness"].default_value = 0.35
        out = new("ShaderNodeOutputMaterial")
        out.name = "out"

        frame = new("NodeFrame")
        frame.name = "notes"
        frame.label = "base color"

        albedo = new("ShaderNodeTexImage")
        albedo.name = "albedo"
        albedo.label = "the hull"
        albedo.extension = "CLIP"
        albedo.interpolation = "Closest"
        albedo.image = bpy.data.images.load(png("Rock_BaseColor.png"))
        albedo.parent = frame
        albedo.location = (-600.0, 300.0)

        decal = new("ShaderNodeTexImage")
        decal.name = "decal"
        decal.image = bpy.data.images.load(png("Decal_BaseColor.png"))

        tiles = new("ShaderNodeTexImage")
        tiles.name = "tiles"
        png("Tile_Roughness.1001.png")
        png("Tile_Roughness.1002.png")
        tiled = bpy.data.images.load(os.path.join(folder, "Tile_Roughness.1001.png"))
        tiled.source = "TILED"
        tiled.tiles.new(tile_number=1002)
        tiled.filepath = os.path.join(folder, "Tile_Roughness.<UDIM>.png")
        tiled.colorspace_settings.name = "Non-Color"
        tiles.image = tiled

        mix = new("ShaderNodeMix")
        mix.name = "over"
        mix.data_type = "RGBA"
        mix.blend_type = "MULTIPLY"
        socket(mix.inputs, "Factor_Float").default_value = 0.25

        ramp = new("ShaderNodeValToRGB")
        ramp.name = "ramp"
        ramp.color_ramp.interpolation = "EASE"
        ramp.color_ramp.elements[0].color = (0.1, 0.0, 0.0, 1.0)
        ramp.color_ramp.elements[1].position = 0.9
        middle = ramp.color_ramp.elements.new(0.4)
        middle.color = (1.0, 0.5, 0.0, 1.0)

        curve = new("ShaderNodeRGBCurve")
        curve.name = "curve"
        combined = curve.mapping.curves[3]
        point = combined.points.new(0.5, 0.8)
        point.handle_type = "VECTOR"
        curve.mapping.update()

        number = new("ShaderNodeValue")
        number.name = "number"
        number.outputs[0].default_value = 0.37

        tint = new("ShaderNodeRGB")
        tint.name = "tint"
        tint.outputs[0].default_value = (0.1, 0.2, 0.3, 1.0)

        math = new("ShaderNodeMath")
        math.name = "math"
        math.operation = "MULTIPLY_ADD"
        math.use_clamp = True
        math.mute = True
        math.inputs[1].default_value = 3.0
        math.inputs[2].default_value = 0.125

        mapping = new("ShaderNodeMapping")
        mapping.name = "mapping"
        mapping.vector_type = "TEXTURE"
        mapping.inputs["Scale"].default_value = (2.0, 3.0, 1.0)

        group = bpy.data.node_groups.new("Wear", "ShaderNodeTree")
        group.interface.new_socket(name="Amount", in_out="INPUT", socket_type="NodeSocketFloat")
        group.interface.new_socket(name="Color", in_out="OUTPUT", socket_type="NodeSocketColor")
        panel = group.interface.new_panel("Tuning")
        gain = group.interface.new_socket(name="Gain", in_out="INPUT", socket_type="NodeSocketFloat", parent=panel)
        gain.min_value, gain.max_value, gain.default_value = 0.0, 4.0, 2.0
        group_in = group.nodes.new("NodeGroupInput")
        group_in.name = "in"
        group_out = group.nodes.new("NodeGroupOutput")
        group_out.name = "out"
        grime = group.nodes.new("ShaderNodeTexImage")
        grime.name = "grime"
        grime.image = bpy.data.images.load(png("Grime_Emissive.png"))
        scale = group.nodes.new("ShaderNodeMix")
        scale.name = "scale"
        scale.data_type = "RGBA"
        group.links.new(group_in.outputs["Amount"], socket(scale.inputs, "Factor_Float"))
        group.links.new(grime.outputs["Color"], socket(scale.inputs, "B_Color"))
        group.links.new(socket(scale.outputs, "Result_Color"), group_out.inputs["Color"])
        wear = new("ShaderNodeGroup")
        wear.name = "wear"
        wear.node_tree = group
        wear.inputs["Amount"].default_value = 0.6
        again = new("ShaderNodeGroup")
        again.name = "wear_again"
        again.node_tree = group
        again.inputs["Gain"].default_value = 3.5

        link = tree.links.new
        link(mapping.outputs["Vector"], albedo.inputs["Vector"])
        link(albedo.outputs["Color"], socket(mix.inputs, "A_Color"))
        link(decal.outputs["Color"], socket(mix.inputs, "B_Color"))
        link(socket(mix.outputs, "Result_Color"), curve.inputs["Color"])
        link(curve.outputs["Color"], surface.inputs["Base Color"])
        link(number.outputs[0], math.inputs[0])
        link(math.outputs[0], ramp.inputs["Fac"])
        link(ramp.outputs["Color"], surface.inputs["Specular Tint"])
        link(tiles.outputs["Color"], surface.inputs["Roughness"])
        link(tint.outputs[0], surface.inputs["Coat Tint"])
        link(wear.outputs["Color"], surface.inputs["Emission Color"])
        link(again.outputs["Color"], surface.inputs["Sheen Tint"])
        link(surface.outputs["BSDF"], out.inputs["Surface"])
        return material

    source = audit_material()
    document = btk.serialize_material(source)

    # ---- the document ----------------------------------------------------
    check(
        "the capture is a sound MaterialGraph document",
        ptk.MaterialGraph.problems(document) == [],
        ptk.MaterialGraph.problems(document)[:4],
    )
    check(
        "it states its version and whose node types it holds",
        (document.get("version"), document.get("app")) == (ptk.MaterialGraph.VERSION, "blender"),
    )
    check("it is plain data", json.loads(json.dumps(document)) == document)
    images = dict(ptk.MaterialGraph.images(document))
    check(
        "every image is stated by its map type, a group's too",
        {path: image.get("map_type") for path, image in images.items()}
        == {
            "albedo": "Base_Color",
            "decal": "Base_Color",
            "tiles": "Roughness",
            "wear/grime": "Emissive",
            "wear_again/grime": "Emissive",
        },
        {path: image.get("map_type") for path, image in images.items()},
    )
    check(
        "a template names no file",
        not any("file" in image for image in images.values()) and "Rock_BaseColor" not in json.dumps(document),
    )
    by_id = {node["id"]: node for node in document["nodes"]}
    check(
        "every settable setting is stated, one a new node already has too",
        by_id["surface"]["settings"].get("subsurface_method") == "BURLEY"
        and by_id["surface"]["settings"].get("distribution") == source.node_tree.nodes["surface"].distribution,
        by_id["surface"].get("settings"),
    )
    check(
        "links are named by socket identifier, never by position",
        {"source": "albedo", "output": "Color", "target": "over", "input": "A_Color"} in document["links"],
    )
    check(
        "a group's sockets are named by their names, never by a generated identifier",
        {"source": "wear", "output": "Color", "target": "surface", "input": "Emission Color"} in document["links"]
        and by_id["wear"]["values"] == {"Amount": by_id["wear"]["values"].get("Amount"), "Gain": 2.0}
        and {"source": "in", "output": "Amount", "target": "scale", "input": "Factor_Float"}
        in by_id["wear"]["tree"]["links"],
        (by_id["wear"].get("values"), by_id["wear"]["tree"]["links"]),
    )

    # ---- built again on the same files ------------------------------------
    kept = btk.serialize_material(source, files=True)
    check(
        "with files, each image's file is kept (a tiled one with its token)",
        dict(ptk.MaterialGraph.images(kept))["tiles"].get("file", "").endswith("Tile_Roughness.<UDIM>.png")
        and dict(ptk.MaterialGraph.images(kept))["albedo"].get("file", "").endswith("Rock_BaseColor.png"),
        dict(ptk.MaterialGraph.images(kept))["tiles"],
    )
    # The group's name is free again, as it is in the file a template is rebuilt in.
    source.node_tree.nodes["wear"].node_tree.name = "WearSource"
    rebuilt = btk.restore_material(json.loads(json.dumps(kept)), name="AuditRebuilt")
    again = btk.serialize_material(rebuilt, files=True)
    difference = ptk.MaterialGraph.diff(dict(kept, name="AuditRebuilt"), again, layout=True)
    check("the rebuilt graph captures as the graph that was saved", difference == [], difference[:8])

    nodes = rebuilt.node_tree.nodes
    check(
        "nodes keep their names",
        {"surface", "albedo", "decal", "tiles", "over", "ramp", "curve", "number", "tint", "math", "wear", "notes"}
        <= set(nodes.keys()),
        sorted(nodes.keys()),
    )
    stops = [(round(e.position, 4), [round(c, 4) for c in e.color]) for e in nodes["ramp"].color_ramp.elements]
    check(
        "a ramp's stops",
        stops == [(0.0, [0.1, 0.0, 0.0, 1.0]), (0.4, [1.0, 0.5, 0.0, 1.0]), (0.9, [1.0, 1.0, 1.0, 1.0])]
        and nodes["ramp"].color_ramp.interpolation == "EASE",
        stops,
    )
    points = [(round(p.location[0], 4), round(p.location[1], 4), p.handle_type) for p in nodes["curve"].mapping.curves[3].points]
    check(
        "a curve's points",
        points == [(0.0, 0.0, "AUTO"), (0.5, 0.8, "VECTOR"), (1.0, 1.0, "AUTO")],
        points,
    )
    check(
        "a constant's value",
        abs(nodes["number"].outputs[0].default_value - 0.37) < 1e-6
        and near(list(nodes["tint"].outputs[0].default_value), [0.1, 0.2, 0.3, 1.0]),
    )
    check(
        "a node's settings",
        (nodes["over"].data_type, nodes["over"].blend_type) == ("RGBA", "MULTIPLY")
        and (nodes["math"].operation, nodes["math"].use_clamp, nodes["math"].mute) == ("MULTIPLY_ADD", True, True)
        and nodes["mapping"].vector_type == "TEXTURE"
        and (nodes["albedo"].extension, nodes["albedo"].interpolation) == ("CLIP", "Closest")
        and nodes["surface"].subsurface_method == "BURLEY",
    )
    check(
        "values on sockets that share a name stay on their own socket",
        abs(nodes["math"].inputs[1].default_value - 3.0) < 1e-6
        and abs(nodes["math"].inputs[2].default_value - 0.125) < 1e-6
        and abs(socket(nodes["over"].inputs, "Factor_Float").default_value - 0.25) < 1e-6,
    )
    check(
        "unlinked values",
        abs(nodes["surface"].inputs["Coat Weight"].default_value - 0.5) < 1e-6
        and near(list(nodes["mapping"].inputs["Scale"].default_value), [2.0, 3.0, 1.0])
        and abs(nodes["wear"].inputs["Amount"].default_value - 0.6) < 1e-6,
    )
    check(
        "links land on the socket they named",
        socket(nodes["over"].inputs, "A_Color").links[0].from_node.name == "albedo"
        and socket(nodes["over"].inputs, "B_Color").links[0].from_node.name == "decal"
        and [link.from_node.name for link in nodes["surface"].inputs["Emission Color"].links] == ["wear"]
        and [link.from_node.name for link in nodes["surface"].inputs["Sheen Tint"].links] == ["wear_again"]
        and len(rebuilt.node_tree.links) == len(source.node_tree.links),
        f"{len(rebuilt.node_tree.links)} vs {len(source.node_tree.links)}",
    )
    check(
        "a label and the frame a node sits in",
        nodes["albedo"].label == "the hull"
        and nodes["albedo"].parent is not None
        and nodes["albedo"].parent.name == "notes"
        and nodes["notes"].label == "base color",
    )
    inner = nodes["wear"].node_tree
    check(
        "a group's own tree",
        inner is not None
        and inner.name == "Wear"
        and inner is not source.node_tree.nodes["wear"].node_tree
        and {"in", "out", "grime", "scale"} <= set(inner.nodes.keys())
        and len(inner.links) == 3
        and inner.nodes["grime"].image is not None,
        (inner.name, sorted(inner.nodes.keys()), len(inner.links)) if inner else None,
    )
    shown = [
        (i.name, i.item_type, getattr(i, "in_out", ""), i.parent.name if i.parent.index >= 0 else "")
        for i in (inner.interface.items_tree if inner else ())
    ]
    gain = next((i for i in (inner.interface.items_tree if inner else ()) if i.name == "Gain"), None)
    check(
        "a group's interface: its sockets, a panel and what sits in it",
        shown
        == [
            (i.name, i.item_type, getattr(i, "in_out", ""), i.parent.name if i.parent.index >= 0 else "")
            for i in source.node_tree.nodes["wear"].node_tree.interface.items_tree
        ]
        and ("Gain", "SOCKET", "INPUT", "Tuning") in shown
        and gain is not None
        and (gain.min_value, gain.max_value, gain.default_value) == (0.0, 4.0, 2.0),
        shown,
    )
    check(
        "two nodes of one group share the group that is built",
        nodes["wear_again"].node_tree is inner and abs(nodes["wear_again"].inputs["Gain"].default_value - 3.5) < 1e-6,
    )
    tiled = nodes["tiles"].image
    check(
        "a tiled image",
        tiled is not None
        and tiled.source == "TILED"
        and sorted(t.number for t in tiled.tiles) == [1001, 1002]
        and tiled.colorspace_settings.name == "Non-Color",
        (tiled.source, [t.number for t in tiled.tiles]) if tiled else None,
    )
    check(
        "the material's own settings and custom properties",
        rebuilt.use_backface_culling is True
        and near(list(rebuilt.diffuse_color), [0.2, 0.4, 0.6, 1.0])
        and rebuilt.get("owner") == "art"
        and rebuilt.get("revision") == 7,
    )

    # ---- built on a fresh texture set -------------------------------------
    fresh = [
        png("Hull_BaseColor.png", "fresh"),
        png("Stripe_BaseColor.png", "fresh"),
        png("Hull_Roughness.png", "fresh"),
        png("Hull_Emissive.png", "fresh"),
    ]
    rebound = btk.restore_material(json.loads(json.dumps(document)), name="AuditFresh", textures=fresh)
    names = {
        node.name: os.path.basename(bpy.path.abspath(node.image.filepath)) if node.image else None
        for node in rebound.node_tree.nodes
        if node.bl_idname == "ShaderNodeTexImage"
    }
    check(
        "two images of one map type take two files, in order",
        (names.get("albedo"), names.get("decal")) == ("Hull_BaseColor.png", "Stripe_BaseColor.png"),
        names,
    )
    check(
        "an image keeps the color space the template stated",
        rebound.node_tree.nodes["tiles"].image is not None
        and rebound.node_tree.nodes["tiles"].image.colorspace_settings.name == "Non-Color"
        and names.get("tiles") == "Hull_Roughness.png",
        names,
    )
    grime = rebound.node_tree.nodes["wear"].node_tree.nodes["grime"]
    check(
        "an image inside a group is rebound too",
        grime.image is not None and os.path.basename(bpy.path.abspath(grime.image.filepath)) == "Hull_Emissive.png",
    )
    tile_set = [png("Deck_Roughness.1001.png", "tiled"), png("Deck_Roughness.1002.png", "tiled")]
    tiled_again = btk.restore_material(json.loads(json.dumps(document)), name="AuditTiled", textures=tile_set)
    deck = tiled_again.node_tree.nodes["tiles"].image
    check(
        "an image that was tiled takes a fresh tile set whole",
        deck is not None and deck.source == "TILED" and sorted(t.number for t in deck.tiles) == [1001, 1002],
        (deck.source, [t.number for t in deck.tiles]) if deck else None,
    )
    check(
        "and stays one image on a lone fresh file",
        rebound.node_tree.nodes["tiles"].image.source == "FILE",
        rebound.node_tree.nodes["tiles"].image.source,
    )
    bare = btk.restore_material(document, name="AuditBare", textures=[])
    check(
        "with no texture an image node is left unbound",
        all(n.image is None for n in bare.node_tree.nodes if n.bl_idname == "ShaderNodeTexImage"),
    )

    # ---- what a build refuses, and what it leaves out ----------------------
    try:
        btk.restore_material(dict(document, version=ptk.MaterialGraph.VERSION + 1), name="AuditLater")
        refused = False
    except ValueError:
        refused = True
    check("a document of another version is refused", refused)

    said = []

    class _Capture(logging.Handler):
        def emit(self, record):
            said.append(record.getMessage())

    log = logging.getLogger("btk_shader_templates_check")
    log.setLevel(logging.INFO)
    log.propagate = False
    log.addHandler(_Capture())

    unknown = json.loads(json.dumps(document))
    unknown["nodes"].append({"id": "later", "type": "ShaderNodeOfALaterBlender"})
    unknown["links"].append({"source": "later", "output": "Color", "target": "surface", "input": "Sheen Tint"})
    partial = GraphRestorer.restore(unknown, name="AuditPartial", logger=log)
    check(
        "a node type this Blender lacks is left out and said; the rest is built",
        "later" not in partial.node_tree.nodes
        and "surface" in partial.node_tree.nodes
        and any("ShaderNodeOfALaterBlender" in line for line in said),
        said,
    )

    # ---- the older form is still read --------------------------------------
    older = btk.restore_material(json.loads(json.dumps(OLDER_FORM)), name="OlderForm", textures=fresh)
    older_nodes = older.node_tree.nodes
    surface = next((n for n in older_nodes if n.bl_idname == "ShaderNodeBsdfPrincipled"), None)
    image = next((n for n in older_nodes if n.bl_idname == "ShaderNodeTexImage"), None)
    check(
        "a template of the older form still builds",
        surface is not None
        and image is not None
        and abs(surface.inputs[1].default_value - 0.75) < 1e-6
        and surface.inputs[0].is_linked
        and image.extension == "CLIP"
        and image.image is not None
        and os.path.basename(bpy.path.abspath(image.image.filepath)) == "Hull_BaseColor.png"
        and len(older.node_tree.links) == 2,
    )
    shorthand = btk.restore_material({"params": {"Metallic": 1.0, "Roughness": 0.2}}, name="Shorthand")
    principled = next((n for n in shorthand.node_tree.nodes if n.bl_idname == "ShaderNodeBsdfPrincipled"), None)
    check(
        "the parameter shorthand still builds a Principled",
        principled is not None and abs(principled.inputs["Metallic"].default_value - 1.0) < 1e-6,
    )

    # ---- ShaderTemplates: the saved file -----------------------------------
    bpy.ops.mesh.primitive_cube_add()
    carrier = bpy.context.active_object
    btk.assign_mat([carrier], source)
    path = os.path.join(folder, "user", "Audit Template.json")
    btk.ShaderTemplates.save_template([carrier], path, logger=log)
    with open(path, encoding="utf-8") as handle:
        saved = json.load(handle)
    current = btk.serialize_material(source)
    check(
        "save_template writes the document",
        ptk.MaterialGraph.problems(saved) == [] and ptk.MaterialGraph.diff(current, saved) == [],
        ptk.MaterialGraph.diff(current, saved)[:4],
    )
    btk.CoreUtils.select([carrier])
    built = btk.ShaderTemplates.restore_template(path, texture_paths=fresh, logger=log)
    made = next(iter(built.values()), None)
    # A lone fresh file is one image, and the group's name is taken in this file.
    lost = [
        line
        for line in (ptk.MaterialGraph.diff(dict(current, name=made.name), btk.serialize_material(made)) if made else ())
        if not line.startswith("tiles.image.tiles") and "/name:" not in line
    ]
    check(
        "restore_template builds it and assigns it to the selection",
        made is not None and carrier.active_material == made and made.name.startswith("Audit Template") and lost == [],
        lost[:6],
    )
    later = os.path.join(folder, "user", "Later.json")
    with open(later, "w", encoding="utf-8") as handle:
        json.dump(dict(document, version=ptk.MaterialGraph.VERSION + 1), handle)
    said.clear()
    check(
        "restore_template of a document it cannot read builds nothing and says why",
        btk.ShaderTemplates.restore_template(later, logger=log) == {} and any("version" in line for line in said),
        said,
    )
    check(
        "the public method is the collector's",
        GraphCollector.collect(source) == btk.serialize_material(source),
    )

except Exception as e:
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())
finally:
    if store is not None:
        store.cleanup()

ok = all(line.startswith("OK") for line in lines)
print("\n===SHADER-TEMPLATES===")
print("\n".join(lines))
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
