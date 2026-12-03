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

from typing import Any, Dict, List, Optional, Tuple

import pythontk as ptk

from blendertk.mat_utils._mat_utils import _PRINCIPLED_LOBES

# (slot key) -> candidate Principled-BSDF input socket names, tried in order (covers the
# Blender-version rename of "Emission" -> "Emission Color"). Keys are mayatk's
# ``ShaderAttrs`` fields, so a manifest crosses the bridge slot for slot -- the OpenPBR lobes
# included, taken from the Game Shader's Principled table so the two cannot drift.
# ``specular`` is the TINT (``Specular Tint``), as on Maya's surfaces; the level that
# ``Specular IOR Level`` holds -- and Blender < 4.0's ``Specular`` -- is ``specularWeight``.
# Filed under ``specular``, a level map crossed into Maya's specular COLOUR.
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

# Slots whose input is a tangent-space normal: restored through a Normal Map node.
_NORMAL_SLOTS = ("normal", "coatNormal")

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
    #: legacy MixRGB) that mixes or multiplies, and a Math node that multiplies
    #: or thresholds (the cutout ``MatUtils`` builds), is its one image's map.
    NODE_TABLE: Dict[str, Dict[str, Any]] = {
        "ShaderNodeTexImage": {"kind": "image", "outputs": {"Color": "rgb", "Alpha": "a"}},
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
            "kind": {"by": "blend_type", "when": {"MIX": "mix", "MULTIPLY": "mix"}},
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
        },
        "ShaderNodeMixRGB": {
            "kind": {"by": "blend_type", "when": {"MIX": "mix", "MULTIPLY": "mix"}},
            "inputs": {"Fac": "factor", "Color1": "a", "Color2": "b"},
            "outputs": {"Color": "out"},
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
        },
    }

    @classmethod
    def build(cls, objects: List) -> Dict[str, Any]:
        """Build a manifest from the materials assigned to *objects*.

        Parameters:
            objects: Blender objects (or object names).

        Returns:
            Manifest dict ready for serialisation.
        """
        from blendertk.mat_utils._mat_utils import MatUtils

        manifest: Dict[str, Any] = {"materials": {}}
        for mat in MatUtils.get_mats(objects):
            data = cls._process_material(mat)
            if data:
                manifest["materials"][mat.name] = data
        return manifest

    @classmethod
    def reading(cls, mat, stored: bool = False) -> Dict[str, Any]:
        """*mat* read into a ``ptk.MaterialReading``'s mapping: each image by
        the channel of its Principled BSDF it drives and how it reaches it
        (the output read, a scale and bias), and, in ``unread``, each channel
        no one image drives, with why.

        The one read of a Blender material (``ptk.MaterialWalk`` over its
        graph as data): through a reroute or a correction, a channel split, an
        invert, a normal map or a bump (its height map is the ``bump``
        channel, never the normal), a mix one image feeds, and node groups.

        Parameters:
            mat: A Blender material. One with no Principled BSDF reads as no maps.
            stored: State an image stored in the .blend, whose file is not on
                disk, by a copy of its bytes written out for it
                (``_MatUtilsInternal._stored_image_file``: a temp artifact, so
                only for a reader that takes the bytes now, a delivery; never
                one that keeps the path). Off, an image is stated by its own
                path, on disk or not.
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
    def _read(cls, mat, stored: bool = False) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        """``(reading, {channel: Image Texture node})`` of *mat*, from one
        capture of its graph (:meth:`reading`)."""
        graph, nodes = cls._graph(mat, stored)
        found = ptk.MaterialWalk.images(graph)
        return (
            ptk.MaterialWalk.read(graph, name=mat.name),
            {channel: nodes[node_id] for channel, node_id in found.items() if node_id in nodes},
        )

    @classmethod
    def _graph(cls, mat, stored: bool = False) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        """``(graph, {id: Image Texture node})``: *mat*'s node graph in the
        walk's form (``ptk.MaterialWalk.graph`` over ``GraphCollector``'s
        capture, by :attr:`NODE_TABLE`), each image stated by its file as a
        path of this machine, and the image nodes it lists by their ids there."""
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
    def _state_files(cls, document, tree, prefix: str, stored: bool, nodes: Dict[str, Any]) -> None:
        """State each image of *document* (a capture of *tree*) by its file as
        this machine opens it, a group's images too, and list its node in
        *nodes* under the id the walk gives it (``group/inner``)."""
        from blendertk.mat_utils._mat_utils import _MatUtilsInternal

        file_of = _MatUtilsInternal._stored_image_file if stored else _MatUtilsInternal._abspath
        for entry in document.get("nodes") or ():
            node = tree.nodes.get(entry.get("id"))
            if node is None:
                continue
            node_id = f"{prefix}{entry['id']}"
            if isinstance(entry.get("tree"), dict):
                cls._state_files(entry["tree"], node.node_tree, f"{node_id}/", stored, nodes)
            elif isinstance(entry.get("image"), dict):
                nodes[node_id] = node
                path = file_of(node.image)
                if path:
                    entry["image"]["file"] = path
                else:
                    entry["image"].pop("file", None)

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
        from blendertk.mat_utils._mat_utils import _MatUtilsInternal

        key = source_mat_name or mat_name
        mat_data = manifest.get("materials", {}).get(key, {})
        if not mat_data:
            return 0

        mat = bpy.data.materials.get(mat_name)
        node = _MatUtilsInternal._principled_node(mat)
        if node is None:
            return 0

        nt = mat.node_tree
        restored = 0
        under = None  # the Normal Map this restore builds: what its bump perturbs
        # The bump last, whatever the producer's key order: it goes over the normal map.
        for slot, tex_path in sorted(mat_data.items(), key=lambda item: item[0] == "bump"):
            # A height map is the normal input's, through a Bump node.
            socket_names = _SLOT_SOCKETS.get("normal" if slot == "bump" else slot)
            if not socket_names:
                continue
            socket = next(
                (node.inputs[n] for n in socket_names if n in node.inputs), None
            )
            if socket is None:
                continue

            img = cls._find_or_load_image(tex_path)
            if img is None:
                continue
            # Opacity is the image's ALPHA where it has one -- never colour
            # managed, so it leaves the colour space to the slot reading the
            # colour (a cutout shares its file with baseColor: retagged
            # Non-Color by whichever slot came last, the colour read as data).
            # Without alpha the output is a constant 1; the value is the
            # opacity then, read as data (mayatk's alphaIsLuminance rescue).
            from_alpha = slot == "opacity" and cls._has_alpha(img)
            # The slot's data, not Blender's load default: a fresh PNG loads as
            # sRGB, so every restored roughness / opacity / normal / lobe
            # weight was gamma-decoded. The registry's color_space says which.
            entry = ptk.MapRegistry().get(
                ptk.MapRegistry.resolve_type_from_channel(slot)
            )
            if entry is not None and not from_alpha:
                try:
                    img.colorspace_settings.name = (
                        "sRGB" if entry.color_space == "sRGB" else "Non-Color"
                    )
                except (AttributeError, TypeError):
                    pass

            img_node = nt.nodes.new("ShaderNodeTexImage")
            img_node.image = img
            if slot in _NORMAL_SLOTS:
                norm_node = nt.nodes.new("ShaderNodeNormalMap")
                nt.links.new(img_node.outputs["Color"], norm_node.inputs["Color"])
                nt.links.new(norm_node.outputs["Normal"], socket)
                if slot == "normal":
                    under = norm_node.outputs["Normal"]
            elif slot == "bump":
                bump_node = nt.nodes.new("ShaderNodeBump")
                nt.links.new(img_node.outputs["Color"], bump_node.inputs["Height"])
                if under is not None:
                    nt.links.new(under, bump_node.inputs["Normal"])
                nt.links.new(bump_node.outputs["Normal"], socket)
            else:
                out_key = "Alpha" if from_alpha else "Color"
                nt.links.new(img_node.outputs[out_key], socket)
            restored += 1

        return restored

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
        """Return an existing ``bpy.data.images`` entry for *tex_path*, or load a new one."""
        import os
        import bpy

        norm = os.path.normpath(tex_path)
        for img in bpy.data.images:
            if (
                img.filepath
                and os.path.normpath(bpy.path.abspath(img.filepath)) == norm
            ):
                return img
        try:
            return bpy.data.images.load(tex_path)
        except RuntimeError:
            return None
