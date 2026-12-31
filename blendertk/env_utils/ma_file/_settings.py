# !/usr/bin/python
# coding=utf-8
"""What only Blender sets of a thing, by name, both ways: an object drawn in front, a bone's
curve, a camera's frame of its view, a shader's subsurface.

A setting Maya has no word for rides the node as an attribute named as Blender names it, in
Maya's spelling (``show_in_front``: ``showInFront``), and is set again where the file is read.
Which there are is Blender's to say (each type's ``bl_rna``), never a list kept here: every
one that holds other than Blender makes a new one with, but what the file states by other
means (:attr:`Settings.STATED`).
"""

import math
import re
from types import MappingProxyType
from typing import Any, Container, Dict, Iterable, Iterator, Mapping, Optional, Sequence, Set, Tuple

import pythontk as ptk

from blendertk.node_utils._node_utils import NodeUtils


class Settings:
    """Reads and sets what only Blender sets of an object, a bone, what an object draws, or a
    grouping of them."""

    #: What of each type a file states by other means, or that is no setting: where a thing
    #: stands, what hides it, its lens, its outline; what a session is at.
    STATED: Dict[str, frozenset] = {
        "Object": frozenset(
            (
                "parent_type parent_vertices parent_bone use_parent_final_indices location rotation_mode rotation_quaternion "
                "rotation_axis_angle rotation_euler scale dimensions delta_location delta_rotation_euler delta_rotation_quaternion delta_scale "
                "lock_location lock_rotation lock_scale matrix_world matrix_local matrix_basis matrix_parent_inverse empty_display_type "
                "empty_display_size empty_image_offset empty_image_depth empty_image_side show_empty_image_perspective show_empty_image_orthographic "
                "show_empty_image_only_axis_aligned use_empty_image_alpha hide_viewport hide_render instance_type show_instancer_for_render show_instancer_for_viewport "
                "use_instance_vertices_rotation use_instance_faces_scale instance_faces_scale show_only_shape_key use_shape_key_edit_mode "
                "use_mesh_mirror_x use_mesh_mirror_y use_mesh_mirror_z"
            ).split()
        ),
        "Mesh": frozenset("uv_layer_clone_index uv_layer_stencil_index use_auto_texspace auto_texspace texspace_location texspace_size".split()),
        "Curve": frozenset("use_path use_path_follow path_duration eval_time use_auto_texspace texspace_location texspace_size".split()),
        "Curves": frozenset(("surface_uv_map",)),
        "Camera": frozenset(
            "type angle_x angle_y angle clip_start clip_end lens sensor_width sensor_height ortho_scale shift_x shift_y "
            "dof.use_dof dof.focus_distance dof.focus_subtarget dof.aperture_fstop".split()
        ),
        "Armature": frozenset(),
        "Collection": frozenset(("hide_viewport", "hide_render")),
        "BoneCollection": frozenset(("is_expanded",)),
        # ``blend_method`` is another name of ``surface_render_method``
        "Material": frozenset("use_nodes blend_method paint_active_slot paint_clone_slot".split()),
        "Bone": frozenset("use_relative_parent head_radius tail_radius hide select".split()),
        "PoseBone": frozenset(
            (
                "location scale rotation_quaternion rotation_axis_angle rotation_euler rotation_mode matrix matrix_basis lock_location "
                "lock_rotation lock_scale hide select"
            ).split()
        ),
        # a *Simple* one is no preview, and the last is a curve's
        "SubsurfModifier": frozenset("show_expanded is_active open_adaptive_subdivision_panel open_advanced_panel subdivision_type use_apply_on_spline".split()),
        "ShapeKey": frozenset("name value vertex_group mute select".split()),
        "Action": frozenset("use_frame_range frame_start frame_end frame_range".split()),
        # its frames and what it is keyed by (``Actions._strip``)
        "NlaStrip": frozenset(
            "name frame_start frame_end frame_start_raw frame_end_raw frame_start_ui frame_end_ui action_slot_handle last_slot_identifier influence strip_time select".split()
        ),
    }
    #: The attribute of an armature left in *Rest Position*, and its word. A file is written
    #: with every armature posed, so its keys are in it (``MaStating._evaluated``), and one is
    #: at rest again once all else of the file is here (``MaMaking.land``). One that hangs under
    #: another's bones says it of itself posed too (:attr:`POSED`), and lands as an armature of
    #: its own by that: joints under joints are one skeleton in Maya.
    AT_REST = "posePosition", "REST"
    POSED = "posePosition", "POSE"
    #: The parts of each type that hold settings of their own.
    PARTS = {"Object": ("display",), "Camera": ("dof",), "Bone": ("color", "color.custom"), "PoseBone": ("color", "color.custom")}
    #: What Blender makes a bone, a bone collection or a modifier with, where its type declares
    #: another (none can be made alone to ask).
    BONE = {
        "Bone": {"inherit_scale": "FULL", "use_inherit_rotation": True, "envelope_distance": 0.25, "envelope_weight": 1.0, "bbone_segments": 1, "bbone_x": 0.1, "bbone_z": 0.1, "display_type": "ARMATURE_DEFINED"},
        "BoneCollection": {"is_visible": True},
        "SubsurfModifier": {"show_viewport": True, "show_render": True, "show_in_editmode": True},
        "PoseBone": {"custom_shape_wire_width": 1.0, "lock_rotations_4d": True, **{f"ik_{end}_{axis}": side * math.pi for end, side in (("min", -1.0), ("max", 1.0)) for axis in "xyz"}},
    }
    #: What of a bone links it to another thing, and the link's name.
    POINTERS = {
        "PoseBone": {"custom_shape": "customShape", "custom_shape_transform": "customShapeTransform"},
        "Bone": {"bbone_custom_handle_start": "bboneCustomHandleStart", "bbone_custom_handle_end": "bboneCustomHandleEnd"},  # what its curve follows
    }
    #: How a bone's shape is drawn on it: said where the shape is a node of the file, whose
    #: curves the joint draws as this leaves them (``MaStating._shape_of``).
    WORN = frozenset(
        "custom_shape_scale_xyz custom_shape_translation custom_shape_rotation_euler use_custom_shape_bone_size "
        "use_transform_at_custom_shape use_transform_around_custom_shape".split()
    )
    #: What one node stands for two of, and what the second's settings are told by where the
    #: first has one of the name: ``{the second: (the first, the word)}``.
    BESIDE = {"Bone": ("PoseBone", "rest"), "Armature": ("Object", "armature")}
    #: What leads every attribute of a type, where a node Maya makes for it has names of its own
    #: for other things (a Phong E's ``roughness``), or holds them for another (a mesh, for the
    #: Subdivision over it); and of the shader node of a material.
    LED = {"Material": "material", "SubsurfModifier": ptk.MaSmooth.LED}
    NODE = "bsdf"

    #: What Maya has a word of its own for of what a map passes: ``{(the node of it, its setting):
    #: (how it is told, {Blender's value: Maya's}, none where both have a number))}``
    #: (``ptk.MaMaterials.seen``). It is stated so, and rides by no name.
    SEEN = {
        ("image", "interpolation"): ("filter", {"Closest": "nearest"}),
        ("image", "extension"): ("beyond", {"CLIP": "clip", "MIRROR": "mirror"}),
        ("bump", "Strength"): ("depth", None),
    }

    _known: Dict[Tuple[str, str], Dict[str, Tuple[str, Any]]] = {}  # {(type, what it holds): {attribute: (the setting's path, what it is made with)}}

    #: The attribute that says a camera fits its film to the longer side of the image
    #: (``AUTO``), where Maya's names a side.
    SENSOR_FIT = "sensorFit"
    #: The attributes that say what a shape key's slider goes between, and which key it is told from.
    ENDS, RELATIVE = ("sliderMin", "sliderMax"), "relativeKey"

    @staticmethod
    def fitted(camera: Any, scene: Any) -> str:
        """The side the view of the camera data *camera* is fitted to in an image of *scene*'s,
        ``"width"`` or ``"height"``."""
        if camera.sensor_fit != "AUTO":
            return "width" if camera.sensor_fit == "HORIZONTAL" else "height"
        image = scene.render
        return "width" if image.resolution_x * image.pixel_aspect_x >= image.resolution_y * image.pixel_aspect_y else "height"

    @classmethod
    def landed(cls, held: Any) -> Dict[str, Any]:
        """``{the setting's path: what a landing leaves it at}`` where that is not what Blender
        makes *held* with: what is no one's choice, so said by nothing."""
        import bpy

        if isinstance(held, bpy.types.Camera):  # a side is Maya's to name (``filmFit``)
            return {"sensor_fit": "HORIZONTAL" if held.sensor_fit == "AUTO" else held.sensor_fit}
        if isinstance(held, bpy.types.Bone) and NodeUtils.is_transform_bone(held):  # deforms where a skin binds it
            return {"use_deform": held.use_deform}
        if isinstance(held, bpy.types.Material):  # a solid view draws it in its shader's color
            from blendertk.mat_utils.mat_manifest import MatManifest

            return MatManifest.unset(held)
        return {}

    @classmethod
    def share(cls, name: str, objects: Sequence[Any]) -> None:
        """Have *objects*, whose data were one, or one object's, called *name*, where their file was
        written (``ptk.MaNodes.shared``), draw one again, so called: each whose data still hold,
        and play, what the first's do."""
        import bpy

        for obj in objects[1:]:
            first = objects[0]
            if obj.data != first.data and cls._whole(obj.data) == cls._whole(first.data):
                held, obj.data = obj.data, first.data
                played = held.animation_data and held.animation_data.action
                bpy.data.batch_remove([held, *([played] if played and played.users == 1 else ())])
        if objects:
            objects[0].data.name = name

    @classmethod
    def _whole(cls, data: Any) -> Dict[Any, Any]:
        """All *data*, what an object draws, holds but its name, and the keys it plays."""
        from blendertk.anim_utils._anim_utils import AnimUtils

        out: Dict[Any, Any] = {name: str(data[name]) for name in data.keys()}
        for holder in (data, getattr(data, "dof", None)):
            for prop in holder.bl_rna.properties if holder is not None else ():
                if not prop.is_readonly and prop.identifier != "name" and prop.type in ("BOOLEAN", "INT", "FLOAT", "STRING", "ENUM", "POINTER"):
                    value = getattr(holder, prop.identifier)
                    out[holder.bl_rna.identifier, prop.identifier] = tuple(value) if getattr(prop, "is_array", False) else value
        for curve in AnimUtils.get_fcurves([data]):
            out[curve.data_path, curve.array_index] = [(*key.co, *key.handle_left, *key.handle_right, key.interpolation) for key in curve.keyframe_points]
        return out

    @classmethod
    def pointers(cls, held: Any) -> Iterator[Tuple[str, Any]]:
        """``(the attribute, what it points at)`` of each setting of *held* that is a link to
        another thing (:attr:`POINTERS`): a node's own link in the file."""
        for path, name in cls.POINTERS.get(cls._kind(held), {}).items():
            thing = getattr(held, path)
            if thing is not None:
                yield name, thing

    @classmethod
    def point(cls, held: Any, name: str, thing: Any) -> bool:
        """Set the setting of *held*, or of the bone a pose bone poses, that the link *name* says
        to *thing*; whether there is one that takes it."""
        path = next((path for path, said in cls.POINTERS.get(cls._kind(held), {}).items() if said == name), None)
        if path is None:
            return hasattr(held, "bone") and hasattr(thing, "bone") and cls.point(held.bone, name, thing.bone)
        try:
            setattr(held, path, thing)
        except TypeError:  # another's link of the name
            return False
        return True

    @classmethod
    def _kind(cls, held: Any) -> Optional[str]:
        """The type *held* is known by here."""
        import bpy

        return next((name for name in cls.STATED if isinstance(held, getattr(bpy.types, name))), None)

    @staticmethod
    def _made(kind: str, data: Any) -> Any:
        """A new data-block of *kind*, as Blender makes one (an object, one of *data*), a
        curve one in space, as a landing's are; ``None`` for a bone."""
        import bpy

        def curve() -> Any:
            made = bpy.data.curves.new("made", "CURVE")
            made.dimensions = "3D"
            return made

        makers = {
            # an image an Empty shows is no data an object is made with
            "Object": lambda: bpy.data.objects.new("made", None if isinstance(data, bpy.types.Image) else data),
            "Mesh": lambda: bpy.data.meshes.new("made"),
            "Curve": curve,
            "Curves": lambda: bpy.data.hair_curves.new("made"),
            "Camera": lambda: bpy.data.cameras.new("made"),
            "Armature": lambda: bpy.data.armatures.new("made"),
            "Collection": lambda: bpy.data.collections.new("made"),
            "Material": lambda: bpy.data.materials.new("made"),
        }
        return makers[kind]() if kind in makers else None

    @staticmethod
    def _plain(value: Any) -> Any:
        """*value* as numbers, a string, or a list of numbers."""
        return value if isinstance(value, (bool, int, float, str)) else [v if isinstance(v, (bool, int)) else float(v) for v in value]

    @classmethod
    def value(cls, held: Any, path: str) -> Any:
        """The setting *path* of *held*, as numbers, a string, or a list of numbers."""
        return cls._plain(held.path_resolve(path))

    @classmethod
    def names(cls, kind: str, data: Any = None) -> Dict[str, Tuple[str, Any]]:
        """``{the attribute a node is given: (the setting's path, what Blender makes it with)}``
        of each setting of *kind* only Blender has; an object's as Blender makes one of
        *data*."""
        import bpy

        key = kind, f"{type(data).__name__}.{getattr(data, 'type', '')}"
        if key in cls._known:
            return cls._known[key]
        never = set(bpy.types.ID.bl_rna.properties.keys()) | cls.STATED[kind]
        made, bone, out = cls._made(kind, data), cls.BONE.get(kind, {}), {}
        first, word = cls.BESIDE.get(kind, (None, ""))
        taken = cls.names(first) if first else {}
        try:
            for part in ("", *cls.PARTS.get(kind, ())):
                rna, holder = getattr(bpy.types, kind).bl_rna, made
                for step in filter(None, part.split(".")):
                    rna, holder = rna.properties[step].fixed_type, getattr(holder, step, None)
                for prop in rna.properties:
                    path = f"{part}.{prop.identifier}".lstrip(".")
                    if prop.is_readonly or path in never or prop.identifier.startswith("active_") or prop.type not in ("BOOLEAN", "INT", "FLOAT", "STRING", "ENUM"):
                        continue
                    if prop.type == "ENUM" and prop.is_enum_flag:
                        continue
                    if holder is not None:
                        value = getattr(holder, prop.identifier)
                    else:
                        value = bone.get(path, prop.default_array if getattr(prop, "is_array", False) else prop.default)
                    name = cls._spelled(path.replace(".", "_").split("_"))
                    if name in taken:
                        name = cls._spelled((word, name))
                    out[cls._spelled((cls.LED[kind], name)) if kind in cls.LED else name] = path, cls._plain(value)
        finally:
            if made is not None:
                bpy.data.batch_remove([made])
        cls._known[key] = out
        return out

    @classmethod
    def called(cls, kind: str, path: str) -> str:
        """The attribute that says the setting *path* of a *kind*; ``""`` where none does."""
        return next((name for name, (at, _made) in cls.names(kind).items() if at == path), "")

    @staticmethod
    def _spelled(words: Iterable[str]) -> str:
        """*words* as Maya spells an attribute of them: ``showInFront``."""
        first, *rest = words
        return first + "".join(part[:1].upper() + part[1:] for part in rest)

    @classmethod
    def _shader(cls, node: Any, *led: str) -> Dict[str, Tuple[bool, str, Any]]:
        """``{an attribute: (whether it is an input, its name, what Blender makes it with)}`` of
        each input, and each setting, of a shader node of *node*'s type that no reading of a
        material states (its row of ``MatManifest.NODE_TABLE``): a subsurface's radius. *led*:
        what leads each attribute; :attr:`NODE` by default."""
        import bpy

        from blendertk.mat_utils.mat_manifest import MatManifest

        led = led or (cls.NODE,)
        key = node.bl_idname, " ".join(led)
        if key not in cls._known:
            stated = {*((MatManifest.NODE_TABLE.get(node.bl_idname) or {}).get("values") or ()), "Weight"}  # a weight is a closure's own
            tree = bpy.data.node_groups.new("made", "ShaderNodeTree")
            try:
                made = tree.nodes.new(node.bl_idname)
                never = set(bpy.types.ShaderNode.bl_rna.properties.keys())
                out: Dict[str, Tuple[bool, str, Any]] = {
                    cls._spelled((*led, *prop.identifier.split("_"))): (False, prop.identifier, cls._plain(getattr(made, prop.identifier)))
                    for prop in made.bl_rna.properties
                    if prop.identifier not in never and not prop.is_readonly and prop.type in ("BOOLEAN", "INT", "FLOAT", "STRING", "ENUM")
                }
                for socket in made.inputs:  # one that shows no number has none to say (a tangent)
                    if socket.name not in stated and not socket.hide_value and hasattr(socket, "default_value"):
                        out[cls._spelled((*led, *socket.name.split()))] = True, socket.name, cls._plain(socket.default_value)
            finally:
                bpy.data.node_groups.remove(tree)
            cls._known[key] = out
        return cls._known[key]

    @staticmethod
    def _sockets(node: Any) -> Dict[str, Any]:
        """``{name: input}`` of *node*: each it has, also one a setting of it leaves out
        (a skin's index), which its ``inputs`` hold by no name."""
        return {socket.name: socket for socket in reversed(node.inputs)} if node is not None else {}

    @staticmethod
    def _drawn(material: Any) -> Any:
        """The shader node *material* is read on (``MatManifest``); ``None`` where it has none."""
        from blendertk.mat_utils.mat_manifest import MatManifest

        return MatManifest._shader(material)[0]

    @classmethod
    def _shading(cls, material: Any) -> Iterator[Tuple[str, str, Any, Dict[str, Tuple[bool, str, Any]]]]:
        """``(the channel, a word of it, the node, its settings (:meth:`_shader`))`` of each node
        *material* is read on: its shader, of no channel, and what each of its maps passes
        (``MatManifest.map_nodes``), whose settings the two lead: ``normalNormalMapStrength``."""
        from blendertk.mat_utils.mat_manifest import MatManifest

        drawn = cls._drawn(material)
        if drawn is None:
            return
        yield "", "", drawn, cls._shader(drawn)
        for channel, passed in MatManifest.map_nodes(material).items():
            for word, node in passed.items():
                yield channel, word, node, cls._shader(node, channel, *word.split("_"))

    @classmethod
    def of_shader(cls, material: Any) -> Iterator[Tuple[str, str, Any]]:
        """``(the attribute, what Blender calls it, its value)`` of each number of the shader of
        *material*, and of what its maps pass, that no reading states and that is not as Blender
        makes it. An input a node feeds has none; what Maya has a word for is told by that
        (:meth:`seen`)."""
        for _channel, word, node, held in cls._shading(material):
            for name, called, value in cls._set_on(node, held):
                values = cls.SEEN.get((word, called), ("", {}))[1]
                if values is not None and value not in list(values):
                    yield name, " ".join(filter(None, (word, called))).replace("_", " "), value

    @classmethod
    def _set_on(cls, node: Any, settings: Mapping[str, Tuple[bool, str, Any]]) -> Iterator[Tuple[str, str, Any]]:
        """``(the attribute, the setting, its value)`` of each of *settings* that *node* holds
        otherwise than Blender makes it."""
        sockets = cls._sockets(node)
        for name, (is_input, called, made) in settings.items():
            held = sockets.get(called) if is_input else None
            if held is not None and held.is_linked:
                continue
            value = cls._plain(held.default_value if is_input else getattr(node, called))
            if not cls._same(value, made):
                yield name, called, value

    @classmethod
    def seen(cls, material: Any) -> Dict[str, Dict[str, Any]]:
        """How each map of *material* is seen, in the words Maya has its own for
        (``ptk.MaMaterials.seen``)."""
        out: Dict[str, Dict[str, Any]] = {}
        for channel, word, node, held in cls._shading(material):
            for _name, called, value in cls._set_on(node, held):
                told, values = cls.SEEN.get((word, called), ("", {}))
                if values is None or value in list(values):
                    out.setdefault(channel, {})[told] = value if values is None else values[value]
        return out

    @classmethod
    def as_seen(cls, seen: Mapping[str, Mapping[str, Any]]) -> Dict[str, Any]:
        """What :meth:`seen` says, as the settings by the attributes that say them."""
        return {
            cls._spelled((channel, *word.split("_"), *called.split("_"))): value if values is None else next(own for own, theirs in values.items() if theirs == value)
            for channel, held in seen.items()
            for (word, called), (told, values) in cls.SEEN.items()
            for value in ([held[told]] if told in held and (values is None or held[told] in values.values()) else ())
        }

    @classmethod
    def of_images(cls, held: Any, channels: Iterable[str]) -> Dict[str, Dict[str, str]]:
        """``{channel: what a file says of the image of its map}`` of each of *channels* of the
        material *held*, by names that say no channel: two that read one file and are told
        apart are two nodes (``MatManifest.wire``)."""
        led = {channel: cls._spelled((channel, "image")) for channel in channels}
        return {channel: {name[len(word) :]: str(held[name]) for name in held.keys() if name.startswith(word)} for channel, word in led.items()}

    @classmethod
    def carry(cls, held: Any, to: Any) -> None:
        """Set *to*, the material built in place of *held*, as that was: its settings, the color it was
        given (``NodeUtils.MAYA_COLOR_PROP``), and what a file says of its shader (:meth:`of_shader`),
        which stands on it as custom properties until there is the shader that takes it."""
        for name, value in cls._differs(held):
            cls.land(to, name, value)
        if NodeUtils.MAYA_COLOR_PROP in held.keys():
            to[NodeUtils.MAYA_COLOR_PROP] = held[NodeUtils.MAYA_COLOR_PROP].to_dict()
        for _channel, _word, node, held_by in cls._shading(to):
            sockets = cls._sockets(node)
            for name, (is_input, called, _made) in held_by.items():
                if name not in to.keys():
                    continue
                value = to[name].to_list() if hasattr(to[name], "to_list") else to[name]
                try:
                    setattr(*((sockets[called], "default_value") if is_input else (node, called)), value)
                except (TypeError, ValueError):  # another's attribute of the name
                    continue
                del to[name]

    @classmethod
    def played(cls, armature: Any) -> Dict[str, Set[str]]:
        """``{a bone: the paths from its pose bone}`` of what keys, or a driver, play of the pose
        bones of *armature*."""
        from blendertk.anim_utils._anim_utils import AnimUtils

        out = cls.driven(armature)
        for name, paths in cls._paths(AnimUtils.get_fcurves([armature])).items():
            out.setdefault(name, set()).update(paths)
        return out

    @classmethod
    def driven(cls, armature: Any) -> Dict[str, Set[str]]:
        """What of :meth:`played` a driver plays."""
        return cls._paths(armature.animation_data.drivers if armature.animation_data is not None else ())

    @staticmethod
    def _paths(curves: Iterable[Any]) -> Dict[str, Set[str]]:
        """``{a bone: the paths from its pose bone}`` of those of *curves* that play one."""
        out: Dict[str, Set[str]] = {}
        for curve in curves:
            hit = re.match(r'pose\.bones\["((?:[^"\\]|\\.)*)"\]\.(\w+)$', curve.data_path)
            if hit:
                out.setdefault(re.sub(r"\\(.)", r"\1", hit[1]), set()).add(hit[2])
        return out

    @classmethod
    def said(cls, held: Any, landed: Optional[Mapping[str, Any]] = None, played: Container[str] = ()) -> Iterator[Tuple[str, Any]]:
        """``(the attribute, its value)`` of each setting of *held* only Blender has that is
        not as Blender makes it, nor as a landing leaves it (:meth:`landed`; *landed*: what
        the caller knows one to leave beside those), a material's shader's too; and of each
        whose path is one *played* (:meth:`played`), whatever it stands at."""
        yield from cls._differs(held, {**cls.landed(held), **(landed or {})}, played)
        if cls._kind(held) == "Material":
            yield from ((name, value) for name, _called, value in cls.of_shader(held))

    @classmethod
    def _differs(cls, held: Any, left: Mapping[str, Any] = MappingProxyType({}), played: Container[str] = ()) -> Iterator[Tuple[str, Any]]:
        """``(the attribute, its value)`` of each setting of *held* that is neither as Blender
        makes it nor as *left* has it, or is *played* (:meth:`said`)."""
        kind = cls._kind(held)
        for name, (path, made) in cls.names(kind, getattr(held, "data", None)).items() if kind else ():
            value = cls.value(held, path)
            if path in played or not cls._same(value, left.get(path, made)):
                yield name, value

    @staticmethod
    def _same(value: Any, made: Any) -> bool:
        if isinstance(value, list):
            return len(value) == len(made) and all(abs(a - b) <= 1e-6 * max(1.0, abs(b)) for a, b in zip(value, made))
        return abs(value - made) <= 1e-6 * max(1.0, abs(made)) if isinstance(value, float) else value == made

    @classmethod
    def land(cls, held: Any, name: str, value: Any) -> bool:
        """Set the setting of *held*, or of what its node stands for beside it
        (:attr:`BESIDE`), that the attribute *name* says; whether there is one, and *value* is
        one it takes."""
        import bpy

        beside = held.bone if isinstance(held, bpy.types.PoseBone) else held.data if getattr(held, "type", "") == "ARMATURE" else None
        for to in (held, beside) if beside is not None else (held,):
            kind = cls._kind(to)
            path, _made = cls.names(kind).get(name, (None, None)) if kind else (None, None)
            if path is None:
                continue
            part, _dot, prop = path.rpartition(".")
            holder = to.path_resolve(part) if part else to
            try:
                setattr(holder, prop, value)
            except (TypeError, ValueError):  # another's attribute of the name
                return False
            return True
        return False


# -----------------------------------------------------------------------------

if __name__ == "__main__":
    pass
