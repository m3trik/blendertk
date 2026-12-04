"""blendertk.mat_utils.mat_manifest headless test -- restore's opacity wiring.
Run: blender --background --factory-startup --python blendertk/tests/test_mat_manifest.py

Mirror of mayatk's ``test_mat_manifest`` opacity contract: opacity is the image's
ALPHA where it has one (never color-managed, so it never retags an image another
slot reads for color), and an image with no alpha drives opacity off its value as
data -- in either key order.
"""

import os
import struct
import sys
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
            "wire no input", [stated("ambientOcclusion", rgb), stated("baseColor", rgba)]
        )
        check(
            "wire: a channel the Principled BSDF has no input for is said, and the rest built",
            len(refused) == 1
            and refused[0].startswith("ambientOcclusion:")
            and "Principled" in refused[0]
            and same(read, [stated("baseColor", rgba)]),
            (refused, read),
        )
        mat, tree, refused, read = wired("wire scaled", [stated("roughness", rgb, scale=2.0, bias=0.5)])
        check(
            "wire: a scale and bias that is no inversion is said, and nothing built for it",
            len(refused) == 1 and refused[0].startswith("roughness:") and read["maps"] == [],
            (refused, read),
        )
        absent = os.path.join(work, "absent.png")
        mat, tree, refused, read = wired("wire absent", [stated("baseColor", absent)])
        check(
            "wire: an image that cannot be opened is said, by its file",
            len(refused) == 1 and "absent.png" in refused[0] and read["maps"] == [],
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
        check(
            "wire: a material with no Principled BSDF refuses every map",
            len(MatManifest.wire(bare, [stated("baseColor", rgb)])) == 1
            and len(MatManifest.wire(None, [stated("baseColor", rgb)])) == 1,
        )

        # --- builds: what wire builds on a shader, asked before a material is there ---
        principled = "ShaderNodeBsdfPrincipled"
        check(
            "builds: every map wire builds on a Principled BSDF",
            all(MatManifest.builds(principled, m) for maps in cases.values() for m in maps),
        )
        check(
            "builds: not a channel with no input, a read no node makes, a bent normal, another shader",
            not MatManifest.builds(principled, stated("ambientOcclusion", rgb))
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
