# The material readers the Maya-side conversion scripts share (Maya -> Blender pull).
#
# Not a script of its own: ``MayaSceneImport.render_script`` places this text in
# each conversion template where the template names it, so the FBX and the USD
# scripts hold one text. It uses what the script it is placed in defines (``os``,
# ``sys``, ``EXTRA_SYS_PATH``, ``STINGRAY_SHADER_TYPES``, ``STINGRAY_TEX_SLOTS``,
# ``_plug_source``).
#
# A material is read by the one walk every reader shares (``pythontk.MaterialWalk``,
# the walk mayatk's ``MatManifest.reading`` runs): this text only LISTS a
# material's nodes and links in Maya's own commands, with nothing read into them,
# and hands the listing to the walk. It never loads mayatk's reader -- the
# conversion's mayapy may hold another version of it, or none -- and the listing is
# held to mayatk's by the corpus both are run over (``m3trik/tests/material_corpus``).
import re


def _parent_pythontk():
    """The parent's pythontk (the walk the readers share), or None, said in a
    printed line.

    Its root (``EXTRA_SYS_PATH``) leads ``sys.path`` only while pythontk is
    imported: where the toolkit is installed into Blender's Python that root is
    a whole site-packages of another Python, and left in place its binary
    modules would shadow this interpreter's own for the rest of the
    conversion. pythontk needs nothing but itself, and loads its own modules
    by its own path."""
    added = [e for e in (EXTRA_SYS_PATH or []) if e and e not in sys.path]
    sys.path[:0] = added
    try:
        import pythontk

        return pythontk
    except Exception as error:  # noqa: BLE001 -- degrade, never fail the conversion
        print("materials: pythontk unavailable ({}); no channel is stated.".format(error))
        return None
    finally:
        for entry in added:
            sys.path.remove(entry)


def _resolved_file(cmds, file_node):
    """Absolute path of a file node's texture, workspace-resolved; None if absent."""
    try:
        path = cmds.getAttr(f"{file_node}.fileTextureName")
    except Exception:
        return None
    if not path:
        return None
    if not os.path.isfile(path):
        try:
            expanded = cmds.workspace(expandName=path)
            if os.path.isfile(expanded):
                path = expanded
        except Exception:
            pass
    return os.path.abspath(path) if os.path.isfile(path) else None


def _material_files(cmds, mat, node_type):
    """The texture files feeding *mat* -- the payload FBX cannot carry.

    Stingray reads its declared TEX_* slots (history would drag in the env/BRDF
    plumbing); the surface family walks history (user-built networks are free-form).
    """
    files = []
    if node_type in STINGRAY_SHADER_TYPES:
        for slot in STINGRAY_TEX_SLOTS:
            src = _plug_source(cmds, f"{mat}.{slot}")
            if src:
                path = _resolved_file(cmds, src.split(".")[0])
                if path:
                    files.append(path)
    else:
        for node in cmds.listHistory(mat) or []:
            try:
                if cmds.nodeType(node) == "file":
                    path = _resolved_file(cmds, node)
                    if path:
                        files.append(path)
            except Exception:
                continue
    return sorted(set(files), key=files.index)


# Maya's node types in the walk's terms (``pythontk.MaterialWalk.graph``): what
# each is, and its plugs by the walk's names. A copy of mayatk's
# ``MatManifest.NODE_TABLE``, held equal under test (the corpus run).
#
# Nodes that hand on what they are given, by the input and the outputs that do it.
_PASS_NODES = {
    "gammaCorrect": ("value", ("outValue",)),
    "luminance": ("value", ("outValue",)),
    "clamp": ("input", ("output",)),
    "colorCorrect": ("inColor", ("outColor",)),
    "aiColorCorrect": ("input", ("outColor",)),
    "remapHsv": ("color", ("outColor",)),
    "remapColor": ("color", ("outColor",)),
    "remapValue": ("inputValue", ("outValue", "outColor")),
    "projection": ("image", ("outColor",)),
    "stencil": ("image", ("outColor",)),
}
# The row standardSurface and aiStandardSurface share.
_SURFACE_ROW = {
    "kind": "shader",
    "inputs": {
        "baseColor": "baseColor",
        "emissionColor": "emission",
        "specularColor": "specular",
        "specularRoughness": "roughness",
        "metalness": "metallic",
        "opacity": "opacity",
        "normalCamera": "normal",
        "diffuseRoughness": "diffuseRoughness",
        "specular": "specularWeight",
        "specularAnisotropy": "anisotropy",
        "transmission": "transmission",
        "transmissionColor": "transmissionColor",
        "subsurface": "subsurface",
        "subsurfaceColor": "subsurfaceColor",
        "subsurfaceScale": "subsurfaceRadius",
        "coat": "coat",
        "coatColor": "coatColor",
        "coatRoughness": "coatRoughness",
        "coatNormal": "coatNormal",
        "sheen": "sheen",
        "sheenColor": "sheenColor",
        "sheenRoughness": "sheenRoughness",
        # Where an engine parks a packed image for an FBX writer: no map of
        # the material (an input listed with no channel is set aside).
        "Metallic_Smoothness_Map": None,
        "ORM_Map": None,
        "MSAO_Map": None,
    },
    "plain": {
        "roughness": "r",
        "metallic": "r",
        "diffuseRoughness": "r",
        "specularWeight": "r",
        "anisotropy": "r",
        "transmission": "r",
        "subsurface": "r",
        "subsurfaceRadius": "r",
        "coat": "r",
        "coatRoughness": "r",
        "sheen": "r",
        "sheenRoughness": "r",
    },
    # The attributes that hold the values a reading states beside its maps
    # (its ``props``), by each value's name.
    "values": {
        "baseColor": "base_color",
        "base": "base_weight",
        "metalness": "metallic",
        "specularRoughness": "roughness",
        "emissionColor": "emission_color",
        "emission": "emission_weight",
        "opacity": "opacity",
        "transmission": "transmission",
        "specular": "specular_weight",
        "specularColor": "specular_color",
        "specularIOR": "specular_ior",
        "coat": "coat_weight",
        "coatColor": "coat_color",
        "coatRoughness": "coat_roughness",
        "coatIOR": "coat_ior",
    },
}
_NODE_TABLE = {
    "file": {
        "kind": "image",
        "outputs": {
            "outColor": "rgb",
            "outColorR": "r",
            "outColorG": "g",
            "outColorB": "b",
            "outAlpha": {
                "by": "alphaIsLuminance",
                "when": {"True": "rgb"},
                "else": "a",
            },
            "outTransparency": {
                "by": "alphaIsLuminance",
                "when": {"True": {"name": "rgb", "invert": True}},
                "else": {"name": "a", "invert": True},
            },
        },
        # Read as data, not as color: what tells an occlusion multiplied into
        # the base color from the color image beside it.
        "data": {"by": "colorspace", "when": {"Raw": True}},
    },
    "reverse": {
        "kind": "invert",
        "inputs": {"input": "in"},
        "outputs": {"output": "out"},
    },
    "bump2d": {
        "kind": {
            "by": "bumpInterp",
            "when": {"1": "normal_map", "2": "normal_map"},
            "else": "bump",
        },
        "inputs": {"bumpValue": "in", "normalCamera": "normal"},
        "outputs": {"outNormal": "out"},
    },
    "aiNormalMap": {
        "kind": "normal_map",
        "inputs": {"input": "in"},
        "outputs": {"outValue": "out"},
    },
    "blendColors": {
        "kind": "mix",
        "inputs": {"color1": "a", "color2": "b", "blender": "factor"},
        "outputs": {"output": "out"},
    },
    "multiplyDivide": {
        "kind": {"by": "operation", "when": {"1": "multiply"}},
        "inputs": {"input1": "a", "input2": "b"},
        "outputs": {"output": "out"},
        # What its inputs hold: the color under an occlusion multiplied into
        # the base color is the base color's value.
        "values": {"input1": "a", "input2": "b"},
    },
    # Arnold's own multiply, by which the Arnold bridge gives its shader the
    # occlusion.
    "aiMultiply": {
        "kind": "multiply",
        "inputs": {"input1": "a", "input2": "b"},
        "outputs": {"outColor": "out"},
        "values": {"input1": "a", "input2": "b"},
    },
    **{
        node_type: {
            "kind": "pass",
            "inputs": {taken: "in"},
            "outputs": {given: "out" for given in gives},
        }
        for node_type, (taken, gives) in _PASS_NODES.items()
    },
    "lambert": {
        "kind": "shader",
        "inputs": {
            "color": "baseColor",
            "incandescence": "emission",
            "transparency": {"name": "opacity", "invert": True},
            "normalCamera": "normal",
        },
        "plain": {},
    },
    "blinn": {
        "kind": "shader",
        "inputs": {
            "color": "baseColor",
            "incandescence": "emission",
            "specularColor": "specular",
            "eccentricity": "roughness",
            "transparency": {"name": "opacity", "invert": True},
            "normalCamera": "normal",
        },
        "plain": {"roughness": "r"},
    },
    "phong": {
        "kind": "shader",
        "inputs": {
            "color": "baseColor",
            "incandescence": "emission",
            "specularColor": "specular",
            "cosinePower": "roughness",
            "transparency": {"name": "opacity", "invert": True},
            "normalCamera": "normal",
        },
        "plain": {"roughness": "r"},
    },
    "phongE": {
        "kind": "shader",
        "inputs": {
            "color": "baseColor",
            "incandescence": "emission",
            "specularColor": "specular",
            "roughness": "roughness",
            "transparency": {"name": "opacity", "invert": True},
            "normalCamera": "normal",
        },
        "plain": {"roughness": "r"},
    },
    "aiStandardSurface": _SURFACE_ROW,
    "standardSurface": _SURFACE_ROW,
    "StingrayPBS": {
        "kind": "shader",
        "inputs": {
            # With ``use_opacity_map`` at 1 its opacity is the color map's
            # alpha, and its own opacity slots are passed by.
            "TEX_color_map": [
                "baseColor",
                {
                    "by": "use_opacity_map",
                    "when": {"1": {"name": "opacity", "output": "a"}},
                },
            ],
            "TEX_emissive_map": "emission",
            "TEX_roughness_map": "roughness",
            "TEX_metallic_map": "metallic",
            "opacity": {
                "by": "use_opacity_map",
                "when": {"1": None},
                "else": "opacity",
            },
            "TEX_normal_map": "normal",
            "TEX_ao_map": "ambientOcclusion",
            "TEX_mask_map": {
                "by": "use_opacity_map",
                "when": {"1": None},
                "else": "opacity",
            },
            # The graph's own lighting lookups.
            "TEX_global_diffuse_cube": None,
            "TEX_global_specular_cube": None,
            "TEX_brdf_lut": None,
        },
        "plain": {
            "roughness": "r",
            "metallic": "r",
            "ambientOcclusion": "r",
            "opacity": "r",
        },
        # Its graph's uniforms, never a sampler.
        "values": {
            "base_color": "base_color",
            "metallic": "metallic",
            "roughness": "roughness",
            "emissive": "emission_color",
            "emissive_intensity": "emission_weight",
            "opacity": "opacity",
        },
    },
    "openPBRSurface": {
        "kind": "shader",
        "inputs": {
            "baseColor": "baseColor",
            "emissionColor": "emission",
            "specularColor": "specular",
            "specularRoughness": "roughness",
            "baseMetalness": "metallic",
            "geometryOpacity": "opacity",
            "geometryNormal": "normal",
            "baseDiffuseRoughness": "diffuseRoughness",
            "specularWeight": "specularWeight",
            "specularRoughnessAnisotropy": "anisotropy",
            "transmissionWeight": "transmission",
            "transmissionColor": "transmissionColor",
            "subsurfaceWeight": "subsurface",
            "subsurfaceColor": "subsurfaceColor",
            "subsurfaceRadius": "subsurfaceRadius",
            "coatWeight": "coat",
            "coatColor": "coatColor",
            "coatRoughness": "coatRoughness",
            "geometryCoatNormal": "coatNormal",
            "fuzzWeight": "sheen",
            "fuzzColor": "sheenColor",
            "fuzzRoughness": "sheenRoughness",
            "thinFilmWeight": "thinFilm",
            "thinFilmThickness": "thinFilmThickness",
            "normalCamera": "normal",
            "Metallic_Smoothness_Map": None,
            "ORM_Map": None,
            "MSAO_Map": None,
        },
        "plain": {
            "roughness": "r",
            "metallic": "r",
            "diffuseRoughness": "r",
            "specularWeight": "r",
            "anisotropy": "r",
            "transmission": "r",
            "subsurface": "r",
            "subsurfaceRadius": "r",
            "coat": "r",
            "coatRoughness": "r",
            "sheen": "r",
            "sheenRoughness": "r",
            "thinFilm": "r",
            "thinFilmThickness": "r",
        },
        "values": {
            "baseColor": "base_color",
            "baseWeight": "base_weight",
            "baseMetalness": "metallic",
            "specularRoughness": "roughness",
            "emissionColor": "emission_color",
            # In nits: Arnold renders 1000 of them as a Standard Surface's
            # emission weight of 1 (mayatk's ``ShaderAttributeMap.VALUE_SCALES``).
            "emissionLuminance": {"name": "emission_weight", "scale": 0.001},
            "geometryOpacity": "opacity",
            "transmissionWeight": "transmission",
            "specularWeight": "specular_weight",
            "specularColor": "specular_color",
            "specularIOR": "specular_ior",
            "coatWeight": "coat_weight",
            "coatColor": "coat_color",
            "coatRoughness": "coat_roughness",
            "coatIOR": "coat_ior",
        },
    },
    "surfaceShader": {
        "kind": "shader",
        "inputs": {
            "outColor": "baseColor",
            "outTransparency": {"name": "opacity", "invert": True},
        },
        "plain": {},
    },
    # mayaUsd's node: what Maya's USD import builds.
    "usdPreviewSurface": {
        "kind": "shader",
        "inputs": {
            "diffuseColor": "baseColor",
            "emissiveColor": "emission",
            "roughness": "roughness",
            "metallic": "metallic",
            "opacity": "opacity",
            "normal": "normal",
            "occlusion": "ambientOcclusion",
            "clearcoat": "coat",
            "clearcoatRoughness": "coatRoughness",
        },
        "plain": {
            "roughness": "r",
            "metallic": "r",
            "ambientOcclusion": "r",
            "coat": "r",
            "coatRoughness": "r",
        },
        "values": {
            "diffuseColor": "base_color",
            "metallic": "metallic",
            "roughness": "roughness",
            "emissiveColor": "emission_color",
            "opacity": "opacity",
            "clearcoat": "coat_weight",
            "clearcoatRoughness": "coat_roughness",
            "ior": "specular_ior",
        },
    },
}

# The plug types whose three children are one color's, or one vector's, components.
_COMPONENT_TYPES = ("float3", "double3")
# An element plug's index (``colorEntryList[2].colorR`` names ``colorR``).
_PLUG_INDEX = re.compile(r"\[\d+\]")


def _component(cmds, node, node_type, attr, known):
    """``[the plug, which component]`` where *attr* is one component of a
    three-part plug of *node* (``outColorG`` is ``["outColor", 1]``), else None.
    *known* keeps each answer by node type and attribute."""
    head, _, last = attr.rpartition(".")
    leaf = _PLUG_INDEX.sub("", last)
    key = (node_type, leaf)
    if key not in known:
        found = None
        try:
            parent = (cmds.attributeQuery(leaf, node=node, listParent=True) or [None])[0]
            if parent and (
                cmds.attributeQuery(parent, node=node, attributeType=True)
                in _COMPONENT_TYPES
            ):
                children = cmds.attributeQuery(parent, node=node, listChildren=True)
                found = (parent, (children or []).index(leaf))
        except (RuntimeError, ValueError):
            found = None
        known[key] = found
    if known[key] is None:
        return None
    parent, index = known[key]
    return [f"{head}.{parent}" if head else parent, index]


def _image_file(cmds, file_node):
    """A file node's image as a reading states it: its texture on this machine
    (``_resolved_file``; one not on disk as the node spells it), a tile set by
    its pattern (``<UDIM>``) in that folder. None for a node that names none."""
    path = _resolved_file(cmds, file_node)
    pattern = ""
    try:
        if not path:
            path = cmds.getAttr(f"{file_node}.fileTextureName") or None
        if cmds.getAttr(f"{file_node}.uvTilingMode"):
            pattern = cmds.getAttr(f"{file_node}.computedFileTextureNamePattern") or ""
    except Exception:  # noqa: BLE001 -- a node with no tiling: its own file stands
        pass
    if path and _parent_pythontk().TiledPath.has_token(pattern):
        leaf = pattern.replace("\\", "/").rsplit("/", 1)[-1]
        path = os.path.join(os.path.dirname(path), leaf)
    return path


def _material_document(cmds, mat, asked):
    """*mat*'s network listed as the walk's capture form (a
    ``pythontk.MaterialGraph`` document that kept its files): each node behind
    *mat* by its name and type, with the values the table's choices follow
    (*asked*) where it has them, a file node by its image's file and the color
    space it is read in; each link by the plugs it joins, an end that is one
    component of a plug saying which.

    A plain listing: what a node IS, and which of its plugs is which, is the
    table's (``_NODE_TABLE``) and the walk's to say.
    """
    names = list(dict.fromkeys(cmds.listHistory(mat) or []))
    types = {name: cmds.nodeType(name) for name in names}
    known = {}
    nodes, links = [], []
    for name in names:
        entry = {"id": name, "type": types[name]}
        values = {
            attr: cmds.getAttr(f"{name}.{attr}")
            for attr in asked
            if cmds.attributeQuery(attr, node=name, exists=True)
        }
        if values:
            entry["values"] = values
        if types[name] == "file":
            path = _image_file(cmds, name)
            entry["image"] = {"file": path} if path else {}
            space = cmds.getAttr(f"{name}.colorSpace")
            if space:
                entry["image"]["colorspace"] = space
        nodes.append(entry)
        pairs = (
            cmds.listConnections(
                name,
                connections=True,
                plugs=True,
                source=False,
                destination=True,
                skipConversionNodes=True,
            )
            or []
        )
        for source, target in zip(pairs[0::2], pairs[1::2]):
            target_node, _, target_attr = target.partition(".")
            if target_node not in types:
                continue
            link = {
                "source": name,
                "output": source.partition(".")[2],
                "target": target_node,
                "input": target_attr,
            }
            for key, node, attr in (
                ("output_of", name, link["output"]),
                ("input_of", target_node, target_attr),
            ):
                part = _component(cmds, node, types[node], attr, known)
                if part:
                    link[key] = part
            links.append(link)
    return {"nodes": nodes, "links": links}


def _material_read(cmds, mat, node_type):
    """``(reading, {channel: its file node})`` of *mat*: a
    ``pythontk.MaterialReading``'s mapping (each image by the channel of its
    shader it drives and how it reaches it, and what no one image drives), and
    the node behind each map it states.

    None where it cannot be read, said in a printed line: pythontk -- the
    parent's own, on ``EXTRA_SYS_PATH`` -- cannot be imported, or the network
    cannot be listed. It never fails the conversion: the files still cross, and
    are placed by their names. A ShaderFX shader of either type is read by the
    StingrayPBS row; a shader the table has no row for reads as no maps.
    """
    ptk = _parent_pythontk()
    if ptk is None:
        return None
    try:
        MaterialWalk = ptk.MaterialWalk
        table = _NODE_TABLE
        if node_type in STINGRAY_SHADER_TYPES:
            table = dict(table, **{node_type: table["StingrayPBS"]})
        graph = {"nodes": [], "links": []}
        if node_type in table:
            document = _material_document(cmds, mat, MaterialWalk.asks(table))
            graph = MaterialWalk.graph(document, table, shader=mat)
        return MaterialWalk.read(graph, name=mat), MaterialWalk.images(graph)
    except Exception as error:  # noqa: BLE001 -- degrade, never fail the conversion
        print("materials: {} could not be read ({}); no channel is stated.".format(mat, error))
        return None


def _material_reading(cmds, mat, node_type):
    """*mat* as a ``pythontk.MaterialReading``'s mapping, or None where it cannot
    be read (``_material_read``)."""
    read = _material_read(cmds, mat, node_type)
    return read[0] if read else None


def _material_entry(cmds, mat, node_type, name, objects, files, carrier_material=None):
    """The manifest entry of the shader node *mat*, under *name*: its reading
    and what binds it (``pythontk.MaterialReading.entry``).

    Each map is stated by the channel it drives and how it reaches it (the
    output read, an inversion), its file spelled as ``_material_files`` spells
    one (workspace-resolved, a tile set by the tile its node holds); a map whose
    image is not on disk names it as this scene does. *files* are every
    file of the material: those no map states are the entry's ``files``, which
    the Blender side places by name. *carrier_material* is the material's name
    in the carrier file, stated where it is not *name*.

    Where the material cannot be read (``_material_read``) the entry is its
    files alone, all placed by name.
    """
    read = _material_read(cmds, mat, node_type)
    if not read:
        entry = {
            "name": name,
            "family": "pbr",
            "maps": [],
            "files": files,
            "objects": objects,
            "shader_type": node_type,
        }
        if carrier_material and carrier_material != name:
            entry["carrier_material"] = carrier_material
        return entry
    reading, file_nodes = read
    resolved = {
        stated["file"]: _resolved_file(cmds, file_nodes[stated["channel"]])
        for stated in reading["maps"]
    }
    return _parent_pythontk().MaterialReading.entry(
        dict(reading, name=name),
        files=files,
        spell=resolved.get,
        objects=objects,
        carrier_material=carrier_material,
        shader_type=node_type,
    )
