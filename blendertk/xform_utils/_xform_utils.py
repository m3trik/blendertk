# !/usr/bin/python
# coding=utf-8
"""Transform utilities — object-level transform ops (world bbox, freeze, drop-to-grid,
match-scale, move-to).

These operate on object transforms via ``bpy.data`` / object operators (no VIEW_3D context),
so unlike component selection they are **headless-testable**. Mirrors mayatk's ``xform_utils``
public names (``btk.freeze_transforms`` ↔ ``mtk.freeze_transforms``, etc.).

``import bpy`` / ``mathutils`` are deferred into call bodies (no import side effects).
"""

from contextlib import contextmanager
from typing import List

import pythontk as ptk

from blendertk.core_utils._core_utils import (
    CoreUtils,
)  # shared OBJECT-mode guard + window-independent selection read


# Custom-prop keys freeze_transforms stamps so restore_transforms can un-freeze
# (the Blender analog of mayatk's ``original_{T,R,S}_bake`` attributes).
# ``prefix`` mirrors mayatk's: the default is the user-facing freeze history,
# and a tool that re-bases a local frame for its own bookkeeping stamps under
# its own prefix so the two never compose (see the auto-instancer).
_DEFAULT_BAKE_PREFIX = "btk"
_BAKE_T, _BAKE_R, _BAKE_S = (
    f"{_DEFAULT_BAKE_PREFIX}_{channel}_bake" for channel in "TRS"
)


_ORIGIN_MODES = {
    "object": ("ORIGIN_GEOMETRY", "BOUNDS"),  # bbox center
    "median": ("ORIGIN_GEOMETRY", "MEDIAN"),  # geometry median
    "component": ("ORIGIN_GEOMETRY", "MEDIAN"),  # Maya "component" ~= median
}


# aim/up world-vector -> Blender track-axis tokens for ``Vector.to_track_quat``.
_TRACK_AXIS = {
    (1, 0, 0): "X",
    (-1, 0, 0): "-X",
    (0, 1, 0): "Y",
    (0, -1, 0): "-Y",
    (0, 0, 1): "Z",
    (0, 0, -1): "-Z",
}


class _XformUtilsInternal(object):
    """Internal helpers for XformUtils."""

    @staticmethod
    def _bake_keys(prefix=_DEFAULT_BAKE_PREFIX):
        """``(T, R, S)`` custom-prop key triple for *prefix* (mirror of
        mayatk's ``_XformUtilsInternal._bake_attr_names``)."""
        return f"{prefix}_T_bake", f"{prefix}_R_bake", f"{prefix}_S_bake"

    @staticmethod
    def _movable(objects, tool) -> list:
        """Those of *objects* that may move. One whose location is locked, on any axis, or that
        something but its own keys places (a constraint, a driver) and would put back, is left
        out, and *tool* says so (mirror of mayatk's ``_movable``); so is one a library holds."""

        def is_placed(obj) -> bool:
            drivers = obj.animation_data.drivers if obj.animation_data else ()
            return "location" in _XformUtilsInternal._constrained(obj) or any(
                driver.data_path == "location" for driver in drivers
            )

        objects = CoreUtils._editable([o for o in ptk.make_iterable(objects) if o], tool)
        for is_held, why in (
            (lambda obj: any(obj.lock_location), "is locked"),
            (is_placed, "is played by a constraint or a driver"),
        ):
            held = [o for o in objects if is_held(o)]
            if held:
                print(f"[{tool}] Skipped {', '.join(o.name for o in held)}: the location {why}.")
            objects = [o for o in objects if o not in held]
        return objects

    @staticmethod
    def _nla_fcurves(owner) -> list:
        """The curves of the strips *owner*'s NLA plays."""
        return [fc for _strip, fc in CoreUtils._nla_fcurves(owner)]

    @classmethod
    def _playing(cls, obj) -> list:
        """The drivers and the curves that play on *obj*, its NLA's too."""
        drivers = list(obj.animation_data.drivers) if obj.animation_data else []
        return [*drivers, *CoreUtils.animating_fcurves(obj), *cls._nla_fcurves(obj)]

    @staticmethod
    def _varies(fc) -> bool:
        """Whether *fc* is a driver, or a curve whose value changes."""
        values = [k.co[1] for k in fc.keyframe_points]
        return bool(fc.driver or not values or max(values) - min(values) > 1e-6)

    @classmethod
    def _freezable(cls, objects, frozen, tool="freeze_transforms", shifts=False) -> list:
        """Those of *objects* whose *frozen* channels (a flag each for location, rotation, scale) hold still.

        A freeze writes them into the mesh once, for every frame: keys, a driver, the NLA or a live
        constraint would play them over it again. So would a turn or a size that changes inside a frozen
        channel: about the world's center, or along other axes. Such an object is left out, and *tool*
        says so, as mayatk's ``preserve`` does. With *shifts* the tool moves the keys of a location along, so
        those hold nothing.
        """
        first = frozen.index(True)
        kept = []
        for obj in objects:
            follows = [fc for fc in CoreUtils.animating_fcurves(obj) if fc.data_path == "location"] if shifts else []
            for fc in cls._playing(obj):
                name = fc.data_path.partition("_")[0]
                channel = cls._CHANNELS.index(name) if name in cls._CHANNELS else -1
                if channel >= first and (frozen[channel] or cls._varies(fc)) and fc not in follows:
                    print(f"XformUtils.{tool}: skipping {obj.name}: its {name} is keyed or driven.")
                    break
            else:
                held = [n for n in cls._constrained(obj) if cls._CHANNELS.index(n) >= first]
                if held:
                    print(f"XformUtils.{tool}: skipping {obj.name}: a constraint holds its {held[0]}.")
                else:
                    kept.append(obj)
        return kept

    #: The channels of a transform, from the outermost in, as the paths of their curves begin.
    _CHANNELS = ("location", "rotation", "scale")

    #: What a constraint places, by its type; any other than these places all of them. *Child Of* is a
    #: parent: what it adds stands outside the object's own channels.
    _PLACES = {
        "CHILD_OF": (),
        **dict.fromkeys(("COPY_LOCATION", "LIMIT_LOCATION", "LIMIT_DISTANCE"), ("location",)),
        **dict.fromkeys(("COPY_ROTATION", "LIMIT_ROTATION", "TRACK_TO", "DAMPED_TRACK", "LOCKED_TRACK"), ("rotation",)),
        **dict.fromkeys(("COPY_SCALE", "LIMIT_SCALE", "MAINTAIN_VOLUME"), ("scale",)),
    }

    @classmethod
    def placed_by(cls, con) -> tuple:
        """The channels (``location``, ``rotation``, ``scale``) the constraint *con* places what it holds by."""
        return cls._PLACES.get(con.type, cls._CHANNELS)

    @classmethod
    def _constrained(cls, obj) -> list:
        """The channels of *obj* that its live constraints place, from the outermost in."""
        placed = {name for con in obj.constraints if con.enabled and con.is_valid for name in cls.placed_by(con)}
        return [name for name in cls._CHANNELS if name in placed]

    @classmethod
    def _plays_about(cls, obj) -> bool:
        """Whether something acts on *obj* about its origin: a live constraint, a turn or a size that changes.
        Its points move as the origin does."""
        names = {fc.data_path.partition("_")[0] for fc in cls._playing(obj) if cls._varies(fc)}
        return bool(cls._constrained(obj) or names.intersection(cls._CHANNELS[1:]))

    @classmethod
    def _stays_put(cls, obj) -> bool:
        """Whether *obj* stays where a tool puts it: it is this file's own, and nothing locks, places or plays
        its transform."""
        locked = (*obj.lock_location, *obj.lock_rotation, *obj.lock_scale)
        held = any(con.enabled and con.is_valid for con in obj.constraints)
        played = {fc.data_path.partition("_")[0] for fc in cls._playing(obj)}
        return obj.is_editable and not (any(locked) or held or played.intersection(cls._CHANNELS))

    @staticmethod
    def _of_one_mesh():
        """What answers the objects that draw the data of one given: itself and its linked duplicates."""
        import bpy

        sharing = {}
        for other in bpy.data.objects:
            sharing.setdefault(other.data, []).append(other)
        return lambda obj: sharing[obj.data] if obj.data else [obj]

    @staticmethod
    @contextmanager
    def _children_staying(parents, moved):
        """What hangs under *parents* stands where it stood once the body changed the transforms of those.

        An operator that does writes the place of a child into its own channels: a shear is lost, and its keys
        play from elsewhere. They are as they were, and what stands between it and its parent takes the matrix
        *moved* answers for that parent. A bone, a vertex or a curve gives a child a place of its own: an empty
        hung the same way tells it, before and after.
        """
        import bpy
        from mathutils import Matrix

        hung = {
            child: (child.matrix_parent_inverse.copy(), {name: tuple(getattr(child, name)) for name in CoreUtils._TRANSFORM})
            for child in bpy.data.objects
            if child.parent in parents
        }
        tells = {}
        try:
            for child in hung:
                if child.parent_type in ("OBJECT", "ARMATURE", "LATTICE") and child.parent.type != "CURVE":
                    continue
                tells[child] = empty = bpy.data.objects.new("hung", None)
                bpy.context.scene.collection.objects.link(empty)
                empty.parent, empty.parent_type = child.parent, child.parent_type
                empty.parent_bone, empty.parent_vertices = child.parent_bone, child.parent_vertices
            layer = CoreUtils._active_view_layer()
            if tells:
                layer.update()
            stood = {child: empty.matrix_world.copy() for child, empty in tells.items()}
            yield
            for child, (inverse, channels) in hung.items():
                if child not in tells:
                    child.matrix_parent_inverse = moved(child.parent) @ inverse
                for name, value in channels.items():
                    setattr(child, name, value)
            for empty in tells.values():  # a child too: the operator wrote it
                empty.matrix_parent_inverse = empty.matrix_basis = Matrix()
            if tells:
                layer.update()
            for child, empty in tells.items():
                child.matrix_parent_inverse = empty.matrix_world.inverted_safe() @ stood[child] @ hung[child][0]
        finally:
            bpy.data.batch_remove(list(tells.values()))

    @classmethod
    def _shift_keyed_location(cls, obj, moved):
        """Moves the keys of *obj*'s location by *moved*, or they would put it back at the next frame. An action
        others play is copied first."""
        import blendertk as btk

        def keyed() -> list:
            return [fc for fc in CoreUtils.animating_fcurves(obj) if fc.data_path == "location"]

        if moved.length and keyed():
            CoreUtils._own_action(obj)
            btk.AnimUtils.shift_key_values(
                {fc: [(key.co[0], moved[fc.array_index]) for key in fc.keyframe_points] for fc in keyed()}
            )

    @staticmethod
    def _by_depth(objects) -> list:
        """*objects* in lists, each parent in an earlier one than what is under it."""
        rows = {}
        for obj in objects:
            depth, over = 0, obj.parent
            while over:
                depth, over = depth + 1, over.parent
            rows.setdefault(depth, []).append(obj)
        return [rows[depth] for depth in sorted(rows)]

    @classmethod
    def _move_origins(cls, objects, tool, move) -> list:
        """Runs *move*, an ``origin_set`` of what is selected, on those of *objects* whose origin can move, and
        answers them, selected.

        Their linked duplicates have the new origin too, since the mesh is theirs: each is moved so that its
        points stay, as does what is under any of them, and *tool* names one not given whose points move even
        so, since something acts about its origin. The keys of a location take what is written over them. One
        whose location, or a duplicate's, a driver or the NLA plays is left out, and *tool* says so; so is one
        too flat to tell where its duplicates go. A stored location goes: it was of the old origin.
        """
        from mathutils import Matrix

        of_one_mesh = cls._of_one_mesh()

        def names(those) -> str:
            return ", ".join(obj.name for obj in those)

        def is_held(obj) -> bool:
            drivers = obj.animation_data.drivers if obj.animation_data else ()
            return any(fc.data_path == "location" for fc in (*drivers, *cls._nla_fcurves(obj)))

        held = [obj for obj in objects if any(map(is_held, of_one_mesh(obj)))]
        if held:
            print(f"[{tool}] Skipped {names(held)}: a driver or the NLA plays the location, or a linked duplicate's.")
        with CoreUtils._operating_on([o for o in objects if o not in held], tool) as taken:
            # The operator moves one object of each mesh; the others follow from what it did there.
            leads = {obj.data or obj: obj for obj in sorted(reversed(taken), key=CoreUtils._is_flat, reverse=True)}
            flat = [o for o in taken if CoreUtils._is_flat(leads[o.data or o]) and len(of_one_mesh(o)) > 1]
            if flat:
                print(f"[{tool}] Skipped {names(flat)}: a scale is zero, so where a linked duplicate goes is unknown.")
            taken = [obj for obj in taken if obj not in flat]
            along = {other for obj in taken for other in of_one_mesh(obj) if other not in taken and cls._plays_about(other)}
            if along:
                print(f"[{tool}] Moves {names(along)} too: a linked duplicate, played about the origin it shares.")
            # What is under another goes first, measured from a parent that stands.
            for row in reversed(cls._by_depth([obj for obj in leads.values() if obj not in flat])):
                was = {other: other.location.copy() for obj in row for other in of_one_mesh(obj)}
                steps = {}  # how far each origin went, in the space of its own points
                CoreUtils.select(row)
                with cls._children_staying(was, lambda over: Matrix.Translation(-steps[over.data or over])):
                    move()
                    for obj in row:
                        steps[obj.data or obj] = obj.matrix_basis.to_3x3().inverted_safe() @ (obj.location - was[obj])
                for obj, before in was.items():
                    if obj not in row or obj.parent in was:
                        obj.location = before + obj.matrix_basis.to_3x3() @ steps[obj.data or obj]
                    cls._shift_keyed_location(obj, obj.location - before)
                cls._invalidate_location_bake(list(was))
                CoreUtils._active_view_layer().update()
            if taken:
                CoreUtils.select(taken)
        return taken

    @classmethod
    def _center_if_still(cls, objects, mode="object"):
        """:meth:`XformUtils.center_pivot` of what a tool made, as a step beside its work -- mirror of mayatk's.

        Not of one whose points would move, or a linked duplicate's (:meth:`_plays_about`).
        """
        of_one_mesh = cls._of_one_mesh()
        still = [obj for obj in objects if not any(map(cls._plays_about, of_one_mesh(obj)))]
        XformUtils.center_pivot(still, mode=mode)

    @staticmethod
    def _is_multi_user(obj):
        """Whether ``obj``'s data is shared with another OBJECT (a linked duplicate).

        Delegates the count to ``NodeUtils``' canonical object-user tally, which
        deliberately ignores fake users and non-object references that ``data.users``
        would inflate (they don't block a bake).
        """
        from blendertk.node_utils._node_utils import _NodeUtilsInternal

        data = getattr(obj, "data", None)
        return data is not None and _NodeUtilsInternal._object_users(data) > 1

    @staticmethod
    def _combined_bbox(objects):
        from mathutils import Vector

        boxes = [XformUtils.get_world_bbox(o) for o in objects]
        mn = Vector(tuple(min(b[0][i] for b in boxes) for i in range(3)))
        mx = Vector(tuple(max(b[1][i] for b in boxes) for i in range(3)))
        return mn, mx

    @staticmethod
    def _pivot_point(objects, pivot):
        """The world point *pivot* names for *objects* (``move_to``): their
        origins' mean for ``"object"``, the world origin, the 3D cursor for
        ``"manip"``, else a point of their combined bounding box -- its center,
        or an extent key's face (the center on the other two axes), as mayatk's
        ``move_to`` resolves them."""
        from mathutils import Vector

        if pivot == "object":
            locs = [o.matrix_world.translation for o in objects]
            return sum(locs, Vector((0.0, 0.0, 0.0))) / len(locs)
        if pivot == "world":
            return Vector((0.0, 0.0, 0.0))
        if pivot == "manip":
            import bpy

            return bpy.context.scene.cursor.location.copy()
        mn, mx = _XformUtilsInternal._combined_bbox(objects)
        point = (mn + mx) / 2.0  # bounding-box center
        if pivot in ("xmin", "xmax", "ymin", "ymax", "zmin", "zmax"):
            axis = "xyz".index(pivot[0])
            point[axis] = (mn if pivot.endswith("min") else mx)[axis]
        return point

    @staticmethod
    def _store_bakes(obj, location, rotation, scale, prefix=_DEFAULT_BAKE_PREFIX):
        """Record the pre-freeze local channels, composing with any existing bake (the
        cumulative freeze/unfreeze contract: repeated freeze+transform cycles compose,
        one restore returns the full history — T adds, R quaternion-composes, S multiplies)."""
        from mathutils import Quaternion, Vector

        bake_t, bake_r, bake_s = _XformUtilsInternal._bake_keys(prefix)
        loc, rot, scl = obj.matrix_basis.decompose()
        if location:
            prior = Vector(obj.get(bake_t, (0.0, 0.0, 0.0)))
            obj[bake_t] = list(prior + loc)
        if rotation:
            prior = Quaternion(obj.get(bake_r, (1.0, 0.0, 0.0, 0.0)))
            obj[bake_r] = list(prior @ rot)
        if scale:
            prior = Vector(obj.get(bake_s, (1.0, 1.0, 1.0)))
            obj[bake_s] = [prior[i] * scl[i] for i in range(3)]

    @staticmethod
    def _invalidate_location_bake(objects, prefix=_DEFAULT_BAKE_PREFIX):
        """Drop any stored freeze-*location* bake on *objects*.

        Blender's origin IS the translate reference, so ANY origin move
        (``origin_set`` in all its forms) invalidates a stored location bake —
        leaving it would make a later ``restore_transforms`` double-apply the
        translation. Rotation/scale bakes are unaffected. Every origin-moving
        path must come through here; that is the whole reason it is a helper
        rather than three lines inlined in ``center_pivot``.
        """
        bake_t = _XformUtilsInternal._bake_keys(prefix)[0]
        for obj in ptk.make_iterable(objects):
            if obj is not None and bake_t in obj:
                del obj[bake_t]

    @staticmethod
    def _connected_edge_sets(edges):
        """Group ``edges`` into connected sets (those that share a vert)."""
        return ptk.IterUtils.group_by_shared(edges, lambda e: e.verts)

    @staticmethod
    def _as_point(value):
        """Coerce an object / Vector / 3-sequence to a world-space ``Vector`` position."""
        from mathutils import Vector

        if hasattr(value, "matrix_world"):
            return value.matrix_world.translation.copy()
        return Vector(tuple(value))

    @staticmethod
    def _corner_keys(me):
        """One key per corner of mesh *me*: its face and vertex, as one integer.

        ``transform_apply`` reverses each face's corner order on a mirrored mesh,
        so a corner index does not name the same corner before and after it.
        """
        import numpy as np

        verts = np.empty(len(me.loops), dtype=np.int64)
        me.loops.foreach_get("vertex_index", verts)
        totals = np.empty(len(me.polygons), dtype=np.int64)
        me.polygons.foreach_get("loop_total", totals)
        # Blender stores a face's corners contiguously, in face order.
        faces = np.repeat(np.arange(len(me.polygons), dtype=np.int64), totals)
        return faces * len(me.vertices) + verts

    @staticmethod
    def _hold_custom_normals(objects):
        """``{mesh object: (corner keys, world normals)}`` for every mesh among
        *objects* with custom normals: what :meth:`_put_custom_normals` puts back.

        ``transform_apply`` turns them (measured: a plain scaleX -1 turned 24 of
        a cylinder's 80 corners up to 37 degrees; a non-uniform scale 40, up to
        55), while auto normals follow the geometry by themselves.
        """
        import numpy as np

        held = {}
        for obj in objects:
            me = obj.data if obj.type == "MESH" else None
            if me is None or not me.has_custom_normals:
                continue
            local = np.empty(len(me.loops) * 3, dtype=np.float32)
            me.corner_normals.foreach_get("vector", local)
            # A normal goes to world space by the inverse transpose.
            nm = np.array(obj.matrix_world.to_3x3().inverted_safe().transposed())
            held[obj] = (
                _XformUtilsInternal._corner_keys(me),
                local.reshape(-1, 3).astype(np.float64) @ nm.T,
            )
        return held

    @staticmethod
    def _put_custom_normals(held):
        """Re-set each held mesh's custom normals so every corner points the way
        it did in world space (see :meth:`_hold_custom_normals`)."""
        import bpy
        import numpy as np

        if not held:
            return
        bpy.context.view_layer.update()  # the applied objects' matrix_world
        for obj, (keys, world) in held.items():
            me = obj.data
            corners = np.empty_like(world)
            # The same (face, vertex) corner, wherever the apply moved it to.
            corners[np.argsort(_XformUtilsInternal._corner_keys(me), kind="stable")] = (
                world[np.argsort(keys, kind="stable")]
            )
            # Back to object space: the inverse of the normal matrix, M^T.
            local = corners @ np.array(obj.matrix_world.to_3x3())
            lengths = np.linalg.norm(local, axis=1, keepdims=True)
            local /= np.where(lengths > 1e-12, lengths, 1.0)
            me.normals_split_custom_set(local)


class XformUtils(_XformUtilsInternal):
    """Namespace mirror of mayatk's ``XformUtils`` (helpers also exposed module-level)."""

    @staticmethod
    @contextmanager
    def at_rest():
        """The file posed as it rests for the block, then the frame it stood at put back -- mirror of mayatk's.

        The scene's first frame (``frame_start``, the range an export reads),
        whatever frame the file was saved on: a lightmap bake renders there and
        its record is read there, and an export writes its rest transforms
        there. Nested, it stays put. As a decorator it brackets each call. What a
        person set and did not key is as they left it after, whatever the block
        plays (:meth:`CoreUtils.preserved_unkeyed`).

        A playing timeline is left playing, unlike mayatk's, which stops it:
        Blender steps playback only on its window manager's timer events, which
        it never handles while a Python call runs, so no frame moves in the
        block, and playback goes on from the frame put back.
        """
        import bpy

        scene = bpy.context.scene
        if scene is None:
            yield
            return
        now, sub = scene.frame_current, scene.frame_subframe
        rest = scene.frame_start
        with CoreUtils.preserved_unkeyed():
            if now == rest and not sub:
                yield
                return
            CoreUtils.frame_player(scene)(rest)
            try:
                yield
            finally:
                CoreUtils.frame_player(scene)(now, sub)

    #: The channels whose animation moves an object, and everything parented to it.
    MOVING_CHANNELS = frozenset(
        (
            "location", "rotation_euler", "rotation_quaternion", "rotation_axis_angle", "scale",
            "delta_location", "delta_rotation_euler", "delta_rotation_quaternion", "delta_scale",
        )
    )

    @staticmethod
    def moving(objects=None) -> List[str]:
        """The objects among *objects* the file's animation moves, by name -- mirror of mayatk's.

        One moves where it or anything it hangs under is moved -- an object, or
        the bone it is parented to and the bones over that: a channel of
        :attr:`MOVING_CHANNELS` animated by a curve whose value changes (its
        action's, through the slot that animates it, or an NLA strip's), or
        driven, or an enabled constraint; or where its mesh is deformed under
        it: its shape keys or a modifier's settings animated, or a modifier's
        object moving (an armature, or any of its bones; a hook, a lattice). An
        ``ArticulatedRig``'s parts hang on driven bones, so each moves. What a
        lightmap bake leaves out: a map baked in one pose is wrong in every
        other, so a moving part is lit by the room's probe instead.

        Parameters:
            objects: Objects or names. ``None``: every mesh object in the scene.
        """
        import bpy

        if objects is None:
            pool = [o for o in bpy.context.scene.objects if o.type == "MESH"]
        else:
            pool = [o for o in CoreUtils.get_objects(objects) if o is not None]
        read, driven = {}, {}

        def curves(owner) -> list:
            # The drivers, the action through its slot (the kernel's reader), and each playing NLA strip's.
            key = owner.as_pointer()
            if key not in read:
                ad = getattr(owner, "animation_data", None)
                found = [] if ad is None else list(ad.drivers) + CoreUtils.animating_fcurves(owner)
                read[key] = found + _XformUtilsInternal._nla_fcurves(owner)
            return read[key]

        def animated(owner, prefix="", channels=XformUtils.MOVING_CHANNELS) -> bool:
            # A curve under *prefix* on one of *channels* (``None``: any) whose value changes, or a driver.
            for fc in curves(owner):
                path = fc.data_path
                if not path.startswith(prefix):
                    continue
                if channels is not None and path.rpartition(".")[2] not in channels:
                    continue
                if _XformUtilsInternal._varies(fc):
                    return True
            return False

        def drives(obj) -> bool:
            key = obj.as_pointer()
            if key not in driven:
                driven[key] = any(c.enabled for c in obj.constraints) or animated(obj)
            return driven[key]

        def bone_moves(rig, bone) -> bool:
            # The pose bone, or a bone it hangs under: animated, driven or constrained.
            while bone is not None:
                key = (rig.as_pointer(), bone.name)
                if key not in driven:
                    prefix = f'pose.bones["{bpy.utils.escape_identifier(bone.name)}"].'
                    driven[key] = any(c.enabled for c in bone.constraints) or animated(rig, prefix)
                if driven[key]:
                    return True
                bone = bone.parent
            return False

        def carried(obj) -> bool:
            while obj is not None:
                if drives(obj):
                    return True
                parent = obj.parent
                if parent is not None and obj.parent_type == "BONE" and parent.pose is not None:
                    bone = parent.pose.bones.get(obj.parent_bone)
                    if bone is not None and bone_moves(parent, bone):
                        return True
                obj = parent
            return False

        def deformed(obj) -> bool:
            keys = getattr(getattr(obj, "data", None), "shape_keys", None)
            if keys is not None and animated(keys, channels=None):
                return True
            if animated(obj, "modifiers[", channels=None):
                return True
            for modifier in obj.modifiers:
                rig = getattr(modifier, "object", None)
                if rig is None:
                    continue
                if carried(rig) or (rig.pose is not None and any(bone_moves(rig, b) for b in rig.pose.bones)):
                    return True
            return False

        return [obj.name for obj in pool if carried(obj) or deformed(obj)]


    @staticmethod
    def get_world_bbox(obj):
        """Return ``(min, max)`` ``Vector``s of ``obj``'s bounding box in world space."""
        from mathutils import Vector

        corners = [obj.matrix_world @ Vector(c) for c in obj.bound_box]
        mn = Vector(tuple(min(c[i] for c in corners) for i in range(3)))
        mx = Vector(tuple(max(c[i] for c in corners) for i in range(3)))
        return mn, mx

    #: The object types Freeze's "Center Pivot: All" re-centers (geometry).
    _GEOMETRY_TYPES = frozenset({"MESH", "CURVE", "SURFACE", "FONT", "META"})

    @staticmethod
    @CoreUtils.undoable
    def freeze_transforms(
        objects,
        location=None,
        rotation=None,
        scale=None,
        store=True,
        instance_strategy="skip",
        *,
        translate=None,
        rotate=None,
        center_pivot=0,
        freeze_children=False,
        force=True,
        delete_history=False,
        connection_strategy="preserve",
        from_channel_box=False,
    ):
        """Freeze: apply (bake) channels into the object data -- Blender's
        ``transform_apply`` (:meth:`_freeze_channels`), with mayatk's
        ``freeze_transforms`` keywords and its channel rule (``makeIdentity``'s):
        with no channel named the whole transform is frozen, and a named channel
        excludes the others (``rotate=True`` freezes rotation only; a lone
        ``translate=False`` names a channel and freezes nothing). ``translate`` /
        ``rotate`` name ``location`` / ``rotation``; ``freeze_children`` extends the
        freeze to every descendant; ``center_pivot`` (0 none, 1 meshes, 2 all
        geometry; ``True`` is 2) re-centers the frozen objects' origins on their
        bounding boxes afterwards. ``store`` stamps the pre-freeze channels for
        :func:`restore_transforms`; ``instance_strategy`` is the linked-data policy
        (``skip`` / ``preserve`` / ``uninstance``). ``force``, ``delete_history``,
        ``connection_strategy`` and ``from_channel_box`` are Maya's (locked
        channels, construction history, driven channels, the channel box): accepted
        for the shared call and ignored. An object whose channels are keyed or driven
        is left out and named, whatever the strategy: Maya's default. One undo step.

        Returns the objects actually baked -- empty when everything was skipped.
        """
        named = (
            location if translate is None else translate,
            rotation if rotate is None else rotate,
            scale,
        )
        if all(channel is None for channel in named):  # none named: the whole transform
            named = (True, True, True)
        location, rotation, scale = (bool(channel) for channel in named)
        objects = [o for o in ptk.make_iterable(objects) if o]
        if freeze_children:  # descendants too, de-duplicated, order kept
            objects = list(
                dict.fromkeys(objects + [c for o in objects for c in o.children_recursive])
            )
        baked = XformUtils._freeze_channels(
            objects,
            location=location,
            rotation=rotation,
            scale=scale,
            store=store,
            instance_strategy=instance_strategy,
        )
        mode = 2 if center_pivot is True else int(center_pivot or 0)
        if mode and baked:  # after the bake: the origin is Blender's one pivot
            targets = [
                o
                for o in baked
                if (o.type == "MESH" if mode == 1 else o.type in XformUtils._GEOMETRY_TYPES)
            ]
            if targets:
                XformUtils.center_pivot(targets, mode="object")
        return baked

    @staticmethod
    @CoreUtils._object_mode
    def _freeze_channels(
        objects,
        location=True,
        rotation=False,
        scale=True,
        store=True,
        instance_strategy="skip",
    ):
        """Apply (bake) the given transform channels into the object data — Blender's
        ``transform_apply`` (mirror of ``mtk.freeze_transforms``). ``store`` stamps the
        pre-freeze channels as custom props so :func:`restore_transforms` can un-freeze.

        ``instance_strategy`` decides what happens to multi-user (linked) objects —
        a bake into shared data would rewrite every linked duplicate's geometry, and
        ``transform_apply`` refuses it outright:

        - ``"skip"`` (default): skipped in place with a message; the rest of the
          batch still bakes (matching mayatk's twin).
        - ``"preserve"``: each group's first targeted member is baked via
          ``NodeUtils._preserved_instances`` — data sharing and every member's
          world geometry survive; sibling matrices are rewritten with the
          compensating delta (so only the operated member ends identity).
        - ``"uninstance"``: break the links first (``NodeUtils.uninstance``),
          then bake every object normally.

        Returns the objects actually baked (mirroring :func:`restore_transforms`) —
        empty when everything was skipped, which is the only way a caller can tell a
        fully-skipped multi-user batch from a successful one.
        """
        import bpy

        if not (location or rotation or scale):
            return []  # nothing to bake (transform_apply with all channels off is a no-op/error)
        objects = [o for o in ptk.make_iterable(objects) if o]
        if not objects:
            return []

        inst_strategy = (instance_strategy or "skip").lower()
        valid_inst_strategies = {"skip", "preserve", "uninstance"}
        if inst_strategy not in valid_inst_strategies:
            raise ValueError(
                f"Invalid instance_strategy '{instance_strategy}'. "
                f"Valid options: {sorted(valid_inst_strategies)}"
            )

        if inst_strategy != "skip":
            multi = [o for o in objects if _XformUtilsInternal._is_multi_user(o)]
            if multi:
                # Local import: node_utils imports XformUtils for its freeze
                # option, so a module-level import here would be circular.
                from blendertk.node_utils._node_utils import NodeUtils

                if inst_strategy == "uninstance":
                    NodeUtils.uninstance(multi)
                else:  # preserve — re-enter with each group's master forked;
                    # the CM restores siblings (compensated) on exit.
                    with NodeUtils._preserved_instances(objects, quiet=False) as ctx:
                        return XformUtils._freeze_channels(
                            ctx.objects,
                            location=location,
                            rotation=rotation,
                            scale=scale,
                            store=store,
                            instance_strategy="skip",
                        )

        shared = [o for o in objects if _XformUtilsInternal._is_multi_user(o)]
        if shared:
            names = ", ".join(o.name for o in shared)
            print(
                f"XformUtils.freeze_transforms: skipping {len(shared)} multi-user "
                f"object(s) ({names}) — use NodeUtils.uninstance(objs, freeze=True) "
                f"to break the link and bake in one step."
            )
            objects = [o for o in objects if o not in shared]
            if not objects:
                return []

        objects = _XformUtilsInternal._freezable(objects, (location, rotation, scale))
        with CoreUtils._operating_on(objects, "freeze_transforms") as objects:
            if not objects:
                return []
            snapshots = []  # prior bake values (read pre-store) so a failed apply leaves no orphaned bakes
            for o in objects if store else ():
                snapshots.append(
                    (
                        o,
                        {
                            k: (list(o[k]) if k in o else None)
                            for k in (_BAKE_T, _BAKE_R, _BAKE_S)
                        },
                    )
                )
                _XformUtilsInternal._store_bakes(o, location, rotation, scale)
            # A location-only apply leaves every normal alone.
            held = (
                _XformUtilsInternal._hold_custom_normals(objects)
                if (rotation or scale)
                else {}
            )
            baked = set()
            try:
                for row in _XformUtilsInternal._by_depth(objects):
                    was = {o: o.matrix_basis.copy() for o in row}
                    CoreUtils.select(row)
                    with _XformUtilsInternal._children_staying(was, lambda o: o.matrix_basis.inverted_safe() @ was[o]):
                        bpy.ops.object.transform_apply(location=location, rotation=rotation, scale=scale)
                    baked.update(row)
                CoreUtils.select(objects)
            except Exception:  # e.g. "Cannot apply to a multi user" — undo the just-stamped bakes and re-raise
                for o, snap in snapshots:
                    for k, prev in snap.items() if o not in baked else ():
                        if prev is None:
                            if k in o:
                                del o[k]
                        else:
                            o[k] = prev
                raise
            _XformUtilsInternal._put_custom_normals(held)
            return objects

    @staticmethod
    @CoreUtils.undoable
    @CoreUtils._object_mode
    def restore_transforms(
        objects,
        delete_attrs=True,
        channels=None,
        traverse=False,
        prefix=_DEFAULT_BAKE_PREFIX,
    ):
        """Un-freeze: compose the stored pre-freeze channels back into the local transform
        (``new local C = stored C ∘ current C``) and counter-shift the geometry so the world
        position is preserved — mirror of ``mtk.restore_transforms``. Bakes are stamped by
        :func:`freeze_transforms`. ``channels`` optionally restricts the restore to a subset
        of ``{"translate", "rotate", "scale"}`` (unlisted channels keep their bake history for
        later calls); ``traverse`` also restores every descendant, parents first — mirror of
        ``mtk.restore_transforms(traverse=True)``. ``prefix`` selects which bake history to
        consume (default: the user-facing freeze). Returns the objects restored.

        Instancing-safe: an object whose data is shared with another object is
        SKIPPED (named on stdout) and keeps its bake history, because the restore
        writes the datablock and every linked duplicate would move with it —
        ``freeze_transforms`` refuses the same state. Break the link first
        (``NodeUtils.uninstance``) to restore in place. So is one a library holds, or
        that a turn, a size or a constraint plays, and it is named; the keys of a
        location move with it. A bake whose delta is the
        identity writes nothing and is still consumed, so it cannot strand."""
        import bpy
        from mathutils import Matrix, Quaternion, Vector
        from blendertk.xform_utils.matrices import Matrices

        bake_t, bake_r, bake_s = _XformUtilsInternal._bake_keys(prefix)
        valid_channels = {"translate", "rotate", "scale"}
        if channels is None:
            target_channels = valid_channels
        else:
            target_channels = set(channels) & valid_channels
            if not target_channels:
                return []

        targets = []
        seen = set()
        for obj in (o for o in ptk.make_iterable(objects) if o):
            if obj not in seen:
                targets.append(obj)
                seen.add(obj)
            if traverse:
                for child in obj.children_recursive:
                    if child not in seen:
                        targets.append(child)
                        seen.add(child)

        # Restore top-down: a child's restore composes against its parent's
        # already-restored transform (mirrors the mayatk restore contract).
        def _depth(o):
            d = 0
            while o.parent is not None:
                d += 1
                o = o.parent
            return d

        targets.sort(key=_depth)

        def stored(obj) -> tuple:
            return (
                bake_t in obj and "translate" in target_channels,
                bake_r in obj and "rotate" in target_channels,
                bake_s in obj and "scale" in target_channels,
            )

        targets = [obj for obj in targets if any(stored(obj))]
        restored = []
        for obj in CoreUtils._editable(targets, "restore_transforms", data=True):
            has_t, has_r, has_s = stored(obj)
            old_basis = obj.matrix_basis.copy()
            loc, rot, scl = old_basis.decompose()
            if has_t:
                loc = Vector(obj[bake_t]) + loc
            if has_r:
                rot = Quaternion(obj[bake_r]) @ rot
            if has_s:
                scl = Vector([obj[bake_s][i] * scl[i] for i in range(3)])
            new_basis = Matrix.LocRotScale(loc, rot, scl)
            if min(map(abs, scl)) < 1e-9:
                print(f"[restore_transforms] Skipped {obj.name}: a scale is zero.")
                continue
            # One delta undoes both halves of the freeze: the geometry bake, and
            # the compensation freeze (transform_apply) folded into each child's
            # matrix_parent_inverse to keep children in place. Invert that or
            # children double-inherit the restored transform (child world =
            # restored parent @ frozen compensation).
            delta = new_basis.inverted() @ old_basis
            # Never write a datablock shared with another object. The sibling
            # keeps its own matrix, so undoing THIS object's freeze drags every
            # linked duplicate's world geometry by the delta (measured: 3.84u on
            # a linked cube pair). freeze_transforms already refuses the same
            # state above; this is the mirror of mayatk's restore-side guard.
            # An identity delta writes nothing, so it stays restorable -- else a
            # bake taken at identity channels could never be consumed once the
            # object was linked, leaving Un-Freeze enabled and silently inert.
            if not Matrices.is_identity(delta) and _XformUtilsInternal._is_multi_user(
                obj
            ):
                print(
                    f"XformUtils.restore_transforms: skipping multi-user object "
                    f"({obj.name}) — restoring would displace the other users of "
                    f"its data; bake history retained. Run "
                    f"NodeUtils.uninstance([{obj.name!r}]) first to restore in place."
                )
                continue
            if not Matrices.is_identity(delta) and not _XformUtilsInternal._freezable(
                [obj], (has_t, has_r, has_s), "restore_transforms", shifts=True
            ):
                continue
            with _XformUtilsInternal._children_staying([obj], lambda _parent: delta):
                if obj.data is not None and hasattr(obj.data, "transform"):
                    if hasattr(obj.data, "shape_keys"):
                        obj.data.transform(delta, shape_keys=True)
                    else:
                        obj.data.transform(delta)
                    getattr(obj.data, "update", obj.data.update_tag)()
                obj.matrix_basis = new_basis
            _XformUtilsInternal._shift_keyed_location(obj, loc - old_basis.translation)
            if delete_attrs:
                # Only the consumed channels — unrestored bake history stays
                # available for future restore calls (the mayatk contract).
                for consumed, k in (
                    (has_t, bake_t),
                    (has_r, bake_r),
                    (has_s, bake_s),
                ):
                    if consumed and k in obj:
                        del obj[k]
            restored.append(obj)
        bpy.context.view_layer.update()
        return restored

    @staticmethod
    def has_stored_transforms(objects, prefix=_DEFAULT_BAKE_PREFIX):
        """Map each object → whether it carries pre-freeze bake data (mirror of
        ``mtk.XformUtils.has_stored_transforms``). Bakes are stamped by :func:`freeze_transforms`;
        the Channels panel uses this to gate its Unfreeze action."""
        keys = _XformUtilsInternal._bake_keys(prefix)
        return {o: any(k in o for k in keys) for o in ptk.make_iterable(objects) if o}

    @staticmethod
    def store_transforms(
        objects, prefix=_DEFAULT_BAKE_PREFIX, channels=None, traverse=False
    ):
        """Capture the current local channels as cumulative bake history — mirror of
        ``mtk.XformUtils.store_transforms``.

        The stamp side of the freeze/unfreeze contract, exposed for tools that
        re-base a local frame WITHOUT going through :func:`freeze_transforms`
        (the axis-orthogonality fixer, the auto-instancer's canonicalization).
        Without it those rewrites destroy the authored frame unrecoverably.
        ``channels`` restricts the update to a subset of ``{"translate",
        "rotate", "scale"}``; ``traverse`` also stamps every descendant.
        """
        valid_channels = {"translate", "rotate", "scale"}
        target = valid_channels if channels is None else set(channels) & valid_channels
        if not target:
            return []

        stamped, seen = [], set()
        for obj in (o for o in ptk.make_iterable(objects) if o):
            if obj not in seen:
                stamped.append(obj)
                seen.add(obj)
            if traverse:
                for child in obj.children_recursive:
                    if child not in seen:
                        stamped.append(child)
                        seen.add(child)

        for obj in stamped:
            _XformUtilsInternal._store_bakes(
                obj,
                "translate" in target,
                "rotate" in target,
                "scale" in target,
                prefix=prefix,
            )
        return stamped

    @staticmethod
    def get_stored_transforms(obj, prefix=_DEFAULT_BAKE_PREFIX):
        """Read one object's stored pre-freeze channels back as plain values —
        mirror of ``mtk.XformUtils.get_stored_transforms``.

        The read side of the freeze/unfreeze contract: a frozen object reports
        identity channels, so anything needing its *authored* frame (pivot
        orientation, mirror/cut axes, instance matching) has to come through
        here rather than reading ``matrix_world``.

        Returns:
            (dict/None): ``{"translate": Vector, "rotate": Quaternion,
            "scale": Vector, "matrix": Matrix}`` — the pre-freeze local
            transform — or ``None`` when the object carries no bake history.
            Absent channels read as identity, so the dict is always complete.
        """
        from mathutils import Matrix, Quaternion, Vector

        if obj is None:
            return None
        bake_t, bake_r, bake_s = _XformUtilsInternal._bake_keys(prefix)
        if not any(k in obj for k in (bake_t, bake_r, bake_s)):
            return None

        loc = Vector(obj.get(bake_t, (0.0, 0.0, 0.0)))
        rot = Quaternion(obj.get(bake_r, (1.0, 0.0, 0.0, 0.0)))
        scl = Vector(obj.get(bake_s, (1.0, 1.0, 1.0)))
        return {
            "translate": loc,
            "rotate": rot,
            "scale": scl,
            "matrix": Matrix.LocRotScale(loc, rot, scl),
        }

    @staticmethod
    @CoreUtils.selected
    @CoreUtils.undoable
    def scale_connected_edges(objects=None, scale_factor=1.1):
        """Scale each CONNECTED set of selected edges about that set's own centroid — mirror
        of ``mtk.scale_connected_edges``. Edit-mode workflow (mode-aware, like
        ``crease_edges``): acts on the selected edges of each mesh in EDIT mode. A tuple
        factor scales per-axis in **local** space (documented divergence: Maya uses world
        axes; a uniform factor is exact in both). Returns the number of edge sets scaled."""
        import bmesh

        if isinstance(scale_factor, (tuple, list)):
            factors = tuple(scale_factor)
        else:
            factors = (scale_factor,) * 3

        from mathutils import Vector

        scaled = 0
        for o in (
            o for o in ptk.make_iterable(objects) if getattr(o, "type", None) == "MESH"
        ):
            if o.mode != "EDIT":
                continue
            bm = bmesh.from_edit_mesh(o.data)
            selected = [e for e in bm.edges if e.select]
            if not selected:
                continue
            for edge_set in _XformUtilsInternal._connected_edge_sets(selected):
                verts = {v for e in edge_set for v in e.verts}
                center = sum((v.co for v in verts), Vector()) / len(verts)
                for v in verts:
                    d = v.co - center
                    v.co = center + Vector(
                        (d.x * factors[0], d.y * factors[1], d.z * factors[2])
                    )
                scaled += 1
            bmesh.update_edit_mesh(o.data)
        return scaled

    @staticmethod
    @CoreUtils.selected
    @CoreUtils.undoable
    @CoreUtils._object_mode
    def drop_to_grid(
        objects=None, align="Min", origin=False, center_pivot=False, freeze_transforms=False
    ):
        """Drop each object so its bbox ``Min`` / ``Mid`` / ``Max`` sits on the ground (Z=0).

        ``origin``: first move the object to the world origin. ``center_pivot``: re-center the
        object origin on its geometry bbox afterwards. ``freeze_transforms``: then bake the
        location (mayatk's freezes every channel). ``objects`` None takes the selection; the
        objects end selected. An object whose location is locked, or played by a constraint or a
        driver, is left out, and said. No key is
        written: where the location is keyed, its keys move the object back as time goes on. One
        undo step. Returns the objects dropped, ``[]`` (nothing runs) with nothing selected.
        """
        import bpy

        dropped = _XformUtilsInternal._movable(objects, "drop_to_grid")
        for obj in dropped:
            if origin:  # move to the world origin (round-trip matrix_world so parented objects reach it)
                m = obj.matrix_world.copy()
                m.translation = (0.0, 0.0, 0.0)
                obj.matrix_world = m
            bpy.context.view_layer.update()
            mn, mx = XformUtils.get_world_bbox(obj)
            z = {"Min": mn.z, "Max": mx.z}.get(align, (mn.z + mx.z) / 2.0)
            m = (
                obj.matrix_world.copy()
            )  # shift Z in world space so the parent transform doesn't rescale it
            m.translation.z -= z
            obj.matrix_world = m
            bpy.context.view_layer.update()  # refresh matrix_world for downstream reads
        # Both params shadow a method, which is reached through the class.
        if center_pivot and dropped:
            XformUtils.center_pivot(dropped, mode="object")
        if freeze_transforms and dropped:
            XformUtils.freeze_transforms(dropped, location=True, rotation=False, scale=False)
        if dropped:
            CoreUtils.select(dropped)
        return dropped

    @staticmethod
    @CoreUtils.undoable
    @CoreUtils._object_mode
    def center_pivot(objects=None, mode="object"):
        """Move each object's origin (Blender's single pivot) — mirror of Maya's Center Pivot.

        ``mode``: ``"object"`` bounding-box center, ``"median"`` / ``"component"`` geometry
        median, ``"world"`` the world origin (0,0,0), ``"cursor"`` the current 3D cursor
        (Maya's Bake Pivot). Headless-testable (object operator).
        ``@_object_mode``: ``select_all``/``origin_set`` need OBJECT mode and a window in
        context — its sibling ``transfer_pivot`` was guarded; this one wasn't.

        This is the ONLY sanctioned origin-move entry point: it drops the stored
        location bake afterwards (see ``_invalidate_location_bake``) and moves the
        location's keys with the origin (``_move_origins``), which a direct
        ``bpy.ops.object.origin_set`` call does not. As with Maya's pivot, a keyed turn or
        size, a constraint and what follows the object act about the new origin from then on.

        ``objects`` None takes the selection, mayatk's ``center_pivot`` contract:
        returns the objects whose origins moved, ``[]`` (nothing runs) when there
        are none. One undo step.
        """
        import bpy

        if objects is None:
            objects = CoreUtils.selected_objects()
        objects = [o for o in ptk.make_iterable(objects) if o]
        if not objects:
            return []

        def move():
            if mode == "cursor":
                bpy.ops.object.origin_set(type="ORIGIN_CURSOR")
            elif mode == "world":
                cursor = bpy.context.scene.cursor.location.copy()
                bpy.context.scene.cursor.location = (0.0, 0.0, 0.0)
                try:
                    bpy.ops.object.origin_set(type="ORIGIN_CURSOR")
                finally:
                    bpy.context.scene.cursor.location = cursor
            else:
                otype, center = _ORIGIN_MODES.get(mode, _ORIGIN_MODES["object"])
                bpy.ops.object.origin_set(type=otype, center=center)

        objects = _XformUtilsInternal._move_origins(objects, "center_pivot", move)
        bpy.context.view_layer.update()  # refresh matrix_world for downstream reads
        return objects

    @staticmethod
    @CoreUtils.undoable
    @CoreUtils._object_mode
    def transfer_pivot(
        objects,
        translate=True,
        rotate=False,
        scale=False,
        bake=True,
        world_space=True,
        mirror="",
        select_targets_after_transfer=False,
    ):
        """Transfer the object **origin** from the first object to the rest — mirror of Maya's
        ``transfer_pivot`` (``source = objects[0]``, targets = the remainder).

        Blender has a single object origin (a point), so only Maya's **translate** pivot maps:
        each target's origin moves onto the source's origin *without moving its geometry* (3D-cursor
        → ``ORIGIN_CURSOR``). The ``rotate`` / ``scale`` flags are accepted for signature parity but
        no-op — Blender has no separate rotate/scale pivot. ``world_space`` is implicit (the origin is
        read in world space). ``mirror`` ("x"/"y"/"z", default off) reflects the transferred origin
        across that world axis-plane through the origin before the snap — the position level of
        mtk's mirror= (orientation-conjugation stays N/A: a point origin has no orientation).
        Returns the target objects (selected afterward when requested); ``[]``
        when fewer than two objects are given. ``bake`` is taken for mtk's
        signature: a Blender origin is always baked. As with Maya's pivot, a keyed turn or size,
        a constraint and what follows a target act about the new origin from then on.

        ``objects`` None takes the selection with the ACTIVE object as the source
        (Blender's convention for a source and its targets; mayatk's is the first
        selected); ``[]`` with nothing selected. One undo step.

        Raises:
            ValueError: ``None`` with a selection the active object is not part of.
        """
        import bpy

        if objects is None:
            selection = CoreUtils.selected_objects()
            if not selection:
                return []
            active = CoreUtils.active_object()
            if active is None or active not in selection:
                raise ValueError("Select target object(s) with the source object active.")
            objects = [active] + [o for o in selection if o != active]
        objects = [o for o in ptk.make_iterable(objects) if o]
        if len(objects) < 2:
            return []
        source, targets = objects[0], objects[1:]

        scene = bpy.context.scene
        saved_cursor = tuple(scene.cursor.location)
        try:
            with CoreUtils.preserved_selection():
                if translate:
                    pos = list(source.matrix_world.translation)
                    axis = str(mirror).strip().lower()
                    if axis in ("x", "y", "z"):
                        idx = "xyz".index(axis)
                        pos[idx] = -pos[idx]
                    scene.cursor.location = pos
                    targets = _XformUtilsInternal._move_origins(
                        targets, "transfer_pivot", lambda: bpy.ops.object.origin_set(type="ORIGIN_CURSOR")
                    )
        finally:
            scene.cursor.location = saved_cursor
        if select_targets_after_transfer:
            CoreUtils.select(targets)
        bpy.context.view_layer.update()
        return targets

    @staticmethod
    @CoreUtils.undoable
    def reset_pivot(objects=None, position=True, orientation=True):
        """Reset the pivot: Blender's single origin back on the geometry's
        bounding-box center (:func:`center_pivot` ``"object"``). Mirror of mayatk's
        ``XformUtils.reset_pivot`` (the manipulator pivot there); ``orientation`` is
        taken for its signature: an origin has no orientation of its own.

        Returns the objects (``None``: the selection); ``[]`` with none. One undo step.
        """
        if objects is None:
            objects = CoreUtils.selected_objects()
        objects = [o for o in ptk.make_iterable(objects) if o]
        if objects and position:
            XformUtils.center_pivot(objects, mode="object")
        return objects

    #: Object types whose data can take a baked rotation (``transform_apply``):
    #: an empty, camera or light has no data to counter-rotate.
    _ROTATION_BAKEABLE = ("MESH", "CURVE", "SURFACE", "FONT", "GREASEPENCIL", "LATTICE")

    @staticmethod
    @CoreUtils.undoable
    def world_align_pivot(objects=None, pivot_type="object", mode="set"):
        """World-align the pivot. Mirror of mayatk's ``XformUtils.world_align_pivot``.

        ``pivot_type="manip"`` sets the scene's transform orientation to Global:
        Blender's manipulator orientation, temporary and non-destructive.
        ``"object"`` bakes each object's rotation into its data
        (:func:`freeze_transforms`, ``store=True`` so Un-Freeze reverses it): the
        geometry holds still while the local axes world-align, Blender's permanent
        object pivot. Only objects with data take it (:attr:`_ROTATION_BAKEABLE`);
        the selection and the active object come back.

        Parameters:
            objects (list/None): The objects; None takes the selection.
            pivot_type (str): ``"manip"`` or ``"object"``.
            mode (str): ``"set"`` applies; ``"get"`` returns ``{"position",
                "orientation", "objects"}`` (the origins' mean, the world axes),
                or None with no object.

        Returns:
            (bool/dict/None): ``"set"``: True when applied, False when no object
                could take it.

        Raises:
            ValueError: An unknown *pivot_type* or *mode*; or every object's data
                is linked (multi-user, or a library's) or its rotation animated
                or constrained, and cannot be baked.
            RuntimeError: Blender refused to leave an object's mode.
        """
        import bpy
        from mathutils import Vector

        if objects is None:
            objects = CoreUtils.selected_objects()
        objects = [o for o in ptk.make_iterable(objects) if o]
        if mode == "get":
            if not objects:
                return None
            center = sum((o.matrix_world.translation for o in objects), Vector())
            return {
                "position": list(center / len(objects)),
                "orientation": [0, 0, 0],
                "objects": [o.name for o in objects],
            }
        if mode != "set":
            raise ValueError(f"Invalid mode {mode!r}; use 'get' or 'set'.")
        if pivot_type == "manip":
            bpy.context.scene.transform_orientation_slots[0].type = "GLOBAL"
            return True
        if pivot_type != "object":
            raise ValueError(
                f"Invalid pivot_type {pivot_type!r}; use 'manip' or 'object'."
            )
        targets = [o for o in objects if o.type in XformUtils._ROTATION_BAKEABLE]
        if not targets:
            return False
        with CoreUtils.preserved_selection():
            baked = XformUtils.freeze_transforms(
                targets, location=False, rotation=True, scale=False, store=True
            )
        if not baked:
            raise ValueError(
                "World-Aligned Pivot skipped every object: linked data (multi-user, or a "
                "library's) and a keyed, driven or constrained rotation cannot be baked. Make the "
                "objects single-user or local first, or clear what turns them."
            )
        return True

    @staticmethod
    @CoreUtils.undoable
    def bake_pivot(objects, position=False, orientation=False):
        """Bake Blender's temporary pivot, the 3D cursor, into the objects' origins
        (:func:`center_pivot` ``"cursor"``; the geometry holds still). Mirror of
        mayatk's ``XformUtils.bake_pivot`` (the manipulator pivot there): Maya's
        repositionable manipulator pivot is Blender's cursor-as-pivot workflow.
        ``orientation`` is taken for its signature: an origin has no orientation of
        its own (:func:`world_align_pivot` world-aligns the axes).

        Returns the objects baked (``None``: the selection); ``[]`` with none. One whose location
        a driver or the NLA plays is left as it is, and said. One undo step.
        """
        if objects is None:
            objects = CoreUtils.selected_objects()
        objects = [o for o in ptk.make_iterable(objects) if o]
        return XformUtils.center_pivot(objects, mode="cursor") if objects and position else objects

    @staticmethod
    def get_pivot_modes():
        """Center-pivot mode keys understood by :func:`center_pivot`."""
        return ["object", "median", "world"]

    @staticmethod
    @CoreUtils.undoable
    def match_scale(source=None, target=None, average=True):
        """Uniformly rescale ``source`` object(s) to match ``target``'s bounding-box size.

        Both None: the selection -- the active object is rescaled to the other selected
        objects (mayatk's ``match_scale(None, None)`` scales the first selected; Blender
        keeps no pick order, so its one distinguished object takes that role). One undo
        step. Returns the objects rescaled, ``[]`` when there was nothing to scale.
        """
        if source is None and target is None:
            active = CoreUtils.active_object()
            others = [o for o in CoreUtils.selected_objects() if o != active]
            if active is None or not others:
                return []
            source, target = [active], others
        targets = [o for o in ptk.make_iterable(target) if o]
        if not targets:
            return []
        t_mn, t_mx = _XformUtilsInternal._combined_bbox(targets)
        t_size = t_mx - t_mn
        scaled = []
        for src in (o for o in ptk.make_iterable(source) if o):
            s_mn, s_mx = XformUtils.get_world_bbox(src)
            s_size = s_mx - s_mn
            ratios = [t_size[i] / s_size[i] for i in range(3) if s_size[i] > 1e-9]
            if not ratios:
                continue
            factor = (sum(ratios) / len(ratios)) if average else max(ratios)
            src.scale = [v * factor for v in src.scale]
            scaled.append(src)
        return scaled

    @staticmethod
    def move_to(source, target, pivot="center"):
        """Move ``source`` object(s) so their pivot aligns with the ``target``'s pivot point."""
        import bpy

        targets = [o for o in ptk.make_iterable(target) if o]
        if not targets:
            return
        dst = _XformUtilsInternal._pivot_point(targets, pivot)
        for src in (o for o in ptk.make_iterable(source) if o):
            cur = _XformUtilsInternal._pivot_point([src], pivot)
            mw = (
                src.matrix_world.copy()
            )  # dst/cur are world-space; apply the delta through matrix_world
            mw.translation = mw.translation + (dst - cur)
            src.matrix_world = mw
            bpy.context.view_layer.update()

    @staticmethod
    def get_bounding_box(objects, value="", world_space=True):
        """Combined bounding box of ``objects`` — mirror of ``mtk.get_bounding_box`` (name + behavior).

        ``value`` selects a single property; empty returns the whole dict. Keys:
        ``xmin xmax ymin ymax zmin zmax sizex sizey sizez size volume center min max``.
        ``world_space=False`` measures in each object's local space (no ``matrix_world``).
        """
        from mathutils import Vector

        objs = [o for o in ptk.make_iterable(objects) if o]
        if not objs:
            return None
        if world_space:
            mn, mx = _XformUtilsInternal._combined_bbox(objs)
        else:
            corners = [
                c for o in objs for c in o.bound_box
            ]  # all objects' local corners pooled
            mn = Vector(tuple(min(c[i] for c in corners) for i in range(3)))
            mx = Vector(tuple(max(c[i] for c in corners) for i in range(3)))
        size = mx - mn
        bbox = {
            "xmin": mn.x,
            "xmax": mx.x,
            "ymin": mn.y,
            "ymax": mx.y,
            "zmin": mn.z,
            "zmax": mx.z,
            "sizex": size.x,
            "sizey": size.y,
            "sizez": size.z,
            "size": tuple(size),
            "volume": size.x * size.y * size.z,
            "center": tuple((mn + mx) / 2.0),
            "min": tuple(mn),
            "max": tuple(mx),
        }
        return bbox.get(value) if value else bbox

    @staticmethod
    def get_center_point(objects):
        """Bounding-box center of ``objects`` as an ``(x, y, z)`` tuple (mirror of
        ``mtk.get_center_point``)."""
        return XformUtils.get_bounding_box(objects, "center")

    @staticmethod
    def get_operation_axis_matrix(obj, pivot):
        """World pivot frame (orientation + position, scale stripped) for a per-object linear/
        radial operation — mirror of ``mtk.XformUtils.get_operation_axis_matrix``. Shared by the
        duplicate-array tools (``duplicate_linear`` et al.) that orbit/translate each copy about a
        chosen pivot rather than the object's own origin.

        ``pivot``:
          - ``"object"`` — the object's own orientation + its origin.
          - ``"original"`` — the object's PRE-FREEZE orientation, rebuilt from its stored
            bake history. A freeze zeroes the rotation channel, so a frozen object's local
            axes ARE the world axes and ``"object"`` silently degrades into ``"world"`` —
            losing the frame the asset was authored in for every axis-based op. Falls back
            to ``"object"`` when the object carries no bake history, so it is always safe
            to pass.
          - ``"world"`` — world axes at the world origin.
          - ``"manip"`` — Blender's analog of Maya's *manip* pivot (a manipulator position the
            user can freely relocate mid-operation): the 3D cursor
            (``bpy.context.scene.cursor``), itself freely positionable **and** orientable.
          - ``"center"`` / ``"xmin"`` / ``"xmax"`` / ``"ymin"`` / ``"ymax"`` / ``"zmin"`` /
            ``"zmax"`` — that world bounding-box location (axis-aligned, no rotation) — same
            convention as ``edit_utils._plane_frame``.
          - an explicit ``(x, y, z)`` world point (position only, no rotation).
          - ``"baked"`` (Maya's rotate-pivot value baked distinct from the transform's own
            origin) has no Blender analog — an object carries a single origin — so, like any
            unrecognized key, it falls back to the bounding-box center.

        Returns a 4x4 ``Matrix``.
        """
        from mathutils import Matrix, Vector

        if pivot == "object":
            return obj.matrix_world.normalized()
        if pivot == "original":
            # Column-vector convention: world = matrix_world @ local. A freeze
            # folded the old basis into the data, so a point that sat at p
            # pre-freeze now sits at (stored @ p) in the current local space —
            # making ``matrix_world @ stored`` the authored-frame -> world map.
            stored = XformUtils.get_stored_transforms(obj)
            if stored is None:
                return obj.matrix_world.normalized()
            return (obj.matrix_world @ stored["matrix"]).normalized()
        if pivot == "manip":
            import bpy

            return bpy.context.scene.cursor.matrix.copy()
        if pivot == "world":
            return Matrix.Identity(4)
        if isinstance(pivot, (tuple, list)) and len(pivot) == 3:
            return Matrix.Translation(Vector(pivot))

        mn, mx = XformUtils.get_world_bbox(obj)
        center = (mn + mx) / 2.0
        if (
            isinstance(pivot, str)
            and len(pivot) == 4
            and pivot[0] in "xyz"
            and pivot[1:] in ("min", "max")
        ):
            idx = {"x": 0, "y": 1, "z": 2}[pivot[0]]
            pos = center.copy()
            pos[idx] = (mn if pivot.endswith("min") else mx)[idx]
            return Matrix.Translation(pos)
        return Matrix.Translation(center)  # "center", "baked", or any unrecognized key

    @staticmethod
    def get_distance(a, b):
        """Distance between two points — each an object (world origin), ``Vector``, or 3-sequence
        (mirror of ``mtk.get_distance``)."""
        return (
            _XformUtilsInternal._as_point(a) - _XformUtilsInternal._as_point(b)
        ).length

    @staticmethod
    def order_by_distance(objects, reference_point=None, reverse=False):
        """Order ``objects`` by distance from ``reference_point`` (an object / Vector / 3-seq;
        default world origin) — mirror of ``mtk.order_by_distance``. Returns the ordered list."""
        from mathutils import Vector

        ref = (
            _XformUtilsInternal._as_point(reference_point)
            if reference_point is not None
            else Vector((0.0, 0.0, 0.0))
        )
        objs = [o for o in ptk.make_iterable(objects) if o]
        return sorted(
            objs,
            key=lambda o: (o.matrix_world.translation - ref).length,
            reverse=reverse,
        )

    @staticmethod
    def aim_object_at_point(objects, target_pos, aim_vect=(1, 0, 0), up_vect=(0, 1, 0)):
        """Aim ``objects`` at a world-space point — mirror of ``mtk.aim_object_at_point`` (which uses
        an aimConstraint). ``aim_vect`` is the object axis pointed at the target; ``up_vect`` the axis
        kept upright. Location and scale are preserved. Returns the aimed objects."""
        from mathutils import Matrix

        target = _XformUtilsInternal._as_point(target_pos)
        track = _TRACK_AXIS.get(tuple(aim_vect), "X")
        up = _TRACK_AXIS.get(tuple(up_vect), "Y").lstrip("-")  # up token is unsigned
        aimed = []
        for o in (x for x in ptk.make_iterable(objects) if x):
            loc, _rot, scl = o.matrix_world.decompose()
            direction = target - loc
            if direction.length < 1e-9:
                continue
            quat = direction.normalized().to_track_quat(track, up)
            o.matrix_world = Matrix.LocRotScale(loc, quat, scl)
            aimed.append(o)
        return aimed

    @staticmethod
    def restore_original_axes(
        objects=None, prefix=_DEFAULT_BAKE_PREFIX, name="Authored"
    ):
        """Point the transform gizmo at an object's PRE-FREEZE axes, without un-freezing —
        mirror of ``mtk.XformUtils.restore_original_axes``.

        The companion to Un-Freeze for when the freeze is wanted but the authored frame is
        still needed to work in: a frozen object's local axes are the world's, so the gizmo
        can no longer show the frame the asset was modeled in.

        Maya aims its manipulator pivot; Blender's equivalent knob is a **custom transform
        orientation** (the same slot ``World-Aligned Pivot`` flips to ``GLOBAL``), so this
        writes the authored frame into one named *name* and makes it active. Non-destructive:
        nothing about the object changes. With several objects the LAST wins — one gizmo.

        Returns the object the orientation was built from, or None (no bake history, or no
        screen context — ``create_orientation`` needs a window, so this no-ops headless).
        """
        import bpy

        objects = [o for o in ptk.make_iterable(objects) if o]
        if not objects:
            objects = list(CoreUtils.selected_objects())
        stamped = [
            o
            for o in objects
            if XformUtils.get_stored_transforms(o, prefix) is not None
        ]
        if not stamped:
            return None

        obj = stamped[-1]
        frame = XformUtils.get_operation_axis_matrix(obj, "original")
        try:
            with CoreUtils.window_context_override():
                bpy.context.view_layer.objects.active = obj
                bpy.ops.transform.create_orientation(
                    name=name, use=True, overwrite=True
                )
                slot = bpy.context.scene.transform_orientation_slots[0]
                slot.custom_orientation.matrix = frame.to_3x3()
        except (RuntimeError, AttributeError):
            # Headless / no screen: create_orientation has no context to run in.
            return None
        return obj

    @staticmethod
    def get_pivot_options():
        """The pivot keys the operations resolve (``get_operation_axis_matrix``,
        ``move_to``) -- mirror of ``mtk.XformUtils.get_pivot_options``, without
        ``"baked"``: a Blender object carries a single origin."""
        return [
            "object",
            "world",
            "center",
            "manip",
            "xmin",
            "xmax",
            "ymin",
            "ymax",
            "zmin",
            "zmax",
        ]

    #: The pivots :meth:`move_to_target` aligns by, in the order a panel lists them
    #: (it saves an index): :meth:`get_pivot_options` without ``"world"`` and
    #: ``"manip"`` (the 3D cursor): each names one point for mover and target alike,
    #: so the move would be zero. Mirror of ``mtk.XformUtils.MOVE_TO_PIVOTS``.
    MOVE_TO_PIVOTS = (
        "center",
        "object",
        "xmin",
        "xmax",
        "ymin",
        "ymax",
        "zmin",
        "zmax",
    )

    #: Align To modes -> the axes ``object.align`` aligns the selected objects'
    #: centers on, to the active object's. Mirror of ``mtk.XformUtils.ALIGN_MODES``
    #: (Maya's snap / align tools there).
    ALIGN_MODES = {
        "Align X to Active": ("X",),
        "Align Y to Active": ("Y",),
        "Align Z to Active": ("Z",),
        "Align Centers to Active": ("X", "Y", "Z"),
    }

    #: Transform-snap kinds -> the tool-settings flag that gates each.
    _SNAP_FLAGS = {
        "move": "use_snap_translate",
        "scale": "use_snap_scale",
        "rotate": "use_snap_rotate",
    }

    @staticmethod
    @CoreUtils.undoable
    def move_to_target(objects=None, pivot="center", all_to_last=True, match_scale=False):
        """Move To -- mirror of ``mtk.XformUtils.move_to_target``: the objects move
        onto their target by *pivot*. *objects* None takes the selection with the
        active object as the target (Blender keeps no pick order); a list's last
        object is. With *all_to_last* every other object moves onto the target;
        otherwise the target moves onto the others' combined bounding box.
        *match_scale* first rescales the movers uniformly to the target's size. One
        undo step.

        Returns:
            (list): The objects moved; ``[]`` (nothing runs) with fewer than two.
        """
        if objects is None:
            active = CoreUtils.active_object()
            if active is None:
                return []
            nodes = [o for o in CoreUtils.selected_objects() if o != active] + [active]
        else:
            nodes = [o for o in ptk.make_iterable(objects) if o]
        if len(nodes) < 2:
            return []
        if all_to_last:
            source, target = nodes[:-1], nodes[-1]
        else:
            source, target = [nodes[-1]], nodes[:-1]
        if match_scale:
            XformUtils.match_scale(source, target)
        XformUtils.move_to(source, target, pivot=pivot)
        return source

    @staticmethod
    @CoreUtils.undoable
    def align_to(mode, objects=None):
        """Align To -- mirror of ``mtk.XformUtils.align_to``: align the selected
        objects' centers on the :attr:`ALIGN_MODES` axes of *mode* to the active
        object's (``object.align``). *objects* None takes the selection; a list's
        last object is the target. One undo step.

        Returns:
            (list): The objects aligned (the target included).

        Raises:
            ValueError: An unknown *mode*, or fewer than two objects.
            RuntimeError: Blender refused it.
        """
        import bpy

        axes = XformUtils.ALIGN_MODES.get(mode)
        if axes is None:
            raise ValueError(
                f"Unknown Align To mode {mode!r}: expected one of "
                f"{', '.join(XformUtils.ALIGN_MODES)}."
            )
        objects = (
            CoreUtils.selected_objects()
            if objects is None
            else [o for o in ptk.make_iterable(objects) if o]
        )
        if len(objects) < 2:
            raise ValueError(
                "Align needs two or more selected objects; the active one is the target."
            )
        # object.align iterates context.selected_objects -- empty without a window
        # (the Qt-pump state), where it fails as a WARNING, not an exception.
        with CoreUtils.window_context_override():
            if objects != CoreUtils.selected_objects():
                CoreUtils.select(objects)
                bpy.context.view_layer.objects.active = objects[-1]
            bpy.ops.object.align(
                align_mode="OPT_2", relative_to="OPT_4", align_axis=set(axes)
            )
        return objects

    @staticmethod
    def get_transform_snap():
        """Increment snapping per transform kind -- mirror of
        ``mtk.XformUtils.get_transform_snap``: ``{kind: {"enabled": bool,
        "increment": float | None}}``. *enabled* is the EFFECTIVE state (snapping
        on and the kind affected); only rotate has an increment (degrees):
        translation snaps to the grid, scale has none."""
        import math

        import bpy

        ts = bpy.context.scene.tool_settings
        return {
            kind: {
                "enabled": bool(ts.use_snap and getattr(ts, flag)),
                "increment": (
                    math.degrees(ts.snap_angle_increment_3d) if kind == "rotate" else None
                ),
            }
            for kind, flag in XformUtils._SNAP_FLAGS.items()
        }

    @staticmethod
    def set_transform_snap(kind, state=None, increment=None):
        """Set the *kind* (``"move"``, ``"scale"``, ``"rotate"``) increment snapping
        -- mirror of ``mtk.XformUtils.set_transform_snap``. The other kinds keep
        their effective state: snapping is one switch with per-kind flags here, so
        every flag is written and the switch is on while any kind is. With nothing
        to snap to yet, INCREMENT is seeded (an Edge / Surface constraint's element
        is kept). *increment* sets the rotate step (degrees); move and scale have
        none, and theirs is ignored.

        Returns:
            (dict): The kind's state after, as :meth:`get_transform_snap` reads it.

        Raises:
            ValueError: An unknown *kind*.
        """
        import math

        import bpy

        if kind not in XformUtils._SNAP_FLAGS:
            raise ValueError(f"kind must be 'move', 'scale' or 'rotate', not {kind!r}.")
        ts = bpy.context.scene.tool_settings
        if state is not None:
            effective = {
                k: bool(ts.use_snap and getattr(ts, flag))
                for k, flag in XformUtils._SNAP_FLAGS.items()
            }
            effective[kind] = bool(state)
            for k, flag in XformUtils._SNAP_FLAGS.items():
                setattr(ts, flag, effective[k])
            ts.use_snap = any(effective.values())
            if ts.use_snap and not ts.snap_elements:
                ts.snap_elements = {"INCREMENT"}
        if increment is not None and kind == "rotate":
            ts.snap_angle_increment_3d = math.radians(increment)
        return XformUtils.get_transform_snap()[kind]

    @staticmethod
    def get_transform_constraint():
        """The transform constraints -- mirror of
        ``mtk.XformUtils.get_transform_constraint``: ``{"edge": bool, "surface":
        bool, "live": bool}``, read off live snapping (EDGE / FACE snap elements;
        FACE_NEAREST projection for Make Live)."""
        import bpy

        ts = bpy.context.scene.tool_settings
        elements = ts.snap_elements if ts.use_snap else ()  # the individual ones too
        return {
            "edge": "EDGE" in elements,
            "surface": "FACE" in elements,
            "live": "FACE_NEAREST" in elements,
        }

    @staticmethod
    def set_transform_constraint(kind, state=True):
        """Turn a transform constraint on or off -- mirror of
        ``mtk.XformUtils.set_transform_constraint``: ``"edge"`` / ``"surface"`` snap
        to that element during a move (one at a time, as Maya constrains to one
        type); ``"live"`` projects transformed geometry onto surfaces (FACE_NEAREST,
        Blender's retopology snap; Maya makes one surface live, Blender projects
        onto every snap target). Enabling one replaces the others (Blender's snap
        setters cross-clear base and individual elements); disabling turns snapping
        off.

        Returns:
            (dict): :meth:`get_transform_constraint` after.

        Raises:
            ValueError: An unknown *kind*.
        """
        import bpy

        if kind not in ("edge", "surface", "live"):
            raise ValueError(f"kind must be 'edge', 'surface' or 'live', not {kind!r}.")
        ts = bpy.context.scene.tool_settings
        if not state:
            ts.use_snap = False
            return XformUtils.get_transform_constraint()
        if kind == "live":
            ts.snap_elements_individual = {"FACE_NEAREST"}
        else:
            ts.snap_elements = {"EDGE" if kind == "edge" else "FACE"}
        ts.use_snap = True
        ts.use_snap_translate = True
        return XformUtils.get_transform_constraint()

    #: Euler orders, Maya-spelled and in its ``rotateOrder`` enum order (Blender's
    #: ``rotation_mode`` of the same letters applies the axes in the same sequence).
    ROTATE_ORDERS = ("xyz", "yzx", "zxy", "xzy", "yxz", "zyx")

    @staticmethod
    def get_rotate_order(objects=None):
        """Each object's rotation mode, Maya-spelled: ``{object: "xyz"}``
        ("quaternion" / "axis_angle" for the non-Euler modes). Mirror of
        mayatk's ``XformUtils.get_rotate_order``.

        Parameters:
            objects (obj/str/list): The objects (or names); ``None``: the selection.

        Returns:
            (dict): ``{object: order}`` in input order; ``{}`` with none.
        """
        import bpy

        if objects is None:
            objects = CoreUtils.selected_objects()
        found = (
            bpy.data.objects.get(o) if isinstance(o, str) else o
            for o in ptk.make_iterable(objects)
        )
        return {o: o.rotation_mode.lower() for o in found if o is not None}

    @staticmethod
    @CoreUtils.undoable
    def set_rotate_order(objects, order, preserve=True):
        """Change objects' Euler order keeping their pose and keyed animation --
        mirror of ``mtk.XformUtils.set_rotate_order``.

        The FIRST letter is the local axis that turns through a single channel
        ("zyx" for a Z spin). ``order="auto"`` reads it off the keys: of the six,
        the order in which each key-to-key step moves the fewest channels without
        nearing gimbal lock (``ptk.MathUtils.best_rotate_order``); an unkeyed
        object, or one every order serves alike, is left alone.

        With *preserve*, every ``rotation_euler`` key is re-solved in the new
        order (the pose AT each key is unchanged; each solution chained to the
        previous one, so the curves do not flip; another object that plays the
        same keys keeps them) -- an unkeyed object re-solves in place, and so does one whose
        curves are muted, its keys beside it. Between keys the interpolation runs in the new order.

        Parameters:
            objects (obj/str/list): The objects (or names) to change.
            order (str): "xyz", "yzx", "zxy", "xzy", "yxz", "zyx" (Maya's
                spelling, any case) or "auto".
            preserve (bool): Keep the pose. False only sets the mode, so the
                object turns. "auto" always preserves.

        Returns:
            (list): The objects that changed. A quaternion / axis-angle object,
            one whose rotation a driver owns, one with a locked rotation channel
            and one with some of its rotation curves muted are skipped with a warning.

        Raises:
            ValueError: *order* is neither a rotate order nor "auto".
        """
        import bpy
        from mathutils import Euler

        import blendertk as btk

        orders = XformUtils.ROTATE_ORDERS
        name = str(order).lower()
        auto = name == "auto"
        if not auto and name not in orders:
            raise ValueError(
                f"Invalid rotate order {order!r}; expected one of {orders}."
            )

        def rotation_curves(obj):
            return {fc.array_index: fc for fc in btk.AnimUtils.get_fcurves(obj) if fc.data_path == "rotation_euler"}

        def resolved(poses, mode):
            out, prev = [], None
            for e in poses:
                compat = prev if prev is not None else Euler(e, mode)
                prev = e.to_matrix().to_euler(mode, compat)
                out.append(prev)
            return out

        changed = []
        for obj in CoreUtils._editable(CoreUtils.get_objects(objects), "set_rotate_order"):
            old = obj.rotation_mode.lower()
            if old not in orders:
                print(
                    f"[set_rotate_order] Skipped '{obj.name}': {obj.rotation_mode} is not an Euler order."
                )
                continue
            if old == name:
                continue
            if not preserve and not auto:
                # Euler to Euler, the RNA setter keeps the channels as they are
                # (measured, 5.1): the values stay and the pose turns.
                obj.rotation_mode = name.upper()
                changed.append(obj)
                continue
            drivers = obj.animation_data.drivers if obj.animation_data else []
            curves = rotation_curves(obj)
            muted = {fc.mute or bool(fc.group and fc.group.mute) for fc in curves.values()}
            reason = (
                "driven"
                if any(d.data_path == "rotation_euler" for d in drivers)
                else "locked"
                if any(obj.lock_rotation)
                else "muted in part"
                if len(muted) > 1
                else None
            )
            if reason:
                print(
                    f"[set_rotate_order] Skipped '{obj.name}': its rotation is {reason}."
                )
                continue
            if not curves or auto and True in muted:
                if not auto:
                    # The setter keeps the channels, not the pose (measured, 5.1:
                    # (0.3, 0.6, 0.9) XYZ -> ZYX turned the object up to 0.48), so
                    # the pose is re-solved in the new order and written back.
                    pose = resolved([obj.rotation_euler.copy()], name.upper())[0]
                    obj.rotation_mode = name.upper()
                    obj.rotation_euler = pose
                    changed.append(obj)
                continue
            times = sorted(
                {kp.co.x for fc in curves.values() for kp in fc.keyframe_points}
            )
            static = tuple(obj.rotation_euler)
            poses = [
                Euler(
                    [
                        curves[i].evaluate(t) if i in curves else static[i]
                        for i in range(3)
                    ],
                    old.upper(),
                )
                for t in times
            ]
            if auto:
                import math

                degrees = {
                    o: [
                        tuple(math.degrees(a) for a in e)
                        for e in resolved(poses, o.upper())
                    ]
                    for o in orders
                }
                target = ptk.MathUtils.best_rotate_order(degrees, current=old)
                if target == old:
                    continue
            else:
                target = name
            mode = target.upper()
            solved = resolved(poses, mode)
            shown = resolved([obj.rotation_euler.copy()], mode)[0]
            CoreUtils._own_action(obj)
            curves = rotation_curves(obj)
            obj.rotation_mode = mode
            for i in range(3):
                fc = curves.get(i)
                for t, e in zip(times, solved):
                    if fc is None:
                        obj.rotation_euler[i] = e[i]
                        obj.keyframe_insert("rotation_euler", index=i, frame=t)
                        continue
                    kp = next(
                        (k for k in fc.keyframe_points if abs(k.co.x - t) < 1e-3), None
                    )
                    if kp is None:
                        fc.keyframe_points.insert(t, e[i])
                        continue
                    delta = e[i] - kp.co.y
                    kp.co.y += delta
                    kp.handle_left.y += delta
                    kp.handle_right.y += delta
                if fc is not None:
                    fc.update()
            now = bpy.context.scene.frame_current_final
            for i, fc in rotation_curves(obj).items():  # Blender plays no keys on what it does not show
                fc.mute = fc.mute or True in muted
                obj.rotation_euler[i] = shown[i] if fc.mute else fc.evaluate(now)
            changed.append(obj)
        return changed
