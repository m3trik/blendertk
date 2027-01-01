# !/usr/bin/python
# coding=utf-8
"""The mirror image of objects as copies beside them: what ``EditUtils.mirror`` (Merge off) and
``EditUtils.mirror_instance`` make. Twin of mayatk's.
"""

from typing import Any, Callable, Dict, Iterable, Optional

from blendertk.core_utils._core_utils import CoreUtils
from blendertk.core_utils.fcurves import Fcurves
from blendertk.node_utils._node_utils import NodeUtils


class MirroredCopies:
    """Copies of objects, each the mirror image of its source: its points, its origin and its axes.

    A reflection turns a frame inside out, so a copy cannot take the source's world matrix ``W`` through the
    plane's ``R`` alone. It is flipped along its own axis too, ``R W S``, and so are its points: the two
    flips cancel in the matrix, and the copy stands in a plain frame that turns as the image of the source's
    does. Its own transform is its source's with a sign changed on some channels (:meth:`_lines`), exact at
    any pose and for the curves that key them; what is left of the plane is in its parent inverse. Only one
    under nothing has no such place, and takes the plane in its channels (:meth:`_take`).

    *linked* copies share their source's data, so its points cannot be flipped: the one that meets the plane
    has the negative scale instead, and those under it are plain copies.

    Parameters:
        axis_index: The mirror's axis, and the one each copy is flipped along.
        flip_mesh: ``flip_mesh(obj, axis_index)``, which mirrors the mesh of an object in its own space.
        linked: Share the sources' data.
        keys: Give each copy its source's keys, mirrored.
    """

    #: What can be flipped. A camera or a light looks along one axis, which a flip would turn.
    KINDS = ("MESH", "EMPTY", "CURVE", "SURFACE")

    #: The modifiers that shape a mesh by another object: by where it stands to its source, not to a copy.
    DEFORMERS = ("ARMATURE", "CURVE", "HOOK", "LATTICE", "MESH_DEFORM", "SHRINKWRAP", "SURFACE_DEFORM")

    #: The modifiers of an fcurve that play its values, mirrored with them, and add none of their own.
    _PLAY_ITS_VALUES = ("CYCLES", "STEPPED", "LIMITS")

    #: Each rotation by its mode, and where its delta is; an Euler's mode is its order.
    _ROTATIONS = {
        "QUATERNION": ("rotation_quaternion", "delta_rotation_quaternion"),
        "AXIS_ANGLE": ("rotation_axis_angle", None),
    }

    def __init__(self, axis_index: int, flip_mesh: Callable, linked: bool = False, keys: bool = False):
        self.axis = axis_index
        self.flip_mesh = flip_mesh
        self.linked = linked
        self.keys = keys
        self.left_out: Dict[str, str] = {}
        self._copies: Dict[Any, Any] = {}  # source: copy
        self._worlds: Dict[Any, Any] = {}  # source: where its copy stands
        self._actions: Dict[Any, Any] = {}  # a source's action: the copy of it the copies play

    # ------------------------------------------------------------------ public
    def make(self, objects: Iterable, reflections: Dict[Any, Any]) -> list:
        """Copy *objects*, each across the plane of the one in *reflections* it is, or is under.

        A copy goes under the copy of the nearest of *objects* over its source, else under its source's
        parent. The copies are answered in the order of *objects*.
        """
        objects = list(dict.fromkeys(objects))
        for obj in sorted(objects, key=lambda o: len(self._over(o))):
            kind = self._refused(obj)
            if kind:
                self.left_out[obj.name] = kind
                continue
            over = next((held for held in self._over(obj) if held in self._copies), None)
            top = next(held for held in (obj, *self._over(obj)) if held in reflections)
            self._copy(obj, over, reflections[top])
        self._work_by_copies()
        for action in {id(held): held for held in self._actions.values()}.values():
            for slot in [slot for slot in action.slots if not slot.users()]:
                action.slots.remove(slot)  # of an object that was not mirrored
        return [self._copies[obj] for obj in objects if obj in self._copies]

    def center_pivots(self) -> None:
        """Center the origin of each copy of a mesh, where nothing plays about it."""
        from blendertk.xform_utils._xform_utils import XformUtils

        XformUtils._center_if_still([copy for copy in self._copies.values() if copy.type == "MESH"])

    def replace_sources(self, tool: str) -> None:
        """Put each copy in its source's place: its name, and what else was under it, where it stands."""
        for obj in reversed(CoreUtils._editable(list(self._copies), tool)):
            copy, name = self._copies.pop(obj), obj.name
            for child in list(obj.children):
                NodeUtils._hang_under(child, copy)
            CoreUtils._delete_object(obj)
            copy.name = name

    def say(self, tool: str) -> None:
        """Print what was left out, by name, up to six."""
        if self.left_out:
            named = [f"{name} ({why})" for name, why in self.left_out.items()]
            more = f" and {len(named) - 6} more" if len(named) > 6 else ""
            print(f"[{tool}] Left out {', '.join(named[:6])}{more}.")

    # ---------------------------------------------------------------- one copy
    @staticmethod
    def _over(obj) -> list:
        """The objects over *obj*, the nearest first."""
        found = []
        while obj.parent is not None:
            obj = obj.parent
            found.append(obj)
        return found

    def _refused(self, obj) -> Optional[str]:
        """What *obj* is, where it cannot be mirrored."""
        if min(map(abs, NodeUtils._parent_space(obj).to_scale())) < 1e-9:
            return "under a scale of zero"
        if self.linked:
            return None
        if obj.type == "EMPTY" and obj.instance_type == "COLLECTION":
            return "a collection instance"
        return None if obj.type in self.KINDS else obj.type.replace("_", " ").lower()

    def _copy(self, obj, over, reflection) -> None:
        import blendertk as btk

        space = NodeUtils._parent_space(obj)  # what its own transform is in
        held = any(not c.mute for c in obj.constraints)
        copy = self._copies[obj] = obj.copy()
        copy.name = f"{obj.name}_mirror"
        btk.EditUtils._link_like(copy, obj)
        copy.animation_data_clear()
        copy.constraints.clear()
        if held:  # it stands where they hold its source
            copy.matrix_basis = space.inverted() @ obj.matrix_world
        deformers = [m for m in copy.modifiers if m.type in self.DEFORMERS]
        if deformers and not self.linked:
            copy.data = obj.data.copy()
            self._hold_shape(copy)
        for modifier in deformers:
            self.left_out[f"{obj.name}.{modifier.name}"] = modifier.type.replace("_", " ").lower()
            copy.modifiers.remove(modifier)
        if not self.linked:
            self._flip_data(obj, copy)

        world = reflection @ space @ copy.matrix_basis
        flip = self._flip()
        lines, solve = {}, {}
        if not (self.linked and over):
            lines = self._lines()
            self._apply(copy, lines)
        if obj.parent is None:
            solve = self._take(copy, reflection @ flip, lines)
        else:
            above = self._worlds[over] if over else space @ obj.matrix_parent_inverse.inverted_safe()
            if over:
                copy.parent = self._copies[over]
                copy.parent_type, copy.parent_bone = "OBJECT", ""
            placed = reflection @ space
            copy.matrix_parent_inverse = above.inverted() @ (placed @ flip if lines else placed)
        self._worlds[obj] = world if self.linked else world @ flip
        if self.keys:
            self._mirror_keys(obj, copy, lines, solve)

    def _flip(self):
        """The flip of a copy's own space, about its origin."""
        from mathutils import Matrix

        return Matrix.Diagonal([-1.0 if i == self.axis else 1.0 for i in range(3)] + [1.0])

    def _flip_data(self, obj, copy) -> None:
        """Give *copy* data of its own, mirrored in its own space; an Empty draws nothing to mirror."""
        if obj.type == "EMPTY":
            return
        if copy.data == obj.data:
            copy.data = obj.data.copy()
        data = copy.data
        shapes = data.shape_keys
        for held, source in ((data, obj.data), (shapes, obj.data.shape_keys)):
            if held is not None:
                held.animation_data_clear()
                if self.keys:
                    self._share_action(source, held)
        if obj.type == "MESH":
            self.flip_mesh(copy, self.axis)
            return
        data.transform(self._flip(), shape_keys=True)
        for spline in data.splines:
            for point in (*spline.bezier_points, *spline.points):
                point.tilt = -point.tilt

    def _hold_shape(self, copy) -> None:
        """Give the mesh of *copy*, each shape of it, the points its :attr:`DEFORMERS` give it where it stands."""
        import bpy
        from blendertk.anim_utils.deformation import Deformation

        if copy.type != "MESH":
            return
        stand = copy.copy()  # what is asked, one shape at a time
        mesh = stand.data = copy.data.copy()
        try:
            stand.shape_key_clear()
            for modifier in [m for m in stand.modifiers if m.type not in self.DEFORMERS]:
                stand.modifiers.remove(modifier)
            stand.hide_viewport = False
            bpy.context.scene.collection.objects.link(stand)
            shapes = copy.data.shape_keys
            for held in (copy.data.vertices, *(block.data for block in (shapes.key_blocks if shapes else ()))):
                values = [0.0] * (3 * len(held))
                held.foreach_get("co", values)
                mesh.vertices.foreach_set("co", values)
                mesh.update()
                bpy.context.view_layer.update()
                held.foreach_set("co", Deformation._mesh(stand)[0].ravel())
            copy.data.update()
        finally:
            bpy.data.objects.remove(stand)
            bpy.data.meshes.remove(mesh)

    def _work_by_copies(self) -> None:
        """Have each modifier of a copy that works by a mirrored object (a Boolean's cutter) work by the copy of
        it, as Blender's own duplicate does, and an Array of a flipped mesh go the other way."""
        for copy in self._copies.values():
            for modifier in copy.modifiers:
                for prop in modifier.bl_rna.properties:
                    if prop.type == "POINTER" and not prop.is_readonly:
                        by = self._copies.get(getattr(modifier, prop.identifier))
                        if by is not None:
                            setattr(modifier, prop.identifier, by)
                if modifier.type == "ARRAY" and not self.linked:
                    for offset in (modifier.constant_offset_displace, modifier.relative_offset_displace):
                        offset[self.axis] *= -1

    # ------------------------------------------------------------ the channels
    def _lines(self) -> dict:
        """``{(property, index): (sign, offset)}``: the channels under a flip along the axis. A length along
        it turns over, as does a turn about another."""
        lines = {}
        for i in range(3):
            if i == self.axis:
                names = [("location", i), ("delta_location", i)] + [("scale", i)] * self.linked
            else:
                names = [("rotation_euler", i), ("delta_rotation_euler", i), ("rotation_axis_angle", i + 1)]
                names += [("rotation_quaternion", i + 1), ("delta_rotation_quaternion", i + 1)]
            lines.update(dict.fromkeys(names, (-1, 0.0)))
        return lines

    @staticmethod
    def _apply(copy, lines) -> None:
        for (name, index), (sign, more) in lines.items():
            values = getattr(copy, name)
            values[index] = sign * values[index] + more

    def _take(self, copy, turn, lines) -> dict:
        """Take *copy*, under nothing, through *turn*, a rigid move of the world: by an offset in *lines*
        where it only shifts it, else answered as ``{property: values -> values}``, of a source's values,
        for the two that no sign states."""
        from mathutils import Euler, Matrix, Quaternion, Vector

        spin, shift = turn.to_3x3(), turn.translation
        if max(abs(spin[i][j] - (i == j)) for i in range(3) for j in range(3)) < 1e-6:
            sign, more = lines["location", self.axis]
            lines["location", self.axis] = (sign, more + shift[self.axis])
            copy.location[self.axis] += shift[self.axis]
            return {}
        mode, delta = copy.rotation_mode, copy.delta_location.copy()
        path, other = self._ROTATIONS.get(mode, ("rotation_euler", "delta_rotation_euler"))
        before = Matrix.Identity(3)  # its delta, which turns what its rotation gave
        if other == "delta_rotation_euler":
            before = Euler(copy.delta_rotation_euler, mode).to_matrix()
        elif other:
            before = copy.delta_rotation_quaternion.normalized().to_matrix()
        spun = before.transposed() @ spin @ before

        def lined(name, values):
            pairs = (lines.get((name, index), (1, 0)) for index in range(len(values)))
            return [sign * value + more for value, (sign, more) in zip(values, pairs)]

        def moved(values, _close=None):
            return list(spin @ (Vector(values) + delta) + shift - delta)

        def turned(values, close=None):
            if mode == "QUATERNION":
                return list(spun.to_quaternion() @ Quaternion(values))
            if mode == "AXIS_ANGLE":
                was = Quaternion(values[1:], values[0])
                axis, angle = (spun.to_quaternion() @ was).to_axis_angle()
                return [angle, *axis]
            return list((spun @ Euler(values, mode).to_matrix()).to_euler(mode, Euler(close or values, mode)))

        copy.location = moved(copy.location)
        setattr(copy, path, turned(getattr(copy, path)))
        return {
            "location": lambda values, close=None: moved(lined("location", values)),
            path: lambda values, close=None: turned(lined(path, values), close),
        }

    # ------------------------------------------------------------------- keys
    def _share_action(self, source, held) -> bool:
        """Have *held* play a copy of the action *source* plays, one for all that play it; whether one does."""
        action, slot = CoreUtils._animating(source.animation_data)
        if slot is None:
            return False
        if action not in self._actions:
            self._actions[action] = action.copy()
        motion = held.animation_data_create()
        motion.action = self._actions[action]
        motion.action_slot = motion.action.slots[slot.identifier]
        CoreUtils._own_action(held)  # another copy may play that slot, its channels mirrored otherwise
        return True

    def _mirror_keys(self, obj, copy, lines, solve) -> None:
        """Give *copy* the keys of *obj*, each channel mirrored as its value is.

        What else plays *obj* (a constraint, a driver, the NLA, noise on a curve) is named: the copy has
        none of it.
        """
        motion = obj.animation_data
        others = [c.name for c in obj.constraints if not c.mute]
        others += [d.data_path for d in motion.drivers] if motion else []
        others += [track.name for track in motion.nla_tracks if not track.mute] if motion else []
        if self._share_action(obj, copy):
            curves = CoreUtils.animating_fcurves(copy)
            for curve in [fc for fc in curves if fc.data_path.startswith("constraints[")]:
                CoreUtils.remove_animating_fcurve(copy, curve)  # it has none
            for curve in CoreUtils.animating_fcurves(copy):
                line = lines.get((curve.data_path, curve.array_index))
                if curve.data_path in solve or line is None:
                    continue
                Fcurves.map_values(curve, *line)
                others += [m.type for m in curve.modifiers if not m.mute and m.type not in self._PLAY_ITS_VALUES]
            for path, solved in solve.items():
                self._solve_keys(obj, copy, path, solved)
        if others:
            self.left_out[obj.name] = f"played by more than keys: {', '.join(dict.fromkeys(others))}"

    @staticmethod
    def _solve_keys(obj, copy, path, solved) -> None:
        """Key every channel of *path* on *copy* at each time one of the curves it has from *obj* has a key,
        by *solved*. A handle placed by hand was of the old curve: it is automatic now."""
        curves = {fc.array_index: fc for fc in CoreUtils.animating_fcurves(copy) if fc.data_path == path}
        if not curves:
            return
        kinds, rows, close = {}, [], None
        for curve in curves.values():
            for key in curve.keyframe_points:
                kinds.setdefault(key.co.x, (key.interpolation, key.handle_left_type, key.handle_right_type))
        for time in sorted(kinds):
            values = [curves[i].evaluate(time) if i in curves else v for i, v in enumerate(getattr(obj, path))]
            close = solved(values, close)
            rows.append((time, close))
        for curve in curves.values():
            CoreUtils.remove_animating_fcurve(copy, curve)
        stands = list(getattr(copy, path))
        for time, values in rows:
            setattr(copy, path, values)
            copy.keyframe_insert(path, frame=time)
        setattr(copy, path, stands)
        for curve in CoreUtils.animating_fcurves(copy):
            if curve.data_path == path:
                for key in curve.keyframe_points:
                    key.interpolation, *sides = kinds[key.co.x]
                    key.handle_left_type, key.handle_right_type = (
                        "AUTO" if side in ("FREE", "ALIGNED") else side for side in sides
                    )
                curve.update()
