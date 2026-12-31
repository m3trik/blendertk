# !/usr/bin/python
# coding=utf-8
"""Material-to-texture manifest for bridge workflows -- mirror of mayatk's ``mat_utils.mat_manifest``.

The Principled BSDF holds most of what a Maya shader does, so one socket map covers it; each
other surface shader (Diffuse, Glossy, Glass, ...) is a row of its own (:attr:`MatManifest.NODE_TABLE`),
and what a reading leaves out of a surface it says.

A material is read by the one walk every reader shares (``ptk.MaterialWalk``):
its graph is captured as data (``GraphCollector``), mapped onto the walk's form
by :attr:`MatManifest.NODE_TABLE`, and read into a ``ptk.MaterialReading``
(:meth:`MatManifest.reading`). The manifest, the delivery's record and the
bridge's hand-off are views of that reading, so a network one reads the others
read.

``import bpy`` is deferred into the methods so the module resolves headlessly (mirrors the rest
of blendertk); the Qt-only bridge slots that call this stay Qt-free too.
"""

from __future__ import annotations

import math
import re
from types import MappingProxyType
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Set, Tuple, Union

import pythontk as ptk

from blendertk.mat_utils._mat_utils import _PRINCIPLED_LOBES

# (slot key) -> the Principled-BSDF input socket's name. Keys are mayatk's
# ``ShaderAttrs`` fields, so a manifest crosses the bridge slot for slot -- the OpenPBR lobes
# included, taken from the Game Shader's Principled table so the two cannot drift.
# ``specular`` is the TINT (``Specular Tint``), as on Maya's surfaces; the level that
# ``Specular IOR Level`` holds is ``specularWeight``. Filed under ``specular``, a level map
# crossed into Maya's specular COLOR.
_SLOT_SOCKETS: Dict[str, str] = {
    "baseColor": "Base Color",
    "emission": "Emission Color",
    "roughness": "Roughness",
    "metallic": "Metallic",
    "opacity": "Alpha",
    "normal": "Normal",
    **_PRINCIPLED_LOBES,
}

# How a reading states an image stored in the .blend (``MatManifest.reading``).
_Stored = Union[bool, Callable[[Any], str]]

# Slots whose input is a tangent-space normal: restored through a Normal Map node.
_NORMAL_SLOTS = ("normal", "coatNormal")

# The sockets that hold a value a hand-off carries and that no slot is on (a
# strength and the indices of refraction), by the value's name in the ``pbr``
# family (``ptk.MaterialFamilies.VALUE_CHANNELS``).
_VALUE_SOCKETS: Dict[str, str] = {
    "Emission Strength": "emission_weight",
    "IOR": "specular_ior",
    "Coat IOR": "coat_ior",
    "Thin Film Thickness": "thin_film_thickness",
    "Thin Film IOR": "thin_film_ior",
}

# A value the Principled BSDF keeps in another unit than OpenPBR's, by what its
# number is multiplied by to state it. The specular level is half the weight:
# 0.5 is the neutral 4% reflectance where OpenPBR's weight is 1, and Blender's
# own export to OpenPBR doubles it. Every other value it holds as the family
# does: the emission strength is the weight (1 shows the emission color as it
# is), never OpenPBR's nits.
_VALUE_SCALES: Dict[str, float] = {"specular_weight": 2.0}


def _shader_values() -> Dict[str, Any]:
    """The Principled BSDF's sockets that hold a value a hand-off carries, as
    a row of the walk's table states them: a value with a channel on that
    channel's socket (:data:`_SLOT_SOCKETS`), the rest on
    :data:`_VALUE_SOCKETS`, and one in another unit with its scale."""
    held = {
        _SLOT_SOCKETS[channel]: value
        for value, channel in ptk.MaterialFamilies.VALUE_CHANNELS["pbr"].items()
        if channel in _SLOT_SOCKETS
    }
    held.update(_VALUE_SOCKETS)
    return {
        socket: {"name": value, "scale": _VALUE_SCALES[value]} if value in _VALUE_SCALES else value
        for socket, value in held.items()
    }

# A material's opacity, as the table names it on a shader that has no input for it: the
# factor of the Mix Shader that lays it over a Transparent BSDF, or under one.
_COVERS, _CLEARS = "Opacity", "Transparency"
_OVER = {
    "inputs": {_COVERS: "opacity", _CLEARS: {"name": "opacity", "invert": True}},
    "values": {_COVERS: "opacity", _CLEARS: {"name": "opacity", "form": "inverse"}},
}


def _plain_row(inputs: Mapping[str, Any], alone: Optional[Mapping[str, float]] = None, color_alone: bool = False, over: bool = True, **values: str) -> Dict[str, Any]:
    """The table's row of a shader that is one lobe of a surface: *inputs*, each socket by the
    channel it is (one that holds the inverse, as the walk states one), the value each channel
    has in the ``pbr`` family on the same socket; *values*, the sockets no channel is on
    (``IOR``); what it is by its type *alone*, no socket saying so; *color_alone*, whether no
    reading says how it spreads its color; and *over*, whether what lays it over a
    Transparent BSDF is its opacity."""
    named = {channel: value for value, channel in ptk.MaterialFamilies.VALUE_CHANNELS["pbr"].items() if channel}
    held: Dict[str, Any] = {}
    for socket, answer in inputs.items():
        channel = answer["name"] if isinstance(answer, Mapping) else answer
        if channel in named and channel not in _NORMAL_SLOTS:
            held[socket] = {"name": named[channel], "form": "inverse"} if isinstance(answer, Mapping) else named[channel]
    beside = _OVER if over else {"inputs": {}, "values": {}}
    return {
        "kind": "shader",
        "inputs": {**inputs, **beside["inputs"]},
        "values": {**held, **values, **beside["values"]},
        "alone": dict(alone or {}),
        "color_alone": color_alone,
    }


# Every shader of Blender's that is one lobe, as the Principled BSDF's terms have it.
_FACED = {"Color": "baseColor", "Normal": "normal"}
_ROUGH = {**_FACED, "Roughness": "roughness"}
_METAL, _CLEAR = {"metallic": 1.0, "specular_weight": 1.0}, {"transmission": 1.0, "specular_weight": 1.0}
_PLAIN_SHADERS: Dict[str, Dict[str, Any]] = {
    "ShaderNodeBsdfDiffuse": _plain_row(_FACED, {"specular_weight": 0.0}, Roughness="diffuse_roughness"),
    "ShaderNodeBsdfAnisotropic": _plain_row({**_ROUGH, "Anisotropy": "anisotropy"}, _METAL),  # the Glossy BSDF
    "ShaderNodeBsdfMetallic": _plain_row(
        {"Base Color": "baseColor", "Edge Tint": "specular", "Normal": "normal", "Roughness": "roughness", "Anisotropy": "anisotropy"},
        _METAL,
        **{"Thin Film Thickness": "thin_film_thickness", "Thin Film IOR": "thin_film_ior"},
    ),
    "ShaderNodeBsdfGlass": _plain_row(_ROUGH, _CLEAR, IOR="specular_ior", **{"Thin Film Thickness": "thin_film_thickness", "Thin Film IOR": "thin_film_ior"}),
    "ShaderNodeBsdfTransparent": _plain_row({"Color": "baseColor"}, {"opacity": 0.0, "specular_weight": 0.0}, over=False),
    "ShaderNodeEeveeSpecular": _plain_row(
        {
            "Base Color": "baseColor", "Roughness": "roughness", "Emissive Color": "emission", "Normal": "normal",
            "Transparency": {"name": "opacity", "invert": True}, "Clear Coat": "coat", "Clear Coat Roughness": "coatRoughness", "Clear Coat Normal": "coatNormal",
        },
        {"emission_weight": 1.0, "specular_weight": 1.0},
        over=False,
    ),
    "ShaderNodeBsdfRefraction": _plain_row(_ROUGH, _CLEAR, color_alone=True, IOR="specular_ior"),
    **{
        node_type: _plain_row(_FACED, {"specular_weight": 0.0}, color_alone=True)
        for node_type in ("ShaderNodeBsdfToon", "ShaderNodeBsdfTranslucent", "ShaderNodeSubsurfaceScattering", "ShaderNodeBsdfSheen")
    },
    **{node_type: _plain_row({"Color": "baseColor"}, {"specular_weight": 1.0}, color_alone=True) for node_type in ("ShaderNodeBsdfHair", "ShaderNodeBsdfHairPrincipled")},
}  # fmt: skip

# Nodes that hand on what they are given, by the input and output that do it: a
# reroute, and the corrections no reading states.
_PASS_NODES: Dict[str, Tuple[str, Tuple[str, ...]]] = {
    "NodeReroute": ("Input", ("Output",)),
    "ShaderNodeGamma": ("Color", ("Color",)),
    "ShaderNodeBrightContrast": ("Color", ("Color",)),
    "ShaderNodeHueSaturation": ("Color", ("Color",)),
    "ShaderNodeRGBCurve": ("Color", ("Color",)),
    "ShaderNodeValToRGB": ("Fac", ("Color", "Alpha")),
    "ShaderNodeClamp": ("Value", ("Result",)),
    "ShaderNodeMapRange": ("Value", ("Result",)),
}


class MatManifest(ptk.HelpMixin):
    """Builds and restores a material-to-texture manifest for bridge workflows.

    The output is a plain dict suitable for ``json.dump`` and consumption by external tools
    (Marmoset Toolbag, Substance Painter, Unreal, Unity, ...). Same manifest shape as mayatk's
    :class:`mayatk.mat_utils.mat_manifest.MatManifest` -- slot keys match
    :data:`_SLOT_SOCKETS` / mayatk's ``ShaderAttrs`` fields, plus ``bump`` for a
    height map behind a Bump node.
    """

    #: Blender's node types in the walk's terms (``ptk.MaterialWalk.graph``):
    #: what each is, and its sockets' identifiers by the walk's names. Plain
    #: data, so a script that runs where blendertk is not installed carries a
    #: copy of it, held equal under test. A Separate Color is a channel split
    #: in RGB alone; an Invert inverts at a factor of 1 alone; a Mix (or the
    #: legacy MixRGB) that mixes, and a Math node that thresholds
    #: (the cutout ``MatUtils`` builds), is its one image's map; so is a Mix
    #: that multiplies, but into Base Color: there the image Blender reads as
    #: data (``Non-Color``) is the occlusion the Principled BSDF has no input
    #: for, and what the multiply's other color input holds is the color under
    #: it (its ``values``). A Math node that multiplies, a Mix that does, or
    #: a Vector Math that scales or multiplies, times one number is its
    #: image's map with a gain: the number its other input holds, or what a
    #: Value node feeds it. One that multiplies and adds, right after an image, is that
    #: image's tint, as a Mix that multiplies it by a color is.
    #: The shader's ``values`` are the sockets that hold what a reading states
    #: of it beside its maps, read and set by this one row.
    NODE_TABLE: Dict[str, Dict[str, Any]] = {
        "ShaderNodeTexImage": {
            "kind": "image",
            "outputs": {"Color": "rgb", "Alpha": "a"},
            "data": {"by": "colorspace", "when": {"Non-Color": True}},
        },
        "ShaderNodeSeparateColor": {
            "kind": {"by": "mode", "when": {"RGB": "separate"}},
            "inputs": {"Color": "in"},
            "outputs": {"Red": "r", "Green": "g", "Blue": "b"},
        },
        "ShaderNodeSeparateRGB": {
            "kind": "separate",
            "inputs": {"Image": "in"},
            "outputs": {"R": "r", "G": "g", "B": "b"},
        },
        "ShaderNodeSeparateXYZ": {
            "kind": "separate",
            "inputs": {"Vector": "in"},
            "outputs": {"X": "r", "Y": "g", "Z": "b"},
        },
        "ShaderNodeInvert": {
            "kind": {"by": "Fac", "when": {"1.0": "invert"}},
            "inputs": {"Color": "in"},
            "outputs": {"Color": "out"},
        },
        "ShaderNodeNormalMap": {"kind": "normal_map", "inputs": {"Color": "in"}, "outputs": {"Normal": "out"}},
        "ShaderNodeBump": {
            "kind": "bump",
            "inputs": {"Height": "in", "Normal": "normal"},
            "outputs": {"Normal": "out"},
        },
        "ShaderNodeMix": {
            "kind": {"by": "blend_type", "when": {"MIX": "mix", "MULTIPLY": "multiply"}},
            "inputs": {
                "Factor_Float": "factor",
                "Factor_Vector": "factor",
                "A_Float": "a",
                "B_Float": "b",
                "A_Vector": "a",
                "B_Vector": "b",
                "A_Color": "a",
                "B_Color": "b",
            },
            "outputs": {"Result_Float": "out", "Result_Vector": "out", "Result_Color": "out"},
            "values": {"A_Color": "a", "B_Color": "b", "Factor_Float": "factor"},
        },
        "ShaderNodeMixRGB": {
            "kind": {"by": "blend_type", "when": {"MIX": "mix", "MULTIPLY": "multiply"}},
            "inputs": {"Fac": "factor", "Color1": "a", "Color2": "b"},
            "outputs": {"Color": "out"},
            "values": {"Color1": "a", "Color2": "b", "Fac": "factor"},
        },
        "ShaderNodeMath": {
            "kind": {"by": "operation", "when": {"MULTIPLY": "multiply", "MULTIPLY_ADD": "multiply_add", "GREATER_THAN": "mix"}},
            "inputs": {"Value": "a", "Value_001": "b", "Value_002": "c"},
            "outputs": {"Value": "out"},
            "values": {"Value": "a", "Value_001": "b", "Value_002": "c"},
        },
        "ShaderNodeVectorMath": {
            "kind": {"by": "operation", "when": {"SCALE": "multiply", "MULTIPLY": "multiply", "MULTIPLY_ADD": "multiply_add"}},
            "inputs": {"Vector": "a", "Vector_001": "b", "Vector_002": "c", "Scale": "b"},
            "outputs": {"Vector": "out"},
            "values": {"Vector": "a", "Vector_001": "b", "Vector_002": "c", "Scale": "b"},
        },
        "ShaderNodeValue": {"kind": "value", "outputs": {"Value": "out"}, "value": "Value"},
        "ShaderNodeRGB": {"kind": "value", "outputs": {"Color": "out"}, "value": "Color"},
        **{
            node_type: {"kind": "pass", "inputs": {taken: "in"}, "outputs": {given: "out" for given in gives}}
            for node_type, (taken, gives) in _PASS_NODES.items()
        },
        "NodeGroupInput": {"kind": ptk.MaterialWalk.GROUP_INPUT},
        "NodeGroupOutput": {"kind": ptk.MaterialWalk.GROUP_OUTPUT},
        "ShaderNodeBsdfPrincipled": {
            "kind": "shader",
            "inputs": {**{socket: channel for channel, socket in _SLOT_SOCKETS.items()}, **_OVER["inputs"]},
            "values": {**_shader_values(), **_OVER["values"]},
        },
        "ShaderNodeEmission": {  # the unlit model: a color as it is, over what is behind it
            "kind": "shader",
            "inputs": {"Color": "baseColor", **_OVER["inputs"]},
            "values": {"Color": "base_color", "Strength": "base_weight", **_OVER["values"]},
        },
        **_PLAIN_SHADERS,
    }
    PRINCIPLED, UNLIT = "ShaderNodeBsdfPrincipled", "ShaderNodeEmission"

    @classmethod
    def _shader(cls, mat, cut: bool = False) -> Tuple[Any, Dict[str, Any]]:
        """``(the shader node *mat* is read and built on, {an input of its row of
        :attr:`NODE_TABLE`: the socket that holds it})``: its Principled BSDF, else what its
        Material Output shows that has a row, a lit one before an Emission (Blender's unlit
        model), a Transparent BSDF last. One laid over a Transparent BSDF, or under one, by a
        Mix Shader has its opacity in the factor. ``(None, {})`` where it has none.

        Parameters:
            cut: Mix one that has no opacity of its own, and stands alone, with a Transparent
                BSDF, so that it has one to set.
        """
        from blendertk.mat_utils._mat_utils import MatUtils, _MatUtilsInternal

        shader, tree = _MatUtilsInternal._principled_node(mat), MatUtils.get_node_tree(mat)
        if shader is None:
            order = ("EMISSION", "BSDF_TRANSPARENT")
            told = [node for node in _MatUtilsInternal._rendered_shaders(tree) or () if (cls.NODE_TABLE.get(node.bl_idname) or {}).get("kind") == "shader"]
            shader = min(told, key=lambda node: order.index(node.type) + 1 if node.type in order else 0, default=None)
        if shader is None:
            return None, {}
        sockets = {socket.name: socket for socket in reversed(shader.inputs)}
        top = _MatUtilsInternal._tree_surface_node(tree)
        own = next((sockets[name] for name in cls._names(shader.bl_idname, "opacity") if name in sockets), None)
        if cut and own is None and top == shader and shader.type != "BSDF_TRANSPARENT":
            shows = top.outputs[0].links[0].to_socket
            over, clear = tree.nodes.new("ShaderNodeMixShader"), tree.nodes.new("ShaderNodeBsdfTransparent")
            over.inputs[0].default_value = 1.0
            for source, into in ((clear, over.inputs[1]), (top, over.inputs[2]), (over, shows)):
                tree.links.new(source.outputs[0], into)
            top = over
        mixed = [socket.links[0].from_node if socket.is_linked else None for socket in top.inputs[1:3]] if top is not None and top.type == "MIX_SHADER" else []
        other = next((node for node in mixed if node != shader), None)
        if shader in mixed and other is not None and other.type == "BSDF_TRANSPARENT" and (own is None or not own.is_linked and own.default_value == 1.0):
            sockets = {name: socket for name, socket in sockets.items() if socket != own}
            sockets[_COVERS if mixed[1] == shader else _CLEARS] = top.inputs[0]
        return shader, sockets

    @classmethod
    def _left(cls, mat, shader, sockets: Mapping[str, Any]) -> List[str]:
        """What of *mat*'s surface its reading, off *shader* and its *sockets*
        (:meth:`_shader`), states nothing of, a sentence each: a shader beside it, one there
        is no reading of, one whose color alone is read."""
        from blendertk.mat_utils._mat_utils import MatUtils, _MatUtilsInternal

        rendered = _MatUtilsInternal._rendered_shaders(MatUtils.get_node_tree(mat))
        output = _MatUtilsInternal._tree_output_node(getattr(mat, "node_tree", None))
        apart = [f"{socket.name.lower()}: no reading states it" for socket in getattr(output, "inputs", ()) if socket.name in ("Volume", "Displacement") and socket.is_linked]
        if rendered is None:
            return ["surface: more shaders are mixed into it than a reading follows", *apart]
        over = next((sockets[name].node for name in (_COVERS, _CLEARS) if name in sockets), None)
        clear = [socket.links[0].from_node for socket in over.inputs[1:3] if socket.is_linked] if over is not None else []
        beside = list(dict.fromkeys(cls._called(node) for node in rendered if node != shader and node not in clear))
        if shader is None:
            return ([f"surface: no reading states a {', a '.join(beside)}"] if beside else []) + apart
        said = [f"surface: its {cls._called(shader)} alone is read, not the {', the '.join(beside)} beside it"] if beside and shader in rendered else []
        if cls.NODE_TABLE[shader.bl_idname].get("color_alone"):
            said.append(f"surface: of its {cls._called(shader)} the color alone is read")
        return said + apart

    @staticmethod
    def _called(node) -> str:
        """What *node*, a shader, is called where a person reads of it: a group by its tree."""
        return f"node group ({node.node_tree.name})" if getattr(node, "node_tree", None) is not None else node.bl_label

    @classmethod
    def shader_of(cls, mat) -> Optional[str]:
        """The type of the shader node *mat* is read on where it is none of the two every
        material is one of (a Principled BSDF, or unlit, an Emission): what it is built as
        again (:meth:`kind_of`). ``None`` where it is one of those, or none a reading reads."""
        kind = getattr(cls._shader(mat)[0], "bl_idname", None)
        return None if kind in (cls.PRINCIPLED, cls.UNLIT) else kind

    @classmethod
    def kind_of(cls, entry: Mapping[str, Any]) -> str:
        """The type of the shader node the material of *entry* (``ptk.MaterialReading.entry``)
        is built on: an Emission where it draws unlit, the one it names (``shader_type``)
        where that is one of Blender's that can say all it states, else a Principled BSDF.
        The rule Maya's side has too (``ptk.MaShading.kind_of``).

        Example:
            >>> MatManifest.kind_of({"shader_type": "ShaderNodeBsdfDiffuse", "props": {"specular_weight": 0.0}})
            'ShaderNodeBsdfDiffuse'
            >>> MatManifest.kind_of({"shader_type": "ShaderNodeBsdfDiffuse", "props": {"metallic": 1.0}})
            'ShaderNodeBsdfPrincipled'
        """
        named = cls.UNLIT if entry.get("unlit") else str(entry.get("shader_type"))
        row = cls.NODE_TABLE.get(named) or {}
        if "alone" not in row:
            return named if named == cls.UNLIT else cls.PRINCIPLED
        held = {answer["name"] if isinstance(answer, Mapping) else answer for answer in row["values"].values()}
        maps = [stated for stated in entry.get("maps") or () if not cls.builds(named, stated)]
        return cls.PRINCIPLED if maps or ptk.MaterialFamilies.beyond(entry.get("props") or {}, held, row["alone"]) else named

    @staticmethod
    def viewport(mat) -> Dict[str, Any]:
        """The values a solid viewport draws *mat* with, by a reading's names: what it is
        drawn as where no shader of it can be read."""
        return {"base_color": [float(part) for part in mat.diffuse_color[:3]], "metallic": float(mat.metallic), "roughness": float(mat.roughness)}

    @classmethod
    def shown(cls, mat) -> Dict[str, Any]:
        """``{"diffuse_color": the color of *mat*'s shader}``, what a landing draws it with in a
        solid viewport, which has no other color of it; none where its shader holds none.

        The color alone, as Blender's own glTF importer has it. Under a map it stays Blender's gray,
        there and here: none of Blender's importers takes a color off an image, and a solid view
        shows the image itself (its *Texture* color). Its metal and its roughness would darken the
        color, and its opacity hide what is seen through, or fades in later: those stay a person's
        to set."""
        held = cls._read(mat)[0].get("props") or {}
        if "base_color" not in held:
            return {}
        weight = held.get("base_weight", 1.0)
        return {"diffuse_color": [*(min(max(part * weight, 0.0), 1.0) for part in held["base_color"][:3]), 1.0]}

    @classmethod
    def show_own(cls, mat) -> None:
        """Draw *mat*, as it lands, in a solid viewport as its shader has it (:meth:`shown`), and note what
        it is drawn in by that (``NodeUtils.MAYA_COLOR_PROP``): always, where a control has a note only for what
        its color does not say (``Colors``). No file says this color, its shader does, so once that
        is edited nothing but the note tells it from one a person set."""
        from blendertk.node_utils._node_utils import NodeUtils

        for path, value in cls.shown(mat).items():
            setattr(mat, path, value)
        mat[NodeUtils.MAYA_COLOR_PROP] = {"color": list(mat.diffuse_color)}

    @classmethod
    def unset(cls, mat) -> Dict[str, Any]:
        """``{"diffuse_color": ..}`` *mat* has in a solid viewport by no one's choice: what a landing gave it,
        though its shader was edited since, which the next landing follows; its shader's (:meth:`shown`) of
        one that has another, or was made here."""
        from blendertk.node_utils._node_utils import NodeUtils

        noted = mat.get(NodeUtils.MAYA_COLOR_PROP)
        kept = noted is not None and all(abs(a - b) <= 1e-6 for a, b in zip(noted["color"], mat.diffuse_color))
        return {"diffuse_color": list(mat.diffuse_color)} if kept else cls.shown(mat)

    @classmethod
    def _names(cls, node_type: str, channel: str) -> List[str]:
        """The inputs a shader of *node_type* takes a map of *channel* on, by its row of
        :attr:`NODE_TABLE`; a height map's are the normal's."""
        channel = "normal" if channel == "bump" else channel
        inputs = (cls.NODE_TABLE.get(node_type) or {}).get("inputs") or {}
        return [name for name, answer in inputs.items() if (answer["name"] if isinstance(answer, dict) else answer) == channel]

    @classmethod
    def build(cls, objects: List) -> Dict[str, Any]:
        """Build a manifest from the materials assigned to *objects*.

        Parameters:
            objects: Blender objects (or object names).

        Returns:
            Manifest dict ready for serialization.
        """
        from blendertk.mat_utils._mat_utils import MatUtils

        manifest: Dict[str, Any] = {"materials": {}}
        for mat in MatUtils.get_mats(objects):
            data = cls._process_material(mat)
            if data:
                manifest["materials"][mat.name] = data
        return manifest

    @classmethod
    def reading(cls, mat, stored: _Stored = False) -> Dict[str, Any]:
        """*mat* read into a ``ptk.MaterialReading``'s mapping: each image by
        the channel of its Principled BSDF it drives and how it reaches it
        (the output read, a scale and bias), and, in ``unread``, each channel
        no one image drives, with why.

        Its ``props`` are the values its Principled BSDF holds beside those
        maps, in the ``pbr`` family's vocabulary (``_shader_values``): each
        where no map drives its channel and nothing feeds its socket.

        The one read of a Blender material (``ptk.MaterialWalk`` over its
        graph as data): through a reroute or a correction, a channel split, an
        invert, a normal map or a bump (its height map is the ``bump``
        channel, never the normal), a mix one image feeds, and node groups.
        An occlusion multiplied into Base Color (what the Principled BSDF has
        in place of an occlusion input) is the ``ambientOcclusion`` map, told
        by its image reading as data (``Non-Color``), and a flat color under
        it is the ``base_color`` value.

        Parameters:
            mat: A Blender material. What its surface shows that no reading states is in
                ``unread`` (:meth:`_left`); one with no shader a reading has words for reads as
                no maps and no values (:meth:`viewport` is what it is drawn as in a solid view).
            stored: State an image stored in the .blend, whose file is not on
                disk, by a copy of its bytes written out for it
                (``_MatUtilsInternal._stored_image_file``: a temp artifact, so
                only for a reader that takes the bytes now, a delivery; never
                one that keeps the path). A callable states each image itself
                (``image -> path``, '' for none). Off, an image is stated by
                its own path, on disk or not.
        """
        reading = cls._read(mat, stored)[0]
        return ptk.MaterialReading.with_base_weight(reading, cls._weight(mat)) if cls._weight(mat) != 1.0 else reading

    @classmethod
    def _weight(cls, mat) -> float:
        """The base weight that is in *mat*'s base color (:meth:`weigh`): 1 where none is."""
        from blendertk.node_utils._node_utils import NodeUtils

        unlit = getattr(cls._shader(mat)[0], "type", None) == "EMISSION"
        return 1.0 if unlit else float(mat.get(NodeUtils.BASE_WEIGHT_PROP, 1.0))

    @classmethod
    def _process_material(cls, mat) -> Dict[str, str]:
        """``{slot: texture path}`` for every channel of *mat* its
        :meth:`reading` states a map for."""
        return {stated["channel"]: stated["file"] for stated in cls.reading(mat)["maps"]}

    @classmethod
    def _channel_image_nodes(cls, mat) -> Dict[str, Any]:
        """``{slot: Image Texture node}`` behind each map :meth:`reading`
        states of *mat*: where a caller finds a map's placement in the graph;
        a node inside a group is that group tree's own (mirror of mayatk's
        ``MatManifest._channel_file_nodes``)."""
        return cls._read(mat)[1]

    @classmethod
    def map_nodes(cls, mat) -> Dict[str, Dict[str, Any]]:
        """``{channel: {a word of what a map passes: its node}}`` of each map :meth:`reading`
        states of *mat*: its ``image``, and the ``normal_map`` or the ``bump`` that has
        settings no reading states."""
        out = {channel: {"image": node} for channel, node in cls._channel_image_nodes(mat).items()}
        shader, sockets = cls._shader(mat)
        for channel in _NORMAL_SLOTS if shader is not None else ():
            socket = next((sockets[name] for name in cls._names(shader.bl_idname, channel) if name in sockets), None)
            while socket is not None and socket.is_linked:
                node = socket.links[0].from_node
                word, of = {"NORMAL_MAP": ("normal_map", channel), "BUMP": ("bump", "bump")}.get(node.type, ("", ""))
                if of in out:
                    out[of].setdefault(word, node)
                socket = node.inputs["Normal"] if word == "bump" else node.inputs[0] if node.type == "REROUTE" else None
        return out

    @classmethod
    def _read(cls, mat, stored: _Stored = False) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        """``(reading, {channel: Image Texture node})`` of *mat*, from one
        capture of its graph (:meth:`reading`)."""
        from blendertk.mat_utils._mat_utils import _MatUtilsInternal

        graph, nodes = cls._graph(mat, stored)
        found = ptk.MaterialWalk.images(graph)
        reading = ptk.MaterialWalk.read(graph, name=mat.name)
        shader, sockets = cls._shader(mat)
        row = cls.NODE_TABLE[shader.bl_idname] if shader is not None else {}
        if row.get("alone"):  # what it is by its type, where no socket or map of it says so
            channels, driven = ptk.MaterialFamilies.VALUE_CHANNELS["pbr"], {stated["channel"] for stated in reading["maps"]}
            alone = {value: number for value, number in row["alone"].items() if channels.get(value) not in driven}
            reading["props"] = {**alone, **(reading.get("props") or {})}
        left = cls._left(mat, shader, sockets)
        if left:
            reading["unread"] = [*(reading.get("unread") or ()), *left]
        if shader is not None and shader.bl_idname == cls.UNLIT:
            reading["unlit"] = True
        output = _MatUtilsInternal._tree_output_node(getattr(mat, "node_tree", None))
        named = cls.given_name(output) if output is not None else None
        if named:  # what binds it to its surfaces, where a person named it
            reading["group"] = named
        return reading, {channel: nodes[node_id] for channel, node_id in found.items() if node_id in nodes}

    #: The number Blender adds to a name already taken (``Image Texture.001``).
    _NUMBERED = re.compile(r"\.\d{3,}$")

    @classmethod
    def given_name(cls, node) -> Optional[str]:
        """The name a person gave *node*, a node of a material's tree; ``None`` where it
        has only the one Blender makes up.

        A node's name is what its header shows, its label, else a name that is not its
        type's own (``Image Texture``, ``Image Texture.001``). A name an app makes up does
        not cross a hand-off: the receiver's own stands for it (``ptk.MaMaterials.given_name``
        is Maya's half of the rule).
        """
        import bpy

        if node.label:
            return node.label
        plain = cls._NUMBERED.sub("", node.name)
        return None if plain in (node.bl_label, bpy.app.translations.pgettext_data(node.bl_label)) else node.name

    @staticmethod
    def _name(node, name: Optional[str]) -> None:
        """Name *node* as a material states it: on its header (its label) and where a data
        path finds it (its name, which Blender numbers where the tree has it)."""
        if name:
            node.name = node.label = name

    @classmethod
    def name_group(cls, mat, name: Optional[str]) -> Any:
        """Name what binds *mat* to its surfaces, its Material Output, *name*: a reading's
        ``group``. Nothing where it states none: Blender's own name stands. Returns that
        node, ``None`` where *mat* has none."""
        from blendertk.mat_utils._mat_utils import _MatUtilsInternal

        output = _MatUtilsInternal._tree_output_node(getattr(mat, "node_tree", None))
        if output is not None:
            cls._name(output, name)
        return output

    @classmethod
    def _graph(cls, mat, stored: _Stored = False) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        """``(graph, {id: node})``: *mat*'s node graph in the walk's form
        (``ptk.MaterialWalk.graph`` over ``GraphCollector``'s capture, by
        :attr:`NODE_TABLE`), each image stated by its file as a path of this
        machine, and the nodes it lists by their ids there."""
        from blendertk.mat_utils._mat_utils import MatUtils
        from blendertk.mat_utils.shader_templates.graph_collector import GraphCollector

        shader, sockets = cls._shader(mat)
        if shader is None:
            return {"nodes": [], "links": []}, {}
        document = GraphCollector.collect(mat, files=True)
        nodes: Dict[str, Any] = {}
        cls._state_files(document, MatUtils.get_node_tree(mat), "", stored, nodes)
        cls._state_scene(document, MatUtils.get_node_tree(mat))
        for name, socket in sockets.items():
            if socket.node != shader:  # held by another node: stated on the shader, as its row names it
                held = {entry["id"]: entry.setdefault("values", {}) for entry in document["nodes"] if entry["id"] in (shader.name, socket.node.name)}
                for own in shader.inputs:  # in place of its own (:meth:`_shader`)
                    if own.name in cls._names(shader.bl_idname, "opacity") and own.name not in sockets:
                        held[shader.name].pop(own.identifier, None)
                if socket.identifier in held[socket.node.name]:
                    held[shader.name][name] = held[socket.node.name][socket.identifier]
                for link in document["links"]:
                    if (link["target"], link["input"]) == (socket.node.name, socket.identifier):
                        link.update(target=shader.name, input=name)
        return ptk.MaterialWalk.graph(document, cls.NODE_TABLE, shader=shader.name), nodes

    #: An input of a node, as a driver or a key under its node tree names it.
    _SOCKET_PATH = re.compile(r'^nodes\["(?P<node>.+)"\]\.inputs\[(?P<at>\d+)\]\.default_value$')

    @classmethod
    def _state_scene(cls, document, tree) -> None:
        """State in *document* (a capture of *tree*) each input of a node the
        scene sets, by a driver or by keys: a ``value`` (the walk's) that feeds
        it, holding the number it gives now, ``apart`` where it is a color the scene does
        not set the three of alike. A group's own are left out."""
        import bpy

        movers: Dict[str, Dict[int, Any]] = {}
        for (path, index), how in cls._set_by_scene(tree).items():
            movers.setdefault(path, {})[index] = how
        for path, set_by in movers.items():
            found = cls._SOCKET_PATH.match(path)
            node = tree.nodes.get(bpy.utils.unescape_identifier(found["node"])) if found else None
            if node is None or int(found["at"]) >= len(node.inputs) or getattr(node, "node_tree", None) is not None:
                continue
            socket = node.inputs[int(found["at"])]
            number = socket.default_value
            document.setdefault("nodes", []).append(
                {"id": path, "type": "NodeSocket", "kind": "value", "value": list(number) if hasattr(number, "__len__") else number,
                 "apart": hasattr(number, "__len__") and any(set_by.get(part) != set_by.get(0) for part in (1, 2))}
            )  # fmt: skip
            document.setdefault("links", []).append(
                {"source": path, "output": "out", "target": node.name, "input": socket.identifier}
            )

    @staticmethod
    def _set_by_scene(tree) -> Dict[Tuple[str, int], Any]:
        """``{(a data path under *tree*, the index in it): how}`` of each number of it a driver
        or a key sets, in their order: two set alike hold the same (a driver's formula and
        what it reads, the points of a curve)."""
        from blendertk.core_utils._core_utils import CoreUtils

        data = getattr(tree, "animation_data", None)
        if data is None:
            return {}
        action, slot = CoreUtils._animating(data)
        curves = [*data.drivers, *(CoreUtils._slot_fcurves(action, slot) if action is not None else ())]

        def how(curve) -> Any:
            points, driver = [tuple(point.co) for point in curve.keyframe_points], getattr(curve, "driver", None)
            if driver is None:
                return points
            targets = [(var.name, var.type, target) for var in driver.variables for target in var.targets]
            reads = [(name, kind, of.id, of.data_path, of.bone_target, of.transform_type) for name, kind, of in targets]
            return points, driver.type, driver.expression, reads

        return {(curve.data_path, curve.array_index): how(curve) for curve in curves}

    @classmethod
    def _state_files(cls, document, tree, prefix: str, stored: _Stored, nodes: Dict[str, Any]) -> None:
        """State each image of *document* (a capture of *tree*) by its file as
        this machine opens it, a group's images too, and list each node in
        *nodes* under the id the walk gives it (``group/inner``)."""
        from blendertk.mat_utils._mat_utils import _MatUtilsInternal

        if callable(stored):
            file_of = stored
        else:
            file_of = _MatUtilsInternal._stored_image_file if stored else _MatUtilsInternal._abspath
        for entry in document.get("nodes") or ():
            node = tree.nodes.get(entry.get("id"))
            if node is None:
                continue
            node_id = f"{prefix}{entry['id']}"
            nodes[node_id] = node
            if isinstance(entry.get("tree"), dict):
                cls._state_files(entry["tree"], node.node_tree, f"{node_id}/", stored, nodes)
            elif isinstance(entry.get("image"), dict):
                path = file_of(node.image)
                if path:
                    entry["image"]["file"] = path
                else:
                    entry["image"].pop("file", None)
                placed = cls._placed(node).stated()
                if placed:
                    entry["image"]["uv"] = placed
                sequence = cls._sequence(node)
                if sequence is not None:
                    entry["image"].update(sequence=sequence.stated(), sequence_moves=(cls._offset_at(node), 0) in cls._set_by_scene(tree))
                layers = [by for by in (cls._placer(node), cls._turner(node)) if by is not None]
                placer = layers[0] if layers else None
                named = cls.given_name(placer) if placer is not None else None
                if named:
                    entry["image"]["placement"] = named
                entry["image"]["moves"] = any(map(cls._plays, layers))
                if placer is not None and (placed or named or entry["image"]["moves"]):  # it does something: its maps share it
                    entry["image"]["placer"] = placer.name
            if "tree" not in entry:  # a group is no node a map names
                named = cls.given_name(node)
                if named:
                    entry["name"] = named

    @staticmethod
    def _fed_by(node):
        """The node that feeds *node*'s Vector, or ``None``."""
        socket = node.inputs.get("Vector")
        return socket.links[0].from_node if socket is not None and socket.is_linked else None

    @classmethod
    def _plays(cls, node, *inputs: str) -> bool:
        """Whether a driver or a key sets a number of *inputs* of *node*, or of any it has."""
        sockets = [node.inputs[name] for name in inputs] if inputs else [s for s in node.inputs if hasattr(s, "default_value")]
        paths = {socket.path_from_id("default_value") for socket in sockets}
        return any(path in paths for path, _index in cls._set_by_scene(node.id_data))

    @classmethod
    def _placer(cls, node):
        """The Mapping (Point) that places an Image Texture *node*, before what turns it about
        a point of its own (:meth:`_turner`) where one does; or ``None``."""
        source = cls._fed_by(cls._turner(node) or node)
        return source if source is not None and source.type == "MAPPING" and source.vector_type == "POINT" else None

    @classmethod
    def _turner(cls, node):
        """The Vector Rotate that turns an Image Texture *node* about a point of its own,
        once its Mapping has moved it; or ``None``."""
        source = cls._fed_by(node)
        return source if source is not None and source.type == "VECTOR_ROTATE" and cls._way(source) else None

    @staticmethod
    def _way(turner) -> int:
        """Which way a Vector Rotate turns an image as its Angle grows: 1 as a Mapping does,
        -1 the other way; 0 where it tips the image out of its plane."""
        way = -1 if turner.invert else 1
        if turner.rotation_type != "AXIS_ANGLE":  # its Axis is a socket of that type alone
            return way if turner.rotation_type == "Z_AXIS" else 0
        x, y, z = turner.inputs["Axis"].default_value
        return 0 if x or y or not z or turner.inputs["Axis"].is_linked else way if z > 0.0 else -way

    @classmethod
    def _placed(cls, node) -> "ptk.UvPlacement":
        """How an Image Texture *node* lies: by the Mapping (Point) on its Vector, then the
        Vector Rotate that turns it about a point, and on the UV map a UV Map node names before
        them. That point is told where the scene moves the turn, or moves the image under
        one; one that lies still, or that a Mapping alone moves, is told turned, then moved
        (``ptk.UvPlacement.plain``)."""
        placer, turner = cls._placer(node), cls._turner(node)
        placed, source = ptk.UvPlacement(), cls._fed_by(placer or turner or node)
        if placer is not None:
            location, rotation, scale = (placer.inputs[name].default_value for name in ("Location", "Rotation", "Scale"))
            placed = ptk.UvPlacement((scale[0], scale[1]), math.degrees(rotation[2]), (location[0], location[1]))
        if turner is not None:
            turn, about = cls._way(turner) * math.degrees(turner.inputs["Angle"].default_value), tuple(turner.inputs["Center"].default_value[:2])
            first, placed = placed.rotation, placed._replace(rotation=turn, about=about)
            moves = cls._plays(turner) or (turn and placer is not None and cls._plays(placer, "Location"))
            if first or not moves:
                placed = placed.plain()._replace(rotation=turn + first)
        if source is not None and source.type == "UVMAP":
            placed = placed._replace(uv_set=source.uv_map)
        return placed

    #: As many frames as Blender plays a sequence for: one that has no end.
    ENDLESS = 1048574

    @classmethod
    def _sequence(cls, node) -> Optional["ptk.ImageSequence"]:
        """Which image of a numbered sequence an Image Texture *node* shows; ``None`` where its
        image is no sequence. Blender counts the frames from its *Start Frame* as 1, holds that
        from 0 to its *Frames* (or starts over), and adds its *Offset* (measured, 5.1): one of a
        single frame stands still, and one of all the frames there are has no end, but before
        their start, which counts where the scene plays it."""
        import bpy

        if node.image is None or node.image.source != "SEQUENCE":
            return None
        user = node.image_user
        number, start, count = user.frame_offset + 1, user.frame_start, user.frame_duration
        first = bpy.context.scene.frame_start
        if count == 1 and (user.use_cyclic or start <= first):
            return ptk.ImageSequence(number)
        if count >= cls.ENDLESS and start - 1 <= first:
            return ptk.ImageSequence(number, start)
        return ptk.ImageSequence(number, start, count, user.use_cyclic)

    @classmethod
    def _show(cls, node, sequence: "ptk.ImageSequence") -> None:
        """Have an Image Texture *node* show *sequence* (:meth:`_sequence`)."""
        user, still = node.image_user, sequence.start is None
        user.frame_duration = 1 if still else min(sequence.count or cls.ENDLESS, cls.ENDLESS)
        user.frame_start = 1 if still else sequence.start
        user.frame_offset = sequence.image - 1
        user.use_cyclic = still or sequence.cyclic  # held, one frame is another image before its start
        user.use_auto_refresh = True  # else a view keeps the image it drew first

    @staticmethod
    def _offset_at(node) -> str:
        """Where the *Offset* of an Image Texture *node* is, under its tree: the number, less
        1, of the image it shows, or starts from."""
        return node.image_user.path_from_id("frame_offset")

    @classmethod
    def _sequenced(cls, mat) -> Dict[str, Any]:
        """``{channel: the Image Texture node of its map}`` of each map of *mat* a node of its
        own tree shows an image of a sequence in, one node of several maps by the first (a
        map's ``shares``)."""
        found: Dict[str, Any] = {}
        for channel, node in cls._channel_image_nodes(mat).items():
            if node.id_data == mat.node_tree and node not in found.values() and cls._sequence(node) is not None:
                found[channel] = node
        return found

    @classmethod
    def _place(cls, tree, node, uv: "ptk.UvPlacement", name: Optional[str] = None, moves: bool = False, like: Any = None) -> None:
        """Lay the Image Texture *node* by *uv*, through a Mapping node, and a UV Map node
        where it names a set. A placement a person named (*name*), or one the scene *moves*,
        is a Mapping though it moves nothing now: what the name, or the motion, stands on.
        One that lays another image already (*like*) lays this one too."""
        if like is not None and like.inputs["Vector"].is_linked:
            tree.links.new(like.inputs["Vector"].links[0].from_socket, node.inputs["Vector"])
            return
        still = uv._replace(uv_set="") == ptk.UvPlacement() and not name and not moves
        if still and not uv.uv_set:
            return
        surface = tree.nodes.new("ShaderNodeUVMap" if uv.uv_set else "ShaderNodeTexCoord")
        if uv.uv_set:
            surface.uv_map = uv.uv_set
        if still:
            tree.links.new(surface.outputs["UV"], node.inputs["Vector"])
            return
        cls._name(cls._mapping(tree, node, surface.outputs["UV"], uv.about is not None), name)
        cls._lay(node, uv)

    @staticmethod
    def _mapping(tree, node, source, turned: bool = False) -> Any:
        """A new Mapping (Point) that places *node*, an Image Texture or what turns one, on the
        UVs *source*, and after it, where the image is *turned* about a point of its own, a
        Vector Rotate."""
        mapping = tree.nodes.new("ShaderNodeMapping")
        mapping.vector_type = "POINT"
        tree.links.new(source, mapping.inputs["Vector"])
        laid = mapping.outputs["Vector"]
        if turned:
            turner = tree.nodes.new("ShaderNodeVectorRotate")
            turner.rotation_type = "Z_AXIS"
            tree.links.new(laid, turner.inputs["Vector"])
            laid = turner.outputs["Vector"]
        tree.links.new(laid, node.inputs["Vector"])
        return mapping

    @classmethod
    def _lay(cls, node, uv: "ptk.UvPlacement") -> None:
        """Have what places the Image Texture *node* (:meth:`_mapping`) lay it by *uv*."""
        placer, turner = cls._placer(node), cls._turner(node)
        uv = uv.plain() if turner is None else uv.turned_about(uv.about or uv.MIDDLE)
        placer.inputs["Location"].default_value = (*uv.offset, 0.0)
        placer.inputs["Rotation"].default_value = (0.0, 0.0, math.radians(uv.rotation) if turner is None else 0.0)
        placer.inputs["Scale"].default_value = (*uv.scale, 1.0)
        if turner is not None:
            turner.inputs["Center"].default_value = (*uv.about, 0.0)
            turner.inputs["Angle"].default_value = cls._way(turner) * math.radians(uv.rotation)

    @classmethod
    def player(cls, mat, said: Sequence[Mapping[str, Any]]) -> Callable[[Mapping[str, Any]], None]:
        """What sets *mat* to one of *said*, a reading as it plays
        (``ptk.MaterialReading.playing``) at each frame: its values, where each map lies that
        moves, through a Mapping node of its own where it had none, what tints it, and which
        image of a sequence it shows."""
        moved, first = ptk.MaterialReading.moved(said), (said[0].get("uv") or {}) if said else {}
        nodes = {channel: node for channel, node in (cls._channel_image_nodes(mat) if moved else {}).items() if channel in moved}
        for channel, node in nodes.items():
            cls._placing(node, bool(ptk.UvPlacement.of(first.get(channel)).about))

        tinters = cls._tinters(mat) if ptk.MaterialReading.moved(said, "tint") else {}
        reels = cls._sequenced(mat) if ptk.MaterialReading.moved(said, "sequence") else {}

        def say(playing: Mapping[str, Any]) -> None:
            cls.set_values(mat, playing.get("props") or {})
            for channel, sockets in tinters.items():
                cls._tint(sockets, (playing.get("tint") or {}).get(channel) or {})
            for channel, node in nodes.items():
                cls._lay(node, ptk.UvPlacement.of((playing.get("uv") or {}).get(channel)))
            for channel, held in (playing.get("sequence") or {}).items():
                if channel in reels:
                    reels[channel].image_user.frame_offset = held["image"] - 1

        return say

    @classmethod
    def _placing(cls, node, turned: bool = False) -> None:
        """Give the Image Texture *node* a Mapping of its own where nothing places it, which
        moves nothing (:meth:`_mapping`)."""
        if cls._placer(node) is None:
            tree, into = node.id_data, cls._turner(node) or node
            fed = into.inputs["Vector"].links
            cls._mapping(tree, into, fed[0].from_socket if fed else tree.nodes.new("ShaderNodeTexCoord").outputs["UV"], turned and into == node)

    @classmethod
    def _tinters(cls, mat) -> Dict[str, Dict[str, Any]]:
        """``{channel: {"scale" or "bias": the socket that holds it}}`` of each map of *mat*
        a node of its own tree tints (``ptk.MaterialWalk.tints``)."""
        graph, nodes = cls._graph(mat)
        found = {}
        for channel, (node_id, slots) in ptk.MaterialWalk.tints(graph).items():
            node = nodes.get(node_id)
            if node is None or node.id_data != mat.node_tree:
                continue
            names = cls.NODE_TABLE[node.bl_idname]["inputs"]
            found[channel] = {word: next(s for s in node.inputs if s.enabled and names.get(s.identifier) == slot) for word, slot in slots.items()}
        return found

    @staticmethod
    def _tint(sockets: Mapping[str, Any], tint: Mapping[str, Sequence[float]]) -> None:
        """Set the *sockets* of what tints an image (:meth:`_tinters`) to *tint*
        (``ptk.MaterialReading.tint_of``)."""
        for word, socket in sockets.items():
            parts = list(tint.get(word) or ())
            if parts and hasattr(socket.default_value, "__len__"):
                socket.default_value[:3] = parts if len(parts) == 3 else parts * 3
            elif parts:
                socket.default_value = sum(parts) / len(parts)

    @classmethod
    def _tinted(cls, tree, source, tint: Mapping[str, Sequence[float]]) -> Any:
        """*source*, an output of an Image Texture, scaled and offset by *tint*: the output of
        the one node made after it, a Math for one number, a Vector Math for a color's three."""
        one = len(tint["scale"]) == 1
        over = tree.nodes.new("ShaderNodeMath" if one else "ShaderNodeVectorMath")
        over.operation = "MULTIPLY_ADD"
        tree.links.new(source, over.inputs[0])
        cls._tint({"scale": over.inputs[1], "bias": over.inputs[2]}, tint)
        return over.outputs[0]

    # ------------------------------------------------------------------
    # Restore
    # ------------------------------------------------------------------

    @classmethod
    def restore(
        cls,
        mat_name: str,
        manifest: Dict[str, Any],
        source_mat_name: Optional[str] = None,
    ) -> int:
        """Reconnect image textures to the material named *mat_name* from a manifest.

        Parameters:
            mat_name: The material to restore textures onto.
            manifest: A manifest dict as returned by :meth:`build`.
            source_mat_name: Key to look up in the manifest. Defaults to *mat_name*.

        Returns:
            Number of texture slots successfully reconnected.
        """
        import bpy

        key = source_mat_name or mat_name
        mat_data = manifest.get("materials", {}).get(key, {})
        if not mat_data:
            return 0

        maps = cls.slot_maps(mat_data)
        return len(maps) - len(cls.wire(bpy.data.materials.get(mat_name), maps))

    @classmethod
    def slot_maps(cls, slots: Dict[str, str]) -> List[Dict[str, Any]]:
        """A manifest's ``{slot: file}`` as the maps :meth:`wire` builds.

        A slot names its file and no more, so its opacity is the image's ALPHA
        where it has one. Without alpha the output is a constant 1; the
        image's value is the opacity then (mayatk's alphaIsLuminance rescue)."""
        maps = []
        for slot, path in slots.items():
            if not path:
                continue
            stated = {"channel": slot, "file": path}
            if slot == "opacity":
                img = cls._find_or_load_image(path)
                if cls._has_alpha(img):
                    stated["output"] = "a"
            maps.append(stated)
        return maps

    # ------------------------------------------------------------------
    # Gains
    # ------------------------------------------------------------------

    @classmethod
    def gains(cls, mat) -> Dict[str, List[Tuple[str, int]]]:
        """``{channel: where its map's gain is held}`` for each map of *mat*
        that a multiply by one number follows (``ptk.MaterialWalk.gains``):
        what a scene keys or drives to fade the map.

        Returns:
            Each place as ``(a data path under the material's node tree, the
            index in it)``, ``-1`` for one number and three places for a
            color (a Mix's): the multiply's own input, or the output of the
            Value node that feeds it. A gain a group holds, or one a chain of nodes
            feeds, has no place and is left out.
        """
        return cls._gains(mat)[0]

    @classmethod
    def _gains(cls, mat) -> Tuple[Dict[str, List[Tuple[str, int]]], Set[str]]:
        """``(:meth:`gains`, every channel whose map a gain follows)``: the
        second also names a gain that has no place, so none is made over it."""
        tree = getattr(mat, "node_tree", None)
        graph, nodes = cls._graph(mat)
        found = ptk.MaterialWalk.gains(graph)
        held: Dict[str, List[Tuple[str, int]]] = {}
        for channel, (node_id, slot) in found.items():
            node = nodes.get(node_id)
            if node is None or node.id_data != tree:
                continue
            names = cls.NODE_TABLE.get(node.bl_idname, {}).get("inputs") or {}
            socket = next((s for s in node.inputs if s.enabled and names.get(s.identifier) == slot), None)
            places = cls._number_at(socket) if socket is not None else None
            if places:
                held[channel] = places
        return held, set(found)

    @classmethod
    def gain(cls, mat, channel: str, make: bool = False) -> Optional[List[Tuple[str, int]]]:
        """Where the gain of *mat*'s *channel* map is held (:meth:`gains`).

        Parameters:
            make: Give a map that has no gain one of 1: a multiply before the
                shader (a Math node for one number, a Vector Math
                that scales for a color), which changes nothing of how the
                material reads.

        Returns:
            The places, or ``None``: no one map drives the channel, it has no
            gain and none was asked for, its gain has no place (a group holds
            it, a chain of nodes feeds it: none is made over it), or it is a
            normal's (read whole).
        """
        gains, found = cls._gains(mat)
        held = gains.get(channel)
        if held or channel in found or not make or channel in _NORMAL_SLOTS or channel == "bump":
            return held or None
        shader, sockets = cls._shader(mat) if mat is not None else (None, {})
        names = cls._names(shader.bl_idname, channel) if shader is not None else ()
        socket = next((sockets[name] for name in names if name in sockets and sockets[name].is_linked), None)
        if socket is None or channel not in {stated["channel"] for stated in cls._read(mat)[0]["maps"]}:
            return None
        tree = mat.node_tree
        tree.links.new(cls._gained(tree, socket.links[0].from_socket, 1.0), socket)
        return cls.gains(mat).get(channel)

    @classmethod
    def plugs(cls, mat) -> Dict[str, List[Tuple[str, int, float, float]]]:
        """``{a plug of the material (``ptk.RigNode.MATERIAL``): where its number is held}`` of
        each number a scene may set of *mat*, as a reading states it: a map's gain
        (``<channel>.gain``, :meth:`gains`), where a map lies (``<channel>.uv.offset.x``: one
        placement of several maps by the first), what its image is tinted by
        (``<channel>.tint.scale.x``, ``<channel>.tint.bias``), which image of a sequence it shows
        (``<channel>.image``), and what its shader holds of its own
        (``<value>.value``, a color's three ``<value>.value.x``, ``y`` and ``z``). A socket a
        node feeds holds none.

        Returns:
            Each place as ``(a data path under the material's node tree, the index in it, a
            scale, an offset)``: the number there is the plug's times the scale, plus the
            offset. The index is ``-1`` for one number.
        """
        shader, sockets = cls._shader(mat) if mat is not None else (None, {})
        if shader is None:
            return {}
        by = dict.fromkeys(("baseColor", "base_color"), cls._weight(mat))  # what is held of the base color has it in it
        held = {f"{channel}.{ptk.RigNode.GAIN}": [(*place, by.get(channel, 1.0), 0.0) for place in places] for channel, places in cls.gains(mat).items()}
        for name, (value, scale, offset) in ptk.MaterialWalk.units(cls.NODE_TABLE[shader.bl_idname]).items():
            socket = sockets.get(name)
            if socket is None or socket.is_linked:
                continue
            scale /= by.get(value, 1.0)
            for path, part in cls._number_at(socket) or ():
                held[".".join((value, ptk.RigNode.VALUE, *"xyz"[part : part + 1] * (part >= 0)))] = [(path, part, 1.0 / scale, -offset / scale)]
        for channel, node in cls._laid(mat).items():
            held.update({f"{channel}.{ptk.RigNode.PLACED}.{word}": [place] for word, place in cls._lies_at(node).items()})
        for channel, node in cls._sequenced(mat).items():
            held[f"{channel}.{ptk.RigNode.IMAGE}"] = [(cls._offset_at(node), -1, 1.0, -1.0)]
        for channel, sockets in cls._tinters(mat).items():
            for word, socket in sockets.items():
                for path, part in cls._number_at(socket) or ():
                    held[".".join((channel, ptk.RigNode.TINT, word, *"xyz"[part : part + 1] * (part >= 0)))] = [(path, part, 1.0, 0.0)]
        return held

    @classmethod
    def held(cls, mat, plug: str, rest: Optional[Mapping[str, Any]] = None) -> Optional[List[Tuple[str, int, float, float]]]:
        """Where *plug* of *mat* is held (:meth:`plugs`), made where the material has no node
        for it yet: a gain of 1 (:meth:`gain`), a Mapping that moves nothing. ``None`` where a
        node feeds it, or it is no plug of the material's.

        Parameters:
            rest: The values the material rests at, by a reading's names: the color a weight
                the Principled BSDF has no input for goes into (``ptk.MaterialWalk.WEIGHED``).
        """
        from blendertk.node_utils._node_utils import NodeUtils

        of, word = (*plug.split(".", 2), "")[:2]
        cls._shader(mat, cut=of == "opacity")
        if of == "base_weight":  # the scene sets it: it is in the color it drives
            mat.pop(NodeUtils.BASE_WEIGHT_PROP, None)
        if word == ptk.RigNode.GAIN:
            cls.gain(mat, of, make=True)
        elif word == ptk.RigNode.PLACED and of in cls._laid(mat, bare=True):
            cls._placing(cls._laid(mat, bare=True)[of])
        held = cls.plugs(mat)
        color = ptk.MaterialWalk.WEIGHED.get(of) if word == ptk.RigNode.VALUE and plug not in held else None
        parts = (rest or {}).get(color)
        if color and isinstance(parts, (list, tuple)):  # three numbers, each its part of the color times the weight
            places = [(place, part) for axis, part in zip("xyz", parts) if part for place in held.get(f"{color}.{word}.{axis}", ())]
            return [(path, index, scale * part, offset) for (path, index, scale, offset), part in places] or None
        return held.get(plug)

    @classmethod
    def _laid(cls, mat, bare: bool = False) -> Dict[str, Any]:
        """``{channel: the Image Texture node of its map}`` of each map of *mat* that nodes of
        its own tree place, one placement of several by the first (a map's ``shares``); with
        *bare*, each that none places too."""
        laid: Dict[str, Any] = {}
        placers = []
        for channel, node in cls._channel_image_nodes(mat).items():
            placer = cls._placer(node) or cls._turner(node)
            if node.id_data == mat.node_tree and (bare if placer is None else placer not in placers):
                laid[channel] = node
                placers.append(placer)
        return laid

    @classmethod
    def _lies_at(cls, node) -> Dict[str, Tuple[str, int, float, float]]:
        """``{a word of how the Image Texture *node* lies (``ptk.UvPlacement``): where its number
        is held}``, each place as :meth:`plugs` gives one: the Mapping's Location and Scale,
        and the turn of the Mapping, or of the Vector Rotate after it. One turned by both is
        moved, and turned, by no one number."""
        placer, turner = cls._placer(node), cls._turner(node)
        held: Dict[str, Tuple[str, int, float, float]] = {}
        both = placer is not None and turner is not None and (placer.inputs["Rotation"].default_value[2] or cls._plays(placer, "Rotation"))
        for word, name in (("scale", "Scale"), ("offset", "Location")) if placer is not None else ():
            path = placer.inputs[name].path_from_id("default_value")
            held.update({f"{word}.{axis}": (path, k, 1.0, 0.0) for k, axis in enumerate("xy") if word == "scale" or not both})
        if turner is not None and not both:
            held["rotation"] = turner.inputs["Angle"].path_from_id("default_value"), -1, cls._way(turner) * math.radians(1.0), 0.0
        elif placer is not None and not both:
            held["rotation"] = placer.inputs["Rotation"].path_from_id("default_value"), 2, math.radians(1.0), 0.0
        return held

    @staticmethod
    def _number_at(socket) -> Optional[List[Tuple[str, int]]]:
        """Where the one number the input *socket* takes is held: its own
        value, or the output of the Value node that feeds it; ``None`` where
        another node feeds it."""
        import bpy

        def path(node, end: str) -> str:
            return f'nodes["{bpy.utils.escape_identifier(node.name)}"].{end}.default_value'

        if socket.is_linked:
            source = socket.links[0].from_socket
            parts = {"ShaderNodeValue": (-1,), "ShaderNodeRGB": range(3)}.get(source.node.bl_idname)
            return [(path(source.node, "outputs[0]"), part) for part in parts] if parts else None
        at = next(i for i, own in enumerate(socket.node.inputs) if own.identifier == socket.identifier)
        number = socket.default_value
        parts = range(min(len(number), 3)) if hasattr(number, "__len__") else (-1,)
        return [(path(socket.node, f"inputs[{at}]"), part) for part in parts]

    @classmethod
    def _gained(cls, tree, source, gain: float, name: Optional[str] = None):
        """*source* (an output) times *gain*: the output of a multiply made
        after it, the one number on its other input, under *name* where a map
        states one. A Math node for one
        number; for a color a Vector Math that scales, which holds any number
        (a color input of a Mix holds none below 0)."""
        scalar = source.type == "VALUE"
        over = tree.nodes.new("ShaderNodeMath" if scalar else "ShaderNodeVectorMath")
        cls._name(over, name)
        over.operation = "MULTIPLY" if scalar else "SCALE"
        tree.links.new(source, over.inputs[0])
        over.inputs[1 if scalar else "Scale"].default_value = gain
        return over.outputs[0]

    # ------------------------------------------------------------------
    # Values
    # ------------------------------------------------------------------

    @classmethod
    def set_values(cls, mat, props) -> List[str]:
        """Set *mat* to a reading's values: each on the socket of its
        shader that holds it, by the row of :attr:`NODE_TABLE`
        :meth:`reading` reads it by (``ptk.MaterialWalk.inputs``), so a value
        set here reads back as the number it was given.

        Parameters:
            mat: A Blender material.
            props: A ``ptk.MaterialReading``'s ``props``, in the ``pbr``
                family's vocabulary.

        A value the shader has no socket for is not set; the Principled BSDF
        has no base weight, so one goes into the base color (:meth:`weigh`). A socket a node
        feeds is left as it is: a map wired first keeps its channel. A color
        keeps its socket's alpha; a color into a number is its mean, and a
        number into a color fills it. A base color under an occlusion
        multiplied into it is set where the graph holds it, on the multiply's
        other color input (``ptk.MaterialWalk.holders``).

        Returns:
            The sockets set, by name; one of another node as ``node.socket``
            (its identifier).
        """
        clear = ptk.MaterialFamilies.opacity_scalar((props or {}).get("opacity"), 1.0) < 1.0
        shader, sockets = cls._shader(mat, cut=clear) if mat is not None else (None, {})
        if shader is None:
            return []
        row = cls.NODE_TABLE[shader.bl_idname]
        held_on: List[str] = []
        for socket, number in cls._held(mat, row, props) if props else ():
            color = list(number) if isinstance(number, list) else [number] * 3
            socket.default_value = color + list(socket.default_value)[len(color) :]
            held_on.append(f"{socket.node.name}.{socket.identifier}")
        fitted: Dict[str, Any] = {}
        for name, number in ptk.MaterialWalk.inputs(row, props).items():
            socket = sockets.get(name)
            if socket is None or socket.is_linked or not hasattr(socket, "default_value"):
                continue
            try:
                held = list(socket.default_value)
            except TypeError:  # a number
                fitted[name] = ptk.MaterialFamilies.opacity_scalar(number)
                continue
            color = list(number) if isinstance(number, list) else [number] * 3
            fitted[name] = color[: len(held)] + held[len(color) :]
        for name, number in fitted.items():
            sockets[name].default_value = number
        return held_on + list(fitted)

    @classmethod
    def weigh(cls, mat, weight: float) -> None:
        """Give *mat*'s base color the base *weight* its shader has no input for: on its map, as
        a gain (:meth:`set_values` has it in a value), and kept as a custom property
        (``NodeUtils.BASE_WEIGHT_PROP``), by which :meth:`reading` and :meth:`plugs` tell the
        two apart. The color can then be changed as any is. Nothing where the shader holds a
        weight itself (an unlit one's strength), or for a weight of 1."""
        from blendertk.node_utils._node_utils import NodeUtils

        shader, _sockets = cls._shader(mat)
        if weight == 1.0 or shader is None or shader.type == "EMISSION":
            return
        for path, part in cls.gain(mat, "baseColor", make=True) or ():
            owner, _, prop = path.rpartition(".")
            held, number = mat.node_tree.path_resolve(owner), mat.node_tree.path_resolve(path)
            if part < 0:
                setattr(held, prop, number * weight)
            else:
                number[part] *= weight
        if weight:
            mat[NodeUtils.BASE_WEIGHT_PROP] = weight

    @classmethod
    def _held(cls, mat, row, props) -> List[Tuple[Any, Any]]:
        """``[(socket, number)]``: the free sockets of the nodes before the
        shader that hold a value of *props*, each with the number fitted to
        it (``ptk.MaterialWalk.holders``): a base color under an occlusion
        multiplied into it is on the multiply's other color input."""
        graph, nodes = cls._graph(mat)
        found: List[Tuple[Any, Any]] = []
        for (node_id, slot), number in ptk.MaterialWalk.holders(graph, row, props).items():
            node = nodes.get(node_id)
            named = cls.NODE_TABLE.get(getattr(node, "bl_idname", None), {}).get("values") or {}
            found += [
                (socket, number)
                for socket in getattr(node, "inputs", ())
                if named.get(socket.identifier) == slot and socket.enabled and not socket.is_linked
            ]
        return found

    @classmethod
    def builds(cls, node_type: str, stated) -> bool:
        """Whether a shader node of *node_type* takes *stated* (a
        ``ptk.MaterialReading``'s map) through nodes, from its image as it is:
        what :meth:`wire` builds there, asked before a material exists, so a
        receiver knows which maps need nothing of its engine.

        False for a node that is no shader of :attr:`NODE_TABLE`, for a channel it has no
        input for (an occlusion is multiplied into its base color), and for a
        normal map not read whole, as it is. Any scale and bias is built: a
        gain, an inversion and a gain (``ptk.MaterialFamilies.turn_of``).
        """
        if (cls.NODE_TABLE.get(node_type) or {}).get("kind") != "shader":
            return False
        read = ptk.MaterialFamilies.read_of(stated)
        channel = str(stated.get("channel"))
        if not (cls._names(node_type, channel) or channel in ptk.MaterialWalk.MULTIPLIED.values()):
            return False
        turned = ptk.MaterialFamilies.turn_of(stated) != ptk.MaterialFamilies.AS_IT_IS
        return not (channel in _NORMAL_SLOTS and (read.get("output") or turned))

    @classmethod
    def wire(
        cls, mat, maps, plays: Sequence[Mapping[str, Any]] = (), seen: Mapping[str, Mapping[str, str]] = MappingProxyType({})
    ) -> List[str]:
        """Build *maps* on *mat* with nodes, each as a ``ptk.MaterialReading``
        states a map (its image, the channel it drives and how it reaches it:
        the output read, an inversion), so that :meth:`reading` then states of
        *mat* the maps it was given.

        A whole image goes from its Image Texture node's color; one component
        through a Separate Color, or from the node's alpha; an inversion
        through an Invert, and a gain through a multiply (a Math node for one
        number, a Vector Math that scales for a color: :meth:`gain` names
        where it is held); a
        normal map through a Normal Map node, and a bump
        over it; an occlusion, which the Principled BSDF has no input for,
        multiplied into Base Color as the engine builds it, over or under the
        base color's own map, whichever is wired first. One image is one
        Image Texture node, read as color where a
        map takes its color for a color channel, else as data (never
        Blender's load default: a PNG loads as sRGB, so a roughness map
        arrived gamma-decoded); one read by its alpha alone keeps its own. One that is
        tiled, turned or moved reads through a Mapping node, one for the maps that share it,
        and one turned about a point through a Vector Rotate after it. What tints an image
        is one node right after it (:meth:`_tinted`). One of a numbered sequence is an Image
        Sequence, an image of its own beside the same file's read alone.
        A material given an opacity or an emission map is set to show it, as the
        engine sets one it builds (``create_pbr_material``).

        Parameters:
            mat: The material to build on.
            maps: The maps, in any order.
            plays: The reading at each frame the scene plays (``ptk.MaterialReading.playing``),
                where it plays any: a map that moves has a Mapping to move it.
            seen: ``{channel: how its image is seen}``, in any words, where the caller sets that
                once this is built: two maps of one file seen otherwise are two nodes.

        Returns:
            What could not be built, a sentence each (``channel: why``): a
            channel its shader has no input for and nothing here
            multiplies in, a normal map not read whole. An image that is
            lost or does not open is named all the same.
        """
        import os

        from blendertk.mat_utils._mat_utils import _MatUtilsInternal

        maps = list(maps or ())
        cut = any(stated["channel"] == "opacity" for stated in maps)
        shader, sockets = cls._shader(mat, cut=cut) if mat is not None else (None, {})
        if shader is None:
            name = getattr(mat, "name", mat)
            return [f"{stated['channel']}: no surface shader is on '{name}' to build it on" for stated in maps]

        tree, registry = mat.node_tree, ptk.MapRegistry()
        spaces: Dict[str, str] = {}
        for stated in maps:
            held = registry.get(ptk.MapRegistry.resolve_type_from_channel(stated["channel"]))
            if held is None or ptk.MaterialFamilies.read_of(stated).get("output") == "a":
                continue  # alpha is never color managed
            file = os.path.normpath(str(stated["file"]))
            if held.color_space == "sRGB":
                spaces[file] = "sRGB"
            else:
                spaces.setdefault(file, "Non-Color")

        refused: List[str] = []
        images: Dict[Any, Any] = {}  # the Image Texture node of each file, as it is tiled, seen and named
        laid: Dict[str, Any] = {}  # and the first of each placement, by the map it is told by
        moved, tints, reels = (ptk.MaterialReading.moved(plays, what) for what in ("uv", "tint", "sequence"))
        tinted: Dict[Any, Any] = {}  # and what each gives, scaled and offset
        shared = {(stated.get("uv") or {}).get("shares") for stated in maps}
        splits: Dict[Any, Any] = {}  # and its Separate Color
        under = None  # the Normal Map built here: what its bump perturbs
        # The bump last, whatever the order given: it goes over the normal map.
        for stated in sorted(maps, key=lambda m: m["channel"] == "bump"):
            channel, file = str(stated["channel"]), os.path.normpath(str(stated["file"]))
            said = stated.get("names") or {}  # what a person named of its nodes (``MaterialReading.MAP_NODES``)
            read = ptk.MaterialFamilies.read_of(stated)
            output = read.get("output")
            before, inverted, after = turn = ptk.MaterialFamilies.turn_of(stated)
            socket = next((sockets[name] for name in cls._names(shader.bl_idname, channel) if name in sockets), None)
            # No input for it: multiplied into the channel that takes it so
            # (an occlusion into Base Color), as the engine builds one.
            into = None
            if socket is None:
                over = next((c for c, what in ptk.MaterialWalk.MULTIPLIED.items() if what == channel), None)
                into = next((sockets[name] for name in cls._names(shader.bl_idname, over or "") if name in sockets), None)
            if socket is None and into is None:
                refused.append(f"{channel}: the {shader.bl_label} has no input for it")
                continue
            if channel in _NORMAL_SLOTS and (output or turn != ptk.MaterialFamilies.AS_IT_IS):
                refused.append(f"{channel}: a normal map is read whole, as it is")
                continue

            uv = ptk.UvPlacement.of(stated.get("uv"))
            shares = (stated.get("uv") or {}).get("shares")
            root = str(shares or channel)
            # One node an image, as it lies, is seen and is named: two named apart stay two.
            sequence, one = ptk.ImageSequence.of(stated.get("sequence")), (stated.get("sequence") or {}).get("shares")
            at = file, uv, said.get("image"), root if moved.get(root) or shares == channel else ""
            at = (*at, sequence, str(one or channel) if reels.get(one or channel) or one == channel else "", str(sorted((seen.get(channel) or {}).items())))
            node = images.get(at)
            if node is None:
                image = cls._find_or_load_image(file, sequence is not None)
                if file in spaces:
                    try:
                        image.colorspace_settings.name = spaces[file]
                    except (AttributeError, TypeError):
                        pass
                node = images[at] = tree.nodes.new("ShaderNodeTexImage")
                cls._name(node, said.get("image"))
                node.image = image
                if sequence is not None:
                    cls._show(node, sequence)
                cls._place(tree, node, uv, said.get("placement"), bool(moved.get(root)) or root in shared, laid.get(root))
            laid.setdefault(root, node)

            source, tint = node.outputs["Alpha" if output == "a" else "Color"], ptk.MaterialReading.tint_of(stated)
            if tint and channel not in _NORMAL_SLOTS:
                tinter = stated["tint"].get("shares")
                way = node.name, source.name, str(tint), str(tinter or channel) if tints.get(tinter or channel) or tinter == channel else ""
                source = tinted[way] = tinted.get(way) or cls._tinted(tree, source, tint)
            if output and output != "a":
                split = splits.get(source.node.name)
                if split is None:
                    split = splits[source.node.name] = tree.nodes.new("ShaderNodeSeparateColor")
                    cls._name(split, said.get("separate"))
                    tree.links.new(source, split.inputs["Color"])
                source = split.outputs[{"r": "Red", "g": "Green", "b": "Blue"}[output]]
            # The one name a map states of a multiply is its first's: the one that puts an
            # occlusion in, else its gain's.
            gain = None if into is not None else said.get("multiply")
            if before != 1.0:
                source = cls._gained(tree, source, before, gain)
            if inverted:
                invert = tree.nodes.new("ShaderNodeInvert")
                cls._name(invert, said.get("invert"))
                invert.inputs["Fac"].default_value = 1.0
                tree.links.new(source, invert.inputs["Color"])
                source = invert.outputs["Color"]
            if after != 1.0:
                source = cls._gained(tree, source, after, gain if before == 1.0 else None)
            if into is not None:  # the multiply is the occlusion's node, named as that map states
                cls._name(_MatUtilsInternal._multiply_into(tree, into, source), said.get("multiply"))
                continue
            if channel in _NORMAL_SLOTS:
                normal_map = tree.nodes.new("ShaderNodeNormalMap")
                cls._name(normal_map, said.get("normal_map"))
                tree.links.new(source, normal_map.inputs["Color"])
                source = normal_map.outputs["Normal"]
                if channel == "normal":
                    under = source
            elif channel == "bump":
                bump = tree.nodes.new("ShaderNodeBump")
                cls._name(bump, said.get("bump"))
                tree.links.new(source, bump.inputs["Height"])
                if under is not None:
                    tree.links.new(under, bump.inputs["Normal"])
                source = bump.outputs["Normal"]
            if channel in ptk.MaterialWalk.MULTIPLIED:
                # Under an occlusion multiplied into it, never in its place.
                value = next(v for v, c in ptk.MaterialFamilies.VALUE_CHANNELS["pbr"].items() if c == channel)
                holders = cls._held(mat, cls.NODE_TABLE[shader.bl_idname], {value: [1.0, 1.0, 1.0]})
                socket = holders[0][0] if holders else socket
            tree.links.new(source, socket)
            if channel == "emission":  # the node's own strength is 0
                _MatUtilsInternal._set_principled_inputs(shader, {"Emission Strength": 1.0})
        return refused

    @staticmethod
    def _has_alpha(img) -> bool:
        """True when *img* carries an alpha channel.

        Every loaded image reports 4 ``channels``; the plane count tells: RGBA
        at 8 / 16 / 32 bits per channel is 32 / 64 / 128 (probed on Blender
        5.1: an RGBA PNG reads 32, an RGB one 24).
        """
        return getattr(img, "depth", 0) in (32, 64, 128)

    @staticmethod
    def _find_or_load_image(tex_path: str, sequence: bool = False):
        """The image of *tex_path*, a tile's whole set, loaded once: with *sequence*, the
        numbered sequence it is one of, an image of its own. One that is lost or does not
        open is named all the same (``_named_image``), for a person to relink."""
        import os

        import bpy

        from blendertk.mat_utils._mat_utils import _MatUtilsInternal

        norm = os.path.normpath(tex_path)
        for img in bpy.data.images:
            if (
                img.filepath
                and (img.source == "SEQUENCE") == sequence
                and os.path.normpath(bpy.path.abspath(img.filepath)) == norm
            ):
                return img
        if sequence:
            # Named, and read when shown: which of its files is the number's to say.
            image = _MatUtilsInternal._named_image(norm)
            image.source = "SEQUENCE"
            return image
        try:
            return _MatUtilsInternal._open_image(tex_path)
        except RuntimeError:
            return _MatUtilsInternal._named_image(norm)
