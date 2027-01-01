# !/usr/bin/python
# coding=utf-8
"""A rig's apparatus: built as Blender's own where the file states a rig to rebuild, removed
where a bake left it inert (``ptk.MaReading.apparatus``).

One part of what :class:`~blendertk.env_utils.maya_bridge._scene_import.MayaSceneImport` lands.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

import pythontk as ptk


class _ApparatusLanding:
    """Builds the stated rig on what arrived, and removes the apparatus that drives nothing here.

    Not ``ptk.RigLanding``, which says how one node landed against its description."""

    #: Object types the machinery strip refuses to remove whatever the reading
    #: says. The producer already proved nothing content sits under a node it
    #: named; this is the net under that proof, so a short-name collision costs
    #: an un-stripped Empty instead of a mesh.
    MACHINERY_NEVER = (
        "MESH",
        "CAMERA",
        "LIGHT",
        "SURFACE",
        "META",
        "VOLUME",
        "FONT",
        "LATTICE",
        "SPEAKER",
        "POINTCLOUD",
        "GPENCIL",
        "GREASEPENCIL",
    )

    #: A pose bone a driver's path names (``pose.bones["name"]...``).
    _POSE_BONE = re.compile(r'pose\.bones\["((?:[^"\\]|\\.)*)"\]')
    #: A bone a driver's path on armature data names (``bones["name"].hide``).
    _DATA_BONE = re.compile(r'^bones\["((?:[^"\\]|\\.)*)"\]')

    def __init__(self, logger: Any) -> None:
        self.logger = logger

    def build(
        self,
        rig: Mapping[str, Any],
        imported: List[Any],
        made: Optional[Mapping[str, Any]] = None,
        names: Any = None,
        rests: Iterable[Any] = (),
        solves: Iterable[Callable[..., None]] = (),
    ) -> Optional[Dict[str, Any]]:
        """Build the file's *rig* (``ptk.MaReading.apparatus``) as Blender's own constraints
        and drivers, each held against where Maya's rig stands (``ptk.RigTransfer``). A
        record's node is the one the scene's maker made of it (*made*, ``_LandedNames.made``).

        *names* (a ``_LandedNames``) says the material made of each shader, and is told what each Maya node a record took in became:
        the thing that record stands as (``RigGraphBuilder.stands_for``), and the links
        that waited for it are pointed (``_LandedNames.settle``). Each of *rests*
        (``MaMaking.land``'s) then holds its own channels beneath what was built
        (``ScenePlaces.hold_rests``), as Maya holds them in each constraint's rest. What a
        record plays landed standing, or with its own keys beneath: *solves*
        (``MaMaking.land``'s) key it as the rig plays it once its record falls, before
        anything that follows it is measured again (``RigGraphBuilder``'s *plays*). A build
        that cannot be finished leaves nothing behind, and all of it keyed so."""
        from blendertk.core_utils._core_utils import CoreUtils
        from blendertk.env_utils.ma_file._places import ScenePlaces
        from blendertk.node_utils._node_utils import NodeUtils
        from blendertk.rig_utils.rig_graph_build import RigGraphBuilder

        rests, given = list(rests), []
        paths = {node.id: node.path for node in ptk.RigGraph.from_dict(rig.get("graph") or {}).nodes}

        def plays(parts: Optional[Sequence[str]]) -> None:
            given[:] = ScenePlaces.give_back(given)
            for key in solves:
                key(None) if parts is None else key([paths[part] for part in parts if part in paths], [part for part in parts if part not in paths])

        builder = RigGraphBuilder(made, plays, {name: material for name, (material, _called) in names.shaders.items()} if names is not None else None)
        with CoreUtils.preserved_frame():  # built where the file stood: a scene that keeps its clock is elsewhere
            stood = rig.get("verify_stood")
            if stood is not None:
                CoreUtils.frame_player()(math.floor(stood), stood - math.floor(stood))
            try:
                result = ptk.RigTransfer.apply(
                    rig,
                    builder,
                    imported,
                    source_unit="cm",
                    source_up_axis="y",
                    logger=self.logger,
                    built=lambda: given.extend(ScenePlaces.hold_rests(rests)),
                )
            except Exception:  # said as the step's failure is
                builder.abandon()
                raise
        ScenePlaces.give_back(given)
        if names is not None:
            asked = {name for name, _point in names.owed}
            for record in self.records(rig):
                known = asked.intersection(ptk.MaReading.taken_in(record))  # a link marks the bone it goes by (``NodeUtils.bone_word``): none is made unasked
                stands = builder.stands_for(str(record.get("id"))) if known else None
                try:
                    link = NodeUtils.link_to(stands) if stands is not None else None
                except ReferenceError:  # taken back since
                    link = None
                for name in known if link is not None else ():
                    names.became.setdefault(name, link)
            names.settle()
        return result

    @staticmethod
    def hang(home: Any, imported: List[Any], tops: Iterable[str], name: str) -> None:
        """Hang what landed in the collection *home* from a root called *name*, where its rig needs
        one (``RigRoot.hang``): *tops*, by name, and the helpers the build left under nothing, but for
        those that stand nowhere (``RigGraphBuilder.stands_anywhere``)."""
        from blendertk.rig_utils._rig_root import RigRoot
        from blendertk.rig_utils.rig_graph_build import RigGraphBuilder

        root = RigRoot.of(home)
        loose = [obj for obj in home.all_objects if RigGraphBuilder.is_helper(obj) and not RigGraphBuilder.stands_anywhere(obj)]
        RigRoot.hang(imported, set(tops), loose, name, root)

    @staticmethod
    def records(rig: Optional[Mapping[str, Any]]) -> List[Mapping[str, Any]]:
        """The records of the file's *rig* (``ptk.RigGraph``'s), as written."""
        return list(((rig.get("graph") or {}).get("records") or ()) if isinstance(rig, Mapping) else ())

    @staticmethod
    def _drop_shapes(shapes: Iterable[Any]) -> None:
        """Remove each of *shapes* a landing made (``MaMaking._drawn_by``) that no bone draws
        by any more, and a collection of shapes left empty."""
        import bpy

        from blendertk.node_utils._node_utils import NodeUtils

        drawn = {p.custom_shape for a in bpy.data.objects if a.type == "ARMATURE" for p in a.pose.bones}
        for shape in shapes:
            if shape in drawn or shape.get(NodeUtils.MAYA_NODE_TYPE_PROP) != "nurbsCurve":
                continue
            homes = list(shape.users_collection)
            bpy.data.objects.remove(shape, do_unlink=True)
            for home in homes:
                if not home.objects and not home.children:
                    bpy.data.collections.remove(home)

    def strip(
        self, machinery: Mapping[str, str], imported: List[Any], made: Mapping[str, Tuple[str, str]]
    ) -> List[Any]:
        """Drop the rig apparatus the bake left inert (*machinery*, ``{path: kind}``:
        ``ptk.MaReading.apparatus``). What held only that stays what it was: a group
        (:meth:`_keep_kind`).

        A file states every DAG node, so a rig that is not rebuilt arrives twice over:
        its motion, as keys on whatever renders, and the whole apparatus that used to
        produce it -- constraint nodes, IK handles, control curves, up-vector locators,
        the groups holding only those, and joints nothing is skinned to. Here it drives
        nothing; it just selects, draws and fills the outliner.

        The reading NAMES it, and the maker says what it made of each path (*made*,
        ``_LandedNames.made``): no name is matched by its look. What is Blender's here is
        only the facts: what hangs under each, and which are load-bearing
        (:meth:`_bearing`). Which of them may go is ``ptk.RigMachinery.drop``.

        Returns:
            list: *imported* without the removed objects.
        """
        import bpy

        from blendertk.node_utils._node_utils import NodeUtils

        named: Dict[str, str] = {}
        in_armature: Dict[str, Dict[str, str]] = {}  # a joint landed as a bone of one
        for path, kind in machinery.items():
            obj, bone = made.get(path) or ("", "")
            if bone:
                in_armature.setdefault(obj, {})[bone] = kind
            elif obj:
                named[obj] = kind
        if not named and not in_armature:
            return imported
        nodes = {obj for obj, bone in made.values() if not bone}
        protected, bearing = self._bearing()
        kids: Dict[str, List[str]] = {}
        held: Dict[str, Any] = {}  # what each hangs on, as the file has it
        for obj in bpy.data.objects:
            above = obj.parent
            if above is None:  # one that takes nothing of a node stands at the root, and says which
                above, bone = NodeUtils.hung_on(obj)
                above = None if bone else above
            if above is not None:
                kids.setdefault(above.name, []).append(obj.name)
                held[obj.name] = above
        doomed, refused = ptk.RigMachinery.drop(named, self._families(named, kids), protected=protected)
        bones: Dict[str, str] = {}
        for name, kinds in in_armature.items():
            armature = bpy.data.objects.get(name)
            if armature is not None and name not in doomed:
                bones.update(self._strip_bones(armature, kinds, bearing.get(name, ())))
                own = armature.data.bones or name in nodes or name in protected or kids.get(name)
                if not own:  # it stood for no node of the file, and its last joint is gone
                    doomed[name] = "joint"
        if bones:
            self.logger.info(
                f"Removed {len(bones)} bone(s) only Maya's rig works with from "
                f"{len(in_armature)} armature(s) (by kind: {ptk.RigMachinery.tally(bones)})."
            )
        if not doomed:
            return imported
        removed, failed = 0, 0
        holders = {held[name] for name in doomed if name in held and held[name].name not in doomed}
        # Order does not matter: removing a parent orphans children that are
        # themselves on the list, and an orphan's transform is read by nobody.
        for name in sorted(doomed):
            obj = bpy.data.objects.get(name)
            if obj is None:
                continue
            try:
                bpy.data.objects.remove(obj, do_unlink=True)
                removed += 1
            except (ReferenceError, RuntimeError):
                failed += 1
        self.logger.info(
            f"Removed {removed} object(s) only Maya's rig works with "
            f"(by kind: {ptk.RigMachinery.tally(doomed)}): what they move plays by "
            "its own rig, or by its keys."
        )
        if refused:
            self.logger.warning(
                f"Kept {len(refused)} object(s) the file called rig "
                "apparatus: something renderable, skinned or rig-driven sits "
                f"under them ({', '.join(refused[:4])})."
            )
        if failed:
            self.logger.warning(f"{failed} rig-apparatus object(s) refused removal.")
        self._keep_kind(holders)
        live = []
        for obj in imported:
            try:
                if obj.name not in doomed:
                    live.append(obj)
            except ReferenceError:
                continue
        return live

    @staticmethod
    def _keep_kind(holders: Iterable[Any]) -> None:
        """Stamp each Empty of *holders* the strip left holding nothing as the group it was
        read as (``NodeUtils.get_maya_node_type`` reads a bare Empty as a locator): removing
        a rig's apparatus never changes what held it."""
        from blendertk.node_utils._node_utils import NodeUtils

        for holder in holders:
            try:
                bare = holder.type == "EMPTY" and not holder.children and holder.empty_display_type == "PLAIN_AXES"
                if bare and not holder.get(NodeUtils.MAYA_NODE_TYPE_PROP):
                    NodeUtils.set_maya_node_type(holder, "group")
            except ReferenceError:  # removed with what it held
                continue

    @staticmethod
    def _families(names: Iterable[str], kids: Mapping[str, Sequence[str]]) -> Dict[str, List[str]]:
        """``{name: [it and all under it]}`` of each of *names*, by what is right under each
        (*kids*)."""
        out: Dict[str, List[str]] = {}
        for name in names:
            family = [name]
            for member in family:  # grows as it is walked
                family += kids.get(member, ())
            out[name] = family
        return out

    @classmethod
    def _bearing(cls) -> Tuple[set, Dict[str, set]]:
        """What the scene leans on: ``(object names, {armature name: bone names})``. Anything
        renderable; an armature something is skinned to, and the bones it is weighted to;
        what holds a constraint, and what one reaches; what a driver reads or drives; a bone
        an object hangs on, as an object's child keeps it."""
        import bpy

        from blendertk.node_utils._node_utils import NodeUtils

        objects, bones = cls._driver_users()

        def note(obj: Any, bone: str = "") -> None:
            objects.add(obj.name)
            if bone:
                bones.setdefault(obj.name, set()).add(bone)

        for obj in bpy.data.objects:
            if obj.type in cls.MACHINERY_NEVER:
                note(obj)
            for modifier in obj.modifiers:
                if modifier.type == "ARMATURE" and modifier.object is not None:
                    note(modifier.object)
                    bones.setdefault(modifier.object.name, set()).update(group.name for group in obj.vertex_groups)
            holder, bone = NodeUtils.hung_on(obj)  # a child taking nothing of its bone too
            if holder is not None and bone:
                bones.setdefault(holder.name, set()).add(bone)
            for owner in (obj, *(obj.pose.bones if obj.pose else ())):
                for con in owner.constraints:
                    note(obj, "" if owner == obj else owner.name)
                    ends = [(con, "target", "subtarget"), (con, "pole_target", "pole_subtarget")]
                    ends += [(end, "target", "subtarget") for end in getattr(con, "targets", ())]
                    for end, target, bone in ends:
                        if getattr(end, target, None) is not None:
                            note(getattr(end, target), getattr(end, bone, ""))
        return objects, bones

    @classmethod
    def _driver_users(cls) -> Tuple[set, Dict[str, set]]:
        """What the scene's drivers read and drive: ``(object names,
        {armature name: bone names})``. Load-bearing for the machinery strip
        as a constraint's owner and target are: a rebuilt rig reads a
        control's channel, and drives a bone's, through a driver."""
        import bpy

        objects: set = set()
        bones: Dict[str, set] = {}

        def note(source: Any, path: str = "", bone: str = "") -> None:
            if isinstance(source, bpy.types.Armature):  # a bone's own flag, on its data
                for owner in (obj for obj in bpy.data.objects if obj.data == source):
                    objects.add(owner.name)
                    bones.setdefault(owner.name, set()).update(cls._DATA_BONE.findall(path or ""))
                return
            if not isinstance(source, bpy.types.Object):
                return
            objects.add(source.name)
            named = {bone} if bone else set()
            named.update(cls._POSE_BONE.findall(path or ""))
            if named:
                bones.setdefault(source.name, set()).update(named)

        for holder in (*bpy.data.objects, *bpy.data.armatures):
            anim = getattr(holder, "animation_data", None)
            for fcurve in getattr(anim, "drivers", None) or ():
                note(holder, fcurve.data_path)
                for variable in fcurve.driver.variables:
                    for target in variable.targets:
                        note(
                            target.id,
                            getattr(target, "data_path", ""),
                            getattr(target, "bone_target", ""),
                        )
        return objects, bones

    @classmethod
    def _strip_bones(cls, armature: Any, kinds: Mapping[str, str], bearing: Iterable[str]) -> Dict[str, str]:
        """Drop from *armature* the bones of *kinds* (``{bone: kind}``), each with every bone
        under it, and return those dropped. One over a bone the scene leans on (*bearing*:
        :meth:`_bearing`) stays, with all it holds."""
        from blendertk.rig_utils._rig_utils import RigUtils

        kids: Dict[str, List[str]] = {}
        for bone in armature.data.bones:
            if bone.parent is not None:
                kids.setdefault(bone.parent.name, []).append(bone.name)
        doomed, _refused = ptk.RigMachinery.drop(kinds, cls._families(kinds, kids), protected=bearing)
        if not doomed:
            return {}
        shapes = {armature.pose.bones[n].custom_shape for n in doomed if n in armature.pose.bones} - {None}
        with RigUtils._active_mode(armature, "EDIT"):
            edit_bones = armature.data.edit_bones
            for name in doomed:
                edit_bone = edit_bones.get(name)
                if edit_bone is not None:
                    edit_bones.remove(edit_bone)
        cls._drop_shapes(shapes)
        return doomed
