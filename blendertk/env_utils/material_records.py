# !/usr/bin/python
# coding=utf-8
"""The ``materials`` record's Blender producer -- mirror of mayatk's
``env_utils.material_records``.

Every material an export ships, read from the file as staged for the write
into the host-free model that states it (``ptk.MaterialFamilies``): the
record the FBX carries (``ptk.SceneRecords.MATERIALS``, literal glTF 2.0),
which the GLB built from that FBX copies as its own materials and a Unity import
shades from. Its one write is glTF's own cost: each material's metal and
roughness maps packed into one image, a delivery file written into the pack
store and never into a source folder
(``ptk.MaterialFamilies.pack_metallic_roughness``), which the delivery embeds
with the other maps (``ptk.FbxMedia.embed_dependencies``). Read here rather than from
the written file: Blender's FBX writer turns a Principled BSDF into a Phong
(metallic in ``ReflectionFactor``, roughness as ``((1 - r) * 10)^2``
shininess), which no reader of the file can tell from an authored one.

This module only GATHERS: a Principled BSDF's sockets in the ``pbr``
vocabulary, an Emission-only surface as ``unlit``, and the material's reading
(:meth:`~blendertk.mat_utils.mat_manifest.MatManifest.reading`: each map by
logical channel and how it reaches it). What they mean in glTF's terms is the
model's. It is the one reader of the file's
materials -- the alpha mode a graph authors, Blender's unlit model, the
opacity's scalar part -- and the export's compatibility check asks it too.

``bpy`` is imported inside the methods, as the rest of blendertk does.
"""

import logging
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

import pythontk as ptk

logger = logging.getLogger(__name__)


class MaterialRecords(ptk.HelpMixin):
    """Blender's materials, stated for the ``materials`` record."""

    #: How ``MatUtils`` marks a cutout in the graph -- a labeled ``GREATER_THAN``
    #: Math node thresholding the alpha, whose second input is the cutoff.
    MASK_NODE_LABEL = "Mask Threshold"

    #: What else shades a material unlit whatever it wears, as ``(module,
    #: class, method)`` rows resolved on use (``FbxUtils._resolve_row``), as
    #: ``FbxUtils.PRODUCERS`` rows are: the method returns the materials, and a
    #: source that cannot be imported is skipped. Mirror of mayatk's, where
    #: the shadow rig ranks above this part and so is named, never imported.
    UNLIT_SOURCES: Tuple[Tuple[str, str, str], ...] = (
        ("blendertk.rig_utils.shadow_rig._shadow_rig", "ShadowRig", "plane_materials"),
    )

    # ---------------------------------------------------------------- record
    @classmethod
    def export_record(cls, ctx: "ptk.ExportContext") -> Optional["ptk.Record"]:
        """The ``materials`` record for this write, or ``None`` when no object
        wears a material -- the ``ptk.SceneRecords.MATERIALS`` producer
        (``FbxUtils.PRODUCERS``, mirror of mayatk's). It reads the staged
        file and changes nothing in it; its one write is each material's
        metal and roughness maps packed into one image, glTF's layout -- a
        delivery file in the pack store, never beside the maps
        (``ptk.MaterialFamilies.pack_metallic_roughness``: a re-export of the
        same maps reuses it, a changed map packs anew).

        Parameters:
            ctx: The export's decisions; ``ctx.scope`` (object names, each with
                its descendants) narrows the materials to those the write
                ships -- the whole file's when ``None`` -- and what a material
                carries that the record cannot state is noted on it.

        Raises:
            OSError: A material's metal and roughness maps could not be packed
                (a map missing or unreadable, the pack store not writable): the
                record is not produced, and the message says what to fix --
                never a material read dielectric and matte unsaid.

        A material only lightmapped objects wear states no occlusion map --
        the bake holds their occlusion -- and one that lightmapped and
        unbaked objects share keeps it, noted with the fix: decided against
        the ``lightmaps`` record this write ships, by mesh
        (``ptk.MaterialFamilies.export_record``, the producer both hosts
        share; this reads which meshes wear which materials, :meth:`_worn`;
        mirror of mayatk's).
        """
        objects = cls._export_objects(ctx.scope)
        if not objects:
            return None
        try:
            from blendertk.node_utils.data_nodes import DataNodes
        except ImportError:  # outside Blender: no stored record to read
            DataNodes = None
        notes: List[str] = []
        return ptk.MaterialFamilies.export_record(
            ctx,
            cls.entries(objects, notes=notes),
            lambda: cls._worn(objects),
            store=DataNodes,
            pack=ptk.MaterialFamilies.pack_metallic_roughness,
            notes=notes,
        )

    @classmethod
    def entries(
        cls, objects: Iterable[Any], notes: Optional[List[str]] = None
    ) -> List[Dict[str, Any]]:
        """The record entry of every material *objects* wear, in slot order.

        Parameters:
            objects: Blender objects.
            notes: Where a sentence about what the record cannot state goes.
        """
        from blendertk.mat_utils._mat_utils import MatUtils

        return cls._statements(MatUtils.get_mats(list(objects)), notes)

    @classmethod
    def alike(cls, material: Any, other: Any) -> bool:
        """Whether *material* and *other* are stated alike but for their names, by maps
        that hold the same: a delivery may ship one for both. Never of one the record
        cannot state (:meth:`entries`), which nothing tells from another."""
        stated = cls._statements([material]) + cls._statements([other])
        if len(stated) != 2:
            return False
        maps = [entry.pop("sources", {}) for entry in stated]
        return (
            {**stated[0], "name": ""} == {**stated[1], "name": ""}
            and maps[0].keys() == maps[1].keys()
            and all(ptk.FileDependencies.same_content(path, maps[1][name]) for name, path in maps[0].items())
        )

    @classmethod
    def _statements(
        cls, materials: List[Any], notes: Optional[List[str]] = None
    ) -> List[Dict[str, Any]]:
        """:meth:`entries` of the *materials* themselves."""
        from blendertk.mat_utils.mat_manifest import MatManifest

        # What the file shades unlit whatever it wears -- an Emission surface
        # and every projected shadow's plane (:meth:`_unlit_materials`).
        unlit = cls._unlit_materials(materials)
        found: List[Dict[str, Any]] = []
        for material in materials:
            node = cls._principled(material)
            # Read once: its maps, and the image nodes their placement is read
            # from. A stored image is stated by a copy written out for it,
            # which the export embeds.
            reading, images = MatManifest._read(material, stored=True)
            if node is not None:
                family, values = "pbr", cls._principled_values(material, node)
                values.update(cls._uv_values(material, notes, images))
            elif cls._is_unlit(material):
                family, values = "unlit", cls._emission_values(material)
            else:
                if notes is not None:
                    notes.append(
                        f"Materials: no family states {material.name} (neither a "
                        "Principled BSDF nor an Emission surface); every reader "
                        "takes the file's own material for it."
                    )
                continue
            found.append(
                ptk.MaterialFamilies.statement(
                    {
                        **reading,
                        "family": family,
                        "props": values,
                        "unlit": material.name in unlit,
                    },
                    notes=notes,
                )
            )
        return found

    # ---------------------------------------------------------------- values
    @classmethod
    def _uv_values(
        cls,
        material: Any,
        notes: Optional[List[str]] = None,
        images: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """The UV transform *material*'s maps share, in the family's
        vocabulary (``uv_offset``, ``uv_scale``: Blender's UV space, which the
        model turns into glTF's): the Mapping node (Point) feeding its Image
        Texture nodes' Vector, its Location and Scale. Empty with none, or one
        that changes nothing. Maps placed differently state the first one's,
        and a rotation, another mapping type or a driven input -- which the
        record has no term for -- is said in *notes*. *images* is the
        material's ``{channel: Image Texture node}`` where the caller has read
        it already. Mirror of mayatk's ``place2dTexture`` reader."""
        from blendertk.mat_utils.mat_manifest import MatManifest

        if images is None:
            images = MatManifest._channel_image_nodes(material)

        def said(sentence: str) -> None:
            if notes is not None:
                notes.append(f"Material {material.name}: {sentence}")

        found = None
        for image in images.values():
            socket = image.inputs.get("Vector")
            if socket is None or not socket.is_linked:
                continue
            mapping = socket.links[0].from_node
            if mapping.type != "MAPPING":
                continue
            sockets = [mapping.inputs.get(n) for n in ("Location", "Rotation", "Scale")]
            if mapping.vector_type != "POINT" or any(
                s is None or s.is_linked for s in sockets
            ):
                said(
                    f"its {mapping.name} mapping is not stated (the record carries "
                    "a Point mapping's location and scale alone)."
                )
                continue
            location, rotation, scale = (tuple(s.default_value) for s in sockets)
            value = (
                (round(location[0], 6), round(location[1], 6)),
                (round(scale[0], 6), round(scale[1], 6)),
            )
            if any(abs(r) > 1e-6 for r in rotation):
                said(f"its {mapping.name} rotation is not stated.")
            if found is None:
                found = value
            elif value != found:
                said(
                    "its maps are placed differently; the record states the "
                    "first map's placement for all of them."
                )
        if found is None or found == ((0.0, 0.0), (1.0, 1.0)):
            return {}
        return {"uv_offset": found[0], "uv_scale": found[1]}

    @classmethod
    def _principled_values(cls, material: Any, node: Any) -> Dict[str, Any]:
        """A Principled BSDF in the ``pbr`` vocabulary: each socket's own
        value where nothing drives it, the emission strength as the shader
        applies it, the opacity's scalar part (a shadow plane's fade) with
        whether anything drives it, and the alpha mode the file authors
        (:meth:`_alpha_mode_of`: a thresholded alpha is MASK)."""

        def constant(name: str) -> Any:
            socket = node.inputs.get(name)
            if socket is None or socket.is_linked:
                return None
            value = socket.default_value
            try:
                return tuple(value)[:3]
            except TypeError:
                return float(value)

        alpha = node.inputs.get("Alpha")
        factor = cls._opacity_factor(material)
        authored = cls._alpha_mode_of(material) or {}
        return {
            "base_color": constant("Base Color"),
            "base_weight": 1.0,
            "metallic": constant("Metallic"),
            "roughness": constant("Roughness"),
            "emission_color": cls._emission_color(node),
            "emission_weight": cls._emission_strength(node),
            "emission_driven": cls._emission_is_switched(material),
            "opacity": 1.0 if factor is None else factor,
            "opacity_driven": bool(alpha is not None and alpha.is_linked)
            or cls._surface_mixes_transparency(material),
            "alpha_mode": authored.get("mode") or "OPAQUE",
            "alpha_cutoff": authored.get("cutoff"),
            "normal_scale": cls._normal_strength(node),
            # The record has no field for it; the family says so.
            "transmission": constant("Transmission Weight")
            if node.inputs.get("Transmission Weight") is not None
            else constant("Transmission"),
        }

    @staticmethod
    def _emission_is_switched(material: Any) -> bool:
        """Is *material* an Emissive Groups copy, whose states light it later: its map is
        stated though its strength is 0 now."""
        from blendertk.mat_utils.emissive_groups import BlenderEmissiveGroups

        tree = getattr(material, "node_tree", None)
        return tree is not None and BlenderEmissiveGroups.TAG_GROUP in tree

    @classmethod
    def _emission_values(cls, material: Any) -> Dict[str, Any]:
        """Blender's unlit model -- an Emission surface, alone or mixed with a
        Transparent BSDF: its color times its strength, and the mix's factor
        as the opacity."""
        from blendertk.mat_utils._mat_utils import MatUtils

        tree = MatUtils.get_node_tree(material)
        emission = next(
            (n for n in (tree.nodes if tree is not None else ()) if n.type == "EMISSION"),
            None,
        )
        color = strength = None
        if emission is not None:
            socket = emission.inputs.get("Color")
            if socket is not None and not socket.is_linked:
                color = tuple(socket.default_value)[:3]
            socket = emission.inputs.get("Strength")
            if socket is not None and not socket.is_linked:
                strength = float(socket.default_value)
        factor = cls._opacity_factor(material)
        return {
            "color": [c * (1.0 if strength is None else strength) for c in color]
            if color
            else None,
            "opacity": 1.0 if factor is None else factor,
            "opacity_driven": cls._surface_mixes_transparency(material),
        }

    @staticmethod
    def _normal_strength(node: Any) -> Optional[float]:
        """The Normal Map node's ``Strength`` behind the Principled ``Normal``
        -- glTF's normal scale -- or ``None`` when no Normal Map feeds it."""
        socket = node.inputs.get("Normal")
        if socket is None or not socket.is_linked:
            return None
        source = socket.links[0].from_node
        if source.type != "NORMAL_MAP":
            return None
        strength = source.inputs.get("Strength")
        if strength is None or strength.is_linked:
            return None
        return float(strength.default_value)

    @classmethod
    def _opacity_factor(cls, material: Any) -> Optional[float]:
        """The scalar part of *material*'s opacity -- what glTF states as
        ``baseColorFactor[3]`` -- or None at 1.0. Mirror of the Maya reader.

        The opacity is the active output's Mix Shader factor when that mixes a
        Transparent BSDF (on its first shader input) against the surface --
        the shadow rig's shape, which has no Principled BSDF on the surface --
        and the Principled ``Alpha`` otherwise. Two shapes of it carry a
        scalar: a bare constant, and a texture's alpha times a scalar through
        a Math ``MULTIPLY`` (a constant input or a Value node) -- the shadow
        rig's silhouette x its plane's ``opacity`` fade, read at the current
        frame (a keyed fade also ships as a fade track, which drives the same
        factor). A texture alone states nothing: its alpha rides the base
        color texture -- a detached shadow plane, its fade baked into the
        PNG, whose second (inactive) output's Principled is never read. The
        FBX carries neither: a shadow plane held at 0.836 reached WebXR at
        alpha 1.0, solid black where the viewport drew it half-transparent
        (measured on the Maya side 2026-10-15).
        """
        socket = cls._transparent_mix_factor(material)
        if socket is None:
            node = cls._principled(material)
            socket = node.inputs.get("Alpha") if node is not None else None
        if socket is None:
            return None
        try:
            if not socket.is_linked:
                factor = float(socket.default_value)
            else:
                node = socket.links[0].from_node
                if node.type != "MATH" or node.operation != "MULTIPLY":
                    return None
                factor = None
                for texture_in, scalar_in in ((0, 1), (1, 0)):
                    upstream = node.inputs[texture_in]
                    if upstream.is_linked and upstream.links[
                        0
                    ].from_node.type.startswith("TEX_"):
                        factor = cls._scalar_of(node.inputs[scalar_in])
                        break
                if factor is None:
                    return None
        except (AttributeError, IndexError, TypeError, ValueError):
            return None
        factor = min(1.0, max(0.0, factor))
        return factor if factor < 1.0 - 1e-4 else None

    @classmethod
    def _transparent_mix_factor(cls, material: Any) -> Optional[Any]:
        """The ``Fac`` socket of the Mix Shader on the ACTIVE output's surface
        when its first shader input is a Transparent BSDF (``Fac`` is then the
        opacity), else None."""
        from blendertk.mat_utils._mat_utils import MatUtils

        tree = MatUtils.get_node_tree(material)
        if tree is None:
            return None
        mix = cls._surface_shader(tree)
        if mix is None:
            return None
        if mix.type != "MIX_SHADER" or not mix.inputs[1].is_linked:
            return None
        if mix.inputs[1].links[0].from_node.type != "BSDF_TRANSPARENT":
            return None
        return mix.inputs[0]

    @staticmethod
    def _scalar_of(socket: Any) -> Optional[float]:
        """A float socket's constant: its own value, or a Value node's feeding
        it; None for anything else (a texture, a graph)."""
        if not socket.is_linked:
            return float(socket.default_value)
        source = socket.links[0].from_node
        if source.type == "VALUE":
            return float(source.outputs[0].default_value)
        return None

    @classmethod
    def _alpha_mode_of(cls, material: Any) -> Optional[Dict[str, Any]]:
        """One material's glTF ``alphaMode``, or None to leave it OPAQUE.

        MASK is read from the GRAPH: a material's ``surface_render_method`` is
        only ``DITHERED`` (every new one's) or ``BLENDED``, so a cutout cannot
        be stated at material level, which is why ``MatUtils`` thresholds the
        alpha in the node graph instead -- and that node is the durable signal.
        ``blend_method`` says no more: it is the old spelling of the same two,
        the ``CLIP`` of an old file included (read as ``HASHED``).
        """
        entry = cls._mask_entry(material)
        if entry:
            return entry
        if material.surface_render_method == "BLENDED" or cls._surface_mixes_transparency(material):
            return {"mode": "BLEND"}
        node = cls._principled(material)
        if node is not None:
            alpha = node.inputs.get("Alpha")
            if alpha is not None:
                try:
                    if alpha.is_linked or float(alpha.default_value) < 1.0:
                        return {"mode": "BLEND"}
                except (TypeError, ValueError):
                    pass
        return None

    @classmethod
    def _mask_entry(cls, material: Any) -> Optional[Dict[str, Any]]:
        """MASK + cutoff when a threshold node drives the Principled alpha."""
        node = cls._principled(material)
        alpha = node.inputs.get("Alpha") if node is not None else None
        if alpha is None or not alpha.is_linked:
            return None
        source = alpha.links[0].from_node
        if source.type != "MATH" or source.operation != "GREATER_THAN":
            return None
        if (source.label or "") != cls.MASK_NODE_LABEL:
            return None
        entry: Dict[str, Any] = {"mode": "MASK"}
        try:
            entry["cutoff"] = float(source.inputs[1].default_value)
        except (AttributeError, IndexError, TypeError, ValueError):
            pass  # glTF's default cutoff (0.5) then applies
        return entry

    @staticmethod
    def _surface_mixes_transparency(material: Any, limit: int = 64) -> bool:
        """Does a Transparent BSDF reach the surface output through the graph?

        The shadow rigs build exactly this -- a Mix Shader blending a
        Transparent BSDF against the shaded result -- and set no Principled
        alpha at all, so the socket check alone would miss them. Walked from
        the ACTIVE output backwards and bounded, because a node tree may hold
        several outputs and disconnected experiments, and a group cycle must
        not hang an export.
        """
        from blendertk.mat_utils._mat_utils import MatUtils

        tree = MatUtils.get_node_tree(material)
        if tree is None:
            return False
        first = MaterialRecords._surface_shader(tree)
        if first is None:
            return False
        seen, queue = set(), [first]
        while queue and len(seen) < limit:
            node = queue.pop()
            if node is None or node.name in seen:
                continue
            seen.add(node.name)
            if node.type == "BSDF_TRANSPARENT":
                return True
            for socket in node.inputs:
                for link in socket.links:
                    queue.append(link.from_node)
        return False

    @staticmethod
    def _emission_strength(node) -> float:
        """The Principled BSDF's emission strength, or 1.0 when driven/absent.

        It defaults to **0** on a fresh Principled BSDF -- the same trap as
        Maya's separate emission weight -- so reading the color without it
        reports emission on a material that renders black.
        """
        socket = node.inputs.get("Emission Strength")
        if socket is None or socket.is_linked:
            return 1.0
        return float(socket.default_value)

    @staticmethod
    def _emission_color(node) -> Optional[List[float]]:
        """The Principled BSDF's constant emission color, or ``None``.

        A socket driven by a texture has a meaningless ``default_value``, so a
        linked socket yields nothing here -- the map is carried separately.
        """
        socket = node.inputs.get("Emission Color")
        if socket is None or socket.is_linked:
            return None
        return list(socket.default_value)[:3]

    # ----------------------------------------------------------------- scene
    @classmethod
    def _unlit_materials(cls, materials: Iterable[Any]) -> Set[str]:
        """The names of the *materials* the file shades unlit whatever they
        wear.

        Mirror of the Maya reader. Two kinds: Blender's own unlit model
        (:meth:`_is_unlit` -- an Emission shader, alone or mixed with a
        Transparent BSDF, on the active output), and the material of every
        projected shadow plane (:attr:`UNLIT_SOURCES`:
        ``ShadowRig.plane_materials``, whose material objects are matched by
        name), whatever it wears -- a shadow is darkness laid over what is
        under it, never a surface the environment lights. The FBX cannot say
        either: FBX2glTF makes each one lit PBR, and a shadow plane in WebXR
        took the environment's specular and read BRIGHTER than the floor it
        lay on (measured on the Maya side 2026-10-15). Stated as the record's
        ``KHR_materials_unlit``, which a GLB copies
        (``MeshConvert.apply_glb_materials``).
        """
        from blendertk.env_utils.fbx_utils import FbxUtils

        materials = list(materials)
        unlit = {material.name for material in materials if cls._is_unlit(material)}
        wanted = {material.name for material in materials}
        for row in cls.UNLIT_SOURCES:
            resolved = FbxUtils._resolve_row("Unlit source", *row)
            if not resolved or resolved[0] is None:
                continue
            try:
                unlit.update(m.name for m in resolved[0]() if m.name in wanted)
            except Exception as error:  # noqa: BLE001 -- the record states the rest
                logger.debug("Unlit source %s unread: %s", row[1], error)
        return unlit

    @classmethod
    def _is_unlit(cls, material: Any, limit: int = 64) -> bool:
        """Is *material* Blender's unlit model: Emission, with no other BSDF?
        The rule is ``MatUtils``' (``_MatUtilsInternal._is_unlit``), which an
        emissive group refuses an unlit surface by too."""
        from blendertk.mat_utils._mat_utils import _MatUtilsInternal

        return _MatUtilsInternal._is_unlit(material, limit)

    @staticmethod
    def _principled(material):
        """The material's Principled BSDF node, or ``None``."""
        from blendertk.mat_utils._mat_utils import _MatUtilsInternal

        return _MatUtilsInternal._principled_node(material)

    @staticmethod
    def _surface_shader(tree: Any) -> Optional[Any]:
        """The node feeding the ACTIVE material output's Surface (the first
        output when none is flagged active), or None when nothing does. A tree
        may hold several outputs -- a detached shadow plane's keeps an inactive
        one for the exporters -- and only the active one renders
        (``MatUtils``' own read, ``_tree_surface_node``)."""
        from blendertk.mat_utils._mat_utils import _MatUtilsInternal

        return _MatUtilsInternal._tree_surface_node(tree)

    @staticmethod
    def _worn(objects: Iterable[Any]) -> List[Tuple[List[List[str]], List[str]]]:
        """Per mesh *objects* ship: the hierarchy of every object wearing it
        -- each name from the scene root down, its own last, as a
        ``lightmaps`` entry's ``hierarchy`` -- and the names of the materials
        it wears (mirror of mayatk's ``_worn``, where linked duplicates are
        a shape's instances): what ``ptk.MaterialFamilies.export_record``
        splits by the lightmaps the write ships."""
        import bpy
        from blendertk.mat_utils._mat_utils import MatUtils

        meshes = {
            obj.data.name_full
            for obj in objects
            if getattr(obj, "type", None) == "MESH" and obj.data is not None
        }
        users: Dict[str, List[Any]] = {}
        for obj in bpy.data.objects:
            data = obj.data if obj.type == "MESH" else None
            if data is not None and data.name_full in meshes:
                users.setdefault(data.name_full, []).append(obj)
        worn: List[Tuple[List[List[str]], List[str]]] = []
        for wearers in users.values():
            paths = []
            for obj in wearers:
                chain, node = [], obj
                while node is not None:
                    chain.append(node.name)
                    node = node.parent
                paths.append(chain[::-1])
            worn.append((paths, sorted({m.name for m in MatUtils.get_mats(wearers)})))
        return worn

    @staticmethod
    def shown_with(objects: Iterable[Any]) -> List[Any]:
        """*objects*, then what each instance of a collection among them shows, one
        within another too: a written file holds both."""
        shown = dict.fromkeys(objects)
        left = list(shown)
        for obj in left:
            if obj.instance_type != "COLLECTION" or obj.instance_collection is None:
                continue
            for inner in obj.instance_collection.all_objects:
                if inner not in shown:
                    shown[inner] = None
                    left.append(inner)
        return left

    @classmethod
    def _export_objects(cls, scope: Optional[Iterable[str]]) -> List[Any]:
        """*scope*'s objects (names, each with its descendants) and what they show
        (:meth:`shown_with`), else every object in the file."""
        import bpy

        if scope is None:
            return list(bpy.data.objects)
        found: Dict[str, Any] = {}
        for name in scope:
            root = bpy.data.objects.get(str(name).split("|")[-1])
            if root is None:
                continue
            for obj in (root, *root.children_recursive):
                found.setdefault(obj.name, obj)
        return cls.shown_with(found.values())
