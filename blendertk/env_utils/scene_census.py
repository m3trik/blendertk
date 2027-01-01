# !/usr/bin/python
# coding=utf-8
"""What Blender's open scene holds, counted with Blender's own data into the one census
shape both hosts share (``ptk.SceneCensus``), so a trip to Maya and back is held to the
scene that left."""

from __future__ import annotations

import re
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set

try:
    import bpy
except ImportError:
    pass

import pythontk as ptk

from blendertk.core_utils._core_utils import CoreUtils
from blendertk.node_utils._node_utils import NodeUtils


class _BlenderCensusHost:
    """Counts the open scene (``ptk.CensusHost``): each object under its path of object
    names with what it draws, each bone under its armature's path and the bones above it,
    each constraint and modifier under its owner, each collection, material and the World by
    name. A setting is counted by asking Blender what a thing declares, never by a list."""

    #: An object's own values, read where it has each.
    CHANNELS = (
        "location", "rotation_mode", "rotation_euler", "rotation_quaternion", "rotation_axis_angle", "scale",
        "delta_location", "delta_rotation_euler", "delta_rotation_quaternion", "delta_scale", "parent_type",
        "hide_viewport", "hide_render",
    )  # fmt: skip
    #: A pose bone's own values.
    BONE_CHANNELS = ("location", "rotation_mode", "rotation_euler", "rotation_quaternion", "rotation_axis_angle", "scale")
    #: A custom property Blender keeps of its own, never one a person gave.
    OWN_PROPS = frozenset(("_RNA_UI", "cycles", "cycles_visibility"))
    #: What Blender keeps of a thing for its editors, or counts elsewhere: no setting of it.
    UNSET = frozenset((
        "name", "name_full", "type", "tag", "is_runtime_data", "use_fake_user", "use_extra_user", "show_expanded", "is_active", "active",
        "show_in_editmode", "show_on_cage", "use_pin_to_last", "select", "active_material_index", "active_shape_key_index", "location",
        "location_absolute", "width", "height", "color", "use_custom_color", "mute", "hide", "show_options", "show_preview", "show_texture",
        "bl_label", "bl_description", "bl_idname", "bl_icon", "label", "parent_index", "eval_time", "matrix_basis", "matrix_local", "texspace_location", "texspace_size",
    ))  # fmt: skip
    _BONE_PATH = re.compile(r'^pose\.bones\["((?:[^"\\]|\\.)*)"\]\.(.*)$')

    @classmethod
    def _value(cls, value: Any) -> Any:
        if isinstance(value, bool):
            return int(value)
        if isinstance(value, float):
            return round(value, 6)
        if isinstance(value, (int, str)):
            return value
        try:
            return [cls._value(v) for v in value]
        except TypeError:
            return str(value)

    @classmethod
    def _channels(cls, owner: Any, names: Sequence[str]) -> Dict[str, Any]:
        return {name: cls._value(getattr(owner, name)) for name in names if hasattr(owner, name)}

    def _set(self, held: Any, named: str = "", but: Sequence[str] = ()) -> Dict[str, Any]:
        """``{named + property: value}`` of each number, choice and text of *held* a person
        may set that holds other than Blender makes it with; another thing by its name."""
        out: Dict[str, Any] = {}
        for prop in held.bl_rna.properties:
            word = prop.identifier
            if prop.is_readonly or word in self.UNSET or word in but or word.startswith("bl_"):
                continue
            if prop.type in ("COLLECTION", "POINTER"):
                to = getattr(held, word, None) if prop.type == "POINTER" else None
                if isinstance(to, bpy.types.ID):
                    out[named + word] = to.name
                continue
            try:
                value = self._value(getattr(held, word))
            except (AttributeError, TypeError, ValueError, UnicodeDecodeError):
                continue
            made = self._value(prop.default_array if getattr(prop, "is_array", False) else prop.default if not getattr(prop, "is_enum_flag", False) else ())
            if not ptk.SceneCensus.same(value, made):
                out[named + word] = value
        return out

    def _drawn(self, obj: Any) -> Dict[str, Any]:
        """What *obj*'s data holds: its settings, and of a mesh its counts, how far it
        reaches, and the names of its UVs, colors and shape keys."""
        data = obj.data
        if data is None or not isinstance(data, bpy.types.ID):
            return {}
        out = self._set(data, "data.")
        if obj.type == "MESH":
            out.update({f"data.{word}": len(getattr(data, word)) for word in ("vertices", "edges", "polygons", "loops")})
            out["data.reach"] = self._value([v for corner in (obj.bound_box[0], obj.bound_box[6]) for v in corner])
            out["data.uv_layers"] = ",".join(layer.name for layer in data.uv_layers)
            out["data.color_attributes"] = ",".join(sorted(held.name for held in data.color_attributes))
        keys = getattr(data, "shape_keys", None)
        if keys is not None:
            out["data.shape_keys"] = ",".join(block.name for block in keys.key_blocks)
        if obj.type in ("CURVE", "SURFACE", "FONT"):
            out["data.splines"] = ",".join(f"{line.type}:{len(line.bezier_points) or len(line.points)}{'c' if line.use_cyclic_u else ''}" for line in data.splines)
        if obj.type == "CURVES":
            out["data.strands"] = [len(data.curves), len(data.points)]
        if obj.vertex_groups:
            out["data.groups"] = ",".join(sorted(group.name for group in obj.vertex_groups))
        return out

    def _tree(self, tree: Any) -> Dict[str, Any]:
        """What the node tree *tree* computes: how many of each node, and the value of each
        input no wire feeds that is other than the node is made with."""
        out: Dict[str, Any] = {}
        for node in tree.nodes if tree is not None else ():
            word = node.bl_idname
            if word in ("NodeFrame", "NodeReroute"):
                continue
            out[f"{word}"] = out.get(word, 0) + 1
            image = getattr(node, "image", None)
            if image is not None:
                out[f"{word}.image"] = ",".join(sorted(filter(None, (out.get(f"{word}.image", ""), image.name))))
            for socket in node.inputs:
                if socket.is_linked or not socket.enabled or not hasattr(socket, "default_value"):
                    continue
                value = self._value(socket.default_value)
                made = socket.bl_rna.properties["default_value"]
                if not ptk.SceneCensus.same(value, self._value(made.default_array if getattr(made, "is_array", False) else getattr(made, "default", None))):
                    out[f"{word}.{socket.name}"] = value
        return out

    @staticmethod
    def _bone_path(armature_path: str, bone: Any) -> str:
        names = []
        while bone is not None:
            names.append(bone.name)
            bone = bone.parent
        return "|".join([armature_path, *reversed(names)])

    def _object_path(self, obj: Any) -> str:
        if obj.parent is None:
            return obj.name
        above = self._object_path(obj.parent)
        if obj.parent_type == "BONE" and obj.parent.type == "ARMATURE" and obj.parent_bone in obj.parent.data.bones:
            above = self._bone_path(above, obj.parent.data.bones[obj.parent_bone])
        return f"{above}|{obj.name}"

    def _props(self, owner: Any) -> List[str]:
        """Its custom properties, but those Blender keeps and the marks a landing writes anew each time (``NodeUtils.TRANSFER_PROPS``)."""
        return sorted(k for k in owner.keys() if k not in self.OWN_PROPS and k not in NodeUtils.TRANSFER_PROPS)

    def _in_scope(self, scope: Optional[Sequence[Any]]) -> Optional[Set[Any]]:
        if scope is None:
            return None
        roots = [bpy.data.objects.get(o) if isinstance(o, str) else o for o in scope]
        held: Set[Any] = set()
        for root in (r for r in roots if r is not None):
            held.add(root)
            held.update(root.children_recursive)
        return held

    @CoreUtils.preserved_unkeyed()
    @CoreUtils.preserved_frame()
    def count(self, scope: Optional[Sequence[Any]] = None) -> Mapping[str, Any]:
        """The open scene's census (``ptk.SceneCensus.to_dict``'s shape). The scene is as it was after."""
        from blendertk.rig_utils._rig_utils import RigUtils

        scene = bpy.context.scene
        CoreUtils.frame_player(scene)(scene.frame_current)  # each value as the scene plays it now, as Maya reads one
        held = self._in_scope(scope)
        objects = [o for o in bpy.context.scene.objects if held is None or o in held]
        nodes: Dict[str, Dict[str, Any]] = {}
        paths = {o: self._object_path(o) for o in objects}
        bone_paths: Dict[Any, Dict[str, str]] = {}
        for obj in objects:
            path = paths[obj]
            parent = path.rpartition("|")[0]
            channels = self._channels(obj, self.CHANNELS)
            channels["hide"] = int(obj.hide_get(view_layer=CoreUtils.active_view_layer()))  # the switch a person hides it by
            channels.update(self._set(obj, but=(*self.CHANNELS, "parent", "parent_bone", "data")))
            channels.update(self._drawn(obj))
            attributes = [*self._props(obj), *(f"data.{name}" for name in self._props(obj.data) if obj.data)] if obj.data else self._props(obj)
            worn = [slot.material.name if slot.material else "" for slot in obj.material_slots]
            nodes[path] = {"type": obj.type, "parent": parent, "attributes": attributes, "channels": channels, "links": [f"material{i}>{name}" for i, name in enumerate(worn) if name]}
            for modifier in obj.modifiers:
                nodes[f"{path}|{modifier.name}"] = {"type": f"modifier:{modifier.type}", "parent": path, "channels": self._set(modifier)}
            if obj.type == "ARMATURE":
                bone_paths[obj] = {}
                for bone in obj.data.bones:
                    bone_path = self._bone_path(path, bone)
                    bone_paths[obj][bone.name] = bone_path
                    pose = obj.pose.bones.get(bone.name)
                    channels = {**self._channels(pose, self.BONE_CHANNELS), **self._set(pose, but=self.BONE_CHANNELS)} if pose else {}
                    channels.update(self._set(bone, "bone."))
                    block, slot = RigUtils.bone_hide_slot(obj, bone.name)
                    channels.update(
                        head=self._value(bone.head_local), tail=self._value(bone.tail_local), use_deform=int(bone.use_deform),
                        head_radius=self._value(bone.head_radius), tail_radius=self._value(bone.tail_radius),
                        hide=int(bool(block.path_resolve(slot))),
                    )
                    nodes[bone_path] = {
                        "type": "BONE",
                        "parent": bone_path.rpartition("|")[0],
                        "attributes": sorted(set(self._props(bone)) | set(self._props(pose) if pose else ())),
                        "channels": channels,
                    }
            owners = [(path, obj)] + [(bone_paths[obj][p.name], p) for p in (obj.pose.bones if obj.type == "ARMATURE" else ())]
            for owner_path, owner in owners:
                for con in owner.constraints:
                    links = []
                    for target in getattr(con, "targets", None) or [con]:
                        whom = getattr(target, "target", None)
                        if whom is not None:
                            to = paths.get(whom, whom.name)
                            sub = getattr(target, "subtarget", "")
                            if sub and whom in bone_paths and sub in bone_paths[whom]:
                                to = bone_paths[whom][sub]
                            links.append(f"target>{to}")
                    for name in ("pole_target",):
                        whom = getattr(con, name, None)
                        if whom is not None:
                            links.append(f"{name}>{paths.get(whom, whom.name)}")
                    words = [p.identifier for p in con.bl_rna.properties if not p.is_readonly and p.type in ("FLOAT", "INT", "BOOLEAN", "ENUM")]
                    nodes[f"{owner_path}|{con.name}"] = {
                        "type": f"constraint:{con.type}",
                        "parent": owner_path,
                        "links": links,
                        "channels": self._channels(con, words),
                    }
            self._keys(obj, path, bone_paths.get(obj, {}), nodes)
        for material in bpy.data.materials:
            if held is None or any(material.name in (s.material.name for s in o.material_slots if s.material) for o in objects):
                channels = {**self._set(material), **self._tree(material.node_tree)}
                nodes.setdefault(f"material {material.name}", {"type": "MATERIAL", "parent": "", "attributes": self._props(material), "channels": channels})
        self._groupings(scene, objects, paths, nodes)
        if held is None and scene.world is not None:
            world = scene.world
            nodes[f"world {world.name}"] = {"type": "WORLD", "parent": "", "attributes": self._props(world), "channels": {**self._set(world), **self._tree(world.node_tree)}}
        return {"version": ptk.SceneCensus.VERSION, "app": "blender", "nodes": nodes, "counted": {}, "shots": self._shots(objects)}

    def _groupings(self, scene: Any, objects: Sequence[Any], paths: Mapping[Any, str], nodes: Dict[str, Dict[str, Any]]) -> None:
        """Each collection that holds one of *objects*, under the one it is in, its members
        and its switches. One a landing made (``RigRoot.HOME``) is no part of the scene: what is
        in it counts as in the one it is in."""
        from blendertk.rig_utils._rig_root import RigRoot

        wanted = set(objects)

        def walk(layer: Any, above: str) -> None:
            for child in layer.children:
                held = child.collection
                if wanted.isdisjoint(held.all_objects) and held.all_objects:
                    continue
                if held.get(RigRoot.HOME):
                    walk(child, above)
                    continue
                path = f"{above}|{held.name}" if above else f"collection {held.name}"
                channels = {**self._set(held), "exclude": int(child.exclude), "hide": int(child.hide_viewport)}
                nodes[path] = {
                    "type": "COLLECTION",
                    "parent": above,
                    "attributes": self._props(held),
                    "channels": channels,
                    "links": [f"holds>{paths[obj]}" for obj in held.objects if obj in wanted],
                }
                walk(child, path)

        walk(CoreUtils.active_view_layer().layer_collection, "")

    def _keys(self, obj: Any, path: str, bones: Mapping[str, str], nodes: Dict[str, Dict[str, Any]]) -> None:
        """Each keyed and each driven channel of *obj*, on the node it is of."""
        data = obj.animation_data
        if data is None:
            return
        from blendertk.anim_utils._anim_utils import AnimUtils

        rows = [("keyed", c) for c in AnimUtils.get_fcurves([obj])] + [("driven", c) for c in data.drivers]
        for field, curve in rows:
            owner, channel = path, curve.data_path
            match = self._BONE_PATH.match(channel)
            if match and match.group(1) in bones:
                owner, channel = bones[match.group(1)], match.group(2)
            entry = nodes.setdefault(owner, {"type": "", "parent": ""})
            entry.setdefault(field, [])
            name = f"{channel}[{curve.array_index}]"
            if name not in entry[field]:
                entry[field].append(name)

    @staticmethod
    def _shots(objects: Sequence[Any]) -> Dict[str, str]:
        from blendertk.anim_utils.shots._shots import ShotStore

        held = {o.name for o in objects}
        out = {}
        for shot in ShotStore.active().sorted_shots():
            members = sorted(o for o in shot.objects if o in held)
            if members or not shot.objects:
                out[shot.name] = f"{shot.start:g}-{shot.end:g} {','.join(members)}"
        return out


class SceneCensus(ptk.SceneCensus):
    """``ptk.SceneCensus`` counted in Blender: :meth:`of_scene` counts the open scene."""

    HOST = _BlenderCensusHost()
    #: Blender's turn channels (radians), each with the channel naming its order.
    TURNS = {"rotation_euler": "rotation_mode", "delta_rotation_euler": "rotation_mode"}
    DEGREES = False
