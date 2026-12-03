# !/usr/bin/python
# coding=utf-8
"""Build a material from a ``ptk.MaterialGraph`` document.

:class:`GraphRestorer` is :class:`GraphCollector`'s other half: every node of
the document made again with its settings, its values by socket identifier, a
ramp's stops and a curve's points, a group's tree and interface, labels and
frames, the links by named sockets, and the material's own settings. Each
image takes the fresh file of its map type from the textures given
(``ptk.MaterialGraph.rebind``: two images of one type take two files), else
the file the document kept.

A group is made new, never found by name in the file (a group of that name
there may hold another tree); two group nodes whose trees were saved alike
share the one made.

A file saved before the document had a version (nodes with ``bl_idname``, links
by socket position) is still built, by the reader that form always had
(:meth:`_GraphRestorerInternal._indexed`), and so is the parameter shorthand
``{"params": {...}}``.

Mirror of mayatk's ``GraphRestorer`` (name and job). ``import bpy`` is deferred
into the call bodies.
"""

import json
import logging
import os
from typing import Any, Dict, Mapping, Optional

import pythontk as ptk

_LOGGER = logging.getLogger(__name__)


class _GraphRestorerInternal:
    """The writing of plain data back onto Blender's own structures."""

    @classmethod
    def _apply(cls, struct, data: Mapping[str, Any]) -> None:
        """Set what *data* names on *struct*: a value, a structure it owns, a
        collection made to hold as many items as were saved."""
        properties = struct.bl_rna.properties
        for key, value in data.items():
            prop = properties.get(key)
            if prop is None:
                continue  # a property this Blender no longer has
            if prop.type == "POINTER":
                inner = getattr(struct, key, None)
                if inner is not None and isinstance(value, Mapping):
                    cls._apply(inner, value)
            elif prop.type == "COLLECTION":
                if isinstance(value, list):
                    cls._collection(getattr(struct, key), value)
            elif not prop.is_readonly:
                cls._set(struct, key, set(value) if prop.type == "ENUM" and prop.is_enum_flag else value)
        if struct.bl_rna.identifier == "CurveMapping":
            struct.update()

    @staticmethod
    def _set(struct, key: str, value: Any) -> None:
        try:
            setattr(struct, key, value)
        except (TypeError, ValueError, AttributeError):
            pass  # a value this Blender's property no longer takes: the default stands

    @classmethod
    def _collection(cls, collection, items) -> None:
        """Make *collection* hold *items*. A ramp's stops and a curve's points
        are made in order (a new one is placed where it was saved, since each
        keeps itself sorted); any other collection keeps its length and takes
        the values item by item."""
        items = [item for item in items if isinstance(item, Mapping)]
        if items and "position" in items[0] and hasattr(collection, "new"):
            while len(collection) > 1:
                collection.remove(collection[-1])
            cls._apply(collection[0], items[0])
            for item in items[1:]:
                cls._apply(collection.new(float(item.get("position", 0.0))), item)
            return
        if items and "location" in items[0] and hasattr(collection, "new"):
            while len(collection) > 2 and len(collection) > len(items):
                collection.remove(collection[-1])
            for index, item in enumerate(items):
                x, y = (list(item["location"]) + [0.0, 0.0])[:2]
                point = collection[index] if index < len(collection) else collection.new(float(x), float(y))
                cls._apply(point, item)
            return
        for item, saved in zip(collection, items):
            cls._apply(item, saved)

    @staticmethod
    def _socket(sockets, identifier: str, renamed: Optional[Mapping[str, str]] = None):
        """The socket saved as *identifier*: by the identifier a rebuilt group
        gave it (*renamed*), by its identifier, else by its name among the
        enabled ones."""
        identifier = (renamed or {}).get(identifier, identifier)
        for socket in sockets:
            if socket.identifier == identifier:
                return socket
        for socket in sockets:
            if socket.enabled and socket.name == identifier:
                return socket
        return None

    @classmethod
    def _interface(cls, group, items) -> Dict[str, str]:
        """*group*'s sockets and panels made in the order they were saved.
        Returns ``{saved identifier: the new socket's}``: a group built again
        gives its sockets identifiers of its own."""
        renamed: Dict[str, str] = {}
        panels: Dict[int, Any] = {}
        for index, saved in enumerate(items or ()):
            parent = panels.get(saved.get("panel"))
            if saved.get("kind") == "panel":
                item = group.interface.new_panel(saved.get("name") or "Panel")
                if parent is not None:
                    group.interface.move_to_parent(item, parent, len(parent.interface_items))
                panels[index] = item
            else:
                item = group.interface.new_socket(
                    name=saved.get("name") or "Socket",
                    in_out=saved.get("in_out") or "INPUT",
                    socket_type=saved.get("socket_type") or "NodeSocketFloat",
                    parent=parent,
                )
                if saved.get("identifier"):
                    renamed[saved["identifier"]] = item.identifier
            cls._apply(item, saved.get("settings") or {})
        return renamed

    @classmethod
    def _load_image(cls, entry: Mapping[str, Any], fresh: Optional[str]):
        """The image an entry names: its fresh file, else the file it kept;
        None where neither is on disk. An image that was tiled is tiled again
        where its file is one of a tile set on disk: Blender then reads the
        path as the set's pattern and finds every tile itself."""
        import bpy

        path = fresh or entry.get("file")
        if not path:
            return None
        tiles = list(entry.get("tiles") or ())
        if ptk.TiledPath.has_token(path):  # the kept pattern: one real tile stands for it
            path = ptk.TiledPath.spell(path, tiles[0] if tiles else 1001)
        if not os.path.isfile(path):
            return None
        image = bpy.data.images.load(path, check_existing=True)
        if tiles and len(ptk.MapFactory.get_tile_paths(path)) > 1:
            image.source = "TILED"
        colorspace = entry.get("colorspace")
        if colorspace:
            try:
                image.colorspace_settings.name = colorspace
            except (TypeError, ValueError):
                pass
        return image


    @staticmethod
    def _indexed(data: Mapping[str, Any], name: Optional[str] = None, textures=None):
        """The material a file of the OLDER form describes: nodes by
        ``bl_idname`` with a short list of properties and their unlinked inputs
        by position, links by socket position, one file per map type. Kept as
        it was, since a saved template is published data; nothing writes this
        form any more.

        The parameter shorthand ``{"params": {input: value}}`` (no nodes)
        builds a plain Principled material with those inputs set.
        """
        import bpy

        from blendertk.mat_utils._mat_utils import MatUtils

        nodes_data = data.get("nodes") or []
        if not nodes_data and isinstance(data.get("params"), Mapping):
            material = MatUtils.create_mat("standard", name=name or "ShaderTemplate")
            MatUtils._set_principled_inputs(MatUtils._principled_node(material), data["params"])
            return material

        material = bpy.data.materials.new(name or "ShaderTemplate")
        tree = MatUtils.get_node_tree(material, create=True)
        tree.nodes.clear()

        by_type: Dict[str, str] = {}
        files = [str(t) for t in textures or () if t and os.path.isfile(str(t))]
        for path, map_type in ptk.MapFactory.resolve_map_types(files).items():
            if map_type:
                by_type.setdefault(map_type, path)

        made: Dict[str, Any] = {}
        for entry in nodes_data:
            try:
                node = tree.nodes.new(entry["bl_idname"])
            except RuntimeError:
                continue  # a node type this Blender does not have: its links drop
            node.location = entry.get("location", (0, 0))
            for key, value in (entry.get("props") or {}).items():
                if hasattr(node, key):
                    _GraphRestorerInternal._set(node, key, value)
            if entry["bl_idname"] == "ShaderNodeTexImage" and by_type.get(entry.get("map_type") or ""):
                node.image = bpy.data.images.load(by_type[entry["map_type"]], check_existing=True)
                if entry.get("colorspace"):
                    _GraphRestorerInternal._set(node.image.colorspace_settings, "name", entry["colorspace"])
            for index, value in (entry.get("inputs") or {}).items():
                index = int(index)
                if index < len(node.inputs) and hasattr(node.inputs[index], "default_value"):
                    _GraphRestorerInternal._set(node.inputs[index], "default_value", value)
            made[entry["name"]] = node

        for link in data.get("links") or ():
            source, target = made.get(link["from_node"]), made.get(link["to_node"])
            if source is None or target is None:
                continue
            output, slot = link["from_socket"], link["to_socket"]
            if output < len(source.outputs) and slot < len(target.inputs):
                try:
                    tree.links.new(source.outputs[output], target.inputs[slot])
                except (RuntimeError, IndexError):
                    pass
        return material


class GraphRestorer(_GraphRestorerInternal):
    """Builds a material from a ``ptk.MaterialGraph`` document."""

    @classmethod
    def restore(cls, document: Mapping[str, Any], name: Optional[str] = None, textures=None, logger=None):
        """The material *document* describes, made new.

        Parameters:
            document: A ``ptk.MaterialGraph`` document; or a file saved in the
                older form, or the ``{"params": {...}}`` shorthand.
            name: The material's name (default: the document's, else
                ``ShaderTemplate``).
            textures: Files each image is rebound to by map type; an image none
                of them fits takes the file the document kept, where it did.
            logger: Where what could not be built is said.

        Returns:
            The material.

        Raises:
            ValueError: *document* is of this form and is not sound
                (``ptk.MaterialGraph.problems``).
        """
        import bpy

        from blendertk.mat_utils._mat_utils import MatUtils

        logger = logger or _LOGGER
        if "version" not in document:
            return cls._indexed(document, name=name, textures=textures)
        problems = ptk.MaterialGraph.problems(document)
        if problems:
            raise ValueError("not a graph a material can be built from: " + "; ".join(problems[:6]))
        material = bpy.data.materials.new(name or document.get("name") or "ShaderTemplate")
        tree = MatUtils.get_node_tree(material, create=True)
        tree.nodes.clear()
        files = [str(t) for t in textures or () if t and os.path.isfile(str(t))]
        cls._build(tree, document, ptk.MaterialGraph.rebind(document, files), "", logger, {}, {})
        cls._apply(material, document.get("settings") or {})
        for key, value in (document.get("properties") or {}).items():
            material[key] = value
        return material

    @classmethod
    def _build(
        cls,
        tree,
        document: Mapping[str, Any],
        bound: Mapping[str, str],
        where: str,
        logger,
        renamed: Mapping[str, str],
        groups: Dict[str, Any],
    ) -> None:
        """*document*'s nodes and links made in *tree*.

        Parameters:
            tree: The node tree to fill (emptied by the caller).
            document: The tree's document.
            bound: ``{image path: fresh file}`` (``ptk.MaterialGraph.rebind``).
            where: The path of the group this tree is, for image paths and
                for what is said (``wear/``).
            logger: Where what could not be built is said.
            renamed: ``{saved identifier: new}`` for this tree's own interface
                (its Group Input and Group Output nodes' sockets).
            groups: The groups this build has made, by their saved tree, so
                two nodes of one saved tree share one group.
        """
        import bpy

        made: Dict[str, Any] = {}
        sockets_of: Dict[str, Mapping[str, str]] = {}
        for entry in document.get("nodes") or ():
            try:
                node = tree.nodes.new(entry["type"])
            except RuntimeError:
                logger.warning(f"{where}{entry['id']}: this Blender has no node of type {entry['type']}; left out.")
                continue
            node.name = entry["id"]
            node.label = entry.get("label") or ""
            node.location = entry.get("location") or (0.0, 0.0)
            if entry["type"] in ("NodeGroupInput", "NodeGroupOutput"):
                sockets_of[entry["id"]] = renamed
            inner = entry.get("tree")
            if inner is not None:
                key = json.dumps(inner, sort_keys=True, default=str)
                if key not in groups:
                    group = bpy.data.node_groups.new(inner.get("name") or entry["id"], "ShaderNodeTree")
                    own = cls._interface(group, (inner.get("settings") or {}).get("interface"))
                    cls._build(group, inner, bound, f"{where}{entry['id']}/", logger, own, groups)
                    groups[key] = (group, own)
                node.node_tree, sockets_of[entry["id"]] = groups[key]
            cls._apply(node, entry.get("settings") or {})
            if entry.get("image") is not None:
                image = cls._load_image(entry["image"], bound.get(f"{where}{entry['id']}"))
                if image is not None:
                    node.image = image
                elif entry["image"].get("file") or entry["image"].get("stored"):
                    logger.warning(f"{where}{entry['id']}: its image is not on disk; the node is left without one.")
            for sockets, saved in ((node.inputs, entry.get("values")), (node.outputs, entry.get("outputs"))):
                for identifier, value in (saved or {}).items():
                    socket = cls._socket(sockets, identifier, sockets_of.get(entry["id"]))
                    if socket is not None and hasattr(socket, "default_value"):
                        cls._set(socket, "default_value", value)
            made[entry["id"]] = node
        for entry in document.get("nodes") or ():
            node, parent = made.get(entry["id"]), made.get(entry.get("parent"))
            if node is not None and parent is not None:
                node.parent = parent
                node.location = entry.get("location") or (0.0, 0.0)
        for link in document.get("links") or ():
            source, target = made.get(link["source"]), made.get(link["target"])
            if source is None or target is None:
                continue
            output = cls._socket(source.outputs, link["output"], sockets_of.get(link["source"]))
            slot = cls._socket(target.inputs, link["input"], sockets_of.get(link["target"]))
            if output is None or slot is None:
                logger.warning(
                    f"{where}{link['source']}.{link['output']} -> {link['target']}.{link['input']}: "
                    "a socket is not there; left out."
                )
                continue
            try:
                tree.links.new(output, slot)
            except RuntimeError:
                pass
