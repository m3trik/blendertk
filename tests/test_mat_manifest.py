"""blendertk.mat_utils.mat_manifest headless test -- restore's opacity wiring.
Run: blender --background --factory-startup --python blendertk/tests/test_mat_manifest.py

Mirror of mayatk's ``test_mat_manifest`` opacity contract: opacity is the image's
ALPHA where it has one (never color-managed, so it never retags an image another
slot reads for color), and an image with no alpha drives opacity off its value as
data -- in either key order.
"""

import os
import shutil
import struct
import sys
import tempfile
import traceback
import zlib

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


def png(path, alpha):
    """A real 8x8 PNG -- RGBA when *alpha*, else RGB (Blender reads its depth)."""

    def chunk(tag, data):
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    px = bytes((40, 200, 40)) + (b"\x80" if alpha else b"")
    raw = (b"\x00" + px * 8) * 8
    ihdr = struct.pack(">IIBBBBB", 8, 8, 8, 6 if alpha else 2, 0, 0, 0)
    with open(path, "wb") as fh:
        fh.write(
            b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(raw))
            + chunk(b"IEND", b"")
        )
    return path


try:
    import bpy
    import pythontk as ptk
    from blendertk.mat_utils._mat_utils import MatUtils
    from blendertk.mat_utils.mat_manifest import MatManifest

    def restore(name, slots):
        """A fresh material restored from *slots*; returns (material, count)."""
        for img in list(bpy.data.images):
            bpy.data.images.remove(img)
        mat = bpy.data.materials.new(name)
        MatUtils.get_node_tree(mat, create=True)
        count = MatManifest.restore(mat.name, {"materials": {mat.name: slots}})
        return mat, count

    def alpha_source(mat):
        """``(image name, output socket)`` linked into the Principled Alpha."""
        bsdf = next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
        link = next(
            (
                lk
                for lk in mat.node_tree.links
                if lk.to_node == bsdf and lk.to_socket.name == "Alpha"
            ),
            None,
        )
        if link is None:
            return None
        return (link.from_node.image.name, link.from_socket.name)

    with ptk.TempArtifacts.scoped("btk_mat_manifest") as tmp:
        work = tmp.dir_path()
        rgba = png(os.path.join(work, "cutout.png"), alpha=True)
        rgb = png(os.path.join(work, "opacity.png"), alpha=False)

        # A cutout: ONE image is the base color and, through its alpha, the
        # opacity. Restored opacity-last the image read as Non-Color, so the
        # base color was gamma-wrong; opacity-first it came out right.
        for order in (("baseColor", "opacity"), ("opacity", "baseColor")):
            mat, count = restore(f"cut_{order[0]}", {k: rgba for k in order})
            image = bpy.data.images["cutout.png"]
            check(
                f"cutout {order}: both slots restored",
                count == 2,
                count,
            )
            check(
                f"cutout {order}: opacity rides the image ALPHA",
                alpha_source(mat) == ("cutout.png", "Alpha"),
                alpha_source(mat),
            )
            check(
                f"cutout {order}: the shared image stays sRGB for its colour",
                image.colorspace_settings.name == "sRGB",
                image.colorspace_settings.name,
            )

        # No alpha channel: Blender's Alpha output is a constant 1, so wired
        # there the map connects and does nothing (mayatk enables
        # alphaIsLuminance for the same reason). Its value is the opacity.
        mat, count = restore("gray_opacity", {"opacity": rgb})
        image = bpy.data.images["opacity.png"]
        check(
            "alpha-less opacity map drives Alpha off its value",
            count == 1 and alpha_source(mat) == ("opacity.png", "Color"),
            alpha_source(mat),
        )
        check(
            "alpha-less opacity map reads as data (Non-Color)",
            image.colorspace_settings.name == "Non-Color",
            image.colorspace_settings.name,
        )

        # --- the reader: one walk of the graph (ptk.MaterialWalk), 2026-12-02 ---
        # The manifest, the delivery and the bridge read a material through it,
        # so a network one reads the others read.
        from blendertk.mat_utils.mat_manifest import _SLOT_SOCKETS

        def graphed(name):
            mat = bpy.data.materials.new(name)
            MatUtils.get_node_tree(mat, create=True)
            tree = mat.node_tree
            return mat, tree, next(n for n in tree.nodes if n.type == "BSDF_PRINCIPLED")

        def image_node(tree, path):
            node = tree.nodes.new("ShaderNodeTexImage")
            node.image = bpy.data.images.load(path, check_existing=True)
            return node

        mat, tree, bsdf = graphed("read_cutout")
        tex = image_node(tree, rgba)
        tree.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
        tree.links.new(tex.outputs["Alpha"], bsdf.inputs["Alpha"])
        reading = MatManifest.reading(mat)
        check(
            "reading: a cutout is its colour and its alpha, each stated",
            reading["maps"]
            == [
                {"channel": "baseColor", "file": os.path.normpath(rgba)},
                {"channel": "opacity", "file": os.path.normpath(rgba), "output": "a"},
            ],
            reading,
        )
        check(
            "reading: it is a valid ptk.MaterialReading",
            ptk.MaterialReading.check(reading) == [] and reading["name"] == mat.name,
            ptk.MaterialReading.check(reading),
        )

        # The Principled the material renders through, not the first in its
        # tree: a leftover one before it, and one reached through a mix.
        from blendertk.mat_utils._mat_utils import _MatUtilsInternal

        mat, tree, leftover = graphed("read_fed_second")
        fed = tree.nodes.new("ShaderNodeBsdfPrincipled")
        output = next(n for n in tree.nodes if n.type == "OUTPUT_MATERIAL")
        tree.links.new(fed.outputs[0], output.inputs["Surface"])
        tex = image_node(tree, rgb)
        tree.links.new(tex.outputs["Color"], fed.inputs["Base Color"])
        check(
            "reading: the Principled the output renders through is read, not the first in the tree",
            _MatUtilsInternal._principled_node(mat) == fed
            and MatManifest.reading(mat)["maps"] == [{"channel": "baseColor", "file": os.path.normpath(rgb)}],
            MatManifest.reading(mat),
        )
        mix = tree.nodes.new("ShaderNodeMixShader")
        clear = tree.nodes.new("ShaderNodeBsdfTransparent")
        tree.links.new(clear.outputs[0], mix.inputs[1])
        tree.links.new(fed.outputs[0], mix.inputs[2])
        tree.links.new(mix.outputs[0], output.inputs["Surface"])
        check(
            "reading: a Principled reached through a mix is the one read",
            _MatUtilsInternal._principled_node(mat) == fed,
            _MatUtilsInternal._principled_node(mat),
        )
        # An output that renders no Principled has none, though the tree holds
        # two (a leftover node is not read); with nothing wired to it yet, the
        # tree's first stands in.
        emit = tree.nodes.new("ShaderNodeEmission")
        tree.links.new(emit.outputs[0], output.inputs["Surface"])
        check(
            "reading: an output that renders an Emission has no Principled to read",
            _MatUtilsInternal._principled_node(mat) is None,
            _MatUtilsInternal._principled_node(mat),
        )
        # ...unless another output reads one: an export view beside the render
        # (a live shadow plane's), the pairing Blender's FBX exporter reads.
        view = tree.nodes.new("ShaderNodeOutputMaterial")
        tree.links.new(leftover.outputs[0], view.inputs["Surface"])
        output.is_active_output = True
        check(
            "reading: a Principled another output reads is the export view, read",
            not view.is_active_output and _MatUtilsInternal._principled_node(mat) == leftover,
            (view.is_active_output, _MatUtilsInternal._principled_node(mat)),
        )
        tree.nodes.remove(view)
        for link in list(output.inputs["Surface"].links):
            tree.links.remove(link)
        check(
            "reading: with nothing wired to the output yet, the tree's first Principled",
            _MatUtilsInternal._principled_node(mat) == leftover,
            _MatUtilsInternal._principled_node(mat),
        )

        mat, tree, bsdf = graphed("read_packed")
        orm = image_node(tree, rgb)
        split = tree.nodes.new("ShaderNodeSeparateColor")
        tree.links.new(orm.outputs["Color"], split.inputs["Color"])
        tree.links.new(split.outputs["Green"], bsdf.inputs["Roughness"])
        tree.links.new(split.outputs["Blue"], bsdf.inputs["Metallic"])
        check(
            "reading: a split image states the component each channel reads",
            MatManifest.reading(mat)["maps"]
            == [
                {"channel": "roughness", "file": os.path.normpath(rgb), "output": "g"},
                {"channel": "metallic", "file": os.path.normpath(rgb), "output": "b"},
            ],
            MatManifest.reading(mat),
        )
        check(
            "the manifest names the file of every channel the reading states",
            MatManifest._process_material(mat)
            == {"roughness": os.path.normpath(rgb), "metallic": os.path.normpath(rgb)},
            MatManifest._process_material(mat),
        )
        check(
            "each channel names the image node behind it",
            MatManifest._channel_image_nodes(mat) == {"roughness": orm, "metallic": orm},
            MatManifest._channel_image_nodes(mat),
        )
        split.mode = "HSV"
        hsv = MatManifest.reading(mat)
        check(
            "reading: a split in another mode is no component of the image, and is said",
            hsv["maps"] == [] and len(hsv.get("unread", [])) == 2,
            hsv,
        )

        mat, tree, bsdf = graphed("read_grouped")
        group = bpy.data.node_groups.new("read_group", "ShaderNodeTree")
        inner = image_node(group, rgb)
        out = group.nodes.new("NodeGroupOutput")
        group.interface.new_socket(name="Color", in_out="OUTPUT", socket_type="NodeSocketColor")
        group.links.new(inner.outputs["Color"], out.inputs[0])
        holder = tree.nodes.new("ShaderNodeGroup")
        holder.node_tree = group
        tree.links.new(holder.outputs[0], bsdf.inputs["Base Color"])
        check(
            "reading: an image inside a node group is read",
            MatManifest._process_material(mat) == {"baseColor": os.path.normpath(rgb)},
            MatManifest.reading(mat),
        )
        check(
            "an image inside a node group is found as its node",
            MatManifest._channel_image_nodes(mat) == {"baseColor": inner},
            MatManifest._channel_image_nodes(mat),
        )

        mat, tree, bsdf = graphed("read_partial_invert")
        tex = image_node(tree, rgb)
        invert = tree.nodes.new("ShaderNodeInvert")
        invert.inputs["Fac"].default_value = 0.5
        tree.links.new(tex.outputs["Color"], invert.inputs["Color"])
        tree.links.new(invert.outputs["Color"], bsdf.inputs["Roughness"])
        partial = MatManifest.reading(mat)
        check(
            "reading: a partial invert is no inversion a reading states, and is said",
            partial["maps"] == [] and any("roughness" in s for s in partial.get("unread", [])),
            partial,
        )

        mat, tree, bsdf = graphed("read_bumped")
        tex = image_node(tree, rgb)
        bump = tree.nodes.new("ShaderNodeBump")
        tree.links.new(tex.outputs["Color"], bump.inputs["Height"])
        tree.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
        bumped = MatManifest._process_material(mat)
        check(
            "a height map behind a Bump is the bump channel, never the normal",
            bumped == {"bump": os.path.normpath(rgb)},
            bumped,
        )
        target, _, _ = graphed("read_bumped_restored")
        restored = MatManifest.restore(
            target.name, {"materials": {mat.name: bumped}}, source_mat_name=mat.name
        )
        check(
            "a manifest's bump map is restored through a Bump node",
            restored == 1 and MatManifest._process_material(target) == bumped,
            MatManifest.reading(target),
        )

        # A Bump over a Normal Map (detail on a baked normal) is two maps.
        mat, tree, bsdf = graphed("read_detailed")
        under = image_node(tree, rgb)
        normal_map = tree.nodes.new("ShaderNodeNormalMap")
        height = image_node(tree, rgba)
        bump = tree.nodes.new("ShaderNodeBump")
        tree.links.new(under.outputs["Color"], normal_map.inputs["Color"])
        tree.links.new(normal_map.outputs["Normal"], bump.inputs["Normal"])
        tree.links.new(height.outputs["Color"], bump.inputs["Height"])
        tree.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
        detailed = MatManifest._process_material(mat)
        check(
            "a Bump over a Normal Map reads as both: the bump and the normal under it",
            detailed == {"bump": os.path.normpath(rgba), "normal": os.path.normpath(rgb)},
            MatManifest.reading(mat),
        )
        check(
            "a Bump over a Normal Map: each map is found as its node",
            MatManifest._channel_image_nodes(mat) == {"bump": height, "normal": under},
            MatManifest._channel_image_nodes(mat),
        )
        for first in ("bump", "normal"):
            ordered = {key: detailed.get(key) for key in sorted(detailed, key=lambda k: k != first)}
            target, _, _ = graphed(f"read_detailed_restored_{first}_first")
            restored = MatManifest.restore(
                target.name, {"materials": {mat.name: ordered}}, source_mat_name=mat.name
            )
            check(
                f"a bump and a normal map are restored one over the other ({first} first)",
                restored == 2 and MatManifest._process_material(target) == detailed,
                MatManifest.reading(target),
            )

        # --- the builder: a reading's maps built with nodes (MatManifest.wire) ---
        # What reading then states of the material is the maps it was given.
        inverted = {"scale": -1.0, "bias": 1.0}

        def stated(channel, path, **read):
            return dict({"channel": channel, "file": os.path.normpath(path)}, **read)

        def wired(name, maps):
            mat, tree, _ = graphed(name)
            return mat, tree, MatManifest.wire(mat, maps), MatManifest.reading(mat)

        def same(read, maps):
            by_channel = lambda m: m["channel"]  # noqa: E731
            return sorted(read["maps"], key=by_channel) == sorted(maps, key=by_channel)

        cases = {
            "whole images": [stated("baseColor", rgba), stated("roughness", rgb)],
            "the components of one packed image": [
                stated("roughness", rgb, output="g"),
                stated("metallic", rgb, output="b"),
            ],
            "an inversion": [stated("roughness", rgb, **inverted)],
            "a component inverted": [
                stated("metallic", rgba),
                stated("roughness", rgba, output="a", **inverted),
            ],
            "opacity from the alpha": [stated("baseColor", rgba), stated("opacity", rgba, output="a")],
            "opacity from the gray image": [stated("opacity", rgb)],
            "a normal map": [stated("normal", rgb)],
            "a bump listed before the normal map under it": [stated("bump", rgba), stated("normal", rgb)],
            "a map tiled, turned and moved, beside one that is not": [
                stated("baseColor", rgba, uv={"scale": [4.0, 2.0], "rotation": 30.0, "offset": [0.25, 0.1]}),
                stated("normal", rgb),
            ],
            "a map on another UV set, and one tiled there": [
                stated("baseColor", rgba),
                stated("emission", rgb, uv={"set": "map2"}),
                stated("normal", rgb, uv={"set": "map2", "scale": [2.0, 2.0]}),
            ],
            "one image tiled two ways": [
                stated("roughness", rgb, output="g", uv={"scale": [8.0, 8.0]}),
                stated("metallic", rgb, output="b"),
            ],
        }
        for label, maps in cases.items():
            mat, tree, refused, read = wired(f"wire {label}", maps)
            check(
                f"wire: {label} reads back as stated",
                refused == [] and same(read, maps) and "unread" not in read,
                (refused, read),
            )
            if label == "the components of one packed image":
                kinds = sorted(n.bl_idname for n in tree.nodes if n.bl_idname.startswith("ShaderNode"))
                check(
                    "wire: one image is one Image Texture node and one split",
                    kinds.count("ShaderNodeTexImage") == 1 and kinds.count("ShaderNodeSeparateColor") == 1,
                    kinds,
                )
            if label == "whole images":
                spaces = {
                    name: bpy.data.images[name].colorspace_settings.name
                    for name in ("cutout.png", "opacity.png")
                }
                check(
                    "wire: an image is read as color for a color channel, else as data",
                    spaces == {"cutout.png": "sRGB", "opacity.png": "Non-Color"},
                    spaces,
                )
        for order in (("baseColor", "roughness"), ("roughness", "baseColor")):
            # Nonsense, but an order must never decide it: the color wins.
            wired(f"wire shared {order[0]}", [stated(order[0], rgba), stated(order[1], rgba, output="g")])
            check(
                f"wire: an image a color channel reads stays color, whatever the order ({order[0]} first)",
                bpy.data.images["cutout.png"].colorspace_settings.name == "sRGB",
                bpy.data.images["cutout.png"].colorspace_settings.name,
            )

        mat, tree, refused, read = wired(
            "wire no input", [stated("displacement", rgb), stated("baseColor", rgba)]
        )
        check(
            "wire: a channel the Principled BSDF has no input for is said, and the rest built",
            len(refused) == 1
            and refused[0].startswith("displacement:")
            and "Principled" in refused[0]
            and same(read, [stated("baseColor", rgba)]),
            (refused, read),
        )
        # An occlusion has no input either, and was refused the same way: one
        # whose file no name places did not cross. It is multiplied into Base
        # Color, as the engine builds a named one (decided 2026-12-04).
        for first in ("baseColor", "ambientOcclusion"):
            maps = sorted(
                [stated("baseColor", rgba), stated("ambientOcclusion", rgb)],
                key=lambda m: m["channel"] != first,
            )
            mat, tree, refused, read = wired(f"wire occlusion {first} first", maps)
            check(
                f"wire: a stated occlusion is multiplied into Base Color ({first} first)",
                refused == []
                and same(read, maps)
                and "unread" not in read
                and sum(1 for n in tree.nodes if n.bl_idname in ("ShaderNodeMix", "ShaderNodeMixRGB")) == 1,
                (refused, read),
            )
        maps = [
            stated("baseColor", rgba),
            stated("roughness", rgb, output="g"),
            stated("metallic", rgb, output="b"),
            stated("ambientOcclusion", rgb, output="r"),
        ]
        mat, tree, refused, read = wired("wire packed occlusion", maps)
        check(
            "wire: a packed occlusion is wired from its component",
            refused == [] and same(read, maps) and "unread" not in read,
            (refused, read),
        )
        # An image the file already holds as color (Blender's load default):
        # the occlusion is told from the base color by being data, so its
        # image is read so (as wire sets every image it wires).
        loaded = MatManifest._find_or_load_image(os.path.normpath(rgb))
        loaded.colorspace_settings.name = "sRGB"
        maps = [stated("baseColor", rgba), stated("ambientOcclusion", rgb)]
        mat, tree, refused, read = wired("wire occlusion over a color image", maps)
        check(
            "wire: an occlusion whose image was loaded as color still reads back",
            refused == [] and same(read, maps) and loaded.colorspace_settings.name == "Non-Color",
            (refused, read, loaded.colorspace_settings.name),
        )
        mat, tree, refused, read = wired("wire occlusion alone", [stated("ambientOcclusion", rgb)])
        check(
            "wire: an occlusion alone is over white",
            refused == []
            and same(read, [stated("ambientOcclusion", rgb)])
            and [round(v, 6) for v in read["props"]["base_color"]] == [1.0, 1.0, 1.0],
            (refused, read),
        )
        mat, tree, refused, read = wired("wire scaled", [stated("roughness", rgb, scale=2.0, bias=0.5)])
        check(
            "wire: a scale and bias that is no inversion is said, and nothing built for it",
            len(refused) == 1 and refused[0].startswith("roughness:") and read["maps"] == [],
            (refused, read),
        )
        mat, tree, refused, read = wired("wire bent normal", [stated("normal", rgb, output="g")])
        check(
            "wire: a normal map is read whole, or not built",
            len(refused) == 1 and refused[0].startswith("normal:") and read["maps"] == [],
            (refused, read),
        )
        bare, tree, bsdf = graphed("wire_bare")
        tree.nodes.remove(bsdf)
        # 2026-12-07: a path with no file behind it was refused, so the receiving
        # material had nothing to relink.
        _gone = os.path.normpath("X:/missing/wired_Roughness.png")
        mat, tree, refused, read = wired("WIRE_GONE", [stated("roughness", _gone, output="g"), stated("metallic", _gone, output="b")])
        _held = [n.image for n in tree.nodes if n.type == "TEX_IMAGE"]
        check(
            "wire: an image that is not on disk is named all the same, once",
            refused == []
            and len(_held) == 1
            and (_held[0].source, os.path.normpath(_held[0].filepath)) == ("FILE", _gone)
            and not _held[0].has_data
            and _held[0].colorspace_settings.name == "Non-Color"
            and {(m["channel"], os.path.normpath(m["file"]), m.get("output")) for m in read["maps"]}
            == {("roughness", _gone, "g"), ("metallic", _gone, "b")},
            f"{refused} {_held} {read['maps']}",
        )
        # A cloud-only file downloads when it is opened, and naming one opened it: a
        # real scene's first hop waited 531 s on files nothing needed (2026-12-07).
        # No file is here to open, so opening one would raise.
        from unittest import mock

        from blendertk.mat_utils._mat_utils import _MatUtilsInternal as _Opener

        _cloud = os.path.normpath("X:/cloud/wired_Base_Color.png")
        with mock.patch.object(ptk.FileUtils, "is_cloud_placeholder", lambda path: "cloud" in str(path)):
            _first, _second = (_Opener._open_image(_cloud) for _ in range(2))
        check(
            "open: a cloud-only image is named and not read, once",
            _first == _second
            and (_first.source, os.path.normpath(_first.filepath)) == ("FILE", _cloud)
            and not _first.has_data,
            f"{_first} {_second}",
        )
        _again = wired("WIRE_GONE2", [stated("roughness", _gone)])[1]
        check(
            "wire: and a second material names the same image",
            [n.image for n in _again.nodes if n.type == "TEX_IMAGE"] == _held,
        )
        check(
            "wire: a material with no Principled BSDF refuses every map",
            len(MatManifest.wire(bare, [stated("baseColor", rgb)])) == 1
            and len(MatManifest.wire(None, [stated("baseColor", rgb)])) == 1,
        )

        # A stated map is as complete as the engine's: a set of tiles opened as the
        # one tile its statement names, and an emission map stood at the Principled
        # BSDF's own strength, 0 (2026-12-07).
        tile_dir = tempfile.mkdtemp(prefix="btk_tiles_")
        tiles = [os.path.join(tile_dir, f"rock_Base_Color.{tile}.png") for tile in (1001, 1002)]
        lone = os.path.join(tile_dir, "wall_Base_Color.1024.png")
        for file in (*tiles, lone):
            png(file, False)
        sets = []
        for name, file in (("wire tiles", tiles[0]), ("wire tiles again", tiles[1]), ("wire lone", lone)):
            mat, tree, refused, read = wired(name, [stated("baseColor", file), stated("emission", rgb)])
            sets.append([n.image for n in tree.nodes if n.bl_idname == "ShaderNodeTexImage"][0])
        check(
            "wire: one tile of a set opens the whole set, once; a lone numbered file stays one image",
            [(i.source, len(i.tiles)) for i in sets] == [("TILED", 2), ("TILED", 2), ("FILE", 1)]
            and sets[0] == sets[1],
            [(i.name, i.source, len(i.tiles)) for i in sets],
        )
        check(
            "wire: an emission map shines",
            read["props"]["emission_weight"] == 1.0,
            read["props"],
        )
        shutil.rmtree(tile_dir, ignore_errors=True)

        # --- builds: what wire builds on a shader, asked before a material is there ---
        principled = "ShaderNodeBsdfPrincipled"
        check(
            "builds: every map wire builds on a Principled BSDF",
            all(MatManifest.builds(principled, m) for maps in cases.values() for m in maps),
        )
        check(
            "builds: an occlusion, whole or a component, multiplied into Base Color",
            MatManifest.builds(principled, stated("ambientOcclusion", rgb))
            and MatManifest.builds(principled, stated("ambientOcclusion", rgb, output="g")),
        )
        check(
            "builds: not a channel with no input, a read no node makes, a bent normal, another shader",
            not MatManifest.builds(principled, stated("displacement", rgb))
            and not MatManifest.builds(principled, stated("roughness", rgb, scale=2.0, bias=0.5))
            and not MatManifest.builds(principled, stated("normal", rgb, output="g"))
            and not MatManifest.builds("ShaderNodeBsdfDiffuse", stated("baseColor", rgb)),
        )

        check(
            "a material with no Principled BSDF reads as no maps",
            MatManifest.reading(bpy.data.materials.new("read_bare"))["maps"] == [],
        )

        # --- values: read into the reading's props and set, by one row (2026-12-03) ---
        # Every value a hand-off carries, each off the Principled BSDF's default.
        PROPS = {
            "base_color": [0.2, 0.4, 0.6],
            "base_weight": 0.75,
            "metallic": 0.35,
            "roughness": 0.45,
            "emission_color": [1.0, 0.5, 0.25],
            "emission_weight": 2.0,
            "opacity": 0.5,
            "transmission": 0.15,
            "specular_weight": 0.65,
            "specular_color": [0.9, 0.8, 0.7],
            "specular_ior": 1.33,
            "coat_weight": 0.55,
            "coat_color": [0.6, 0.7, 0.8],
            "coat_roughness": 0.12,
            "coat_ior": 1.45,
        }

        def near(got, want, tolerance=1e-6):
            # A socket holds a 32-bit float.
            if sorted(got) != sorted(want):
                return False
            for name in want:
                a, b = list(ptk.make_iterable(got[name])), list(ptk.make_iterable(want[name]))
                if len(a) != len(b) or any(abs(x - y) > tolerance for x, y in zip(a, b)):
                    return False
            return True

        def new_material(name):
            made = bpy.data.materials.new(name)
            MatUtils.get_node_tree(made, create=True)
            return made, next(n for n in made.node_tree.nodes if n.bl_idname == "ShaderNodeBsdfPrincipled")

        plain, shader = new_material("val_plain")
        defaults = MatManifest.reading(plain).get("props") or {}
        check(
            "values: an untouched Principled BSDF states its defaults",
            near(
                {k: defaults.get(k) for k in ("base_color", "roughness", "emission_weight", "specular_weight", "coat_weight")},
                {"base_color": [0.8, 0.8, 0.8], "roughness": 0.5, "emission_weight": 0.0, "specular_weight": 1.0, "coat_weight": 0.0},
            ),
            defaults,
        )
        set_ = MatManifest.set_values(plain, PROPS)
        read_back = MatManifest.reading(plain)
        # A Principled BSDF has no base weight: the color it shows is the product.
        expected = dict({k: v for k, v in PROPS.items() if k != "base_weight"}, base_color=[0.15, 0.3, 0.45])
        check("values: a Principled BSDF states what it is set", near(read_back.get("props") or {}, expected), read_back.get("props"))
        check("values: the reading with them is a valid one", ptk.MaterialReading.check(read_back) == [], ptk.MaterialReading.check(read_back))
        check("values: each socket set is named", len(set_) == len(expected) and "Base Color" in set_, set_)
        check(
            "values: the level socket holds half of OpenPBR's weight",
            abs(shader.inputs["Specular IOR Level"].default_value - 0.325) < 1e-6,
            shader.inputs["Specular IOR Level"].default_value,
        )
        check(
            "values: a color keeps its socket's alpha",
            abs(shader.inputs["Base Color"].default_value[3] - 1.0) < 1e-6,
            list(shader.inputs["Base Color"].default_value),
        )

        mapped, shader = new_material("val_mapped")
        MatManifest.wire(mapped, [stated("baseColor", rgb), stated("roughness", rgb)])
        props = MatManifest.reading(mapped).get("props") or {}
        check(
            "values: one a map drives is not stated, and a weight stands beside the map",
            "base_color" not in props and "roughness" not in props and "emission_weight" in props,
            props,
        )
        set_ = MatManifest.set_values(mapped, PROPS)
        check(
            "values: one a map drives is not set",
            "Base Color" not in set_ and "Roughness" not in set_ and shader.inputs["Base Color"].is_linked,
            set_,
        )

        fed, shader = new_material("val_fed")
        noise = fed.node_tree.nodes.new("ShaderNodeTexNoise")
        fed.node_tree.links.new(noise.outputs["Fac"], shader.inputs["Roughness"])
        set_ = MatManifest.set_values(fed, PROPS)
        check(
            "values: a socket a node feeds is left as it is",
            "Roughness" not in set_ and shader.inputs["Roughness"].is_linked,
            set_,
        )
        bare, shader = new_material("val_bare")
        bare.node_tree.nodes.remove(shader)  # a new material holds one in some versions
        check(
            "values: a material with no Principled BSDF is set nothing, and states none",
            MatManifest.set_values(bare, PROPS) == [] and "props" not in MatManifest.reading(bare),
        )

        # ---- an occlusion multiplied into the base color -------------------
        # The Principled BSDF has no occlusion input: this toolkit's engine
        # gives it one by multiplying the occlusion into Base Color. Read back,
        # that left the base color unread ("two images mixed into one
        # channel"): the image Blender reads as data (Non-Color) is the
        # occlusion, the other the base color (2026-12-04).
        def occlusion_set(case):
            folder = os.path.join(work, "occ_" + case)
            return ptk.MaterialCorpus.write_images(ptk.MaterialCorpus.case(case), folder)

        def channels(reading):
            return {m["channel"]: (os.path.basename(m["file"]), m.get("output")) for m in reading["maps"]}

        loose = occlusion_set("occlusion_into_base_color")
        mat = MatUtils.create_pbr_material(list(loose.values()), name="occ_loose")
        reading = MatManifest.reading(mat)
        check(
            "occlusion: the engine's multiply reads back as base color and occlusion",
            channels(reading)
            == {
                "baseColor": ("T_Occluded_BaseColor.png", None),
                "ambientOcclusion": ("T_Occluded_AO.png", None),
            }
            and "unread" not in reading
            and ptk.MaterialReading.check(reading) == [],
            reading,
        )
        statement = ptk.MaterialFamilies.statement(reading)
        check(
            "occlusion: a delivery states both textures",
            os.path.basename(statement.get("baseColorTexture") or "") == "T_Occluded_BaseColor.png"
            and os.path.basename(statement.get("occlusionTexture") or "") == "T_Occluded_AO.png",
            statement,
        )

        packed = occlusion_set("packed_occlusion")
        mat = MatUtils.create_pbr_material(list(packed.values()), name="occ_packed")
        reading = MatManifest.reading(mat)
        check(
            "occlusion: a packed image's red reads back as the occlusion",
            channels(reading)
            == {
                "baseColor": ("T_Lit_BaseColor.png", None),
                "roughness": ("T_Lit_ORM.png", "g"),
                "metallic": ("T_Lit_ORM.png", "b"),
                "ambientOcclusion": ("T_Lit_ORM.png", "r"),
            }
            and "unread" not in reading,
            reading,
        )

        # A hand-off places by name what a name tells, then wires the rest: an
        # occlusion over the base color the engine placed, and a base color
        # under the occlusion it placed, never in its place.
        for placed, later in (("T_Occluded_BaseColor.png", "ambientOcclusion"), ("T_Occluded_AO.png", "baseColor")):
            mat = MatUtils.create_pbr_material([loose[placed]], name=f"occ_then_{later}")
            (other,) = (path for file, path in loose.items() if file != placed)
            refused = MatManifest.wire(mat, [{"channel": later, "file": os.path.normpath(other)}])
            reading = MatManifest.reading(mat)
            check(
                f"occlusion: {later} wired onto what the engine placed keeps both",
                refused == []
                and channels(reading)
                == {
                    "baseColor": ("T_Occluded_BaseColor.png", None),
                    "ambientOcclusion": ("T_Occluded_AO.png", None),
                }
                and "unread" not in reading,
                (refused, reading),
            )

        # A flat color under an occlusion: the color the surface shows is on
        # the multiply, the shader's own Base Color being fed. It is read
        # there and set there; it was not set (a fed socket is left as it
        # is), so a color crossed white and the occlusion image read back as
        # the base color map.
        mat = MatUtils.create_pbr_material([loose["T_Occluded_AO.png"]], name="occ_flat")
        reading = MatManifest.reading(mat)
        check(
            "occlusion: over no color image it is the occlusion alone, and the color is a value",
            channels(reading) == {"ambientOcclusion": ("T_Occluded_AO.png", None)}
            and (reading.get("props") or {}).get("base_color") == [1.0, 1.0, 1.0]
            and "unread" not in reading,
            reading,
        )
        set_ = MatManifest.set_values(mat, {"base_color": [0.2, 0.4, 0.6], "metallic": 0.35})
        shader = next(n for n in mat.node_tree.nodes if n.bl_idname == "ShaderNodeBsdfPrincipled")
        multiply = shader.inputs["Base Color"].links[0].from_node
        held = list(multiply.inputs["Color1"].default_value)
        check(
            "occlusion: the base color under it is set on the multiply",
            multiply.bl_idname == "ShaderNodeMixRGB"
            and all(abs(a - b) < 1e-6 for a, b in zip(held, (0.2, 0.4, 0.6)))
            and abs(held[3] - 1.0) < 1e-6
            and f"{multiply.name}.Color1" in set_
            and "Metallic" in set_,
            (set_, held),
        )
        after = MatManifest.reading(mat)
        check(
            "occlusion: and reads back as the value it was set",
            channels(after) == {"ambientOcclusion": ("T_Occluded_AO.png", None)}
            and all(abs(a - b) < 1e-6 for a, b in zip(after["props"]["base_color"], (0.2, 0.4, 0.6)))
            and abs(after["props"]["metallic"] - 0.35) < 1e-6,
            after,
        )
        mapped = MatUtils.create_pbr_material(list(loose.values()), name="occ_mapped")
        check(
            "occlusion: a base color a map drives under it is not set",
            MatManifest.set_values(mapped, {"base_color": [0.2, 0.4, 0.6]}) == [],
        )

        # Never by position: two images Blender reads alike are told by nothing.
        alike, shader = new_material("occ_alike")
        both = alike.node_tree.nodes.new("ShaderNodeMix")
        both.data_type, both.blend_type = "RGBA", "MULTIPLY"
        fed = {}
        for socket, file in (("A_Color", loose["T_Occluded_BaseColor.png"]), ("B_Color", rgb)):
            node = fed[socket] = alike.node_tree.nodes.new("ShaderNodeTexImage")
            node.image = bpy.data.images.load(file)
            node.image.colorspace_settings.name = "sRGB"
            alike.node_tree.links.new(node.outputs["Color"], next(i for i in both.inputs if i.identifier == socket))
        alike.node_tree.links.new(next(o for o in both.outputs if o.enabled), shader.inputs["Base Color"])
        reading = MatManifest.reading(alike)
        check(
            "occlusion: two color images multiplied stay unread",
            reading["maps"] == [] and any(line.startswith("baseColor") for line in reading.get("unread") or ()),
            reading,
        )
        # ... and a Mix node's color inputs are the same multiply.
        fed["B_Color"].image.colorspace_settings.name = "Non-Color"
        reading = MatManifest.reading(alike)
        check(
            "occlusion: a Mix node that multiplies reads the same way",
            sorted(channels(reading)) == ["ambientOcclusion", "baseColor"] and "unread" not in reading,
            reading,
        )
        table = MatManifest.NODE_TABLE
        check(
            "occlusion: the table reads a multiply, and an image's color space",
            table["ShaderNodeMix"]["kind"] == {"by": "blend_type", "when": {"MIX": "mix", "MULTIPLY": "multiply"}}
            and table["ShaderNodeMixRGB"]["kind"] == table["ShaderNodeMix"]["kind"]
            and table["ShaderNodeMix"]["values"] == {"A_Color": "a", "B_Color": "b"}
            and table["ShaderNodeMixRGB"]["values"] == {"Color1": "a", "Color2": "b"}
            and table["ShaderNodeTexImage"]["data"] == {"by": "colorspace", "when": {"Non-Color": True}},
            {k: table[k] for k in ("ShaderNodeMix", "ShaderNodeMixRGB", "ShaderNodeTexImage")},
        )

        row = MatManifest.NODE_TABLE["ShaderNodeBsdfPrincipled"].get("values") or {}
        named = {(answer["name"] if isinstance(answer, dict) else answer) for answer in row.values()}
        carried = set(ptk.MaterialFamilies.VALUE_CHANNELS["pbr"])
        check("values: the row names only values the family carries", named and named <= carried, named - carried)
        check(
            "values: a value with a channel is on that channel's sockets",
            all(
                (row.get(socket, {}).get("name") if isinstance(row.get(socket), dict) else row.get(socket)) == value
                for value, channel in ptk.MaterialFamilies.VALUE_CHANNELS["pbr"].items()
                for socket in _SLOT_SOCKETS.get(channel, ())
            ),
            row,
        )

        table = MatManifest.NODE_TABLE
        kinds = set(ptk.MaterialWalk.KINDS) | {ptk.MaterialWalk.GROUP_INPUT, ptk.MaterialWalk.GROUP_OUTPUT}
        stray = {
            node_type: entry["kind"]
            for node_type, entry in table.items()
            for kind in (
                list((entry["kind"].get("when") or {}).values())
                if isinstance(entry.get("kind"), dict)
                else [entry.get("kind")]
            )
            if kind not in kinds
        }
        check("the node table names only the walk's kinds", not stray, stray)
        shader_inputs = table["ShaderNodeBsdfPrincipled"]["inputs"]
        missing = {
            socket: channel
            for channel, sockets in _SLOT_SOCKETS.items()
            for socket in sockets
            if shader_inputs.get(socket) != channel
        }
        check("the node table's shader inputs are the manifest's socket table", not missing, missing)

except Exception as e:
    traceback.print_exc()
    check("test harness raised", False, repr(e))

passed = sum(1 for ln in lines if ln.startswith("OK"))
for ln in lines:
    print(ln)
result = "PASS" if all(ln.startswith("OK") for ln in lines) else "FAIL"
print(f"===RESULT: {result}=== ({passed}/{len(lines)})")
