# !/usr/bin/python
# coding=utf-8
"""A rig's apparatus: built as Blender's own where a document states it (``rig``), removed
where a bake left it inert (``machinery``).

One part of what :class:`~blendertk.env_utils.maya_bridge._scene_import.MayaSceneImport` lands.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any, Dict, List, Optional, Sequence, Tuple

import pythontk as ptk


class _ApparatusLanding:
    """Builds the stated rig on what arrived, and removes the apparatus that drives nothing here.

    Not ``ptk.RigLanding``, which says how one node landed against its description."""

    #: Object types the machinery strip refuses to remove whatever the manifest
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

    def __init__(self, logger: Any) -> None:
        self.logger = logger

    def build(
        self, manifest: Mapping[str, Any], imported: List[Any], made: Optional[Mapping[str, Any]] = None
    ) -> Optional[Dict[str, Any]]:
        """Build the manifest's ``rig`` section as Blender's own constraints and drivers,
        each held against where Maya's rig stands (``ptk.RigTransfer``). A record's node
        is the one the scene's maker made of it (*made*, ``_LandedNames.made``)."""
        from blendertk.rig_utils.rig_graph_build import RigGraphBuilder

        return ptk.RigTransfer.apply(
            manifest.get(ptk.HandoffManifest.RIG),
            RigGraphBuilder(made),
            imported,
            source_unit="cm",
            source_up_axis="y",
            logger=self.logger,
        )

    def strip(
        self, manifest: Mapping[str, Any], imported: List[Any]
    ) -> List[Any]:
        """Drop the rig apparatus the bake left inert (manifest ``machinery``).

        A carrier ships every DAG node as an object, so a rig that could not
        travel arrives twice over: its motion, as keys on whatever renders, and
        the whole apparatus that used to produce it -- constraint nodes, IK
        handles, control curves, up-vector locators, the groups holding only
        those, and joints nothing is skinned to. Here it drives nothing; it just
        selects, draws and fills the outliner. On the production module that is
        ~1100 objects of the 2643 delivered, and it arrives identically in BAKE
        mode, because baking never removed it.

        The producer NAMES it -- deleting at the source would delete the motion
        the export was about to record -- and this drops it once the payload is
        in. What is Blender's here is only the facts: which objects arrived, what
        hangs under each, and which are load-bearing (anything renderable, an
        armature something is skinned to, and anything a rebuilt rig drives or
        reads, by a constraint or a driver, POSE BONES included -- a rig builds onto a bone while the section names,
        and this deletes, the armature OBJECT around it). Which of them may go is
        ``ptk.RigMachinery.select``, the same rule that named them.

        A Maya name longer than Blender's 63-character object-name limit arrives
        truncated and matches nothing, so that apparatus stays -- the old
        behavior, not a loss (0 of 924 on the production module; the longest
        is 57).

        Returns:
            list: *imported* without the removed objects.
        """
        import bpy

        section = manifest.get(ptk.HandoffManifest.MACHINERY) if manifest else None
        if not isinstance(section, Mapping) or not section:
            return imported
        # Load-bearing, whatever the section calls it.
        protected = set(self._armature_users(bpy.data.objects))
        protected.update(self._driver_users()[0])
        for obj in bpy.data.objects:
            if obj.type in self.MACHINERY_NEVER:
                protected.add(obj.name)
            pose = getattr(obj, "pose", None)
            holders = [obj] + list(getattr(pose, "bones", ()) or ())
            for holder in holders:
                for con in getattr(holder, "constraints", ()) or ():
                    protected.add(obj.name)
                    target = getattr(con, "target", None)
                    if target is not None:
                        protected.add(target.name)
        subtrees = {}
        for obj in imported:
            try:
                subtrees[obj.name] = [obj.name] + [
                    child.name
                    for child in (getattr(obj, "children_recursive", ()) or ())
                ]
            except ReferenceError:
                continue
        doomed, refused = ptk.RigMachinery.select(
            section,
            subtrees,
            protected=protected,
            # A MAYA producer wrote these paths; the return leg's consumer, whose
            # producer is Blender, passes "/". Guessing matches nothing at all.
            separator="|",
        )
        # Every joint lands as a BONE of the armature its skin uses, so what the
        # section names is in there too: a Tube Rig's proxy and driver chains are
        # bones of the hose's armature that nothing deforms with.
        armatures = []
        for obj in imported:
            try:
                if obj.type == "ARMATURE" and obj.name not in doomed:
                    armatures.append(obj)
            except ReferenceError:
                continue
        bones = self._strip_machinery_bones(section, armatures)
        if bones:
            self.logger.info(
                f"Removed {len(bones)} bone(s) of the baked rig's apparatus from "
                f"{len(armatures)} armature(s) (by kind: {ptk.RigMachinery.tally(bones)})."
            )
        if not doomed:
            return imported
        removed, failed = 0, 0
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
            f"Removed {removed} object(s) of the baked rig's apparatus "
            f"(by kind: {ptk.RigMachinery.tally(doomed)}); their motion is "
            "already keyed on what renders."
        )
        if refused:
            self.logger.warning(
                f"Kept {len(refused)} object(s) the manifest called rig "
                "apparatus: something renderable, skinned or rig-driven sits "
                f"under them ({', '.join(refused[:4])})."
            )
        if failed:
            self.logger.warning(f"{failed} rig-apparatus object(s) refused removal.")
        live = []
        for obj in imported:
            try:
                if obj.name not in doomed:
                    live.append(obj)
            except ReferenceError:
                continue
        return live

    @staticmethod
    def _armature_users(objects: Sequence[Any]) -> Dict[str, List[Any]]:
        """``{armature name: [objects it deforms]}`` over *objects*.

        Whether an armature is load-bearing at all, for the machinery strip. The
        caller narrows what it passes; this filters nothing.
        """
        users: Dict[str, List[Any]] = {}
        for obj in objects:
            for mod in getattr(obj, "modifiers", None) or ():
                if getattr(mod, "type", "") != "ARMATURE":
                    continue
                name = getattr(getattr(mod, "object", None), "name", None)
                if name:
                    users.setdefault(name, []).append(obj)
        return users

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
            if not isinstance(source, bpy.types.Object):
                return
            objects.add(source.name)
            named = {bone} if bone else set()
            named.update(cls._POSE_BONE.findall(path or ""))
            if named:
                bones.setdefault(source.name, set()).update(named)

        for obj in bpy.data.objects:
            anim = getattr(obj, "animation_data", None)
            for fcurve in getattr(anim, "drivers", None) or ():
                note(obj, fcurve.data_path)
                for variable in fcurve.driver.variables:
                    for target in variable.targets:
                        note(
                            target.id,
                            getattr(target, "data_path", ""),
                            getattr(target, "bone_target", ""),
                        )
        return objects, bones

    @staticmethod
    def _strip_machinery_bones(
        section: Mapping[str, Any], armatures: Sequence[Any]
    ) -> Dict[str, str]:
        """Drop from each of *armatures* the bones *section* names: ``{bone: kind}``.

        The bones are the facts here, as the objects are for
        :meth:`strip`, and ``ptk.RigMachinery.select`` decides over
        them: a bone goes with every bone under it, and a subtree holding a bone
        that is load-bearing -- one a skin deforms with (a vertex group of a mesh
        this armature deforms), one carrying a rebuilt rig's constraint, one a
        constraint targets, or one a driver reads or drives -- is refused whole.
        """
        import bpy

        from blendertk.rig_utils._rig_utils import RigUtils

        removed: Dict[str, str] = {}
        driven = _ApparatusLanding._driver_users()[1]
        for armature in armatures:
            bones = getattr(armature.data, "bones", None)
            if not bones:
                continue
            protected = set(driven.get(armature.name, ()))
            for obj in bpy.data.objects:
                if obj.type == "MESH" and any(
                    m.type == "ARMATURE" and m.object == armature for m in obj.modifiers
                ):
                    protected.update(group.name for group in obj.vertex_groups)
                pose = getattr(obj, "pose", None)
                for holder in [obj] + list(getattr(pose, "bones", ()) or ()):
                    for con in getattr(holder, "constraints", ()) or ():
                        if obj == armature and holder is not obj:
                            protected.add(holder.name)
                        if getattr(con, "target", None) == armature:
                            protected.add(getattr(con, "subtarget", "") or "")
            subtrees = {
                bone.name: [bone.name] + [c.name for c in bone.children_recursive]
                for bone in bones
            }
            doomed, _refused = ptk.RigMachinery.select(
                section, subtrees, protected=protected, separator="|"
            )
            if not doomed:
                continue
            with RigUtils._active_mode(armature, "EDIT"):
                edit_bones = armature.data.edit_bones
                for name in doomed:
                    edit_bone = edit_bones.get(name)
                    if edit_bone is not None:
                        edit_bones.remove(edit_bone)
            removed.update(doomed)
        return removed
