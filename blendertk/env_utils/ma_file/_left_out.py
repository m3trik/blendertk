# !/usr/bin/python
# coding=utf-8
"""What a Blender scene holds that its Maya file has no place for, or holds otherwise: the
census of the way out (``ptk.MaUnread`` is the way in's). Each kind is one row of
:attr:`LeftOut.KINDS`, so nothing is left behind in silence and a kind that crosses one day is
a row taken out.
"""

import math
from typing import Any, Dict, Iterable, Iterator, List, Set, Tuple

import pythontk as ptk

from blendertk.anim_utils._anim_utils import AnimUtils
from blendertk.anim_utils.anim_layers import AnimLayers
from blendertk.core_utils._core_utils import CoreUtils
from blendertk.env_utils.ma_file._colors import Colors
from blendertk.env_utils.ma_file._markers import Markers
from blendertk.env_utils.ma_file._nurbs_surfaces import Surfaces
from blendertk.rig_utils._node_switches import NodeSwitches
from blendertk.rig_utils._own_limits import OwnLimits
from blendertk.rig_utils._rig_root import RigRoot
from blendertk.rig_utils._rig_utils import RigUtils
from blendertk.rig_utils.rig_graph_extract import RigGraphExtractor
from blendertk.node_utils._node_groups import NodeInputs
from blendertk.node_utils.data_nodes import DataNodes
from blendertk.node_utils._node_utils import NodeUtils
from blendertk.env_utils.ma_file._instances import Instances
from blendertk.env_utils.ma_file._said import SceneSaid


class LeftOut:
    """Says what of *objects*, written from *scene*, stays behind. With *whole*, what the
    scene itself holds is counted too; with *plays*, what plays."""

    #: ``(the method that finds them, whether they are the scene's, whether they play, one, many, what)``.
    KINDS: Tuple[Tuple[str, bool, bool, str, str, str], ...] = (
        ("_markers", True, False, "marker lands", "markers land", "as a bookmark, which switches no camera in Maya"),
        ("_poses", True, False, "marker stays", "markers stay", "behind, of an action"),
        ("_scenes", True, False, "scene stays", "scenes stay", "behind"),
        ("_mute_sounds", True, False, "sound stays", "sounds stay", "behind, muted"),
        ("_unit_scale", True, False, "scene goes", "scenes go", "into the file at a Unit Scale of 1, its own in the size of each object"),
        ("_scene_properties", True, False, "property stays", "properties stay", "behind on the scene"),
        ("_empty_collections", True, False, "collection stays", "collections stay", "behind"),
        ("_grouped", False, False, "property stays", "properties stay", "behind: no Maya attribute holds a group"),
        ("_vertex_groups", False, False, "group stays", "groups stay", "behind, of vertices no bone and no modifier reads by it"),
        ("_slots", False, False, "slot stays", "slots stay", "behind, whose material no face wears"),
        ("_faceted", False, False, "surface is", "surfaces are", "smooth in Maya, which draws no NURBS surface by its facets"),
        ("_panoramas", False, False, "camera lands", "cameras land", "with a flat lens"),
        ("_pictures", False, False, "picture stays", "pictures stay", "behind, which a camera shows in its view"),
        ("_deltas", False, False, "object lands", "objects land", "where it stands, its delta rotation and scale in its own channels"),
        ("_hung", False, True, "object lands", "objects land", "with a key a frame wherever that moves: no parent of Maya's holds a node by its points or its path"),
        ("_past_limits", False, False, "channel goes", "channels go", "past its own limits, and a driver here reads it there: Maya holds what a reader is given within them"),
        ("_borrowed", False, False, "object goes", "objects go", "by another rig's hidden helpers: copy a whole rig by Select All, then Alt+D"),
        ("_unplayed", False, False, "constraint crosses", "constraints cross", "switched off, without what it would play"),
        ("_linked_lights", False, False, "light lights", "lights light", "every object: its light linking stays behind"),
        ("_resting", False, True, "armature plays", "armatures play", "in Maya, where it rests here"),
        ("_muted", False, True, "channel lands", "channels land", "without its muted keys"),
        ("_idle", False, True, "channel stays", "channels stay", "behind, whose keys play nothing"),
        ("_sampled", False, True, "channel lands", "channels land", "as a key a frame"),
        ("_rolled", False, True, "path turns", "paths turn", "what is on it about the way it runs by a key a frame, as the curve twists while its points move: no node of Maya's works that out"),
        ("_smoothed", False, True, "channel stands", "channels stand", f"still: a mesh is as smooth as {ptk.MaUnread.HELD_AT}"),
        ("_building", False, False, "object lands", "objects land", "whole, not built up as it plays"),
        ("_physics", False, True, "object lands", "objects land", "as a key a frame, moved by physics here"),
    )
    #: The interpolations a Maya tangent draws as it is, and the modifier that is an infinity there.
    DRAWN, REPEATS = frozenset(("CONSTANT", "LINEAR", "BEZIER")), "CYCLES"

    #: How far past its limit a channel goes and is past it: what single precision leaves is not.
    PAST = 1e-5

    def __init__(self, scene: Any, objects: Iterable[Any], whole: bool = True, plays: bool = True):
        self.scene, self.objects, self.whole, self.plays = scene, list(objects), whole, plays

    def sentences(self) -> List[str]:
        """A sentence for each kind there is any of."""
        out = []
        for name, of_scene, playing, one, many, what in self.KINDS:
            held = dict(getattr(self, name)()) if (self.whole or not of_scene) and (self.plays or not playing) else {}
            if held:
                out.append(ptk.MaUnread.told(held, one, many, what))
        return out

    # ------------------------------------------------------------------ the scene's
    def _markers(self) -> Iterator[Tuple[str, str]]:
        for marker in self.scene.timeline_markers:
            if marker.camera is not None:
                yield marker.name, marker.camera.name

    def _poses(self) -> Iterator[Tuple[str, str]]:
        import bpy

        for action in bpy.data.actions:  # those that wait too, on a track or by a fake user
            for marker in action.pose_markers if action.users else ():
                yield marker.name, action.name

    def _scenes(self) -> Iterator[Tuple[str, str]]:
        import bpy

        written = set(self.objects)
        for scene in bpy.data.scenes:
            if scene != self.scene and set(scene.objects) - written:
                yield scene.name, "of the same file"

    def _mute_sounds(self) -> Iterator[Tuple[str, str]]:
        for strip in getattr(self.scene.sequence_editor, "strips_all", ()):
            if strip.type == "SOUND" and strip.mute:
                yield strip.name, "a sound strip"

    def _unit_scale(self) -> Iterator[Tuple[str, str]]:
        units = self.scene.unit_settings
        if units.system != "NONE" and abs(units.scale_length - 1.0) > 1e-6:
            yield self.scene.name, f"{units.scale_length:g}"

    def _scene_properties(self) -> Iterator[Tuple[str, str]]:
        ours = {Markers.PROP, DataNodes.INTERNAL, ptk.SceneUnit.KEPT, ptk.SceneImage.KEPT, ptk.SceneColors.KEPT, *Colors.layers_held(self.scene)}
        for name, value in self._own(self.scene):
            if name not in ours:
                yield name, type(value).__name__

    def _empty_collections(self) -> Iterator[Tuple[str, str]]:
        from blendertk.env_utils.ma_file.ma_making import MaMaking

        for collection in self.scene.collection.children_recursive:  # a display layer goes home without any too
            if not collection.all_objects and collection.get(NodeUtils.MAYA_NODE_TYPE_PROP) != MaMaking.LAYER:
                yield collection.name, "empty"

    # ------------------------------------------------------------------ an object's
    def _grouped(self) -> Iterator[Tuple[str, str]]:
        for obj in self.objects:
            for name, value in () if NodeSwitches.is_helper(obj) else self._own(obj):  # what a rig's build notes on its own is none of the scene's
                if hasattr(value, "to_dict") and NodeUtils.linked(value) is None:  # one of links crosses as those
                    yield f"{obj.name}.{name}", "a group"

    def _vertex_groups(self) -> Iterator[Tuple[str, str]]:
        held: Dict[Any, List[Any]] = {}  # objects of one mesh have its groups in common
        for obj in self.objects:
            if obj.type == "MESH" and obj.vertex_groups:
                held.setdefault(obj.data, []).append(obj)
        for mesh, objects in held.items():
            read = {key.vertex_group for key in getattr(mesh.shape_keys, "key_blocks", ())}.union(*(self._groups_read(obj) for obj in objects))
            for obj in objects:
                source = Instances.source(obj)  # one that draws another's: what bends it is the other's, and named there
                known = read if source is None else read.union(group.name for group in source.vertex_groups)
                yield from ((f"{obj.name}.{group.name}", "weights") for group in obj.vertex_groups if group.name not in known)

    @staticmethod
    def _groups_read(obj: Any) -> Set[str]:
        """The vertex groups by which something bends *obj*."""
        read: Set[str] = set()
        if obj.parent is not None and obj.parent_type == "ARMATURE":  # its parenting bends it
            read.update(obj.parent.data.bones.keys())
        for modifier in obj.modifiers:
            bones = getattr(getattr(modifier, "object", None), "data", None)
            if modifier.type == "ARMATURE":
                read.update((*(bone.name for bone in getattr(bones, "bones", ())), f"{modifier.name}.{ptk.MaSkin.MIXED}"))
            if modifier.type == "NODES":  # an input of its group
                inputs = NodeInputs(modifier)
                read.update(inputs.attribute(key) for key in inputs)
            read.update(str(getattr(modifier, prop.identifier)) for prop in modifier.bl_rna.properties if prop.type == "STRING" and "vertex_group" in prop.identifier)
        return read

    def _slots(self) -> Iterator[Tuple[str, str]]:
        import numpy as np

        for obj in self.objects:
            if obj.type != "MESH" or len(obj.material_slots) < 2:
                continue  # one slot is what every face wears
            worn = np.zeros(len(obj.data.polygons), "i4")
            obj.data.polygons.foreach_get("material_index", worn)
            worn = set(np.unique(worn).tolist())
            for index, slot in enumerate(obj.material_slots):
                if slot.material is not None and index not in worn:
                    yield f"{obj.name}[{index}]", slot.material.name

    def _faceted(self) -> Iterator[Tuple[str, str]]:
        for obj in self.objects:
            if Surfaces.bare(obj) and not all(patch.use_smooth for patch in obj.data.splines) and Surfaces.patches(obj.data):
                yield obj.name, "Shade Flat"

    def _panoramas(self) -> Iterator[Tuple[str, str]]:
        for obj in self.objects:
            if obj.type == "CAMERA" and obj.data.type not in ("PERSP", "ORTHO"):
                yield obj.name, obj.data.type.lower()

    def _pictures(self) -> Iterator[Tuple[str, str]]:
        """Maya's is an ``imagePlane``, sized in inches of film by rules of its own: none is
        made until both are measured to lie alike."""
        for data in dict.fromkeys(obj.data for obj in self.objects if obj.type == "CAMERA"):
            for index, held in enumerate(data.background_images if data.show_background_images else ()):
                picture = held.image if held.source == "IMAGE" else held.clip
                if picture is not None and held.show_background_image:
                    yield f"{data.name}[{index}]", picture.name

    def _deltas(self) -> Iterator[Tuple[str, str]]:
        """Each whose deltas hold a turn, or a size, that is neither what stands a root of a
        Maya file up nor an orient of Maya's own."""
        from mathutils import Quaternion

        for obj in self.objects:
            turn = obj.delta_rotation_quaternion if obj.rotation_mode == "QUATERNION" else obj.delta_rotation_euler.to_quaternion()
            stood = RigRoot.above(obj) is None and turn.rotation_difference(Quaternion((1.0, 0.0, 0.0), math.pi / 2)).angle < 1e-5
            turned = turn.angle > 1e-6 and not stood and not NodeUtils.oriented(obj)
            sized = any(abs(size - 1.0) > 1e-6 for size in obj.delta_scale)
            if turned or sized:
                yield obj.name, " and ".join(word for word, on in (("a turn", turned), ("a size", sized)) if on)

    def _hung(self) -> Iterator[Tuple[str, str]]:
        """Each that hangs from points of its parent, or runs along the path its parent is."""
        for obj in self.objects:
            above = obj.parent
            if above is not None and obj.parent_type in ("VERTEX", "VERTEX_3"):
                yield obj.name, f"points of {above.name}"
            elif above is not None and obj.parent_type == "OBJECT" and above.type == "CURVE" and above.data.use_path and AnimUtils.get_fcurves(above.data):
                yield obj.name, f"the path of {above.name}"

    def _past_limits(self) -> Iterator[Tuple[str, str]]:
        """Each channel that goes past its own limits, by its keys or as it stands, and that a driver reads there."""
        read = ((name, *one) for name, data in self._played() for fc in data.drivers if not fc.mute for one in RigGraphExtractor.read_past(fc.driver))
        for reader, owner, path, index in read:
            at = index, owner.path_from_id(path)
            curves = (fc for fc in CoreUtils.animating_fcurves(owner.id_data) if (fc.array_index, fc.data_path) == at and not OwnLimits.held_by(fc))
            keys = [key.co[1] for fc in curves for key in fc.keyframe_points]
            least, most = RigUtils.limits_of(owner)[path, index]
            values = keys or [getattr(owner, path)[index]]
            if least is not None and min(values) < least - self.PAST or most is not None and max(values) > most + self.PAST:
                yield f"{owner.name}.{path}[{index}]", f"read by {reader}"

    def _borrowed(self) -> Iterator[Tuple[str, str]]:
        """Each object under one file's root that reads a helper of the rig under another's: one copied without
        what a rig keeps out of sight, which works that rig's own still."""

        def root(obj: Any) -> Any:
            while obj.parent is not None and not RigRoot.is_root(obj):
                obj = obj.parent
            return obj if RigRoot.is_root(obj) else None

        for obj in self.objects:
            own = None if NodeSwitches.is_helper(obj) else root(obj)
            read = (con.target for owner in (obj, *(obj.pose.bones if obj.pose else ())) for con in owner.constraints if getattr(con, "target", None) is not None) if own else ()
            driven = getattr(obj.animation_data, "drivers", ()) if own else ()
            read = [*read, *(target.id for curve in driven for held in curve.driver.variables for target in held.targets if hasattr(target.id, "parent"))]
            others = {root(held) for held in read if NodeSwitches.is_helper(held)} - {own, None}
            for other in others:
                yield obj.name, other.name

    def _unplayed(self) -> Iterator[Tuple[str, List[str]]]:
        """Each constraint that is switched off, whose settings a rig keeps, and what no node holds of
        it: an *Action*'s action, the clip a *Follow Track* reads."""
        for obj in self.objects:
            for owner in (obj, *(obj.pose.bones if obj.pose else ())):
                for con in owner.constraints:
                    held = [getattr(con, prop.identifier) for prop in con.bl_rna.properties if prop.type == "POINTER"] if con.mute else ()
                    held = [data.name for data in held if hasattr(data, "id_type") and data.id_type != "OBJECT"]
                    if held:
                        yield f"{owner.name}.{con.name}", held

    def _linked_lights(self) -> Iterator[Tuple[str, List[str]]]:
        for obj in self.objects:
            held = [c.name for c in (obj.light_linking.receiver_collection, obj.light_linking.blocker_collection) if c is not None]
            if held:
                yield obj.name, held

    # ------------------------------------------------------------------ what plays
    def _played(self) -> Iterator[Tuple[str, Any]]:
        """``(what a person calls it, its animation data)`` of each data-block that plays the objects."""
        seen = set()
        for obj in self.objects:
            materials = [slot.material for slot in obj.material_slots if slot.material is not None]
            blocks = [obj, obj.data, getattr(obj.data, "shape_keys", None), *materials]
            for block in blocks + [getattr(block, "node_tree", None) for block in blocks[1:]]:
                data = getattr(block, "animation_data", None)
                if data is not None and block not in seen:
                    seen.add(block)
                    yield (block if block in materials or block == obj else obj).name, data

    def _curves(self) -> Iterator[Tuple[str, Any]]:
        for name, data in self._played():
            if data.action is not None:
                for curve in AnimUtils._slot_fcurves(data.action, data.action_slot):
                    if curve.keyframe_points or curve.modifiers:
                        yield f"{name}.{curve.data_path}[{curve.array_index}]", curve

    def _resting(self) -> Iterator[Tuple[str, str]]:
        for obj in self.objects:
            if obj.type == "ARMATURE" and obj.data.pose_position == "REST":
                yield obj.name, "Rest Position"

    def _muted(self) -> Iterator[Tuple[str, str]]:
        """Of what an object draws or wears: its own are muted there too (``Parked.muted``), but those
        its layers do not hold as one action does (``AnimLayers.muted``)."""
        for name, data in self._played():
            kept, held = AnimLayers.muted(data.id_data)
            if data.id_data not in self.objects:
                own = AnimUtils._slot_fcurves(data.action, data.action_slot) if data.action is not None else ()
                held = [*kept.values(), *held, *(curve for curve in own if curve.mute and len(curve.keyframe_points))]
            for curve in held:
                yield f"{name}.{curve.data_path}[{curve.array_index}]", f"{len(curve.keyframe_points)} keys"

    def _idle(self) -> Iterator[Tuple[str, str]]:
        """What an object's action keys and nothing plays: a turn by another rotation mode than
        the object or the bone is in, and what it has no more. Left behind, not kept as a clip:
        an action played here would play nothing of them either. A mode that is keyed itself
        plays each in its time. A rig's helper plays the action of the node it stands for, which
        is looked at itself."""
        for obj in self.objects:
            data = None if NodeSwitches.is_helper(obj) else obj.animation_data
            keyed = AnimUtils._slot_fcurves(data.action, data.action_slot) if data is not None and data.action is not None else ()
            paths = dict.fromkeys(curve.data_path for curve in keyed if len(curve.keyframe_points))
            for path in paths:
                root, dot, setting = path.rpartition(".")
                turned = f"{root}{dot}rotation_mode"
                try:
                    obj.path_resolve(path)
                    mode = obj.path_resolve(turned) if setting.startswith("rotation_") and setting in SceneSaid.KEYED_PATHS and turned not in paths else None
                except ValueError:
                    yield f"{obj.name}.{path}", "it has none"
                    continue
                if mode is not None and setting != NodeUtils.TURNED_BY.get(mode, "rotation_euler"):
                    yield f"{obj.name}.{path}", f"it turns by {mode}"

    def _sampled(self) -> Iterator[Tuple[str, Tuple[str, ...]]]:
        held = RigGraphExtractor.held_ways(self.objects)
        for name, curve in self._curves():
            if curve.mute:
                continue
            playing = [mod for mod in curve.modifiers if not mod.mute][: -1 if curve in held or OwnLimits.held_by(curve) else None]
            by = {mod.type.replace("FNGENERATOR", "BUILT-IN FUNCTION") for mod in playing if (mod.type != self.REPEATS or mod.cycles_before or mod.cycles_after or mod.use_restricted_range)}
            by |= {key.interpolation for key in list(curve.keyframe_points)[:-1]} - self.DRAWN
            if by:
                yield name, tuple(sorted(word.replace("_", " ").lower() for word in by))

    def _physics(self) -> Iterator[Tuple[str, str]]:
        for obj in self.objects:
            if obj.rigid_body is not None and obj.rigid_body.type == "ACTIVE" and self.scene.rigidbody_world is not None:
                yield obj.name, "rigid body"

    def _rolled(self) -> Iterator[Tuple[str, str]]:
        rolled = RigGraphExtractor.rolled(self.objects)
        for con in rolled if rolled and CoreUtils.scene_reads_time() else ():
            data = con.target.data
            yield con.id_data.name, "Tilt" if data.twist_mode == "Z_UP" else data.twist_mode.title()

    def _smoothed(self) -> Iterator[Tuple[str, str]]:
        for obj in self.objects:
            worn = {modifier.path_from_id(): modifier.name for modifier in obj.modifiers if modifier.type == "SUBSURF"}
            for curve in AnimUtils.get_fcurves([obj]) if worn else ():
                name = worn.get(curve.data_path.rpartition(".")[0])
                if name is not None:
                    yield f"{obj.name}.{name}.{curve.data_path.rpartition('.')[2]}", "keyed"

    def _building(self) -> Iterator[Tuple[str, str]]:
        for obj in self.objects:
            for modifier in obj.modifiers:
                if modifier.type == "BUILD" and modifier.show_render:
                    yield obj.name, modifier.name

    @staticmethod
    def _own(data: Any) -> Iterator[Tuple[str, Any]]:
        """The custom properties a person gave *data*: an add-on's own left out, and the marks of
        the transfer's (``NodeUtils.TRANSFER_PROPS``)."""
        for name in data.keys():
            if not name.startswith("_") and name not in data.bl_rna.properties and name not in NodeUtils.TRANSFER_PROPS:
                yield name, data[name]
