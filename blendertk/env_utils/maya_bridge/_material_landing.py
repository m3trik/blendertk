# !/usr/bin/python
# coding=utf-8
"""The sender's materials, each built in place of the plain one its faces arrived with: a
document's ``materials`` section.

One part of what :class:`~blendertk.env_utils.maya_bridge._scene_import.MayaSceneImport` lands.
"""

from __future__ import annotations

from typing import Any, Iterable, List, Mapping, Optional

import pythontk as ptk

from blendertk.env_utils.maya_bridge._landed_names import _LandedNames


class _MaterialLanding:
    """Rebuilds each stated material, gives it its name and removes the one it replaces."""

    def __init__(self, logger: Any) -> None:
        self.logger = logger

    @staticmethod
    def _became(names: _LandedNames, material: Any, entry: Mapping[str, Any], maps: Iterable[Mapping[str, Any]], output: Any) -> None:
        """Tell *names* what the Maya nodes *entry* states became in *material*
        (``_LandedNames.became``): its shader the material, what binds it the Material
        Output (*output*; named as the entry names it, else as Maya names a shader's own),
        each node of a map a person named the node of that name. Then the links that waited
        for them are pointed (``_LandedNames.settle``). A lit material whose shader is another of
        Maya's than one made here is written as (``ptk.MaShading.SHADER``) is marked with its
        type (``NodeUtils.MAYA_NODE_TYPE_PROP``), so it returns as that shader."""
        from blendertk.mat_utils.mat_manifest import MatManifest
        from blendertk.node_utils._node_utils import NodeUtils

        shader = entry.get("shader_type")
        if shader and not entry.get("unlit") and shader != ptk.MaShading.SHADER and shader not in MatManifest.NODE_TABLE:
            material[NodeUtils.MAYA_NODE_TYPE_PROP] = str(shader)
        worn = entry.get("name")
        if not worn:
            return
        names.became.setdefault(str(worn), material)
        if output is not None:
            names.became.setdefault(str(entry.get("group") or ptk.MaShaders.group_name(str(worn))), NodeUtils.link_to(output))
        tree = getattr(material, "node_tree", None)
        nodes = tree.nodes if tree is not None else {}
        for given in (given for stated in maps for given in (stated.get("names") or {}).values()):
            node = nodes.get(str(given))
            if node is not None:
                names.became.setdefault(str(given), NodeUtils.link_to(node))
        names.settle()

    def rebuild(
        self,
        manifest: Any,
        imported: List[Any],
        ambient_occlusion: bool = True,
        names: Optional[_LandedNames] = None,
        replays: Optional[Mapping[str, Any]] = None,
    ) -> None:
        """Build the manifest's materials, each in place of the plain one its faces
        arrived with, whose own properties it takes over (``Properties.carry``).

        An entry states a material as its source reads it (a ``ptk.MaterialReading``
        and what binds it, ``MaterialReading.entry``):
        its maps, and the values its shader holds beside them (``props``),
        which are set on the rebuilt shader (``MatManifest.kind_of``) wherever no map placed
        here feeds the socket (``MatManifest.set_values``). A material of
        values alone is rebuilt from them.
        Each map goes one of two ways (``MaterialReading.placement``). A map
        that shader takes through nodes (``MatManifest.builds``) is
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
        file left unwired, a map the shader has no input for. An entry
        that places nothing and states no value keeps the plain material
        (logged); one whose images could not be placed is built from its
        values, and warned of by name. Per-entry failures degrade, never
        abort the import.

        An entry takes the place of the material made of its own shader, and of no other,
        however like their names are: *names* says which that is (``_LandedNames.shaders``;
        by default the one *imported* wear under the entry's name).

        *ambient_occlusion*: ``False`` builds for a path-traced bake (mayatk's
        bridge bake template): without the AO multiply, and without the images
        that are not on disk, whose magenta would light the bake.

        *replays*: what each entry states otherwise as the scene plays, by its shader's name
        (``ptk.MaReading.replays``), keyed on the material built of it.
        """
        from blendertk.core_utils._core_utils import CoreUtils
        from blendertk.mat_utils._mat_utils import MatUtils
        from blendertk.env_utils.ma_file._replays import Replays
        from blendertk.env_utils.ma_file._settings import Settings
        from blendertk.mat_utils.mat_manifest import MatManifest
        from blendertk.node_utils.properties import Properties

        manifest = ptk.HandoffManifest.of(manifest)
        if manifest.unreadable or manifest.refused:
            why = manifest.refused or f"Texture manifest unreadable ({manifest.path})."
            self.logger.warning(f"{why} Keeping the plain materials.")
            return

        names = names or _LandedNames.as_named(imported)

        for entry in manifest.get(ptk.HandoffManifest.MATERIALS) or []:
            if not isinstance(entry, dict):
                continue
            node = str(entry.get("name") or "")  # its shader's own name in the file
            plain, name = names.shaders.get(node, (None, node or "?"))
            if plain is None:
                self.logger.warning(f"{name}: nothing that landed wears it.")
                continue
            try:
                for line in entry.get("unread") or ():
                    self.logger.info(f"{name}: not read at its source: {line}")
                shader = MatManifest.kind_of(entry)
                placed = ptk.MaterialReading.placement(entry, built=lambda stated: MatManifest.builds(shader, stated))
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
                if shader != MatManifest.PRINCIPLED:  # the one an engine builds: what the names of its files tell is built as stated
                    driven = {stated["channel"] for stated in maps}
                    told = [told for told in ptk.MaterialReading.named_maps(files) if told["channel"] not in driven]
                    files, maps = [], [*maps, *(told for told in told if MatManifest.builds(shader, told))]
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
                    material = MatUtils.create_mat(shader, name=name)
                if material is None:  # nothing placed -- keep the plain one
                    self.logger.warning(
                        f"{name}: no texture classified by filename and no map "
                        "stated in the manifest; keeping its plain color."
                    )
                    continue
                # Over whatever a named file put on that channel: the reading
                # is what the source held.
                replay = (replays or {}).get(node)
                seen = Settings.of_images(plain, [stated["channel"] for stated in maps])
                for why in MatManifest.wire(material, maps, replay.said if replay else (), seen) if maps else ():
                    self.logger.warning(f"{name}: {why}")
                if props:
                    # After the maps: a value is the shader's wherever none of
                    # them feeds its socket.
                    MatManifest.set_values(material, props)
                if "base_weight" in props and "base_weight" not in ptk.MaterialReading.moved_values(replay.said if replay else ()):
                    MatManifest.weigh(material, float(props["base_weight"]))
                if replay:
                    Replays.land(material, replay, MatManifest.player(material, replay.said), CoreUtils.bag_of)
                self._became(names, material, entry, maps, MatManifest.name_group(material, entry.get("group")))
                count = len(files) + len({m["file"] for m in maps})
                # What it was rebuilt from, for the log.
                built = " and ".join(
                    part
                    for part in (f"{count} file(s)" if count else "", "its values" if props else "")
                    if part
                )

                # Slot by slot, so each face keeps its own.
                slots = [slot for obj in imported for slot in getattr(obj, "material_slots", ()) if slot.material == plain]
                for slot in slots:
                    slot.material = material
                Properties.carry(plain, material)
                Settings.carry(plain, material)
                names.shaders[node] = material, name
                # Purge FIRST: the name is only free once the plain material holding it is gone.
                self._purge_orphans([plain])
                self._claim_material_name(material, name)
                self.logger.info(f"Rebuilt material {material.name} from {built} into {len(slots)} slot(s).")
            except Exception as e:
                self.logger.warning(f"Manifest entry {name} skipped: {e}")

    def _claim_material_name(self, material: Any, desired: str) -> None:
        """Rename *material* to *desired* once that name is free, else have it carry that.

        The rebuild is necessarily created while the plain material still
        owns the name, so Blender hands it the clash spelling ("M_x.001"); the
        plain one is purged moments later and the name falls free. Reclaiming it
        keeps the hand-off non-destructive -- downstream (a game engine, a
        material library, the next round-trip) binds by material NAME, and the
        suffix compounds on every re-import.

        Yields silently whenever the name is still taken, by a material the scene
        held before or by another of the file's: it goes home by the one it carries
        (``NodeUtils.keep_name``). Cosmetic and best-effort; the
        material is already correctly assigned either way. Mirror of the
        Maya-side ``_MaterialLanding._claim_material_name``.
        """
        try:
            import bpy
        except ImportError:
            return
        from blendertk.node_utils._node_utils import NodeUtils

        if not desired or material is None:
            return
        try:
            if desired not in bpy.data.materials:
                material.name = desired
            NodeUtils.keep_name(material, desired)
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
