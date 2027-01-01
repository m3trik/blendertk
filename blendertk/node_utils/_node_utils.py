# !/usr/bin/python
# coding=utf-8
"""Node / datablock utilities — instancing via shared object data.

Maya "instances" = multiple transforms sharing one shape node. Blender's analog is a
**linked duplicate**: multiple objects pointing at the same ``obj.data`` datablock. So this
mirrors mayatk's ``node_utils`` instance helpers (``btk.replace_with_instances`` ↔
``mtk.replace_with_instances``, ``get_instances``, ``uninstance``) onto ``obj.data`` sharing.

These operate on ``bpy.data`` object/datablock references (no VIEW_3D context) → **headless-testable**.
``import bpy`` is deferred into the call bodies (no import side effects).
"""

import contextlib
import functools
import math
import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

import pythontk as ptk

from blendertk.core_utils._core_utils import CoreUtils


@dataclass
class _PreservedInstances:
    """Handle yielded by :meth:`NodeUtils._preserved_instances`.

    ``objects`` is the operable set — one master per linked-data group plus
    every non-instanced input.  ``map`` resolves each input member to the
    object that carries it through the block (its group's master, or
    itself).  ``skipped``/``restored``/``errors`` report what the context
    manager did; the last two are populated on exit.
    """

    objects: list = field(default_factory=list)
    map: dict = field(default_factory=dict)
    #: master -> all group members (master first).
    groups: dict = field(default_factory=dict)
    #: targeted member -> reason it could not be preserved.
    skipped: dict = field(default_factory=dict)
    restored: list = field(default_factory=list)
    errors: list = field(default_factory=list)


class _NodeUtilsInternal(object):
    """Internal helpers for NodeUtils."""

    @staticmethod
    def _object_users(data):
        """Count scene **objects** referencing ``data``. ``data.users`` also counts fake users and
        references from other datablocks, which would false-positive instance detection."""
        import bpy

        return sum(1 for o in bpy.data.objects if o.data is data)

    @staticmethod
    def _transforms_driven(obj) -> bool:
        """True when something re-writes *obj*'s transform after we would set
        it: transform drivers / fcurves (the delta channels included) in its
        action or an unmuted NLA strip, or an unmuted constraint. Compact
        yes/no twin of ``transform_diag._driving_connections`` (which returns
        per-connection tags for its diagnosis dict)."""
        paths = (
            "location",
            "rotation_euler",
            "rotation_quaternion",
            "rotation_axis_angle",
            "scale",
            "delta_location",
            "delta_rotation_euler",
            "delta_rotation_quaternion",
            "delta_scale",
        )
        anim = getattr(obj, "animation_data", None)
        if anim:
            if any(d.data_path in paths for d in (anim.drivers or [])):
                return True
            from blendertk.anim_utils._anim_utils import AnimUtils

            if anim.action and any(
                f.data_path in paths for f in AnimUtils.get_fcurves(obj)
            ):
                return True
            # A strip plays its action with no active one assigned.
            if any(f.data_path in paths for _strip, f in CoreUtils._nla_fcurves(obj)):
                return True
        return any(not c.mute for c in getattr(obj, "constraints", []))

    @staticmethod
    def _parent_space(obj):
        """The space *obj*'s own transform (``matrix_basis``) is in: what its parent and its
        parent inverse place, each read from the authored matrices (an object made in the
        same call has no evaluated one yet)."""
        from mathutils import Matrix

        from blendertk.xform_utils.matrices import Matrices

        if obj.parent is None:
            return Matrix.Identity(4)
        if obj.parent_type != "OBJECT":  # a bone's or a vertex's is an evaluated one
            return obj.matrix_world @ obj.matrix_basis.inverted_safe()
        return Matrices.authored_world(obj.parent) @ obj.matrix_parent_inverse

    @staticmethod
    def _hang_under(obj, parent) -> bool:
        """Parent *obj* under *parent*, its world placement and its own transform, which keys
        may move, kept: the parent inverse takes up the difference between its old parent
        space and the new one.

        That is told from the nearest space both are in, for what is above it is the same
        for both, and may be one no inverse undoes (scaled to nothing).

        Returns:
            Whether *obj* keeps its placement: not under a *parent* that has itself no size
            along an axis, where nothing does.
        """
        from mathutils import Matrix

        from blendertk.xform_utils.matrices import Matrices

        one = Matrix.Identity(4)
        placed = dict(NodeUtils._spaces_of(obj, one))
        for space, ours in ((parent, one), *NodeUtils._spaces_of(parent, parent.matrix_basis)):
            if space in placed:
                theirs = placed[space]
                break
        else:  # each on a bone or a vertex of its own, whose place is an evaluated one
            ours, theirs = Matrices.authored_world(parent), NodeUtils._parent_space(obj)
        obj.parent = parent  # which clears the inverse
        obj.parent_type, obj.parent_bone = "OBJECT", ""
        if ours == theirs:
            return True
        obj.matrix_parent_inverse = ours.inverted_safe() @ theirs
        return bool(ours.determinant())

    @staticmethod
    def _spaces_of(obj, own) -> Iterable[Tuple[Any, Any]]:
        """``(space, matrix)``, nearest first: *own*, a matrix *obj* applies under its parent,
        in each space it is in. That is each object above, then the world (``None``), or the
        bone or the vertices one of them follows (its link): what is above those is evaluated."""
        while obj.parent is not None:
            own = obj.matrix_parent_inverse @ own
            if obj.parent_type != "OBJECT":
                yield (obj.parent, obj.parent_type, obj.parent_bone, *obj.parent_vertices), own
                return
            obj = obj.parent
            yield obj, own
            own = obj.matrix_basis @ own
        yield None, own

    @staticmethod
    def _is_maya_node_type(objects, node_type, filter):
        """Body of :meth:`NodeUtils.is_locator` / :meth:`NodeUtils.is_group`."""
        import bpy

        objs = [
            bpy.data.objects.get(o) if isinstance(o, str) else o
            for o in ptk.make_iterable(objects)
        ]
        objs = [o for o in objs if o is not None]
        result = [NodeUtils.get_maya_node_type(o) == node_type for o in objs]
        if filter:
            return [o for o, hit in zip(objs, result) if hit]
        return ptk.format_return(result, objects)

    @staticmethod
    def _local_bbox_size(obj):
        """Extents of ``obj`` in its OWN local frame — the frame its scale channels act in, hence
        independent of the object's rotation, unlike a world bounding box. Mirror of mayatk's
        ``NodeUtils._local_bbox_size``, which has to reach for the shape's object-space box;
        here ``XformUtils.get_bounding_box(world_space=False)`` already pools ``bound_box``
        (object space, no ``matrix_world``)."""
        import blendertk as btk

        return btk.get_bounding_box(obj, "size", world_space=False)


class NodeUtils(_NodeUtilsInternal):
    """Namespace mirror of mayatk's ``NodeUtils`` (instance helpers also exposed module-level)."""

    #: The custom property naming the Maya node an Empty stands for: ``"locator"`` or
    #: ``"group"``. Maya tells the two apart by a locator SHAPE; Blender has only the
    #: Empty, so the type travels as this stamp -- the Maya pull writes it on every Empty
    #: it brings in, the locator rig on the Empties it builds, and the Maya send restores
    #: each stamped Empty as that node type. The hand-off's name for it, an ``empties``
    #: entry's field as well (``ptk.HandoffManifest.NODE_TYPE_KEY``): restated, since
    #: reading that here imported the manifest with every NodeUtils import, and held
    #: to it by ``tests/test_restated_names.py``. One other object holds it: the armature
    #: a ``.ma``'s root joints hang under, or one that a mesh, a camera, a light or a curve
    #: over joints holds, stands for Maya's world (:attr:`MAYA_WORLD`): for no node; and one a
    #: group is for its size alone (``MaMaking._skews``) says it is a transform. And an object of
    #: any kind that is one more shape of the node it hangs under says that (``ptk.MaManyShapes.KIND``).
    MAYA_NODE_TYPE_PROP = "maya_node_type"
    #: What an armature that is no node of Maya's stands for there (:meth:`is_world`).
    MAYA_WORLD = "world"
    #: The object types whose origin may stand at the point their node turns about (its
    #: pivot): what each draws is points, bones, or nothing. A landing moves those points so
    #: the origin is there, the rest in the delta location; a writer states that as the pivot.
    CENTERED_TYPES = ("EMPTY", "MESH", "CURVE", "CURVES", "ARMATURE")
    #: The custom properties saying which of its joint's axes a bone's Y and its X are, in
    #: the FBX exporter's two words for it (``"X"`` ... ``"-Z"``). A bone runs along its own
    #: Y and a joint's axes are free, so one pointed at its children says them where they
    #: are not :attr:`JOINT_AXES`; a rigger sets them to choose a joint's axes. Every
    #: reader goes through :meth:`joint_turn`.
    PRIMARY_BONE_AXIS_PROP = "primary_bone_axis"
    #: The whole turn a bone stands at its joint's place times, as a quaternion, where the
    #: quarter turn its two words name is only the nearest: a solve wants a bone to run to
    #: the next joint, whichever way its own joint's axes lie.
    JOINT_AXES_PROP = "joint_axes_turn"
    SECONDARY_BONE_AXIS_PROP = "secondary_bone_axis"
    #: The size a bone's node had when its skin was bound, along the node's axes, where it had
    #: one: a rest holds none, so what the bone poses counts from there. Below zero along each
    #: axis the node's own size mirrored: a rest is never mirrored, and what hangs under such a
    #: bone is, which it is read from (:meth:`bound_size`), never told.
    BOUND_SIZE_PROP = "bound_size"
    #: The two where a bone says neither, Maya's own: :attr:`JOINT_TURN`.
    JOINT_AXES = ("X", "Y")
    #: The path of an object or a bone that each of these rotation modes turns it by; any other
    #: mode, an order, turns it by ``rotation_euler``.
    TURNED_BY = {"QUATERNION": "rotation_quaternion", "AXIS_ANGLE": "rotation_axis_angle"}
    #: The name a file has something by that Blender named otherwise (a name another of its
    #: kind held, or one longer than Blender keeps): the one it returns under while Blender's
    #: is still its form of it (:meth:`keep_name`, :meth:`names_home`;
    #: ``ptk.MaNodes.GIVEN_NAME`` is the mirror).
    MAYA_NAME_PROP = "maya_name"
    #: What a person called the node Maya ends an IK at (its effector), on the pose bone
    #: that holds the IK: Blender's ends at the bone itself, so it has no such node.
    MAYA_EFFECTOR_PROP = "maya_effector"
    #: What a person called the pole vector constraint of an IK, on the same pose bone: Blender's
    #: IK reaches for its pole itself.
    MAYA_POLE_PROP = "maya_pole"
    #: The two, by the words of an IK's record (``RigGraph``).
    IK_NAMES = {"effector": MAYA_EFFECTOR_PROP, "pole_name": MAYA_POLE_PROP}
    #: What a person called the shape of a light or a locator, on the object or the bone that
    #: stands for its node, where that is not Maya's own (``ptk.MaText.shape_of``).
    MAYA_SHAPE_PROP = "maya_shape"
    #: Maya's Root on curve, off, on the pose bone that holds a Spline IK: its chain strides
    #: toward its curve, where Blender's *Chain Offset* takes the curve along to it.
    MAYA_ROOT_PROP = "maya_root_off_curve"
    #: Which of a node's properties Maya keeps no keys on, each by its name: ``"shown"`` in
    #: its channel box, or ``"hidden"`` (``ptk.MaText.KEYING``); Blender keys any property.
    MAYA_KEYING_PROP = "maya_keying"
    #: Which of a node's properties Maya keeps locked, each by its name: Blender locks none.
    MAYA_LOCKED_PROP = "maya_locked"
    #: On a collection of an armature's bones: the display layer, a collection here, that draws the
    #: joints they are. Blender's own collections hold objects alone.
    MAYA_LAYER_PROP = "maya_layer"
    #: What an artist has Maya call a node's attribute (its *Nice Name*), by the name of the property
    #: it is: Blender lists a property by its name alone.
    MAYA_NICE_NAMES_PROP = "maya_nice_names"
    #: The ends Maya stops a person at (``min``, ``max``) of each of a node's properties that is played
    #: past them, by its name: Blender holds whatever plays a property at its hard ends, so those stay open
    #: and its soft ones stop a drag there (``Properties.give``).
    MAYA_ENDS_PROP = "maya_ends"
    #: What a node that takes nothing of its parent (Maya's ``inheritsTransform`` off) hangs
    #: under there: Blender has no such switch, so it stands at the root with its parent
    #: here (an object), read while it stands at the root; under a joint, the bone too
    #: (:attr:`MAYA_PARENT_BONE_PROP`). A skinned mesh hung on its armature here, as Blender's
    #: modifier needs, where it hangs elsewhere in Maya names that too, Maya's root as
    #: :attr:`MAYA_ROOT`.
    MAYA_PARENT_PROP = "maya_parent"
    #: The mark of the empty a landed rig hangs from, which stands for its file's world (``RigRoot``).
    RIG_ROOT_PROP = "rig_root"
    #: The mark of a collection a landing made, and which (``RigRoot.home``).
    RIG_HOME_PROP = "rig_home"
    MAYA_ROOT = ""
    MAYA_PARENT_BONE_PROP = "maya_parent_bone"
    #: Whether a skinned mesh took what it hangs under in Maya (its own ``inheritsTransform``),
    #: as its author had it there, where one made here would be written otherwise: that one
    #: takes nothing of what its armature hangs under too, by its group where it has one
    #: (``ScenePlaces._seat``).
    MAYA_INHERITS_PROP = "maya_inherits"
    #: Where an object's origin stands in the points it draws as Maya has them, beside its own
    #: four pivots (``ptk.MaNodes.APART``) where those would have it elsewhere: points several
    #: objects share have one origin, the pivot of the first
    #: (``NodeLanding.drawn_from``, ``ScenePlaces._pivot_of``).
    MAYA_ORIGIN_PROP = "maya_origin"
    #: The blend shapes a block of shape keys was, where it was several, or its targets were sorted into
    #: groups (``groups``: ``ptk.MaBlendShape.groups``), or one was switched off for good, a
    #: dictionary each: its ``name``, its ``targets`` (the names of its keys) and, of one that was off,
    #: the node ``state`` that says so and which it had ``hidden`` by themselves; each key of it is muted
    #: here, which tells no such two apart (``ShapeWeights.sets``).
    MAYA_BLENDS_PROP = "maya_blend_shapes"
    #: The color a landing gave an object, a bone or a material, where it gave one: its ``color``, and of a
    #: control's what it has it ``by`` where that is over it, a group or a display layer. So one a person
    #: sets here is told from one nobody touched, which is the other app's to say (``ControlColors.landed``,
    #: ``MatManifest.unset``).
    MAYA_COLOR_PROP = "maya_color"
    #: How much of a material's base color shows (a Lambert's diffuse), which the Principled
    #: BSDF has no input for: it is in the color there, and told apart from it by this
    #: (``MatManifest.weigh``).
    BASE_WEIGHT_PROP = "base_weight"
    #: The composition of Maya's Time Editor whose clips the NLA tracks here are, where they would
    #: be read as layers else, or where Maya would call it otherwise.
    COMPOSITION_PROP = "maya_composition"

    #: The mark (``obj["rig_graph"]``) of an empty that turns for the object it hangs on, whose
    #: children hang on it: a node of a loop of aims, which a rig's build parts so.
    TURNER = "turner"

    @classmethod
    def turners(cls) -> Dict[Any, Any]:
        """``{object: the empty that turns for it}`` (:attr:`TURNER`), of the whole file."""
        import bpy

        return {obj.parent: obj for obj in bpy.data.objects if obj.get("rig_graph") == cls.TURNER and obj.parent is not None}

    @classmethod
    def with_turners(cls, objects: Iterable[Any]) -> List[Any]:
        """*objects*, and the empty that turns for each (:meth:`turners`): what goes with them
        where they are taken by themselves, their children hanging on it."""
        objects, turners = list(objects), cls.turners()
        return [*objects, *(turners[obj] for obj in objects if obj in turners and turners[obj] not in objects)]

    @classmethod
    def turned_for(cls, obj: Any) -> Any:
        """The object *obj* turns for (:attr:`TURNER`); *obj* itself, any other."""
        return obj.parent if obj is not None and obj.get("rig_graph") == cls.TURNER and obj.parent is not None else obj

    @classmethod
    def is_world(cls, obj: Any) -> bool:
        """Whether *obj* is an armature that stands for no node of Maya's (:attr:`MAYA_WORLD`): its
        bones hang under what it does, Maya's world where that is nothing."""
        return obj.type == "ARMATURE" and obj.get(cls.MAYA_NODE_TYPE_PROP) == cls.MAYA_WORLD

    @classmethod
    def held_by(cls, obj: Any) -> Optional[Any]:
        """The object *obj* hangs on: its parent, or the one that parent turns for
        (:meth:`turned_for`); ``None`` at the root."""
        return cls.turned_for(obj.parent)

    @classmethod
    def hung_on(cls, obj: Any) -> Tuple[Optional[Any], str]:
        """``(what *obj* hangs on, its bone or "")`` as the scene's other app holds it: its
        parent (:meth:`held_by`), or, where it stands at the root taking nothing of a node, that node
        (:attr:`MAYA_PARENT_PROP`, :attr:`MAYA_PARENT_BONE_PROP`)."""
        if obj.parent is not None:
            return cls.held_by(obj), obj.parent_bone if obj.parent_type == "BONE" else ""
        return cls.maya_parent(obj)

    @classmethod
    def maya_parent(cls, held: Any) -> Tuple[Optional[Any], str]:
        """``(the object *held* names as what it hangs under in Maya, its bone or "")``
        (:attr:`MAYA_PARENT_PROP`, :attr:`MAYA_PARENT_BONE_PROP`): an object that takes nothing
        of it here, or a World of one color; ``(None, "")`` where it names none, or Maya's root
        (:attr:`MAYA_ROOT`)."""
        above, word = held.get(cls.MAYA_PARENT_PROP), str(held.get(cls.MAYA_PARENT_BONE_PROP) or "")
        if above is None or above == cls.MAYA_ROOT:
            return None, ""
        bone = cls.bone_called(above, word) if word else None
        return above, bone.name if bone is not None else word

    @classmethod
    def hang_in_maya(cls, held: Any, above: Any, bone: str = "") -> None:
        """Name the object *above*, or its bone *bone*, on *held* as what it hangs under in Maya
        (:meth:`maya_parent`)."""
        held[cls.MAYA_PARENT_PROP] = above
        if bone:
            posed = above.pose.bones.get(bone) if above.pose is not None else None
            held[cls.MAYA_PARENT_BONE_PROP] = cls.bone_word(posed) if posed is not None else bone

    #: The word a bone is called by in what a custom property says of it, which the bone keeps
    #: (:meth:`bone_word`).
    BONE_WORD_PROP = "linked_as"

    @classmethod
    def bone_word(cls, bone: Any) -> str:
        """The word by which a custom property names the pose bone *bone*, and by which
        :meth:`bone_called` finds it whatever a person renames it to: the name it had when it was
        first asked for, which the bone itself keeps (:attr:`BONE_WORD_PROP`). Blender follows a
        rename in its own pointers and in the paths its keys and drivers go by, never in a custom
        property (measured on 5.1). A copy of a bone wears its word, and is given its own here; a
        library's bone keeps none and goes by its name."""
        obj, word = bone.id_data, bone.get(cls.BONE_WORD_PROP)
        if word is not None and cls.bone_called(obj, word) == bone:
            return word
        if not obj.is_editable:
            return bone.name
        taken = {other.get(cls.BONE_WORD_PROP) for other in obj.pose.bones if other != bone}
        word, count = bone.name, 0
        while word in taken or count and word in obj.pose.bones:
            count += 1
            word = f"{bone.name}.{count:03d}"
        bone[cls.BONE_WORD_PROP] = word
        return word

    @classmethod
    def bone_called(cls, obj: Any, word: str) -> Optional[Any]:
        """The pose bone of *obj* a custom property calls *word* (:meth:`bone_word`): one that
        keeps the word, else the one of that name; ``None`` where there is neither."""
        if getattr(obj, "pose", None) is None:
            return None
        named, keep = obj.pose.bones.get(word), [bone for bone in obj.pose.bones if bone.get(cls.BONE_WORD_PROP) == word]
        return named if named in keep or not keep else keep[0]

    #: The custom properties the transfer itself puts on a node, each saying what the other
    #: app has a word for and Blender none: the node an Empty or a bone stands for
    #: (:attr:`MAYA_NODE_TYPE_PROP`), its Maya name (:attr:`MAYA_NAME_PROP`), that of
    #: an IK's effector (:attr:`MAYA_EFFECTOR_PROP`), of its pole vector constraint (:attr:`MAYA_POLE_PROP`) and
    #: of the shape of a light or a locator (:attr:`MAYA_SHAPE_PROP`), whether a spline's chain starts off its
    #: curve (:attr:`MAYA_ROOT_PROP`), which properties it keeps no keys on
    #: (:attr:`MAYA_KEYING_PROP`), which it locks (:attr:`MAYA_LOCKED_PROP`), what it calls them (:attr:`MAYA_NICE_NAMES_PROP`) and what ends it gives them
    #: (:attr:`MAYA_ENDS_PROP`), whether a skinned mesh takes what it hangs under
    #: (:attr:`MAYA_INHERITS_PROP`), whose pivot its points are drawn from
    #: (:attr:`MAYA_ORIGIN_PROP`), a joint's axes (:attr:`PRIMARY_BONE_AXIS_PROP`,
    #: :attr:`SECONDARY_BONE_AXIS_PROP`), the size it was bound at (:attr:`BOUND_SIZE_PROP`),
    #: a material's base weight
    #: (:attr:`BASE_WEIGHT_PROP`), the composition its tracks are of (:attr:`COMPOSITION_PROP`), the word a bone is linked by (:attr:`BONE_WORD_PROP`) and
    #: what a rig's build made for itself
    #: (``RigGraphBuilder.is_helper``'s tag), which blend shapes a mesh's shape keys
    #: were (:attr:`MAYA_BLENDS_PROP`), what color it was given (:attr:`MAYA_COLOR_PROP`), the display layer
    #: of its joints (:attr:`MAYA_LAYER_PROP`); and Maya's switches that hide it
    #: (``ptk.MaNodes.HIDES``). Each is stated as what it says, never as a person's
    #: property (:meth:`given_properties`).
    TRANSFER_PROPS = frozenset((RIG_ROOT_PROP, RIG_HOME_PROP, MAYA_NODE_TYPE_PROP, MAYA_NAME_PROP, MAYA_EFFECTOR_PROP, MAYA_POLE_PROP, MAYA_SHAPE_PROP, MAYA_ROOT_PROP, MAYA_KEYING_PROP, MAYA_LOCKED_PROP, MAYA_LAYER_PROP, MAYA_NICE_NAMES_PROP, MAYA_ENDS_PROP, MAYA_PARENT_PROP, MAYA_PARENT_BONE_PROP, MAYA_INHERITS_PROP, MAYA_ORIGIN_PROP, BONE_WORD_PROP, PRIMARY_BONE_AXIS_PROP, SECONDARY_BONE_AXIS_PROP, JOINT_AXES_PROP, BOUND_SIZE_PROP, BASE_WEIGHT_PROP, COMPOSITION_PROP, MAYA_BLENDS_PROP, MAYA_COLOR_PROP, "rig_graph"))

    @staticmethod
    def lattice_cube(obj: Any) -> Any:
        """The rest of the Lattice object *obj*, in its own space, as the frame of a unit cube
        (4 x 4), where another app's lattice is a unit cube its transform sizes. It is that
        cube itself where its data was sized while an object held it, as the UI sizes one; its
        points stand one apart where it was sized before. ``None`` for any other object."""
        import numpy as np

        if obj.type != "LATTICE":
            return None
        first, last = (np.array(obj.data.points[at].co, "f8") for at in (0, -1))
        size = last - first
        frame = np.diag([*np.where(size > 0.0, size, 1.0), 1.0])
        frame[:3, 3] = (first + last) / 2.0
        return frame

    @staticmethod
    def sole_name(obj: Any) -> str:
        """The name that tells *obj* from every other object of the file, as another app can
        hold it: its own; one of a library's, whose name an object of this file or of another
        library may have too, with its library's (``Cube [props.blend]``: ``Cube__props_blend_``)."""
        return obj.name if obj.library is None else ptk.MaText.spelled(obj.name_full)

    @staticmethod
    def keep_name(held: Any, name: str) -> None:
        """Have *held*, a data-block or a bone made to be called *name*, carry that where
        Blender calls it otherwise (:attr:`MAYA_NAME_PROP`)."""
        if held.name != name:
            held[NodeUtils.MAYA_NAME_PROP] = name
        else:
            held.pop(NodeUtils.MAYA_NAME_PROP, None)

    @staticmethod
    def names_home(held: Iterable[Any]) -> Dict[Any, str]:
        """``{each of *held*: the name it returns under}``, of data-blocks of one kind that go
        together: the one it carries (:meth:`maya_name`) where none of the others has it, else
        its own."""
        carried = {one: NodeUtils.maya_name(one, one.name) for one in held}
        taken, names = {one.name for one, name in carried.items() if not name}, {}
        for one, name in carried.items():
            names[one] = name if name and name not in taken else one.name
            taken.add(names[one])
        return names

    @staticmethod
    def maya_name(held: Any, name: str) -> str:
        """The Maya name *held* (a data-block or a bone) named *name* returns under where it
        carries one (:attr:`MAYA_NAME_PROP`) and *name* is still Blender's form of it (the
        name, numbered or cut to Blender's length); ``""`` otherwise: a rename wins."""
        carried = held.get(NodeUtils.MAYA_NAME_PROP) if held is not None else None
        if not isinstance(carried, str) or not carried:
            return ""
        from blendertk.core_utils._core_utils import CoreUtils

        bare = CoreUtils.strip_dup_suffix(name)
        cut = carried.encode("utf-8")
        return carried if bare in (carried, CoreUtils.strip_dup_suffix(carried)) or (len(cut) > 63 and cut.startswith(bare.encode("utf-8")) and len(bare.encode("utf-8")) >= 59) else ""

    #: Display size of an Empty that stands for a Maya GROUP. A Maya group draws
    #: nothing; Blender has no "no display" Empty, so the group is shrunk to the
    #: property's hard minimum (``Object.empty_display_size`` clamps at 0.0001) --
    #: sub-pixel at any working zoom, yet still selectable (outliner / pick-walk),
    #: transformable, and showing its origin dot when selected, like a Maya group's
    #: pivot. Unlike a Maya group, a click on its origin can select it: Blender cycles
    #: a repeat click through everything under it (a locator rig can draw its group
    #: clear of the center instead -- :attr:`RigUtils.LOCATOR_RING_SCALE`). A locator
    #: keeps its size: Maya draws those. Deliberately NOT
    #: ``hide_viewport`` / ``hide_set``: both make the Empty untransformable and would
    #: fight the animated ``hide_viewport`` keys the Maya pull's visibility replay stamps.
    MAYA_GROUP_DISPLAY_SIZE = 0.0001

    @staticmethod
    @functools.lru_cache(maxsize=None)
    def axes_turn(primary: str, secondary: str) -> Tuple[Tuple[float, ...], ...]:
        """The quarter turn (rows of a 4x4) a bone stands at its joint's place times, where
        the bone's Y is the joint's *primary* axis and its X the joint's *secondary*
        (``"X"`` ... ``"-Z"``); its inverse is its transpose. Each pair's is made once.

        Raises:
            ValueError: The two name one axis, or a word is none of the six.
        """
        words = ("X", "Y", "Z")
        if any(word.lstrip("-") not in words or len(word) > 2 for word in (primary, secondary)) or primary[-1] == secondary[-1]:
            raise ValueError(f"no bone axes: {primary!r}, {secondary!r}")
        x, y = ([(-1.0 if word.startswith("-") else 1.0) * (axis == word[-1]) for axis in words] for word in (secondary, primary))
        z = ptk.MathUtils.cross_product(x, y)
        return tuple((x[row] + 0.0, y[row] + 0.0, z[row] + 0.0, 0.0) for row in range(3)) + ((0.0, 0.0, 0.0, 1.0),)

    #: A joint's frame is its app's convention, turned at each crossing as the up axis is:
    #: a bone stands at its joint's place times this quarter turn (rows), and a joint at
    #: its bone's times it again (its own inverse). A joint's X runs down its chain, a
    #: bone's Y: the bone's Y is the joint's X, its X the joint's Y, its Z the joint's -Z.
    #: The turn :attr:`JOINT_AXES` name.
    JOINT_TURN = axes_turn.__func__(*JOINT_AXES)

    #: How near a joint what hangs from it stands at the joint, in Blender's units: a rounding off.
    AT_HAND = 1e-6

    @classmethod
    def turn_toward(cls, ways: Sequence[Sequence[float]]) -> Tuple[Tuple[float, ...], ...]:
        """The quarter turn (:meth:`axes_turn`) a bone stands at its joint's place times where
        it runs along the joint's axis nearest to pointing at its children, *ways*: where each
        stands, in the joint's own axes. Of several, the axis that leaves the one it points at
        least the nearest, the first of any alike, and Maya's own, X, where two stand opposite; one
        that stands at the joint itself (:attr:`AT_HAND`) points nowhere. What a landing points a bone by, and a
        writer asks before it says how one runs (``ptk.MaNodes.BONE_AXES``).

        Example:
            >>> NodeUtils.turn_toward([(5.0, 0.1, 0.0)]) == NodeUtils.JOINT_TURN
            True
        """
        sized = [math.sqrt(sum(v * v for v in way)) for way in ways]
        ways = [[v / size for v in way] for way, size in zip(ways, sized) if size > cls.AT_HAND]

        def nearest(way: Sequence[float]) -> Tuple[int, float]:
            axis = max((2, 1, 0), key=lambda a: round(abs(way[a]), 6))
            return axis, 1.0 if way[axis] >= 0 else -1.0

        (axis, sign), best = (0, 1.0), -1.0
        for way in ways:
            tried = nearest(way)
            least = min(other[tried[0]] * tried[1] for other in ways)
            if best + 1e-6 < least:
                best, (axis, sign) = least, tried
        return cls.axes_turn(("" if sign > 0 else "-") + "XYZ"[axis], "Y" if axis == 0 else "X")

    @staticmethod
    def turn_axes(turn: Any) -> Tuple[str, str]:
        """``(primary, secondary)`` of the quarter turn nearest *turn* (rows, 3x3 or
        4x4): the joint axes its second and first columns lie along."""
        said = []
        for column in (1, 0):
            row = max(range(3), key=lambda r: abs(turn[r][column]))
            said.append(("-" if turn[row][column] < 0 else "") + "XYZ"[row])
        return said[0], said[1]

    @classmethod
    def joint_axes(cls, bone: Any) -> Tuple[str, str]:
        """``(primary, secondary)`` of *bone* (a ``Bone``): what it says, else
        :attr:`JOINT_AXES`."""
        said = bone.get(cls.PRIMARY_BONE_AXIS_PROP), bone.get(cls.SECONDARY_BONE_AXIS_PROP)
        return (str(said[0]), str(said[1])) if all(said) else cls.JOINT_AXES

    @classmethod
    def joint_turn(cls, bone: Any) -> Tuple[Tuple[float, ...], ...]:
        """The turn (rows of a 4x4) *bone* stands at its joint's place times: the one its
        two words name (:meth:`axes_turn`), or the whole one it says beside them
        (:attr:`JOINT_AXES_PROP`), :attr:`JOINT_TURN` where it says neither, and
        no turn where it stands for a transform (:meth:`is_transform_bone`), whose frame
        is the bone's own."""
        if cls.is_transform_bone(bone):
            return cls.axes_turn("Y", "X")
        words = cls.joint_axes(bone)
        whole = bone.get(cls.JOINT_AXES_PROP)
        if hasattr(whole, "__len__") and not isinstance(whole, str) and len(whole) == 4 and any(whole):
            from mathutils import Quaternion

            turn = tuple(tuple(row) for row in Quaternion(whole).normalized().to_matrix().to_4x4())
            if cls.turn_axes(turn) == words:  # else its words were set since: they say
                return turn
        try:
            return cls.axes_turn(*words)
        except ValueError:  # words a person mistyped: Maya's own
            return cls.JOINT_TURN

    @classmethod
    def own_bound_size(cls, bone: Any) -> Tuple[float, float, float]:
        """What *bone* (a ``Bone``) says its node was bound at (:attr:`BOUND_SIZE_PROP`): what
        its pose's scale is of the node's own, below zero along each axis that one mirrored; 1
        where it says none."""
        size = bone.get(cls.BOUND_SIZE_PROP)
        told = hasattr(size, "__len__") and not isinstance(size, str) and len(size) == 3 and all(size)
        return tuple(float(v) for v in size) if told else (1.0, 1.0, 1.0)  # type: ignore[return-value]

    @classmethod
    def bound_size(cls, bone: Any) -> Tuple[float, float, float]:
        """The size the node of *bone* (a ``Bone``) was bound at, along the node's axes, which
        takes the bone's rest to where the node stood: :meth:`own_bound_size`, and below zero
        along the other axes where it hangs in what was mirrored then (:meth:`mirrored_over`),
        as each app parts a mirrored matrix."""
        own = cls.own_bound_size(bone)
        return tuple(-v for v in own) if cls.mirrored_over(bone) else own  # type: ignore[return-value]

    @classmethod
    def mirrored_over(cls, bone: Any) -> bool:
        """Whether *bone* (a ``Bone``) hangs in what was mirrored when it was bound: by an odd
        number of the sizes over it (:meth:`own_bound_size`), less those set aside on the way
        (:meth:`takes_size`)."""
        found, above = False, bone.parent
        while above is not None:
            if above.get(cls.BOUND_SIZE_PROP) is not None and cls.takes_size(bone):  # few say one, and a chain is long
                found ^= math.prod(cls.own_bound_size(above)) < 0.0
            bone, above = above, above.parent
        return found

    @classmethod
    def rest_signs(cls, bone: Any) -> Tuple[Tuple[float, ...], Tuple[float, ...]]:
        """``(over, own)``: what turns back the rest of the bone above *bone* (a ``Bone``), and its
        own, along each axis (1 or -1), for the turn between their nodes, their joints' axes
        already their own: a rest stands with what mirrors its node turned back
        (:meth:`bound_size`), and no turn holds that node's own mirror."""
        def signs(size: Sequence[float]) -> Tuple[float, ...]:
            return tuple(math.copysign(1.0, v) for v in size)

        own = tuple(a * b for a, b in zip(signs(cls.bound_size(bone)), signs(cls.own_bound_size(bone))))
        if bone.parent is None:
            return (1.0, 1.0, 1.0), own
        over = signs(cls.bound_size(bone.parent))
        return over if cls.takes_size(bone) else tuple(a * b for a, b in zip(over, signs(cls.own_bound_size(bone.parent)))), own

    @staticmethod
    def takes_size(bone: Any) -> bool:
        """Whether the node of *bone* (a ``Bone``) stands sized by what it hangs from: not
        where the bone inherits no scale, nor where its joint sets that joint's own aside
        (``ptk.MaNodes.ASIDE``) and the bone could not."""
        return bone.inherit_scale not in ("NONE", "NONE_LEGACY") and not bone.get(ptk.MaNodes.ASIDE)

    @staticmethod
    def rest_within(*bones: Any) -> float:
        """How near none, in radians, a turn between the rests of *bones* (each a ``Bone``) is
        none: what single precision leaves of one. A bone's rest is set by its two ends, so by
        as much more as they stand further off than the bone is long."""
        return 1e-6 * (1.0 + max(bone.head_local.length / bone.length for bone in bones))

    @classmethod
    def joint_frame(cls, bone: Any) -> Any:
        """What *bone* stands at its node's place times, whole (a ``Matrix``): less the size
        the node was bound at, which no rest holds (:meth:`bound_size`), then turned
        (:meth:`joint_turn`)."""
        from mathutils import Matrix

        return Matrix.Diagonal((*(1.0 / v for v in cls.bound_size(bone)), 1.0)) @ Matrix(cls.joint_turn(bone))

    @classmethod
    def say_joint_turn(cls, bone: Any, turn: Any) -> Tuple[str, str]:
        """Say on *bone* the two words of the quarter turn nearest *turn*
        (:meth:`turn_axes`), and nothing where they are :attr:`JOINT_AXES`; and *turn* itself
        where it is none (:attr:`JOINT_AXES_PROP`). Returns the words."""
        from mathutils import Matrix

        said = cls.turn_axes(turn)
        for prop, word in zip((cls.PRIMARY_BONE_AXIS_PROP, cls.SECONDARY_BONE_AXIS_PROP), said):
            if said != cls.JOINT_AXES:
                bone[prop] = word
            elif prop in bone:
                del bone[prop]
        whole, near = Matrix([row[:3] for row in turn[:3]]).to_quaternion(), Matrix([row[:3] for row in cls.axes_turn(*said)[:3]]).to_quaternion()
        apart = whole.rotation_difference(near)  # by its axis: the angle, off a cosine near one, tells none under half a thousandth
        if 2.0 * math.asin(min(1.0, math.hypot(apart.x, apart.y, apart.z))) > cls.A_QUARTER:
            bone[cls.JOINT_AXES_PROP] = list(whole)
        elif cls.JOINT_AXES_PROP in bone:
            del bone[cls.JOINT_AXES_PROP]
        return said

    #: How far (radians) a turn may stand from a quarter turn and be it: what single
    #: precision leaves of one.
    A_QUARTER = 1e-4

    @staticmethod
    def bone_rest(bone: Any, square: bool = False) -> Any:
        """Where *bone* (a ``bpy.types.Bone``) rests in its armature's space as it is set:
        its head, its tail and its roll, as a 4x4 array. Blender rebuilds its own rest
        (``matrix_local``) through each parent's axis, and an axis within 0.014 degrees of
        the armature's -Y loses its tilt there (Blender's frame of no roll is singular at
        -Y), so what hangs under such a bone rests off by its length times that tilt. The
        roll counts from Blender's frame of no roll for the axis (``Bone.MatrixFromAxisRoll``),
        and the swing with no twist that takes that frame's Y onto the axis exactly makes
        the rest whole: its twist, the roll, is what Blender reads off any frame near it. That
        frame is not quite square within a few degrees of -Y (its axes 2e-5 off a length of one,
        measured on 5.1), and so is the one Blender poses the bone from; *square*: the rest it is
        meant to be (:meth:`squared`)."""
        import bpy
        import numpy as np

        rest = np.array(bone.matrix_local, dtype=np.float64)
        head = np.array(bone.head_local, dtype=np.float64)
        axis = np.array(bone.tail_local, dtype=np.float64) - head
        length = float(np.linalg.norm(axis))
        if length <= 0.0:
            return rest
        axis /= length
        _axis, roll = bpy.types.Bone.AxisRollFromMatrix(bone.matrix_local.to_3x3(), axis=axis.tolist())
        zero = np.array(bpy.types.Bone.MatrixFromAxisRoll(axis.tolist(), 0.0), dtype=np.float64)
        onto = zero.T @ axis  # Y, but for the float error of that frame: the swing is small
        cross = np.array([[0.0, onto[0], 0.0], [-onto[0], 0.0, -onto[2]], [0.0, onto[2], 0.0]])  # [Y x onto]
        swing = np.eye(3) + cross + cross @ cross / (1.0 + onto[1])
        cos, sin = np.cos(roll), np.sin(roll)
        twist = np.array([[cos, 0.0, sin], [0.0, 1.0, 0.0], [-sin, 0.0, cos]])
        rest[:3, :3] = zero @ swing @ twist
        if square:
            rest[:3, :3] = NodeUtils.squared(rest[:3, :3])
        rest[:3, 3] = head
        return rest

    @staticmethod
    def squared(turn: Any) -> Any:
        """*turn*'s axes (3x3) at right angles and one long, as Blender squares a bone's: Y kept,
        then Z as near as it can be."""
        import numpy as np

        y = turn[:, 1] / np.linalg.norm(turn[:, 1])
        z = turn[:, 2] - y * (turn[:, 2] @ y)
        z /= np.linalg.norm(z)
        return np.stack([np.cross(y, z), y, z], axis=1)

    @ptk.ClassProperty
    def LOCATOR_SHOWN(cls) -> str:  # worked out when asked: the names it is of load the file's reader
        """The switch of the locator an Empty, or a bone, is drawn as, or of the mesh a node
        draws, on the node itself: no data holds it (``NodeSwitches``)."""
        return f"{ptk.RigNode.DRAWN}.{ptk.MaNodes.SHOWN}"

    @staticmethod
    def locator_says(held: Any, name: str) -> str:
        """The attribute of the locator that *held*, an Empty or a pose bone, is drawn as which its
        property *name* holds (``drawn.overrideColor``: ``overrideColor``), for want of data of its own,
        as :attr:`LOCATOR_SHOWN`; ``""`` for a property of its own."""
        drawn, dot, attr = name.partition(".")
        return attr if dot and drawn == ptk.RigNode.DRAWN and hasattr(held, "constraints") else ""

    @classmethod
    def given_properties(cls, names: Iterable[str]) -> Set[str]:
        """Which of *names*, one node's custom properties, a person or a tool gave it: none
        of a format's node settings an import left (``ptk.FbxFile.own_properties``), what a
        host notes on every node of its own accord (``ptk.MeshConvert.HOST_PROPERTIES``) or
        the transfer's own marks (:attr:`TRANSFER_PROPS`). The one rule both ways across:
        what a ``.ma`` is made into (``MaMaking``) and what a statement of the scene gives
        a node of the file (``MaStating``).

        Example:
            >>> NodeUtils.given_properties(["grade", "primary_bone_axis", "currentUVSet"])
            {'grade'}
        """
        names = list(names)
        carried = {cls.LOCATOR_SHOWN, *ptk.MaNodes.HIDES["own"], *ptk.MaNodes.HIDES["drawn"], *ptk.MaNodes.CARRIED, *ptk.MaNodes.LOCATOR, *ptk.MaNodes.APART, *ptk.MaNodes.RESTED, ptk.MaNodes.AXIS, ptk.MaNodes.ORDER, ptk.MaNodes.ORIENT, ptk.MaNodes.ASIDE, ptk.MaNodes.WITHIN}  # Maya's own a landing carried
        never = ptk.FbxFile.own_properties(names) | ptk.MeshConvert.HOST_PROPERTIES | cls.TRANSFER_PROPS | carried
        return {name for name in names if name not in never}

    #: The words of a link to a part of a data-block (:meth:`link_to`), a driver target's own.
    LINK_PART = ("id", "data_path")
    #: Where a data-block keeps the node tree that is its own (a material's, a world's).
    OWN_TREE = "node_tree"

    @classmethod
    def link_to(cls, thing: Any) -> Any:
        """What a custom property holds to link its owner to *thing*: a data-block itself (an
        object, a collection, a material), or of a part of one (a pose bone, a bone
        collection, a constraint) ``{"id": its data-block, "data_path": the part's path
        from it}``, the two words a driver's target names what it reads by
        (``ID.path_resolve`` finds the part again), a bone in it called by the word it keeps,
        so the link outlives its name (:meth:`bone_word`). A group of such, each under its place,
        is a link to many (:meth:`linked`).

        A driver has no path of its own: it is told by what it drives (its data-block, and
        the path of the number, with its place where that is one of several). A part of a
        node tree that is a data-block's own (a material's node, a driver in that tree) is
        told from that data-block, never from the tree, which no pointer may hold.

        Example:
            >>> NodeUtils.link_to(rig.pose.bones["hip"])
            {'id': bpy.data.objects['rig'], 'data_path': 'pose.bones["hip"]'}
            >>> NodeUtils.link_to(gear.animation_data.drivers[0])
            {'id': bpy.data.objects['gear'], 'data_path': 'rotation_euler[2]'}
            >>> NodeUtils.link_to(paint.node_tree.nodes["crate_tex"])
            {'id': bpy.data.materials['paint'], 'data_path': 'node_tree.nodes["crate_tex"]'}
        """
        import bpy

        if isinstance(thing, bpy.types.ID) and not thing.is_embedded_data:
            return thing
        block = thing.id_data
        if isinstance(thing, bpy.types.FCurve):
            path = thing.data_path
            try:
                several = hasattr(block.path_resolve(path), "__len__")
            except ValueError:  # what it drove is gone: its path still tells it
                several = False
            path += f"[{thing.array_index}]" if several else ""
        else:
            path = "" if thing is block else thing.path_from_id()
        path = cls._through_bone(block, path, lambda name: cls.bone_word(block.pose.bones[name]) if name in block.pose.bones else name)
        if block.is_embedded_data:
            block, path = cls._tree_owner(block), ".".join(part for part in (cls.OWN_TREE, path) if part)
        return dict(zip(cls.LINK_PART, (block, path)))

    @staticmethod
    def _through_bone(block: Any, path: str, called: Any) -> str:
        """*path* of *block* with the bone it goes through, where it goes through one, named as
        *called* (a function of the name it has there) gives it."""
        from bpy.utils import escape_identifier, unescape_identifier

        at = re.match(r'pose\.bones\["((?:\\.|[^"\\])*)"\]', path) if getattr(block, "pose", None) is not None else None
        return path if at is None else f'pose.bones["{escape_identifier(called(unescape_identifier(at[1])))}"]{path[at.end():]}'

    @classmethod
    def _tree_owner(cls, tree: Any) -> Any:
        """The data-block whose own node tree *tree* is (:attr:`OWN_TREE`); *tree* where none is."""
        import bpy

        for held in (bpy.data.materials, bpy.data.worlds, bpy.data.lights, bpy.data.textures, bpy.data.linestyles):
            for block in held:
                if getattr(block, cls.OWN_TREE, None) == tree:
                    return block
        return tree

    @classmethod
    def _driver_at(cls, block: Any, path: str) -> Any:
        """The driver on the number at *path* of *block* (:meth:`link_to`'s telling of one);
        ``None`` where none drives it."""
        own = f"{cls.OWN_TREE}."
        if path.startswith(own) and getattr(block, cls.OWN_TREE, None) is not None:
            block, path = getattr(block, cls.OWN_TREE), path[len(own) :]
        drivers = getattr(getattr(block, "animation_data", None), "drivers", None)
        if drivers is None:
            return None
        stem, _bracket, place = path.rpartition("[")
        whole = drivers.find(path)
        return whole if whole is not None or not place[:-1].isdigit() else drivers.find(stem, index=int(place[:-1]))

    @classmethod
    def linked(cls, value: Any) -> Optional[Tuple[bool, Dict[str, Any]]]:
        """``(whether it links many, {place: what it links})`` where *value*, a custom
        property's, is a link (:meth:`link_to`: its one place is ``"0"``) or a group of
        links, each under its place, read in their order (:meth:`by_place`); ``None`` where
        it is neither. A link to what is gone links nothing, and so does one to a number
        nothing drives."""
        import bpy

        def one(held: Any) -> Tuple[bool, Any]:
            """Whether *held* is a link, and what it links now."""
            if held is None or isinstance(held, bpy.types.ID):  # a pointer whose target is gone reads None
                return True, held
            if not hasattr(held, "keys") or sorted(held.keys()) != sorted(cls.LINK_PART):
                return False, None
            block, path = (held[word] for word in cls.LINK_PART)
            if not isinstance(path, str) or not (block is None or isinstance(block, bpy.types.ID)):
                return False, None
            if block is None:  # its data-block is gone
                return True, None
            path = cls._through_bone(block, path, lambda word: getattr(cls.bone_called(block, word), "name", word))
            try:
                thing = block.path_resolve(path)
            except ValueError:  # the part is gone, or renamed
                return True, None
            # A number is no thing: the link is to what drives it (:meth:`link_to`).
            return True, thing if isinstance(thing, bpy.types.bpy_struct) else cls._driver_at(block, path)

        is_one, thing = one(value)
        if is_one:
            return False, ({"0": thing} if thing is not None else {})
        if not hasattr(value, "keys"):
            return None
        found = {place: one(held) for place, held in value.items()}
        if not all(is_one for is_one, _thing in found.values()):
            return None
        return True, cls.by_place({place: thing for place, (_is_one, thing) in found.items() if thing is not None})

    @staticmethod
    def by_place(group: Mapping[str, Any]) -> Dict[str, Any]:
        """*group*, a group of links each under its place (:meth:`linked`), in the order of
        its places: numbers in theirs, then words as written.

        Example:
            >>> list(NodeUtils.by_place({"10": a, "2": b}))
            ['2', '10']
        """
        return dict(sorted(group.items(), key=lambda item: (not item[0].isdigit(), int(item[0]) if item[0].isdigit() else 0)))

    @staticmethod
    def get_maya_node_type(obj) -> Optional[str]:
        """The Maya node *obj* stands for: ``"locator"``, ``"group"`` or ``None``.

        Maya has a locator shape; Blender only the Empty, so an Empty answers by its
        :attr:`MAYA_NODE_TYPE_PROP` stamp when it carries one -- a rig's locator is one
        even holding its object -- and otherwise by its hierarchy: a parent is a group,
        a leaf a locator. (The Maya send reads an unstamped Empty the same way, save
        that it takes any display but ``PLAIN_AXES`` as a deliberate locator; a stamp
        settles an Empty for both.) An image Empty (Blender's image plane) and any
        non-Empty stand for neither.

        Parameters:
            obj (bpy.types.Object/None): The object to classify.

        Returns:
            (str/None): ``"locator"``, ``"group"`` (or another stamped type), or ``None``.
        """
        if getattr(obj, "type", None) != "EMPTY":
            return None
        stamp = obj.get(NodeUtils.MAYA_NODE_TYPE_PROP)
        if stamp:
            return "locator" if stamp == ptk.MaManyShapes.KIND else str(stamp)
        if obj.empty_display_type == "IMAGE":
            return None
        return "group" if any(kid.get("rig_graph") != NodeUtils.TURNER or kid.children for kid in obj.children) else "locator"

    @staticmethod
    def stands_for(held) -> Optional[str]:
        """The Maya node type *held* (an object or a bone) returns as by its
        :attr:`MAYA_NODE_TYPE_PROP` mark, where that is a type of transform or joint other
        than those two (HumanIK's effector, ``hikIKEffector``; its control, ``hikFKJoint``:
        ``ptk.MaNodeTypes``); ``None`` for no mark, a locator or a group (a transform with
        a shape or none), and a type Maya does not know."""
        mark = str(held.get(NodeUtils.MAYA_NODE_TYPE_PROP) or "") if held is not None else ""
        table = ptk.MaNodeTypes.get()
        if mark in ("", "transform", "joint") or mark not in table or "transform" not in table.kinds(mark):
            return None
        return mark

    @staticmethod
    def oriented(held) -> bool:
        """Whether *held* (an object) stands for a Maya node that is no joint and holds a
        joint orient by its :attr:`MAYA_NODE_TYPE_PROP` mark (HumanIK's effector,
        ``ptk.MaNodeTypes.oriented``): it is placed as a joint is, and its delta rotation is
        that orient, as a bone's rest is its joint's."""
        mark = NodeUtils.stands_for(held)
        return mark is not None and ptk.MaNodeTypes.get().oriented(mark)

    @staticmethod
    def is_transform_bone(bone) -> bool:
        """Whether *bone* stands for a Maya transform, not a joint: it carries a
        :attr:`MAYA_NODE_TYPE_PROP` mark that names no type of joint (a rig's part a
        transform landed as; a HumanIK control, a ``hikFKJoint``, is a joint)."""
        mark = str(bone.get(NodeUtils.MAYA_NODE_TYPE_PROP) or "") if bone is not None else ""
        if not mark:
            return False
        table = ptk.MaNodeTypes.get()
        return not (mark in table and "joint" in table.kinds(mark))

    @staticmethod
    def joint_over(bone) -> Any:
        """The bone *bone* hangs from, past each between the two that stands for a transform
        (:meth:`is_transform_bone`); None where there is none."""
        over = bone.parent
        while over is not None and NodeUtils.is_transform_bone(over):
            over = over.parent
        return over

    @staticmethod
    def set_maya_node_type(objects, node_type: str, look: bool = True) -> List[Any]:
        """Stamp Empties as the Maya node *node_type* they stand for.

        Writes :attr:`MAYA_NODE_TYPE_PROP` -- what :meth:`get_maya_node_type` reads and
        the Maya send restores. With *look*, an Empty also takes that node's Maya look:
        a ``"group"`` draws nothing (:attr:`MAYA_GROUP_DISPLAY_SIZE`); a ``"locator"``
        keeps its display, since Maya draws those. A non-Empty is skipped: only an
        Empty stands in for a node Blender has no object type for.

        Parameters:
            objects (obj/str/list): The Empties (or names).
            node_type (str): ``"locator"`` or ``"group"``.
            look (bool): Give each Empty its node's Maya look. False stamps the type
                alone, keeping the Empty's own display -- a group grabbed by its arrows.

        Returns:
            (list): The Empties stamped.
        """
        import bpy

        stamped = []
        for o in ptk.make_iterable(objects):
            o = bpy.data.objects.get(o) if isinstance(o, str) else o
            if getattr(o, "type", None) != "EMPTY":
                continue
            o[NodeUtils.MAYA_NODE_TYPE_PROP] = node_type
            if look and node_type == "group":
                o.empty_display_size = NodeUtils.MAYA_GROUP_DISPLAY_SIZE
            stamped.append(o)
        return stamped

    @staticmethod
    @CoreUtils.undoable
    def lock_nodes(objects=None, lock=True):
        """Lock objects against accidental edits, or unlock them: Blender's
        ``hide_select`` -- a locked object cannot be selected, so a stray click or box
        select cannot grab, move or delete it. Mirror of mayatk's
        ``NodeUtils.lock_nodes`` (``lockNode`` there; Blender locks no data).

        Parameters:
            objects (list/None): The objects. ``None`` takes the selection to lock,
                and every object of the view layer to unlock (a locked object cannot
                be selected to be named).
            lock (bool): Lock, or unlock.

        Returns:
            list: The objects changed; ``[]`` locking with nothing selected.
        """
        if objects is None:
            if lock:
                objects = CoreUtils.selected_objects()
            else:
                layer = CoreUtils.active_view_layer()
                objects = list(layer.objects) if layer is not None else []
        objects = [o for o in ptk.make_iterable(objects) if o is not None]
        for o in objects:
            o.hide_select = lock
        return objects

    @staticmethod
    def is_locator(objects, filter: bool = False):
        """Whether each of *objects* (refs or names) is a locator.

        Mirror of mayatk's, where a locator is a transform with a locator shape -- here
        an Empty that stands for one (:meth:`get_maya_node_type`). ``filter`` returns
        the locators instead of one bool per object.

        Parameters:
            objects (obj/str/list): The objects (or names); unknown names are skipped.
            filter (bool): Return the locators rather than one bool per object.

        Returns:
            (bool/list): One bool per object (a single bool for a single object), or
            the locators with *filter*.
        """
        return NodeUtils._is_maya_node_type(objects, "locator", filter)

    @staticmethod
    def expand_sets(objects) -> List[Any]:
        """*objects* with every collection replaced by the objects in it.

        Mirror of mayatk's, where a set stands for its members: Blender's sets
        are collections (a bake set is a stamped one). A collection given -- a
        ref, or a name no object has -- stands for every object in it and its
        child collections (``all_objects``); everything else passes through
        as given, in order.

        Parameters:
            objects (obj/str/list): Objects, collections, or their names.

        Returns:
            (list): The objects, each collection replaced by its objects.
        """
        import bpy

        result: List[Any] = []
        for o in ptk.make_iterable(objects):
            if isinstance(o, bpy.types.Collection):
                coll = o
            elif isinstance(o, str) and o not in bpy.data.objects:
                coll = bpy.data.collections.get(o)
            else:
                coll = None
            if coll is None:
                result.append(o)
            else:
                result.extend(coll.all_objects)
        return result

    @staticmethod
    def is_group(objects, filter: bool = False):
        """Whether each of *objects* (refs or names) is a group.

        Mirror of mayatk's, where a group is a transform with no shape -- here an
        Empty that stands for one (:meth:`get_maya_node_type`), so a locator is no
        group, as in Maya. ``filter`` returns the groups instead of one bool per
        object.

        Parameters:
            objects (obj/str/list): The objects (or names); unknown names are skipped.
            filter (bool): Return the groups rather than one bool per object.

        Returns:
            (bool/list): One bool per object (a single bool for a single object), or
            the groups with *filter*.
        """
        return NodeUtils._is_maya_node_type(objects, "group", filter)

    @staticmethod
    def selection_summary(limit=10):
        """What is selected, as plain values: what a status readout (tentacle's
        HUD) lists. Twin of mayatk's ``NodeUtils.selection_summary``.

        Parameters:
            limit (int): Name the objects only up to this many.

        Returns:
            (dict/None): None with nothing selected. With the active mesh in
            Edit Mode ``{"mode": "component", "component": "Verts" | "Edges" |
            "Faces", "selected": int, "total": int}``; else ``{"mode":
            "object", "count": int, "objects": [(name, type), ...]`` (empty
            past *limit*) ``, "instances": int`` (objects sharing the
            selection's data) ``, "normals_locked": False, "faces", "tris",
            "uvs"}``: ints, None when no mesh is selected. Counted at C speed
            (``foreach_get``): a Python loop per polygon would stall on a dense
            scan.
        """
        import bpy
        import numpy as np

        from blendertk.core_utils._core_utils import CoreUtils

        active = CoreUtils.active_object()
        if active is not None and active.type == "MESH" and active.mode == "EDIT":
            active.update_from_editmode()  # sync the *_sel totals from the edit mesh
            mesh = active.data
            vert, edge, face = bpy.context.tool_settings.mesh_select_mode
            if face:
                label, picked, total = "Faces", mesh.total_face_sel, len(mesh.polygons)
            elif edge:
                label, picked, total = "Edges", mesh.total_edge_sel, len(mesh.edges)
            else:
                label, picked, total = "Verts", mesh.total_vert_sel, len(mesh.vertices)
            return {"mode": "component", "component": label, "selected": picked,
                    "total": total}

        selection = CoreUtils.selected_objects()
        if not selection:
            return None
        meshes = [o for o in selection if o.type == "MESH"]
        faces = tris = uvs = 0
        for o in meshes:
            mesh = o.data
            n = len(mesh.polygons)
            faces += n
            if n:
                loop_total = np.empty(n, dtype=np.int32)
                mesh.polygons.foreach_get("loop_total", loop_total)
                tris += int(np.clip(loop_total - 2, 0, None).sum())
            if mesh.uv_layers.active:
                uvs += len(mesh.uv_layers.active.data)
        return {
            "mode": "object",
            "count": len(selection),
            "objects": (
                [(o.name, o.type.lower()) for o in selection]
                if len(selection) <= limit
                else []
            ),
            "instances": len(NodeUtils.get_instances(selection)),
            "normals_locked": False,
            "faces": faces if meshes else None,
            "tris": tris if meshes else None,
            "uvs": uvs if meshes else None,
        }

    @staticmethod
    def get_instances(objects=None):
        """Return objects that share their data with another object (Maya-style instances).

        ``objects=None`` scans the whole scene; otherwise restricts the result to objects sharing
        a datablock with any of the given ``objects``. "Shared" means >1 *object* references the data.
        """
        import bpy
        from collections import Counter

        scene_objs = [
            o for o in bpy.data.objects if getattr(o, "data", None) is not None
        ]
        counts = Counter(o.data for o in scene_objs)  # object-user counts (one pass)
        if objects is None:
            return [o for o in scene_objs if counts[o.data] > 1]
        datas = {
            o.data
            for o in ptk.make_iterable(objects)
            if getattr(o, "data", None) is not None
        }
        return [o for o in scene_objs if o.data in datas and counts[o.data] > 1]

    @staticmethod
    @CoreUtils.undoable
    def select_instances(objects=None, whole_scene=False):
        """Select *objects* together with every object sharing their data, or
        every instanced object in the scene. Twin of mayatk's
        ``NodeUtils.select_instances``.

        Parameters:
            objects: Objects; ``None``: the selection.
            whole_scene (bool): Select every instanced object in the scene instead.

        Returns:
            list: What was selected; ``[]`` -- the selection left as it was --
            when nothing given has an instance.
        """
        if whole_scene:
            instances = NodeUtils.get_instances(None)
        else:
            if objects is None:
                objects = CoreUtils.selected_objects()
            instances = NodeUtils.get_instances(objects) if objects else []
        return CoreUtils.select(instances) if instances else []

    @staticmethod
    @CoreUtils.undoable
    def replace_with_instances(
        objects=None,
        freeze_transforms=False,
        center_pivot=False,
        delete_history=False,
        retain_bbox_scale=False,
        retain_bbox_per_axis=False,
    ):
        """Make ``objects[1:]`` instances of ``objects[0]`` by sharing its data — Blender's linked
        duplicate, the analog of Maya's shared-shape instancing (mirror of ``mtk.replace_with_instances``).

        Targets adopt the source's datablock (only same-type, data-bearing objects). ``freeze_transforms``
        / ``center_pivot`` pre-clean the objects via the xform helpers; ``delete_history`` is a no-op in
        Blender (no construction history) — kept for signature parity. ``retain_bbox_scale`` preserves each
        target's apparent size: a target keeps its own scale channels, so adopting a differently-sized
        datablock would resize it — this uniformly rescales it back to its pre-instance world bounding-box
        size. ``retain_bbox_per_axis`` (only with ``retain_bbox_scale``) matches each axis independently
        instead (legal — every object owns its scale channels), measured in the local frame so the fit
        is rotation-independent; prefer the
        uniform default unless source and target share proportions, since a per-axis fit reaches the
        target's box by distorting the shared data. Returns the instanced targets.

        ``objects=None`` is the selection with the active object as the source
        -- Link Object Data's (Ctrl+L) rule -- out of Edit Mode first; nothing
        selected returns ``[]``. Fewer than two objects raises ``ValueError``
        (twin of mayatk's); a refused Object Mode, ``RuntimeError``.
        """
        import bpy
        import blendertk as btk  # public API (already loaded at call time); avoids the bool-param shadow

        if objects is None:
            objs = CoreUtils.selected_objects()
            if not objs:
                return []
            active = CoreUtils.active_object()
            if active in objs:  # == compares the datablock (wrappers are fresh)
                objs = [active] + [o for o in objs if o != active]
            CoreUtils.ensure_object_mode()
        else:
            objs = [o for o in ptk.make_iterable(objects) if o]
        if len(objs) < 2:
            raise ValueError(
                "Convert to Instances needs at least two objects: the source "
                "(the active object) and one or more targets."
            )
        source, targets = objs[0], objs[1:]
        # Pre-clean only the SOURCE — its data is what the targets adopt. Freezing/centering a
        # target would mutate (and, for freeze, relocate to the origin) geometry about to be discarded.
        if center_pivot:
            btk.center_pivot([source], mode="object")
        if freeze_transforms:
            # Translation only — the mirror of mtk.replace_with_instances
            # (rotation/scale stay live so each instance keeps its own
            # orientation and size against the shared data; baking source
            # scale would rescale every target's adopted datablock).
            btk.freeze_transforms([source], location=True, rotation=False, scale=False)
        instanced, pre_sizes = [], []
        for t in targets:
            if getattr(t, "data", None) is not None and t.type == source.type:
                if retain_bbox_scale:  # measure BEFORE the datablock is swapped
                    if retain_bbox_per_axis:
                        pre_sizes.append(NodeUtils._local_bbox_size(t))
                    else:
                        mn, mx = btk.get_world_bbox(t)
                        pre_sizes.append(mx - mn)
                t.data = source.data
                instanced.append(t)
        if retain_bbox_scale and instanced:
            # The swapped-in data only reaches bound_box/matrix_world after evaluation.
            bpy.context.view_layer.update()
            for t, want in zip(instanced, pre_sizes):
                if retain_bbox_per_axis:
                    # Local frame: the axes the scale channels act in, so the fit holds
                    # under any rotation. An axis with no extent on either side has no
                    # derivable ratio — it keeps its current scale rather than collapsing.
                    have = NodeUtils._local_bbox_size(t)
                    t.scale = [
                        v * ((w / h) if (h > 1e-9 and w > 1e-9) else 1.0)
                        for v, w, h in zip(t.scale, want, have)
                    ]
                else:
                    mn, mx = btk.get_world_bbox(t)
                    have = mx - mn
                    # Averaged world-box ratio: safe under any orientation, and it never
                    # distorts the shared data. Degenerate axes yield no ratio — skipped.
                    ratios = [
                        want[i] / have[i]
                        for i in range(3)
                        if have[i] > 1e-9 and want[i] > 1e-9
                    ]
                    if ratios:
                        factor = sum(ratios) / len(ratios)
                        t.scale = [v * factor for v in t.scale]
            bpy.context.view_layer.update()  # settle matrix_world for callers
        return instanced

    @staticmethod
    @CoreUtils.undoable
    def uninstance(objects=None, freeze=False):
        """Break the instance link — make each object's data single-user (mirror of ``mtk.uninstance``).

        ``objects=None`` is the selection, out of Edit Mode first (an edited
        mesh's data cannot be swapped under it); nothing selected returns ``[]``.

        Blender: replace a shared datablock with an independent copy. Returns the objects changed.

        ``freeze`` (optional additional step): after breaking the link, bake each object's SCALE
        into its now-unique mesh. Breaking the link alone leaves the transform untouched — a
        mirrored linked duplicate still carries its negative scale, which is the part exporters
        and game engines object to. Baking is only possible once the data is single-user
        (``transform_apply`` refuses multi-user meshes outright), which is why the two steps
        belong together: ``uninstance(objs, freeze=True)`` is the engine-safe finish.
        """
        if objects is None:
            objects = CoreUtils.selected_objects()
            if not objects:
                return []
            CoreUtils.ensure_object_mode()
        result, processed = [], []
        for o in (
            x
            for x in ptk.make_iterable(objects)
            if getattr(x, "data", None) is not None
        ):
            processed.append(o)
            if _NodeUtilsInternal._object_users(o.data) > 1:
                o.data = o.data.copy()
                result.append(o)

        # Freeze everything that was PASSED, not just what needed forking — the caller
        # asked for the bake, and an already-unique object still needs it. (The return
        # value keeps its documented meaning: the objects whose link was broken.)
        if freeze and processed:
            # Local import: xform_utils imports NodeUtils (multi-user detection), so a
            # module-level import here would be circular.
            from blendertk.xform_utils._xform_utils import XformUtils

            XformUtils.freeze_transforms(
                processed, location=False, rotation=False, scale=True
            )
        return result

    @staticmethod
    @contextlib.contextmanager
    def _preserved_instances(objects, quiet=True):
        """Context manager: keep linked-data instancing intact across a
        destructive op.

        Blender-only: Maya's twin was withdrawn because forking + re-linking
        a shape there renumbers ``instObjGroups`` and breaks per-instance
        shading (``mtk.XformUtils.freeze_instanced_group`` bakes in place
        instead). Blender re-points ``obj.data``, which has no such
        side effect, so the context-manager shape is safe here — it stays
        private since there is no Maya counterpart to mirror.

        For each linked-data group among *objects*, the first targeted member
        (the *master*) gets a unique copy of the shared datablock and is
        yielded for the wrapped operation; its siblings keep the original
        data, untouched.  On exit — including when the block raises — every
        sibling re-adopts the master's post-op data and its world matrix is
        compensated by the master's baked delta (``B = post_world⁻¹ @
        pre_world``; sibling ``W → W @ B⁻¹``), so both the data sharing and
        every member's world-space geometry are preserved.  Restore is
        per-group best-effort: one failed group never strands the rest, and
        errors are aggregated on the handle.

        Contract for the wrapped operation: any change it makes to the
        master's world matrix must be baked into the master's data (the
        ``transform_apply`` contract); pure data edits need no compensation
        and get none (``B ≈ I``).  Moving a master without baking is outside
        the contract.  Sibling channels are rewritten by the compensation;
        stored bake history (``freeze_transforms(store=True)``) on siblings
        is not updated.

        Groups that cannot be preserved are skipped up front — reported on
        the handle, their members untouched: library-linked objects/data,
        and siblings whose transforms are driven (drivers, action fcurves,
        unmuted constraints).

        Yields:
            _PreservedInstances: ``objects`` (the operable set), ``map``,
            ``groups``, ``skipped``; ``restored``/``errors`` fill on exit.

        Example:
            with btk.NodeUtils._preserved_instances(sel) as ctx:
                btk.freeze_transforms(ctx.objects, scale=True)
        """
        import bpy
        from collections import Counter

        ctx = _PreservedInstances()
        targets = [o for o in ptk.make_iterable(objects) if o is not None]
        targets_set = set(id(o) for o in targets)

        scene_objs = [
            o for o in bpy.data.objects if getattr(o, "data", None) is not None
        ]
        counts = Counter(o.data for o in scene_objs)

        def _skip(members, reason):
            for m in members:
                assigned.add(id(m))
                if id(m) in targets_set:
                    ctx.skipped[m] = reason
                    if not quiet:
                        print(f"preserved_instances: skipping '{m.name}' — {reason}")

        assigned = set()
        groups = []
        bpy.context.view_layer.update()  # settle matrix_world before capture

        for t in targets:
            if id(t) in assigned:
                continue
            data = getattr(t, "data", None)
            if data is None or counts.get(data, 0) <= 1:
                assigned.add(id(t))
                ctx.objects.append(t)
                ctx.map[t] = t
                continue

            siblings = sorted(
                (o for o in scene_objs if o.data is data and o is not t),
                key=lambda o: o.name,
            )
            members = [t] + siblings

            if any(o.library is not None for o in members) or (
                data.library is not None
            ):
                _skip(members, "library-linked data in group")
                continue
            driven = [m for m in siblings if _NodeUtilsInternal._transforms_driven(m)]
            if driven:
                _skip(members, f"driven sibling channels ({driven[0].name})")
                continue

            groups.append(
                {
                    "master": t,
                    "old_data": data,
                    "pre_world": t.matrix_world.copy(),
                    "siblings": siblings,
                    "sib_world": {o: o.matrix_world.copy() for o in siblings},
                }
            )
            assigned.update(id(m) for m in members)
            ctx.objects.append(t)
            ctx.groups[t] = members
            for m in members:
                ctx.map[m] = t

        # Fork each master's datablock — the only pre-op mutation.
        for rec in groups:
            rec["master"].data = rec["old_data"].copy()

        try:
            yield ctx
        finally:
            bpy.context.view_layer.update()
            for rec in groups:
                try:
                    NodeUtils._restore_instance_group(rec, ctx)
                except Exception as e:
                    ctx.errors.append(
                        f"restore failed for group '{rec['master']}': {e}"
                    )
                    if not quiet:
                        print(
                            "preserved_instances: restore failed for "
                            f"'{rec['master']}': {e}"
                        )
            bpy.context.view_layer.update()

    @staticmethod
    def _restore_instance_group(rec, ctx) -> None:
        """Re-link one group's siblings to the master's post-op data and
        compensate their world matrices.  See :meth:`preserved_instances`."""
        import bpy
        from blendertk.xform_utils.matrices import Matrices

        master = rec["master"]
        try:
            master.name  # raises ReferenceError if the op deleted it
        except ReferenceError:
            raise RuntimeError("master no longer exists")

        B = master.matrix_world.inverted() @ rec["pre_world"]
        b_identity = Matrices.is_identity(B)

        for o in rec["siblings"]:
            try:
                o.data = master.data
                if not b_identity:
                    o.matrix_world = rec["sib_world"][o] @ B.inverted()
                ctx.restored.append(o)
            except ReferenceError:
                ctx.errors.append("a sibling disappeared during the operation")

        # The original datablock is orphaned once every sibling re-adopted
        # the fork — drop it and let the fork take over its name.
        old = rec["old_data"]
        try:
            old_name = old.name
            if old.users == 0:
                bpy.data.batch_remove((old,))
                master.data.name = old_name
        except ReferenceError:
            pass

    @staticmethod
    def get_parent(obj, all=False):
        """The object's parent — mirror of ``mtk.get_parent``. ``all=True`` returns the full
        ancestor chain (immediate parent first)."""
        if not all:
            return getattr(obj, "parent", None)
        chain = []
        node = getattr(obj, "parent", None)
        while node is not None:
            chain.append(node)
            node = node.parent
        return chain

    @staticmethod
    def get_children(obj, recursive=False):
        """The object's children — mirror of ``mtk.get_children``. ``recursive=True`` returns the
        whole descendant subtree."""
        if recursive:
            return list(getattr(obj, "children_recursive", []))
        return list(getattr(obj, "children", []))

    @staticmethod
    def get_shape(obj):
        """The object's data datablock (mesh/curve/…) — the Blender analog of Maya's shape node
        under a transform (mirror of ``mtk.get_shape``). Returns ``None`` for data-less objects
        (e.g. Empties)."""
        return getattr(obj, "data", None)

    @staticmethod
    def set_parent(objects, parent, keep_transform=True):
        """Parent ``objects`` under ``parent`` (``None`` to unparent). No mayatk twin (mayatk
        parents with ``cmds.parent``); named apart from mayatk's ``CoreUtils.reparent``, an
        unrelated decorator (a temporary reparent around an operation).

        ``keep_transform`` preserves each object's world position (Blender's "Keep Transform").
        Skips parenting an object to itself. Returns the reparented objects.
        """
        import bpy

        out = []
        for o in (
            x for x in ptk.make_iterable(objects) if x is not None and x is not parent
        ):
            world = o.matrix_world.copy()
            o.parent = parent
            if keep_transform:
                o.matrix_world = world
            out.append(o)
        bpy.context.view_layer.update()
        return out
