# !/usr/bin/python
# coding=utf-8
"""Hierarchy Sync core engine — mirror of mayatk's ``env_utils.hierarchy_sync._hierarchy_sync``.

Diffs the current scene's object hierarchy against a reference object set (in practice, a
``.blend`` linked in as a library — Blender's closest analog of Maya's namespace-sandboxed
reference import; an ``.fbx`` or a Maya scene is first converted to a throwaway ``.blend`` by
:func:`stage_reference_blend` so the pipeline stays format-agnostic; see
``hierarchy_sync_session.HierarchySyncSession`` for how the library is staged/torn down),
then repairs drift: create stub Empties for missing nodes, quarantine extras, fix reparented /
fuzzy-renamed nodes.

Divergence from mayatk (by design, not a gap to fill in later):
    * No namespace stripping. Blender has no namespaces; a linked library's objects keep their
      source-file names untouched (that IS the "clean" name), so paths need no cleaning pass —
      unlike Maya's DAG, where two same-named nodes under different parents are common and only
      a namespace / full-path disambiguates them.
    * No default-camera filtering. Blender ships no fixed set of unremovable default cameras.
    * No locator-group atomic-move promotion. Maya's "GRP > LOC > children" rigging idiom (an
      object parented under a locator that must move as one unit) has no Blender counterpart.
    * No ``lockNode`` stub protection. Blender has no lock-from-delete primitive to mirror; stubs
      are tagged with a custom property + viewport Object Color only (informational, not
      enforced).
    * No anim-layer-aware curve transfer. Pull (``ObjectSwapper``, below) APPENDS matched objects
      fresh from the reference ``.blend``, and native Append copies each object's Action wholesale
      — there is no per-curve transfer step for anim layers to complicate.
"""

import logging
import os
import traceback
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

import pythontk as ptk

from blendertk.display_utils.color_id import ColorId
from blendertk.node_utils._node_utils import NodeUtils


# ---------------------------------------------------------------------------
# Path building — the Blender analog of mayatk's DAG full-path / clean-path split.
# ---------------------------------------------------------------------------


class HierarchyMapBuilder:
    """Builds hierarchy path maps for Blender objects (mirror of mayatk's ``HierarchyMapBuilder``).

    Unlike Maya (where a root-based ``listRelatives`` traversal and an arbitrary-node-list build
    are two different code paths), every Blender object already carries its own ``.parent``
    reference, so one method covers both: the path is derived directly from each object, with no
    traversal needed.
    """

    @staticmethod
    def build_path_map(objects) -> Dict[str, Any]:
        """Map every object in ``objects`` to its hierarchy path (see :func:`build_path`)."""
        return {HierarchySync.build_path(obj): obj for obj in objects}


class HierarchySync(ptk.LoggingMixin):
    """Core hierarchy analysis and repair manager (mirror of mayatk's ``HierarchySync``)."""

    #: Custom property flagging a stub Empty (informational discovery only — no enforcement).
    STUB_ATTR = "hierarchy_sync_stub"
    STUB_NOTE = (
        "Placeholder created by Hierarchy Sync. This empty object preserves the "
        "reference hierarchy structure."
    )
    #: What marks a stub.
    _STUB_MARKS = {STUB_ATTR: True, "notes": STUB_NOTE}
    #: Viewport Object Color for stub Empties (muted teal — matches mayatk's outliner color).
    STUB_COLOR = (0.42, 0.55, 0.62)

    def __init__(self, fuzzy_matching: bool = True, dry_run: bool = True):
        super().__init__()
        self.dry_run = dry_run
        self.fuzzy_matching = fuzzy_matching

        self.current_scene_path_map: Dict[str, Any] = {}
        self.reference_scene_path_map: Dict[str, Any] = {}
        self.differences: Dict[str, Any] = {}
        self.missing_objects: List[str] = []
        self.extra_objects: List[str] = []

    # ------------------------------------------------------------------ #
    # Diff
    # ------------------------------------------------------------------ #

    def analyze_hierarchies(
        self,
        current_objects,
        reference_objects,
        filter_meshes: bool = True,
        filter_cameras: bool = False,
        filter_lights: bool = False,
    ) -> Dict[str, Any]:
        """Analyze differences between the current scene and a reference object set.

        Args:
            current_objects: Objects making up the "current" side (usually every object in the
                scene, or a selected subtree).
            reference_objects: Objects making up the reference side — in practice, every object
                belonging to a linked library.
        """
        try:
            self.current_scene_path_map = HierarchyMapBuilder.build_path_map(
                current_objects
            )
            self.logger.progress(
                f"Built current scene path map: {len(self.current_scene_path_map)} paths"
            )

            self.reference_scene_path_map = HierarchyMapBuilder.build_path_map(
                reference_objects
            )
            self.logger.progress(
                f"Built reference path map: {len(self.reference_scene_path_map)} paths"
            )

            exclude_types: List[str] = []
            if filter_meshes:
                exclude_types.append("MESH")
            if filter_cameras:
                exclude_types.append("CAMERA")
            if filter_lights:
                exclude_types.append("LIGHT")

            if exclude_types:
                for attr in ("current_scene_path_map", "reference_scene_path_map"):
                    pmap = getattr(self, attr)
                    filtered = {
                        path: obj
                        for path, obj in pmap.items()
                        if HierarchySync.should_keep_node_by_type(
                            obj, exclude_types, exclude=True
                        )
                    }
                    setattr(self, attr, filtered)

            current_paths = set(self.current_scene_path_map)
            reference_paths = set(self.reference_scene_path_map)

            self.missing_objects = sorted(reference_paths - current_paths)
            self.extra_objects = sorted(current_paths - reference_paths)

            self.log_table(
                data=[
                    ["Current paths", str(len(current_paths))],
                    ["Reference paths", str(len(reference_paths))],
                    ["Missing", str(len(self.missing_objects))],
                    ["Extra", str(len(self.extra_objects))],
                ],
                headers=["Metric", "Count"],
                title="PATH COMPARISON",
            )

            # What moved or was renamed pairs off (mayatk also vetoes a move by
            # shape type); what is left is truly missing or truly extra.
            self.differences = ptk.HierarchyAnalyzer.pair_differences(
                self.missing_objects, self.extra_objects, fuzzy=self.fuzzy_matching
            )
            self.missing_objects = self.differences["missing"]
            self.extra_objects = self.differences["extra"]

            self.log_table(
                data=[
                    ["Truly missing", str(len(self.missing_objects))],
                    ["Truly extra", str(len(self.extra_objects))],
                    ["Reparented", str(self.differences["total_reparented"])],
                    ["Fuzzy renamed", str(self.differences["total_fuzzy"])],
                ],
                headers=["Category", "Count"],
                title="DIFF CATEGORIES",
            )

            return self.differences

        except Exception as e:
            self.logger.error(f"Failed to analyze hierarchies: {e}")
            return {}

    # ------------------------------------------------------------------ #
    # Repair (operate on results from analyze_hierarchies)
    # ------------------------------------------------------------------ #

    def _resolve_node(self, path: str, source: str = "current"):
        """Resolve a diff path to a live object, or ``None`` if not found / no longer valid."""
        path_map = (
            self.current_scene_path_map
            if source == "current"
            else self.reference_scene_path_map
        )
        obj = path_map.get(path)
        if obj is None:
            return None
        try:
            obj.name  # touch to detect a removed/invalidated reference
        except ReferenceError:
            return None
        return obj

    @staticmethod
    def _ensure_parent_chain(path: str):
        """Create any missing intermediate Empty objects for *path* and return the immediate
        parent object (or ``None`` for root-level items).

        *path* is a pipe-separated hierarchy path, e.g. ``"Grp_A|Grp_B|Leaf"``. Looks up each
        component as a direct child of the current parent (so duplicate leaf names at different
        hierarchy levels resolve correctly, mirroring mayatk's parent-relative lookup).
        """
        import bpy

        parts = path.split("|")
        if len(parts) <= 1:
            return None  # root-level, no parent needed

        current_parent = None
        for name in parts[:-1]:
            if current_parent is not None:
                existing = next(
                    (
                        c
                        for c in current_parent.children
                        if c.name == name and c.library is None
                    ),
                    None,
                )
            else:
                # library is None: only match LOCAL objects — bpy.context.scene.objects also
                # includes the linked reference library's own objects (its collection is nested
                # inside the scene), which must never be treated as "already existing" current
                # content.
                existing = next(
                    (
                        o
                        for o in bpy.context.scene.objects
                        if o.name == name and o.parent is None and o.library is None
                    ),
                    None,
                )
            if existing is not None:
                current_parent = existing
            else:
                new_grp = bpy.data.objects.new(name, None)
                bpy.context.scene.collection.objects.link(new_grp)
                if current_parent is not None:
                    new_grp.parent = current_parent
                HierarchySync._finalize_stub_node(new_grp)
                current_parent = new_grp
        return current_parent

    def create_stubs(self, paths: Optional[List[str]] = None) -> List[str]:
        """Create empty placeholder Empties for missing hierarchy paths.

        Makes the current scene's skeleton match the reference without importing actual
        geometry. Each stub is an Empty object parented at the correct position in the hierarchy.

        Returns:
            List of created object names.
        """
        targets = paths if paths is not None else self.differences.get("missing", [])
        if not targets:
            self.logger.notice("No missing items to stub.")
            return []

        created: List[str] = []
        for path in targets:
            leaf = path.rsplit("|", 1)[-1]

            if self.dry_run:
                self.logger.info(f"[DRY-RUN] Would create stub: {path}")
                created.append(leaf)
                continue

            import bpy

            try:
                parent = self._ensure_parent_chain(path)
                pool = (
                    [c for c in parent.children if c.library is None]
                    if parent is not None
                    else [
                        o
                        for o in bpy.context.scene.objects
                        if o.parent is None and o.library is None
                    ]
                )
                if any(c.name == leaf for c in pool):
                    self.logger.debug(f"Stub skipped (already exists): {path}")
                    continue

                stub = bpy.data.objects.new(leaf, None)
                bpy.context.scene.collection.objects.link(stub)
                if parent is not None:
                    stub.parent = parent
                self._finalize_stub_node(stub)
                created.append(stub.name)
                self.logger.debug(f"Created stub: {HierarchySync.build_path(stub)}")
            except Exception as e:
                self.logger.warning(f"Failed to create stub for {path}: {e}")

        self.logger.result(f"Created {len(created)} stub object(s).")
        return created

    @staticmethod
    def _finalize_stub_node(obj) -> None:
        """Tag and color a newly created stub Empty.

        Informational only — unlike mayatk's ``lockNode``, Blender has no lock-from-delete
        primitive to enforce protection.
        """
        try:
            obj[HierarchySync.STUB_ATTR] = True
            obj["notes"] = HierarchySync.STUB_NOTE
            ColorId.set_object_color(obj, HierarchySync.STUB_COLOR)
        except Exception:
            pass

    @staticmethod
    def _has_animation_data(obj, check_descendants: bool = False) -> bool:
        """Return True if *obj* has an assigned action, drivers, or constraints.

        Mirror of mayatk's ``_has_animation_data`` — Blender's animation/constraint model
        differs from Maya's (no anim layers, no expression nodes), so this checks the concepts
        that actually exist: ``animation_data.action``, drivers, and constraints.
        """

        def _check(o) -> bool:
            ad = getattr(o, "animation_data", None)
            if ad is not None and (ad.action or ad.drivers):
                return True
            return bool(getattr(o, "constraints", None))

        if _check(obj):
            return True
        if check_descendants:
            return any(_check(d) for d in getattr(obj, "children_recursive", []))
        return False

    @staticmethod
    def _has_animated_ancestor(obj) -> bool:
        """Return True if any ancestor of *obj* carries animation data.

        Mirror of mayatk's ``_has_animated_ancestor`` (used by ``quarantine_extras``): an extra
        parented under an animated object is likely intentionally attached — reparenting it out
        detaches it from that motion (``keep_transform`` only pins the *current* frame).
        """
        parent = getattr(obj, "parent", None)
        while parent is not None:
            if HierarchySync._has_animation_data(parent):
                return True
            parent = parent.parent
        return False

    #: Object-transform channels authored in LOCAL (parent-relative) space — animation on any of
    #: these evaluates differently once the object's parent changes.
    _TRANSFORM_DATA_PATHS = frozenset(
        {
            "location",
            "rotation_euler",
            "rotation_quaternion",
            "rotation_axis_angle",
            "scale",
            "delta_location",
            "delta_rotation_euler",
            "delta_rotation_quaternion",
            "delta_scale",
        }
    )

    @staticmethod
    def _reparent_would_shift_animation(obj) -> bool:
        """True when re-parenting *obj* changes how its animation evaluates.

        Mirror of mayatk's guard. Keyframed or driven transform channels (location / rotation /
        scale, incl. their delta_* variants and NLA-stripped actions) are authored in the
        object's LOCAL space, so under a different parent the same values produce different
        world-space motion — ``keep_transform`` only preserves the current frame. Constraints
        are excluded: like Maya, they target other objects in world space and are unaffected by
        the constrained object's own parent.
        """
        ad = getattr(obj, "animation_data", None)
        if ad is None:
            return False

        from blendertk.anim_utils._anim_utils import AnimUtils

        paths = HierarchySync._TRANSFORM_DATA_PATHS

        def _hits(fcurves) -> bool:
            return any(getattr(fc, "data_path", None) in paths for fc in fcurves)

        if _hits(
            AnimUtils.get_fcurves([obj])
        ):  # keyframed transform channels (active action)
            return True
        if getattr(ad, "drivers", None) and _hits(
            ad.drivers
        ):  # driven transforms (flat list)
            return True
        for track in getattr(ad, "nla_tracks", []):  # NLA-stacked actions
            for strip in track.strips:
                if strip.action and _hits(
                    AnimUtils._slot_fcurves(strip.action, strip.action_slot)
                ):
                    return True
        return False

    def _animation_skip(self, node) -> bool:
        """True if quarantining *node* would detach or shift animated motion.

        Mirror of mayatk's quarantine ``_animation_skip``: skip when the node itself (or a
        descendant) is animated, OR when it hangs under an animated ancestor it would be
        detached from. ``None`` (a node that no longer resolves) never skips.
        """
        return bool(
            node
            and (
                self._has_animation_data(node, check_descendants=True)
                or self._has_animated_ancestor(node)
            )
        )

    def quarantine_extras(
        self,
        group: str = "_QUARANTINE",
        paths: Optional[List[str]] = None,
        skip_animated: bool = True,
    ) -> List[str]:
        """Move extra (scene-only) items to a root-level quarantine Empty.

        Items that exist in the current scene but not in the reference are reparented under
        *group* so they no longer pollute the matched hierarchy. Ancestor deduplication is
        applied: if ``Grp`` and ``Grp|Child`` are both extra, only ``Grp`` is moved.

        Auto-detection: when ``group`` is the default ``"_QUARANTINE"`` and all extras share a
        single root-level ancestor that is itself extra (with 2+ direct extra children), that
        existing object is reused instead of creating a new one.
        """
        targets = paths if paths is not None else self.differences.get("extra", [])
        if not targets:
            self.logger.notice("No extra items to quarantine.")
            return []

        targets_set = set(targets)
        roots_only: List[str] = []
        for p in sorted(targets, key=lambda x: x.count("|")):
            parts = p.split("|")
            if not any(
                "|".join(parts[: i + 1]) in targets_set for i in range(len(parts) - 1)
            ):
                roots_only.append(p)

        if group == "_QUARANTINE" and roots_only:
            root_names = {p.split("|")[0] for p in roots_only}
            if len(root_names) == 1:
                natural_root = next(iter(root_names))
                direct_extra_children = sum(
                    1
                    for p in targets_set
                    if p.startswith(natural_root + "|")
                    and "|" not in p[len(natural_root) + 1 :]
                )
                if natural_root in targets_set and direct_extra_children >= 2:
                    group = natural_root
                    self.logger.info(
                        f"Using existing root object '{group}' as quarantine "
                        f"(all extras are already under it)."
                    )

        already_root: List[str] = []
        needs_move: List[str] = []
        for p in roots_only:
            top = p.split("|")[0]
            if "|" not in p:
                (already_root if p == group else needs_move).append(p)
            elif top == group:
                already_root.append(p)
            else:
                needs_move.append(p)

        if already_root:
            self.logger.info(
                f"{len(already_root)} extra(s) already under '{group}' — skipped."
            )

        moved: List[str] = []

        if not needs_move:
            self.logger.notice(
                f"All {len(already_root)} extra(s) are already contained under '{group}'. "
                f"Nothing to move."
            )
            return [p.rsplit("|", 1)[-1] for p in already_root]

        if self.dry_run:
            # Collected, not logged per node, mirroring the Maya twin: every
            # log record is its own paragraph in the output panel, so a dry
            # run over a large tree rendered as one blank-line-separated
            # section per item. The ``result`` line stays its own record.
            plan = []
            for p in needs_move:
                node = self._resolve_node(p, source="current")
                if skip_animated and self._animation_skip(node):
                    plan.append(f"skip (animated): {p}")
                    continue
                plan.append(f"quarantine     : {p}")
                moved.append(p.rsplit("|", 1)[-1])
            if plan and self.logger.isEnabledFor(logging.INFO):
                self.logger.log_group(f"[DRY-RUN] Plan ({len(plan)})", plan)
            self.logger.result(f"[DRY-RUN] Would quarantine {len(moved)} item(s).")
            return moved

        import bpy

        quarantine_obj = (
            None  # created lazily below, only once something actually needs it —
        )
        # never leave a stray, empty "_QUARANTINE" object behind when every item is skipped.

        skipped_animated: List[str] = []
        for path in needs_move:
            node = self._resolve_node(path, source="current")
            if node is None:
                self.logger.debug(f"Quarantine skipped (node not found): {path}")
                continue
            if skip_animated and self._animation_skip(node):
                skipped_animated.append(path)
                continue
            try:
                if quarantine_obj is None:
                    # library is None: never adopt a same-named object from the linked reference
                    # library as the quarantine container (see create_stubs' matching guard).
                    quarantine_obj = next(
                        (
                            o
                            for o in bpy.data.objects
                            if o.name == group and o.library is None
                        ),
                        None,
                    )
                    if quarantine_obj is None:
                        quarantine_obj = bpy.data.objects.new(group, None)
                        bpy.context.scene.collection.objects.link(quarantine_obj)
                NodeUtils.set_parent([node], quarantine_obj, keep_transform=True)
                moved.append(node.name)
                self.logger.debug(f"Quarantined: {HierarchySync.build_path(node)}")
            except Exception as e:
                self.logger.warning(f"Failed to quarantine {path}: {e}")

        if skipped_animated:
            for path in skipped_animated:
                self.logger.debug(f"Skipped (animated): {path}")
            self.logger.info(
                f"{len(skipped_animated)} extra(s) skipped (has animation data)."
            )

        self.logger.result(f"Quarantined {len(moved)} item(s) under '{group}'.")
        return moved

    def fix_fuzzy_renames(
        self,
        items: Optional[List[Dict[str, str]]] = None,
        skip_animated: bool = True,
    ) -> List[str]:
        """Rename nodes identified as fuzzy matches to their reference names.

        Each item is a dict with ``current_name`` (current path) and ``target_name`` (reference
        path), as produced by :meth:`analyze_hierarchies`. ``skip_animated`` is kept for the mirror
        and guards nothing: a Maya expression embeds the node's name as text, so a rename breaks
        it, while a Blender driver references its object by ID pointer.
        """
        targets = (
            items if items is not None else self.differences.get("fuzzy_matches", [])
        )
        if not targets:
            self.logger.notice("No fuzzy renames to fix.")
            return []

        renamed: List[str] = []
        for entry in targets:
            current_path = entry.get("current_name", "")
            reference_path = entry.get("target_name", "")
            if not current_path or not reference_path:
                continue

            cur_leaf = current_path.rsplit("|", 1)[-1]
            ref_leaf = reference_path.rsplit("|", 1)[-1]
            if cur_leaf == ref_leaf:
                continue

            if self.dry_run:
                self.logger.info(f"[DRY-RUN] Would rename: '{cur_leaf}' → '{ref_leaf}'")
                renamed.append(cur_leaf)
                continue

            node = self._resolve_node(current_path, source="current")
            if node is None:
                self.logger.debug(f"Rename skipped (node not found): {current_path}")
                continue

            try:
                old_name = node.name
                # Blender auto-suffixes ".001" on a name collision — no manual counter needed,
                # unlike mayatk's manual _1/_2 conflict resolution.
                node.name = ref_leaf
                renamed.append(node.name)
                self.logger.debug(f"Renamed: '{old_name}' → '{node.name}'")
            except Exception as e:
                self.logger.warning(f"Failed to rename {cur_leaf}: {e}")

        self.logger.result(f"Renamed {len(renamed)} fuzzy-matched item(s).")
        return renamed

    def fix_reparented(
        self,
        items: Optional[List[Dict[str, str]]] = None,
        skip_animated: bool = True,
    ) -> List[str]:
        """Move reparented nodes to match their reference hierarchy position.

        Each item is a dict with ``current_path`` and ``reference_path`` keys, as produced by
        :meth:`analyze_hierarchies`.

        Args:
            items: List of reparented-item dicts. Defaults to ``self.differences["reparented"]``.
            skip_animated: When True (default), nodes whose animation would evaluate differently
                under a new parent (keyframed or driven local transform channels — see
                :meth:`_reparent_would_shift_animation`) are left in place and reported. Nodes
                animated only by constraints still move; like Maya, constrained world behavior is
                unaffected by the object's parent.
        """
        targets = items if items is not None else self.differences.get("reparented", [])
        if not targets:
            self.logger.notice("No reparented items to fix.")
            return []

        fixed: List[str] = []
        skipped_animated: List[str] = []
        for entry in targets:
            current_path = entry.get("current_path", "")
            reference_path = entry.get("reference_path", "")
            if not current_path or not reference_path:
                continue

            node = self._resolve_node(current_path, source="current")

            if skip_animated and node and self._reparent_would_shift_animation(node):
                skipped_animated.append(current_path)
                continue

            if self.dry_run:
                self.logger.info(
                    f"[DRY-RUN] Would reparent: {current_path} -> {reference_path}"
                )
                fixed.append(current_path.rsplit("|", 1)[-1])
                continue

            if node is None:
                self.logger.debug(f"Reparent skipped (node not found): {current_path}")
                continue

            try:
                old_parent = node.parent
                target_parent = self._ensure_parent_chain(reference_path)
                NodeUtils.set_parent([node], target_parent, keep_transform=True)
                fixed.append(node.name)
                self.logger.debug(
                    f"Reparented: {node.name} -> {HierarchySync.build_path(node)}"
                )
            except Exception as e:
                self.logger.warning(f"Failed to reparent {current_path}: {e}")
                continue

            # Clean up the now-empty source parent (avoids leftover shells). Isolated from the
            # reparent itself so a cleanup failure isn't mislogged as a failed reparent.
            try:
                self._cleanup_empty_source_parent(old_parent)
            except Exception as cleanup_err:
                self.logger.debug(
                    f"Empty-parent cleanup skipped for {current_path}: {cleanup_err}"
                )

        if skipped_animated:
            for path in skipped_animated:
                self.logger.debug(f"Reparent skipped (animated): {path}")
            self.logger.info(
                f"{len(skipped_animated)} reparent(s) skipped — moving these animated nodes "
                f"would change their motion. Disable 'Skip Animated' to move them anyway."
            )

        self.logger.result(f"Fixed {len(fixed)} reparented item(s).")
        return fixed

    def _cleanup_empty_source_parent(self, old_parent) -> None:
        """Delete *old_parent* if it is an empty, unanimated leftover stub shell.

        Only ever removes an auto-created stub/quarantine Empty, never user content: that's
        exactly the shape ``create_stubs`` / ``quarantine_extras`` produce (a childless,
        data-less local Empty). Preserved when it still has children, carries animation, exists
        in the reference hierarchy (deleting it would re-introduce a "missing" diff), or is a
        linked reference object.
        """
        if (
            old_parent is None
            or old_parent.library is not None
            or old_parent.type != "EMPTY"
            or old_parent.children
            or self._has_animation_data(old_parent)
        ):
            return
        if HierarchySync.build_path(old_parent) in self.reference_scene_path_map:
            self.logger.debug(
                f"Preserved empty parent '{old_parent.name}' (exists in reference)"
            )
            return

        import bpy

        old_name = old_parent.name
        bpy.data.objects.remove(old_parent, do_unlink=True)
        self.logger.debug(f"Deleted empty source parent: {old_name}")

    @classmethod
    def get_supported_formats(cls) -> List[str]:
        """Extensions (``.blend``, ``.fbx``, ``.ma``, ``.mb``) a reference may have.

        The one place the panel asks before offering a file: the reference
        browser builds its dialog filter from this list, and
        :meth:`stage_reference_blend` gates on it, so a format staged here shows
        up there without a second, drifting copy.
        """
        from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport

        return [".blend", ".fbx", *MayaSceneImport.SCENE_EXTENSIONS]

    @staticmethod
    def stage_reference_blend(reference_path: str, logger=None):
        """Return a ``.blend`` path to link as the reference, converting other scene formats.

        A ``.blend`` reference is staged directly. Any other supported format is converted to a
        throwaway temp ``.blend`` **in a fresh headless Blender** (an ``.fbx``: :meth:`_stage_fbx`;
        a Maya scene: ``MayaSceneImport.convert_file``, as the Reference Manager converts one)
        so the whole linked-library Diff/Pull pipeline stays format-agnostic (an FBX reference becomes
        indistinguishable from a ``.blend`` one). Object names are global to a ``.blend``, so importing the FBX into the
        user's live scene would suffix every colliding object ``.001`` (the normal case for a Hierarchy
        Sync reference, which shares names with the current scene) and bake that suffix into the staged
        file — breaking the diff. Converting in a brand-new empty Blender guarantees clean names and
        never mutates the user's scene.

        Args:
            reference_path: the reference, of one of :meth:`get_supported_formats`.
            logger: optional ``ptk`` logger for progress/error reporting.

        Returns:
            ``(blend_path, temp_blend_or_None)`` — the temp file (if any) is the caller's to delete on
            teardown. ``(None, None)`` on failure or an unsupported format.
        """

        def _log(level, msg):
            if logger is not None:
                getattr(logger, level)(msg)

        ext = os.path.splitext(reference_path)[1].lower()
        if ext == ".blend":
            return reference_path, None
        if ext not in HierarchySync.get_supported_formats():
            _log(
                "error",
                f"Unsupported reference format '{ext}'. Use a "
                + " or ".join(HierarchySync.get_supported_formats())
                + " file.",
            )
            return None, None

        import bpy
        from blendertk.env_utils.blender_scene_files import BlenderSceneFiles
        from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport

        _log(
            "progress",
            f"Converting reference {ext} for staging: {os.path.basename(reference_path)}",
        )

        # Detached: the staged .blend is linked/read after this returns, so the
        # success path cannot delete it -- and nothing else did, so every staged
        # reference leaked. Allocation now sweeps stale ones by age; ``_fail``
        # still removes it immediately on the error paths.
        import pythontk as ptk

        temp_blend = ptk.TempArtifacts("hier_ref").path(extension=".blend")

        def _fail(msg):
            _log("error", msg)
            try:
                os.remove(temp_blend)
            except OSError:
                pass
            return None, None

        if ext in MayaSceneImport.SCENE_EXTENSIONS:
            try:
                MayaSceneImport().convert_file(reference_path, temp_blend)
            except Exception as e:  # noqa: BLE001 — as below: reported, never raised
                return _fail(f"Could not convert {os.path.basename(reference_path)}: {e}")
            return temp_blend, temp_blend

        outcome = ptk.PythonConsole.run_in(
            BlenderSceneFiles.operation_host(bpy.app.binary_path, timeout=300),
            f"from {__name__} import HierarchySync\n"
            f"HierarchySync._stage_fbx({os.path.abspath(reference_path)!r}, {temp_blend!r})",
            host="blender",
        )
        error, left_out = outcome.result["value"] if outcome.ok else (outcome.error, [])
        for message in left_out:
            _log("warning", message)
        if error or not (os.path.isfile(temp_blend) and os.path.getsize(temp_blend)):
            return _fail(f"Reference FBX staging failed: {error or 'no .blend was written'}")
        return temp_blend, temp_blend

    @staticmethod
    def _stage_fbx(fbx_path: str, blend_path: str) -> Tuple[Optional[str], List[str]]:
        """In a fresh Blender (:meth:`stage_reference_blend`): *fbx_path* as the .blend *blend_path*.

        The import is :meth:`FbxUtils.import_fbx`, so a file whose animation is split across takes (a
        per-shot export) stages all of it: a Pull appends the staged object with its action.
        ``stash=False``, the .blend being a throwaway: nothing is parked in Key Stash.

        Returns:
            Why it failed (``None``: it did not), and what the import left out, as its warnings say it.
        """
        import bpy

        from blendertk.env_utils.fbx_utils import FbxUtils

        left_out: List[str] = []

        class _Told(logging.Handler):
            def emit(self, record):
                left_out.append(record.getMessage())

        told = logging.getLogger("blendertk.hierarchy_sync.stage_fbx")
        told.propagate = False
        told.addHandler(_Told(logging.WARNING))

        bpy.ops.wm.read_factory_settings(use_empty=True)
        try:
            FbxUtils.import_fbx(fbx_path, stash=False, logger=told)
        except Exception as e:  # noqa: BLE001 -- any importer failure is the caller's to report
            return f"the import failed: {e}", left_out
        if not bpy.data.objects:
            return "no objects imported", left_out
        bpy.ops.wm.save_as_mainfile(filepath=blend_path)
        return None, left_out

    @staticmethod
    def build_path(obj) -> str:
        """Pipe-joined hierarchy path from the root down to ``obj`` (e.g. ``"GRP|Child|Leaf"``).

        Built from live ``.name`` values — Blender enforces globally-unique local names and a linked
        library's objects keep their untouched source-file names, so (unlike Maya, where a namespace
        prefix must be stripped for comparison) the path IS already the clean comparison key.
        """
        parts = [obj.name]
        parent = obj.parent
        while parent is not None:
            parts.append(parent.name)
            parent = parent.parent
        return "|".join(reversed(parts))

    @staticmethod
    def delete_objects(objects) -> List[str]:
        """Delete *objects* AND all their descendants from the blend data; return the deleted names.

        Maya parity: ``cmds.delete`` removes the whole subtree, but a bare
        ``bpy.data.objects.remove()`` re-roots the children instead — they stay in the scene and
        their world transform shifts once the parent's transform vanishes. Descendants are expanded
        up front (dedup by pointer, so an overlapping selection never double-deletes).
        """
        import bpy

        doomed = {}
        for obj in objects:
            for cand in (obj, *obj.children_recursive):
                doomed[cand.as_pointer()] = cand
        names = [o.name for o in doomed.values()]
        for o in doomed.values():
            bpy.data.objects.remove(o, do_unlink=True)
        return names

    @staticmethod
    def should_keep_node_by_type(
        obj, node_types: List[str], exclude: bool = True
    ) -> bool:
        """Filter by Blender object type — mirror of mayatk's shape-type filter."""
        matched = obj.type in node_types
        return not matched if exclude else matched


class _Pull(NamedTuple):
    """One pull of a reference object, and what a merge does for it to the scene."""

    path: str
    #: The reference's name of all that is pulled, by its path there.
    parts: Dict[str, str]
    #: The scene's objects replaced, each with the path of what replaces it.
    replaced: List[Tuple[Any, str]]
    #: Those under them that stay, each with the path of its new parent.
    kept: List[Tuple[Any, str]]


class ObjectSwapper(ptk.LoggingMixin):
    """Pull matched reference objects into the current scene (mirror of mayatk's ``ObjectSwapper``).

    Where mayatk imports the reference into a temporary namespace and strips it, this APPENDS the
    matched objects fresh from the source ``.blend`` (``bpy.data.libraries.load(link=False)``).
    Blender's native Append yields a fully-local copy of each object plus its mesh data,
    materials, and animation Action in one call, so none of mayatk's namespace-strip or
    anim-curve-transfer machinery is needed. All targets come in one call, so that they keep
    each other: a skin its armature, a constraint its target. Each is grafted onto its reference
    hierarchy position — the parent pulled with it, an existing stub or a freshly-rebuilt parent
    chain — preserving the reference world transform; the ancestor dupes Append drags in as
    dependencies are removed.

    Modes (mirror mayatk):
        * ``pull_mode="Add to Scene"`` — keep Blender's auto ``.001`` suffix on a name collision.
        * ``pull_mode="Merge Hierarchies"`` — replace any existing local object at the target
          path (typically a stub) so the pulled object takes its exact name and slot, in every
          use of it. What hangs under that one and the reference has not stays, in its place in
          the world, and the new one is given the custom properties it has not; one that is
          animated, has something animated under it, or a modifier the new one has not, is
          preserved.
        * ``pull_children`` — append the target's whole subtree, not just the single object.
    """

    def __init__(
        self,
        fuzzy_matching: bool = True,
        dry_run: bool = True,
        pull_mode: str = "Add to Scene",
        pull_children: bool = False,
    ):
        super().__init__()
        self.dry_run = dry_run
        self.fuzzy_matching = fuzzy_matching
        self.pull_mode = pull_mode
        self.pull_children = pull_children
        #: The path in the reference of each object the last pull placed (dry: would).
        self.pulled: List[str] = []
        #: Why each other one was left out, by its path there.
        self.left: Dict[str, str] = {}

    def pull_objects_from_reference(
        self, target_paths: List[str], source_file, reference_path_map: Dict[str, Any]
    ) -> bool:
        """Append the reference objects at *target_paths* into the current scene.

        Args:
            target_paths: reference hierarchy paths (``build_path`` keys) to pull.
            source_file: path to the reference ``.blend`` to append from.
            reference_path_map: ``{build_path: linked reference object}`` — resolves each path to
                its linked object (for its source name, subtree, and world matrix).

        Returns:
            True if at least one object was pulled (or, in dry-run, would be): :attr:`pulled`,
            :attr:`left`.
        """
        source_file = Path(source_file)
        self.pulled, self.left = [], {}
        if not target_paths:
            self.logger.error("No target objects specified for pull.")
            return False
        if not source_file.exists():
            self.logger.error(f"Source file not found: {source_file}")
            self.left = dict.fromkeys(target_paths, "the source file is not there")
            return False

        targets = []
        for path in target_paths:
            ref_obj = reference_path_map.get(path)
            try:
                if ref_obj is not None and ref_obj.name:  # raises for one that is gone
                    targets.append((path, ref_obj))
                    continue
            except ReferenceError:
                pass
            self.left[path] = "not in the reference"

        # Parents first: a child goes under the one pulled with it.
        targets.sort(key=lambda target: target[0].count("|"))
        # With pull_children, a target under another one goes with that.
        riders: Dict[str, str] = {}
        if self.pull_children:
            roots: List[Tuple[str, Any]] = []
            for path, ref_obj in targets:
                above = next((r for r, _ in roots if path.startswith(r + "|")), None)
                if above is None:
                    roots.append((path, ref_obj))
                else:
                    riders[path] = above
            targets = roots
        pulls = [self._planned(path, ref_obj) for path, ref_obj in targets]
        targets = [pull for pull in pulls if pull is not None]

        if self.dry_run:
            self.pulled = [pull.path for pull in targets]
        elif targets:
            self.pulled = self._append(targets, source_file)
        self.left.update(
            (path, self.left[above]) for path, above in riders.items() if above in self.left
        )
        return bool(self.pulled)

    def _planned(self, path: str, ref_obj) -> Optional[_Pull]:
        """The pull of *ref_obj*, whose path is *path*; ``None``, and why in :attr:`left`, when a
        merge must preserve the scene's object there. Nothing is changed."""
        source = {path: ref_obj}
        if self.pull_children:
            source.update((HierarchySync.build_path(d), d) for d in ref_obj.children_recursive)
        parts = {place: obj.name for place, obj in source.items()}
        pull = _Pull(path, parts, [], [])
        merge = self.pull_mode == "Merge Hierarchies"
        existing = self._find_local_at_path(path) if merge else None
        if existing is None:
            return pull
        # Mirror mayatk's conservatism: nothing says what the replacement should do with keys.
        if HierarchySync._has_animation_data(existing, check_descendants=True):
            self.left[path] = (
                "the scene's own stays as it is (it, or something under it, is animated: "
                "clear or move it first, or use Add to Scene)"
            )
            return None
        pull.replaced.append((existing, path))
        for parent, place in pull.replaced:  # it grows
            for child in parent.children:
                below = f"{place}|{child.name}"
                if below in parts:
                    pull.replaced.append((child, below))
                else:
                    pull.kept.append((child, place))
        for old, place in pull.replaced:
            own = Counter(m.type for m in old.modifiers)
            own.subtract(m.type for m in source[place].modifiers)
            lost = [m.name for m in old.modifiers if own[m.type] > 0]
            if lost:
                self.left[path] = (
                    f"the scene's own stays as it is (the reference has no such modifier as "
                    f"{', '.join(lost)} on '{old.name}')"
                )
                return None
        under: Dict[str, List[str]] = {}
        for child, place in pull.kept:
            under.setdefault(place, []).append(child.name)
        dry = "[DRY-RUN] Would keep" if self.dry_run else "Kept"
        for place, names in under.items():
            self.logger.info(f"{dry} under '{place}': {', '.join(names)}")
        return pull

    def _append(self, pulls: List[_Pull], source_file: Path) -> List[str]:
        """Append the objects of *pulls*, parents first, and put each in its place: the paths of
        those that were."""
        import bpy

        want = dict.fromkeys(name for pull in pulls for name in pull.parts.values())
        before = set(bpy.data.objects)
        with bpy.data.libraries.load(str(source_file), link=False) as (
            data_from,
            data_to,
        ):
            there = set(data_from.objects)
            want = [name for name in want if name in there]
            data_to.objects = list(want)
        loaded = {name: o for name, o in zip(want, data_to.objects) if o is not None}
        wanted = set(loaded.values())
        # Append drags in the targets' ancestors as dependencies, and what else they use.
        extras = [o for o in bpy.data.objects if o not in before and o not in wanted]

        scene_coll = bpy.context.scene.collection
        for o in wanted:
            if not o.users_collection:
                scene_coll.objects.link(o)

        # Read here, its ancestors still over it: the reference's own object is in no view
        # layer, so Blender never works out where it stands.
        bpy.context.view_layer.update()
        roots = [
            o
            for o in (loaded.get(pull.parts[pull.path]) for pull in pulls)
            if o is not None and o.parent not in wanted
        ]
        worlds = {o: o.matrix_world.copy() for o in roots}
        # Detach from the append-dragged ancestors (world preserved), then delete the dupes so
        # they don't collide with the rebuilt parent chain.
        NodeUtils.set_parent(roots, None, keep_transform=True)
        for extra in extras:
            try:
                bpy.data.objects.remove(extra, do_unlink=True)
            except Exception:
                pass

        pulled: Dict[str, Any] = {}
        for pull in pulls:
            new = loaded.get(pull.parts[pull.path])
            if new is None:
                self.left[pull.path] = "Blender appended nothing for it"
                continue
            try:
                if new in worlds:
                    self._graft(new, self._place_now(pull.path, pulled), worlds[new])
                self._replace(pull, loaded)
            except Exception as e:
                self.left[pull.path] = str(e)
                self.logger.debug(f"Full traceback: {traceback.format_exc()}")
                continue
            pulled[pull.path] = new
            self.logger.debug(f"Pulled '{pull.path}' -> {HierarchySync.build_path(new)}")
        return list(pulled)

    @staticmethod
    def _place_now(path: str, pulled: Dict[str, Any]) -> str:
        """*path* with the part of it that was pulled by its path in the scene, where the
        name may be another."""
        above = path
        while "|" in above:
            above = above.rsplit("|", 1)[0]
            if above in pulled:
                return HierarchySync.build_path(pulled[above]) + path[len(above) :]
        return path

    @staticmethod
    def _graft(new, path: str, world) -> None:
        """Put *new* at *path* in the scene, standing at *world*."""
        parent = HierarchySync._ensure_parent_chain(path)
        new.matrix_world = world
        NodeUtils.set_parent([new], parent, keep_transform=True)

    @staticmethod
    def _replace(pull: _Pull, loaded: Dict[str, Any]) -> None:
        """Have the objects of *pull* be used for those they replace, which go; what is kept
        of the scene goes under them, where it stands, and they are given the custom
        properties of the old ones, none of a stub's."""
        import bpy

        from blendertk.node_utils.properties import Properties

        for child, place in pull.kept:
            NodeUtils.set_parent([child], loaded[pull.parts[place]], keep_transform=True)
        scene_coll = bpy.context.scene.collection
        for old, place in pull.replaced:
            new, homes = loaded[pull.parts[place]], set(old.users_collection)
            old.user_remap(new)
            for mark, value in HierarchySync._STUB_MARKS.items():
                if old.get(mark) == value:
                    del old[mark]
            Properties.carry(old, new)
            if old.data and new.data:
                Properties.carry(old.data, new.data)
            if homes and scene_coll not in homes and scene_coll in new.users_collection:
                scene_coll.objects.unlink(new)
        HierarchySync.delete_objects([old for old, _place in pull.replaced])
        if pull.replaced:  # the exact names, free now
            for name in pull.parts.values():
                if name in loaded and loaded[name].name != name:
                    loaded[name].name = name

    @staticmethod
    def _find_local_at_path(ref_path: str):
        """Return the LOCAL scene object whose hierarchy path equals *ref_path*, or None."""
        import bpy

        for o in bpy.context.scene.objects:
            if o.library is None and HierarchySync.build_path(o) == ref_path:
                return o
        return None


__all__ = ["HierarchySync", "HierarchyMapBuilder", "ObjectSwapper"]
