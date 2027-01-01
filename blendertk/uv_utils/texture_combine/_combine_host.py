# !/usr/bin/python
# coding=utf-8
"""Texture Combine: Blender's half of a combine (mirror of mayatk).

What combines, at what scale, what is recorded and in what order the steps run
is host-free and lives once in pythontk (:class:`pythontk.TextureCombineBase`),
shared with mayatk's twin. :class:`BlenderCombineHost` answers what it asks of
the file. It sits with Texture Combine, the tool above every domain it reads:
the lightmap step reaches ``light_utils``, which ranks above ``uv_utils``.

Objects and materials travel by NAME (``bpy`` references go stale across an
undo), a material by its full one: a linked material may share its own with a
local one.
"""

import re
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np
import pythontk as ptk

from blendertk.core_utils._core_utils import CoreUtils
from blendertk.uv_utils.texture_transfer import TextureTransfer


class BlenderCombineHost(ptk.PureTextureCombineHost):
    """What :class:`pythontk.TextureCombineBase` asks of Blender (a
    :class:`pythontk.TextureCombineHost`).

    Blender keeps one UV per face corner, so the corners at one vertex with one UV
    are welded into a UV point first: the points and their islands are what Maya's
    UV ids and shells are.

    Without Blender (the panel loading Qt-only) there is no mesh and no record.
    """

    WORDS = {"uv_set": "UV map", "group": "parent", "scene": "file"}
    #: Corners whose UVs differ by less than this weld into one UV point.
    WELD_EPSILON = 1e-6
    #: The packer :class:`pythontk.UvCombine` packs with, as pip installs it.
    PACKAGES = {"xatlas": "xatlas"}
    #: What the file keeps of its combines (``TextureCombine.RECORDS``).
    SETS = ptk.RecordSpec(
        "texture_combine_sets",
        ptk.Scope.PRIVATE,
        1,
        owner="Texture Combine",
        description=(
            "texture combines: where in its source each spot of their maps was painted "
            "from, the source maps read, the settings and overrides"
        ),
        envelope=False,
        merge=ptk.SceneRecords.Merge.UNION,
        merge_key="id",
    )
    #: Which of its maps this scene wrote: an update writes over no other.
    WRITTEN, DRAWN = ptk.WriterRecord.specs(
        "texture_combine", "Texture Combine", "combined map"
    )

    # ------------------------------------------------------------ meshes
    @staticmethod
    def _object(obj):
        """*obj* (a name or an object) as a mesh object, or ``None``."""
        import bpy

        found = bpy.data.objects.get(obj) if isinstance(obj, str) else obj
        if found is None or getattr(found, "type", None) != "MESH":
            return None
        return found

    def resolve_meshes(self, objects) -> List[str]:
        """Empties and parents expand to the meshes beneath them, and every
        object using a mesh found (a linked duplicate) is included."""
        try:
            import bpy
        except ImportError:
            return []

        if objects is None:
            objects = CoreUtils.selected_objects()
        # One pass over the file for every mesh's users: the panel re-reads
        # the selection on every change.
        users: Dict[Any, List[str]] = {}
        for o in bpy.data.objects:
            if o.type == "MESH" and o.data is not None:
                users.setdefault(o.data.name_full, []).append(o.name)
        out: Dict[str, None] = {}
        for obj in ptk.make_iterable(objects):
            node = bpy.data.objects.get(obj) if isinstance(obj, str) else obj
            if node is None:
                continue
            for o in [node, *node.children_recursive]:
                if o.type == "MESH" and o.data is not None:
                    out.update(dict.fromkeys([o.name, *users[o.data.name_full]]))
        return list(out)

    def sharing(self, transform) -> List[str]:
        obj = self._object(transform)
        if obj is None or obj.data is None:
            return []
        # First one that wears the mesh's own materials: the others keep slots of theirs.
        apart = lambda o: any(slot.link == "OBJECT" for slot in o.material_slots)  # noqa: E731
        return [o.name for o in sorted(TextureTransfer._sharing(obj), key=apart)]

    def keyed(self, key: str) -> List[List[str]]:
        """*key* is a mesh's name."""
        import bpy

        mesh = bpy.data.meshes.get(key)
        # One no object uses (its objects were deleted) is no mesh here.
        users = [o.name for o in bpy.data.objects if o.data == mesh] if mesh else []
        return [users] if users else []

    def locked(self, transform) -> str:
        obj = self._object(transform)
        if obj.data.library is None:
            return ""
        return (
            f"{obj.name}: its mesh is linked from a library and cannot be edited; make "
            "it local to edit its UVs"
        )

    @classmethod
    def _weld(cls, loop_vert, loop_uv):
        """``(point of each corner, point uvs)`` -- the corners at one vertex
        with one UV are one point (Maya's UV id).

        Points are numbered by the first corner that reads them, never by
        their coordinates, so a layout moved island by island welds into the
        same points again: what lets a record keyed by point restore it.
        """
        q = np.round(loop_uv / cls.WELD_EPSILON).astype(np.int64)
        key = np.column_stack([loop_vert.astype(np.int64), q])
        _, first, inverse = np.unique(
            key, axis=0, return_index=True, return_inverse=True
        )
        order = np.argsort(first, kind="stable")
        rank = np.empty_like(order)
        rank[order] = np.arange(len(order))
        return rank[inverse.reshape(-1)], loop_uv[first[order]]

    @staticmethod
    def _loop_uvs(mesh, name: str) -> "np.ndarray":
        """``(corners, 2)`` float64 UVs of the UV map *name*."""
        return TextureTransfer._uv_layer_vectors(mesh, name).astype(np.float64)

    @classmethod
    def _corners(cls, obj, uv_set: str) -> "np.ndarray":
        """``(corners, 2)`` float64 UVs of *obj*'s UV map *uv_set*, whatever
        mode it is in."""
        if not obj.data.is_editmode:
            return cls._loop_uvs(obj.data, uv_set)
        # The mesh lags its edit, and gives no UV until that is left: a copy does.
        obj.update_from_editmode()
        uvs = cls._loop_uvs(obj.to_mesh(), uv_set)
        obj.to_mesh_clear()
        return uvs

    def layout(self, transform, uv_set: str):
        """Each corner is its own point."""
        uvs = self._corners(self._object(transform), uv_set)
        return uvs, np.arange(len(uvs))

    def read_mesh(self, transform, uv_set: Optional[str] = None) -> Dict[str, Any]:
        obj = self._object(transform)
        if obj is None:
            raise ValueError(f"{transform!r} is not a mesh object")
        mesh = obj.data
        if not uv_set or mesh.uv_layers.get(uv_set) is None:
            uv_set = TextureTransfer.auto_source_uv_set(obj)
        loop_uv = self._corners(obj, uv_set)
        if not len(loop_uv):
            raise ValueError(f"{obj.name}: no UVs in {uv_set!r}")
        counts = np.empty(len(mesh.polygons), dtype=np.int32)
        mesh.polygons.foreach_get("loop_total", counts)
        loop_vert = np.empty(len(mesh.loops), dtype=np.int32)
        mesh.loops.foreach_get("vertex_index", loop_vert)
        point_of_loop, uvs = self._weld(loop_vert, loop_uv)
        # Blender's own triangulation (what the transfer reads through).
        mesh.calc_loop_triangles()
        n_tri = len(mesh.loop_triangles)
        tri_loops = np.empty(n_tri * 3, dtype=np.int32)
        tri_face = np.empty(n_tri, dtype=np.int32)
        mesh.loop_triangles.foreach_get("loops", tri_loops)
        mesh.loop_triangles.foreach_get("polygon_index", tri_face)
        tri_loops = tri_loops.reshape(-1, 3)
        p = TextureTransfer._world_points(obj)[loop_vert[tri_loops]]
        names, face_mat = self.face_materials(obj)
        return {
            "uv_set": uv_set,
            "uvs": uvs,
            "uv_ids": point_of_loop,
            "shell_ids": ptk.UvCombine.islands(point_of_loop, counts, len(uvs)),
            "tri_corners": tri_loops,
            "tri_face": tri_face.astype(np.int64),
            "tri_area": 0.5
            * np.linalg.norm(np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]), axis=1),
            "materials": names,
            "face_material": np.asarray(face_mat, dtype=np.int64),
        }

    def leaf_name(self, node) -> str:
        """An object's name, a face component's object
        (``Cube.001.f[0:3]`` -> ``Cube.001``)."""
        return self._face_component(str(getattr(node, "name", node)))[0]

    def naming_path(self, node) -> str:
        """The parent chain, ``.001`` counters dropped: Blender's collision
        suffix, not part of what an object is called."""
        import bpy

        if isinstance(node, str):
            node = bpy.data.objects.get(node)
        chain = []
        while node is not None:
            chain.append(re.sub(r"\.\d+$", "", node.name))
            node = node.parent
        return "|" + "|".join(reversed(chain))

    # ------------------------------------------------- faces and materials
    @staticmethod
    def _face_component(component: str) -> Tuple[str, List[int]]:
        """``(object name, face ids)`` of ``<object>.f[3]`` / ``.f[0:9]``
        (an object name may itself hold a ``.``)."""
        node, sep, rest = str(component).rpartition(".f[")
        if not sep:
            return str(component), []
        body = rest.rstrip("]")
        try:
            if ":" in body:
                a, b = body.split(":", 1)
                return node, list(range(int(a), int(b) + 1))
            return node, [int(body)]
        except ValueError:
            return node, []

    def read_faces(self, components: Sequence[str]) -> Dict[str, List[int]]:
        out: Dict[str, List[int]] = {}
        for node, ids in map(self._face_component, components):
            if self._object(node) is not None:
                out.setdefault(node, []).extend(ids)
        return out

    def face_materials(self, transform) -> Tuple[List[str], "np.ndarray"]:
        materials, faces = TextureTransfer.face_materials(self._object(transform))
        return [m.name_full for m in materials], faces

    def differing(self, transforms) -> Dict[str, Tuple[List[str], "np.ndarray"]]:
        """Compared slot by slot: a face has one slot index, whichever object
        shows it."""
        out: Dict[str, Tuple[List[str], "np.ndarray"]] = {}
        looks: Dict[Any, Tuple[List[str], "np.ndarray"]] = {}
        first = None
        for transform in transforms:
            slots = tuple(slot.material for slot in self._object(transform).material_slots)
            first = slots if first is None else first
            if slots != first:
                if slots not in looks:
                    looks[slots] = self.face_materials(transform)
                out[transform] = looks[slots]
        return out

    def numbered(self) -> Dict[str, str]:
        import bpy

        stamp = TextureTransfer.LAYOUT_STAMP
        return {m.name_full: str(m[stamp]) for m in bpy.data.materials if m.get(stamp)}

    def readers(self, paths) -> Dict[str, Sequence[str]]:
        key, found = TextureTransfer._path_key, {}
        for path, materials in TextureTransfer._file_readers().items():
            found.setdefault(key(path), set()).update(materials)
        return {path: sorted(found[key(path)]) for path in paths if key(path) in found}

    def wearing(self, materials) -> Dict[str, List[str]]:
        import bpy

        wanted, out, used = set(materials), {}, {}
        for obj in bpy.data.objects if wanted else ():
            slots = {
                i: slot.material.name_full
                for i, slot in enumerate(obj.material_slots if obj.type == "MESH" else ())
                if slot.material is not None and slot.material.name_full in wanted
            }
            if slots and obj.data.name_full not in used:
                index = TextureTransfer._face_slots(obj.data)
                used[obj.data.name_full] = set(np.unique(index).tolist())
            for material in {m for i, m in slots.items() if i in used[obj.data.name_full]}:
                out.setdefault(material, []).append(obj.name)
        return out

    def away(self, materials) -> List[str]:
        """Those that something no run reaches wears: a node's field, a curve, a mesh no
        object shows. The file itself counts its users; a mesh that has none (what a
        join leaves) goes with the next save."""
        import bpy

        found = {TextureTransfer._material(name): name for name in materials}
        found.pop(None, None)
        users = bpy.data.user_map(subset=found.keys()) if found else {}
        meshes = {obj for obj in bpy.data.objects if obj.type == "MESH"} if found else set()
        shown = {obj.data for obj in meshes}

        def reached(user, material) -> bool:
            if user in meshes:  # its slot, not a modifier's field
                return any(slot.material == material for slot in user.material_slots)
            return user in shown or not user.users

        return [
            name
            for material, name in found.items()
            if not all(reached(user, material) for user in users.get(material, ()))
        ]

    def source_spec(self, material: str) -> Dict[str, Any]:
        spec = TextureTransfer.source_spec(TextureTransfer._material(material))
        return {**spec, "name": material}

    def has_material(self, material: str) -> bool:
        return TextureTransfer._material(material) is not None

    def same_material(self, source: Mapping[str, Any]) -> bool:
        """A set keeps each local source by a fake user (:meth:`keep`), which a new one
        that takes its name has not."""
        found = TextureTransfer._material(source["name"])
        return found.library is not None or found.use_fake_user

    @staticmethod
    def _images(paths) -> Dict[str, List[Any]]:
        """``{path: the images of the file that read it}`` for *paths*."""
        import bpy
        from blendertk.mat_utils._mat_utils import _MatUtilsInternal

        wanted, found = {TextureTransfer._path_key(path): path for path in paths}, {}
        for image in bpy.data.images:
            path = wanted.get(TextureTransfer._path_key(_MatUtilsInternal._abspath(image) or "."))
            if path:
                found.setdefault(path, []).append(image)
        return found

    def placed(self, material: str) -> List[str]:
        return TextureTransfer._placed_maps([TextureTransfer._material(material)])

    def unsaved(self, paths) -> List[str]:
        return [path for path, on in self._images(paths).items() if any(i.is_dirty for i in on)]

    def kept(self, material: str) -> bool:
        found = TextureTransfer._material(material)
        return found is not None and found.use_fake_user

    def busy(self, path: str) -> bool:
        """Packed, or read by a light, a world, a node group. An editor that shows it
        does not count."""
        import bpy

        images = {image for on in self._images([path]).values() for image in on}
        users = bpy.data.user_map(subset=images) if images else {}
        ours = (bpy.types.Material, bpy.types.Screen)
        return any(image.packed_file for image in images) or any(
            not isinstance(user, ours) for on in users.values() for user in on
        )

    def rename_material(self, material: str, name: str) -> str:
        found = TextureTransfer._material(material)
        found.name = name
        return found.name_full

    def delete_material(self, material: str) -> None:
        import bpy

        bpy.data.materials.remove(TextureTransfer._material(material))

    def assign_faces(self, transforms, faces, own=False) -> None:
        """Each material in a slot (a new one when none holds it), and the slots this
        empties of faces taken off: an FBX ships every slot an object carries, and one
        would ride the deliverable as a material nothing shows. A slot no face wore
        before is a person's, and stays."""
        objects = [self._object(name) for name in transforms]
        mesh = objects[0].data
        before = np.unique(TextureTransfer._face_slots(mesh))
        TextureTransfer._wear(
            objects,
            [(TextureTransfer._material(name), ids) for name, ids in faces.items()],
            own=own,
        )
        emptied = np.setdiff1d(before, TextureTransfer._face_slots(mesh)).tolist()
        with TextureTransfer._own_slots(objects[0]) as slots:
            # pop remaps the face indices above; walking down keeps the lower ones.
            for i in reversed([i for i in emptied if i < len(mesh.materials)]):
                for held in slots:
                    held.pop(i)
                mesh.materials.pop(index=i)

    def keep(self, materials: Sequence[str]) -> List[str]:
        """Give those without one a fake user: a .blend drops orphans on save, and
        one worn elsewhere now may be none by then. A linked one its library
        alone saves."""
        kept: List[str] = []
        for name in materials:
            mat = TextureTransfer._material(name)
            if mat is not None and mat.library is None and not mat.use_fake_user:
                mat.use_fake_user = True
                kept.append(name)
        return kept

    def release(self, materials: Sequence[str]) -> None:
        """Take the fake user :meth:`keep` gave *materials* back."""
        for name in materials:
            mat = TextureTransfer._material(name)
            if mat is not None and mat.use_fake_user:
                mat.use_fake_user = False

    # ------------------------------------------------------------ the layout
    @staticmethod
    def _set_loop_uvs(layer, values) -> None:
        buf = np.ascontiguousarray(values, dtype=np.float32).reshape(-1)
        layer.uv.foreach_set("vector", buf)

    def write_layout(self, transform, uv_set, layout) -> None:
        """Each corner its point's UV."""
        uvs, ids = layout
        mesh = self._object(transform).data
        self._set_loop_uvs(mesh.uv_layers[uv_set], np.asarray(uvs)[ids])
        mesh.update()

    # --------------------------------------------------------------- the run
    def editing(self, objects):
        """Object Mode: a mesh's data is stale, and read-only, in Edit Mode."""
        return CoreUtils._in_object_mode((objects,))

    def undo_chunk(self, name: str):
        return CoreUtils.undo_chunk(name)

    def require_packer(self) -> None:
        """Blender bundles numpy but not xatlas (the packer ``ptk.UvPack``
        drives): provisioned into its Python on first use."""
        CoreUtils.ensure_packages(self.PACKAGES)

    def texture_transfer(self, level: int) -> TextureTransfer:
        return TextureTransfer(log_level=level)

    @classmethod
    def _channel(cls, released: bool) -> "ptk.RecordSpec":
        """The record, on the file's private data node (never exported)."""
        return ptk.SceneRecords.TEXTURE_COMBINE if released else cls.SETS

    def load_records(self, released: bool = False) -> Any:
        try:
            import bpy  # noqa: F401
        except ImportError:
            return None
        from blendertk.node_utils.data_nodes import DataNodes

        return self._channel(released).load(DataNodes)

    def save_records(self, data: Any, released: bool = False) -> None:
        from blendertk.node_utils.data_nodes import DataNodes

        self._channel(released).save(DataNodes, data)

    def written(self) -> "ptk.WriterRecord":
        from blendertk.node_utils.data_nodes import DataNodes

        return ptk.WriterRecord(DataNodes, self.WRITTEN, self.DRAWN)

    # ------------------------------------------------------------- lightmaps
    # Read and written through bpy: Blender's Python has no OpenCV with EXR.
    def lightmap_records(self):
        from blendertk.light_utils.lightmap_baker.lightmap_records import (
            LightmapRecords,
        )

        return LightmapRecords

    def pending_files(self) -> "ptk.PendingFiles":
        return self.lightmap_records()._pending()

    @staticmethod
    def _baker():
        from blendertk.light_utils.lightmap_baker.lightmap_baker import (
            LightmapBaker,
        )

        return LightmapBaker

    def lightmap_uvs(self, transform: str, uv_set: Optional[str]):
        from blendertk.uv_utils._uv_utils import UvUtils

        obj = self._object(transform)
        if obj is None:
            return None
        uv_set = uv_set or UvUtils.find_lightmap_uv_set(obj)
        if not uv_set or obj.data.uv_layers.get(uv_set) is None:
            return None
        return self._loop_uvs(obj.data, uv_set)

    def read_lightmap(self, path: str):
        return self._baker()._read_exr_top_down(path)

    def write_lightmap(self, staging, crop, source: str) -> str:
        """An EXR whatever the *source* is: the one format the baker writes."""
        out = staging.path(extension=".exr")
        self._baker()._write_lightmap_exr(out, np.flipud(crop))  # bpy: bottom-up
        return out

    def pack_lightmaps(self, crops, regions, output_dir: str, resolution: int):
        baker = self._baker()(resolution=resolution)
        packed = baker.pack_atlas(crops, output_dir=output_dir, regions=regions)
        return packed, baker.commit_lightmap
