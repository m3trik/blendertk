# !/usr/bin/python
# coding=utf-8
"""Blender's part of the Scene Exporter panel's task and check rows -- mirror of mayatk's.

The rows are ``ptk.ExportRows``': the ones both hosts' panels show, with their
keys, defaults and choices. Here are Blender's words for them, saying what each
task and check does to a Blender scene, and the row only Blender has.
Presentation only: the engine mixins never read this module.
"""

from typing import Any, Dict, Tuple

import pythontk as ptk

# From this package:
from blendertk.env_utils.scene_exporter._task_data import (
    _LINEAR_UNIT_VALUES,
    _NEEDS_HIERARCHY_MANAGER,
)


class _TaskDefinitionsMixin:
    """The panel's rows: ``task_definitions`` / ``check_definitions``."""

    #: What Texture File Type offers, which a run's own choice is held against.
    _texture_file_type_options: Dict[str, Any] = (
        ptk.ExportProfile.texture_file_type_options()
    )

    @property
    def task_definitions(self) -> Dict[str, Dict[str, Any]]:
        """Return the task definitions for the UI (``ptk.ExportRows.tasks``)."""
        return ptk.ExportRows.tasks(*self._task_part())

    @property
    def check_definitions(self) -> Dict[str, Dict[str, Any]]:
        """Return the check definitions for the UI (``ptk.ExportRows.checks``)."""
        rows = ptk.ExportRows.checks(*self._check_part())
        if "check_hierarchy_vs_existing_fbx" in rows:  # a later pythontk may retire it
            rows["check_hierarchy_vs_existing_fbx"]["setEnabled"] = False
        return rows

    def _task_part(self) -> Tuple[Dict[str, str], Dict[str, Dict[str, Any]]]:
        """Blender's part in the task rows: its words for the shared ones, and its own rows.

        Keep the ``TooltipFormat.fmt`` call form and literal arguments: that is what
        ``m3trik/scripts/check_tooltips.py`` statically renders and validates.
        """
        from pythontk import TooltipFormat

        return (
            {
                "export_visible_objects": TooltipFormat.fmt(
                    title="Export Scope",
                    body="Which objects the export set is built from, resolved "
                    "fresh each time you export.",
                    bullets=[
                        "<b>All Scene Objects</b> — every mesh object in the "
                        "scene, visible or not.",
                        "<b>All Visible Objects</b> — visible geometry only.",
                        "<b>Selected Objects Only</b> — exactly the current selection.",
                    ],
                    notes=[
                        "The data_export metadata carrier is an Empty, not a mesh, "
                        "so <b>Export Scene Data Node</b> is what puts it in the "
                        "set."
                    ],
                ),
                "export_data_node": TooltipFormat.fmt(
                    title="Export Scene Data Node",
                    body="Ship the shared <b>data_export</b> carrier in the export "
                    "so the metadata stamped on it (the Lightmap Baker's "
                    "lightmaps record, and any other producer's channel) rides "
                    "into the file as user properties.",
                    notes=[
                        "Off, the file holds no such node and no file only it "
                        "names (lightmaps, shadow maps). Materials, takes and "
                        "whatever else the format states itself stay, so any "
                        "importer builds the same scene. A USD has no takes: "
                        "its shots are then one timeline.",
                        "Every export scope is geometry-driven, so the carrier "
                        "would otherwise be dropped.",
                        "No-op when the scene has no carrier.",
                        "The exporter keeps its own record of what shipped "
                        "(.scene_data.json) in your user settings, never beside "
                        "the export.",
                        "This ships the metadata only — it never changes the "
                        "animation.",
                    ],
                ),
                "exclude_hdr": TooltipFormat.fmt(
                    title="Exclude HDR Environment",
                    body="Drop image-based environment lighting from the export "
                    "set: a light whose node tree samples an Environment "
                    "Texture, and a mesh dome whose materials are fed by one.",
                    notes=[
                        "The World's HDRI is never an object and never ships; "
                        "this covers the cases where an HDR rides on one (the "
                        "Blender analog of Maya's aiSkyDomeLight).",
                        "Scene lighting is not deliverable geometry.",
                    ],
                ),
                # Blender's rig apparatus lives in the armature -- control and mechanism
                # BONES -- so the mirror of mayatk's census is each exporter's own
                # deform-only mode (an FBX's ``use_armature_deform_only``, a USD's
                # ``only_deform_bones``), which keeps a non-deform bone only when deform
                # bones hang under it.
                "drop_rig_apparatus": TooltipFormat.fmt(
                    title="Exclude Rig Helpers",
                    body="Write only the armature bones that deform a mesh: the "
                    "control and mechanism bones of a rig stay out of the written "
                    "file, whatever its format.",
                    notes=[
                        "The baked motion is already on the deform bones; the "
                        "rest draw nothing and deform nothing, yet each ships "
                        "animated and the GLB conversion bakes every one at "
                        "every frame.",
                        "A non-deform bone with deform bones under it is kept, "
                        "so the hierarchy that carries them survives.",
                        "Helper OBJECTS (empties or curves a rig uses as "
                        "targets) still ship; Maya's twin also names those.",
                        "The scene is not changed.",
                    ],
                ),
                # The publish leaves the audio record out (``ExportRun.excluded_records``);
                # Blender's FBX writer adds no audio of its own.
                "exclude_audio": TooltipFormat.fmt(
                    title="Exclude Audio",
                    body="Ship no audio: the deliverable carries none of the "
                    "scene's sounds, nor the cues that play them.",
                    notes=[
                        "Leaves the <b>audio</b> record (each sound strip's cues, "
                        "clip by clip) off the data_export carrier, and with it "
                        "the sound files the FBX embeds for those cues: the FBX "
                        "and the GLB built from it carry none.",
                        "Blender's FBX writer adds no audio of its own.",
                        "The scene is not changed: the strips and their record "
                        "stay for the next export.",
                    ],
                ),
                "lods": TooltipFormat.fmt(
                    title="LODs",
                    body="What the export ships of the scene's LOD groups: an "
                    "object (an Empty, usually) whose children are named "
                    "&lt;name&gt;_LOD0, _LOD1 …, LOD0 the most detailed.",
                    bullets=[
                        "<b>As Authored</b> — each group ships as one: the FBX "
                        "keeps the names Unity reads, the GLB states it in "
                        "MSFT_lod.",
                        "<b>Most Detailed Only</b> — LOD0 alone: the lower levels "
                        "stay out of the written file. The scene is not changed.",
                        "<b>Generate Missing</b> — authored groups as authored, and a "
                        "LOD group made for each mesh with none that can take one "
                        "(see LOD Output).",
                    ],
                    notes=[
                        "Every export lists the groups it finds; a malformed one "
                        "(no LOD0, a gap, levels sharing a parent with other "
                        "objects) is named and ships as plain objects.",
                        "Most Detailed Only keeps LOD0's name, so Unity's "
                        "importer still builds a one-level LOD Group around it, "
                        "which culls it below 1% of the screen height.",
                    ],
                ),
                "lod_write_back": TooltipFormat.fmt(
                    title="LOD Output",
                    body="Whether the LOD groups <b>Generate Missing</b> makes stay "
                    "in the scene.",
                    bullets=[
                        "<b>Export Copies (Scene Untouched)</b> — non-destructive: "
                        "the groups are made for the write and each mesh is put "
                        "back as it was afterwards.",
                        "<b>Scene (In Place)</b> — the groups stay: each mesh is "
                        "&lt;name&gt;_LOD0 under a LOD group &lt;name&gt;, its "
                        "reduced copies beside it, ready to tune.",
                    ],
                    notes=[
                        "Generate Missing leaves alone a mesh a scene record names "
                        "(lightmaps, articulation, shadows), a skinned, instanced, "
                        "animated or constrained one, one holding other objects, and "
                        "one too light for a lower level; each is listed with why.",
                    ],
                ),
                "reassign_duplicate_materials": TooltipFormat.fmt(
                    title="Reassign Duplicate Materials",
                    body="Collapse materials that are genuinely identical onto a "
                    "single keeper and reassign every object using them.",
                    notes=[
                        "Checked after it runs: a verified duplicate still in "
                        "the export set fails the export.",
                        "Permanent scene change — not reverted after export.",
                    ],
                ),
                "convert_to_relative_paths": TooltipFormat.fmt(
                    title="Convert To Relative Paths",
                    body="Rewrite the export materials' texture paths in "
                    "Blender's //-relative project form.",
                    notes=[
                        "Scoped to textures already inside the project. A "
                        "texture stored anywhere else keeps its absolute path — "
                        "an external reference is usually deliberate, and this "
                        "task never relocates it. The log names any it left "
                        "alone.",
                        "Permanent scene change — not reverted after export.",
                    ],
                ),
                "resolve_invalid_texture_paths": TooltipFormat.fmt(
                    title="Resolve Invalid Texture Paths",
                    body="Rebind broken texture paths by hunting for the missing "
                    "file under the .blend's own directory. Committed lightmaps "
                    "get the same hunt: a bake marker whose recorded folder no "
                    "longer holds its map is rewritten to where the map was "
                    "found, and the FBX manifest republished.",
                    notes=[
                        "Rebinding by name is a guess — the original file is gone, "
                        "so nothing can verify content.",
                        "Lightmap files are never moved — only the marker's "
                        "recorded folder changes. To gather them into the "
                        "project use Texture Path Editor ▸ Find &amp; Copy.",
                        "Permanent scene change — not reverted after export.",
                    ],
                ),
                "texture_write_back": TooltipFormat.fmt(
                    title="Texture Output",
                    body="Whether the texture rows below — the <b>Textures</b> "
                    "template conversion and the <b>Optimize Textures</b> "
                    "pass (its size ceiling included) — modify the scene's "
                    "textures, or leave the scene as it was.",
                    bullets=[
                        "<b>Export Copies (Scene Untouched)</b> — "
                        "non-destructive: processed maps are staged for the "
                        "write (a temp folder when the deliverable embeds "
                        "its media, else <b>textures/</b> beside it), the "
                        "images read them for the export, and the scene's "
                        "paths are restored afterwards.",
                        "<b>Scene Files (In Place)</b> — permanent: the "
                        "conversion repaths the materials and the "
                        "optimization overwrites the scene's own texture "
                        "files (originals archived beside each texture in an "
                        "<b>original_textures</b> folder). Not reverted after "
                        "export.",
                    ],
                    notes=[
                        "Inert unless a template is selected or Optimize "
                        "Textures is on.",
                    ],
                ),
                "animation_write_back": TooltipFormat.fmt(
                    title="Animation Output",
                    body="Whether the key-editing rows below — <b>Smart Bake</b>, "
                    "<b>Optimize Keys</b>, <b>Tie All Keyframes</b> and "
                    "<b>Snap Keys To Frame</b> — change the scene's animation, "
                    "or leave the scene as it was.",
                    bullets=[
                        "<b>Export Copies (Scene Untouched)</b> — "
                        "non-destructive: each exported object's Action is "
                        "copied first, the edits are made on the copy and "
                        "written into the deliverable, and the object gets its "
                        "own Action back afterwards.",
                        "<b>Scene Keys (In Place)</b> — permanent: the "
                        "optimized, snapped, tied and baked curves stay in the "
                        "scene. Not reverted after export.",
                    ],
                    notes=[
                        "Inert unless one of those four rows is on.",
                        "Hands back the Action itself, so NLA strips, shared "
                        "slots, drivers and constraints are untouched.",
                        "An object in NLA tweak mode keeps the edits either "
                        "way: its Action cannot be swapped.",
                    ],
                ),
                "smart_bake": TooltipFormat.fmt(
                    title="Smart Bake",
                    body="Bake the rig's indirect animation — constraints "
                    "(including IK), drivers and expressions, driven blend-shape "
                    "weights — down to plain keyframes, which is all an FBX can "
                    "carry.",
                    notes=[
                        "The time range is detected from the driving animation itself.",
                        "Bakes into a fresh Action while muting the identified "
                        "sources; whether the scene keeps the bake is "
                        "<b>Animation Output</b>'s call, and by default the "
                        "pre-bake state is restored after the write.",
                    ],
                ),
                "optimize_keys": TooltipFormat.fmt(
                    title="Optimize Keys",
                    body="Remove animation data the deliverable does not need — "
                    "including the curves Smart Bake just created — at the "
                    "chosen level.",
                    bullets=[
                        "<b>OFF</b> — ship every curve and key as authored.",
                        "<b>Static Curves Only</b> — delete curves whose value "
                        "never changes; every surviving curve keeps all of its "
                        "keys. The conservative rung.",
                        "<b>Static + Flat Keys</b> — also drop the redundant "
                        "interior keys of a flat run.",
                        "<b>+ Simplify (lossy)</b> — also thin moving curves, "
                        "moving no frame by more than 0.01 degrees or "
                        "centimeters.",
                        "<b>Reduce To Extremes</b> — reduce smooth "
                        "curves to their extrema with handles refit to the "
                        "baked motion. The one to reach for after <b>Smart "
                        "Bake</b>: a per-frame bake has no redundant flat keys "
                        "for the other levels to find. It thins a bake, it does "
                        "not reverse one — that is the Smart Bake panel Unbake.",
                    ],
                    notes=[
                        "Boundary keys are always kept.",
                        "Whether the scene keeps this is <b>Animation Output</b>'s "
                        "call; by default the curves are restored after the write.",
                    ],
                ),
                "tie_all_keyframes": TooltipFormat.fmt(
                    title="Tie All Keyframes",
                    body="Insert bookend keys at the union keyed extent of the "
                    "whole export set, so every animated channel has a key at "
                    "both range boundaries.",
                    notes=[
                        "Checked after it runs: a channel still short of its "
                        "object's own keyed range fails the export.",
                        "Whether the scene keeps this is <b>Animation Output</b>'s "
                        "call; by default the curves are restored after the write.",
                    ],
                ),
                "set_bake_animation_range": TooltipFormat.fmt(
                    title="Bake Range",
                    body="Which frames the export bakes — Blender bakes over the "
                    "scene's frame range, so this sets that range for the "
                    "duration of the write.",
                    bullets=[
                        "<b>OFF</b> — export over the scene's range as it is.",
                        "<b>Auto (Shots → Keyframes)</b> — the span of the shots "
                        "declared in the <b>Shots</b> panel; a scene with no "
                        "shots falls back to the keyframe extent. With shots "
                        "authored, this is what keeps animation outside them "
                        "out of the deliverable.",
                        "<b>Keyframe Extent</b> — the full evaluated extent of "
                        "the exported objects: action fcurves, non-muted NLA "
                        "strips, and shape-key curves.",
                        "<b>Scene Animation Range</b> — the scene's own range, "
                        "written back unchanged (Blender bakes over it "
                        "already). Kept for parity with the Maya panel, where "
                        "the bake range is a separate setting.",
                    ],
                    notes=[
                        "Runs last, so it measures the final state of the "
                        "curves — and every mode is widened to cover the "
                        "takes the shots hold, so no choice here can ship a "
                        "take the file does not contain.",
                        "The original frame range is restored after the write.",
                    ],
                ),
                "ignore_groups": TooltipFormat.fmt(
                    title="Exclude Groups",
                    body="Comma-separated name patterns of top-level objects to "
                    "drop from the export set.",
                    notes=[
                        "Example: temp, proxy",
                        "Wildcards: <b>*</b> any run of characters, <b>?</b> a "
                        "single one &mdash; <b>temp*</b> catches temp_01 and "
                        "tempRig, <b>*_proxy</b> catches hull_proxy.",
                        "A pattern with no wildcard matches that exact name.",
                        "Leave empty to skip.",
                        "Matching ignores case unless the <b>Aa</b> button beside "
                        "the field is on.",
                    ],
                ),
            },
            {
                "set_linear_unit": {
                    "after": "export_data_node",
                    "widget_type": "ComboBox",
                    "panel": "settings",
                    "set_row_label": "Units",
                    "setToolTip": TooltipFormat.fmt(
                        title="Linear Unit",
                        body="Unit system and scale length the scene is switched to "
                        "for the write, then switched back: the FBX scales by it, the "
                        "USD states it as its metersPerUnit.",
                        notes=[
                            "Blender has no named-unit enum, so each option sets the "
                            "(system, scale_length) pair that makes one scene unit "
                            "equal one of the named unit — the scale the receiving "
                            "engine reads.",
                            "The FBX preset's scale acts as well: its Scale multiplies "
                            "this row's (a Scale of 0.01 with Centimeters ships 0.01 x "
                            "0.01), and Apply Unit off ignores this row.",
                            "<b>OFF</b> writes with the scene's current unit settings.",
                        ],
                    ),
                    "add": {"OFF": None, **_LINEAR_UNIT_VALUES},
                },
            },
        )

    def _check_part(self) -> Tuple[Dict[str, str], Dict[str, Dict[str, Any]]]:
        """Blender's part in the check rows: its words for the shared ones, and its own rows.

        A failed check aborts the export, so each tooltip below leads with what
        makes it fail.  Tooltip authoring rules: see :meth:`_task_part`.
        """
        from pythontk import TooltipFormat

        return (
            {
                "check_referenced_objects": TooltipFormat.fmt(
                    title="Check For Referenced Objects",
                    body="Fails the export when the scene contains linked "
                    "libraries — Blender's analog of Maya file references.",
                    notes=["Make the data local to pass."],
                ),
                "check_duplicate_names": TooltipFormat.fmt(
                    title="Check For Duplicate Names",
                    body="Fails the export when two nodes in the export set "
                    "share a base name. The dial is how wide it looks — each "
                    "step includes the one above it.",
                    bullets=[
                        "<b>Locators</b> — Empties: attach points and sockets, "
                        "which whatever consumes them downstream matches by "
                        "name.",
                        "<b>Locators &amp; Joints</b> — adds armatures and "
                        "their bones, which the FBX writes as the skeleton; "
                        "duplicate bone names break skinning and retargeting "
                        "on import, and bone names are unique only within one "
                        "armature.",
                        "<b>Connected &amp; Animated</b> — adds every object "
                        "carrying a constraint, an action, drivers or NLA "
                        "tracks. Their names are what the take and metadata "
                        "bindings resolve against.",
                        "<b>All Export Objects</b> — every object in the set. "
                        "The strictest setting: expect noise from helper "
                        "hierarchies that collide harmlessly in the FBX.",
                    ],
                    notes=[
                        "Blender's auto '.001' suffix is stripped before "
                        "comparing, so 'pivot' and 'pivot.001' collide — which "
                        "is what a consumer matching them by name downstream "
                        "will see.",
                        "<b>OFF</b> disables the check.",
                    ],
                ),
                "check_root_default_transforms": TooltipFormat.fmt(
                    title="Check Root Default Transforms",
                    body="Fails the export when a root group Empty is not at "
                    "identity — location and rotation (0, 0, 0), scale (1, 1, 1).",
                ),
                "check_hierarchy_vs_existing_fbx": TooltipFormat.fmt(
                    title="Check Hierarchy vs Existing FBX",
                    body="Would fail the export when the hierarchy changed since "
                    "the previous export: Strict fails any change; New Nodes "
                    "Pass fails a node gone, renamed or moved, and lets new "
                    "ones through.",
                    notes=[_NEEDS_HIERARCHY_MANAGER],
                ),
                "check_hidden_geometry": TooltipFormat.fmt(
                    title="Check For Hidden Geometry",
                    body="Fails the export when geometry in the set is hidden.",
                    notes=[
                        "The export is selection-based, so hidden meshes are "
                        "silently dropped from the FBX — this check catches that "
                        "content loss before the write. (Maya's exporter has the "
                        "opposite problem: there hidden geometry ships anyway.)"
                    ],
                ),
                "check_overlapping_duplicate_mesh": TooltipFormat.fmt(
                    title="Check For Overlapping Duplicates",
                    body="Fails the export when two meshes occupy the same space — "
                    "typically a duplicate left sitting on top of the original.",
                ),
                "check_objects_below_floor": TooltipFormat.fmt(
                    title="Max Depth Below Floor",
                    body="Fails the export when geometry reaches deeper than this "
                    "below Z=0 (Blender is Z-up), in scene units.",
                    notes=[
                        "The default of 0.5 lets a shallow penetration pass on "
                        "its own.",
                        "Set to 0 (OFF) to disable.",
                    ],
                ),
                "check_path_length": TooltipFormat.fmt(
                    title="Max Path Length",
                    body="Fails the export when the destination, or any texture "
                    "feeding the export materials, resolves to a path longer than "
                    "this many characters.",
                    notes=[
                        "Over-long paths fail late and opaquely, and a path that "
                        "fits on this machine can still break on one without long "
                        "paths enabled (260 characters).",
                        "Set to 0 (OFF) to disable.",
                    ],
                ),
                "check_valid_paths": TooltipFormat.fmt(
                    title="Check For Valid Paths",
                    body="Fails the export when a texture feeding the export "
                    "materials, a committed lightmap, or a linked library does "
                    "not resolve on disk.",
                    notes=[
                        "Lightmaps have no Image datablock — the bake marker "
                        "records the folder it was committed from. A map that "
                        "folder no longer holds is looked for where the GLB "
                        "conversion looks (the project's texture folders, then "
                        "all of them recursively); found elsewhere it ships and "
                        "is noted, found nowhere it fails the export.",
                        "Images that will not ship (the World/HDR environment "
                        "texture, images left orphaned by a duplicate-material "
                        "cleanup) are not reported.",
                    ],
                ),
                "check_framerate": TooltipFormat.fmt(
                    title="Scene Framerate",
                    body="Fails the export when the scene's FPS is not the "
                    "framerate selected here.",
                    notes=[
                        "Skipped when the scene has no keyframes.",
                        "<b>OFF</b> disables the check.",
                    ],
                ),
            },
            {},
        )
