# !/usr/bin/python
# coding=utf-8
"""Shared procedural-rig primitives — Blender port of mayatk's ``rig_utils.RigUtils``.

The constraint / driver / handle / grouping helpers shared by the procedural rigs
(telescope / wheel / tube / shadow), **plus the armature/bone/Spline-IK/bind primitives** that
Maya carries as joint-chain / IK-handle / skinCluster machinery. Per the "relax the mirror where
concepts diverge" rule these are mapped to their Blender idioms — Maya **joints** → Armature
**bones**, ``ikSplineSolver`` IK handle → the **Spline IK bone constraint**, ``skinCluster`` →
**Armature-deform + automatic weights** — but they live here (shared) rather than buried in
``TubeRig``, because the tube strategies + any future bone rig genuinely share them (a deferred
"per-rig where needed" would just get re-implemented three times).

``import bpy`` is deferred into the call bodies, so importing this module / resolving the package
surface never needs a running Blender (matches the no-import-side-effects rule).
"""

import math
import re
from contextlib import contextmanager
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

import pythontk as ptk

from blendertk.core_utils._core_utils import CoreUtils


class RigUtils:
    """Constraint / driver / handle / grouping / armature helpers shared by the procedural rigs."""

    #: How true Blender holds a bone, of its size and its length: its axes that far out of
    #: length or square are its own rounding, and a tail that far off a joint is at it. It
    #: builds the rest of a bone that points nearly against its parent (a thigh under the
    #: hips) to 7.3e-5, and its IK takes such bones to 1.75e-4, another way at each frame:
    #: the most seen over 260 legs at every angle.
    BONE_NEAR = 3e-4

    # ----------------------------------------------------------------- resolution
    @staticmethod
    def resolve_object(obj):
        """An object or its name → the ``bpy`` object (``None`` if missing)."""
        import bpy

        if obj is None:
            return None
        return bpy.data.objects.get(obj) if isinstance(obj, str) else obj

    # ----------------------------------------------------------------- handles / grouping
    @staticmethod
    def create_locator(
        name="locator",
        location=(0, 0, 0),
        display_type="PLAIN_AXES",
        size=1.0,
        collection=None,
    ):
        """Create an Empty — Blender's analog of Maya's spaceLocator (a rig handle)."""
        import bpy

        loc = bpy.data.objects.new(name, None)
        loc.empty_display_type = display_type
        loc.empty_display_size = size
        loc.location = location
        (collection or bpy.context.collection).objects.link(loc)
        return loc

    @staticmethod
    def create_group(name="rig_grp", location=(0, 0, 0), children=None):
        """Create an Empty used as a transform group, parenting ``children`` under it (keeping
        each child's world transform). Mirror of mayatk's ``create_group``: typed a Maya
        group (``NodeUtils.set_maya_node_type``), so even childless it is no locator to
        selection, naming or the Maya send; its arrows stay as the handle."""
        import bpy

        from blendertk.node_utils._node_utils import NodeUtils

        grp = RigUtils.create_locator(name, location, display_type="ARROWS")
        NodeUtils.set_maya_node_type(grp, "group", look=False)
        if children:
            # matrix_world is lazy: settle the just-created group before parent_keep_transform reads
            # its matrix_world, else a non-origin group binds an identity parent-inverse and the
            # children double their offset (the matrix_world-is-lazy gotcha).
            bpy.context.view_layer.update()
            for child in children:
                RigUtils.parent_keep_transform(child, grp)
        return grp

    @staticmethod
    def parent_keep_transform(child, parent):
        """Parent ``child`` to ``parent`` without moving it in world space (Maya ``parent`` default)."""
        child.parent = parent
        child.matrix_parent_inverse = parent.matrix_world.inverted()
        return child

    @staticmethod
    def _take_parent_link(obj, source):
        """Give *obj* the parent link *source* has: the parent, its type with
        the bone / vertices it names, and the parent-inverse -- so *obj*, given
        *source*'s channels, evaluates exactly where *source* does, on a bone or
        vertex parent too. No parent leaves *obj* in the world.

        Parameters:
            obj (bpy.types.Object): The object to re-link.
            source (bpy.types.Object): The object whose link it takes.
        """
        obj.parent = source.parent  # every link write resets the inverse: it goes last
        if source.parent is not None:
            obj.parent_type = source.parent_type
            obj.parent_bone = source.parent_bone
            obj.parent_vertices = source.parent_vertices[:]
            obj.matrix_parent_inverse = source.matrix_parent_inverse.copy()

    # ----------------------------------------------------------------- locator rigs
    #: The custom property :meth:`create_locator_at_object` stamps on the two Empties it
    #: builds ("locator" / "group"): RIG membership, which tells :meth:`remove_locator`
    #: a rig's own group from any other group. (What Maya node each Empty stands for is
    #: :attr:`NodeUtils.MAYA_NODE_TYPE_PROP`, which the bridge reads.) The Scene
    #: Exporter exports custom properties, so both ride along as FBX user properties,
    #: which a records importer skips (it looks up the keys it owns).
    LOCATOR_RIG_PROP = "btk_locator_rig"

    #: A ring-drawn rig group's radius, in multiples of its locator's display size
    #: (``create_locator_at_object(group_display="ring")``): the circle clears the
    #: tips of the locator's axes, so it draws nothing at the center a click on the
    #: locator lands on.
    LOCATOR_RING_SCALE = 1.5

    @staticmethod
    def _locator_rig_role(obj):
        """``"locator"`` / ``"group"`` for an Empty of a locator rig, else ``None``.

        A rig is known by the stamp :meth:`create_locator_at_object` writes; one
        built before the stamp, by its names -- a ``<stem><locator>`` Empty under
        the ``<stem><group>`` Empty, in the naming convention's affixes (Blender's
        ``.001`` clash suffix ignored). Any Empty stamped a Maya locator is a
        ``"locator"`` too -- one the Maya pull brought in, rig or not -- as
        mayatk's :meth:`remove_locator` takes any locator.

        Parameters:
            obj (bpy.types.Object/None): The object to classify.

        Returns:
            (str/None): ``"locator"``, ``"group"`` or ``None``.
        """
        import pythontk as ptk

        from blendertk.node_utils._node_utils import NodeUtils

        if obj is None or obj.type != "EMPTY":
            return None
        stamp = obj.get(RigUtils.LOCATOR_RIG_PROP)
        if stamp in ("locator", "group"):
            return stamp
        if obj.get(NodeUtils.MAYA_NODE_TYPE_PROP) == "locator":
            return "locator"
        loc_rule = ptk.NamingConvention.get("locator")
        grp_rule = ptk.NamingConvention.get("group")

        def stem(o, rule):
            name = CoreUtils.strip_dup_suffix(o.name)
            if not rule.text or not rule.matches(name):
                return None
            prefix, suffix = rule.parts()
            return name[len(prefix) : len(name) - len(suffix)].casefold()

        def legacy_locator(o):
            grp = o.parent
            if grp is None or grp.type != "EMPTY":
                return False
            loc_stem = stem(o, loc_rule)
            return loc_stem is not None and loc_stem == stem(grp, grp_rule)

        if legacy_locator(obj):
            return "locator"
        if any(c.type == "EMPTY" and legacy_locator(c) for c in obj.children):
            return "group"
        return None

    @staticmethod
    def freeze_and_reanchor(objects=None, reanchor=True, **freeze_options):
        """Freeze Transforms -- mirror of ``mtk.RigUtils.freeze_and_reanchor``, the
        Freeze Transforms panel's one call: ``XformUtils.freeze_transforms`` with
        *freeze_options* (mayatk's keywords). *reanchor* is Maya's step (it restores
        the world anchor a Maya freeze collapses out of a GRP > LOC > GEO rig);
        Blender has no such step yet, so it is accepted for the shared call and
        ignored. *objects* None takes the selection. One undo step.

        Returns:
            (list): The objects baked; ``[]`` (nothing runs) with nothing selected.
        """
        from blendertk.core_utils._core_utils import CoreUtils
        from blendertk.xform_utils._xform_utils import XformUtils

        if objects is None:
            objects = CoreUtils.selected_objects()
        if not objects:
            return []
        return XformUtils.freeze_transforms(objects, **freeze_options)

    @staticmethod
    @CoreUtils.undoable
    def create_locator_at_object(
        objects,
        loc_scale=1.0,
        lock_translate=False,
        lock_rotation=False,
        lock_scale=False,
        grp_suffix=None,
        grp_affix_mode="auto",
        loc_suffix=None,
        loc_affix_mode="auto",
        obj_suffix=None,
        obj_affix_mode="auto",
        strip_digits=False,
        strip_trailing_underscores=True,
        strip_suffix=True,
        rotate_order="xyz",
        freeze_object=True,
        group_display="none",
    ):
        """Rig each object under a zeroed locator (Empty) at its origin, under a group Empty.

        Mirror of mayatk's ``RigUtils.create_locator_at_object`` (name + behavior), down
        to the channels: ``<base><grp>`` -> ``<base><loc>`` -> the object renamed
        ``<base><obj>``, locked as asked. The three names share one stem, stripped of
        the affixes in play (and of trailing digits / underscores when asked); nothing
        moves.

        - The group takes the object's place -- its parent link (object, bone or
          vertices) and parent-inverse -- and holds its pose at unit scale, as
          mayatk's group holds the object's translate / rotate. So it keeps following
          a posed bone, and the locator under it is never squashed by the object's
          scale. It draws nothing, as a Maya group
          (:attr:`NodeUtils.MAYA_GROUP_DISPLAY_SIZE`) -- or, as asked, a ring around
          the locator (*group_display*).
        - The locator sits on the group ZEROED -- identity channels and inverse -- so
          clearing it puts the rig back at rest, and draws at *loc_scale*.
        - The object re-links to the locator as a plain OBJECT child, frozen: its
          channels zero and its parent-inverse takes what they held (the scale the
          group does not), where Maya bakes it into the shape -- so no data changes
          and :meth:`remove_locator` hands every channel back. An object whose
          transform something writes (keys, an NLA strip, drivers, a constraint)
          keeps its channels, the inverse canceling the pose the group took, so its
          animation plays as before -- as mayatk's, which cancels it in the object's
          ``offsetParentMatrix``.

        A group -- an Empty standing for a Maya group (:meth:`NodeUtils.is_group`) --
        is rigged as an object is, on its origin and turned like it, and is never
        renamed; one whose origin nobody placed takes its contents' center, as mayatk's
        (:meth:`_locator_rig_pose`). The locator and group carry the Maya
        node type they stand for (:attr:`NodeUtils.MAYA_NODE_TYPE_PROP`), so the Maya
        send restores a locator and a group, and :attr:`LOCATOR_RIG_PROP`, which is how
        :meth:`remove_locator` knows a rig's group from the user's own. The new
        locators end up selected, as mayatk leaves them.

        Parameters:
            objects (obj/list): The objects (or names) to rig; unknown names skip.
            loc_scale (float): The locator's display size.
            lock_translate, lock_rotation, lock_scale (bool): Lock (or, False,
                unlock) the object's location / rotation / scale channels.
            grp_suffix, loc_suffix (str): Affix for the group / locator. ``None``
                takes the shared naming convention's ``group`` / ``locator`` entry
                ("_GRP" / "_LOC" as shipped) -- spelling AND placement.
            grp_affix_mode, loc_affix_mode (str): Placement of an explicit affix:
                "auto" (infer from the delimiter), "suffix" or "prefix".
            obj_suffix (str): Affix for the object. ``None`` resolves it per object
                from its OWN type (a mesh "_GEO", a camera "_CAM") via
                ``Naming.affix_for``, and strips whichever convention affix the
                name already carries; "" leaves the stem unaffixed. A group (an
                Empty with children) is never renamed -- the group Empty already
                holds that stem.
            obj_affix_mode (str): Placement of an explicit *obj_suffix*.
            strip_digits (bool): Strip trailing digits from the stem.
            strip_trailing_underscores (bool): Strip trailing underscores from it.
            strip_suffix (bool): Strip the affixes in play from it first.
            rotate_order (str): The locator's Euler order, Maya-spelled ("xyz",
                "zyx", ...; Blender's ``rotation_mode`` of the same letters
                applies the axes in the same sequence). Its FIRST letter is the
                local axis that spins through a single channel at any pose.
            freeze_object (bool): Freeze the object under the locator (mayatk's
                flag): zero its channels, its parent-inverse taking what they held.
                False keeps them, canceled by the parent-inverse. Driven channels
                are kept either way.
            group_display (str): How the group draws (Blender only: a Maya group
                has no display). "none" -- nothing, as a Maya group, though a
                repeat click on the locator's center cycles to it, as Blender cycles
                every object under a click. "ring" -- a circle around the locator
                (:attr:`LOCATOR_RING_SCALE` times its size): it marks the rig, gives
                the group a handle, and leaves the center to the locator. Either
                way the group exports, and goes to Maya, as a group.

        Returns:
            (list): The created locator Empties, in input order.

        Raises:
            ValueError: *rotate_order* is not an Euler order, or *group_display*
                not "none" / "ring".
        """
        import re

        import bpy
        import pythontk as ptk
        from mathutils import Matrix

        import blendertk as btk
        from blendertk.core_utils._core_utils import CoreUtils
        from blendertk.edit_utils.naming._naming import Naming
        from blendertk.node_utils._node_utils import NodeUtils

        rotation_mode = str(rotate_order).upper()
        if sorted(rotation_mode) != ["X", "Y", "Z"]:
            raise ValueError(f"Invalid rotate order {rotate_order!r}.")
        if group_display not in ("none", "ring"):
            raise ValueError(f"Invalid group display {group_display!r}.")

        def rule(affix, mode, key):
            if affix is None:
                return ptk.NamingConvention.get(key)
            return ptk.AffixRule(affix, mode)

        grp_rule = rule(grp_suffix, grp_affix_mode, "group")
        loc_rule = rule(loc_suffix, loc_affix_mode, "locator")
        by_type = obj_suffix is None
        obj_rule = None if by_type else ptk.AffixRule(obj_suffix, obj_affix_mode)
        # By type, a name may carry the affix of a type it is not (a camera an
        # earlier run wrote as "_GEO"), so the whole convention vocabulary is
        # strippable. Longest first: "_SG" would otherwise eat the tail of "_LSG".
        strip = {grp_rule.text, loc_rule.text}
        strip |= set(ptk.NamingConvention.all_affixes()) if by_type else {obj_rule.text}
        strip = tuple(sorted((a for a in strip if a), key=lambda a: (-len(a), a)))

        def stem(name):
            base = ptk.format_suffix(
                name,
                suffix="",
                strip=strip if strip_suffix else (),
                strip_trailing_ints=strip_digits,
            )
            if strip_trailing_underscores:
                base = re.sub(r"_+$", "", base)
            return base or name  # the affixes consumed the whole name: keep it

        if not isinstance(objects, (list, tuple, set)):
            objects = [objects]
        # One rig per object, in input order (a dict keeps first-seen order).
        resolved = map(RigUtils.resolve_object, objects)
        targets = list({o.as_pointer(): o for o in resolved if o is not None}.values())
        groups = [NodeUtils.is_group(o) for o in targets]
        if any(groups):
            # A group's rig sits on its contents, so their worlds must be current
            # (a fresh object's matrix_world is identity until a depsgraph update).
            bpy.context.view_layer.update()
        # Every pose is read before anything is rigged: a rig built for one object
        # adds Empties that a later group's contents would count, unevaluated.
        poses = [RigUtils._locator_rig_pose(o, g) for o, g in zip(targets, groups)]

        locators = []
        for o, is_group, pose in zip(targets, groups, poses):
            coll = (
                o.users_collection[0]
                if o.users_collection
                else bpy.context.scene.collection
            )
            base = stem(o.name)
            if not is_group:
                # Classified before anything moves, and renamed FIRST: Blender
                # names are global, and the locator may want the very name the
                # object gives up (an empty locator affix names it the bare stem).
                child_rule = Naming.affix_for(o) if by_type else obj_rule
                if by_type and not child_rule.text:
                    # An unmapped type has no entry to follow; keep the mesh
                    # affix over a bare rename.
                    child_rule = ptk.NamingConvention.get("mesh")
                # .apply honors placement and is idempotent.
                new_name = child_rule.apply(base)
                if new_name and o.name != new_name:
                    o.name = new_name
            # Blender's world is parent.world @ matrix_parent_inverse @
            # matrix_basis, so everything below is solved against the BASIS: the
            # group shares the object's link and inverse, and its channels act
            # where the object's did.
            channels = o.matrix_basis.copy()

            # The group takes the object's place -- link and inverse -- and holds
            # its pose, so a bone-parented prop keeps following its bone.
            grp = bpy.data.objects.new(grp_rule.apply(base), None)
            if group_display == "ring":
                # The stamp alone keeps a CIRCLE a group: the send reads an
                # unstamped one as a deliberate locator.
                grp.empty_display_type = "CIRCLE"
                grp.empty_display_size = loc_scale * RigUtils.LOCATOR_RING_SCALE
                NodeUtils.set_maya_node_type(grp, "group", look=False)
            else:
                grp.empty_display_type = "PLAIN_AXES"
                NodeUtils.set_maya_node_type(grp, "group")
            grp[RigUtils.LOCATOR_RIG_PROP] = "group"
            coll.objects.link(grp)
            RigUtils._take_parent_link(grp, o)
            grp.matrix_basis = pose
            pose = grp.matrix_basis.copy()  # exactly as its channels hold it

            # The locator sits on the group ZEROED: a new object's channels and
            # inverse are identity, and the parent write keeps them so.
            loc = bpy.data.objects.new(loc_rule.apply(base), None)
            loc.empty_display_type = "PLAIN_AXES"
            loc.empty_display_size = loc_scale
            loc.rotation_mode = rotation_mode
            NodeUtils.set_maya_node_type(loc, "locator")
            loc[RigUtils.LOCATOR_RIG_PROP] = "locator"
            coll.objects.link(loc)
            loc.parent = grp

            # The object re-links to the locator as a plain OBJECT child (a bone or
            # vertex link means nothing under an Empty; the inverse goes last --
            # every link write resets it). Driven channels ARE the animation, so
            # they stay, the inverse canceling the pose the group took.
            o.parent = loc
            o.parent_type = "OBJECT"
            o.parent_bone = ""
            if freeze_object and not NodeUtils._transforms_driven(o):
                o.matrix_parent_inverse = pose.inverted_safe() @ channels
                # matrix_basis counts the deltas, so they zero with the rest.
                o.delta_location = (0.0, 0.0, 0.0)
                o.delta_rotation_euler = (0.0, 0.0, 0.0)
                o.delta_rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
                o.delta_scale = (1.0, 1.0, 1.0)
                o.matrix_basis = Matrix.Identity(4)
            else:
                o.matrix_parent_inverse = pose.inverted_safe()
            o.lock_location = (lock_translate,) * 3
            o.lock_rotation = (lock_rotation,) * 3
            o.lock_scale = (lock_scale,) * 3
            locators.append(loc)
        if locators:  # nothing rigged leaves the selection alone, as mayatk's
            # The windowless context's view layer is the scene's default, not the
            # window's: select inside the override.
            with CoreUtils.window_context_override():
                btk.Selection._apply_selection_mode(locators, "replace")
        return locators

    @staticmethod
    def _locator_rig_pose(obj, is_group):
        """The channels a locator rig's group takes for *obj*: its pose, never its scale.

        The group shares *obj*'s parent link and inverse, so these act where *obj*'s
        own channels do: their location and rotation, at unit scale. The one exception
        is a group (*is_group*) whose origin nobody placed: still at its parent's and
        clear of its contents, as an Empty that things were parented to has. Its rig
        goes to the world bounding-box center of the contents, held in that same space.
        Twin of mayatk's ``_locator_rig_matrix``.

        Parameters:
            obj (bpy.types.Object): The object to rig.
            is_group (bool): Whether *obj* stands for a Maya group.

        Returns:
            (mathutils.Matrix): The group's ``matrix_basis``.
        """
        from mathutils import Matrix, Vector

        from blendertk.xform_utils._xform_utils import XformUtils

        channels = obj.matrix_basis
        location, rotation, _scale = channels.decompose()
        contents = list(obj.children_recursive) if is_group else []
        if contents:
            point = obj.matrix_world.translation
            origin = obj.parent.matrix_world.translation if obj.parent else Vector()
            low, high = (
                XformUtils.get_bounding_box(contents, key) for key in ("min", "max")
            )
            if (point - origin).length < 1e-5 and any(
                not a - 1e-5 <= p <= b + 1e-5 for a, p, b in zip(low, point, high)
            ):
                # The space the channels act in: the world they evaluate to, less them.
                space = obj.matrix_world @ channels.inverted_safe()
                location = space.inverted_safe() @ ((Vector(low) + Vector(high)) / 2.0)
        return Matrix.LocRotScale(location, rotation, None)

    @staticmethod
    @CoreUtils.undoable
    def remove_locator(objects=None):
        """Dissolve locator rigs: the inverse of :meth:`create_locator_at_object`.

        Mirror of mayatk's ``RigUtils.remove_locator``: each locator in *objects*
        is removed after its children -- their channels unlocked -- go back where
        the rig took them from, world transforms intact (a bare delete pops them
        back to their raw local matrix). They take the parent link of the
        locator's group, landing under the group's parent (mayatk's grandparent)
        -- on its bone, for a bone-parented prop -- or in the world for a rig at
        the scene root. The group goes with its locator when that leaves it
        childless.

        Blender has no locator shape, so a locator is an Empty of a locator RIG, or
        any Empty stamped a Maya locator -- one the Maya pull brought in -- as
        mayatk takes any locator (:meth:`_locator_rig_role`); any other Empty -- a
        user's own group -- is skipped, as mayatk skips anything that is not a
        locator. A rig's group names its rig, so selecting it (in the outliner: it
        draws nothing) dissolves the rig. Only a rig's own group is ever skipped
        over or deleted -- a locator the user moved under their own Empty hands its
        children to that Empty.

        Parameters:
            objects (obj/list): The locators or their groups (or their names);
                ``None``: the selection.

        Returns:
            (list): The names of the locators removed (empty when no locator rig
            was given -- the caller's cue to say so).
        """
        import bpy

        role = RigUtils._locator_rig_role
        if objects is None:
            objects = CoreUtils.selected_objects()
        elif not isinstance(objects, (list, tuple, set)):
            objects = [objects]
        locators = []
        for o in (RigUtils.resolve_object(x) for x in objects):
            kind = role(o)
            if kind == "locator":
                found = [o]
            elif kind == "group":
                found = [c for c in o.children if role(c) == "locator"]
            else:
                found = []
            locators.extend(loc for loc in found if loc not in locators)

        def group_of(loc):
            """The rig's own group, while the locator still sits in one."""
            return loc.parent if role(loc.parent) == "group" else None

        if locators:
            # The worlds read below must be current: a rig built earlier in the
            # same script has not been evaluated yet.
            bpy.context.view_layer.update()
        for loc in locators:
            # The link the children take: the rig's group's (or the locator's own,
            # when its group is gone), then on past any LISTED locator and its
            # group, dissolved too -- so no child is handed to an Empty about to
            # be deleted.
            host = group_of(loc) or loc
            while host.parent is not None and host.parent in locators:
                host = group_of(host.parent) or host.parent
            for child in list(loc.children):
                if child in locators:
                    continue  # a listed locator dies anyway -- leave it parented
                child.lock_location = (False,) * 3
                child.lock_rotation = (False,) * 3
                child.lock_scale = (False,) * 3
                world = child.matrix_world.copy()
                RigUtils._take_parent_link(child, host)
                if child.parent is None:
                    child.matrix_basis = world
                else:
                    # The channels that hold *world* under the host's link,
                    # which carries the host's channels to the host's world
                    # (the rig's Empties have no constraints of their own).
                    # Solved here, not by the matrix_world setter: that cannot
                    # place a VERTEX parent (the original mesh has no evaluated
                    # verts).
                    child.matrix_basis = (
                        host.matrix_basis @ host.matrix_world.inverted_safe() @ world
                    )
        # The rigs' groups, collected before the deletes below invalidate the
        # locators' references.
        groups = []
        for loc in locators:
            grp = group_of(loc)
            if grp is not None and grp not in groups:
                groups.append(grp)
        removed = [loc.name for loc in locators]
        for loc in locators:
            bpy.data.objects.remove(loc, do_unlink=True)
        for grp in groups:
            if not grp.children:  # only a group left childless goes
                bpy.data.objects.remove(grp, do_unlink=True)
        return removed

    # ----------------------------------------------------------------- the Rigging menu
    @staticmethod
    @CoreUtils.undoable
    def add_locator(size=1.0, rotate_order="xyz"):
        """Add a lone locator the way Blender's Add menu adds an Empty: at the 3D
        cursor, selected and active -- typed a Maya locator
        (``NodeUtils.set_maya_node_type``), so it stays one once something is
        parented under it. Mirror of mayatk's ``RigUtils.add_locator`` (Maya's
        Create > Locator, at the origin). Object Mode first. One undo step.

        Parameters:
            size (float): The Empty's display size.
            rotate_order (str): Its Euler order, Maya-spelled ("xyz", "zyx", ...).

        Returns:
            (bpy.types.Object): The new locator Empty.

        Raises:
            ValueError: *rotate_order* is not an Euler order.
            RuntimeError: Blender refused to add it.
        """
        import bpy

        from blendertk.node_utils._node_utils import NodeUtils

        rotation_mode = str(rotate_order).upper()
        if sorted(rotation_mode) != ["X", "Y", "Z"]:
            raise ValueError(f"Invalid rotate order {rotate_order!r}.")
        CoreUtils.ensure_object_mode()
        # Windowless (tentacle's Qt timer), the op would address the scene's
        # default view layer, not the window's.
        with CoreUtils.window_context_override():
            bpy.ops.object.empty_add(type="PLAIN_AXES", radius=float(size))
        loc = CoreUtils.active_object()
        if loc is None or loc.type != "EMPTY":
            raise RuntimeError("Locator creation failed: the new object is not an Empty.")
        loc.rotation_mode = rotation_mode
        NodeUtils.set_maya_node_type(loc, "locator")
        return loc

    #: ``{name: (bpy.ops.object operator, its properties)}`` behind
    #: :meth:`create_utility_node`.
    _UTILITY_NODE_OPS = {
        "Armature": ("armature_add", {}),
        "Empty": ("empty_add", {"type": "PLAIN_AXES"}),
    }
    #: The rigging utility objects :meth:`create_utility_node` adds. Mirror of
    #: mayatk's ``RigUtils.UTILITY_NODES`` (its joints, IK handle, lattice and
    #: cluster).
    UTILITY_NODES = tuple(_UTILITY_NODE_OPS)

    @staticmethod
    @CoreUtils.undoable
    def create_utility_node(node_type):
        """Add a rigging utility object the way Blender's Add menu does -- an
        "Armature" (one bone) or an "Empty" -- at the 3D cursor, selected and
        active. Mirror of mayatk's ``RigUtils.create_utility_node``. Object Mode
        first. One undo step.

        Returns:
            (bpy.types.Object): The new object.

        Raises:
            ValueError: *node_type* is not one of :attr:`UTILITY_NODES`.
            RuntimeError: Blender refused to add it.
        """
        import bpy

        if node_type not in RigUtils._UTILITY_NODE_OPS:
            raise ValueError(
                f"Unknown utility node {node_type!r}; expected one of "
                f"{RigUtils.UTILITY_NODES}."
            )
        op, props = RigUtils._UTILITY_NODE_OPS[node_type]
        CoreUtils.ensure_object_mode()
        with CoreUtils.window_context_override():
            getattr(bpy.ops.object, op)(**props)
        return CoreUtils.active_object()

    #: ``{name: "category.operator"}`` behind :meth:`auto_rig`: the bundled Rigify
    #: add-on's operators.
    _AUTO_RIG_OPS = {
        "Human Meta-Rig": "object.armature_human_metarig_add",
        "Basic Human Meta-Rig": "object.armature_basic_human_metarig_add",
        "Generate Rig": "pose.rigify_generate",
    }
    #: Blender's character auto-rigging steps, as :meth:`auto_rig` names them.
    #: Mirror of mayatk's ``RigUtils.AUTO_RIGS`` (Quick Rig, HumanIK).
    AUTO_RIGS = tuple(_AUTO_RIG_OPS)

    @staticmethod
    def _enable_rigify():
        """Enable the bundled Rigify add-on (idempotent). True when available."""
        import addon_utils

        try:
            # ``enable`` returns the add-on module on success and None on failure:
            # it logs the traceback instead of raising, so the return value is
            # the only reliable failure signal.
            return addon_utils.enable("rigify", default_set=True) is not None
        except Exception:  # noqa: BLE001 - an add-on that will not load is "unavailable"
            return False

    @staticmethod
    @CoreUtils.undoable
    def auto_rig(rig_type):
        """Run Blender's character auto-rigger, the bundled Rigify add-on
        (enabled on demand): add a human or basic human meta-rig at the 3D
        cursor, or generate the control rig from the active meta-rig. Mirror of
        mayatk's ``RigUtils.auto_rig`` (Quick Rig / HumanIK). One undo step.

        Returns:
            (bpy.types.Object/None): The active object afterwards.

        Raises:
            ValueError: *rig_type* is not one of :attr:`AUTO_RIGS`, or Generate
                Rig with no active meta-rig armature.
            RuntimeError: Rigify could not be enabled, or its operator failed.
        """
        import bpy

        op_path = RigUtils._AUTO_RIG_OPS.get(rig_type)
        if op_path is None:
            raise ValueError(
                f"Unknown auto-rigger {rig_type!r}; expected one of {RigUtils.AUTO_RIGS}."
            )
        if not RigUtils._enable_rigify():
            raise RuntimeError("The Rigify add-on could not be enabled.")
        if op_path.startswith("pose."):
            active = CoreUtils.active_object()
            if active is None or active.type != "ARMATURE":
                raise ValueError(f"{rig_type} requires an active meta-rig armature.")
        category, name = op_path.split(".")
        try:
            # The meta-rig add / generate ops read the active object from SCREEN
            # context (dead in the Qt-pump state).
            with CoreUtils.window_context_override():
                getattr(getattr(bpy.ops, category), name)()
        except AttributeError as error:  # Rigify enabled, its operators absent
            raise RuntimeError(f"{rig_type} is unavailable: {error}") from error
        return CoreUtils.active_object()

    #: The channel groups each :meth:`lock_transforms` scope names.
    _LOCK_SCOPE_CHANNELS = {
        "all": ("location", "rotation", "scale"),
        "translate": ("location",),
        "rotate": ("rotation",),
        "scale": ("scale",),
    }
    #: A channel group's attributes as mayatk names them.
    _CHANNEL_ATTRS = {
        "location": ("tx", "ty", "tz"),
        "rotation": ("rx", "ry", "rz"),
        "scale": ("sx", "sy", "sz"),
    }
    #: What :meth:`lock_transforms` can lock. Mirror of mayatk's
    #: ``RigUtils.LOCK_SCOPES`` less its channel-box scopes: Blender has none.
    LOCK_SCOPES = tuple(_LOCK_SCOPE_CHANNELS)

    @staticmethod
    @CoreUtils.undoable
    def lock_transforms(objects=None, lock=True, scope="all"):
        """Lock or unlock objects' transform channels (``lock_location`` /
        ``lock_rotation`` / ``lock_scale``). Mirror of mayatk's
        ``RigUtils.lock_transforms``. One undo step.

        Parameters:
            objects (obj/list): The objects (or names); ``None``: the selection.
            lock (bool): Lock (True) or unlock (False).
            scope (str): One of :attr:`LOCK_SCOPES`.

        Returns:
            (tuple): ``(objects, attributes)``, the attributes Maya-spelled
            (``tx`` ... ``sz``) as mayatk's; ``([], [])`` with nothing selected.

        Raises:
            ValueError: A *scope* not in :attr:`LOCK_SCOPES` (mayatk's "auto" and
                "channel_box" included: Blender has no channel box).
        """
        if scope not in RigUtils.LOCK_SCOPES:
            raise ValueError(
                f"Unknown lock scope {scope!r}; Blender's are {RigUtils.LOCK_SCOPES} "
                "(it has no channel box)."
            )
        if objects is None:
            objects = CoreUtils.selected_objects()
        else:
            objects = [
                o
                for o in (RigUtils.resolve_object(x) for x in ptk.make_iterable(objects))
                if o is not None
            ]
        if not objects:
            return [], []
        channels = RigUtils._LOCK_SCOPE_CHANNELS[scope]
        for obj in objects:
            RigUtils.lock_channels(obj, **{c: (bool(lock),) * 3 for c in channels})
        return objects, [a for c in channels for a in RigUtils._CHANNEL_ATTRS[c]]

    @staticmethod
    @CoreUtils.undoable
    def rebind_skin_clusters(meshes=None, temp_dir=None, inherits_transform=None):
        """Rebind skinned meshes: point each one's Armature modifiers at their
        armature again. Mirror of mayatk's ``RigUtils.rebind_skin_clusters``
        (a skinCluster rebind there), with its summary.

        A mesh's armature is its Armature modifier's, else its armature parent,
        else the first armature among *meshes* (so selecting meshes and their
        armature binds an unskinned mesh to it). The modifiers are re-pointed in
        place: remove + re-add would lose the stack order, per-modifier settings
        and layered multi-armature setups, and re-assigning ``.object`` (the same
        value included) is what makes the depsgraph rebind. A mesh with no
        modifier gets one, deforming by its vertex groups. Weights live in the
        vertex groups, so they are kept. One undo step.

        Parameters:
            meshes (obj/list): Objects (or names); ``None``: every mesh in the
                scene with an Armature modifier. Armatures among them are bind
                targets, not inputs.
            temp_dir, inherits_transform: mayatk's, accepted for the panel both
                hosts share: Blender keeps the weights in vertex groups (never on
                disk) and has no ``inheritsTransform``.

        Returns:
            dict: ``"rebound"`` / ``"no_skin_cluster"`` / ``"wrong_type"`` (object
            names) and ``"failed"`` (``(name, error)`` pairs), as mayatk's.
        """
        import bpy

        result = {"rebound": [], "no_skin_cluster": [], "wrong_type": [], "failed": []}
        if meshes is None:
            objects = [
                o
                for o in bpy.data.objects
                if o.type == "MESH" and any(m.type == "ARMATURE" for m in o.modifiers)
            ]
        else:
            objects = [
                o
                for o in (RigUtils.resolve_object(m) for m in ptk.make_iterable(meshes))
                if o is not None
            ]
        fallback = next((o for o in objects if o.type == "ARMATURE"), None)
        for obj in objects:
            if obj.type == "ARMATURE":
                continue  # a bind target, not a skin
            if obj.type != "MESH":
                result["wrong_type"].append(obj.name)
                print(f"[SKIP] Not a mesh: {obj.name}")
                continue
            try:
                mods = [m for m in obj.modifiers if m.type == "ARMATURE"]
                arm = next((m.object for m in mods if m.object), None)
                if arm is None and obj.parent is not None and obj.parent.type == "ARMATURE":
                    arm = obj.parent
                arm = arm or fallback
                if arm is None:
                    result["no_skin_cluster"].append(obj.name)
                    print(f"[SKIP] No armature: {obj.name}")
                    continue
                if mods:
                    for mod in mods:
                        mod.object = mod.object or arm
                else:
                    mod = obj.modifiers.new(name="Armature", type="ARMATURE")
                    mod.object = arm
                    mod.use_vertex_groups = True
                result["rebound"].append(obj.name)
            except (RuntimeError, TypeError, ReferenceError) as error:
                result["failed"].append((obj.name, str(error)))
                print(f"[FAIL] {obj.name}: {error}")
        return result

    @staticmethod
    @CoreUtils.undoable
    def connect_switch_to_constraint(
        constraint_node=None,
        constraint_targets=None,
        attr_name="parent_switch",
        overwrite_existing=False,
        node=None,
        weighted=False,
        anchor=None,
    ):
        """Drive an object's constraints from one switch property. Mirror of
        mayatk's ``RigUtils.connect_switch_to_constraint`` (a switch attribute
        driving a constraint node's target weights): Blender has no constraint
        nodes, so *constraint_node* is the CONSTRAINED object and its targeted
        constraints are the switch's targets.

        The switch is a custom property on *node* (the constrained object by
        default), 0 to targets - 1, driving each constraint's influence: snapped
        to the nearest index, or -- *weighted* -- blended, falling off linearly
        with the distance from each index. An *anchor* name adds an Empty at the
        world origin as one more (Copy Transforms) target first. One undo step.

        Parameters:
            constraint_node (obj/str): The constrained object; ``None``: the
                active object.
            constraint_targets (list): Only the constraints targeting these
                (objects or names); ``None``: every targeted constraint.
            attr_name (str): The switch property's name.
            overwrite_existing (bool): Replace an existing property of that name;
                False leaves it, and builds nothing.
            node (obj/str): The object to hold the property.
            weighted (bool): Blend between targets instead of snapping.
            anchor (str): The name of an Empty to add as a target.

        Returns:
            dict: ``"switch_attr"`` (the property's path, ``'<object>["<name>"]'``),
            ``"constraints"`` (their names) and ``"anchor_helper"`` when one was
            made; ``{}`` when the property exists and *overwrite_existing* is off.

        Raises:
            ValueError: No object, or fewer than two targets (the anchor counted).
        """
        import bpy

        obj = (
            CoreUtils.active_object()
            if constraint_node is None
            else RigUtils.resolve_object(constraint_node)
        )
        if obj is None:
            raise ValueError("Nothing selected: select the constrained object.")
        holder = RigUtils.resolve_object(node) if node is not None else obj
        targets = (
            None
            if constraint_targets is None
            else {RigUtils.resolve_object(t) for t in ptk.make_iterable(constraint_targets)}
        )
        constraints = [
            c
            for c in obj.constraints
            if getattr(c, "target", None) and (targets is None or c.target in targets)
        ]
        if len(constraints) + (1 if anchor else 0) < 2:
            raise ValueError(
                f"A constraint switch needs 2+ targeted constraints on '{obj.name}' "
                "(add them, or name an anchor to add one)."
            )
        if attr_name in holder and not overwrite_existing:
            print(f"[connect_switch_to_constraint] '{holder.name}[\"{attr_name}\"]' exists.")
            return {}
        result = {}
        if anchor:
            helper = bpy.data.objects.new(anchor, None)
            helper.empty_display_type = "PLAIN_AXES"
            # The scene's root collection: ``bpy.context.collection`` is screen
            # context (an AttributeError from tentacle's Qt pump).
            bpy.context.scene.collection.objects.link(helper)
            con = obj.constraints.new(type="COPY_TRANSFORMS")
            con.target = helper
            constraints.append(con)
            result["anchor_helper"] = helper.name
        count = len(constraints)
        if attr_name in holder:
            del holder[attr_name]
        holder[attr_name] = 0.0
        try:  # clamp the property's slider to the valid index range
            holder.id_properties_ui(attr_name).update(min=0.0, max=float(count - 1))
        except (AttributeError, TypeError):
            pass
        for index, con in enumerate(constraints):
            con.driver_remove("influence")
            driver = RigUtils._driver_add(con, "influence").driver
            var = driver.variables.new()
            var.name = "s"
            var.type = "SINGLE_PROP"
            var.targets[0].id = holder
            var.targets[0].data_path = f'["{attr_name}"]'
            # Only abs() (always in Blender's restricted driver namespace; round()
            # is not guaranteed). Weighted: a triangular falloff; snapped: 1 when
            # this index is the nearest.
            driver.expression = (
                f"max(0.0, 1.0 - abs(s - {index}))"
                if weighted
                else f"1.0 if abs(s - {index}) < 0.5 else 0.0"
            )
        result["switch_attr"] = f'{holder.name}["{attr_name}"]'
        result["constraints"] = [c.name for c in constraints]
        return result

    # ----------------------------------------------------------------- armature / bones
    @staticmethod
    @contextmanager
    def _active_mode(obj, mode):
        """*obj*'s data in *mode* (``EDIT``) while the block runs, what was active left in OBJECT mode.

        Blender edits bones, and a curve by its operators, in Edit Mode alone, and to enter and leave
        that works out the whole scene the object is in, a few times over. So the data is edited on an
        object of its own that is nothing but that data, in a scene of its own: it costs what the data
        does, not the scene, and neither what hides *obj* nor what plays it counts. Each armature that
        wears the bones has a pose of those there are now, worked out where it stands."""
        import bpy

        from blendertk.core_utils._core_utils import CoreUtils

        data = obj.data
        # The window's context: windowless, an operator finds no active object.
        with CoreUtils.window_context_override():
            active = bpy.context.view_layer.objects.active
            if active is not None and getattr(active, "mode", "OBJECT") != "OBJECT":  # that may be this data
                bpy.ops.object.mode_set(mode="OBJECT")
            worn = bpy.data.objects.new("Edited", data)
            try:
                with CoreUtils.scene_apart([worn]) as scene:
                    layer = scene.view_layers[0]
                    layer.objects.active = worn
                    with bpy.context.temp_override(scene=scene, view_layer=layer, active_object=worn, object=worn, edit_object=worn):
                        bpy.ops.object.mode_set(mode=mode)
                        try:
                            yield
                        finally:
                            bpy.ops.object.mode_set(mode="OBJECT")
            finally:
                bpy.data.objects.remove(worn)
                if active is not None and bpy.context.view_layer.objects.active != active:  # edited in the scene itself
                    bpy.context.view_layer.objects.active = active
            if obj.type == "ARMATURE":
                users = [user for user in bpy.data.objects if user.data == data and user.is_editable]
                for user in users:
                    user.data = data  # Blender makes its pose of the bones there are now
                CoreUtils.evaluate(users)

    @staticmethod
    def create_armature(name="armature", location=(0, 0, 0), collection=None):
        """Create an empty Armature object (Maya's joint-chain container). Bones are added with
        :meth:`add_bone_chain`."""
        import bpy

        data = bpy.data.armatures.new(name)
        obj = bpy.data.objects.new(name, data)
        obj.location = location
        (collection or bpy.context.collection).objects.link(obj)
        return obj

    @staticmethod
    def add_bone_chain(armature, points, prefix="bone", connect=True, radius=None):
        """Build a connected bone chain through world-space *points* — Maya's ``generate_joint_chain``
        analog (head[i] = points[i], tail[i] = points[i+1], so N points → N-1 bones). Returns the
        ordered bone names. The points are converted into the armature's local space, so the chain
        sits on the centerline regardless of where the armature object is. *radius* (optional) sets
        each bone's ``head_radius``/``tail_radius`` — Maya's per-joint ``.radius`` (viewport display
        size, also reused as control scale)."""
        from mathutils import Vector

        mw_inv = armature.matrix_world.inverted()
        pts = [mw_inv @ Vector(p) for p in points]
        names = []
        with RigUtils._active_mode(armature, "EDIT"):
            ebones = armature.data.edit_bones
            prev = None
            for i in range(len(pts) - 1):
                b = ebones.new(f"{prefix}_{i:02d}")
                b.head = pts[i]
                b.tail = pts[i + 1]
                if radius is not None:
                    b.head_radius = b.tail_radius = float(radius)
                if prev is not None:
                    b.parent = prev
                    b.use_connect = connect
                prev = b
                names.append(b.name)
        return names

    @staticmethod
    def add_bone(
        armature, name, head, tail, parent=None, connect=False, radius=None, deform=True
    ):
        """Add ONE bone to an existing armature at world-space *head*/*tail* — the single-bone
        analog of :meth:`add_bone_chain`, for anchor/helper bones grafted onto an already-built
        rig. *parent* is an existing bone name to parent under (``connect`` snaps this bone's head to
        it). ``deform`` flags it for Armature-deform (``use_deform``). Points are converted to the
        armature's local space (like :meth:`add_bone_chain`). Returns the created bone name — Blender
        uniquifies collisions, so use the return value (e.g. as the deform vertex-group name)."""
        from mathutils import Vector

        mw_inv = armature.matrix_world.inverted()
        with RigUtils._active_mode(armature, "EDIT"):
            ebones = armature.data.edit_bones
            b = ebones.new(name)
            b.head = mw_inv @ Vector(head)
            b.tail = mw_inv @ Vector(tail)
            if radius is not None:
                b.head_radius = b.tail_radius = float(radius)
            if parent is not None:
                b.parent = ebones.get(parent)
                b.use_connect = connect
            b.use_deform = deform
            created = b.name
        return created

    @staticmethod
    def _detach_connected_children(bone):
        """Unglue every child of *bone* whose head is locked to its TAIL, so an edit
        to this bone cannot move another one. Returns how many were detached.

        `use_connect` is Blender's "my head IS my parent's tail", so any edit that
        moves the tail drags the child -- a REST change. At rest that is invisible,
        because the pose follows the rest; under a BAKED pose (what every pull
        writes) it moves the skin. A carrier's bind is authored data and a bone's
        drawn length is a guess, so when the two disagree it is the glue that gives.
        """
        detached = 0
        for child in bone.children:
            if child.use_connect:
                child.use_connect = False
                detached += 1
        return detached

    @staticmethod
    def set_bone_heads(armature, heads):
        """Move bones by NAME — ``{bone: (x, y, z)}``, the new HEAD in armature space.
        Returns the number moved; a name with no bone, and a bone already within
        float32 reach of that point, are skipped.

        The WHOLE bone translates — head and tail together — so its direction, length
        and roll are unchanged. Connected neighbors are unglued first, this bone's
        own ``use_connect`` included (a head glued to a parent's tail cannot move at
        all), so nothing else shifts with it. That still makes this the opposite of
        :meth:`set_bone_lengths`: a head is part of the rest matrix every deform
        reads, so moving a bone ANYTHING is weighted to shifts the skin under a baked
        pose. Only move a bone nothing deforms from — a carrier's synthetic anchor —
        and the caller owns that check.
        """
        from mathutils import Vector

        moved = 0
        with RigUtils._active_mode(armature, "EDIT"):
            ebones = armature.data.edit_bones
            for name, head in dict(heads).items():
                bone = ebones.get(name)
                if bone is None:
                    continue
                target = Vector(head)
                delta = target - bone.head
                # Same float32 reasoning as set_bone_lengths: a head is an ABSOLUTE
                # coordinate, so a no-op write still re-quantizes it.
                if delta.length <= 1e-6 * (1.0 + target.length):
                    continue
                RigUtils._detach_connected_children(bone)
                bone.use_connect = False
                tail = Vector(bone.tail)
                bone.head = target
                bone.tail = tail + delta
                moved += 1
        return moved

    @staticmethod
    def set_bone_lengths(armature, lengths):
        """Resize bones by NAME — ``{bone: length}``, in the armature's own units.
        Returns the number resized; a name with no bone, a length that is not
        positive, and a bone already at that length are all skipped.

        Only the tail moves, and only along the bone's existing axis: the head,
        direction and roll stay, so the rest matrix every deform reads is
        untouched and the pose is not disturbed. A child bone CONNECTED to this
        one is disconnected first -- its head is glued to this tail and would
        otherwise be dragged, which is a rest change and moves a baked pose's
        skin (0.35 m on a 0.6 m resize, measured). Verified on a scaled, rotated,
        rolled, flat-parented chain: the deformed vertices moved 0.0, parent
        bones included (a child's rest offset is stored from its parent's TAIL,
        and Blender recomputes it from the edit bones).

        The one residual is float32: a tail is stored as an absolute coordinate,
        so writing one re-quantizes it, and the further the bone sits from its
        armature's origin the coarser that step is. Measured on production wire
        looms 250 units out, sizing a whole skeleton moves vertices 0.4-22 µm --
        an order below the pull's own 0-300 µm. A no-op write costs the same, so a
        bone already within float32 reach of the requested length is left alone,
        which also makes repeated calls converge instead of drifting.

        Bone length is a carrier's guess, not authored data: FBX and USD store no
        length, so both importers infer one from the distance to a bone's
        children and fall back to the parent's when there are none. That guess is
        wrong for any skeleton whose hierarchy was flattened for export — see
        ``MayaSceneImport``'s ``bones`` manifest section, which replays the
        lengths the flatten removed.
        """
        resized = 0
        with RigUtils._active_mode(armature, "EDIT"):
            ebones = armature.data.edit_bones
            for name, length in dict(lengths).items():
                bone = ebones.get(name)
                if bone is None or not length or float(length) <= 0.0:
                    continue
                # What a write could even land on: float32 resolution scales with
                # the coordinate magnitude, and a tail is stored ABSOLUTE, so a
                # difference under this would only re-quantize it. Too tight a
                # tolerance is worse than none -- it rewrites on every call and
                # drifts (measured on a rig 250 units out, converging over passes).
                if abs(bone.length - float(length)) <= 1e-6 * (1.0 + bone.head.length):
                    continue
                RigUtils._detach_connected_children(bone)
                bone.length = float(length)
                resized += 1
        return resized

    @staticmethod
    def get_bone_chain_from_root(armature, bone_name=None, reverse=False):
        """Walk a single-path bone chain from a root bone — mirror of mayatk's
        ``RigUtils.get_joint_chain_from_root``. *bone_name* defaults to the armature's active bone
        (``data.bones.active``, set by the last bone clicked in Pose/Edit mode and persisted into
        Object mode — so the user doesn't need to stay in Pose mode to also select the mesh),
        falling back to the first parentless bone (a simple chain has exactly one). Descends via
        each bone's FIRST child only, same single-path assumption Maya's version makes — a
        branching skeleton just follows one side. Returns an ordered list of bone names."""
        bones = armature.data.bones
        root = bones.get(bone_name) if bone_name else bones.active
        if root is None:
            root = next((b for b in bones if b.parent is None), None)
        if root is None:
            return []
        chain = []
        b = root
        while b is not None:
            chain.append(b.name)
            b = b.children[0] if b.children else None
        if reverse:
            chain.reverse()
        return chain

    @staticmethod
    def invert_bone_chain(armature, bone_names):
        """Rebuild *bone_names* (head->tail order) with reversed hierarchy — mirror of mayatk's
        ``RigUtils.invert_joint_chain`` (always destructive/``keep_original=False``; the granular
        tube-rig step-workflow's only call site never keeps the original). Reads each bone's world
        head/tail/radius first, then replaces the whole chain end->start in one EDIT-mode pass so
        the new first bone sits at the old chain's END. Returns the new ordered bone names."""
        if not bone_names:
            return []
        mw = armature.matrix_world
        mw_inv = mw.inverted()
        data_bones = armature.data.bones
        heads_tails = [
            (
                mw @ data_bones[n].head_local,
                mw @ data_bones[n].tail_local,
                data_bones[n].head_radius,
                data_bones[n].tail_radius,
            )
            for n in bone_names
        ]
        # Old chain end's tail becomes the new chain's first head; walk the rest in reverse.
        new_points = [heads_tails[-1][1]] + [ht[0] for ht in reversed(heads_tails)]
        radii = [heads_tails[-1][3]] + [ht[2] for ht in reversed(heads_tails)]
        prefix = bone_names[0].rsplit("_", 1)[0] if bone_names else "bone"

        with RigUtils._active_mode(armature, "EDIT"):
            ebones = armature.data.edit_bones
            for n in bone_names:
                eb = ebones.get(n)
                if eb is not None:
                    ebones.remove(eb)
            prev = None
            new_names = []
            for i in range(len(new_points) - 1):
                b = ebones.new(f"{prefix}_{i:02d}")
                b.head = mw_inv @ new_points[i]
                b.tail = mw_inv @ new_points[i + 1]
                b.head_radius = radii[i]
                b.tail_radius = radii[i + 1] if i + 1 < len(radii) else radii[i]
                if prev is not None:
                    b.parent = prev
                    b.use_connect = True
                prev = b
                new_names.append(b.name)
        return new_names

    #: How strongly a switch copies what a bone takes whole of its solve (``RigGraphBuilder.
    #: _switch``), by the share of it that is taken: all of it wherever any is.
    SWITCH_TAKEN = "{0} > 0"

    @staticmethod
    def on_or_off(con) -> bool:
        """Whether a driver sets *con*'s influence to all of it or none, by whether what it
        works out is above nothing (:attr:`SWITCH_TAKEN`): how a constraint whose weights may
        all reach nothing lets go (``RigGraphBuilder._let_go``)."""
        import ast

        data, path = con.id_data, con.path_from_id("influence")
        anim = data.animation_data
        fc = next((fc for fc in (anim.drivers if anim is not None else ()) if fc.data_path == path and not fc.mute), None)
        if fc is None or fc.driver.type != "SCRIPTED" or fc.modifiers:
            return False
        try:
            said = ast.parse(fc.driver.expression.strip(), mode="eval").body
        except SyntaxError:
            return False
        return isinstance(said, ast.Compare) and [type(op) for op in said.ops] == [ast.Gt] and getattr(said.comparators[0], "value", None) == 0

    @staticmethod
    def own_keys(owner, channels, skip=None) -> bool:
        """Whether *owner*, an object or a pose bone, has keys of its own on one of *channels*
        (``"translate"``, ``"rotate"``, ``"scale"``), but the axes *skip* names (``{"translate": ["y"]}``)."""
        from blendertk.core_utils._core_utils import CoreUtils

        return RigUtils._sets_own(owner, CoreUtils.animating_fcurves(owner.id_data), channels, skip)

    _bends: Optional[Dict[str, Tuple[str, Optional[int]]]] = None

    @classmethod
    def bends(cls) -> Dict[str, Tuple[str, Optional[int]]]:
        """``{a channel: (the data path from a pose bone, which number of it)}`` of each number
        that says how a bone bends along its length (a *Bendy Bone*'s curve, ease, roll and
        size), each by the name its node has it by in another app's file."""
        if cls._bends is None:
            import bpy

            cls._bends = {}
            for prop in bpy.types.PoseBone.bl_rna.properties:
                if prop.identifier.startswith("bbone_") and prop.type == "FLOAT" and not prop.is_readonly:
                    first, *rest = prop.identifier.split("_")
                    name = first + "".join(part[:1].upper() + part[1:] for part in rest)
                    slots = enumerate("XYZ") if prop.is_array else ((None, ""),)
                    cls._bends.update({name + letter: (prop.identifier, at) for at, letter in slots})
        return cls._bends

    @staticmethod
    def constraints_beside(con):
        """The constraints *con* is one of: those of its object, or of its pose bone."""
        bone = re.match(r'pose\.bones\["(?:[^"\\]|\\.)*"\]', con.path_from_id())
        return (con.id_data.path_resolve(bone.group()) if bone else con.id_data).constraints

    @staticmethod
    def number_range(block, path: str, limits: bool = True) -> tuple:
        """``(low, high)`` the number at the data *path* of *block* stays within: a switch off
        and on; a property of a person's (or one number of it) the limits it was given, else
        from none of a thing to all of it, and as far past those as its choices, its keys, or
        with none what it holds, take it; any other wherever it is put. Not *limits*: any only
        as far as the scene takes it."""
        from blendertk.core_utils.fcurves import Fcurves
        from blendertk.node_utils.properties import Properties

        whole, at = re.match(r"(.*?)(?:\[(\d+)\])?$", path).groups()
        named, said, held = re.match(r'(.*)\["((?:[^"\\]|\\.)*)"\]$', whole), {}, (-math.inf, math.inf)
        if named is None:
            value = block.path_resolve(path)
        else:  # by its holder: a path gives a choice's name
            holder, name = block.path_resolve(named.group(1)) if named.group(1) else block, re.sub(r"\\(.)", r"\1", named.group(2))
            value, said, held = holder[name] if at is None else holder[name][int(at)], Properties.about(holder, name) if limits else {}, Properties.ends(holder, name)
        if isinstance(value, bool):
            return 0.0, 1.0
        if limits and named is None or not isinstance(value, (int, float)):
            return -math.inf, math.inf
        curves = Fcurves.get_key_curves([fc for fc in Fcurves.get_fcurves([block]) if fc.data_path == whole and (at is None or fc.array_index == int(at)) and not fc.mute])
        ends = [end for curve in curves for end in curve.value_bounds()] or [float(value)]
        ends += [float(choice[0]) for choice in said.get("items", ())]
        # An end it is played past stops a person alone (``Properties.give``).
        return max(held[0], min(said.get("min", 0.0), *ends)), min(held[1], max(said.get("max", 1.0), *ends))

    @classmethod
    def goes_past(cls, expr: str, read, curves=None, most: float = 1.0) -> bool:
        """Whether *expr*, over *read* (``{variable: (block, data path)}``), goes below none or
        above all (*most*), where Blender holds an influence or a target's weight by itself and another
        app does not: somewhere what it reads may stand (:meth:`number_range`), one *read* does
        not say anywhere; a number taken as it is, a wire, only where the scene takes it. What one
        of *curves* (``{variable: KeyCurve}``) gives, or a word of it reads through one, stays within that."""
        expr, lifted = ptk.RigExpr.lifted(ptk.RigExpr.reduce(expr))
        ranges = {name: curve.reach() for name, curve in (curves or {}).items()}
        ranges.update({name: ranges[keys] for name, (keys, _over) in lifted.items()})
        if expr.isidentifier():
            low, high = ranges[expr] if expr in ranges else cls.number_range(*read[expr], limits=False) if expr in read else (0.0, 1.0)
            return low < -ptk.RigExpr.UNDONE or high > most + ptk.RigExpr.UNDONE
        ranges.update({name: cls.number_range(*at) for name, at in read.items()})
        return ptk.RigExpr.leaves(expr, {name: ends for name, ends in ranges.items() if not any(map(math.isinf, ends))}, high=most)

    @staticmethod
    def _sets_own(owner, curves, channels, skip) -> bool:
        """Whether one of *curves* (keys, drivers) in force sets one of *owner*'s *channels*
        but the axes *skip* names (:meth:`own_keys`)."""
        root = "" if owner == owner.id_data else f"{owner.path_from_id()}."
        families = {"location": "translate", "rotation_euler": "rotate", "rotation_quaternion": "rotate", "rotation_axis_angle": "rotate", "scale": "scale"}
        for curve in curves:
            name = curve.data_path[len(root) :] if curve.data_path.startswith(root) else ""
            family = families.get(name)
            left = name in ("location", "rotation_euler", "scale") and "xyz"[curve.array_index] in ((skip or {}).get(family) or ())
            if family in channels and not left and not curve.mute:
                return True
        return False

    @classmethod
    def moves_itself(cls, owner, channels=("translate", "rotate", "scale"), skip=None) -> bool:
        """Whether a key or a driver of its own moves *owner* (an object or a pose bone) on one
        of *channels*, but the axes *skip* names (:meth:`own_keys`)."""
        anim = owner.id_data.animation_data
        driven = anim is not None and cls._sets_own(owner, anim.drivers, channels, skip)
        return driven or cls.own_keys(owner, channels, skip)

    @classmethod
    def moves(cls, owner) -> bool:
        """Whether anything moves *owner* (an object or a pose bone) against what it hangs under:
        a constraint, a key (a clip's in a track too) or a driver on any channel that places it,
        its deltas too, or the IK of a bone under it, which turns the whole chain."""
        from blendertk.xform_utils._xform_utils import XformUtils

        data, bone = owner.id_data, owner != owner.id_data
        root, anim = f"{owner.path_from_id()}." if bone else "", data.animation_data
        clips = CoreUtils._nla_fcurves(data) if anim is not None and anim.use_nla else ()
        curves = [*CoreUtils.animating_fcurves(data), *(fc for _, fc in clips), *(anim.drivers if anim is not None else ())]
        plays = any(not fc.mute and fc.data_path.startswith(root) and fc.data_path[len(root) :] in XformUtils.MOVING_CHANNELS for fc in curves)
        return plays or bool(cls.rig_constraints(owner)) or bone and cls.in_ik(data, owner.name)

    @classmethod
    def moved_above(cls, owner) -> bool:
        """Whether anything *owner* (an object or a pose bone) hangs under moves (:meth:`moves`).
        What a pose bone's armature does is no part of its pose."""
        posed, above = owner != owner.id_data, cls.hung_from(owner)
        while above is not None and not (posed and above == above.id_data):
            if cls.moves(above):
                return True
            above = cls.hung_from(above)
        return False

    #: The constraints that hand their target's size on to their owner.
    SIZED_BY = frozenset({"COPY_SCALE", "COPY_TRANSFORMS", "CHILD_OF"})

    @classmethod
    def size_keys(cls, owner) -> list:
        """What keys the size of *owner* (an object or a pose bone), a ``KeyCurve.to_dict`` an axis that has some:
        three alike size it the same along every axis."""
        from blendertk.core_utils.fcurves import Fcurves

        path = owner.path_from_id("scale")
        return [curve.to_dict() for curve in Fcurves.get_key_curves(fc for fc in Fcurves.get_fcurves([owner.id_data]) if fc.data_path == path and not fc.mute)]

    @classmethod
    def _keyed_alike(cls, owner) -> bool:
        """Whether nothing but keys sizes *owner* itself, the same along every axis (:meth:`size_keys`)."""
        data, path = owner.id_data, owner.path_from_id("scale")
        anim = data.animation_data
        if anim is None or anim.use_nla and anim.nla_tracks or any(fc.data_path == path and not fc.mute for fc in anim.drivers):
            return False
        keys = cls.size_keys(owner)
        return len(keys) == 3 and all(held == keys[0] for held in keys)

    @classmethod
    def size_moves(cls, owner, told=None, _seen=(), shears=False) -> bool:
        """Whether the size *owner* (an object or a pose bone) stands at in the world may
        change in time: a key or a driver sets the scale of it or of anything it hangs
        under, or a constraint there stretches it or hands on such a size (:attr:`SIZED_BY`).
        *told*: what a rig still to be built says of a node, in the stead of what the scene
        shows of it: those it takes its size of, itself where it is sized some other way;
        ``None`` where it says nothing. *shears*: as may shear what turns under it, so by more
        than keys that are the same along every axis."""
        while owner is not None and owner not in _seen:
            _seen = (*_seen, owner)
            said = told(owner) if told is not None else None
            if said is not None:
                if any(source == owner or cls.size_moves(source, told, _seen, shears) for source in said):
                    return True
                owner = cls.hung_from(owner)
                continue
            if cls.moves_itself(owner, ("scale",)) and not (shears and cls._keyed_alike(owner)):
                return True
            for con in owner.constraints:
                if not con.enabled or con.type == "CHILD_OF" and not any(getattr(con, f"use_scale_{axis}") for axis in "xyz"):
                    continue
                if con.type == "STRETCH_TO":
                    return True
                if con.type in cls.SIZED_BY and con.target is not None:
                    bone = con.target.pose.bones.get(con.subtarget) if con.subtarget and con.target.pose else None
                    if cls.size_moves(bone or con.target, told, _seen, shears):
                        return True
            owner = cls.hung_from(owner)
        return False

    @staticmethod
    def hung_from(owner) -> Any:
        """What *owner* (an object or a pose bone) hangs under: an object, or the pose bone it
        is; None for one at the top."""
        if owner != owner.id_data:  # a pose bone: its parent bone, else its armature
            return owner.parent or owner.id_data
        if owner.parent is not None and owner.parent_type == "BONE" and owner.parent.pose is not None:
            return owner.parent.pose.bones.get(owner.parent_bone) or owner.parent
        return owner.parent

    @staticmethod
    def joined(owner) -> bool:
        """Whether *owner* is a bone joined to its parent (*Connected*): it stands at that one's
        tail, whatever its own location or a constraint would have it do."""
        bone = getattr(owner, "bone", None)
        return bone is not None and bone.parent is not None and bone.use_connect

    #: How far, of itself, two sizes may part and be one: single precision, down a chain.
    ONE_SIZE = 1e-4

    #: The highest degree a NURBS curve of Blender's has (its order is at most 6).
    MOST_DEGREE = 5

    @classmethod
    def _one_size(cls, sizes, wanted) -> bool:
        return all(abs(a - b) <= cls.ONE_SIZE * max(abs(b), cls.ONE_SIZE) for a, b in zip(sizes, wanted))

    @classmethod
    def hangs_even(cls, node, moves=None, stands=None) -> bool:
        """Whether what *node*, an object or a pose bone, hangs under stands at one size, the
        same along every axis at every time; its armature's, for a bone that takes none of it.
        *moves* and *stands* are :meth:`copies_as_maya`'s."""
        above = cls.hung_from(node)
        if above is None:
            return True
        apart = node != node.id_data and node.bone.inherit_scale != "FULL"
        if moves(above) if moves is not None else cls.size_moves(above, shears=not apart):
            return False
        stands = stands or cls._stood
        sizes = stands(above).to_scale()
        return cls._one_size(sizes, ((stands(node.id_data).to_scale() if apart else sizes)[0],) * 3)

    @classmethod
    def turns_even(cls, node) -> bool:
        """Whether no size above *node*, an object or a pose bone, leans a turn it is given in the world: it
        hangs even (:meth:`hangs_even`), or is a bone that takes none of the size of one that does, which is
        along that one's own axes, and turns it over by none."""
        above = cls.hung_from(node)
        apart = node != node.id_data and node.bone.inherit_scale == "NONE"
        return cls.hangs_even(node) or apart and cls.hangs_even(above) and cls._stood(above).determinant() > 0.0

    @staticmethod
    def _stood(node):
        """The world matrix of the object or pose bone *node*, as the scene shows it."""
        return node.matrix_world if node == node.id_data else node.id_data.matrix_world @ node.matrix

    @classmethod
    def copies_as_maya(cls, owner, held, moves=None, stands=None) -> bool:
        """Whether Blender's Copy Transforms off each of *held* stand *owner* where a parent
        and a scale constraint of Maya's off them do, one weight for both (measured in both).
        They part where a size shears what turns under it, which a copied matrix holds and
        those two do not: what each hangs under has one size, the same along every axis; its
        own, where a bone takes none of it. And between several, whose sizes Maya mixes by
        their logarithms: those stand at one size. *moves* and *stands*: whether the size of
        an object or a pose bone may change, and its world matrix (:meth:`size_moves`, as the
        scene shows it)."""
        if not all(cls.hangs_even(node, moves, stands) for node in (owner, *held)):
            return False
        sizes = [(stands or cls._stood)(node).to_scale() for node in held[: len(held) if len(held) > 1 else 0]]
        return not sizes or not any(map(moves or cls.size_moves, held)) and all(cls._one_size(size, sizes[0]) for size in sizes)

    @staticmethod
    def copied_axes(con, armature, muted=False) -> str:
        """The axes, of ``"xyz"``, *con* turns its owner about by a bone of *armature*'s own
        turn, in the owner's own axes: a Copy Rotation, local onto local in the owner's
        orientation, replacing (a switch's copy of a solved twin,
        ``RigGraphBuilder._switch``). None of them for any other constraint, or, but where
        *muted* asks for those too, for one that is off."""
        copies = (
            con.type == "COPY_ROTATION"
            and (muted or not con.mute)
            and con.target == armature
            and bool(con.subtarget)
            and con.mix_mode == "REPLACE"
            and con.target_space == "LOCAL_OWNER_ORIENT"
            and con.owner_space == "LOCAL"
            and not (con.invert_x or con.invert_y or con.invert_z)
        )
        return "".join(axis for axis in "xyz" if getattr(con, f"use_{axis}")) if copies else ""

    @classmethod
    def copies_turn(cls, con, armature) -> bool:
        """Whether *con* turns its owner whole by a bone's own turn (:meth:`copied_axes`)."""
        return cls.copied_axes(con, armature) == "xyz"

    @classmethod
    def switched_by(cls, armature, pose_bone):
        """The pose bone of *armature* whose turn a switch's copy gives *pose_bone*
        (:meth:`copies_turn`), else None."""
        for con in pose_bone.constraints:
            if cls.copies_turn(con, armature) and con.subtarget in armature.pose.bones:
                return armature.pose.bones[con.subtarget]
        return None

    @classmethod
    def stood_by(cls, armature, pose_bone) -> bool:
        """Whether what turns *pose_bone* by a switch (:meth:`switched_by`) stands it too: a
        spline's first joint, which its solver puts on the curve."""
        twin = cls.switched_by(armature, pose_bone)
        return twin is not None and any(con.type == "COPY_LOCATION" and not con.mute and con.target == armature and con.subtarget == twin.name for con in pose_bone.constraints)

    @classmethod
    def takes_part(cls, pose_bone) -> bool:
        """Whether *pose_bone* takes less of the bone above it than another app's joint does:
        none of its turn (*Inherit Rotation* off), or its size some other way than whole
        (*Inherit Scale*) where that is not one size along every axis, or may move. One that
        takes none sets aside its parent's own size there as here, not what that inherits."""
        bone, above = getattr(pose_bone, "bone", None), pose_bone.parent
        if bone is None or above is None:
            return False
        if not bone.use_inherit_rotation:
            return True
        none = ("NONE", "NONE_LEGACY")
        if any(cls.takes_size_by(pose_bone, con) for con in pose_bone.constraints):
            return False
        if bone.inherit_scale in none:  # what that one inherits reaches this one, unless it takes none either
            above = None if above.bone.inherit_scale in none else above.parent
        if above is None or bone.inherit_scale == "FULL":
            return False
        sizes = above.matrix.to_scale()
        if any(abs(size - sizes[0]) > 1e-5 * abs(sizes[0]) for size in sizes):
            return True
        last = above  # no size comes from above one that takes none
        while last.parent is not None and last.bone.inherit_scale not in none:
            last = last.parent
        return cls.size_moves(above, None, (pose_bone.id_data, last.parent))

    @staticmethod
    def posed_whole(pose_bone, local, above=None):
        """The pose of *pose_bone*, in its armature's space, by its channels *local* (a matrix)
        under the whole of the bone above it, whatever it is set to take of that: as another
        app's joint takes it. *above*: that one's pose, where it plays by default."""
        from mathutils import Matrix

        bone, parent = pose_bone.bone, pose_bone.parent
        if parent is None:
            frame = whole = bone.matrix_local
        else:
            above = parent.matrix if above is None else above
            rest = parent.bone.matrix_local.inverted() @ bone.matrix_local
            whole = above @ rest
            frame = whole if bone.use_local_location else Matrix.Translation(whole.translation) @ above.to_3x3().to_4x4()
        posed = whole @ local
        posed.translation = frame @ local.translation
        return posed

    @classmethod
    def own_poses(cls, armature, only=None, mixed=(), within=False, whole=()) -> dict:
        """Where *armature*'s switched bones stand by their own channels now:
        ``{bone name: matrix}`` in the armature's space, each bone a switch turns
        (:meth:`switched_by`) by its own turn, under where the bone above it stands so, and
        every bone under one. What a switch mixes its solve with: a file states them so,
        each bone's own keys beneath the solve (``MaStating``). Empty where no switch is.
        *only*: the names of the bones whose switch counts, every one's by default.
        *mixed*: the names of the bones that take a constraint in part, each by all its
        own channels, its place *within* its limits (:meth:`own_basis`) or as it is set; so does one under a bone of no size.
        *whole*: the names of those a file states under the whole of the bone above them
        (:meth:`posed_whole`)."""
        from mathutils import Matrix

        held = {}

        def flat(pose_bone):  # of no size some way, or so little that single precision has no inverse of it
            volume = abs(pose_bone.matrix.determinant())
            return volume <= max(1e-30, 1e-6 * max(column.length for column in pose_bone.matrix.to_3x3().col) ** 3)

        def stands(pose_bone):
            if pose_bone.name not in held:
                parent = pose_bone.parent
                above = stands(parent) if parent is not None else None
                switched = (only is None or pose_bone.name in only) and cls.switched_by(armature, pose_bone) is not None
                if above is None and not switched and pose_bone.name not in mixed:
                    held[pose_bone.name] = None  # where it plays
                    return None
                by_own = pose_bone.name in mixed or parent is not None and flat(parent)  # in a flat one its pose says nothing of where in that it stands
                if by_own:
                    local, counts = cls.own_basis(pose_bone) if within else pose_bone.matrix_basis.copy(), cls.counted_from(pose_bone)
                    if counts is not None:  # its turn alone counts from there
                        local = Matrix.Translation(local.translation) @ counts.to_4x4() @ local.to_3x3().to_4x4()
                else:
                    local = armature.convert_space(pose_bone=pose_bone, matrix=pose_bone.matrix, from_space="POSE", to_space="LOCAL")
                if switched:  # its own turn, not the copy's
                    move, _turn, size = local.decompose()
                    place, turn, _size = pose_bone.matrix_basis.decompose()
                    local = Matrix.LocRotScale(place if cls.stood_by(armature, pose_bone) else move, turn, size)
                bone = pose_bone.bone
                if pose_bone.name in whole:
                    held[pose_bone.name] = cls.posed_whole(pose_bone, local, above)
                    return held[pose_bone.name]
                over = {} if parent is None else {"parent_matrix": parent.matrix if above is None else above, "parent_matrix_local": parent.bone.matrix_local}
                held[pose_bone.name] = bone.convert_local_to_pose(local, bone.matrix_local, **over)  # its Inherit Scale and Local Location kept
                size = cls.size_taken(pose_bone, stands) if by_own else None  # else in *local* already
                if size is not None:
                    held[pose_bone.name] = held[pose_bone.name] @ size
            return held[pose_bone.name]

        return {pose_bone.name: own for pose_bone in armature.pose.bones for own in (stands(pose_bone),) if own is not None}

    #: The constraint a bone's turn counts from another turn than its rest's by
    #: (:meth:`counted_from`): a Transformation of no input, its one output a fixed turn
    #: before the bone's own.
    COUNTED = {
        "map_from": "LOCATION", "map_to": "ROTATION", "mix_mode_rot": "BEFORE", "owner_space": "LOCAL", "target_space": "LOCAL",
        "use_motion_extrapolate": False,
        **{f"from_{end}_{axis}": 0.0 for end in ("min", "max") for axis in "xyz"},
    }  # fmt: skip

    #: The hidden bone a root's constraint of :attr:`COUNTED` names, which holds still.
    STILL_BONE = "still"

    @classmethod
    def counts(cls, con):
        """Whether *con* is what a bone's turn counts from another turn by (:attr:`COUNTED`)."""
        if con.type != "TRANSFORM" or con.mute or con.influence != 1.0 or con.target is None:
            return False
        return all(getattr(con, name) == value for name, value in cls.COUNTED.items())

    @classmethod
    def counted_from(cls, pose_bone):
        """Where the turn of *pose_bone* counts from, seen from its rest (3x3), where its first
        constraint says so (:attr:`COUNTED`), as a joint bound turned counts from its orient;
        ``None`` where it counts from its rest."""
        from mathutils import Euler

        from blendertk.rig_utils._rig_graph_beneath import Beneath

        # the first of its constraints, but for limits of the turn it is counted into, and what adds to its channels
        con = next((con for con in pose_bone.constraints if con.type != "LIMIT_ROTATION" and not Beneath.adds(con)), None) if getattr(pose_bone, "bone", None) is not None else None
        if con is None or not cls.counts(con):
            return None
        return Euler([getattr(con, f"to_min_{axis}_rot") for axis in "xyz"], "XYZ").to_matrix()

    @classmethod
    def set_counted_from(cls, pose_bone, turn):
        """Have the turn of *pose_bone* count from *turn* (3x3), seen from its rest
        (:meth:`counted_from`): the constraint is made first of its own where it has none. It
        reads nothing, but Blender runs none without a target, nor one on its own armature:
        that is the bone it hangs from, or for a root a hidden bone of the armature's
        (:attr:`STILL_BONE`)."""
        from mathutils import Matrix

        if cls.counted_from(pose_bone) is None:
            armature, name, over = pose_bone.id_data, pose_bone.name, pose_bone.parent
            still = over.name if over is not None else next((bone.name for bone in armature.data.bones if bone.get("rig_graph") == "helper" and bone.name.startswith(cls.STILL_BONE)), "")
            if not still:
                with cls._active_mode(armature, "EDIT"):
                    made = armature.data.edit_bones.new(cls.STILL_BONE)
                    made.tail = (0.0, armature.data.edit_bones[name].length, 0.0)
                    made.use_deform = False
                    still = made.name
                armature.data.bones[still]["rig_graph"] = "helper"
                cls.hide_bone(armature, still)
                pose_bone = armature.pose.bones[name]
            con = pose_bone.constraints.new("TRANSFORM")
            con.name, con.target, con.subtarget = "Turn Counts From", armature, still
            for name, value in cls.COUNTED.items():
                setattr(con, name, value)
            con.to_euler_order = "XYZ"
            pose_bone.constraints.move(len(pose_bone.constraints) - 1, 0)
        con = next(con for con in pose_bone.constraints if cls.counts(con))
        for axis, angle in zip("xyz", Matrix(turn).to_euler("XYZ")):
            setattr(con, f"to_min_{axis}_rot", angle)
            setattr(con, f"to_max_{axis}_rot", angle)
        return con

    #: The constraint by which a bone that takes none of its parent's size (*Inherit Scale*:
    #: *None*) takes what reaches that one from above, as another app's joint does: all the size
    #: of the bone it is of, times its own (:meth:`take_size`).
    TAKES_SIZE = {
        "owner_space": "POSE", "target_space": "POSE", "use_offset": True, "use_add": False, "use_make_uniform": False, "power": 1.0,
        "use_x": True, "use_y": True, "use_z": True,
    }  # fmt: skip

    @classmethod
    def take_size(cls, pose_bone, name):
        """Have *pose_bone*, which takes none of its parent's size, take that of the bone *name*
        over that parent (:attr:`TAKES_SIZE`), before all that sets a size outright."""
        con = pose_bone.constraints.new("COPY_SCALE")
        con.name, con.target, con.subtarget = "Size From Above", pose_bone.id_data, name
        for setting, value in cls.TAKES_SIZE.items():
            setattr(con, setting, value)
        pose_bone.constraints.move(len(pose_bone.constraints) - 1, int(cls.counted_from(pose_bone) is not None))
        return con

    @classmethod
    def sizes_so(cls, owner, con) -> bool:
        """Whether *con* sizes the pose bone *owner* as :attr:`TAKES_SIZE` does, by a bone of its own
        armature, were it on (off, it is what an earlier landing left of a chain that fits its curve)."""
        if getattr(owner, "bone", None) is None or con.type != "COPY_SCALE" or con.target != owner.id_data or con.influence != 1.0:
            return False
        return all(getattr(con, setting) == value for setting, value in cls.TAKES_SIZE.items())

    @classmethod
    def takes_size_by(cls, owner, con) -> bool:
        """Whether *con* is how the pose bone *owner* takes the size that reaches its parent from
        above, and no part of a rig (:attr:`TAKES_SIZE`): of the bone whose size that is, as
        the bones between stand, but for a still size of one, which *owner*'s own is counted by."""
        if not cls.sizes_so(owner, con) or con.mute or owner.bone.inherit_scale != "NONE":
            return False
        at = owner.parent
        while at is not None and at.parent is not None:
            over, aside = at.parent, bool(at.bone.get(ptk.MaNodes.ASIDE))
            if at.bone.inherit_scale != "NONE":
                if not aside and over.name == con.subtarget:
                    return True
                if not aside and max(over.scale) - min(over.scale) > 1e-4 or cls.moves_itself(over, ("scale",)):
                    return False
            at = over
        return False

    @classmethod
    def rig_constraints(cls, owner):
        """The constraints of *owner* but that by which it takes its size from above
        (:meth:`takes_size_by`), and what ends it as its node ends (``NodeTail``)."""
        from blendertk.rig_utils._node_tail import NodeTail

        ends = NodeTail.of(owner)
        return [con for con in owner.constraints if con not in ends and not cls.takes_size_by(owner, con)]

    @classmethod
    def take_size_as(cls, pose_bone, other):
        """Have *pose_bone*, a twin of the pose bone *other* in its armature, take its size from
        above as that one does (:meth:`take_size`), where it does."""
        con = next((con for con in other.constraints if cls.takes_size_by(other, con)), None)
        if con is not None:
            cls.take_size(pose_bone, con.subtarget)

    @classmethod
    def size_taken(cls, pose_bone, stands=None):
        """The size *pose_bone* takes from above beside what it hangs in (:meth:`take_size`), as a
        matrix its pose is times; ``None`` where it takes none. *stands*: the pose of a bone by
        its pose bone, as it plays by default."""
        from mathutils import Matrix

        con = next((con for con in pose_bone.constraints if cls.takes_size_by(pose_bone, con)), None)
        if con is None:
            return None
        held = pose_bone.id_data.pose.bones[con.subtarget]
        return Matrix.Diagonal((*map(abs, ((stands(held) if stands else None) or held.matrix).to_scale()), 1.0))

    # ---- limits of an object's or a bone's own channels
    #: The constraint that holds each of a transform's own channels within limits.
    LIMITS = {"location": "LIMIT_LOCATION", "rotation_euler": "LIMIT_ROTATION", "scale": "LIMIT_SCALE"}

    @classmethod
    def limit_space(cls, owner, path):
        """The space a limit of *owner* (an object, or a pose bone) holds its own *path*
        channels in: a bone's or a child's ``LOCAL``, a root's ``WORLD`` (its local space is
        told in its own turned axes). ``CUSTOM``, that of a hidden empty
        (:meth:`_limit_frame`), where neither is: a turn over a delta turn, and what hangs on
        more than an object (:meth:`own_space`)."""
        if getattr(owner, "bone", None) is not None:
            return "LOCAL"
        if (path == "rotation_euler" and not cls._undelta(owner)) or not (owner.parent is None or owner.parent_type == "OBJECT"):
            return "CUSTOM"
        return cls.own_space(owner)

    @staticmethod
    def _undelta(owner):
        """Whether object *owner* has no delta turn."""
        delta = owner.delta_rotation_quaternion if owner.rotation_mode == "QUATERNION" else owner.delta_rotation_euler.to_quaternion()
        return abs(abs(delta.w) - 1.0) < 1e-9

    @staticmethod
    def lock_place(obj, locked=True) -> None:
        """Lock each channel that places the object *obj*, which can still be picked, against a hand; or
        with *locked* off, free them."""
        obj.lock_location = obj.lock_rotation = obj.lock_scale = (locked,) * 3
        obj.lock_rotation_w = obj.lock_rotations_4d = locked

    HELPERS = "Rig helpers"  # the name of :meth:`helper_collection`

    @staticmethod
    def helper_collection():
        """The collection of what a rig needs beside what a person made, made where it is not
        there: a landed file's own (``RigRoot.home``) while that lands, else the scene's."""
        import bpy

        from blendertk.rig_utils._rig_root import RigRoot

        home = bpy.context.collection
        home = home if home.get(RigRoot.HOME) == RigRoot.FILE else bpy.context.scene.collection
        held = next((held for held in home.children if held.get(RigRoot.HOME) == RigRoot.HELPERS), None)
        if held is None:
            held = bpy.data.collections.new(RigUtils.HELPERS)
            held[RigRoot.HOME] = RigRoot.HELPERS
            home.children.link(held)
        return held

    @staticmethod
    def clear_helper_collection() -> None:
        """Take each :meth:`helper_collection` with nothing in it out of the file."""
        import bpy

        from blendertk.rig_utils._rig_root import RigRoot

        for held in [held for held in bpy.data.collections if held.get(RigRoot.HOME) == RigRoot.HELPERS]:
            if not held.objects and not held.children:  # its own: all_objects gathers every collection of the file anew
                bpy.data.collections.remove(held)

    @classmethod
    def frame_on(cls, armature):
        """The empty that stands as the object *armature* does, for a node tree to read in
        its stead: a tree that reads an armature waits for every bone of it, so none of them
        could follow what the tree shapes (a rivet on a skinned mesh, say). One for all; a
        reader looks past it, as past any builder's frame."""
        name = f"{armature.name}.stand"
        frame = next((kid for kid in armature.children if kid.get("rig_graph") == "frame" and kid.name.startswith(name)), None)
        return frame or cls.make_frame(name, armature)

    @classmethod
    def make_frame(cls, name, parent=None, kind="frame", collections=None):
        """A hidden empty called *name* under *parent*, which a hand leaves where its rig needs it:
        one of a rig's own, no node of a file, of the *kind* its readers know it by. It can be picked, so
        that all of a rig is copied or deleted with it. In *collections*, else in :meth:`helper_collection`."""
        import bpy
        from blendertk.node_utils._node_utils import NodeUtils

        frame = bpy.data.objects.new(name, None)
        frame.empty_display_type, frame.empty_display_size = "PLAIN_AXES", NodeUtils.MAYA_GROUP_DISPLAY_SIZE
        frame["rig_graph"], frame.parent = kind, parent
        cls.lock_place(frame)
        for collection in (cls.helper_collection(),) if collections is None else collections:
            collection.objects.link(frame)
        return frame

    @classmethod
    def _limit_frame(cls, owner, path):
        """A hidden empty that stands where object *owner*'s *path* channels count from, hung as
        it is: for a turn, in its delta turn."""
        frame = cls.make_frame(f"{owner.name}.limits", kind="helper")
        frame.parent, frame.parent_type, frame.parent_bone = owner.parent, owner.parent_type, owner.parent_bone
        frame.matrix_parent_inverse = owner.matrix_parent_inverse.copy()
        if path == "rotation_euler":
            frame.rotation_mode = owner.rotation_mode
            frame.rotation_euler, frame.rotation_quaternion = owner.delta_rotation_euler, owner.delta_rotation_quaternion
        return frame

    @classmethod
    def size_side(cls, owner, index, ends=(None, None), sizes=None):
        """The side of none the size of *owner* along axis *index* is held on by a limit of Blender's, which
        holds it without its sign: ``-1.0`` where all that plays it, held within *ends*, keeps it below,
        else ``1.0``: one that comes round, or that a driver plays, too. Told by the *sizes* it is played at (None:
        at the keys of what animates it, its strips' too), so the same at every frame; by where it stands where
        nothing plays it."""
        path, anim = owner.path_from_id("scale"), getattr(owner.id_data, "animation_data", None)
        plays = lambda curve: curve.data_path == path and curve.array_index == index and not curve.mute  # noqa: E731
        if anim is not None and any(map(plays, anim.drivers)):
            return 1.0
        if sizes is None:
            curves = [*CoreUtils.animating_fcurves(owner.id_data), *(curve for _strip, curve in CoreUtils._nla_fcurves(owner.id_data))]
            sizes = [curve.evaluate(key.co[0]) for curve in curves if plays(curve) for key in curve.keyframe_points]
        least, most = (-math.inf if ends[0] is None else ends[0]), (math.inf if ends[1] is None else ends[1])
        sizes = [min(max(size, least), most) for size in sizes or [owner.scale[index]]]
        return -1.0 if max(sizes) <= 0.0 > min(sizes) else 1.0

    @classmethod
    def _side(cls, owner, index, below, ends=(None, None)):
        """:meth:`size_side`, or what *below*, the axes it is below none along, says where it is known."""
        return cls.size_side(owner, index, ends) if below is None else -1.0 if index in below else 1.0

    @classmethod
    def _unit(cls, owner, path, index, below=None):
        """``(factor, shift)`` of what a limit's setting holds of an end of *owner*'s *path* channel *index*:
        its number times the one, whose sign turns the ends round (:meth:`_side`), plus the other (:meth:`_delta`)."""
        shift, factor = cls._delta(owner, path)
        return factor[index] * (cls._side(owner, index, below) if path == "scale" else 1.0), shift[index]

    @staticmethod
    def signed_as(side, ends):
        """*ends* a size is held within on its *side* of none (:meth:`size_side`), as Blender's limit has
        them; and those of that limit as the channel's own."""
        return tuple(None if end is None else -end for end in reversed(ends)) if side < 0.0 else tuple(ends)

    #: Where a limit of a turn that has no end one way is told to end: a hundred turns off.
    NO_END = 200.0 * math.pi

    @classmethod
    def turn_ends(cls, sides):
        """``({index: (least, most)}, whether plainly)`` of a turn held within *sides*, as a Limit Rotation has
        them. Past a half turn from the middle of its limits it holds a turn at the nearer one the other
        way round: a limit of one side has to be Blender's plainer kind (its *Legacy Behavior*)."""
        plain = any(None in held for held in sides.values())
        return {index: (-cls.NO_END if least is None else least, cls.NO_END if most is None else most) for index, (least, most) in sides.items()}, plain

    @staticmethod
    def turn_held(least, most, plain):
        """Whether a Limit Rotation that ends a turn so holds any: it reads each about none, within a half
        turn, and holds none at all, but plainly, where its ends are a whole turn apart."""
        near = 1e-6
        return least > near - math.pi or most < math.pi - near if plain else most - least < 2.0 * math.pi - near

    @classmethod
    def _turn_sides(cls, con, read=getattr, due=()):
        """``{index: (least, most)}`` the Limit Rotation *con* holds a turn within (:meth:`turn_ends`), none
        of an axis it holds nothing about (:meth:`turn_held`), as *read* tells its settings; one an end of
        which plays, or is among *due*, the names of those about to, whatever that is now. An end at half a
        turn is one where another is told to be none (:meth:`turn_ends`)."""
        ends = {index: (read(con, f"min_{axis}"), read(con, f"max_{axis}")) for index, axis in enumerate("xyz") if read(con, f"use_limit_{axis}")}
        # A person's plain one has no end at a half turn: it reads none past it.
        free = cls.NO_END - 1.0 if any(abs(end) > cls.NO_END - 1.0 for held in ends.values() for end in held) else math.pi - 1e-6
        plain, out = con.use_legacy_behavior, {}
        for index, (least, most) in ends.items():
            if (least > -free or most < free if plain else cls.turn_held(least, most, plain)) or {f"min_{'xyz'[index]}", f"max_{'xyz'[index]}"} & {*due, *cls.settings_that_move(con)}:
                out[index] = (None if plain and least <= -free else least, None if plain and most >= free else most)
        return out

    @classmethod
    def limit(cls, owner, path, sides, order="AUTO", below=None):
        """Hold *owner*'s own *path* channels (:attr:`LIMITS`) within *sides* (``{index: (least,
        most)}``, ``None`` a side with no limit), the last of its constraints: a turn in the
        rotation *order* (:meth:`turn_ends`); a size on its side of none, below it along the axes *below*
        (None: as it plays, :meth:`size_side`)."""
        shift, factor = cls._delta(owner, path)
        con = owner.constraints.new(cls.LIMITS[path])
        con.owner_space = cls.limit_space(owner, path)
        if con.owner_space == "CUSTOM":
            con.space_object = cls._limit_frame(owner, path)
        if path == "rotation_euler":
            con.euler_order = order
            ends, con.use_legacy_behavior = cls.turn_ends(sides)
            for index, (least, most) in ends.items():
                axis = "xyz"[index]
                setattr(con, f"use_limit_{axis}", True)
                setattr(con, f"min_{axis}", least)
                setattr(con, f"max_{axis}", most)
            sides = {}
        for index, held in sides.items():
            axis = "xyz"[index]
            if path == "scale":
                held = cls.signed_as(cls._side(owner, index, below, held), held)
            ends = [None if side is None else side * factor[index] + shift[index] for side in held]
            for end, side in zip(("min", "max"), ends):
                if side is not None:
                    setattr(con, f"use_{end}_{axis}", True)
                    setattr(con, f"{end}_{axis}", side)
        cls.limits_last(owner)
        return con

    @classmethod
    def unlimit(cls, owner, con) -> None:
        """Take the limit *con* that :meth:`limit` made off *owner*, with the empty its space was told by."""
        import bpy

        frame = con.space_object if con.owner_space == "CUSTOM" else None
        owner.constraints.remove(con)
        if frame is not None and frame.get("rig_graph") == "helper":
            bpy.data.objects.remove(frame)

    @classmethod
    def limits_called(cls, owner):
        """What *owner*'s own limits (:meth:`is_own_limit`) hold beside their numbers, in their order,
        as :meth:`call_limits` gives it back: ``[{"type": ..., "name": ..., "settings": {...}}]``, a
        name or a setting only where it is not Blender's own. ``[]`` where :meth:`limit` makes them
        so, and where two are of one kind, which are one limit in another app."""
        own, said = [con for con in owner.constraints if cls.is_own_limit(owner, con)], []
        for con in own:
            name = {} if con.name == con.bl_rna.properties["type"].enum_items[con.type].name else {"name": con.name}
            said.append({"type": con.type, **name, **({"settings": {"use_transform_limit": True}} if con.use_transform_limit else {})})
        kinds = [kind for kind in cls.LIMITS.values() if any(con.type == kind for con in own)]
        return said if len(own) == len(kinds) and said != [{"type": kind} for kind in kinds] else []

    @classmethod
    def call_limits(cls, owner, said):
        """Have the limits *owner* landed with (:meth:`limit`) stand and be called as *said*
        (:meth:`limits_called`)."""
        held = {con.type: con for con in owner.constraints if con.type in cls.LIMITS.values()}
        for word in said:
            con = held.get(word.get("type"))
            if con is None:
                continue
            owner.constraints.move(list(owner.constraints).index(con), len(owner.constraints) - 1)
            con.name = word.get("name") or con.name
            con.use_transform_limit = bool((word.get("settings") or {}).get("use_transform_limit"))
        if held and said:
            cls.limits_last(owner)

    @staticmethod
    def limit_ik(pose_bone, sides):
        """Hold the turn an IK gives *pose_bone* about each of its axes within *sides*
        (``{index: (least, most)}``, radians): its own IK limits, as a solver heeds no
        constraint of the bones it turns. False, and none set, where its rest is not within
        them: Blender's have to hold it (an end a rounding past it is at it).
        """
        import math

        def end(value, free):
            return free if value is None else 0.0 if abs(value) < 1e-6 else value

        ends = {index: (end(low, -math.pi), end(high, math.pi)) for index, (low, high) in sides.items()}
        if any(low > 0.0 or high < 0.0 for low, high in ends.values()):
            return False
        for index, (low, high) in ends.items():
            axis = "xyz"[index]
            setattr(pose_bone, f"use_ik_limit_{axis}", True)
            setattr(pose_bone, f"ik_min_{axis}", low)
            setattr(pose_bone, f"ik_max_{axis}", high)
        return True

    @classmethod
    def starts_solve(cls, owner, con):
        """Whether *con* on the pose bone *owner*, which an IK turns, only says where that solve
        starts: a limit of the bone's own turn, which Blender takes before it and no solver heeds.
        Where a fold says that start, within its joint's limits (``IkFold.stands``), it is those."""
        from blendertk.rig_utils._rig_graph_folds import IkFold

        limits = con.type == "LIMIT_ROTATION" and con.owner_space == "LOCAL" and getattr(owner, "bone", None) is not None
        solves = limits and not IkFold.lone(owner) and not any(map(IkFold.stands, owner.constraints))  # a lone bone's solve is constraints as it is
        return solves and cls.in_ik(owner.id_data, owner.name)

    @classmethod
    def in_ik(cls, armature, name):
        """Whether an IK of *armature*'s turns its bone *name*, one of the chain it leads."""
        from blendertk.rig_utils._rig_graph_folds import IkFold

        if name in armature.pose.bones and IkFold.lone(armature.pose.bones[name]):
            return True
        return name in cls._read_of(armature, cls._in_chains)

    @staticmethod
    def _in_chains(armature):
        """The names of the bones of *armature* that its IKs turn."""
        out = set()
        for pose_bone in armature.pose.bones:
            for con in pose_bone.constraints:
                if con.type != "IK" or con.mute:
                    continue
                chain, left = pose_bone if con.use_tail else pose_bone.parent, con.chain_count or -1
                while chain is not None and left:
                    out.add(chain.name)
                    chain, left = chain.parent, left - 1
        return out

    #: What :meth:`_read_of` has read of each data-block, while :meth:`read_once` holds; else None.
    _held_read: Optional[Dict[Tuple[Any, str], Any]] = None

    @classmethod
    @contextmanager
    def read_once(cls) -> Iterator[None]:
        """Read what plays the settings of a data-block's constraints (:meth:`settings_that_move`), and what
        its IKs turn (:meth:`in_ik`), once while this holds, however many of its nodes ask: each reads all there
        is of it. Nothing may key, drive, mute or rename any of that meanwhile, but what says so (:meth:`read_anew`)."""
        was, RigUtils._held_read = RigUtils._held_read, {} if RigUtils._held_read is None else RigUtils._held_read
        try:
            yield
        finally:
            RigUtils._held_read = was

    @staticmethod
    def read_anew(block: Any) -> None:
        """Have what :meth:`read_once` holds of *block* read again: it is another by now."""
        for at in [at for at in RigUtils._held_read or () if at[0] == block]:
            del RigUtils._held_read[at]

    @staticmethod
    def _read_of(block: Any, read: Callable[[Any], Any]) -> Any:
        """What *read* finds of *block*, by :meth:`read_once` once."""
        held = RigUtils._held_read
        if held is None:
            return read(block)
        at = block, read.__name__
        if at not in held:
            held[at] = read(block)
        return held[at]

    #: The limits :meth:`solving` holds for a part of the rig: ``(the data-block of each, its data path)``.
    _solved: frozenset = frozenset()

    @classmethod
    @contextmanager
    def solving(cls, limits) -> Iterator[None]:
        """Take each of *limits*, ``(its data-block, its data path)``, for a part of the rig while this holds, as
        any other constraint is, and for none of its owner's own (:meth:`is_own_limit`): a limit another
        app's node would hold to the other of its ends."""
        was, RigUtils._solved = RigUtils._solved, frozenset(limits)
        try:
            yield
        finally:
            RigUtils._solved = was

    @staticmethod
    def _delta(owner, path):
        """``(what a limit's space adds to each of *owner*'s *path* channels, what it sizes each
        by)``: an object's deltas, of a size without their sign."""
        none, whole = (0.0, 0.0, 0.0), (1.0, 1.0, 1.0)
        if getattr(owner, "bone", None) is not None:
            return none, whole
        if path == "location":
            return tuple(owner.delta_location), whole
        return none, tuple(map(abs, owner.delta_scale)) if path == "scale" else whole

    @classmethod
    def limit_order(cls, owner):
        """The order *owner*'s own limits (:meth:`is_own_limit`) read its turn in, as Blender
        spells one; ``""`` where none holds it."""
        held = next((con for con in getattr(owner, "constraints", ()) if con.type == cls.LIMITS["rotation_euler"] and cls.is_own_limit(owner, con)), None)
        if held is None:
            return ""
        mode = owner.rotation_mode if len(owner.rotation_mode) == 3 else "XYZ"
        return mode if held.euler_order == "AUTO" else held.euler_order

    #: The settings of a limit that are its bounds and what puts each in force: a transform's own
    #: limit keeps those that keys or a rig set (:meth:`limit_setting`).
    BOUNDS = frozenset(f"{word}_{axis}" for word in ("min", "max", "use_min", "use_max", "use_limit") for axis in "xyz")

    @classmethod
    def limit_setting(cls, owner, path, index, end, switch=False, below=None, due=False):
        """``(the constraint, the setting's name, a factor, a shift)``: what holds the *end* (0
        the least, 1 the most) of *owner*'s own *path* channel *index* (:meth:`is_own_limit`), or
        puts it in force (*switch*), the setting the channel's number times the one and plus
        the other (:meth:`_unit`, *below* as :meth:`limit` takes it); of two limits the narrower now.
        ``None`` where nothing holds that end: one *due*, about to be keyed or driven, holds whatever it is now."""
        by, shift = cls._unit(owner, path, index, below)
        held, setting, use = cls._limits_at(owner, path, index, end, by, due)
        return None if not held else (held[0], use, 1.0, 0.0) if switch else (held[0], setting, by, shift)

    @classmethod
    def _limits_at(cls, owner, path, index, end, by, due=False):
        """``([a limit], the setting, its switch)`` of *owner*'s own limits that hold the *end* of its *path*
        channel *index*, which counts *by* so much here (:meth:`limit_setting`), the narrowest now first."""
        setting, use = cls._bound_of(path, index, end if by > 0.0 else 1 - end)
        held = [con for con in owner.constraints if con.type == cls.LIMITS[path] and cls.is_own_limit(owner, con) and cls._bounds(con, setting, use, due)] if by else []
        return sorted(held, key=lambda con: getattr(con, setting), reverse=setting.startswith("min")), setting, use

    @classmethod
    def contested(cls, owner, path, index):
        """Whether two of *owner*'s own limits hold one end of its *path* channel *index* and one of them plays,
        so that now the one is the narrower and now the other: no one number of another app's says that. A
        still end at half a turn, which every other is within, is none."""
        import math

        if sum(con.type == cls.LIMITS[path] for con in owner.constraints) < 2:
            return False
        by, _shift = cls._unit(owner, path, index)
        for end in (0, 1):
            held, setting, use = cls._limits_at(owner, path, index, end, by)
            moves = [bool({setting, use} & cls.settings_that_move(con)) for con in held]
            wide = [path == "rotation_euler" and not moving and abs(getattr(con, setting)) > math.pi - 1e-6 for con, moving in zip(held, moves)]
            if any(moves) and wide.count(False) > 1:
                return True
        return False

    @classmethod
    def most_first(cls, owner, path, index):
        """Whether *owner*'s own *path* channel *index* is held to its most first, then to its least, which
        is another place where they cross: by the later of two limits, or by one of a turn, which holds
        ends that cross to its least; so it is where Maya's channel runs the other way."""
        ends = [cls.limit_setting(owner, path, index, end) or cls.limit_setting(owner, path, index, end, due=True) for end in (0, 1)]
        if None in ends:
            return False
        least, most = ([con == held[0] for con in owner.constraints].index(True) for held in ends)
        return least > most or least == most and (path == "rotation_euler" or ends[0][1].startswith("max"))  # one of all else: its own low end first

    @staticmethod
    def _bound_of(path, index, at):
        """The names of a limit's settings that are its low (*at* 0) or its high end on an axis, and
        what puts that in force: of a turn, both at once."""
        axis, word = "xyz"[index], ("min", "max")[at]
        return f"{word}_{axis}", f"use_limit_{axis}" if path == "rotation_euler" else f"use_{word}_{axis}"

    @classmethod
    def _bounds(cls, con, setting, use, due=False):
        """Whether *setting* of the limit *con* holds anything, now or as the scene plays, or, *due*, once it does."""
        moves = cls.settings_that_move(con)
        if not getattr(con, use) and use not in moves:
            return False
        if setting in moves or not use.startswith("use_limit"):
            return True
        ends = cls._turn_sides(con, lambda con, name: name.startswith("use_") or getattr(con, name), (setting,) if due else ())
        return ends.get("xyz".index(setting[-1]), (None, None))[setting.startswith("max")] is not None

    @classmethod
    def limit_ends(cls, owner, con, setting):
        """What *setting* of the constraint *con* is of the limits of *owner*'s own channels
        (:meth:`is_own_limit`), as :meth:`limit_setting` is asked: ``[(path, index, end,
        switch)]``, two where one switch puts both ends in force; ``[]`` where it is none."""
        path = next((path for path, kind in cls.LIMITS.items() if kind == con.type), None)
        if path is None or setting not in cls.BOUNDS or not cls.is_own_limit(owner, con):
            return []
        index, out = "xyz".index(setting[-1]), []
        by, _shift = cls._unit(owner, path, index)
        for at in (0, 1):
            bound, use = cls._bound_of(path, index, at)
            if setting in (bound, use) and by and cls._bounds(con, bound, use):
                out.append((path, index, at if by > 0.0 else 1 - at, setting == use))
        return out

    @classmethod
    def settings_that_move(cls, con):
        """The names of the settings of the constraint *con* that keys, a strip's too, or a driver set."""
        return cls._read_of(con.id_data, cls._settings_moved).get(con.path_from_id(), frozenset())

    #: A data path to a setting of a constraint: the constraint's own, and the setting.
    _SETTING = re.compile(r'((?:pose\.bones\["(?:[^"\\]|\\.)*"\]\.)?constraints\["(?:[^"\\]|\\.)*"\])\.(.+)')

    @classmethod
    def _settings_moved(cls, block):
        """``{the data path of a constraint of *block*: the names of its settings that keys, a strip's too, or a driver set}``."""
        anim, out = getattr(block, "animation_data", None), {}
        for fc in (*(anim.drivers if anim else ()), *CoreUtils.animating_fcurves(block), *(fc for _strip, fc in CoreUtils._nla_fcurves(block))):
            held = cls._SETTING.fullmatch(path) if "constraints[" in (path := fc.data_path) and not fc.mute else None
            if held:
                out.setdefault(held[1], set()).add(held[2])
        return out

    @classmethod
    def is_own_limit(cls, owner, con):
        """Whether *con* holds *owner*'s own channels within limits (:meth:`limit`), in full and
        after all else that plays those channels: what a transform's own limits are in another app. Not
        after a constraint of the same kind of channel that app has none of (``RigGraphExtractor.unsaid``), which moves
        the owner past its channels: it is solved with that, in its turn; nor one across the
        axes that app's joint moves along (:meth:`_along`), nor one after a path that takes it
        past them (``RigGraphExtractor.rides_over``), but before one. What lays the owner
        on a surface (``RigGraphExtractor.laid``) takes the place they hold, and past them.
        What moves of its settings is its bounds and what puts them in force (:attr:`BOUNDS`).
        One that leaves a size of 0 alone is none (:meth:`_spares`), nor one held to be solved (:meth:`solving`)."""
        from blendertk.rig_utils._node_tail import NodeTail
        from blendertk.rig_utils._rig_graph_folds import IkFold
        from blendertk.rig_utils._rig_root import RigRoot
        from blendertk.rig_utils.rig_graph_extract import RigGraphExtractor
        from blendertk.xform_utils._xform_utils import XformUtils

        path = next((path for path, kind in cls.LIMITS.items() if kind == con.type), None)
        space = RigRoot.space_of(con)
        if path is None or not con.enabled or con.influence != 1.0 or space != cls.limit_space(owner, path) or cls.starts_solve(owner, con):
            return False
        if space == "CUSTOM" and (con.space_object is None or con.space_object.get("rig_graph") != "helper"):
            return False
        mode = getattr(con, "euler_order", "AUTO")
        if len(owner.rotation_mode) == 3 and mode not in ("AUTO", owner.rotation_mode) or not cls.settings_that_move(con) <= cls.BOUNDS:
            return False
        if path == "location" and getattr(owner, "bone", None) is not None and not cls._along(owner.bone, con):
            return False
        if path == "scale" and cls._spares(owner, con) or cls._solved and (con.id_data, con.path_from_id()) in cls._solved:
            return False
        held = list(owner.constraints)
        at = held.index(con)
        after, before = held[at + 1 :], held[:at]
        if path == "location":
            lays = (index for index, later in enumerate(after) if RigGraphExtractor.laid(owner, later) is not None)
            after = after[: next(lays, len(after))]
        family = path.partition("_")[0]
        aside = lambda other: family not in (XformUtils.placed_by(other) or (family,))  # noqa: E731  # it leaves what this holds as it is; a parent does not
        others = (other for other in before if other.enabled and not aside(other) and not cls.counts(other) and not cls.takes_size_by(owner, other) and not cls.is_own_limit(owner, other) and not cls._solves(owner, other))
        if any(RigGraphExtractor.unsaid(owner, other) or RigGraphExtractor.rides_over(owner, other) for other in others):
            return False
        kinds = ("IK", *cls.LIMITS.values())  # an IK solves after them all, wherever it stands among them
        twin = cls.switched_by(owner.id_data, owner) if getattr(owner, "bone", None) is not None else None
        folded = twin is not None and any(map(IkFold.stands, twin.constraints))  # within them, as its own turn is
        ends = NodeTail.of(owner)
        told = lambda later: later in ends or cls.counts(later) or IkFold.stands(later) or folded and cls._solves(owner, later) or RigGraphExtractor.rides_over(owner, later) or aside(later)  # noqa: E731
        return all(not later.enabled or later.type in kinds or told(later) for later in after)

    @classmethod
    def _spares(cls, owner, con):
        """Whether a size of *owner* is 0, as set or at a key, that the Limit Scale *con* would have another:
        it leaves such a one alone, where another app's own limits hold it as any. A least that moves may come to,
        and a most does not, for none is under 0."""
        moves = cls.settings_that_move(con)
        plays = lambda axis: any(name.endswith(f"min_{axis}") for name in moves)  # noqa: E731
        shut = [index for index, axis in enumerate("xyz") if plays(axis) or getattr(con, f"use_min_{axis}") and getattr(con, f"min_{axis}") > 0.0 or getattr(con, f"use_max_{axis}") and getattr(con, f"max_{axis}") < 0.0]
        path = owner.path_from_id("scale") if shut else ""
        action, slot = CoreUtils._animating(owner.id_data.animation_data) if shut else (None, None)
        bags = CoreUtils._channelbags(action, slot) if action is not None else []  # asked for by name: an armature has thousands
        curves = {index: fc for bag in bags for index in shut if (fc := bag.fcurves.find(path, index=index)) is not None}
        none = lambda fc: any(point.co[1] == 0.0 == fc.evaluate(point.co[0]) for point in fc.keyframe_points)  # noqa: E731
        return any(none(curves[index]) if index in curves else owner.scale[index] == 0.0 for index in shut)

    @staticmethod
    def _along(bone, con):
        """Whether each axis the limit *con* holds the place of *bone* on lies along one of the
        bone it hangs on, the axes another app's joint moves along: not so where it rests at a
        slant (a face's slider), but with *Local Location* off, which is those axes."""
        if not bone.use_local_location:
            return True
        axes = bone.matrix_local.to_3x3()
        above = bone.parent.matrix_local.to_3x3() if bone.parent else axes.Identity(3)
        rows = above.transposed() @ axes
        held = [index for index, axis in enumerate("xyz") if getattr(con, f"use_min_{axis}") or getattr(con, f"use_max_{axis}")]
        return all(max(abs(row[index]) for row in rows) > 1.0 - 1e-6 for index in held)

    @classmethod
    def _solves(cls, owner, con):
        """Whether *con* gives *owner* the turn an IK gives its twin (:meth:`copies_turn`): the
        solve's own, as one on the bone itself is, a lone bone's (``IkFold.lone``) among those."""
        from blendertk.rig_utils._rig_graph_folds import IkFold

        armature = owner.id_data
        return getattr(owner, "bone", None) is not None and (cls.copies_turn(con, armature) and cls.in_ik(armature, con.subtarget) or con in IkFold.lone(owner))

    @classmethod
    def limits_of(cls, owner, read=getattr, among=None, below=None):
        """``{(path, index): (least, most)}`` of *owner*'s own channels its constraints hold
        (:meth:`is_own_limit`), as :meth:`limit` takes them; the narrower of two.

        Parameters:
            read: ``(constraint, setting) -> value``: what a setting holds, now by default.
            among: Those constraints, where they are known by now.
            below: The axes along which its size is held below none (:meth:`size_side`), where they are."""
        out = {}
        for con in [con for con in owner.constraints if cls.is_own_limit(owner, con)] if among is None else among:
            path = next(path for path, kind in cls.LIMITS.items() if kind == con.type)
            shift, factor = cls._delta(owner, path)
            turns = cls._turn_sides(con, read) if path == "rotation_euler" else {}
            for index, axis in enumerate("xyz"):
                if path == "rotation_euler":
                    ends = turns.get(index, (None, None))
                else:
                    ends = [read(con, f"{end}_{axis}") if read(con, f"use_{end}_{axis}") else None for end in ("min", "max")]
                if all(end is None for end in ends) or not factor[index]:
                    continue
                ends = [None if end is None else (end - shift[index]) / factor[index] for end in ends]
                ends = cls.signed_as(cls._side(owner, index, below), ends) if path == "scale" else ends
                was = out.get((path, index), (None, None))
                out[path, index] = tuple(pick([v for v in (a, b) if v is not None], default=None) for pick, a, b in zip((max, min), was, ends))
        return out

    @staticmethod
    def over(owner):
        """*owner*, an object or a pose bone, then all it hangs under, the nearest first."""
        while owner is not None:
            yield owner
            obj = owner if getattr(owner, "bone", None) is None else None
            if obj is None:
                owner = owner.parent or owner.id_data
            else:
                bones = obj.parent.pose.bones if obj.parent_type == "BONE" and obj.parent is not None and obj.parent.pose is not None else {}
                owner = bones.get(obj.parent_bone) or obj.parent

    @staticmethod
    def flatten(owner, unit=1.0):
        """Have each size of *owner* (an object or a pose bone) that is what one of 0 lands as
        (``ptk.MaMatrix.unsized``, a size being *unit* times that it was told), by which a constraint solves as by any
        other, be 0, as set and as keyed."""
        from blendertk.core_utils.fcurves import Fcurves

        path, none = owner.path_from_id("scale"), lambda size: bool(size) and bool(ptk.MaMatrix.unsized(size / unit))
        for fc in Fcurves.get_fcurves([owner.id_data]):
            points = [point for point in fc.keyframe_points if none(point.co[1])] if fc.data_path == path else ()
            for point in points:
                for at in (point.handle_left, point.handle_right, point.co):  # what it slopes by with it
                    at[1] -= point.co[1]
            if points:
                fc.update()
        if any(map(none, owner.scale)):
            owner.scale = [0.0 if none(size) else size for size in owner.scale]

    @staticmethod
    def sized_basis(owner, least):
        """*owner*'s own channels as a matrix (its basis), each size of 0 as one of *least*: such an axis
        points the way its turn has it, where a matrix with nothing of it tells none."""
        from mathutils import Quaternion

        basis, delta = owner.matrix_basis.copy(), getattr(owner, "bone", None) is None
        lost = [at for at, size in enumerate(owner.scale) if not size * (owner.delta_scale[at] if delta else 1.0)]
        if not lost:
            return basis
        mode = owner.rotation_mode
        turn = owner.rotation_euler if len(mode) == 3 else owner.rotation_quaternion.normalized() if mode == "QUATERNION" else Quaternion(owner.rotation_axis_angle[1:], owner.rotation_axis_angle[0])
        turn = turn.to_matrix()
        if delta:
            turn = (owner.delta_rotation_quaternion if mode == "QUATERNION" else owner.delta_rotation_euler).to_matrix() @ turn
        for at in lost:
            for row in range(3):
                basis[row][at] = turn[row][at] * least
        return basis

    @classmethod
    def own_basis(cls, owner):
        """*owner*'s own channels as a matrix (its basis), each held within its limits
        (:meth:`limits_of`): where an app whose channels are never past them stands it."""
        from mathutils import Euler, Matrix, Quaternion, Vector

        basis, sides, mode = owner.matrix_basis.copy(), cls.limits_of(owner), owner.rotation_mode

        def held(path, values):
            out = []
            for index, value in enumerate(values):
                least, most = sides.get((path, index), (None, None))
                value = value if least is None else max(value, least)
                out.append(value if most is None else min(value, most))
            return out

        for index, value in enumerate(held("location", owner.location)):
            basis[index][3] += value - owner.location[index]
        angles = owner.rotation_euler
        if len(mode) != 3:
            spun = owner.rotation_quaternion if mode == "QUATERNION" else Quaternion(owner.rotation_axis_angle[1:], owner.rotation_axis_angle[0])
            angles = spun.normalized().to_euler(cls.limit_order(owner) or "XYZ")
        turn, size = Euler(held("rotation_euler", angles), angles.order), Vector(held("scale", owner.scale))
        if turn == angles and size == owner.scale:
            return basis
        turn = turn.to_matrix()
        if getattr(owner, "bone", None) is None:  # an object's deltas
            turn = (owner.delta_rotation_quaternion if mode == "QUATERNION" else owner.delta_rotation_euler).to_matrix() @ turn
            size = size * owner.delta_scale
        made = (turn @ Matrix.Diagonal(size)).to_4x4()
        made.translation = basis.translation
        return made

    @classmethod
    def within(cls, owner, path, index, called=None, led=()):
        """How a driver reads *owner*'s *path* channel *index* as its limits leave it, as Maya
        reads a limited channel (``min(max({}, least), most)``, the end held last outside); ``{}`` where it has none.

        Parameters:
            called: What an end that keys or a rig set is read by there, asked with the end (0 the
                least, 1 the most) and whether it is that end's switch: the text of its number, the
                channel's. Left out, each is what it holds now.
            led: ``(constraint, setting)`` of each about to be driven, which plays too."""
        read = "{}"
        still = cls.limits_of(owner).get((path, index), (None, None))
        for end in (1, 0) if called is not None and cls.most_first(owner, path, index) else (0, 1):
            word = ("max", "min")[end]
            held = cls.limit_setting(owner, path, index, end, due=bool(led)) if called is not None else None
            moves = {*cls.settings_that_move(held[0]), *(setting for con, setting in led if con == held[0])} if held is not None else ()
            use = cls.limit_setting(owner, path, index, end, True, due=bool(led))[1] if moves else ""
            if held is not None and held[1] in moves:
                most = called(end, False)
            else:  # it stands; one whose switch plays is held by its own number, on or off now
                stands = (getattr(held[0], held[1]) - held[3]) / held[2] if use in moves else still[end]
                most = None if stands is None else repr(ptk.MaText.typed(stands))
            if use in moves and most is not None:
                read = f"({word}({read}, {most}) if {called(end, True)} else {read})"
            elif most is not None:
                read = f"{word}({read}, {most})"
        return read if read.count("{}") == 1 else read.replace("{}", "{0}")

    @classmethod
    def only_limited(cls, owner):
        """Whether nothing but limits of its own channels holds *owner*."""
        held = [con for con in cls.rig_constraints(owner) if con.enabled and not cls.counts(con)]
        return bool(held) and all(cls.is_own_limit(owner, con) for con in held)

    @classmethod
    def limits_last(cls, owner, but=()):
        """Put the limits of *owner*'s own channels after its other constraints, as they hold
        what those make of it; but for :meth:`surface_order`, and before a path that takes it past
        its channels (``RigGraphExtractor.rides_over``), which what turns it there follows. A fold (``IkFold``) is told within
        them, angle by angle as the joint holds them: a limit after it would read them as others.
        A lone bone's solve (``IkFold.lone``) looks from where all else places it.
        What ends it as its node ends (``NodeTail``) is past them all.
        *but*: the names of those that are no limits of its own, solved where they stand."""
        from blendertk.rig_utils._node_tail import NodeTail
        from blendertk.rig_utils._rig_graph_folds import IkFold
        from blendertk.rig_utils.rig_graph_extract import RigGraphExtractor

        if len(owner.constraints) < 2:  # one is in its order: what each is takes a reading of its group
            return
        for aim in IkFold.lone(owner)[1:]:
            owner.constraints.move(list(owner.constraints).index(aim), len(owner.constraints) - 1)
        solved = cls.switched_by(owner.id_data, owner) if getattr(owner, "bone", None) is not None else None
        folded = any(map(IkFold.stands, (solved or owner).constraints))
        for con in [con for con in owner.constraints if con.type in cls.LIMITS.values() and con.name not in but]:
            first = con.type == cls.LIMITS["rotation_euler"] and (folded or cls.counted_from(owner) is not None)  # its angles, before they are turned
            owner.constraints.move(list(owner.constraints).index(con), 0 if first else len(owner.constraints) - 1)
        path = next((con for con in owner.constraints if RigGraphExtractor.rides_over(owner, con)), None)
        for con in [con for con in owner.constraints if path is not None and con.type in cls.LIMITS.values() and con.name not in but]:
            at, over = (list(owner.constraints).index(one) for one in (con, path))
            owner.constraints.move(at, min(at, over))
        cls.surface_order(owner)
        NodeTail.last(owner, but)

    #: The constraints that turn an owner toward something, from where it stands.
    AIMS = ("TRACK_TO", "DAMPED_TRACK", "LOCKED_TRACK")

    #: A Shrinkwrap's settings that make it Maya's geometry constraint, and no more.
    LAID = {"shrinkwrap_type": "NEAREST_SURFACE", "wrap_mode": "ON_SURFACE", "distance": 0.0, "use_track_normal": False}

    @classmethod
    def surface_order(cls, owner):
        """Put what lays *owner* on a surface (``RigGraphExtractor.lays_on``) after what places it, the limits of
        its place among that, and before what aims it: Maya's geometry constraint takes the
        place its node is given, as its limits hold it, past them, and an aim looks from where
        that leaves it."""
        from blendertk.node_utils._node_groups import NodeGroup
        from blendertk.rig_utils.rig_graph_extract import RigGraphExtractor

        with NodeGroup.unchanged():  # each is told by what its group computes
            laid = [con for con in owner.constraints if RigGraphExtractor.lays_on(con) is not None]
        for con in [con for con in owner.constraints if laid and con.type == cls.LIMITS["location"]] + laid:
            at = list(owner.constraints).index(con)
            aims = [index for index, other in enumerate(owner.constraints) if other.type in cls.AIMS]
            last = min(aims, default=len(owner.constraints))
            owner.constraints.move(at, last - 1 if at < last else last)

    @classmethod
    def channel_axes(cls, owner: Any, family: str) -> Any:
        """The directions the *family* channels (``translate``, ``rotate``, ``scale``) of
        *owner*, an object or a pose bone, move it along: the columns of a 3 x 3, in the
        frame of what it hangs under (the world's, or a root bone's armature's). An object's
        turns count from its delta's turn; its sizes go by its own axes, however it is turned. A bone's
        are its rest's, but its location's the axes it takes (:meth:`location_axes`)."""
        bone = getattr(owner, "bone", None)
        if bone is None:
            axes = owner.matrix_parent_inverse.to_3x3().normalized()
            return axes @ owner.delta_rotation_euler.to_matrix() if family == "rotate" else axes
        axes = cls.location_axes(bone) if family == "translate" else bone.matrix_local.to_3x3()
        if owner.parent is not None:
            axes = owner.parent.bone.matrix_local.to_3x3().inverted_safe() @ axes
        return axes.normalized()

    @staticmethod
    def channels_along(axes: Any, family: str) -> Dict[int, int]:
        """``{a channel: the axis of a space it moves along}``, each 0 to 2, of the channels
        whose directions in that space are the columns of *axes* (:meth:`channel_axes`). One
        between two axes is left out. A turn is copied axis by axis as an euler, of which an angle
        is told with the other two: all three are along the space's own, or none is."""
        found = {}
        for channel in range(3):
            along = max(range(3), key=lambda row: abs(axes[row][channel]))
            if abs(axes[along][channel]) > 0.999 and (family != "rotate" or (along == channel and axes[along][channel] > 0)):
                found[channel] = along
        return found if family != "rotate" or len(found) == 3 else {}

    @staticmethod
    def location_axes(bone):
        """The axes the location of *bone* (a ``bpy.types.Bone``) runs along where it rests, in
        its armature (3x3): its own, or with its Local Location off those of the bone it
        hangs from (the armature's, where it hangs from none)."""
        from mathutils import Matrix

        held = bone if bone.use_local_location else bone.parent
        return Matrix.Identity(3) if held is None else held.matrix_local.to_3x3().normalized()

    @staticmethod
    def hangs_on(obj):
        """``(its parent, that one's bone or "")``: what the object *obj* hangs on; ``(None, "")`` at the root."""
        return obj.parent, obj.parent_bone if obj.parent is not None and obj.parent_type == "BONE" else ""

    @staticmethod
    def world_of(obj, bone=""):
        """Where the object *obj*, or its *bone*, stands in the world as last evaluated."""
        return obj.matrix_world @ obj.pose.bones[bone].matrix if bone else obj.matrix_world.copy()

    @staticmethod
    def own_frame(obj):
        """The frame object *obj*'s own channels count from now, whatever its constraints
        make of them: its parent's, through its parent inverse (the world's where it has
        none), as a matrix. None where it hangs by a way only its world tells (on points)."""
        from mathutils import Matrix

        parent = obj.parent
        if parent is None:
            return Matrix.Identity(4)
        if obj.parent_type == "OBJECT":
            frame = parent.matrix_world
        elif obj.parent_type == "BONE" and obj.parent_bone in parent.pose.bones:
            pose = parent.pose.bones[obj.parent_bone]
            frame = parent.matrix_world @ pose.matrix @ Matrix.Translation((0.0, pose.bone.length, 0.0))
        else:
            return None
        return frame @ obj.matrix_parent_inverse

    @staticmethod
    def rest_under(owner):
        """Where the own channels of *owner* (an object, a pose bone) count from in the frame
        of what it hangs under: a bone's rest over its parent bone's, or in its armature; an
        object's parent inverse, from the tail of the bone it hangs on. The identity for an
        object that hangs from nothing."""
        from mathutils import Matrix

        bone = getattr(owner, "bone", None)
        if bone is not None:
            return bone.matrix_local.copy() if bone.parent is None else bone.parent.matrix_local.inverted() @ bone.matrix_local
        if owner.parent is None:
            return Matrix.Identity(4)
        if owner.parent_type == "BONE" and owner.parent_bone:
            return Matrix.Translation((0.0, owner.parent.data.bones[owner.parent_bone].length, 0.0)) @ owner.matrix_parent_inverse
        return owner.matrix_parent_inverse.copy()

    @classmethod
    def root_under(cls, owner):
        """Where the own channels of *owner*, an object or a pose bone at the root of its
        tree, count from in the world: a bone's rest where its armature stands."""
        rest = cls.rest_under(owner)
        return owner.id_data.matrix_world @ rest if getattr(owner, "bone", None) is not None else rest

    @staticmethod
    def own_signs(node: Any) -> Any:
        """Along which axes the own size of *node*, an object (its delta's too) or a pose bone,
        mirrors it: a matrix of 1 and -1. No turn copied of it, or given it, holds that."""
        import math

        from mathutils import Matrix

        return Matrix.Diagonal((*(math.copysign(1.0, a * b) for a, b in zip(node.scale, getattr(node, "delta_scale", (1.0, 1.0, 1.0)))), 1.0))

    @staticmethod
    def angles_copied(con: Any) -> Any:
        """The Transformation that gives a helper three angles, where the constraint *con* does no
        more than have a bone copy that helper (``RigGraphBuilder._turn_by``), else *con* itself."""
        if con.type != "COPY_ROTATION" or con.target is None or not con.target.get("rig_graph") or con.owner_space != "LOCAL" or con.mute or con.influence != 1.0:
            return con
        if con.mix_mode != "REPLACE" or not all(getattr(con, f"use_{axis}") and not getattr(con, f"invert_{axis}") for axis in "xyz"):
            return con
        held = list(con.target.constraints)
        gives = len(held) == 1 and held[0].type == "TRANSFORM" and held[0].target is not None and bool(held[0].target.get("rig_graph"))
        return held[0] if gives else con

    @classmethod
    def angles_over_mirror(cls, node: Any, order: str) -> List[Tuple[float, bool]]:
        """How a constraint that replaces the turn of *node* (:meth:`own_signs`) is told that turn's
        angles, solved in *order*: ``(times this, and half a turn more)`` for each axis. Blender
        takes any mirror for all three axes turned over, so what is left of another is half a turn
        about one of the node's axes, and the angles solved before that one run the other way."""
        signs = [cls.own_signs(node)[at][at] for at in range(3)]
        left = [sign * signs[0] * signs[1] * signs[2] for sign in signs]
        about = next((at for at, sign in enumerate(left) if sign > 0.0), 0) if min(left) < 0.0 else None
        before = "" if about is None else order[: order.index("XYZ"[about])]
        return [(-1.0 if axis in before else 1.0, at == about) for at, axis in enumerate("XYZ")]

    @staticmethod
    def own_space(owner):
        """The space a constraint counts the own channels of *owner* in from where they start
        (:meth:`rest_under`): its local one, but for a root object, whose local space Blender
        turns by the object's own turn: its world; and for an object on a bone, whose local
        space leaves that bone out: that of an empty hung as it is (``CUSTOM``)."""
        from blendertk.rig_utils._rig_root import RigRoot

        if getattr(owner, "bone", None) is not None:
            return "LOCAL"
        if RigRoot.above(owner) is None:
            return "WORLD"
        return "CUSTOM" if owner.parent_type == "BONE" and owner.parent_bone else "LOCAL"

    @classmethod
    def in_own_space(cls, owner, con) -> bool:
        """Whether the constraint *con* counts the own channels of *owner* from where they
        start (:meth:`own_space`): an empty's space, where a rig's own hangs as *owner* does."""
        from blendertk.rig_utils._rig_root import RigRoot

        space, stand = cls.own_space(owner), con.space_object
        if RigRoot.space_of(con) != space or space != "CUSTOM":
            return RigRoot.space_of(con) == space
        if stand is None or con.space_subtarget or not stand.get("rig_graph") or stand.constraints:
            return False
        if (stand.parent, stand.parent_type, stand.parent_bone) != (owner.parent, owner.parent_type, owner.parent_bone):
            return False
        apart = stand.matrix_parent_inverse @ stand.matrix_basis - owner.matrix_parent_inverse
        return max(abs(value) for row in apart for value in row) < cls.ONE_SIZE

    @staticmethod
    def hide_bone(armature, bone_name: str) -> None:
        """Hide *bone_name* where a rig is posed: the pose bone's own switch; the
        bone's hides it where the skeleton is edited alone."""
        armature.pose.bones[bone_name].hide = True

    @staticmethod
    def bone_hide_slot(armature, bone_name: str) -> tuple:
        """``(data-block, data path)`` of the switch :meth:`hide_bone` sets, for a driver
        or a key: the pose bone's, on the armature object. A driver can read it and hang
        another on it (measured on 5.1: three bones and an object, each reading the one
        above, right in one pass)."""
        import bpy

        return armature, f'pose.bones["{bpy.utils.escape_identifier(bone_name)}"].hide'

    @staticmethod
    def add_bone_constraint(
        armature, bone_name, ctype, target=None, subtarget=None, **props
    ):
        """Add a **pose-bone** constraint (``ctype`` e.g. ``COPY_LOCATION`` / ``STRETCH_TO`` /
        ``DAMPED_TRACK`` / ``SPLINE_IK`` / ``COPY_TRANSFORMS``) to *bone_name*, optionally targeting
        *target* (object) + *subtarget* (a bone name on it). Extra props pass through via ``setattr``.
        Pose bones exist in OBJECT mode, so no mode switch is needed. The bone-level analog of
        :meth:`_constraint`."""
        c = armature.pose.bones[bone_name].constraints.new(ctype)
        if target is not None:
            c.target = target
            if subtarget is not None:
                c.subtarget = subtarget
        for k, v in props.items():
            setattr(c, k, v)
        return c

    @staticmethod
    def add_spline_ik(
        armature, bone_name, curve, chain_count, name="Spline IK", **props
    ):
        """Add a **Spline IK** bone constraint to pose bone *bone_name* so *chain_count* bones up the
        chain fit to *curve* — the faithful analog of Maya's ``ikSplineSolver`` IK handle. Extra
        constraint props (``y_scale_mode``, ``xz_scale_mode``, ``use_curve_radius`` …) pass through."""
        return RigUtils.add_bone_constraint(
            armature,
            bone_name,
            "SPLINE_IK",
            target=curve,
            name=name,
            chain_count=int(chain_count),
            **props,
        )

    @staticmethod
    @CoreUtils.undoable
    @CoreUtils._object_mode
    def bind_armature(mesh, armature, auto_weights=True):
        """Bind *mesh* to *armature* (Maya ``skinCluster`` analog), which a library may hold: it is only
        read. ``auto_weights`` uses Blender's automatic-weights parenting (creates the Armature modifier +
        bone vertex groups); otherwise only the Armature modifier is added (caller supplies weights).
        Returns the Armature modifier. One undo step.

        Raises:
            ValueError: With ``auto_weights``, one of the two is out of the operator's reach: *mesh* is a
                library's, or either is hidden from the view layer.
        """
        import bpy

        if auto_weights:
            with CoreUtils.preserved_selection():
                with CoreUtils._operating_on([armature, mesh], "bind_armature", read=[armature]) as taken:
                    if len(taken) != 2:
                        raise ValueError(f"{mesh.name} cannot be bound to {armature.name}: one of them is linked from a library or not in the view layer")
                    bpy.ops.object.parent_set(type="ARMATURE_AUTO")
            return next((m for m in mesh.modifiers if m.type == "ARMATURE"), None)
        mod = mesh.modifiers.new("Armature", "ARMATURE")
        mod.object = armature
        return mod

    @staticmethod
    def apply_skinning_methods(methods) -> int:
        """Deform each skinned mesh by the method its source states.

        Parameters:
            methods: ``{object: method}``, a method by its UsdSkel word, as
                ``ptk.UsdLayers.skinning_methods`` and
                ``ptk.FbxFile.skinning_methods`` read it off a file.
                ``dualQuaternion`` is an Armature modifier's Preserve Volume,
                Blender's own dual-quaternion skinning; any other is linear.

        Returns:
            The number of modifiers switched.
        """
        switched = 0
        for obj, method in methods.items():
            dual = method == "dualQuaternion"
            for mod in getattr(obj, "modifiers", ()):
                if mod.type == "ARMATURE" and mod.use_deform_preserve_volume != dual:
                    mod.use_deform_preserve_volume = dual
                    switched += 1
        return switched

    @staticmethod
    def get_deform_check(objects, poses=None):
        """How the meshes in *objects* (descendants included) deform, read once, to hold any number of
        changed ones to (:meth:`compare_deform`). Twin of mayatk's ``SkinUtils.get_deform_check``.

        Parameters:
            objects: The original's objects, or their names, read as one, as they are drawn. A mesh in
                Edit Mode is read as it is being edited.
            poses: What it is posed in beside its weights, which are read without any: ``None`` for as it
                stands; frames; or ``{name: what poses the rig}``, called one after another once it is
                read as it stands, the rig left as the last leaves it. The first is where the two are
                matched, so one where they lie on each other.

        Returns:
            The ``ptk.DeformCheck``.

        Raises:
            ValueError: *objects* holds no mesh, or no surface.
        """
        from blendertk.rig_utils._deform_check import _DeformCheckInternal

        return ptk.DeformCheck.read_by(_DeformCheckInternal._deform_readings, objects, poses)

    @staticmethod
    def compare_deform(objects, original, limits=None, poses=None):
        """Whether the meshes in *objects* still deform as those in *original* (``ptk.DeformCheck``): which
        vertices no longer go where they did, how far off, and which bone is to blame, whether the faces
        are the same or not; bones lost or renamed, vertices none holds, another skinning method. Changes
        nothing. Twin of mayatk's ``SkinUtils.compare_deform``.

        Parameters:
            objects: The changed objects, or their names, read as one, descendants included.
            original: What they were made from: objects, or their :meth:`get_deform_check`, which is what
                a mesh edited in place is held to.
            limits: The most of each fault that passes; ``ptk.DeformLimits()`` when ``None``.
            poses: As :meth:`get_deform_check` takes them; the original's own when ``None``. Others, as
                many of them, are compared in order: a clip that starts at another frame. Where the
                original's were called, put the rig back as it stood and give them again.

        Returns:
            The ``ptk.DeformReport``: ``ok``, ``issues`` (each a sentence), and what was read.

        Raises:
            ValueError: Either holds no mesh, the original no surface, or the poses are not as many, or
                are to be given again.

        Example:
            >>> check = RigUtils.get_deform_check(body, poses=range(1, 30, 5))
            >>> ...  # an edit of its weights
            >>> RigUtils.compare_deform(body, check, ptk.DeformLimits(stray=0.5)).ok
        """
        from blendertk.rig_utils._deform_check import _DeformCheckInternal

        return ptk.DeformCheck.compare_by(_DeformCheckInternal._deform_readings, objects, original, limits, poses)

    @staticmethod
    def apply_falloff_weights(
        mesh, group_name, center, radius, profile="linear", add_group=True
    ):
        """Distance-falloff vertex weights — the Blender (vertex-group) analog of mayatk's
        ``SkinUtils.apply_falloff`` (skinCluster ``skinPercent``). Every *mesh* vertex within
        *radius* world units of *center* gets ``group_name`` weight ``w = profile(1 - d/radius)``,
        clamped to [0, 1] -- mayatk's profiles (``ptk.MathUtils.resolve_falloff_profile``:
        ``"linear"`` is ``1 - d/radius``, ``"smoothstep"`` the C1 curve, any
        ``ProgressionCurves`` name, or a callable) -- and its EXISTING group weights are
        scaled by ``(1 - w)`` so the row stays normalized — the group claims ``w`` and the remainder
        REDISTRIBUTES across the vertex's current influences (Maya's ``skinPercent`` semantics), not
        stolen from one bone. Vertices at/beyond the radius are left untouched (``w -> 0`` is
        continuous at the boundary → no crease). Deforms via the Armature modifier because the group
        name matches the (deform) bone name. Returns the vertex group (or ``None`` if absent and
        ``add_group=False``). *center* is any 3-sequence; *radius* is clamped away from zero.

        Only groups matching a DEFORM bone of the mesh's Armature modifier(s) are rescaled —
        Maya's ``skinPercent`` touches skinCluster influences only, and scaling every vertex
        group would corrupt non-skin data (cloth pin groups, selection sets, shape-key masks)."""
        from mathutils import Vector

        profile_fn = ptk.MathUtils.resolve_falloff_profile(profile)
        vg = mesh.vertex_groups.get(group_name)
        if vg is None:
            if not add_group:
                return None
            vg = mesh.vertex_groups.new(name=group_name)
        # Influence set = deform-bone groups of the mesh's armature(s) — the
        # Blender equivalent of the skinCluster influence list.
        deform_names = set()
        for m in mesh.modifiers:
            if m.type == "ARMATURE" and m.object is not None:
                deform_names.update(b.name for b in m.object.data.bones if b.use_deform)
        groups = mesh.vertex_groups
        influence_indices = {
            g.index for g in groups if g.name in deform_names and g.index != vg.index
        }
        center = Vector(center)
        mw = mesh.matrix_world
        r = max(float(radius), 1e-6)
        for v in mesh.data.vertices:
            d = (mw @ v.co - center).length
            if d >= r:
                continue
            w = min(max(float(profile_fn(1.0 - d / r)), 0.0), 1.0)
            # snapshot the vertex's other INFLUENCES before mutating (add() invalidates v.groups)
            others = [
                (g.group, g.weight) for g in v.groups if g.group in influence_indices
            ]
            scale = 1.0 - w
            for gi, gw in others:
                groups[gi].add([v.index], gw * scale, "REPLACE")
            vg.add([v.index], w, "REPLACE")
        return vg

    # ----------------------------------------------------------------- constraints
    @staticmethod
    def _constraint(obj, ctype, target=None, **props):
        c = obj.constraints.new(ctype)
        if target is not None:
            c.target = target
        for k, v in props.items():
            setattr(c, k, v)
        return c

    @staticmethod
    def copy_location(obj, target, influence=1.0, **props):
        """Maya pointConstraint → COPY_LOCATION. Stack two (influence 1, then ``frac``) for a lerp.

        Extra constraint props pass through (``use_offset=True`` adds the owner's pre-constraint
        location, i.e. Maya's ``maintainOffset``; ``name=`` labels it for teardown)."""
        return RigUtils._constraint(
            obj, "COPY_LOCATION", target, influence=influence, **props
        )

    @staticmethod
    def copy_rotation(obj, target, influence=1.0, **props):
        """Maya orientConstraint → COPY_ROTATION."""
        return RigUtils._constraint(
            obj, "COPY_ROTATION", target, influence=influence, **props
        )

    @staticmethod
    def damped_track(obj, target, track_axis="TRACK_Y", **props):
        """Single-axis aim (Maya aimConstraint, no up-vector) → DAMPED_TRACK."""
        return RigUtils._constraint(
            obj, "DAMPED_TRACK", target, track_axis=track_axis, **props
        )

    @staticmethod
    def track_to(obj, target, track_axis="TRACK_Y", up_axis="UP_Z", **props):
        """Aim with an up-vector (full Maya aimConstraint) → TRACK_TO."""
        return RigUtils._constraint(
            obj, "TRACK_TO", target, track_axis=track_axis, up_axis=up_axis, **props
        )

    @staticmethod
    def child_of(obj, target, set_inverse=True, **props):
        """Maya parentConstraint(maintainOffset=True) → CHILD_OF (inverse bound at the current pose).

        Extra props pass through — pass ``use_scale_x/y/z=False`` for a strict Maya
        ``parentConstraint`` mirror (that constraint drives translate/rotate only)."""
        c = RigUtils._constraint(obj, "CHILD_OF", target, **props)
        if set_inverse:
            c.inverse_matrix = target.matrix_world.inverted()
        return c

    # ----------------------------------------------------------------- drivers
    #: Blender takes two keys of a curve that stand no farther apart than this for one.
    KEYS_APART = 0.01

    @staticmethod
    def _driver_add(obj, data_path, index=None):
        """The driver F-curve on ``obj.<data_path>[index]``, a new one driving
        its expression's value as is. ``driver_add`` maps a new driver through
        two keys, (0, 0) and (1, 1), and an F-curve reads a value within 1e-4
        of a key as the key's (measured on 5.1: a driver worth 0.0001 drove
        0); a curve with no key passes the value through, so a new one's are
        cleared. A driver already there is returned as it stands; with no
        *index*, an array property's F-curves come back as a list, as
        ``driver_add`` returns them."""
        ad = getattr(obj.id_data, "animation_data", None)
        before = {(d.data_path, d.array_index) for d in ad.drivers} if ad else set()
        made = (
            obj.driver_add(data_path, index)
            if index is not None
            else obj.driver_add(data_path)
        )
        for fc in made if isinstance(made, list) else (made,):
            if (fc.data_path, fc.array_index) not in before:
                fc.keyframe_points.clear()
        return made

    #: What the modifier is called that keeps a driven size off none (:meth:`_keep_off_none`).
    OFF_NONE = "Off none"

    @classmethod
    def _keep_off_none(cls, fc, least):
        """Have the driver *fc* of a size give *least* more than it says, where that is none a frame finds no way to turn in:
        a term of its own, by a *Generator* modifier called :attr:`OFF_NONE`, which no reader of what the driver says takes for
        a part of that (:meth:`_driver_curve`)."""
        held = fc.modifiers.new("GENERATOR")
        held.name, held.use_additive = cls.OFF_NONE, True
        held.coefficients = (least, *([0.0] * (len(held.coefficients) - 1)))

    #: What a Built-In Function modifier of a driver's curve works out, in a driver's words.
    _CURVE_FUNCTIONS = {"SIN": "sin", "COS": "cos", "TAN": "tan"}

    @classmethod
    def _driver_curve(cls, fc):
        """What the F-curve *fc* of a driver makes of the number its expression gives, as
        ``(math, points, past)``: the expression that number goes through (``{0}`` in it, alone
        where nothing is done to it), the ``(x, y)`` keys what comes of that is mapped through,
        and how those repeat before the first and past the last (``ptk.KeyCurve``'s word for an
        infinity, "" where they do not). No keys where the curve passes the number on as it
        is: none in it, or the two a new driver starts with (:meth:`_driver_add`), which run on
        past both; two that hold past them, or bend between, are a map of their own.

        A modifier is told where its math is an expression's (Generator, Built-In Function,
        Limits) or an infinity (Cycles without a count); ``None`` for a curve with any other
        on it, or one that acts in part or for a range."""
        keys = list(fc.keyframe_points)
        live = [mod for mod in fc.modifiers if mod.is_valid and not mod.mute and mod.name != cls.OFF_NONE]
        if any(mod.use_restricted_range or (mod.use_influence and mod.influence != 1.0) for mod in live):
            return None
        past = ("", "")
        for mod in live:
            if mod.type != "CYCLES":
                continue
            past = tuple(CoreUtils.CURVE_CYCLES.get(mode, "") for mode in (mod.mode_before, mod.mode_after))
            if any(word and count for word, count in zip(past, (mod.cycles_before, mod.cycles_after))):
                return None
        points = [tuple(k.co) for k in keys]
        if len(points) == 2 and fc.extrapolation == "LINEAR" and not any(past):
            on = [*points, *(tuple(at) for k in keys if k.interpolation == "BEZIER" for at in (k.handle_left, k.handle_right))]
            if {k.interpolation for k in keys} <= {"LINEAR", "BEZIER"} and all(abs(x - y) <= 1e-6 * abs(x) for x, y in on):
                points = []

        def held(value, mod, axis):  # as the modifier holds it: its least first, then its most
            for word, side in (("max", "min"), ("min", "max")):
                if getattr(mod, f"use_{side}_{axis}"):
                    value = f"{word}({value}, {number(getattr(mod, f'{side}_{axis}'))})"
            return value

        def number(value):  # one the modifier keeps in single precision, as it was typed
            return repr(float(f"{value:.7g}"))

        at = "{0}"  # where the curve is read: its last modifier has the first word there
        for mod in reversed(live):
            at = held(at, mod, "x") if mod.type == "LIMITS" else at
        value = at if keys else "{0}"
        for mod in live:
            if mod.type == "CYCLES":
                continue
            if mod.type == "LIMITS":
                over = held(value, mod, "y")
                if over != value and points:
                    return None
                value = over
                continue
            if any(past):  # read where the repeat stands, which no expression says
                return None
            if mod.type == "GENERATOR":
                held_by = [number(c) for c in mod.coefficients]
                if mod.mode == "POLYNOMIAL":
                    made = " + ".join([held_by[0], *(f"{c} * ({at}){f' ** {n}' if n > 1 else ''}" for n, c in enumerate(held_by[1:], 1))])
                else:
                    made = " * ".join(f"({by} * ({at}) + {plus})" for by, plus in zip(held_by[::2], held_by[1::2]))
            elif mod.type == "FNGENERATOR" and mod.function_type in cls._CURVE_FUNCTIONS:
                by, plus, high, over = map(number, (mod.phase_multiplier, mod.phase_offset, mod.amplitude, mod.value_offset))
                made = f"{high} * {cls._CURVE_FUNCTIONS[mod.function_type]}({by} * ({at}) + {plus}) + {over}"
            else:
                return None
            if mod.use_additive:
                if points:
                    return None
                made = f"{value} + {made}"
            value, points = f"({made})", []
        return (at, points, past) if points else (value, points, ("", ""))

    @staticmethod
    def _target_path(target):
        """The data path the driver variable's *target* reads, a number of a vector by its place
        (``location[0]``) where the driver calls it by its letter (``location.x``)."""
        path = str(target.data_path)
        head, _dot, letter = path.rpartition(".")
        if len(letter) != 1 or not head or target.id is None:
            return path
        over, _dot, name = head.rpartition(".")
        try:
            prop = (target.id.path_resolve(over) if over else target.id).bl_rna.properties.get(name)
        except (AttributeError, ValueError):
            return path
        words = {"QUATERNION": "wxyz", "AXISANGLE": "wxyz", "COLOR": "rgba", "COLOR_GAMMA": "rgba"}
        at = words.get(prop.subtype, "xyzw").find(letter.lower()) if prop is not None and getattr(prop, "is_array", False) else -1
        return path if at < 0 else f"{head}[{at}]"

    @staticmethod
    def refresh_drivers(objects):
        """Force-recompile every driver on ``objects`` — call ONCE after building a rig's drivers.

        A *script-built* driver caches a stale compile (it first evaluates with an incomplete
        variable set → wrong/0 result, sometimes a 'Math Domain Error'). The reliable trigger is to
        let the depsgraph settle the new drivers/relations (``view_layer.update()``), THEN re-assign
        each expression to force a recompile against the now-complete variable set.
        """
        from blendertk.core_utils._core_utils import CoreUtils

        CoreUtils._recompile_drivers(objects)

    @staticmethod
    def add_distance_driver(
        obj,
        data_path,
        index,
        a,
        b,
        expression="dist",
        var_name="dist",
        space="WORLD_SPACE",
    ):
        """Drive ``obj.<data_path>[index]`` from the live distance between objects ``a`` and ``b``
        (a ``LOC_DIFF`` variable named ``var_name``), each read in *space*, a target
        ``transform_space``: ``"LOCAL_SPACE"`` reads each object's own channels (its
        ``matrix_basis``, without the parent-inverse), so two siblings' distance ignores any scale
        above their parent. An object with no parent is the exception: Blender's local space of
        one takes the object's own rotation out (measured), so pass ``"WORLD_SPACE"`` for it.
        Replaces a Maya ``distanceBetween`` +
        driven key. ``expression`` is evaluated with that variable in scope (default just the
        distance).

        Call :meth:`refresh_drivers` once after building all of a rig's drivers — script-built
        drivers don't compile correctly until then (see that method)."""
        fc = RigUtils._driver_add(obj, data_path, index)
        drv = fc.driver
        drv.type = "SCRIPTED"
        var = drv.variables.new()
        var.name = var_name
        var.type = "LOC_DIFF"
        var.targets[0].id = a
        var.targets[1].id = b
        for target in var.targets:
            target.transform_space = space
        fc.driver.expression = expression
        return fc

    @staticmethod
    def add_transform_driver(
        obj,
        data_path,
        index,
        target,
        transform_type,
        space="WORLD_SPACE",
        expression=None,
        var_name="var",
    ):
        """Drive ``obj.<data_path>[index]`` from a single transform channel of ``target`` (a
        ``TRANSFORMS`` variable). E.g. an auto-rolling wheel: rotation ← its own travel.

        Returns the fcurve so extra variables can be appended (see ``add_prop_var``) before the
        ``expression`` references them. Call :meth:`refresh_drivers` once after building all of a
        rig's drivers — script-built drivers don't compile correctly until then."""
        fc = RigUtils._driver_add(obj, data_path, index)
        drv = fc.driver
        drv.type = "SCRIPTED"
        var = drv.variables.new()
        var.name = var_name
        var.type = "TRANSFORMS"  # API enum; the UI labels this "Transform Channel"
        t = var.targets[0]
        t.id = target
        t.transform_type = transform_type
        t.transform_space = space
        fc.driver.expression = expression if expression is not None else var_name
        return fc

    @staticmethod
    def add_prop_var(fcurve, name, id_obj, data_path, id_type=None):
        """Append a ``SINGLE_PROP`` variable to an existing driver fcurve — e.g. a control's keyable
        custom property (``data_path='["wheelHeight"]'``) the driver expression reads live.

        ``id_type`` defaults to ``None``, which leaves ``DriverTarget.id_type`` at its RNA
        default (``'OBJECT'``) — the common case for every existing caller (rig controls are
        always Objects). Pass an explicit RNA id_type enum (e.g. ``'KEY'``) when ``id_obj`` is a
        non-Object ID datablock (a mesh's ``shape_keys``, a material node tree, …) — Blender
        rejects the assignment otherwise (``DriverTarget.id`` type-checks against ``id_type``).

        *id_obj* is tagged as changed: a custom property set from a script is not in the copy
        Blender evaluates until something tags its owner, and a driver made to read it
        meanwhile plays 0 through every frame after (measured on 5.1).

        One number of a bone's array (``.scale[1]``) falls back on what it is now: Blender follows a
        renamed bone in no path that ends in an index (5.1), and what reads one would play 0 until
        the bone has its name again.
        """
        id_obj.update_tag()
        var = fcurve.driver.variables.new()
        var.name = name
        var.type = "SINGLE_PROP"
        if id_type is not None:
            var.targets[0].id_type = id_type
        var.targets[0].id = id_obj
        var.targets[0].data_path = data_path
        if re.match(r"pose\.bones\[.*\]\.\w+(\[\d+\])+$", data_path):
            var.targets[0].use_fallback_value, var.targets[0].fallback_value = True, id_obj.path_resolve(data_path)
        return var

    @staticmethod
    def add_transform_var(fcurve, name, target, transform_type, space="WORLD_SPACE"):
        """Append a ``TRANSFORMS`` variable (a single transform channel of *target*) to an existing
        driver fcurve — the multi-input companion to :meth:`add_prop_var` for rigs whose driver
        expression reads several world-space channels (e.g. the shadow rig reading a light's +
        contact's world position). ``add_transform_driver`` seeds the first such var; this appends
        the rest."""
        var = fcurve.driver.variables.new()
        var.name = name
        var.type = "TRANSFORMS"  # API enum; the UI labels this "Transform Channel"
        t = var.targets[0]
        t.id = target
        t.transform_type = transform_type
        t.transform_space = space
        return var

    @staticmethod
    def ensure_custom_prop(obj, name, value, min_value=None, max_value=None):
        """Set a keyable custom property (Maya's ``addAttr`` analog), creating it if absent and
        configuring soft UI limits. Existing values are preserved; only missing props are seeded."""
        if name not in obj:
            obj[name] = value
        try:
            ui = obj.id_properties_ui(name)
            kw = {}
            if min_value is not None:
                kw["min"] = min_value
                kw["soft_min"] = min_value
            if max_value is not None:
                kw["max"] = max_value
                kw["soft_max"] = max_value
            if kw:
                ui.update(**kw)
        except (AttributeError, TypeError):
            pass
        return obj[name]

    @staticmethod
    def remove_driver(obj, data_path, index=None):
        """Remove a driver on ``obj.<data_path>[index]`` if present (idempotent; for re-entrant rigs)."""
        try:
            if index is not None:
                obj.driver_remove(data_path, index)
            else:
                obj.driver_remove(data_path)
        except (TypeError, RuntimeError):
            pass

    # ----------------------------------------------------------------- channels
    @staticmethod
    def lock_channels(obj, location=None, rotation=None, scale=None):
        """Lock the given transform channels (each a 3-tuple of bools, or ``None`` to leave as-is)."""
        if location is not None:
            obj.lock_location = location
        if rotation is not None:
            obj.lock_rotation = rotation
        if scale is not None:
            obj.lock_scale = scale
        return obj
