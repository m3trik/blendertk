# !/usr/bin/python
# coding=utf-8
"""Blender's side of taking combined meshes apart and putting repeated assemblies
together.

The steps are pythontk's ``AssemblyReconstructorBase``;
:class:`BlenderAssemblyReconstructorHost` is the scene they are done to.
"""

from __future__ import annotations

from collections import Counter
from typing import (
    Any,
    Dict,
    Hashable,
    Iterable,
    Iterator,
    List,
    Optional,
    Sequence,
    Set,
    Tuple,
)

import numpy as np

import pythontk as ptk
from pythontk.core_utils.engines.instancing.assembly_reconstructor import (
    ASSEMBLY_TAG_ATTR,
    CANONICAL_BAKE_PREFIX,
    AssemblyReconstructorBase,
)

from blendertk.core_utils.auto_instancer.geometry_matcher import GeometryMatcher
from blendertk.node_utils._node_utils import NodeUtils


class BlenderAssemblyReconstructorHost:
    """pythontk's ``AssemblyReconstructorHost`` over the open Blender file. A node is an
    object, which finds itself again however it is renamed or parented."""

    # ------------------------------------------------------------------ the scene
    def live(self, nodes: Iterable[Any]) -> List[Any]:
        import bpy

        def alive(node: Any) -> bool:
            try:
                return node is not None and bpy.data.objects.get(node.name) is not None
            except ReferenceError:  # removed
                return False

        return [node for node in nodes if alive(node)]

    def identity(self, node: Any) -> Any:
        return node

    def names(self, node: Any) -> Tuple[str, str]:
        return node.name, node.name

    def instanced(self, nodes: Sequence[Any]) -> Set[Any]:
        import bpy

        users = Counter(o.data for o in bpy.data.objects if o.type == "MESH")
        return {n for n in nodes if n.type == "MESH" and users[n.data] > 1}

    def shell_count(self, node: Any, mesh: Any) -> int:
        from blendertk.edit_utils._edit_utils import EditUtils

        return EditUtils._count_shells(mesh)

    def measure(self, node: Any, mesh: Any) -> Tuple[Sequence[float], float]:
        import bmesh

        points = GeometryMatcher.HOST.world_points(node, mesh)
        bm = bmesh.new()
        try:
            bm.from_mesh(mesh)
            bm.transform(node.matrix_world)
            area = float(sum(face.calc_area() for face in bm.faces))
        finally:
            bm.free()
        return [*points.min(axis=0), *points.max(axis=0)], area

    def assembly_groups(self) -> List[Any]:
        import bpy

        return [node for node in bpy.data.objects if node.get(ASSEMBLY_TAG_ATTR)]

    # ------------------------------------------------------------------ edits
    def separate(self, node: Any) -> List[Any]:
        """*node* keeps one of its shells."""
        from blendertk.edit_utils._edit_utils import EditUtils

        return [node, *EditUtils.separate_objects([node], center_pivots=False)]

    def group(self, nodes: List[Any], center: Sequence[float]) -> Any:
        """An empty, which is what Maya's group node is here."""
        import bpy

        group = bpy.data.objects.new("Assembly", None)
        collections = nodes[0].users_collection or [bpy.context.scene.collection]
        collections[0].objects.link(group)
        group[ASSEMBLY_TAG_ATTR] = True
        group.location = center
        group.rotation_euler = nodes[0].matrix_world.to_euler()
        bpy.context.view_layer.update()
        NodeUtils.set_parent(nodes, group, keep_transform=True)
        return group

    def join(self, nodes: List[Any], name: str) -> Any:
        import bpy

        for node in nodes:  # the join refuses a mesh with other users
            if node.data.users > 1:
                node.data = node.data.copy()
        joined = nodes[0]
        with bpy.context.temp_override(
            active_object=joined,
            selected_objects=list(nodes),
            selected_editable_objects=list(nodes),
        ):
            bpy.ops.object.join()
        joined.name = name
        if joined.parent is not None:
            NodeUtils.set_parent([joined], None, keep_transform=True)
        return joined

    def belongs(self, node: Any) -> Hashable:
        """The collections it is in: those of what is joined to another are lost."""
        return frozenset(node.users_collection)

    def discard_empty(self, nodes: List[Any]) -> None:
        import bpy

        for node in nodes:
            if not node.children:
                bpy.data.objects.remove(node, do_unlink=True)

    # ------------------------------------------------------------------ ties
    #: The modifiers that draw the same whatever frame the mesh is in: those that go by its
    #: size do not where the frame is resized.
    _SIZED = frozenset(("BEVEL", "SOLIDIFY", "WELD", "WIREFRAME"))
    _FRAMELESS = _SIZED | {"ARMATURE", "EDGE_SPLIT", "SUBSURF", "TRIANGULATE"} | {
        "WEIGHTED_NORMAL"
    }
    #: What a new object has of what says how an object is drawn.
    _SETTINGS = {
        "display_type": "TEXTURED", "show_in_front": False, "show_wire": False,
        "show_all_edges": False, "is_holdout": False, "is_shadow_catcher": False,
        "visible_camera": True, "visible_diffuse": True, "visible_glossy": True,
        "visible_transmission": True, "visible_volume_scatter": True,
        "visible_shadow": True, "pass_index": 0,
    }  # fmt: skip

    #: What changes what a material reads of its object: to be made one with others, to be
    #: turned in its frame too, or to be moved there at all.
    _JOINED, _TURNED, _MOVED = range(3)
    #: Which of them each such output goes by. An object's box, which Generated goes by, is
    #: moved and resized along with its points.
    _READS = {
        ("ShaderNodeObjectInfo", "Alpha"): _JOINED,
        ("ShaderNodeObjectInfo", "Color"): _JOINED,
        ("ShaderNodeObjectInfo", "Location"): _MOVED,
        ("ShaderNodeObjectInfo", "Object Index"): _JOINED,
        ("ShaderNodeObjectInfo", "Random"): _JOINED,
        ("ShaderNodeNewGeometry", "Tangent"): _TURNED,
        ("ShaderNodeTexCoord", "Generated"): _TURNED,
        ("ShaderNodeTexCoord", "Normal"): _TURNED,
        ("ShaderNodeTexCoord", "Object"): _MOVED,
    }
    #: The textures that go by the box where they are given nothing to go by.
    _BOXED = frozenset(
        f"ShaderNodeTex{kind}"
        for kind in ("Brick", "Checker", "Gabor", "Gradient", "Magic", "Noise")
        + ("Voronoi", "Wave")
    )

    def ties(
        self, nodes: Sequence[Any], parting: bool = False, turned: bool = True
    ) -> Dict[Any, str]:
        import bpy

        read = self._read_by_others(nodes) | GeometryMatcher.HOST.vertex_parents()
        edit = self._JOINED if parting else self._TURNED if turned else self._MOVED
        reads: Dict[Any, int] = {}
        shown: Dict[Any, bool] = {}
        placed: Set[Any] = set()
        if parting and nodes:
            from blendertk.core_utils._core_utils import CoreUtils

            layer = CoreUtils._active_view_layer()
            shown = {o: o.visible_get(view_layer=layer) for o in layer.objects}
            for holder in bpy.data.objects:
                if holder.instance_type == "COLLECTION" and holder.instance_collection:
                    placed.update(holder.instance_collection.all_objects)
        found = {}
        for node in nodes:
            reason = self._frame_tie(node)
            if reason is None and node in read:
                reason = "followed by something"
            if reason is None:
                reason = self._texture_tie(node, edit, reads)
            if reason is None and parting:
                reason = self._whole_tie(node, shown, placed)
            if reason:
                found[node] = reason
        return found

    @staticmethod
    def _moves(node: Any) -> bool:
        """Whether something other than its own channels and its parent places *node*."""
        held = node.animation_data
        return bool(
            node.rigid_body
            or any(not constraint.mute for constraint in node.constraints)
            or (held and (held.action or held.drivers or held.nla_tracks))
        )

    @classmethod
    def _frame_tie(cls, node: Any) -> Optional[str]:
        """Why *node*'s frame has to stay, but for what follows it, or ``None``."""
        if cls._moves(node):
            return "keyed, driven or constrained"
        if not node.matrix_world.determinant():
            return "flattened by its scale"
        if node.instance_type != "NONE":
            return "drawing something else too"
        for modifier in node.modifiers:
            group = getattr(modifier, "node_group", None)
            if modifier.type not in cls._FRAMELESS and not (
                group and group.name.startswith("Smooth by Angle")
            ):
                return f"with a modifier that goes by its frame ({modifier.name})"
        return None

    def _texture_tie(
        self, node: Any, edit: int, reads: Dict[Any, int]
    ) -> Optional[str]:
        """Why *node* would be drawn otherwise after *edit* (:data:`_READS`), or ``None``:
        by their UVs its textures never are.

        Parameters:
            reads: What each material goes by, kept from one node to the next.
        """
        for material in dict.fromkeys(slot.material for slot in node.material_slots):
            if material is None:
                continue
            if material not in reads:
                reads[material] = max(self._read_by_material(material), default=-1)
            if reads[material] >= edit:
                return f"with a texture that goes by its frame ({material.name})"
        return None

    @classmethod
    def _read_by_material(cls, material: Any) -> Iterator[int]:
        """What each node *material* draws with goes by (:data:`_READS`), those in its
        groups too."""
        from blendertk.core_utils._core_utils import CoreUtils

        tree = CoreUtils.node_tree_of(material)
        nodes = tree.nodes if tree else ()
        todo = [node for node in nodes if node.type == "OUTPUT_MATERIAL"]
        seen = set()
        while todo:
            node = todo.pop()
            if node in seen:
                continue
            seen.add(node)
            if node.type == "GROUP" and node.node_tree:
                todo += [n for n in node.node_tree.nodes if n.type == "GROUP_OUTPUT"]
            for link in (link for socket in node.inputs for link in socket.links):
                todo.append(link.from_node)
                kind = link.from_node.bl_idname, link.from_socket.identifier
                if kind in cls._READS and not getattr(link.from_node, "object", None):
                    yield cls._READS[kind]
            vector = node.inputs.get("Vector") if node.bl_idname in cls._BOXED else None
            if vector and vector.enabled and not vector.is_linked:
                yield cls._TURNED
            if node.type == "TANGENT" and node.direction_type == "RADIAL":
                yield cls._TURNED
            if node.type == "NORMAL_MAP" and node.space.endswith("OBJECT"):
                yield cls._TURNED
            if node.type == "VECT_TRANSFORM":
                if "OBJECT" in (node.convert_from, node.convert_to):
                    yield cls._MOVED if node.vector_type == "POINT" else cls._TURNED

    def _whole_tie(
        self, node: Any, shown: Dict[Any, bool], placed: Set[Any]
    ) -> Optional[str]:
        """Why *node* has to stay one and where it is in the tree, or ``None``.

        Parameters:
            shown: What the view layer holds, and whether it is visible.
            placed: What an instanced collection draws elsewhere too.
        """
        if node not in shown:
            return "in an excluded collection"
        if not shown[node] or node.hide_render:
            return "hidden"
        if node in placed or len(node.users_scene) > 1:
            return "standing in several places"
        if any(getattr(node, n, value) != value for n, value in self._SETTINGS.items()):
            return "own render settings"
        if len(node.modifiers):
            return "own modifiers"
        own = NodeUtils.given_properties(node.keys()) - self._noted(node)
        own -= AssemblyReconstructorBase.map_channels(own, node.get)
        if own:
            return f"own custom properties: {ptk.StrUtils.listed(sorted(own), 3)}"
        if node.parent_type != "OBJECT":
            return "standing beneath what moves"
        while node.parent is not None:
            node = node.parent
            if self._moves(node) or node.type == "ARMATURE":
                return "standing beneath what moves"
        return None

    @staticmethod
    def _noted(node: Any) -> Set[str]:
        """What this toolkit notes on *node*, where a freeze or this tool moved its frame
        from, the mark of a group it made, and the settings add-ons register, which
        Blender before 5.0 keeps among its custom properties."""
        from blendertk.xform_utils._xform_utils import XformUtils

        keys = XformUtils._bake_keys(), XformUtils._bake_keys(CANONICAL_BAKE_PREFIX)
        return {ASSEMBLY_TAG_ATTR}.union(*keys, node.bl_rna.properties.keys())

    @staticmethod
    def _read_by_others(nodes: Iterable[Any]) -> Set[Any]:
        """Those of *nodes* whose place something reads: a constraint, a driver or a
        modifier of another object, a material's coordinates. Not the collections that
        hold them, nor a child that only hangs beneath, nor what holds them for a record
        (``HeldBlocks``)."""
        import bpy

        from blendertk.node_utils.held_blocks import HeldBlocks

        holder = bpy.data.speakers.get((HeldBlocks.NAME, None))

        def reads(user: Any, node: Any) -> bool:
            if user == holder or isinstance(user, (bpy.types.Collection, bpy.types.Scene, bpy.types.Screen)):
                return False
            if isinstance(user, (bpy.types.WorkSpace, bpy.types.WindowManager)):
                return False
            if getattr(user, "parent", None) != node:
                return user != node
            held = user.animation_data
            return bool(user.constraints or user.modifiers or (held and held.drivers))

        users = bpy.data.user_map(subset=set(nodes))
        return {n for n in nodes if any(reads(user, n) for user in users.get(n, ()))}

    # ------------------------------------------------------------------ frames
    @staticmethod
    def _can_stand(node: Any, world: Any) -> bool:
        """True when setting ``matrix_world`` places *node*, which nothing :meth:`ties`, at
        *world*: its own location, rotation and scale make it. They hold no shear, which a
        turn beneath an uneven scale, a parent's or its own, comes to."""
        stood = node.matrix_world
        local = (node.matrix_basis @ stood.inverted() @ world).to_3x3()
        return ptk.MathUtils.max_axis_skew(local.col) < 1e-4

    def center(self, node: Any, mesh: Any) -> None:
        from blendertk.xform_utils._xform_utils import XformUtils

        XformUtils.store_transforms(node, prefix=CANONICAL_BAKE_PREFIX)
        world = node.matrix_world.copy()
        world.translation = GeometryMatcher.HOST.world_points(node, mesh).mean(axis=0)
        self._stand(node, mesh, world)

    def turn(self, node: Any, mesh: Any, basis: Any) -> None:
        """Not where that would shear it (:meth:`_can_stand`)."""
        from mathutils import Matrix

        stood = node.matrix_world
        world = Matrix.LocRotScale(
            stood.to_translation(), basis.to_quaternion(), stood.to_scale()
        )
        if not self._can_stand(node, world):
            return
        # Custom normals are in the object's own space, and would turn with it.
        normals = self._custom_normals(node, mesh)
        self._stand(node, mesh, world)
        if normals is not None:
            to_own = self._linear(node).T  # the inverse of what took them to the world
            mesh.normals_split_custom_set(self._unit(normals @ to_own).tolist())

    @staticmethod
    def _stand(node: Any, mesh: Any, world: Any) -> None:
        """Set *node*'s frame at *world*, *mesh* left where it is drawn."""
        import bpy

        mesh.transform(world.inverted() @ node.matrix_world)
        node.matrix_world = world
        bpy.context.view_layer.update()

    @staticmethod
    def _linear(node: Any) -> np.ndarray:
        """What takes *node*'s directions to the world, for vectors written as rows."""
        return GeometryMatcher.HOST.rows(node.matrix_world)[:3, :3]

    @staticmethod
    def _unit(vectors: np.ndarray) -> np.ndarray:
        lengths = np.linalg.norm(vectors, axis=1, keepdims=True)
        return vectors / np.where(lengths > 1e-12, lengths, 1.0)

    def _custom_normals(self, node: Any, mesh: Any) -> Optional[np.ndarray]:
        """The normal of each corner in the world, or ``None`` where none is set by hand:
        the rest are worked out from the geometry."""
        if not mesh.has_custom_normals:
            return None
        normals = GeometryMatcher.HOST.corner_normals(mesh)
        return self._unit(normals @ np.linalg.inv(self._linear(node)).T)


class AssemblyReconstructor(AssemblyReconstructorBase):
    """pythontk's ``AssemblyReconstructorBase`` bound to
    :class:`BlenderAssemblyReconstructorHost`."""

    HOST = BlenderAssemblyReconstructorHost()
