# !/usr/bin/python
# coding=utf-8
"""Capture a material's node graph as a ``ptk.MaterialGraph`` document.

:class:`GraphCollector` reads what Blender's own graph holds, with no list of
node types or properties to keep: every node's settable properties off the
node's own description (its RNA), every unlinked input by the socket's
identifier, a constant node's output, a ramp's stops and a curve's points, a
group's tree and interface as a document of its own, labels and frames, and
the material's settings and custom properties.

Every settable value is stated, one still at its default too: a document then
builds the same graph in a Blender whose defaults have moved, and a new node's
state is not its RNA default in any case (a Principled BSDF is made with
another distribution than the one its property declares).

A group's sockets are stated by their names (a second of a name numbered, as
Blender numbers a node's own), never by the identifiers Blender generates for
them: a group built again gets other identifiers, and the same graph must
capture as the same document.

What a document does not carry: a reference to another datablock (an object a
Texture Coordinate node reads, a script, an IES file), since a template is
rebuilt in another file; and a stored image's pixels.

Mirror of mayatk's ``GraphCollector`` (name and job); the document is the one
form both write (``ptk.MaterialGraph``).

``import bpy`` is deferred into the call bodies.
"""

import os
from typing import Any, Dict, List, Optional

import pythontk as ptk


class _GraphCollectorInternal:
    """The reading of Blender's own descriptions, kept apart from the document."""

    #: Properties that are a view's state, never the graph's.
    UI_ONLY = frozenset({"select", "show_options", "show_preview", "show_texture"})

    #: Material properties a capture does not keep: its tree is the document's
    #: nodes, and the rest are the editor's own.
    MATERIAL_SKIP = frozenset(
        {"use_nodes", "node_tree", "paint_active_slot", "paint_clone_slot", "preview_render_type", "use_preview_world"}
    )

    #: What an interface item states beside its settings.
    INTERFACE_SKIP = frozenset({"name", "socket_type", "bl_socket_idname"})

    #: How deep a property's own structures are followed (a ramp, a curve's points).
    DEPTH = 6

    @staticmethod
    def _plain(value: Any) -> Any:
        """*value* as plain data: a number, a string, a flag, or a list of them."""
        if isinstance(value, (bool, int, float, str)) or value is None:
            return value
        if isinstance(value, (set, frozenset)):
            return sorted(str(v) for v in value)
        try:
            return [_GraphCollectorInternal._plain(v) for v in value]
        except TypeError:
            return str(value)

    @classmethod
    def _struct(cls, struct, skip=frozenset(), depth: int = 0) -> Dict[str, Any]:
        """What *struct* holds, by property name: each settable value, each
        structure it owns (a ramp, a curve mapping) as a mapping, each
        collection as a list of its items."""
        import bpy

        found: Dict[str, Any] = {}
        if depth > cls.DEPTH:
            return found
        for prop in struct.bl_rna.properties:
            key = prop.identifier
            if key in skip or key in cls.UI_ONLY or key == "rna_type" or getattr(prop, "is_deprecated", False):
                continue
            kind = prop.type
            try:
                value = getattr(struct, key)
            except Exception:  # noqa: BLE001 -- a property this Blender cannot read here
                continue
            if kind in ("BOOLEAN", "INT", "FLOAT", "STRING", "ENUM"):
                if not prop.is_readonly:
                    found[key] = cls._plain(value)
            elif kind == "POINTER":
                if value is None or isinstance(value, bpy.types.ID):
                    continue  # a datablock is named where the document has a place for it
                inner = cls._struct(value, depth=depth + 1)
                if inner:
                    found[key] = inner
            elif kind == "COLLECTION":
                items = [cls._struct(item, depth=depth + 1) for item in value]
                if any(items):
                    found[key] = items
        return found

    @staticmethod
    def _image_label(image) -> str:
        """The name an image's map type is read from: its file's, else the
        datablock's without the suffix Blender gives a second one of a name."""
        from blendertk.core_utils._core_utils import CoreUtils
        from blendertk.mat_utils._mat_utils import MatUtils

        path = MatUtils._abspath(image)
        return os.path.basename(path) if path else CoreUtils.strip_dup_suffix(image.name)

    @classmethod
    def _image(cls, image, map_types: Dict[str, Optional[str]], files: bool) -> Dict[str, Any]:
        from blendertk.mat_utils._mat_utils import MatUtils

        entry: Dict[str, Any] = {}
        if map_types.get(image.name):
            entry["map_type"] = map_types[image.name]
        entry["colorspace"] = image.colorspace_settings.name
        if image.source == "TILED":
            entry["tiles"] = [tile.number for tile in image.tiles]
        if image.packed_file:
            entry["stored"] = True
        if files and image.filepath:
            entry["file"] = MatUtils._abspath(image).replace("\\", "/")
        return entry

    @staticmethod
    def _socket_names(tree) -> Dict[str, str]:
        """``{identifier: the name a document states}`` for the sockets of
        *tree*'s interface: each socket's own name, a later one of a name
        numbered (``Color``, ``Color_001``), in interface order."""
        named: Dict[str, str] = {}
        taken = set()
        for item in tree.interface.items_tree:
            if item.item_type != "SOCKET":
                continue
            name, count = item.name, 0
            while name in taken:
                count += 1
                name = f"{item.name}_{count:03d}"
            taken.add(name)
            named[item.identifier] = name
        return named

    @classmethod
    def _interface(cls, tree, named: Dict[str, str]) -> List[Dict[str, Any]]:
        """A group's own sockets and panels, in order: what its group node
        shows. A socket states the identifier its links are saved by
        (*named*: :meth:`_socket_names`)."""
        found: List[Dict[str, Any]] = []
        for item in tree.interface.items_tree:
            entry: Dict[str, Any] = {"kind": item.item_type.lower(), "name": item.name}
            if item.parent is not None and item.parent.index >= 0:
                entry["panel"] = item.parent.index
            if item.item_type == "SOCKET":
                entry.update(identifier=named[item.identifier], in_out=item.in_out, socket_type=item.socket_type)
            settings = cls._struct(item, skip=cls.INTERFACE_SKIP)
            if settings:
                entry["settings"] = settings
            found.append(entry)
        return found


class GraphCollector(_GraphCollectorInternal):
    """Captures a material's node graph as a ``ptk.MaterialGraph`` document."""

    #: The word the document carries for whose node types these are.
    APP = "blender"

    @classmethod
    def collect(cls, material, files: bool = False) -> Dict[str, Any]:
        """The document of *material*'s graph; ``{}`` for a material with no tree.

        Parameters:
            material: A Blender material.
            files: Keep each image's file. Off, an image is stated by its map
                type alone, which is what a template rebinds a fresh file by;
                on, the graph rebuilds on the same files.
        """
        from blendertk.mat_utils._mat_utils import MatUtils

        tree = MatUtils.get_node_tree(material)
        if tree is None:
            return {}
        document = cls._tree(tree, files, cls._map_types(tree))
        document["name"] = material.name
        settings = cls._struct(material, skip=cls._base_properties("ID") | cls.MATERIAL_SKIP)
        if settings:
            document["settings"] = settings
        declared = {prop.identifier for prop in material.bl_rna.properties}
        properties = {
            key: cls._plain(material[key])
            for key in material.keys()
            if key not in declared and isinstance(cls._plain(material[key]), (bool, int, float, str, list))
        }
        if properties:
            document["properties"] = properties
        return document

    @staticmethod
    def _base_properties(type_name: str) -> frozenset:
        import bpy

        return frozenset(prop.identifier for prop in getattr(bpy.types, type_name).bl_rna.properties)

    @classmethod
    def _map_types(cls, tree) -> Dict[str, Optional[str]]:
        """``{image name: map type}`` for every image of *tree*, its groups'
        too: one set, read together (``MapFactory.resolve_map_types``)."""
        labels: Dict[str, str] = {}

        def gather(found, visited):
            if found is None or found.name in visited:
                return
            visited.add(found.name)
            for node in found.nodes:
                if node.bl_idname == "ShaderNodeTexImage" and getattr(node, "image", None):
                    labels[node.image.name] = cls._image_label(node.image)
                elif getattr(node, "node_tree", None) is not None:
                    gather(node.node_tree, visited)

        gather(tree, set())
        types = ptk.MapFactory.resolve_map_types(list(dict.fromkeys(labels.values()))) if labels else {}
        return {name: types.get(label) for name, label in labels.items()}

    @classmethod
    def _tree(
        cls,
        tree,
        files: bool,
        map_types: Dict[str, Optional[str]],
        depth: int = 0,
        own: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        """One node tree as a document: a material's, or a group's (*own*:
        the names of its own interface's sockets)."""
        base = cls._base_properties("Node")
        named: Dict[str, Dict[str, str]] = {}  # node name -> the names of its sockets, where a group gives them
        for node in tree.nodes:
            if node.bl_idname in ("NodeGroupInput", "NodeGroupOutput"):
                named[node.name] = own or {}
            elif getattr(node, "node_tree", None) is not None:
                named[node.name] = cls._socket_names(node.node_tree)

        def stated(node, socket) -> str:
            return named.get(node.name, {}).get(socket.identifier, socket.identifier)

        nodes: List[Dict[str, Any]] = []
        for node in tree.nodes:
            entry: Dict[str, Any] = {"id": node.name, "type": node.bl_idname}
            if node.label:
                entry["label"] = node.label
            if node.parent is not None:
                entry["parent"] = node.parent.name
            entry["location"] = [round(node.location.x, 1), round(node.location.y, 1)]
            settings = cls._struct(node, skip=base | {"image", "node_tree"})
            for flag in ("mute", "hide"):
                if getattr(node, flag, False):
                    settings[flag] = True
            if settings:
                entry["settings"] = settings
            values = {
                stated(node, socket): cls._plain(socket.default_value)
                for socket in node.inputs
                if socket.enabled and not socket.is_linked and hasattr(socket, "default_value")
            }
            if values:
                entry["values"] = values
            if not len(node.inputs) and node.bl_idname != "NodeGroupInput":  # a constant: its value is its output's
                outputs = {
                    stated(node, socket): cls._plain(socket.default_value)
                    for socket in node.outputs
                    if hasattr(socket, "default_value")
                }
                if outputs:
                    entry["outputs"] = outputs
            if node.bl_idname == "ShaderNodeTexImage" and getattr(node, "image", None):
                entry["image"] = cls._image(node.image, map_types, files)
            inner = getattr(node, "node_tree", None)
            if inner is not None and depth < cls.DEPTH:
                entry["tree"] = cls._tree(inner, files, map_types, depth + 1, named[node.name])
                entry["tree"]["name"] = inner.name
                interface = cls._interface(inner, named[node.name])
                if interface:
                    entry["tree"]["settings"] = {"interface": interface}
            nodes.append(entry)
        links = [
            {
                "source": link.from_node.name,
                "output": stated(link.from_node, link.from_socket),
                "target": link.to_node.name,
                "input": stated(link.to_node, link.to_socket),
            }
            for link in tree.links
        ]
        return {"version": ptk.MaterialGraph.VERSION, "app": cls.APP, "nodes": nodes, "links": links}
