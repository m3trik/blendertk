# !/usr/bin/python
# coding=utf-8
"""Texture-phase export tasks (mirror of mayatk's): material cleanup, path
repair, the texture template conversion and the optimization pass, plus the
lightmap hints the GLB build reads.
"""

import contextlib
import os
from typing import Any, Dict, Iterator, List

import pythontk as ptk

from blendertk.env_utils.scene_exporter._task_data import _TaskDataMixin


class _TextureTasksMixin(_TaskDataMixin):
    """Texture-phase export tasks (mirror of mayatk's): material cleanup, path
    repair, the texture template conversion and the optimization pass, plus the lightmap hints the GLB build reads."""

    def reassign_duplicate_materials(self):
        """Reassign every object using a duplicate material to the group's canonical material."""
        from blendertk.mat_utils._mat_utils import MatUtils

        _reassign = MatUtils.reassign_duplicate_materials
        materials = self._get_all_materials()
        groups = MatUtils.find_materials_with_duplicate_textures(materials=materials)
        if not groups:
            return
        count = _reassign(groups, delete=True)
        self._cached_materials = None
        if count:
            self.record_kept_edit("merged duplicate materials")
        self.logger.debug(f"Reassigned {count} duplicate-material slot(s).")

    def _name_materials_apart(self) -> None:
        """Have two materials that ship under one name be alike
        (``MaterialRecords.alike``), for the write.

        A delivered file's records know a material by its name, and a library's may have
        that of the file's own or of another library's: a GLB drew the one's maps on both.
        The file's own keeps the name, else the first library's. A library's cannot be
        renamed, so what wears another wears a copy of it named after its library
        (``Kit_Steel``), and gets its own back after the write.
        """
        from blendertk.env_utils.material_records import MaterialRecords

        named: Dict[str, List[Any]] = {}
        for material in self._get_all_materials():
            named.setdefault(material.name, []).append(material)
        taken, copies = set(named), {}
        for name, materials in named.items():
            materials.sort(key=lambda m: m.library.filepath if m.library else "")
            kept = {name: materials[0]}
            for material in materials[1:]:
                ships_as = next((k for k, m in kept.items() if MaterialRecords.alike(m, material)), None)
                if ships_as is None:
                    kit, _ = os.path.splitext(ptk.FileDependencies.file_name(material.library.filepath))
                    ships_as, number = f"{kit}_{name}", 1
                    while ships_as in taken:
                        number += 1
                        ships_as = f"{kit}_{number}_{name}"
                    taken.add(ships_as)
                    kept[ships_as] = material
                if ships_as != name:
                    copies[material] = ships_as
        if copies:
            names = sorted(set(copies.values()))
            self.stage_deferred_context(f"name_materials_apart:{names}", self._wearing_copies(copies))
            self.logger.info(
                f"{len(copies)} linked material(s) share a name with a different one; "
                f"each ships under its own: {', '.join(names)}."
            )

    @contextlib.contextmanager
    def _wearing_copies(self, copies: Dict[Any, str]) -> Iterator[None]:
        """While it is open, what the export ships wears a copy of each material of
        *copies*, called what that says; materials of one name wear one copy."""
        import bpy

        from blendertk.env_utils.material_records import MaterialRecords

        made: Dict[str, Any] = {}
        slots: List[Any] = []
        try:
            for obj in MaterialRecords.shown_with(self._live_objects()):
                for at, slot in enumerate(obj.material_slots):
                    material = slot.material
                    name = copies.get(material)
                    if name is None:
                        continue
                    if name not in made:
                        made[name] = material.copy()
                        made[name].name = name
                    slots.append((obj, at, material))
                    try:
                        self._wear(obj, at, made[name])
                    except AttributeError:  # a linked object's own slot takes nothing
                        slots.pop()
                        self.logger.warning(
                            f"{obj.name}: a different material of the export is called "
                            f"{material.name} too, and the file may show one on both."
                        )
            self._cached_materials = None
            yield
        finally:
            self._cached_materials = None
            for obj, at, material in reversed(slots):
                with ptk.CoreUtils.teardown_guard(self.logger, "the materials worn"):
                    self._wear(obj, at, material)
            for copy in made.values():
                with ptk.CoreUtils.teardown_guard(self.logger, "the materials worn"):
                    bpy.data.materials.remove(copy)

    @staticmethod
    def _wear(obj: Any, at: int, material: Any) -> None:
        """Put *material* in the slot *at* of *obj*: through its data where the slot is the
        data's, which takes it of a linked object too."""
        slot = obj.material_slots[at]
        if slot.link == "DATA":
            obj.data.materials[at] = material
        else:
            slot.material = material

    def convert_to_relative_paths(self):
        """Convert texture paths inside the project to ``//``-relative form.

        The Blender analog of mayatk's sourceimages relative-path task, and
        scoped the same way: only textures that already live inside the project
        are rewritten. A texture stored anywhere else keeps its absolute path —
        an external reference is usually deliberate (a shared library, another
        project's published maps), and this task must not quietly relocate it.
        ``MatUtils.to_project_relative`` already returns an out-of-project path
        unchanged, so the ``"relative"`` pass is inherently in-scope; what this
        task dropped is the ``"copy"`` pass that used to consolidate externals
        into the project textures folder first (still available on
        ``normalize_texture_paths`` for callers that want it).
        """
        from blendertk.mat_utils._mat_utils import MatUtils

        images = self._get_export_images()
        if not images:
            return
        converted = MatUtils.normalize_texture_paths(mode="relative", images=images)
        if converted:
            self.record_kept_edit("project-relative texture paths")
            self.logger.info(f"Stored project-relative paths on {converted} image(s).")
        external = [
            img.name
            for img in images
            if img.library is None and not (img.filepath or "").startswith("//")
        ]
        if external:
            # Not a warning: keeping an external link intact is this task's
            # contract, not a failure. Named so the user can see which maps
            # ship with absolute paths.
            self.logger.info(
                f"{len(external)} texture(s) live outside the project — left on "
                f"their absolute paths: {', '.join(sorted(external))}"
            )

    def resolve_invalid_texture_paths(self):
        """Attempt to resolve missing texture paths by searching the .blend's directory.

        The same hunt heals the lightmap markers first
        (:meth:`LightmapRecords.heal_lightmap_paths`, mirror of mayatk): a
        committed lightmap is a texture dependency with no Image datablock --
        its marker records the folder the bake was committed FROM -- so a
        project reorganized since leaves the FBX manifest pointing at nothing
        while the EXR sits one folder away. A map found by the unique-match
        rule gets its recorded folder rewritten and the manifest republished;
        files are never touched.
        """
        from blendertk.mat_utils._mat_utils import MatUtils

        self._heal_lightmap_hints()

        images = self._get_export_images()
        if not images:
            return
        search_dir = self._workspace_dir()
        if not search_dir:
            self.logger.debug(
                "No saved .blend directory to search for missing textures. Skipping."
            )
            return
        resolved = MatUtils.resolve_missing_textures(
            search_dir, recursive=True, stem=True, texture=True, images=images
        )
        if resolved:
            self.record_kept_edit("rebound missing texture paths")
            self.logger.info(f"Resolved {resolved} missing texture path(s).")

    # -- lightmap dependencies (mirror of mayatk's TaskManager) ---------------
    # The engine is LightmapRecords (blendertk.light_utils); these are the
    # exporter's thin reads of it, scoped to the export set. Imported lazily:
    # a headless export that never baked anything should not load the
    # lightmap package at import time.

    def _lightmap_dependencies(self) -> List[Dict[str, Any]]:
        """The lightmaps the export set's markers name, resolved on disk NOW
        (:meth:`LightmapRecords.lightmap_dependencies`); ``[]`` when none."""
        from blendertk.light_utils.lightmap_baker.lightmap_records import (
            LightmapRecords,
        )

        objects = list(self.objects or [])
        if not objects:
            return []
        return LightmapRecords.lightmap_dependencies(objects)

    def _heal_lightmap_hints(self) -> None:
        """Rewrite stale lightmap marker hints to where the maps were found."""
        from blendertk.light_utils.lightmap_baker.lightmap_records import (
            LightmapRecords,
        )

        objects = list(self.objects or [])
        if not objects:
            return
        self._log_healed_lightmaps(LightmapRecords.heal_lightmap_paths(objects))

    def _material_entries(self) -> List[Dict[str, Any]]:
        """The export's materials record entries (:class:`MaterialRecords`, the
        one reader of the file's materials)."""
        from blendertk.env_utils.material_records import MaterialRecords

        return MaterialRecords.entries(MaterialRecords.shown_with(self._live_objects()))

    @staticmethod
    def _texture_user_names(images) -> str:
        """*images* as a report line names them."""
        return ", ".join(sorted(img.name for img in images))

    @staticmethod
    def _point_texture(img, path: str, scope) -> bool:
        """Point image *img* at *path* until *scope* (a ``contextlib.ExitStack``)
        closes, for good when ``None``; whether it took (a datablock the export
        reads always does: a library's is not among them)."""
        from blendertk.mat_utils._mat_utils import MatUtils

        if scope is None:
            img.filepath = path
        else:
            scope.enter_context(MatUtils.image_paths_scope([img], new_path=path))
        return True

    def convert_textures(self, template) -> None:
        """Convert the export materials' textures to *template* (mirror of mayatk's).

        The task half of the Texture Template combobox (``cmb005``); ``b000``
        folds the one selection into this and
        :meth:`check_material_compatibility`, so there is a single definition
        to manage. Delegates to :meth:`blendertk.MatConverter.convert_materials`
        with the template as its workflow config -- the same shared pythontk
        factory the Maya twin runs; only the repath glue is Blender-idiomatic
        (image datablocks, and packed maps land on disk beside the sources
        rather than into the Principled graph, per MatConverter's documented
        divergence).

        **Non-destructive by default** (``run.texture_write_back`` unset -- the
        Texture Output combo at "Export Copies"): the export images'
        ``filepath``s are recorded, the Material Converter writes its outputs into
        this run's staging dir (:meth:`_texture_staging_dir`, as
        ``optimize_textures`` stages) and repaths the images at them for the
        write, and ONE deferred restore puts every original path back (and
        deletes the staging dir). The scope is :meth:`MatUtils.image_paths_scope` -- the same
        object a script would ``with`` -- handed to ``stage_deferred_context``
        because the write must still see the repaths. Sources on disk are
        never touched in this mode. (Maya's twin must snapshot and restore a
        whole node graph here; Blender's converter only repaths datablocks, so
        the paths ARE the state.)

        **Write-back mode** (Texture Output at "Scene Files (In Place)"): the
        Material Converter's plain in-place migration -- outputs land beside their
        sources, the repaths persist, and are relativized here if
        ``convert_to_relative_paths`` is on (this task now runs after it, so
        the staged mode's absolute paths are never copied into the project).

        Runs in TASK_ORDER's material-cleanup phase after
        ``resolve_invalid_texture_paths`` and ``convert_to_relative_paths``,
        and before ``optimize_textures``.
        """
        import shutil

        if not template:
            return None
        from blendertk.mat_utils._mat_utils import MatConverter, MatUtils

        materials = self._get_all_materials()
        if not materials:
            self.logger.info("Texture template: no export materials to convert.")
            return None
        write_back = self.run.texture_write_back
        self.logger.info(
            f"Converting textures for {len(materials)} material(s) "
            f"to the {template!r} template"
            + (
                " — migrating the scene's materials..."
                if write_back
                else " — staging for export only (scene restored after)..."
            )
        )
        if write_back:
            config: Any = template
        else:
            staging_dir = self._texture_staging_dir("texconv")
            scope = contextlib.ExitStack()
            scope.callback(shutil.rmtree, staging_dir, ignore_errors=True)
            scope.enter_context(
                MatUtils.image_paths_scope(self._get_export_images(materials))
            )
            self.stage_deferred_context("convert_textures", scope)
            config = {"preset": template, "move_to_folder": staging_dir}
        # Guarded because a task exception ABORTS the pipeline (TaskFactory
        # re-raises after logging) -- one unreadable texture would kill the
        # whole export with a traceback. The designed failure path is the
        # paired check instead: it validates the actual post-task state, so
        # masks this conversion could not bring to the template fail the
        # export cleanly, with the residuals named and this error above them.
        try:
            MatConverter.convert_materials(materials=materials, config=config)
        except Exception:  # noqa: BLE001 — the paired check is the gate
            self.logger.error(
                f"Texture conversion to {template!r} failed; "
                "check_material_compatibility will gate on what remains.",
                exc_info=True,
            )
        # The conversion repaths image nodes: the cached material/texture reads
        # are now stale, including the compatibility check's own.
        self._cached_materials = None
        if write_back:
            self.record_kept_edit("textures converted in place")
        if write_back and self.run.relative_paths:
            images = self._get_export_images()
            if images:
                MatUtils.normalize_texture_paths(mode="relative", images=images)
        return None
