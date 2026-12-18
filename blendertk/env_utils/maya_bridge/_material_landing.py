# !/usr/bin/python
# coding=utf-8
"""The sender's materials, each built in place of the plain one its faces arrived with: a
document's ``materials`` section.

One part of what :class:`~blendertk.env_utils.maya_bridge._scene_import.MayaSceneImport` lands.
"""

from __future__ import annotations

from typing import Any, List, Optional

import pythontk as ptk

from blendertk.env_utils.maya_bridge._landed_names import _LandedNames


class _MaterialLanding:
    """Rebuilds each stated material, gives it its name and removes the one it replaces."""

    def __init__(self, logger: Any) -> None:
        self.logger = logger

    def rebuild(
        self,
        manifest: Any,
        imported: List[Any],
        ambient_occlusion: bool = True,
        names: Optional[_LandedNames] = None,
    ) -> None:
        """Build the manifest's materials, each in place of the plain one its faces
        arrived with.

        An entry states a material as its source reads it (a ``ptk.MaterialReading``
        and what binds it, ``MaterialReading.entry``):
        its maps, and the values its shader holds beside them (``props``),
        which are set on the rebuilt Principled BSDF wherever no map placed
        here feeds the socket (``MatManifest.set_values``). A material of
        values alone is rebuilt from them.
        Each map goes one of two ways (``MaterialReading.placement``). A map
        the Principled BSDF takes through nodes (``MatManifest.builds``) is
        built as stated, from its image where it lives (``MatManifest.wire``:
        the component read, an inversion), whatever its file is named: what
        else a name says of a file, which nothing states, is not read (a
        glTF's roughness and metal image is named ``ORM``, and its red is no
        occlusion). A file whose NAME tells a component its stated read hides
        (a game shader's metal input names its packed ``MSAO`` or
        ``Metallic_Smoothness`` whole) goes to the game-shader engine
        (:func:`blendertk.create_pbr_material`) by name, with what the engine
        makes of the rest of it; a stated map then takes its channel from it,
        an occlusion too. The entry's unstated ``files`` are
        classified by name, as a folder of textures is. An image that is not
        on disk is named all the same, where the source's material names it
        (said in one warning), so a person relinks the one path. What cannot be
        placed is logged by material: what the source's reader could not read, a
        file left unwired, a map the Principled BSDF has no input for. An entry
        that places nothing and states no value keeps the plain material
        (logged); one whose images could not be placed is built from its
        values, and warned of by name. Per-entry failures degrade, never
        abort the import.

        Where no slot carries the entry's material, it is assigned whole-object
        to the entry's ``objects``, each the object *names* says its node landed as
        (:class:`_LandedNames`; by default the object of that name), and to no other
        that shares their mesh.

        *ambient_occlusion*: ``False`` builds for a path-traced bake (mayatk's
        bridge bake template): without the AO multiply, and without the images
        that are not on disk, whose magenta would light the bake.
        """
        from blendertk.mat_utils._mat_utils import MatUtils
        from blendertk.mat_utils.mat_manifest import MatManifest

        manifest = ptk.HandoffManifest.of(manifest)
        if manifest.unreadable or manifest.refused:
            why = manifest.refused or f"Texture manifest unreadable ({manifest.path})."
            self.logger.warning(f"{why} Keeping the plain materials.")
            return

        # Fallback matching only (see below): an entry's objects.
        names = names or _LandedNames.as_named(imported)
        landed = {obj.name: obj for obj in imported}

        for entry in manifest.get(ptk.HandoffManifest.MATERIALS) or []:
            if not isinstance(entry, dict):
                continue
            name = entry.get("name") or "?"
            try:
                for line in entry.get("unread") or ():
                    self.logger.info(f"{name}: not read at its source: {line}")
                placed = ptk.MaterialReading.placement(
                    entry,
                    built=lambda stated: MatManifest.builds(
                        "ShaderNodeBsdfPrincipled", stated
                    ),
                )
                # What is built of it and what is said, decided as Maya's side decides it.
                plan = ptk.MaterialReading.plan(
                    entry,
                    placed,
                    ambient_occlusion=ambient_occlusion,  # a lost image bakes as Blender's magenta
                    unresolved="the scene's Maya project may be missing (workspace.mel not "
                    "found above the scene) or the textures need relinking.",
                )
                for level, text in plan["said"]:
                    getattr(self.logger, level)(f"{name}: {text}")
                if not plan["builds"]:
                    continue
                files, maps, props = plan["files"], plan["maps"], plan["props"]
                occluded = any(m["channel"] == "ambientOcclusion" for m in maps)
                material = (
                    MatUtils.create_pbr_material(
                        files,
                        name=name,
                        # The sender's images: named where they live, never written beside.
                        plan=MatUtils.resolve_pbr_plan(files, extract_missing=False),
                        # Multiplied in, not linked: a stated one takes its place.
                        ambient_occlusion=ambient_occlusion and not occluded,
                    )
                    if files
                    else None
                )
                if material is None and (maps or props):
                    # No file was placed by name, but the manifest states where
                    # these images belong, or what the shader holds: a bare
                    # material takes them.
                    material = MatUtils.create_mat(name=name)
                if material is None:  # nothing placed -- keep the plain one
                    self.logger.warning(
                        f"{name}: no texture classified by filename and no map "
                        "stated in the manifest; keeping its plain color."
                    )
                    continue
                # Over whatever a named file put on that channel: the reading
                # is what the source held.
                for why in MatManifest.wire(material, maps) if maps else ():
                    self.logger.warning(f"{name}: {why}")
                if props:
                    # After the maps: a value is the shader's wherever none of
                    # them feeds its socket.
                    MatManifest.set_values(material, props)
                count = len(files) + len({m["file"] for m in maps})
                # What it was rebuilt from, for the log.
                built = " and ".join(
                    part
                    for part in (f"{count} file(s)" if count else "", "its values" if props else "")
                    if part
                )

                # Primary: swap at the SLOT level, keyed by the material's name
                # (a name taken here already is suffixed ``.001``). Preserves
                # multi-material/per-face layouts — assign_mat would clobber every
                # slot on the mesh — and is immune to duplicate object leaf names.
                worn = entry.get("name") or ""
                replaced, swapped = [], 0
                if worn:
                    for obj in imported:
                        for slot in getattr(obj, "material_slots", []):
                            old = slot.material
                            if old is not None and old.name.split(".")[0] == worn:
                                slot.material = material
                                swapped += 1
                                if old not in replaced:
                                    replaced.append(old)
                if swapped:
                    # Purge FIRST: the source name is only free once the
                    # plain material holding it is gone.
                    self._purge_orphans(replaced)
                    self._claim_material_name(material, name)
                    self.logger.info(
                        f"Rebuilt material {material.name} from {built} "
                        f"into {swapped} slot(s)."
                    )
                    continue

                # Fallback (no slot holds the material): whole-object assign.
                found = (landed.get(names.resolve(member) or "") for member in entry.get("objects", []))
                targets = [obj for obj in found if obj is not None]
                if not targets:
                    self._purge_orphans([material])  # nothing to attach it to
                    self.logger.warning(f"{name}: no matching slot or object found.")
                    continue
                MatUtils.assign_mat(targets, material, own=True)
                self._claim_material_name(material, name)
                self.logger.info(
                    f"Rebuilt material {material.name} from {built} "
                    f"on {len(targets)} object(s) (object-level fallback)."
                )
            except Exception as e:
                self.logger.warning(f"Manifest entry {name} skipped: {e}")

    def _claim_material_name(self, material: Any, desired: str) -> None:
        """Rename *material* to *desired* once that name is free.

        The rebuild is necessarily created while the plain material still
        owns the name, so Blender hands it the clash spelling ("M_x.001"); the
        plain one is purged moments later and the name falls free. Reclaiming it
        keeps the hand-off non-destructive -- downstream (a game engine, a
        material library, the next round-trip) binds by material NAME, and the
        suffix compounds on every re-import.

        Yields silently whenever the name is still taken: the object-level
        fallback runs exactly when the plain material was never matched, so it may
        still be in use and keeps its claim. Cosmetic and best-effort; the
        material is already correctly assigned either way. Mirror of the
        Maya-side ``_MaterialLanding._claim_material_name``.
        """
        try:
            import bpy
        except ImportError:
            return
        if not desired or material is None or material.name == desired:
            return
        try:
            if desired in bpy.data.materials:
                return
            material.name = desired
        except Exception as e:  # noqa: BLE001
            self.logger.debug(f"Name reclaim skipped: {e}")

    def _purge_orphans(self, materials: List[Any]) -> None:
        """Remove replaced materials (and their now-exclusive images) once unused.

        Hygiene only -- every step is best-effort and must never break the
        import (headless/no-bpy contexts simply no-op).
        """
        try:
            import bpy
        except ImportError:
            return
        for mat in materials:
            try:
                if mat.users:
                    continue
                images = [
                    n.image
                    for n in (mat.node_tree.nodes if mat.node_tree else [])
                    if getattr(n, "image", None) is not None
                ]
                bpy.data.materials.remove(mat)
                for img in images:
                    if img.users == 0:
                        bpy.data.images.remove(img)
            except Exception as e:  # noqa: BLE001
                self.logger.debug(f"Orphan purge skipped: {e}")
