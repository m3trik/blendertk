# !/usr/bin/python
# coding=utf-8
"""Material-to-texture manifest for bridge workflows -- mirror of mayatk's ``mat_utils.mat_manifest``.

Blender's PBR materials funnel through one universal shader (Principled BSDF), unlike Maya's
many shader types (lambert / blinn / aiStandardSurface / ...), so this needs no per-shader-type
registry like mayatk's ``ShaderAttributeMap`` -- one socket map covers every material.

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
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

import pythontk as ptk

from blendertk.mat_utils._mat_utils import _PRINCIPLED_LOBES

# (slot key) -> candidate Principled-BSDF input socket names, tried in order (covers the
# Blender-version rename of "Emission" -> "Emission Color"). Keys are mayatk's
# ``ShaderAttrs`` fields, so a manifest crosses the bridge slot for slot -- the OpenPBR lobes
# included, taken from the Game Shader's Principled table so the two cannot drift.
# ``specular`` is the TINT (``Specular Tint``), as on Maya's surfaces; the level that
# ``Specular IOR Level`` holds -- and Blender < 4.0's ``Specular`` -- is ``specularWeight``.
# Filed under ``specular``, a level map crossed into Maya's specular COLOR.
_SLOT_SOCKETS: Dict[str, tuple] = {
    "baseColor": ("Base Color",),
    "emission": ("Emission Color", "Emission"),
    "roughness": ("Roughness",),
    "metallic": ("Metallic",),
    "opacity": ("Alpha",),
    "normal": ("Normal",),
    "specularWeight": ("Specular IOR Level", "Specular"),
    **{
        channel: (socket,)
        for channel, socket in _PRINCIPLED_LOBES.items()
        if channel != "specularWeight"
    },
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
    channel's sockets (:data:`_SLOT_SOCKETS`), the rest on
    :data:`_VALUE_SOCKETS`, and one in another unit with its scale."""
    held = {
        socket: value
        for value, channel in ptk.MaterialFamilies.VALUE_CHANNELS["pbr"].items()
        for socket in _SLOT_SOCKETS.get(channel, ())
    }
    held.update(_VALUE_SOCKETS)
    return {
        socket: {"name": value, "scale": _VALUE_SCALES[value]} if value in _VALUE_SCALES else value
        for socket, value in held.items()
    }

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
    #: legacy MixRGB) that mixes, and a Math node that multiplies or thresholds
    #: (the cutout ``MatUtils`` builds), is its one image's map; so is a Mix
    #: that multiplies, but into Base Color: there the image Blender reads as
    #: data (``Non-Color``) is the occlusion the Principled BSDF has no input
    #: for, and what the multiply's other color input holds is the color under
    #: it (its ``values``).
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
            "values": {"A_Color": "a", "B_Color": "b"},
        },
        "ShaderNodeMixRGB": {
            "kind": {"by": "blend_type", "when": {"MIX": "mix", "MULTIPLY": "multiply"}},
            "inputs": {"Fac": "factor", "Color1": "a", "Color2": "b"},
            "outputs": {"Color": "out"},
            "values": {"Color1": "a", "Color2": "b"},
        },
        "ShaderNodeMath": {
            "kind": {"by": "operation", "when": {"MULTIPLY": "mix", "GREATER_THAN": "mix"}},
            "inputs": {"Value": "a", "Value_001": "b"},
            "outputs": {"Value": "out"},
        },
        **{
            node_type: {"kind": "pass", "inputs": {taken: "in"}, "outputs": {given: "out" for given in gives}}
            for node_type, (taken, gives) in _PASS_NODES.items()
        },
        "NodeGroupInput": {"kind": ptk.MaterialWalk.GROUP_INPUT},
        "NodeGroupOutput": {"kind": ptk.MaterialWalk.GROUP_OUTPUT},
        "ShaderNodeBsdfPrincipled": {
            "kind": "shader",
            "inputs": {socket: channel for channel, sockets in _SLOT_SOCKETS.items() for socket in sockets},
            "values": _shader_values(),
        },
    }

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
            mat: A Blender material. One with no Principled BSDF reads as no maps.
            stored: State an image stored in the .blend, whose file is not on
                disk, by a copy of its bytes written out for it
                (``_MatUtilsInternal._stored_image_file``: a temp artifact, so
                only for a reader that takes the bytes now, a delivery; never
                one that keeps the path). A callable states each image itself
                (``image -> path``, '' for none). Off, an image is stated by
                its own path, on disk or not.
        """
        return cls._read(mat, stored)[0]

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
    def _read(cls, mat, stored: _Stored = False) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        """``(reading, {channel: Image Texture node})`` of *mat*, from one
        capture of its graph (:meth:`reading`)."""
        graph, nodes = cls._graph(mat, stored)
        found = ptk.MaterialWalk.images(graph)
        return (
            ptk.MaterialWalk.read(graph, name=mat.name),
            {channel: nodes[node_id] for channel, node_id in found.items() if node_id in nodes},
        )

    @classmethod
    def _graph(cls, mat, stored: _Stored = False) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        """``(graph, {id: node})``: *mat*'s node graph in the walk's form
        (``ptk.MaterialWalk.graph`` over ``GraphCollector``'s capture, by
        :attr:`NODE_TABLE`), each image stated by its file as a path of this
        machine, and the nodes it lists by their ids there."""
        from blendertk.mat_utils._mat_utils import MatUtils, _MatUtilsInternal
        from blendertk.mat_utils.shader_templates.graph_collector import GraphCollector

        shader = _MatUtilsInternal._principled_node(mat)
        if shader is None:
            return {"nodes": [], "links": []}, {}
        document = GraphCollector.collect(mat, files=True)
        nodes: Dict[str, Any] = {}
        cls._state_files(document, MatUtils.get_node_tree(mat), "", stored, nodes)
        return ptk.MaterialWalk.graph(document, cls.NODE_TABLE, shader=shader.name), nodes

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

    @staticmethod
    def _placed(node) -> "ptk.UvPlacement":
        """How an Image Texture *node* lies: by the Mapping (Point) on its Vector, and on the
        UV map a UV Map node names before it."""

        def feeds(node):
            socket = node.inputs.get("Vector")
            return socket.links[0].from_node if socket is not None and socket.is_linked else None

        placed, source = ptk.UvPlacement(), feeds(node)
        if source is not None and source.type == "MAPPING" and source.vector_type == "POINT":
            location, rotation, scale = (source.inputs[name].default_value for name in ("Location", "Rotation", "Scale"))
            placed = ptk.UvPlacement((scale[0], scale[1]), math.degrees(rotation[2]), (location[0], location[1]))
            source = feeds(source)
        if source is not None and source.type == "UVMAP":
            placed = placed._replace(uv_set=source.uv_map)
        return placed

    @staticmethod
    def _place(tree, node, uv: "ptk.UvPlacement") -> None:
        """Lay the Image Texture *node* by *uv*, through a Mapping node, and a UV Map node
        where it names a set."""
        if uv == ptk.UvPlacement():
            return
        surface = tree.nodes.new("ShaderNodeUVMap" if uv.uv_set else "ShaderNodeTexCoord")
        if uv.uv_set:
            surface.uv_map = uv.uv_set
        if uv._replace(uv_set="") == ptk.UvPlacement():
            tree.links.new(surface.outputs["UV"], node.inputs["Vector"])
            return
        mapping = tree.nodes.new("ShaderNodeMapping")
        mapping.vector_type = "POINT"
        mapping.inputs["Location"].default_value = (*uv.offset, 0.0)
        mapping.inputs["Rotation"].default_value = (0.0, 0.0, math.radians(uv.rotation))
        mapping.inputs["Scale"].default_value = (*uv.scale, 1.0)
        tree.links.new(surface.outputs["UV"], mapping.inputs["Vector"])
        tree.links.new(mapping.outputs["Vector"], node.inputs["Vector"])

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
    # Wire
    # ------------------------------------------------------------------

    #: A map's scale and bias as a node here makes them: as it is, or inverted.
    _TURNS = ((1.0, 0.0), (-1.0, 1.0))

    # ------------------------------------------------------------------
    # Values
    # ------------------------------------------------------------------

    @classmethod
    def set_values(cls, mat, props) -> List[str]:
        """Set *mat* to a reading's values: each on the socket of its
        Principled BSDF that holds it, by the row of :attr:`NODE_TABLE`
        :meth:`reading` reads it by (``ptk.MaterialWalk.inputs``), so a value
        set here reads back as the number it was given.

        Parameters:
            mat: A Blender material.
            props: A ``ptk.MaterialReading``'s ``props``, in the ``pbr``
                family's vocabulary.

        A value the shader has no socket for is not set; the Principled BSDF
        has no base weight, so one goes into the base color. A socket a node
        feeds is left as it is: a map wired first keeps its channel. A color
        keeps its socket's alpha; a color into a number is its mean, and a
        number into a color fills it. An opacity under 1 sets the blend mode
        a map's does (:meth:`wire`). A base color under an occlusion
        multiplied into it is set where the graph holds it, on the multiply's
        other color input (``ptk.MaterialWalk.holders``).

        Returns:
            The sockets set, by name; one of another node as ``node.socket``
            (its identifier).
        """
        from blendertk.mat_utils._mat_utils import _MatUtilsInternal

        shader = _MatUtilsInternal._principled_node(mat) if mat is not None else None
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
            socket = shader.inputs.get(name)
            if socket is None or socket.is_linked or not hasattr(socket, "default_value"):
                continue
            try:
                held = list(socket.default_value)
            except TypeError:  # a number
                fitted[name] = ptk.MaterialFamilies.opacity_scalar(number)
                continue
            color = list(number) if isinstance(number, list) else [number] * 3
            fitted[name] = color[: len(held)] + held[len(color) :]
        done = _MatUtilsInternal._set_principled_inputs(shader, fitted)
        if "Alpha" in done and fitted["Alpha"] < 1.0:
            _MatUtilsInternal._enable_alpha_blend(mat)
        return held_on + list(done)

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

        False for any node but the Principled BSDF, for a channel it has no
        input for (an occlusion is multiplied into Base Color), and for a read
        no node here makes.
        """
        if node_type != "ShaderNodeBsdfPrincipled":
            return False
        read = ptk.MaterialFamilies.read_of(stated)
        turn = (read.get("scale", 1.0), read.get("bias", 0.0))
        channel = str(stated.get("channel"))
        # A height map is the normal input's, through a Bump node.
        slot = "normal" if channel == "bump" else channel
        if turn not in cls._TURNS or not (_SLOT_SOCKETS.get(slot) or channel in ptk.MaterialWalk.MULTIPLIED.values()):
            return False
        return not (channel in _NORMAL_SLOTS and (read.get("output") or turn != cls._TURNS[0]))

    @classmethod
    def wire(cls, mat, maps) -> List[str]:
        """Build *maps* on *mat* with nodes, each as a ``ptk.MaterialReading``
        states a map (its image, the channel it drives and how it reaches it:
        the output read, an inversion), so that :meth:`reading` then states of
        *mat* the maps it was given.

        A whole image goes from its Image Texture node's color; one component
        through a Separate Color, or from the node's alpha; an inversion
        through an Invert; a normal map through a Normal Map node, and a bump
        over it; an occlusion, which the Principled BSDF has no input for,
        multiplied into Base Color as the engine builds it, over or under the
        base color's own map, whichever is wired first. One image is one
        Image Texture node, read as color where a
        map takes its color for a color channel, else as data (never
        Blender's load default: a PNG loads as sRGB, so a roughness map
        arrived gamma-decoded); one read by its alpha alone keeps its own. One that is
        tiled, turned or moved reads through a Mapping node.
        A material given an opacity or an emission map is set to show it, as the
        engine sets one it builds (``create_pbr_material``).

        Parameters:
            mat: The material to build on.
            maps: The maps, in any order.

        Returns:
            What could not be built, a sentence each (``channel: why``): a
            channel the Principled BSDF has no input for and nothing here
            multiplies in, a scale and bias that is no inversion. An image that is
            lost or does not open is named all the same.
        """
        import os

        from blendertk.mat_utils._mat_utils import _MatUtilsInternal

        maps = list(maps or ())
        shader = _MatUtilsInternal._principled_node(mat) if mat is not None else None
        if shader is None:
            name = getattr(mat, "name", mat)
            return [f"{stated['channel']}: no Principled BSDF is on '{name}' to build it on" for stated in maps]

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
        images: Dict[Any, Any] = {}  # the Image Texture node of each file, as it is tiled
        splits: Dict[Any, Any] = {}  # and its Separate Color
        under = None  # the Normal Map built here: what its bump perturbs
        # The bump last, whatever the order given: it goes over the normal map.
        for stated in sorted(maps, key=lambda m: m["channel"] == "bump"):
            channel, file = str(stated["channel"]), os.path.normpath(str(stated["file"]))
            read = ptk.MaterialFamilies.read_of(stated)
            output = read.get("output")
            turn = (read.get("scale", 1.0), read.get("bias", 0.0))
            if turn not in cls._TURNS:
                refused.append(
                    f"{channel}: a scale of {turn[0]:g} with a bias of {turn[1]:g} is no inversion, "
                    "and no node here builds it"
                )
                continue
            inverted = turn != cls._TURNS[0]
            # A height map is the normal input's, through a Bump node.
            names = _SLOT_SOCKETS.get("normal" if channel == "bump" else channel) or ()
            socket = next((shader.inputs[n] for n in names if n in shader.inputs), None)
            # No input for it: multiplied into the channel that takes it so
            # (an occlusion into Base Color), as the engine builds one.
            into = None
            if socket is None:
                over = next((c for c, what in ptk.MaterialWalk.MULTIPLIED.items() if what == channel), None)
                into = next((shader.inputs[n] for n in _SLOT_SOCKETS.get(over) or () if n in shader.inputs), None)
            if socket is None and into is None:
                refused.append(f"{channel}: the Principled BSDF has no input for it")
                continue
            if channel in _NORMAL_SLOTS and (output or inverted):
                refused.append(f"{channel}: a normal map is read whole, as it is")
                continue

            uv = ptk.UvPlacement.of(stated.get("uv"))
            node = images.get((file, uv))
            if node is None:
                image = cls._find_or_load_image(file)
                if file in spaces:
                    try:
                        image.colorspace_settings.name = spaces[file]
                    except (AttributeError, TypeError):
                        pass
                node = images[file, uv] = tree.nodes.new("ShaderNodeTexImage")
                node.image = image
                cls._place(tree, node, uv)

            if output == "a":
                source = node.outputs["Alpha"]
            elif output:
                split = splits.get(node.name)
                if split is None:
                    split = splits[node.name] = tree.nodes.new("ShaderNodeSeparateColor")
                    tree.links.new(node.outputs["Color"], split.inputs["Color"])
                source = split.outputs[{"r": "Red", "g": "Green", "b": "Blue"}[output]]
            else:
                source = node.outputs["Color"]
            if inverted:
                invert = tree.nodes.new("ShaderNodeInvert")
                invert.inputs["Fac"].default_value = 1.0
                tree.links.new(source, invert.inputs["Color"])
                source = invert.outputs["Color"]
            if into is not None:
                _MatUtilsInternal._multiply_into(tree, into, source)
                continue
            if channel in _NORMAL_SLOTS:
                normal_map = tree.nodes.new("ShaderNodeNormalMap")
                tree.links.new(source, normal_map.inputs["Color"])
                source = normal_map.outputs["Normal"]
                if channel == "normal":
                    under = source
            elif channel == "bump":
                bump = tree.nodes.new("ShaderNodeBump")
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
            if channel == "opacity":
                _MatUtilsInternal._enable_alpha_blend(mat)
            elif channel == "emission":  # the node's own strength is 0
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
    def _find_or_load_image(tex_path: str):
        """The image of *tex_path*, a tile's whole set, loaded once. One that is lost or
        does not open is named all the same (``_named_image``), for a person to relink."""
        import os

        import bpy

        from blendertk.mat_utils._mat_utils import _MatUtilsInternal

        norm = os.path.normpath(tex_path)
        for img in bpy.data.images:
            if (
                img.filepath
                and os.path.normpath(bpy.path.abspath(img.filepath)) == norm
            ):
                return img
        try:
            return _MatUtilsInternal._open_image(tex_path)
        except RuntimeError:
            return _MatUtilsInternal._named_image(norm)
