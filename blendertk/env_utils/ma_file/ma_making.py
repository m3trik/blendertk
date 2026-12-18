# !/usr/bin/python
# coding=utf-8
"""The objects of a ``.ma``, made from what the file states: no Maya, no file between.

:class:`MaMaking` makes every node ``ptk.MaNodes`` reads (objects, armatures, meshes, skins,
shape keys, plain materials, cameras, custom properties) and places nothing:
:class:`blendertk.env_utils._node_landing._NodeLanding` stands and plays them, by the rules
every format's nodes land by.

A light arrives as an Empty, which :meth:`MayaSceneImport.build_lights` makes one from its
statement, and a material as its plain colors, which the scene's own materials replace.
"""

from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pythontk as ptk


class MaMaking:
    """Makes the objects of one Maya scene."""

    #: The armature of the joints at the scene's root, which no node of the file is.
    ROOT, ROOT_NAME = -1, "Armature"
    #: What that armature stands for (``NodeUtils.MAYA_NODE_TYPE_PROP``): Maya's world, the
    #: node every root of a scene hangs under. A statement of the scene (``MaStating``) hangs
    #: what hangs under it at the file's root again.
    WORLD = "world"
    #: ``{the shader's input: the attribute of Maya's classic shaders}``.
    CLASSIC = {"Base Color": "color", "Emission Color": "incandescence", "Specular Tint": "specularColor"}

    def __init__(self, nodes: Any, *, properties: bool = True, scale: float = 1.0, triangulate: bool = False):
        """
        Parameters:
            nodes: The scene's ``ptk.MaNodes``.
            properties: Keep the properties a person gave the nodes.
            scale: What a centimeter is in the scene's units.
            triangulate: Cut each face into triangles.
        """
        self.nodes, self.values, self.properties, self.scale = nodes, nodes.values, properties, scale
        self.triangulate = triangulate
        #: The object, and the ``(armature, bone name)``, made of each node.
        self.objects: Dict[int, Any] = {}
        self.bones: Dict[int, Tuple[Any, str]] = {}
        #: The key blocks made of each blend shape target, each with its share of the
        #: target's weight (``None``: all of it).
        self.shapes: Dict[int, List[Tuple[Any, Optional[Callable]]]] = {}
        self._worn: Dict[int, Any] = {}  # {a skinned mesh's node: its armature}
        self._meshes: Dict[Any, Any] = {}
        self._materials: Dict[int, Any] = {}

    # ------------------------------------------------------------------ the whole
    @classmethod
    def land(
        cls,
        nodes: Any,
        *,
        properties: bool = True,
        noted: bool = True,
        align_bones: bool = False,
        scale: float = 1.0,
        triangulate: bool = False,
        made: Optional[Dict[str, Tuple[str, str]]] = None,
        logger: Any = None,
    ) -> List[Any]:
        """Make the objects of *nodes* in the open scene, at the frame rate they are told in,
        each where the file has it and moving as it does.

        Parameters:
            nodes: The scene's ``ptk.MaNodes``.
            properties: Keep the properties a person gave the nodes.
            noted: Key them too, where the file does.
            align_bones: Point each bone at its children.
            scale: The import's own scale.
            triangulate: Cut each face into triangles.
            made: Takes what was made of each node, by the node's path:
                ``(the object's name, its bone's name or "")``.

        Returns:
            The objects made."""
        import bpy

        held = set(bpy.data.user_map())
        try:
            return cls._land(nodes, properties, noted, align_bones, scale, triangulate, made, logger)
        except Exception:  # whole, or nothing of it
            bpy.data.batch_remove([data for data in bpy.data.user_map() if data not in held])
            raise

    @classmethod
    def _land(cls, nodes, properties, noted, align_bones, scale, triangulate, made, logger) -> List[Any]:
        from blendertk.env_utils._node_landing import _NodeLanding
        from blendertk.node_utils.data_nodes import DataNodes

        _NodeLanding.keep_time(nodes.fps, nodes.own_fps, logger)
        making = cls(nodes, properties=properties, scale=0.01 * _NodeLanding._scale(scale), triangulate=triangulate)
        created, takes = making.make(), nodes.takes()
        if made is not None:
            tree = nodes.nodes
            made.update((tree[uid].path, (obj.name, "")) for uid, obj in making.objects.items() if uid in tree)
            made.update((tree[uid].path, (arm.name, bone)) for uid, (arm, bone) in making.bones.items())
        landing = _NodeLanding(nodes, making.objects, making.bones, making.shapes, align_bones=align_bones, global_scale=scale, logger=logger)
        landing.stand(takes)
        landing.play(takes)
        hidden = [obj for obj in created if obj.hide_viewport]
        landing.hide_below(created)
        DataNodes.conceal(created)
        if takes:
            landing.play_channels(created, {take: landing.channels(take, noted) for take in takes}, play=takes[0], hidden=hidden)
        return created

    def make(self) -> List[Any]:
        """Make every node, under the parent the file gives it.

        Returns:
            The objects made, the armatures first; :attr:`objects` and :attr:`bones` say
            which node each is."""
        import bpy

        tree = self.nodes.nodes
        roots = [uid for uid, node in tree.items() if node.parent not in tree]
        skeletons, bones = self._skeletons(roots)
        order: List[int] = []
        stack = roots[::-1]
        while stack:
            order.append(stack.pop())
            stack.extend(reversed(tree[order[-1]].children))
        for holder, tops in skeletons.items():
            self.objects[holder] = self._armature(holder, tops, bones)
        apart = [uid for uid in order if uid not in bones]  # what no bone stands for
        for uid in apart:
            if uid not in self.objects:
                self.objects[uid] = obj = bpy.data.objects.new(tree[uid].name, self._data(uid))
                bpy.context.collection.objects.link(obj)
                if obj.type == "MESH":
                    self._dress(obj, uid)
        for uid in apart:
            obj, above = self.objects[uid], tree[uid].parent
            if uid in self._worn:
                obj.parent = self._worn[uid]
            elif above in bones:
                obj.parent, name = self.bones[above]
                obj.parent_type, obj.parent_bone = "BONE", name
            elif above in self.objects:
                obj.parent = self.objects[above]
        if self.properties:
            for uid in order:
                arm, name = self.bones.get(uid, (None, ""))
                self._own(arm.pose.bones[name] if arm else self.objects[uid], uid)
        return list(self.objects.values())

    def _data(self, uid: int) -> Any:
        node = self.nodes.nodes[uid]
        if node.kind == "Camera":
            return self._camera(node)
        return self._mesh(uid) if node.kind == "Mesh" else None

    # ------------------------------------------------------------------ skeletons
    def _skeletons(self, roots: Sequence[int]) -> Tuple[Dict[int, List[int]], set]:
        """``({the node an armature stands for: its top bones}, every bone)``.

        An armature is the highest node a joint hangs right under (:attr:`ROOT`, for joints
        at the scene's root). All joints below it are its bones, and so is a group that
        leads to one."""
        tree, bones, tops = self.nodes.nodes, set(), {}

        def leads(uid: int) -> bool:
            under = [leads(child) for child in tree[uid].children]
            if tree[uid].is_joint or any(under):
                bones.add(uid)
                return True
            return False

        def walk(uid: int) -> None:
            children = tree[uid].children
            if any(tree[child].is_joint for child in children):
                tops[uid] = [child for child in children if leads(child)]
            else:
                for child in children:
                    walk(child)

        for uid in roots:
            if tree[uid].is_joint:
                leads(uid)
                tops.setdefault(self.ROOT, []).append(uid)
            else:
                walk(uid)
        return tops, bones

    def _armature(self, holder: int, tops: List[int], bones: set) -> Any:
        import bpy

        from blendertk.node_utils._node_utils import NodeUtils
        from blendertk.rig_utils._rig_utils import RigUtils

        tree = self.nodes.nodes
        name = self.ROOT_NAME if holder == self.ROOT else tree[holder].name
        obj = bpy.data.objects.new(name, bpy.data.armatures.new(name))
        bpy.context.collection.objects.link(obj)
        if holder == self.ROOT:
            obj[NodeUtils.MAYA_NODE_TYPE_PROP] = self.WORLD
        made: Dict[int, str] = {}
        with RigUtils._active_mode(obj, "EDIT"):
            edit = obj.data.edit_bones
            stack = [(uid, None) for uid in reversed(tops)]
            while stack:
                uid, above = stack.pop()
                bone = edit.new(tree[uid].name)
                bone.tail = (0.0, 1.0, 0.0)  # a bone of no length is dropped
                bone.parent = above
                made[uid] = bone.name
                stack.extend((child, bone) for child in reversed(tree[uid].children) if child in bones)
        self.bones.update({uid: (obj, name) for uid, name in made.items()})
        return obj

    # ------------------------------------------------------------------ meshes
    def _mesh(self, uid: int) -> Any:
        """The mesh node *uid* draws, one for all that wear it with the same materials."""
        import bpy

        node = self.nodes.nodes[uid]
        own = node.geometry_id
        worn = own, tuple(node.material_ids), tuple(sorted(node.faces.items()))
        if worn in self._meshes:
            return self._meshes[worn]
        if own in self._meshes and not self.triangulate:
            mesh = self._meshes[own].copy()
            mesh.materials.clear()
        else:
            mesh = self._meshes[own] = bpy.data.meshes.new(node.shape.name)
            self._shape(mesh, self.nodes.mesh(uid))
        self._meshes[worn] = mesh
        for material in node.material_ids:
            mesh.materials.append(self._material(material))
        if len(mesh.polygons):
            faces = np.zeros(len(mesh.polygons), "i4")
            for face, which in node.faces.items():
                if face < len(faces) and which < len(node.material_ids):
                    faces[face] = which
            mesh.polygons.foreach_set("material_index", faces)
            if self.triangulate:
                self.cut(mesh)
        return mesh

    @staticmethod
    def cut(mesh: Any) -> None:
        """Cut the faces of *mesh* into triangles, each corner's normal as it was."""
        import bmesh

        rows = np.empty(len(mesh.loops) * 3, "f4")
        mesh.corner_normals.foreach_get("vector", rows)
        mesh.attributes.new("uncut_normal", "FLOAT_VECTOR", "CORNER").data.foreach_set("vector", rows)
        cut = bmesh.new()
        try:
            cut.from_mesh(mesh)
            bmesh.ops.triangulate(cut, faces=cut.faces[:])
            cut.to_mesh(mesh)
        finally:
            cut.free()
        rows = np.empty(len(mesh.loops) * 3, "f4")
        held = mesh.attributes["uncut_normal"]
        held.data.foreach_get("vector", rows)
        mesh.attributes.remove(held)
        mesh.normals_split_custom_set(rows.reshape(-1, 3))

    def _shape(self, mesh: Any, held: Any) -> None:
        """Give *mesh* the points, faces and layers of *held*, a ``ptk.MaMesh``."""
        mesh.vertices.add(len(held.points))
        mesh.vertices.foreach_set("co", np.asarray([p[:3] for p in held.points], "f4").ravel())
        if not held.faces:
            return
        counts = np.array([len(loop) for loop in held.faces], "i4")
        mesh.loops.add(int(counts.sum()))
        mesh.loops.foreach_set("vertex_index", np.concatenate(held.faces).astype("i4"))
        mesh.polygons.add(len(counts))
        mesh.polygons.foreach_set("loop_start", np.cumsum(counts, dtype="i4") - counts)
        mesh.update(calc_edges=True)
        hard = np.array([edge[2] for edge in held.edges], bool)
        if hard.any():
            sides = np.empty(len(mesh.loops), "i4")
            mesh.loops.foreach_get("edge_index", sides)
            sharp = np.zeros(len(mesh.edges), bool)
            sharp[sides] = hard[np.concatenate(held.face_edges)]
            mesh.attributes.new("sharp_edge", "BOOLEAN", "EDGE").data.foreach_set("value", sharp)
        for name, points, loops in held.uv_sets:
            layer = mesh.uv_layers.new(name=name, do_init=False)
            layer.uv.foreach_set("vector", self._corners(points, loops, counts, (0.0, 0.0)))
        for name, points, loops in held.color_sets:
            layer = mesh.color_attributes.new(name=name, type="BYTE_COLOR", domain="CORNER")
            layer.data.foreach_set("color_srgb", self._corners(points, loops, counts, (1.0, 1.0, 1.0, 1.0)))
        if mesh.uv_layers:
            mesh.uv_layers.active_index = 0
            mesh.uv_layers[0].active_render = True
        if mesh.color_attributes:
            mesh.color_attributes.active_color_index = mesh.color_attributes.render_color_index = 0
        mesh.normals_split_custom_set(np.asarray(held.corner_normals(), "f4"))

    @staticmethod
    def _corners(points: Sequence[Any], loops: Sequence[Any], counts: Any, bare: Tuple[float, ...]) -> Any:
        """What a set's *points* give each corner, *bare* where it says nothing of a face."""
        rows = np.full((len(points) + 1, len(bare)), bare, "f4")
        for i, point in enumerate(points):
            rows[i, : len(point)] = point[: len(bare)]
        which: List[int] = []
        for loop, count in zip(loops, counts):
            which += loop if loop and len(loop) == count else [-1] * count
        return rows[which].ravel()

    # ------------------------------------------------------------------ what moves a mesh
    def _dress(self, obj: Any, uid: int) -> None:
        """Give *obj* its mesh's shape keys, and bind it to the bones the file does."""
        self._keys(obj, uid)
        mesh = self.nodes.mesh(uid)
        skin = self.nodes.skinned.get(self.nodes.nodes[uid].geometry_id) if mesh.skin is not None else None
        if skin is None:
            return
        held: Dict[int, List[Tuple[int, float]]] = {}
        for point, row in skin.weights.items():
            for index, weight in row.items():
                if weight:
                    held.setdefault(index, []).append((point, weight))
        bound: Dict[int, List[Tuple[int, float]]] = {}
        arms: List[Any] = []
        for index, joint in sorted(skin.joints.items()):
            arm, name = self.bones.get(self.nodes.of_node.get(joint.id), (None, ""))
            if arm is None:
                continue
            if index in held:  # a joint that weighs on nothing has no group
                group = obj.vertex_groups.get(name) or obj.vertex_groups.new(name=name)
                bound[group.index] = held[index]
                if arm not in arms:
                    arms.append(arm)
        if bound:
            self._weigh(obj.data, bound)
        for arm in arms:
            modifier = obj.modifiers.new(arm.name, "ARMATURE")
            modifier.object, modifier.use_deform_preserve_volume = arm, skin.method == 1
            self._worn.setdefault(uid, arm)

    @staticmethod
    def _weigh(mesh: Any, bound: Dict[int, List[Tuple[int, float]]]) -> None:
        """Write *bound*, ``{group: [(point, weight)]}``, on *mesh* at once."""
        import bmesh

        held = bmesh.new()
        try:
            held.from_mesh(mesh)
            layer = held.verts.layers.deform.verify()
            points = list(held.verts)
            for group, rows in bound.items():
                for point, weight in rows:
                    if 0 <= point < len(points):
                        points[point][layer][group] = weight
            held.to_mesh(mesh)
        finally:
            held.free()

    def _keys(self, obj: Any, uid: int) -> None:
        """Every target on the mesh as a shape key, and each step on the way to one as a key
        of its own."""
        targets = self.nodes.shapes(uid)
        if not targets:
            return
        fresh = obj.data.shape_keys is None
        if fresh:
            rest = np.empty(len(obj.data.vertices) * 3, "f4")
            obj.data.vertices.foreach_get("co", rest)
            obj.shape_key_add(name="Basis", from_mix=False)
        free = iter(list(obj.data.shape_keys.key_blocks)[1:])
        for at, name, weight, steps in targets:
            steps = sorted(steps, key=lambda step: step[0])
            fulls = [full for full, _moves in steps]
            for i, (full, moves) in enumerate(steps):
                if fresh:
                    label = name if full == 1.0 or len(steps) == 1 else f"{name}_{full * 100:g}"
                    block = obj.shape_key_add(name=label, from_mix=False)
                    points = rest.reshape(-1, 3).copy()
                    rows = [point for point in moves if point < len(points)]
                    points[rows] += np.asarray([moves[point][:3] for point in rows], "f4").reshape(-1, 3)
                    block.data.foreach_set("co", points.ravel())
                else:
                    block = next(free, None)
                share = self._share(fulls, i)
                held = self.shapes.setdefault(at, [])
                if block is None or any(block == other for other, _share in held):
                    continue
                value = float(share(np.array([weight]))[0]) if share else weight
                block.slider_min, block.slider_max = max(-10.0, min(0.0, value)), min(10.0, max(1.0, value))
                block.value = value
                held.append((block, share))

    @staticmethod
    def _share(fulls: List[float], which: int) -> Optional[Callable]:
        """How much of step *which* a weight shows, each step whole at its one of *fulls*:
        ``share(weights) -> values``; ``None`` for the weight itself."""
        if fulls == [1.0]:
            return None
        at = np.array([0.0, *fulls])
        full = np.zeros(len(at))
        full[which + 1] = 1.0

        def share(weights: Any) -> Any:
            # Past either end, as the last span goes.
            span = np.clip(np.searchsorted(at, weights) - 1, 0, len(at) - 2)
            along = (weights - at[span]) / (at[span + 1] - at[span])
            return full[span] + (full[span + 1] - full[span]) * along

        return share

    # ------------------------------------------------------------------ the rest
    def _material(self, uid: int) -> Any:
        """A material as its own colors, with no map."""
        import bpy

        from blendertk.mat_utils._mat_utils import MatUtils

        if uid in self._materials:
            return self._materials[uid]
        values, node = self.values, self.nodes.scene.nodes[uid]
        material = self._materials[uid] = bpy.data.materials.new(node.name)
        tree = MatUtils.get_node_tree(material, create=True)
        shader = next((n for n in tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if shader is None:
            return material
        classic = self.nodes.scene.is_a(node, "lambert")
        for name, attr in (self.CLASSIC if classic else {"Base Color": "baseColor"}).items():
            if self.nodes.scene.row(node, attr):
                shader.inputs[name].default_value = (*values.three(node, attr), 1.0)
        if classic:
            shader.inputs["Emission Strength"].default_value = 1.0
            shader.inputs["Alpha"].default_value = 1.0 - sum(values.three(node, "transparency")) / 3.0
        # What a solid viewport draws it with.
        material.diffuse_color = shader.inputs["Base Color"].default_value
        return material

    def _camera(self, node: Any) -> Any:
        import bpy

        def number(attr: str, default: float = 0.0) -> float:
            return float(self.values.number(node.shape, attr, default))

        camera = bpy.data.cameras.new(node.name)
        camera.sensor_width = number("horizontalFilmAperture", 1.41732) * 25.4  # inches
        camera.sensor_height = number("verticalFilmAperture", 0.94488) * 25.4
        camera.sensor_fit = "HORIZONTAL" if camera.sensor_width >= camera.sensor_height else "VERTICAL"
        camera.lens = number("focalLength", 35.0)
        camera.shift_x, camera.shift_y = (
            number(f"{side}FilmOffset") * 25.4 / (camera.sensor_width or 1.0) for side in ("horizontal", "vertical")
        )
        camera.clip_start = number("nearClipPlane", 0.1) * self.scale
        camera.clip_end = number("farClipPlane", 10000.0) * self.scale
        camera.dof.focus_distance = number("focusDistance", 5.0) * self.scale
        if number("depthOfField"):
            camera.dof.use_dof, camera.dof.aperture_fstop = True, number("fStop", 5.6)
        if number("orthographic"):  # the view's width
            camera.type, camera.sensor_fit = "ORTHO", "HORIZONTAL"
            camera.ortho_scale = number("orthographicWidth", 30.0) * self.scale
        return camera

    def _own(self, held: Any, uid: int) -> None:
        """Give *held* what a person, or a tool, gave the node, less what its app notes on
        every node of its own accord."""
        notes = self.nodes.notes(uid)
        formats = ptk.FbxFile.own_properties(notes) | ptk.MeshConvert.HOST_PROPERTIES
        for name, value in notes.items():
            if name not in formats:
                held[name] = value


# -----------------------------------------------------------------------------

if __name__ == "__main__":
    pass
