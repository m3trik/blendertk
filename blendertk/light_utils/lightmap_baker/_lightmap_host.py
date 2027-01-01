# !/usr/bin/python
# coding=utf-8
"""Blender under ``ptk.LightmapRecordsBase`` and ``ptk.LightmapBakerBase``: how its file
keeps a lightmap's marker, and what of it a bake reads."""

import contextlib
import functools
import hashlib
import json
import os
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Sequence, Set, Tuple

import pythontk as ptk

from blendertk.uv_utils._uv_utils import LIGHTMAP_UV_SET, UvUtils

if TYPE_CHECKING:
    import numpy as np


class BlenderLightmapHost(ptk.PureLightmapHost):
    """What the lightmap records ask of Blender (``ptk.LightmapHost``): a node is an
    object datablock, its name in the records its own, unique in the file. The marker is
    a custom property of the object. Imports without ``bpy``."""

    UV_SET: str = LIGHTMAP_UV_SET
    MARKER: str = ptk.LightmapRecordsBase.LIGHTMAP_INFO_ATTR

    # ------------------------------------------------------------------ scene
    def store(self):
        from blendertk.node_utils.data_nodes import DataNodes

        return DataNodes

    def publish(self, spec, record, taken_back=()) -> Optional[str]:
        from blendertk.env_utils.fbx_utils import FbxUtils

        return FbxUtils.publish_authored(
            {spec: record}, taken_back={spec: taken_back}
        ).published(spec)

    def undo_step(self, label: str, own: bool = True):
        """A step of its own, for a raw ``bpy.data`` edit pushes none; else the
        caller's step takes the edits, and a second one here would split them."""
        from blendertk.core_utils._core_utils import CoreUtils

        return CoreUtils.undo_chunk(label) if own else contextlib.nullcontext()

    def at_rest(self):
        from blendertk.xform_utils._xform_utils import XformUtils

        return XformUtils.at_rest()

    def framed_probe(self, probe, unit=None) -> Tuple[Dict[str, Any], float]:
        """As it is: a probe is captured in glTF's axes. Its unit is the one the WRITER
        gives the file, else the scene's NOW -- never the bake's: a Blender unit's numbers
        do not change with the scale, and a centimeter bake exported in meters stood its
        probe 100x too near."""
        from blendertk.core_utils.units import Units

        meters = functools.partial(Units.metres_per, "internal")
        return dict(probe), unit(meters) if unit else meters()

    # ------------------------------------------------------------------ nodes
    def node(self, obj) -> Optional[Any]:
        import bpy

        return bpy.data.objects.get(obj) if isinstance(obj, str) else obj

    def name(self, node) -> str:
        return node.name

    def names(self) -> List[str]:
        import bpy

        return [o.name for o in bpy.data.objects]

    def selected(self) -> List[Any]:
        from blendertk.core_utils._core_utils import CoreUtils

        return CoreUtils.selected_objects()

    def meshes_under(self, objects=None) -> List[str]:
        from blendertk.mat_utils.texture_baker import TextureBaker

        return [o.name for o in TextureBaker.resolve_meshes(objects, descendants=True)]

    def hierarchy(self, node) -> List[str]:
        """Walked, never split from a joined path: a Blender name may hold a ``|``. A
        linked object that shares its name is written under another
        (``DataNodes.written_name``)."""
        written = self.store().written_name
        chain: List[str] = []
        while node is not None:
            chain.append(written(node))
            node = node.parent
        return chain[::-1]

    def beneath(self, items, objects) -> List[Any]:
        import bpy

        asked = list(objects)
        names = {o for o in asked if isinstance(o, str)}
        roots = [o for o in asked if o and not isinstance(o, str)]
        roots += [o for o in bpy.data.objects if o.name in names] if names else []
        held = {o for root in roots for o in (root, *root.children_recursive)}
        held |= {o.name for o in held}
        return [item for item in items if item in held]

    def referenced(self, items) -> Dict[Any, bool]:
        """Linked, its marker its library's to write, or a library override, which this
        file writes."""
        nodes = {item: self.node(item) for item in items}
        return {
            item: o.library is None
            for item, o in nodes.items()
            if o is not None and (o.library or o.override_library)
        }

    # ---------------------------------------------------------------- markers
    def markers(self, objects=None) -> List[Tuple[Any, str]]:
        import bpy

        held = [o for o in bpy.data.objects if self.MARKER in o]
        if objects is not None:
            held = self.beneath(held, objects)
        return [(o, o[self.MARKER]) for o in sorted(held, key=lambda o: o.name)]

    def marker(self, obj) -> Optional[Tuple[Any, str]]:
        node = self.node(obj)
        return (node, node[self.MARKER]) if node is not None and self.MARKER in node else None

    def write_marker(self, holder, text: str) -> None:
        self.node(holder)[self.MARKER] = text

    def unmark(self, node) -> List[str]:
        del node[self.MARKER]
        return [node.name]

    # ------------------------------------------------------------- UVs, light
    def uv_sets(self, node) -> Optional[List[str]]:
        layers = getattr(getattr(node, "data", None), "uv_layers", None)
        return None if layers is None else [layer.name for layer in layers]

    def lightmap_set(self, node) -> Optional[str]:
        return UvUtils.find_lightmap_uv_set(node)

    def scale_uvs(self, node, uv_set: str, rect: Sequence[float], invert: bool = False) -> None:
        import numpy as np

        sx, sy, ox, oy = (float(v) for v in rect)
        node = self.node(node)
        layer = node.data.uv_layers.get(uv_set)
        if layer is None:
            raise RuntimeError(f"no lightmap UV set '{uv_set}'")
        buf = np.empty(len(layer.data) * 2, dtype=np.float32)
        layer.data.foreach_get("uv", buf)
        uv = buf.reshape(-1, 2)
        if invert:
            uv[:, 0] = (uv[:, 0] - ox) / sx
            uv[:, 1] = (uv[:, 1] - oy) / sy
        else:
            uv[:, 0] = uv[:, 0] * sx + ox
            uv[:, 1] = uv[:, 1] * sy + oy
        layer.data.foreach_set("uv", buf)
        node.data.update()

    def primary_material(self, obj) -> Optional[str]:
        """The name of the material most faces of *obj* use; a single-slot object's
        wins outright."""
        slots = getattr(obj, "material_slots", None)
        if not slots:
            return None
        mats = [s.material for s in slots]
        named = [m for m in mats if m is not None]
        if not named:
            return None
        if len(mats) == 1:
            return mats[0].name
        import numpy as np

        # One bulk read (every participant passes here at each commit): faces
        # per slot, a tie going to the material whose first face comes first.
        polygons = obj.data.polygons
        indices = np.empty(len(polygons), dtype=np.int64)
        polygons.foreach_get("material_index", indices)
        slots, first, per_slot = np.unique(
            indices, return_index=True, return_counts=True
        )
        counts: Dict[str, int] = {}
        for _first, slot, count in sorted(zip(first, slots, per_slot)):
            if 0 <= slot < len(mats) and mats[slot] is not None:
                name = mats[slot].name
                counts[name] = counts.get(name, 0) + int(count)
        return max(counts, key=counts.get) if counts else named[0].name

    def _meant(self, objects) -> List[str]:
        """The names of *objects*, less a linked one whose name is an object's of this
        file (:meth:`node`): the bake would take the one for the other."""
        return [o.name for o in objects if o.library is None or self.node(o.name) is o]

    def excluded(self) -> Set[str]:
        from blendertk.mat_utils.bake_sets import LightmapExcludeSet

        return set(self._meant(LightmapExcludeSet.meshes()))

    def isolated(self) -> List[Tuple[List[str], List[str]]]:
        from blendertk.mat_utils.bake_sets import LightmapIsolateSet

        groups = LightmapIsolateSet.groups()
        return [
            (self._meant(group), self._meant(carried))
            for group, carried in zip(groups, LightmapIsolateSet.carried_by(groups))
        ]

    def moving(self, names) -> Set[str]:
        from blendertk.xform_utils._xform_utils import XformUtils

        return set(XformUtils.moving(names))

    def states(self, names) -> Dict[str, Optional[Dict[str, Any]]]:
        from blendertk.core_utils._core_utils import CoreUtils
        from blendertk.light_utils.lightmap_baker.lightmap_baker import LightmapBaker
        from blendertk.xform_utils._xform_utils import XformUtils

        rendered = LightmapBaker._rendered_collections()
        with XformUtils.at_rest():  # as the bake rendered it
            # The window's layer, as the bake renders: windowless, the context's
            # depsgraph is the default layer's and skips what is excluded there.
            depsgraph = CoreUtils._evaluated_depsgraph()
            return {name: self._state(self.node(name), rendered, depsgraph) for name in names}

    def _state(self, obj, rendered, depsgraph) -> Optional[Dict[str, Any]]:
        """*obj*'s state, or ``None`` when it has no mesh.

        Read off the EVALUATED mesh (what Cycles renders: its modifiers applied, in
        *depsgraph*) through ``foreach_get``: the object-space points and the polygons'
        vertex loops (``ptk.BakeBaseline.signature``), the world box of those points under
        ``matrix_world``, and the lightmap UV layer's loop UVs -- one id per distinct
        (vertex, uv), Blender's twin of Maya's shared UV ids. ``matrix_world`` column by
        column, its translation at ``[12:15]`` (``ptk.BakeBaseline``'s order). Its
        ``rendered`` is whether Cycles renders it into the OTHER objects' passes, by the
        *rendered* collections (``LightmapBaker._renders``): one hidden from the render
        shades nothing."""
        import numpy as np

        from blendertk.light_utils.lightmap_baker.lightmap_baker import LightmapBaker

        if obj is None or obj.type != "MESH":
            return None
        evaluated = mesh = None
        try:
            evaluated = obj.evaluated_get(depsgraph)
            mesh = evaluated.to_mesh()
            n_verts, n_loops = len(mesh.vertices), len(mesh.loops)
            points = np.empty(n_verts * 3, dtype=np.float32)
            mesh.vertices.foreach_get("co", points)
            points = points.astype(np.float64).reshape(-1, 3)
            counts = np.empty(len(mesh.polygons), dtype=np.int64)
            mesh.polygons.foreach_get("loop_total", counts)
            verts = np.empty(n_loops, dtype=np.int64)
            mesh.loops.foreach_get("vertex_index", verts)
            m = np.array(obj.matrix_world, dtype=np.float64)
            matrix = [float(v) for v in m.T.reshape(-1)]  # column by column
            world = points @ m[:3, :3].T + m[:3, 3]
            layout = None
            layer = mesh.uv_layers.get(self.lightmap_set(obj) or self.UV_SET)
            if layer is not None and n_loops:
                uv = np.empty(n_loops * 2, dtype=np.float32)
                layer.data.foreach_get("uv", uv)
                keys = np.column_stack([verts, uv.reshape(-1, 2).view(np.int32)])
                _unique, first, ids = np.unique(
                    keys, axis=0, return_index=True, return_inverse=True
                )
                layout = ptk.BakeBaseline.signature(
                    uv.astype(np.float64).reshape(-1, 2)[first],
                    counts,
                    ids.reshape(-1),
                    dims=2,
                )
            slots = [s.material.name if s.material else "" for s in obj.material_slots]
            indices = np.zeros(len(mesh.polygons), dtype=np.int64)
            mesh.polygons.foreach_get("material_index", indices)
            materials = hashlib.blake2b(digest_size=16)
            materials.update(json.dumps(slots).encode("utf-8"))
            materials.update(indices.astype("<i8").tobytes())
            return {
                "matrix": matrix,
                "bbox": [world.min(axis=0).tolist(), world.max(axis=0).tolist()]
                if len(world)
                else None,
                "geometry": ptk.BakeBaseline.signature(points, counts, verts),
                "layout": layout,
                "materials": materials.hexdigest(),
                "group": self.primary_material(obj) or "",
                "rendered": bool(LightmapBaker._renders(obj, rendered)),
            }
        except Exception as error:  # a participant unread is gone, never a raise
            self._logger().debug("Lightmap baseline: %s not read (%s).", obj.name, error)
            return None
        finally:
            if evaluated is not None and mesh is not None:
                evaluated.to_mesh_clear()

    # ------------------------------------------------------------------ files
    def modules(self, node) -> List[Any]:
        """The library *node* comes from, then the ones that linked it (``parent``): its
        own when linked, its reference's when it is a library override."""
        library = getattr(node, "library", None)
        if library is None:
            reference = getattr(getattr(node, "override_library", None), "reference", None)
            library = getattr(reference, "library", None)
        found: List[Any] = []
        while library is not None:
            found.append(library)
            library = library.parent
        return found

    def module_folders(self, module) -> Dict[str, str]:
        """Off ITS scene data, where a library baked in its own file records its maps,
        spelled from the LIBRARY's project. One linked read per library file and mtime
        (``DataNodes._library_scene_values``), which leaves nothing behind."""
        import bpy

        store, spec = self.store(), ptk.SceneRecords.LIGHTMAP_DIRS
        try:
            raw = store._library_scene_values(module).get(spec.key)
        except Exception:  # noqa: BLE001 - an unreadable library resolves as none
            self._logger().debug("No folder record read from %s.", module, exc_info=True)
            return {}
        data = spec.decode(raw, {}) if isinstance(raw, str) else {}
        if not isinstance(data, dict):
            return {}
        # From THIS file, a library linked through another included: Blender re-spells an
        # indirect library's path from the host (measured 5.1), so ``library=library.parent``
        # would name a file that is not there.
        base = store.project_root_of(bpy.path.abspath(module.filepath))
        folders: Dict[str, str] = {}
        for key, folder in data.items():
            folder = str(folder or "")
            if not folder:
                continue
            if folder.startswith("//"):  # before the rule: the library's own folder
                folder = os.path.dirname(
                    bpy.path.abspath(folder.rstrip("/") + "/_", library=module)
                )
            folders[str(key)] = ptk.FileUtils.resolve_portable_path(folder, base)
        return folders

    def portable(self, folder: str, project: Optional[str]) -> str:
        """An absolute UNC share keeps its two leading backslashes
        (``ptk.FileUtils.format_path``): spelled ``//server/share`` it reads as relative
        to the .blend wherever ``bpy.path.abspath`` meets it."""
        spelled = super().portable(folder, project)
        return ptk.FileUtils.format_path(folder) if spelled.startswith("//") else spelled

    def resolved(self, folder: str, name: str) -> str:
        """From the file's own project. A ``//`` spelling written before that rule is
        .blend-relative, and is read the way an image path is (``bpy.path.abspath``) --
        unless only a UNC share of that spelling exists, which ``//server/share`` also
        is."""
        import bpy

        if not folder:
            return ""
        if not folder.startswith("//"):
            return ptk.FileUtils.format_path(os.path.normpath(super().resolved(folder, name)))
        joined = os.path.join(folder, name or "_")
        try:
            resolved = bpy.path.abspath(joined)
        except Exception:
            resolved = joined
        blend_relative = os.path.dirname(os.path.normpath(resolved))
        if not os.path.isdir(blend_relative) and os.path.isdir(folder):
            return ptk.FileUtils.format_path(folder)  # a UNC share after all
        return ptk.FileUtils.format_path(blend_relative)

    def texture_dirs(self) -> List[str]:
        """The workspace's texture folder and the .blend's own folder."""
        from blendertk.env_utils._env_utils import EnvUtils

        return list(EnvUtils.texture_search_dirs())

    def output_dir(self, subdir: str) -> str:
        from blendertk.mat_utils.texture_baker import TextureBaker

        return TextureBaker.default_output_dir(subdir)

    def walk_root(self) -> str:
        from blendertk.env_utils._env_utils import EnvUtils

        return EnvUtils.source_images_dir() or ""

    def copy_files(self, sources, folder: str, mode: str, progress=None) -> List[Tuple[str, str]]:
        """The Texture Path Editor's collision policy: identical bytes reused, a
        different file skipped."""
        from blendertk.mat_utils._mat_utils import _MatUtilsInternal

        return _MatUtilsInternal._copy_files(sources, folder, mode, progress)

    def saved_project(self, target: str) -> Optional[str]:
        """The target's: the save's re-spelling ran first
        (``DataNodes._rebase_before_save``), and moves nothing without one."""
        store = self.store()
        return store.project_root_of(target) or store.project_root()

    def keep_retiring(self, paths) -> None:
        """A Save Copy is a fork here too (``save_pre`` cannot tell them apart) and leaves
        the open file as it was: held for ``save_post``, which hands them back for the open
        file's next save when it did not move, and drops them when it did
        (``DataNodes._restore_after_copy``)."""
        self.store().hold_retiring(paths)

    def read_map(self, path: str) -> "np.ndarray":
        """Through Blender, which ships no cv2."""
        import numpy as np

        from blendertk.core_utils._core_utils import CoreUtils
        from blendertk.light_utils.lightmap_baker.lightmap_baker import LightmapBaker

        CoreUtils.ensure_image_deps()  # what a resample does with it needs them
        img = np.asarray(LightmapBaker._read_exr_top_down(path), dtype=np.float32)
        return img[..., :3] if img.shape[2] >= 3 else np.repeat(img[..., :1], 3, 2)

    def write_map(self, path: str, texels: "np.ndarray") -> None:
        import numpy as np

        from blendertk.light_utils.lightmap_baker.lightmap_baker import LightmapBaker

        LightmapBaker._write_lightmap_exr(path, np.flipud(texels))  # bpy: bottom-up

    @staticmethod
    def _logger():
        """The records' log, which a panel shows."""
        from blendertk.light_utils.lightmap_baker.lightmap_records import LightmapRecords

        return LightmapRecords.logger

    # --------------------------------------------------------------- transfer
    def transfer(self):
        from blendertk.uv_utils.texture_transfer import TextureTransfer

        return TextureTransfer

    def give_layout(self, source, uv_set: str, target) -> Optional[str]:
        layout = UvUtils.export_uv_layout([source], uv_set=uv_set).get(source.name)
        if not layout:
            return None
        return UvUtils.apply_uv_layout({target.name: layout}, quiet=True).get(target.name)
