# !/usr/bin/python
# coding=utf-8
"""The Scene Exporter's task/check manager -- mirror of mayatk's ``TaskManager``.

:class:`TaskManager` adds Blender's phase mixins (scene, textures, animation,
checks) and the panel's definitions to :class:`pythontk.SceneTasksBase`, the
host-free half both hosts' managers share: the run's modes
(:class:`pythontk.ExportRun`), the texture passes, the destinations' check, the
GLB build (``create_glb``) and the report lines. Its ``TaskFactory`` dispatches
the ``task_*`` / ``check_*`` methods by name in the shared order
(``ptk.ExportProfile.TASK_ORDER``, checks hoisted by its
``CHECK_DEPENDENCIES``, both scoped to the names this class implements --
what it does not, :attr:`TaskManager.PARITY_GAPS` declares). This class holds
what is Blender's: the export set, the reads the shared half asks for, and the
post-write API (``write_scene_data_sidecar``) the exporter calls once the file
is on disk.
"""

import os
from typing import Optional, Dict, Any, List

import pythontk as ptk

# From this package:
from blendertk.env_utils.hierarchy_sync.hierarchy_baseline import HierarchyBaseline
from blendertk.env_utils.hierarchy_sync.scene_data_sidecar import SceneDataSidecar
from blendertk.env_utils.scene_exporter._task_animation import _AnimationTasksMixin
from blendertk.env_utils.scene_exporter._task_checks import _TaskChecksMixin
from blendertk.env_utils.scene_exporter._task_data import _NEEDS_HIERARCHY_MANAGER
from blendertk.env_utils.scene_exporter._task_scene import _SceneTasksMixin
from blendertk.env_utils.scene_exporter._task_textures import _TextureTasksMixin
from blendertk.env_utils.scene_exporter.task_definitions import _TaskDefinitionsMixin


@ptk.ExportProfile.scoped_tables
class TaskManager(
    ptk.SceneTasksBase,
    _SceneTasksMixin,
    _TextureTasksMixin,
    _AnimationTasksMixin,
    _TaskChecksMixin,
    _TaskDefinitionsMixin,
):
    """The export pipeline's tasks and checks, run in the shared order.

    ``ptk.SceneTasksBase`` holds what names no Blender; the phase mixins add
    the tasks and reads that do.

    ``TASK_ORDER`` and ``CHECK_DEPENDENCIES`` are ``ptk.ExportProfile``'s
    tables scoped to this class by the decorator, so the two DCC pipelines
    cannot disagree on order or on what a check reads; the names scoped away
    are :attr:`PARITY_GAPS`, pinned by the suite. A run is bracketed by
    :meth:`begin_run` (the modes and the per-run reset) and the exporter's
    ``run_deferred_restores`` (every mutation a task staged for the write,
    unwound LIFO).
    """

    #: Shared-table names this manager has no method for, with the reason --
    #: the parity gap to mayatk, declared rather than hidden. The suite pins
    #: this dict against ``ptk.ExportProfile.unimplemented``: porting one
    #: means deleting its entry, and a task mayatk adds shows up as an
    #: undeclared gap.
    PARITY_GAPS: Dict[str, str] = {
        "set_workspace": (
            "no Blender analogue: there is no project-directory switch, the "
            ".blend's folder is the workspace"
        ),
        "conform_shape_names": (
            "no Blender analogue: no transform/shape pair to conform, and "
            "mesh-data names never reach the FBX"
        ),
        "repair_orig_shapes": (
            "no Blender analogue: an object holds one mesh, and modifiers keep "
            "no hidden copy of it beside the object"
        ),
        "flatten_sheared_chains": (
            "no Blender analogue: an object's local matrix is loc/rot/scale, "
            "so a sheared chain cannot be authored, and every object inherits "
            "its parent"
        ),
        "check_mangled_names": (
            "no Blender analogue: the patterns are Maya import escapes "
            "(FBXASC###, __RZTMP) that Blender never writes"
        ),
        "check_sheared_local_transforms": (
            "no Blender analogue: see flatten_sheared_chains"
        ),
        "check_default_materials": (
            "not yet ported: objects on no material / the default material. "
            "TODO(blender-parity)"
        ),
        "check_hierarchy_vs_existing_fbx": _NEEDS_HIERARCHY_MANAGER,
    }

    #: The export set (:attr:`objects`).
    _objects: Optional[List] = None
    #: The FBX writer options this run writes with, set by the exporter once
    #: its preset is loaded: what the records' context states of the write
    #: (``FbxUtils.export_context``'s ``writer_options``).
    write_options: Optional[Dict[str, Any]] = None

    @property
    def objects(self):
        return self._objects

    @objects.setter
    def objects(self, value):
        """Drop the cache derived from the export set.

        Nothing else: tasks assign this mid-run (a filter, the carrier
        fold-in), and the per-run markers are
        :meth:`begin_run`'s to reset.
        """
        self._objects = value
        self._cached_materials = None

    # ------------------------------------------------------------------
    # Post-write API -- what the exporter calls once the file is on disk
    # (mirror of mayatk's; the exporter sets ``objects`` to the shipped set
    # first, so every read here describes what actually shipped)
    # ------------------------------------------------------------------

    def _data_export_snapshot(self) -> dict:
        """Decoded copy of every ``data_export`` channel, as shipped in the FBX.

        Empty dict when the carrier is absent, empty, or not part of the
        export set -- the carrier is an Empty no selection holds, so it only
        ships when the ``export_data_node`` task folded it into the export set -- or
        the run leaves it out of the file (``ExportRun.plain``): the
        record must only claim what actually shipped. Never raises -- the
        record must not break the export it records.
        """
        try:
            from blendertk.node_utils.data_nodes import DataNodes

            carrier = DataNodes.get_export_node(create=False)
            if carrier is None or carrier not in self._shipped_objects():
                return {}
            # The deliverable carrier alone: ``dump`` also decodes every
            # private record, only for this to drop them.
            return DataNodes.dump_export_nodes().get(carrier.name_full) or {}
        except Exception:
            self.logger.debug("data_export snapshot skipped.", exc_info=True)
            return {}

    def write_scene_data_sidecar(self, glb_path: Optional[str] = None) -> None:
        """Write the sidecar JSON recording what shipped in the export.

        Mirror of mayatk's: the manifest carries the exported hierarchy paths
        (the diff-check baseline) plus a snapshot of the ``data_export``
        carrier channels. The hierarchy section is maintained when a manifest
        already exists (the exporter-side hierarchy *check* is a declared
        :attr:`PARITY_GAPS` entry, so unlike mayatk there is no check-ran
        trigger); the data section is recorded whenever the carrier shipped
        content. A metadata-free export leaves no sidecar. Best-effort: the
        record must never break the export it records.

        With a GLB written, its ``lightmaps`` is recorded as the GLB
        ships it (mirror of mayatk's): the record as it stands, on the GLB's
        ``data_export`` node (its report's ``lightmap_manifest``). The GLB states its lightmaps once,
        in ``data_export.lightmaps``, each file the record names riding it as the
        bufferView of its name.

        Parameters:
            glb_path: The GLB this export wrote, if any.
        """
        export_path = self.export_path
        objects = self._live_objects()
        if not export_path or not objects:
            return
        try:
            paths = SceneDataSidecar.build_full_path_set(self._shipped_objects())

            # Adopt this deliverable's on-disk baseline before rolling forward,
            # so history survives the upgrade (mirror of mayatk; no-ops once
            # the .blend's record holds this deliverable's scope). There is no hierarchy
            # CHECK here to do it, so the writer is the only place it can happen.
            HierarchyBaseline.adopt_sidecar(export_path, **self._sidecar_kwargs())

            # The BASELINE first, and unconditionally: it goes to the .blend,
            # not the sidecar, so it must not be skipped by the sidecar's own
            # "nothing to write" shortcut below (mirror of mayatk). blendertk
            # has no hierarchy CHECK yet (a declared PARITY_GAPS entry), so
            # nothing reads this yet -- but the record has to exist and roll
            # forward from the day the writer does, or the check lands with no
            # history behind it.
            import bpy

            if not HierarchyBaseline.write(paths):
                self.logger.warning(
                    "Could not record the hierarchy baseline on the .blend — the "
                    "diff baseline for the next export was NOT updated."
                )
            elif not bpy.data.filepath:
                self.logger.warning(
                    "Hierarchy baseline recorded, but the .blend is unsaved — save "
                    "it to keep the baseline for the next session."
                )

            sk = self._sidecar_kwargs()
            SceneDataSidecar.migrate_legacy(export_path, **sk)
            manifest_path = SceneDataSidecar.manifest_path_for(export_path, **sk)

            data = self._data_export_snapshot()
            key = ptk.SceneRecords.LIGHTMAPS.key
            shipped = self._glb_lightmap_manifest if glb_path else None
            if shipped is not None and key in data:
                data = {**data, key: shipped}
            if not data and not os.path.exists(manifest_path):
                return

            if (
                SceneDataSidecar.write_manifest(export_path, paths, data=data, **sk)
                is None
            ):
                self.logger.warning(
                    "Could not write the scene-data sidecar — the metadata shipped "
                    "alongside this deliverable was NOT updated."
                )
        except Exception:
            self.logger.debug("scene-data sidecar write skipped.", exc_info=True)

    def _glb_options(self) -> Dict[str, Any]:
        """What Blender hands the GLB build (``SceneTasksBase.create_glb``)."""
        from blendertk.audio_utils._audio_utils import AudioUtils
        from blendertk.light_utils.lightmap_baker.web_export import LightmapWebExport

        return {
            # Where the maps are NOW: the manifest's recorded authoring folder
            # goes stale the moment the project is reorganized.
            "lightmap_dirs": self._lightmap_search_dirs(),
            # Blender's own image I/O encodes the lightmaps and the probe: its
            # Python ships no cv2, and without a codec the GLB shipped unlit
            # (every map warned "not encoded").
            "hdr_codec": LightmapWebExport,
            # The sounds the cues play, where the FBX does not embed them yet
            # (its dependency pass runs after the GLB).
            "track_files": AudioUtils.track_files,
        }

    def _lightmap_search_dirs(self) -> List[str]:
        """Folders the GLB applier joins the manifest's basenames against
        (:meth:`LightmapRecords.search_dirs`, scoped to the export set; mirror of
        mayatk's ``TaskManager._lightmap_search_dirs``)."""
        from blendertk.light_utils.lightmap_baker.lightmap_records import (
            LightmapRecords,
        )

        return LightmapRecords.search_dirs(self._live_objects() or None)

# -----------------------------------------------------------------------------

if __name__ == "__main__":
    pass
