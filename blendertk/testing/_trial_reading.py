# !/usr/bin/python
# coding=utf-8
"""What a tool did to a scene of Blender."""

from typing import Any, Dict, List, Sequence, Set, Tuple

import numpy as np

from blendertk.core_utils._core_utils import CoreUtils
from blendertk.edit_utils.components import Components


class BlenderTrialReading:
    """What a tool could change in a scene of ``BlenderTrialHost``, by kind and name.

    An object, its mesh, and what they are made with (materials, actions, rigs, collections) are read
    whole, the tools' and the scene's settings too. Left out: what is selected, and which object, slot,
    shape or group is active, which a tool may leave as it likes; the render, the windows and the screen;
    and a datablock of any other kind (an image, a node group, a text), of which the name alone is read.
    """

    #: Settings that follow from others, or are only what a panel shows. ``dimensions`` is what is drawn.
    _DERIVED = {
        "active_material_index", "active_shape_key_index", "dimensions", "matrix", "matrix_basis", "matrix_local",
        "matrix_world", "name", "name_full", "show_expanded", "tag", "use_fake_user",
    }  # fmt: skip
    #: How the value of an attribute is held, by its type: the name it has, and how many numbers it is.
    _HELD = {
        "FLOAT": ("value", 1),
        "INT": ("value", 1),
        "INT8": ("value", 1),
        "BOOLEAN": ("value", 1),
        "FLOAT_VECTOR": ("vector", 3),
        "FLOAT2": ("vector", 2),
        "FLOAT_COLOR": ("color", 4),
        "BYTE_COLOR": ("color", 4),
        "QUATERNION": ("value", 4),
        "INT32_2D": ("value", 2),
        "INT16_2D": ("value", 2),
    }
    #: The property of a scene that says which call of a tool it was last made ready for; it is not read.
    CALL = "trial_call"
    #: The settings of each type of thing met, by its class: finding them takes longer than reading them.
    _SETTINGS: Dict[Any, List[Tuple[str, Any]]] = {}

    def read(self) -> Dict[Tuple[str, str], Any]:
        import bpy

        layer = CoreUtils.active_view_layer()
        layer.update()
        depsgraph = CoreUtils._evaluated_depsgraph()
        inside = {obj.name for obj in layer.objects if obj}
        scene = bpy.context.scene
        reading: Dict[Tuple[str, str], Any] = {
            ("setting", "scene"): (
                bpy.context.mode,
                tuple(map(self.settings, (scene, scene.unit_settings, scene.tool_settings, scene.cursor))),
                self.settings(bpy.context.preferences.edit),
                tuple((marker.name, marker.frame) for marker in scene.timeline_markers),
                self._shown(layer.layer_collection),
            )
        }
        for obj in bpy.data.objects:
            name, world = obj.name, Components._drawn_world(obj, depsgraph)
            reading["object", name] = (
                np.array(world, dtype=float),
                name in inside and obj.hide_get(view_layer=layer),
                tuple(collection.name for collection in obj.users_collection),
                self.settings(obj),
                self._parts(obj.constraints),
                self._parts(obj.modifiers),
                self._parts(group for group in obj.vertex_groups),
                self._parts(slot for slot in obj.material_slots),
                self._played(obj),  # another may play the same keys, and change them
                tuple((bone.name, self.settings(bone), self._parts(bone.constraints)) for bone in obj.pose.bones)
                if obj.pose
                else (),
            )
            reading["pivot", name] = np.array(world.translation * scene.unit_settings.scale_length)
            if obj.type != "MESH":
                continue
            mesh = obj.data
            reading["points", name] = self.drawn(obj, depsgraph).ravel()
            corners = self.held(mesh.loops, "vertex_index", dtype=np.int32)
            reading["facing", name] = self._facing(mesh, corners, world, scene.unit_settings.scale_length).ravel()
            reading["mesh", name] = (
                len(mesh.polygons),
                corners.tobytes(),  # in the order each face is wound
                mesh.has_custom_normals,
                self.settings(mesh),
                self._attributes(mesh),
                self._used_layers(mesh),
                tuple(slot.name for slot in mesh.materials if slot),
                self._shapes(mesh.shape_keys),
                self._weights(mesh) if obj.vertex_groups else (),
            )
        for block in CoreUtils.all_ids():
            if block.id_type == "OBJECT":  # read above
                continue
            made = getattr(self, f"_of_{block.id_type.lower()}", None)
            reading["node", f"{block.id_type.lower()} {block.name}"] = made(block) if made else True
        return reading

    def owned(self, given: Sequence[str]) -> Set[Tuple[str, str]]:
        import bpy

        tops = [obj for obj in map(bpy.data.objects.get, given) if obj]
        under = {obj for top in tops for obj in (top, *top.children_recursive)}
        keys = {(kind, obj.name) for obj in under for kind in ("object", "pivot", "points", "facing", "mesh")}
        data = {obj.data for obj in under if obj.data}
        # A mesh shared with an instance is the instance's too, whose place is its own.
        shared = [obj.name for obj in bpy.data.objects if obj.data in data]
        keys |= {(kind, name) for name in shared for kind in ("points", "facing", "mesh")}
        beside = set(data)
        for held in (*under, *data):
            beside |= set(getattr(held, "users_collection", ())) | set(getattr(held, "materials", ()))
            beside.add(getattr(held, "shape_keys", None))
            beside.add(held.animation_data.action if held.animation_data else None)
        return keys | {("node", f"{block.id_type.lower()} {block.name}") for block in beside if block}

    # --- the parts of a reading ------------------------------------------------------------
    @classmethod
    def settings(cls, held: Any) -> List[Any]:
        """What can be set on *held*, whatever it is, and its custom properties; of another datablock its name.
        A list, which a stage compares whole: a tuple it takes apart, for the arrays one may hold."""
        found = cls._SETTINGS.get(type(held))
        if found is None:
            found = cls._SETTINGS[type(held)] = [
                (prop.identifier, cls._reader(prop))
                for prop in held.bl_rna.properties
                if prop.identifier not in cls._DERIVED
                and not prop.identifier.startswith("annotation_")  # a pen's, one of which warns when it is read
                and cls._reader(prop)
            ]
        return [*[read(getattr(held, name)) for name, read in found], cls._custom(held)]

    @staticmethod
    def _reader(prop: Any) -> Any:
        """What makes a value of the setting *prop* one that outlives it; ``None`` for no setting."""
        if prop.type == "POINTER":
            kind = prop.fixed_type
            while kind.base:
                kind = kind.base
            return (lambda block: block and block.name) if kind.identifier == "ID" else None
        if prop.is_readonly or prop.type == "COLLECTION":
            return None
        if not getattr(prop, "is_array", False):
            return lambda value: value
        return tuple if not prop.array_dimensions[1] else lambda rows: tuple(map(tuple, rows))

    @classmethod
    def _custom(cls, held: Any) -> Tuple[Any, ...]:
        """The custom properties of *held*."""

        def plain(value: Any) -> Any:
            whole = getattr(value, "to_dict", None) or getattr(value, "to_list", None)
            return repr(whole()) if whole else getattr(value, "name", value)

        try:
            return tuple(sorted((name, plain(value)) for name, value in held.items() if name != cls.CALL))
        except TypeError:  # a type that takes none
            return ()

    @classmethod
    def _parts(cls, held: Any) -> Tuple[Any, ...]:
        """Each of a thing's modifiers, constraints and such, in order."""
        return tuple((part.name, type(part).__name__, cls.settings(part)) for part in held)

    @classmethod
    def _curves(cls, curves: Any) -> Tuple[Any, ...]:
        return tuple(
            (
                curve.data_path,
                curve.array_index,
                curve.mute,
                curve.extrapolation,
                *(cls.held(curve.keyframe_points, name, 2) for name in ("co", "handle_left", "handle_right")),
                cls.held(curve.keyframe_points, "interpolation", dtype=np.int32).tobytes(),
                len(curve.modifiers),
            )
            for curve in curves
        )

    @classmethod
    def _played(cls, held: Any) -> Tuple[Any, ...]:
        """What animates *held*: its action and the keys it plays there, its strips and its drivers."""
        motion = held.animation_data
        if motion is None:
            return ()
        return (
            motion.action.name if motion.action else "",
            cls._curves(CoreUtils.animating_fcurves(held)),
            tuple((track.name, track.mute, cls._parts(track.strips)) for track in motion.nla_tracks),
            tuple(
                (curve.data_path, curve.array_index, curve.driver.type, curve.driver.expression, len(curve.driver.variables))
                for curve in motion.drivers
            ),
        )

    @classmethod
    def _attributes(cls, mesh: Any) -> Tuple[Any, ...]:
        """The attributes of *mesh*: UV maps and colors, the material of each face, which are flat, which edges
        are sharp, seams or creased, what is hidden, and any other. Not one of Blender's own, what is selected
        among them."""
        found = []
        for layer in mesh.attributes:
            name, width = cls._HELD.get(layer.data_type, ("", 0))
            own = layer.name.startswith(".") and not layer.name.startswith(".hide_")
            if width and layer.name != "position" and not own:
                values = cls.held(layer.data, name, width)
                # A flag that is set nowhere is as good as absent.
                if layer.data_type != "BOOLEAN" or values.any():
                    found.append((layer.name, layer.domain, layer.data_type, values))
        return tuple(sorted(found, key=lambda row: row[0]))

    @staticmethod
    def _used_layers(mesh: Any) -> Tuple[Any, ...]:
        """The UV map and the colors of *mesh* that tools work on, and those a render and an export take."""
        maps, colors = mesh.uv_layers, mesh.color_attributes
        rendered = [layer.name for layer in maps if layer.active_render]
        return maps.active and maps.active.name, rendered, colors.active_color_name, colors.default_color_name

    @classmethod
    def _shapes(cls, shapes: Any) -> Tuple[Any, ...]:
        if shapes is None:
            return ()
        keys = tuple(
            (key.name, key.relative_key.name, cls.settings(key), cls.held(key.data, "co", 3)) for key in shapes.key_blocks
        )
        return (*keys, cls._played(shapes))

    @staticmethod
    def _weights(mesh: Any) -> Any:
        return np.array([[v.index, held.group, held.weight] for v in mesh.vertices for held in v.groups], dtype=float)

    @classmethod
    def _shown(cls, held: Any) -> Tuple[Any, ...]:
        """Which collections of a view layer are left out of it, or hidden."""
        return held.name, held.exclude, held.hide_viewport, tuple(map(cls._shown, held.children))

    # --- a datablock beside the objects, by its type --------------------------------------
    @classmethod
    def _of_material(cls, material: Any) -> Tuple[Any, ...]:
        tree = CoreUtils.node_tree_of(material)
        nodes = tree.nodes if tree else ()
        values = tuple(
            (node.name, tuple(cls.settings(socket) for socket in node.inputs if hasattr(socket, "default_value")))
            for node in nodes
        )
        links = tuple(
            (link.from_node.name, link.from_socket.name, link.to_node.name, link.to_socket.name)
            for link in (tree.links if tree else ())
        )
        return cls.settings(material), cls._parts(nodes), values, links

    @classmethod
    def _of_action(cls, action: Any) -> Tuple[Any, ...]:
        return tuple((slot.identifier, cls._curves(CoreUtils._slot_fcurves(action, slot))) for slot in action.slots)

    @classmethod
    def _of_armature(cls, armature: Any) -> Tuple[Any, ...]:
        bones = tuple((bone.name, np.array(bone.matrix_local), cls.settings(bone)) for bone in armature.bones)
        return cls.settings(armature), bones

    @classmethod
    def _of_collection(cls, collection: Any) -> Tuple[Any, ...]:
        return cls.settings(collection), tuple(obj.name for obj in collection.objects), tuple(collection.children.keys())

    @classmethod
    def _of_camera(cls, camera: Any) -> List[Any]:
        return cls.settings(camera)

    _of_light = _of_camera

    @classmethod
    def drawn(cls, obj: Any, depsgraph: Any) -> Any:
        """The points of the mesh of *obj* as it is drawn, in the world in meters."""
        import bpy

        mesh, world = Components._drawn_mesh(obj, depsgraph)
        points = cls.held(mesh.vertices, "co", 3).reshape(-1, 3).astype(float) @ world[:3, :3].T + world[:3, 3]
        return points * bpy.context.scene.unit_settings.scale_length

    @staticmethod
    def held(items: Any, name: str, width: int = 1, dtype: Any = np.float32) -> Any:
        """One value of each of *items*, *width* numbers wide. None in Edit Mode, where most are away."""
        values = np.empty(len(items) * width, dtype=dtype)
        items.foreach_get(name, values)
        return values

    @classmethod
    def _facing(cls, mesh: Any, corners: Any, world: Any, meters: float) -> Any:
        """For each corner of *mesh*, its place in the world, in meters, and one its normal's way from there.

        Of the mesh itself: a modifier that cuts its faces, as the live one here does, gives the same
        corner more than once.
        """
        world = np.array(world, dtype=float)
        turn = np.linalg.pinv(world[:3, :3])  # by its transpose a normal stays square to its face
        normals = cls.held(mesh.corner_normals, "vector", 3).reshape(-1, 3) @ turn
        normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-9)
        points = cls.held(mesh.vertices, "co", 3).reshape(-1, 3)[corners[: len(normals)]]
        return (points @ world[:3, :3].T + world[:3, 3]) * meters + normals
