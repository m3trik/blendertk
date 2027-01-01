# !/usr/bin/python
# coding=utf-8
"""Transfer a mesh's textures from one UV layout to another -- no rays, no bake.

Blender twin of :mod:`mayatk.uv_utils.texture_transfer` (name + behavior):
the adapter over :class:`pythontk.UvTransfer`. The engine does the texel
remap; this module supplies what only the host knows -- the triangle
correspondence between the two layouts (``Mesh.loop_triangles``, face-corner
UVs on both sides, so seams and concave faces are handled), which source
material each triangle wears, the maps (or constants) those materials carry,
and where the results go.

Two forms, one code path:

* **mesh -> mesh** -- a source mesh and a target mesh of identical topology
  (the same model re-unwrapped / re-packed, a material consolidation). Pairing
  is by matching object name, else by order. A target JOINED from several
  sources (Object > Join, then re-unwrapped) reads them all: the sources join
  end to end in the order the join left them (:meth:`pair_sources`).
* **UV map -> UV map** on ONE mesh (``source=None``, ``source_uv_set=...``).

Outputs are written per target LAYOUT -- the targets' faces grouped by
overlap (:meth:`pythontk.UvTransfer.layout_jobs`), whatever their UV maps are
called or the targets wear -- one image per channel, sampled from whichever
source material each triangle wears; a source with no map for a channel
contributes its Principled BSDF constant. Every map is the same resample; a
normal map's XY also turn with any island the target layout rotates or
mirrors, read off the two layouts alone -- where a target stands never enters
it, and this is never a normal-map BAKE (mirror of mayatk).

A committed LIGHTMAP is not a material map and travels on its own pass,
:meth:`LightmapRecords.transfer_lightmaps` (built on this module's pairing):
rebound to the same map when the target's lightmap layout is the source's,
resampled into the target's layout otherwise, and committed on the target
either way.

Deliberately NOT part of the Marmoset bridge (a high->low ray-cast bake); the
bridge only warns when its source and target are coincident, because that job
belongs here.
"""

import contextlib
import os
from collections import Counter
from operator import itemgetter
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import pythontk as ptk

try:
    import numpy as np
except ImportError:  # pragma: no cover
    np = None


class _PairingHost(ptk.PureMeshPairingHost):
    """What :class:`pythontk.MeshPairing` asks of Blender's meshes (a
    :class:`pythontk.MeshPairingHost`); a mesh is its object. Mirror of
    mayatk's."""

    JOINED = "joined"  # Object > Join

    def topology(self, mesh) -> Tuple["np.ndarray", "np.ndarray", "np.ndarray"]:
        o = _TextureTransferInternal._mesh(mesh)
        counts = np.empty(len(o.data.polygons), dtype=np.int32)
        o.data.polygons.foreach_get("loop_total", counts)
        verts = np.empty(len(o.data.loops), dtype=np.int32)
        o.data.loops.foreach_get("vertex_index", verts)
        return counts, verts, _TextureTransferInternal._world_points(o)

    def face_count(self, mesh) -> int:
        return len(_TextureTransferInternal._mesh(mesh).data.polygons)

    def label(self, mesh) -> str:
        return _TextureTransferInternal._obj(mesh).name

    def pair_by_name(self, targets: Sequence, sources: Sequence) -> Dict[Any, Any]:
        """Target -> source, by matching object name; leftovers by order."""
        by_name = {s.name: s for s in sources}
        pairs: Dict[Any, Any] = {}
        rest_t: List[Any] = []
        used = set()
        for t in targets:
            s = by_name.get(t.name)
            if s is not None and s.name not in used and s is not t:
                pairs[t] = s
                used.add(s.name)
            else:
                rest_t.append(t)
        rest_s = [s for s in sources if s.name not in used]
        if len(rest_t) != len(rest_s):
            raise ValueError(
                f"cannot pair {len(rest_t)} target(s) with {len(rest_s)} "
                "source(s): give them matching names or equal counts"
            )
        pairs.update(zip(rest_t, rest_s))
        return pairs

    def mesh(self, given):
        return TextureTransfer._mesh(given)

    def correspondence(self, target, source, **uv_sets) -> Dict[str, Any]:
        return TextureTransfer.correspondence(target, source, **uv_sets)

    def face_materials(self, mesh) -> Tuple[List[Any], "np.ndarray"]:
        return TextureTransfer.face_materials(mesh)

    def source_spec(self, material) -> Dict[str, Any]:
        return TextureTransfer.source_spec(material)


class _TextureTransferInternal:
    """Host-side helpers: correspondence, material lookup. A mesh given
    as several is read through ``_parts``, :class:`pythontk.MeshPairing`'s."""

    # ------------------------------------------------------------ meshes
    @staticmethod
    def _obj(o):
        import bpy

        if isinstance(o, str):
            found = bpy.data.objects.get(o)
            if found is None:
                raise ValueError(f"no object named {o!r}")
            return found
        return o

    @classmethod
    def _mesh(cls, o):
        o = cls._obj(o)
        if getattr(o, "type", None) != "MESH":
            raise ValueError(f"{getattr(o, 'name', o)!r} is not a mesh")
        return o

    @staticmethod
    def _uv_layer_vectors(mesh, name: str) -> "np.ndarray":
        """``(loops, 2)`` float array of the named UV map, per face corner."""
        layer = mesh.uv_layers.get(name)
        if layer is None:
            raise ValueError(f"mesh {mesh.name!r} has no UV map {name!r}")
        n = len(mesh.loops)
        buf = np.empty(n * 2, dtype=np.float32)
        layer.uv.foreach_get("vector", buf)
        return buf.reshape(-1, 2).astype(float)

    @staticmethod
    def _world_points(o) -> "np.ndarray":
        n = len(o.data.vertices)
        buf = np.empty(n * 3, dtype=np.float32)
        o.data.vertices.foreach_get("co", buf)
        pts = buf.reshape(-1, 3).astype(float)
        m = np.array(o.matrix_world, dtype=float)
        return pts @ m[:3, :3].T + m[:3, 3]

    @classmethod
    def auto_source_uv_set(cls, obj) -> str:
        """The UV map *obj*'s materials actually sample their textures through.

        An Image Texture node reads the UV Map node wired into its Vector input
        when there is one, else the mesh's *active render* map -- that binding
        is the ground truth for "which layout were these maps painted for", so
        Auto reads it (mirror of mayatk's ``uvLink`` lookup). Falls back to the
        active map.
        """
        o = cls._mesh(obj)
        mesh = o.data
        names = [uv.name for uv in mesh.uv_layers]
        if not names:
            raise ValueError(f"{o.name} has no UV maps")
        render = next((uv.name for uv in mesh.uv_layers if uv.active_render), None)
        from blendertk.mat_utils._mat_utils import MatUtils

        for slot in o.material_slots:
            tree = MatUtils.get_node_tree(slot.material)
            if tree is None:
                continue
            for node in tree.nodes:
                if node.type != "TEX_IMAGE" or node.image is None:
                    continue
                vec = node.inputs.get("Vector")
                if vec is not None and vec.is_linked:
                    up = vec.links[0].from_node
                    if up.type == "UVMAP" and up.uv_map in names:
                        return up.uv_map
                    continue  # some other mapping: no UV-map claim
                if render:
                    return render
        return (mesh.uv_layers.active.name if mesh.uv_layers.active else None) or names[
            0
        ]

    @classmethod
    def correspondence(
        cls,
        target,
        source=None,
        *,
        source_uv_set: Optional[str] = None,
        target_uv_set: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Per-triangle ``(src_uv, dst_uv, face)`` for *target* vs *source*.

        Triangulates the TARGET once (``Mesh.loop_triangles`` -- Blender's own
        triangulation, indexed by face corner, purely topological) and reads
        both layouts through it, so seams are honored and the two arrays
        correspond row for row.

        *source* may be a tuple of meshes the target was joined from, in join
        order (:meth:`pair_sources`): their face corners join end to end
        exactly as the target's do, each read through its own UV map.

        Returns:
            ``{"src_tris", "dst_tris", "faces", "dropped"}`` as the mayatk twin.
        """
        tgt = cls._mesh(target)
        tm = tgt.data
        srcs = (
            [cls._mesh(p).data for p in cls._parts(source)]
            if source is not None
            else [tm]
        )
        if source is not None:
            src_sets = [
                source_uv_set
                or (sm.uv_layers.active.name if sm.uv_layers.active else None)
                for sm in srcs
            ]
            dst_set = target_uv_set or (
                tm.uv_layers.active.name if tm.uv_layers.active else None
            )
        else:
            # Same mesh: the SOURCE is whichever map the textures are sampled
            # through (where the maps were painted), the target the other one.
            src_set = source_uv_set or cls.auto_source_uv_set(tgt)
            dst_set = target_uv_set or next(
                (uv.name for uv in tm.uv_layers if uv.name != src_set), src_set
            )
            src_sets = [src_set]
            if src_set == dst_set:
                raise ValueError(
                    "UV map -> UV map transfer needs two different maps "
                    f"(both are {dst_set!r})"
                )
        if not dst_set:
            raise ValueError(f"target {tgt.name!r} has no UV map")
        if not all(src_sets):
            raise ValueError("a source mesh has no UV map")
        if sum(len(sm.loops) for sm in srcs) != len(tm.loops):
            raise ValueError("source and target face-corner counts differ")

        tm.calc_loop_triangles()
        n_tri = len(tm.loop_triangles)
        loops = np.empty(n_tri * 3, dtype=np.int32)
        faces = np.empty(n_tri, dtype=np.int32)
        tm.loop_triangles.foreach_get("loops", loops)
        tm.loop_triangles.foreach_get("polygon_index", faces)
        loops = loops.reshape(-1, 3)

        d_uv = cls._uv_layer_vectors(tm, dst_set)
        s_uv = np.concatenate(
            [cls._uv_layer_vectors(sm, s) for sm, s in zip(srcs, src_sets)]
        )
        return {
            "src_tris": s_uv[loops],
            "dst_tris": d_uv[loops],
            "faces": faces.astype(np.int64),
            "dropped": 0,  # Blender UV maps are total over the mesh's corners
            "target_uv_set": dst_set,
        }

    # --------------------------------------------------------- materials
    @staticmethod
    def _face_slots(mesh) -> "np.ndarray":
        """The slot index of each face of *mesh*, read as the one attribute it is:
        face by face takes ten times as long, and a panel asks at every
        selection. Edit Mode gives no attribute, nor does a mesh of one slot."""
        slots = np.empty(len(mesh.polygons), dtype=np.int32)
        held = mesh.attributes.get("material_index")
        if held is not None and len(held.data) == len(slots):
            held.data.foreach_get("value", slots)
        else:
            mesh.polygons.foreach_get("material_index", slots)
        return slots

    @classmethod
    def face_materials(cls, obj) -> Tuple[List[Any], "np.ndarray"]:
        """``(materials, per-face index into materials)`` for *obj*.

        *obj* may be a tuple of parts (see :meth:`_parts`): their faces join
        end to end, and a material two parts share is listed once.
        """
        mats: List[Any] = []
        per_face = []
        for part in cls._parts(obj):
            o = cls._mesh(part)
            mesh = o.data
            idx = cls._face_slots(mesh)
            slots = [s.material for s in o.material_slots]
            remap = np.full(max(len(slots), 1), -1, dtype=np.int64)
            for i, m in enumerate(slots):
                if m is None:
                    continue
                if m not in mats:
                    mats.append(m)
                remap[i] = mats.index(m)
            per_face.append(
                remap[np.clip(idx, 0, len(remap) - 1)]
                if slots
                else np.full(len(mesh.polygons), -1, dtype=np.int64)
            )
        return mats, np.concatenate(per_face)

    @staticmethod
    def _material(name: str):
        """The material called *name*, its full name first (a linked one may share
        its own with a local one), or ``None``."""
        import bpy

        found = bpy.data.materials.get(name)
        if found is None or found.name_full != name:
            found = next((m for m in bpy.data.materials if m.name_full == name), found)
        return found

    @staticmethod
    def _sharing(obj) -> List[Any]:
        """The objects that show *obj*'s mesh, itself included."""
        import bpy

        mesh = obj.data
        if mesh.users == 1:  # no scan of the file for each of many meshes
            return [obj]
        return [o for o in bpy.data.objects if o.data == mesh]

    @classmethod
    @contextlib.contextmanager
    def _own_slots(cls, obj):
        """``[[(link, material) of each slot] per object]`` of the objects
        sharing *obj*'s mesh that hold a slot themselves (link ``OBJECT``), to
        change with the mesh's slots and written back after: Blender takes a
        slot off the mesh alone, and an object's then stand at the wrong index."""
        objects = [
            o
            for o in cls._sharing(obj)
            if any(slot.link == "OBJECT" for slot in o.material_slots)
        ]
        own = [[(s.link, s.material) for s in o.material_slots] for o in objects]
        yield own
        for obj, held in zip(objects, own):
            for slot, (link, material) in zip(obj.material_slots, held):
                slot.link = "OBJECT"
                slot.material = material if link == "OBJECT" else None
                slot.link = link

    @classmethod
    def _wear(
        cls, objects: Sequence, worn: Sequence[Tuple[Any, Any]], own: bool = False
    ) -> None:
        """Give *objects*, which show one mesh, the materials of *worn*
        (``[(material, face ids)]``).

        A face has ONE slot index, whichever object shows it: an object that
        wears a material of its own there holds that slot itself. So a slot is
        read with what every object holds of it, and faces that change for one
        of them move to the slot that differs in that alone: one there is, their
        own where it held nothing (its material was deleted) and every face of it
        gets one, the first material first, else a new one.
        What another object holds itself stays; one that reads the mesh's slots
        follows the mesh. With *own* it does not: what *objects* are given is
        theirs alone, so where another reads the mesh's slot they hold theirs.
        """
        worn = [(m, np.asarray(ids, dtype=np.int64)) for m, ids in worn if len(ids)]
        if not worn:
            return
        mesh, shown = objects[0].data, cls._sharing(objects[0])
        index = cls._face_slots(mesh)
        # Per slot, the mesh's material, then each object's own (MESH: none).
        MESH = object()
        rows = [
            [
                mesh.materials[i],
                *(
                    o.material_slots[i].material
                    if o.material_slots[i].link == "OBJECT"
                    else MESH
                    for o in shown
                ),
            ]
            for i in range(len(mesh.materials))
        ] or [[None, *(MESH for _ in shown)]]
        index = np.clip(index, 0, len(rows) - 1)
        columns = [1 + shown.index(o) for o in objects]
        given = np.concatenate([ids for _material, ids in worn])
        others = set(range(1, 1 + len(shown))) - set(columns) if own else ()
        for material, ids in worn:
            for old in np.unique(index[ids]).tolist():
                faces = ids[index[ids] == old]
                row, empty = list(rows[old]), True
                shared = any(row[c] is MESH for c in others)
                for column in {0 if row[c] is MESH and not shared else c for c in columns}:
                    empty = empty and (row[column] is None or row[column] is MESH)
                    row[column] = material
                if row in rows:
                    slot = rows.index(row)
                elif empty and np.isin(np.flatnonzero(index == old), given).all():
                    slot, rows[old] = old, row
                else:
                    slot = len(rows)
                    rows.append(row)
                index[faces] = slot
        for i, (material, *own) in enumerate(rows):
            if i == len(mesh.materials):
                mesh.materials.append(material)
            elif mesh.materials[i] != material:
                mesh.materials[i] = material
            for obj, held in zip(shown, own):
                if held is not MESH:
                    obj.material_slots[i].link = "OBJECT"
                    obj.material_slots[i].material = held
        mesh.polygons.foreach_set("material_index", index)
        mesh.update()

    @staticmethod
    def material_maps(material) -> Dict[str, str]:
        """``{channel: absolute texture path}`` for the material's mapped slots."""
        from blendertk.mat_utils.mat_manifest import MatManifest

        return dict(MatManifest._process_material(material))

    @classmethod
    def source_spec(cls, material) -> Dict[str, Any]:
        """What a transfer reads of *material*, as plain data: its ``name``,
        its ``maps``, the ``constants`` of its unmapped channels, and ``wrap``,
        how its picture goes on past its edge along U and V
        (:attr:`pythontk.UvTransfer.WRAPS`). Mirror of mayatk, which has
        ``scales`` too."""
        return {
            "name": material.name,
            "maps": cls.material_maps(material),
            "constants": {
                channel: value
                for channel in ptk.UvTransfer.CHANNEL_TOKENS
                for value in [cls.material_constant(material, channel)]
                if value is not None
            },
            "wrap": cls._wrap(material),
        }

    @staticmethod
    def _wrap(material) -> Tuple[str, str]:
        """How *material*'s picture goes on past its edge along U and V: as the
        image node of its base color says, or of the first channel it has."""
        from blendertk.mat_utils.mat_manifest import MatManifest

        nodes = MatManifest._channel_image_nodes(material)
        node = nodes.get("baseColor") or next(iter(nodes.values()), None)
        extension = node.extension if node is not None else "REPEAT"
        how = {"REPEAT": "repeat", "MIRROR": "mirror"}.get(extension, "clamp")
        return how, how

    @staticmethod
    def material_constant(material, channel: str) -> Optional[Tuple[float, ...]]:
        """The channel's Principled BSDF default value on *material*, or None.

        Emission is its color times its unlinked ``Emission Strength``, which
        a fresh Principled BSDF holds at 0 behind a WHITE color: read alone,
        every non-emissive source's share of a consolidated emission map came
        out white. Mirror of mayatk's ``ShaderAttributeMap.read_constant``.
        """
        from blendertk.mat_utils._mat_utils import _MatUtilsInternal
        from blendertk.mat_utils.mat_manifest import _NORMAL_SLOTS, _SLOT_SOCKETS

        node = _MatUtilsInternal._principled_node(material)
        if node is None or channel in _NORMAL_SLOTS:
            return None
        # The manifest's own socket table, so a channel the maps carry is one
        # the constants carry too (the lobes, the specular level). A normal's
        # literal is no value.
        sock = node.inputs.get(_SLOT_SOCKETS.get(channel, ""))
        if sock is None or sock.is_linked:
            return None
        value = sock.default_value
        try:
            seq = tuple(float(v) for v in value)
            values = seq[:3] if len(seq) >= 3 else seq
        except TypeError:
            values = (float(value),)
        strength = node.inputs["Emission Strength"]
        if channel == "emission" and not strength.is_linked:
            values = tuple(v * float(strength.default_value) for v in values)
        return values

    # --------------------------------------------------------- ownership
    #: ID property naming the output a result material IS (mirror of mayatk's
    #: ``transferOutput`` attribute): what finds it again however it is called.
    OUTPUT_STAMP = "transferOutput"
    #: ID property naming the layout a result material shows (mirror of mayatk's
    #: ``transferLayout`` attribute).
    LAYOUT_STAMP = "transferLayout"

    @classmethod
    def _set_number(cls, material, number: str) -> None:
        """Say on *material* the layout *number* it shows, or that it shows none: a copy
        of one that does says so until it is told."""
        if number:
            material[cls.LAYOUT_STAMP] = number
        elif cls.LAYOUT_STAMP in material:
            del material[cls.LAYOUT_STAMP]

    @classmethod
    def _targets(cls, jobs: Dict[str, Dict[str, Any]]) -> List[Any]:
        """The objects *jobs* are for: their ``members``' and their ``owners``."""
        members = [obj for job in jobs.values() for obj, _m in job.get("members") or []]
        owners = [obj for job in jobs.values() for obj in job.get("owners") or []]
        return list(dict.fromkeys(map(cls._obj, members + owners)))

    @classmethod
    def _holders(cls, name: str, material_name: str) -> list:
        """What holds output *name*: the material called *material_name* (the
        name its material takes), and every material stamped *name*, whatever
        it is called now (mirror of mayatk; stamps compare without case)."""
        import bpy

        return [
            m
            for m in bpy.data.materials
            if m.name == material_name
            or str(m.get(cls.OUTPUT_STAMP) or "").lower() == name.lower()
        ]

    @staticmethod
    def _worn_outside(material, targets) -> bool:
        """Whether an object other than *targets* wears *material* in a slot of
        its own. A slot on a target's mesh DATA is the target's whichever object
        shows it: a linked duplicate wears what its data's slots hold, and the
        run assigns through those slots."""
        import bpy

        names = {t.name for t in targets}
        data = {t.data for t in targets}
        return any(
            sl.material == material and not (sl.link == "DATA" and o.data in data)
            for o in bpy.data.objects
            if o.name not in names
            for sl in o.material_slots
        )

    @classmethod
    def _replaceable(cls, material, name: str, targets) -> bool:
        """Mirror of mayatk: *material* is output *name*'s own previous result
        -- stamped *name*, and worn by nothing outside *targets*. Anything else
        keeps the name: a material another object or a source of this run
        wears, the run's own original (a same-mesh run READS it), and every
        unstamped material, which may be anyone's."""
        stamp = str(material.get(cls.OUTPUT_STAMP) or "")
        return (
            bool(stamp)
            and stamp.lower() == name.lower()
            and not cls._worn_outside(material, targets)
        )


class TextureTransfer(ptk.LoggingMixin, ptk.MeshPairing, _TextureTransferInternal):
    """Move textures between UV layouts of the same mesh(es) -- see module doc.
    Which mesh a transfer reads for which is :class:`pythontk.MeshPairing`'s."""

    HOST = _PairingHost()

    #: What an assigned material is (mirror of mayatk): a copy of the
    #: target's, a copy of the source's, or the target's own, re-used.
    ASSIGN_FROM = ("target", "source", "in_place")

    #: Blender's words for what :meth:`selection_sides` reads -- the ACTIVE
    #: object -- and for a mesh's UV channels (mirror of mayatk's ``TERMS``,
    #: same keys): what the shared Texture Combine panel's Transfer mode says.
    TERMS: Dict[str, str] = {
        "uv": "UV Map",
        "uv_current": "active",
        "uv_linked": "the map the textures sample (the UV Map node feeding the "
        "image, else the active-render map)",
        "group": "parent",
        "instances": "linked duplicates",
        "first": "Active Mesh",
        "first_who": "the active object",
        "last": "All But Active",
        "last_who": "the active object",
        "pick_first": "Make the source active and selected (a mesh, or the "
        "parent of several), with the target(s) selected.",
        "pick_last": "Make the target mesh active and selected, with the source "
        "mesh(es) selected.",
    }

    def __init__(self, log_level="INFO"):
        super().__init__()
        self.logger.setLevel(log_level)

    # ------------------------------------------------------------ the panel
    # Mirror of mayatk's: what the shared Texture Combine panel's Transfer mode
    # asks beside the transfer.

    @staticmethod
    def shader_types() -> Dict[str, str]:
        """``{assign_shader_type: label}`` -- none: a Blender material is one
        node graph, with no shader type to rebuild it on (mayatk's twin lists
        ``ShaderConverter``'s)."""
        return {}

    @staticmethod
    def meshes(objects) -> List[Any]:
        """Mesh objects among *objects* and their children, order kept --
        mirror of mayatk's (mesh transforms under groups)."""
        out: List[Any] = []

        def visit(o):
            if o.type == "MESH" and o not in out:
                out.append(o)
            for child in o.children:
                visit(child)

        for o in objects or ():
            visit(o)
        return out

    @classmethod
    def capture_sources(cls) -> List[str]:
        """The selected meshes (parents expanded) as what a caller stores to
        transfer FROM later -- :meth:`selection_sides`'s *stored* -- by NAME:
        an object reference dies with an undo. Mirror of mayatk's."""
        from blendertk.core_utils._core_utils import CoreUtils

        return [o.name for o in cls.meshes(CoreUtils.selected_objects())]

    @staticmethod
    def live_sources(names) -> List[Any]:
        """The objects of the stored *names* still in the file, order kept --
        mirror of mayatk's (which returns the names)."""
        import bpy

        return [bpy.data.objects[n] for n in names or () if n in bpy.data.objects]

    @classmethod
    def selection_sides(
        cls, mode: str = "auto", stored=()
    ) -> Tuple[str, Optional[List[Any]], List[Any]]:
        """Read the selection into a transfer's sides: ``(mode, source, targets)``
        -- mirror of mayatk's, over Blender's ACTIVE object where mayatk reads
        the selection order: ``"first"`` (Active Mesh) -- the active object (a
        parent: its meshes) is the source, every other selected mesh a target;
        ``"last"`` (All But Active) -- the active mesh is the target of every
        other. Blender keeps a deselected object active: it is no side of the
        transfer (read as one, it made a mesh nobody picked a side). ``"auto"``
        resolves first; a joined target it finds stands in for the active one.
        """
        from blendertk.core_utils._core_utils import CoreUtils

        selected = CoreUtils.selected_objects()
        active = CoreUtils.active_object()
        if active is not None and active not in selected:
            active = None
        stored = cls.live_sources(stored)
        if mode == "auto":
            mode, target = cls.auto_source(cls.meshes(selected), stored)
            if target is not None:
                active = target
        picked = cls.meshes([active]) if active is not None else []
        if mode == "first":
            source = picked
            targets = [m for m in cls.meshes(selected) if m not in source]
        elif mode == "last":
            targets = picked
            source = [m for m in cls.meshes(selected) if m not in targets]
        elif mode == "stored":
            source = stored
            targets = [m for m in cls.meshes(selected) if m not in source]
        else:
            source, targets = None, cls.meshes(selected)
        return mode, source, targets

    def transfer(
        self,
        targets,
        source=None,
        *,
        source_uv_set: Optional[str] = None,
        target_uv_set: Optional[str] = None,
        channels: Optional[Sequence[str]] = None,
        size: Optional[int] = None,
        supersample: int = 2,
        padding: int = -1,
        output_dir: Optional[str] = None,
        name_format: str = "{material}_{channel}",
        output_name: Optional[str] = None,
        normal_convention: Optional[str] = None,
        source_mask_from_uvs: bool = True,
        assign: bool = False,
        assign_prefix: str = "",
        assign_suffix: Optional[str] = None,
        assign_from: str = "target",
    ) -> Dict[str, Dict[str, str]]:
        """Transfer the source material(s)' maps onto the target UV layout.

        Same contract as :meth:`mayatk.TextureTransfer.transfer` -- *targets* /
        *source* are Blender objects (or names); *source_uv_set* /
        *target_uv_set* are UV map names. Returns ``{target material name:
        {channel: written path}}``. More sources than targets means targets
        joined from them (:meth:`pair_sources`).

        *output_name* names the whole result -- the assigned material AND every
        map wired to it (``<output_name>_<Channel>.png``) -- instead of deriving
        each from the target layout, and is what Auto *assign_suffix* reads (the
        user named the material, so nothing is appended). A run that keeps two
        layouts apart appends the layout label to each, since one name cannot
        cover both without their maps overwriting each other.

        *assign_prefix* / *assign_suffix* affix the assigned MATERIAL's name
        (``MAT_hero`` / ``hero_MAT``) -- the maps deliberately do not follow.
        Applied idempotently (``ptk.StrUtils.apply_affix``), so a re-run over a
        previous result does not stack a second copy. *assign_suffix* is Auto
        by default (``None``): ``_TRANSFER`` on the layout-derived name,
        nothing when *output_name* already names the material; ``""`` forces
        no suffix.

        *output_dir* is absolute (``//`` accepted) or relative to the file
        project's texture folder -- see :meth:`resolve_output_dir`.

        *assign_from* picks what the assigned material is a copy of:
        ``"target"`` (default -- the target's own) or ``"source"``, the source
        material covering the most of each output layout, so the result keeps
        the look being transferred (see :meth:`assign_results`). Mirror of
        mayatk: ``"in_place"`` copies nothing -- each target material is
        re-used, keeping its name, one output per material, and the maps it
        reads are overwritten where they are, in their own format; a channel
        it has no map for (or may not rewrite) is written fresh and wired in.
        It never creates, copies or reassigns a material: an output it cannot
        re-use is skipped and named, and a run with nothing to overwrite
        raises (:meth:`_plan_in_place`). Ctrl+Z restores the file, not the
        overwritten images. Either way the assigned material samples the UV
        map its maps were written for (:meth:`_bind_uv_sets`).
        """
        jobs = self.transfer_jobs(
            targets,
            source,
            source_uv_set=source_uv_set,
            target_uv_set=target_uv_set,
            assign=assign,
            assign_from=assign_from,
            log=self.logger.info,
            warn=self.logger.warning,
        )
        results = self.run(
            jobs,
            channels=channels,
            size=size,
            supersample=supersample,
            padding=padding,
            output_dir=output_dir,
            name_format=name_format,
            output_name=output_name,
            normal_convention=normal_convention,
            source_mask_from_uvs=source_mask_from_uvs,
            assign=assign,
            assign_prefix=assign_prefix,
            assign_suffix=assign_suffix,
            assign_from=assign_from,
        )
        return dict(zip(results, map(itemgetter("maps"), results.values())))

    def run(
        self,
        jobs: Dict[str, Dict[str, Any]],
        *,
        channels: Optional[Sequence[str]] = None,
        size: Optional[int] = None,
        supersample: int = 2,
        padding: int = -1,
        output_dir: Optional[str] = None,
        name_format: str = "{material}_{channel}",
        output_name: Optional[str] = None,
        normal_convention: Optional[str] = None,
        source_mask_from_uvs: bool = True,
        assign: bool = False,
        assign_prefix: str = "",
        assign_suffix: Optional[str] = None,
        assign_from: str = "target",
        keep: Sequence[str] = (),
        writable: Optional[Callable[[str], bool]] = None,
        replace: Optional[Callable[[str], None]] = None,
    ) -> Dict[str, Dict[str, Any]]:
        """Write the maps of *jobs* and, with *assign*, give their faces the
        material made of them: what :meth:`transfer` does once it has read its
        jobs off the meshes, for a caller that holds its own.

        Parameters:
            jobs: ``{label: job}`` as :meth:`pythontk.UvTransfer.layout_jobs`
                gives them, their ``members`` and ``uv_sets`` read by
                :meth:`assign_results`. A caller that gives the faces their
                material itself names whose they are in ``owners`` instead of
                ``members``; one that knows which materials to re-use
                (*assign_from* ``"in_place"``) names them in ``in_place``, with the
                ``paths`` to write over. A job's ``number`` is written on its
                material (:attr:`LAYOUT_STAMP`).
            channels / size / ...: As :meth:`transfer`.
            keep: Materials no output replaces though it could: something outside
                the run reads them back. An output one holds the name of is named
                beside it.
            writable: Whether the file at a path may be written over, asked of each
                there is under a name an output would take: it is named beside one
                that may not. ``None``: any may.
            replace: What is done with the material an output takes the place of,
                called with its name: it frees the name. ``None``: it is deleted.

        Returns:
            ``{label: {"material": the one made or re-used (None: none),
            "maps": {channel: written path}}}``.
        """
        if assign_from not in self.ASSIGN_FROM:
            raise ValueError(
                f"assign_from must be one of {self.ASSIGN_FROM}, not {assign_from!r}"
            )
        source_specs = [spec for job in jobs.values() for spec in job["sources"]]
        if not any(spec["maps"] for spec in source_specs):
            raise ValueError("no source material carries a texture map to transfer")
        # Blender bundles numpy but not Pillow, which the pythontk map IO needs;
        # provision it the way every other image tool here does (idempotent).
        from blendertk.core_utils._core_utils import CoreUtils

        CoreUtils.ensure_image_deps()
        out_dir = self.resolve_output_dir(output_dir)
        in_place = assign and assign_from == "in_place"
        if in_place and not all("in_place" in job for job in jobs.values()):
            # Mirror of mayatk: an output that cannot be overwritten is
            # skipped before naming -- nothing written, nothing assigned.
            skipped = self._plan_in_place(jobs)
            jobs = {label: job for label, job in jobs.items() if label not in skipped}
            if not jobs:
                raise ValueError(
                    "nothing was overwritten in place: " + "; ".join(skipped.values())
                )
        # Mirror of mayatk: an explicit output name renames BOTH halves of
        # the result -- the maps and the material assigned from them.
        stem = (
            ptk.StrUtils.sanitize(output_name, preserve_case=True)
            if output_name
            else ""
        )
        # Mirror of mayatk: Auto (None) drops the `_TRANSFER` tag when
        # output_name already keeps the new material apart from the one it
        # was derived from; an affix the caller asked for is a naming
        # convention and applies either way.
        suffix = assign_suffix
        if suffix is None:
            suffix = "" if stem else "_TRANSFER"
        if stem and len(jobs) > 1:
            # Mirror of mayatk: a layout is labeled by its target material,
            # on a re-run this run's own previous result -- name by what it was
            # derived from, or every run stacks another `<stem>_`.
            relabel = ptk.UvTransfer.output_labels(
                list(jobs), stem, prefix=assign_prefix, suffix=suffix
            )
            jobs = {relabel[label]: job for label, job in jobs.items()}
        # Mirror of mayatk: every output's name -- its maps' stem AND its
        # material's core -- is decided before anything is written, and a
        # name held outside this run is named beside, never taken.
        if stem:
            name_format = "{material}_{channel}"
        targets = self._targets(jobs)

        def holders(name: str, material: str) -> List[Tuple[str, bool]]:
            return [
                (m.name, m.name_full not in keep and self._replaceable(m, name, targets))
                for m in self._holders(name, material)
            ]

        names, replaced = ptk.UvTransfer.output_names(
            jobs,
            stem,
            output_dir=out_dir,
            name_format=name_format,
            prefix=assign_prefix,
            suffix=suffix,
            sources=source_specs,
            holders=holders,
            writable=writable,
            warn=self.logger.warning,
        )
        named = {names[label]: job for label, job in jobs.items()}
        written = ptk.UvTransfer.transfer_materials(
            named,
            output_dir=out_dir,
            channels=channels,
            size=size,
            supersample=supersample,
            padding=padding,
            name_format=name_format,
            normal_convention=normal_convention,
            source_mask_from_uvs=source_mask_from_uvs,
            # Mirror of mayatk: a map a material this run keeps reads is never
            # written; a replaced previous result's are rewritten in place.
            avoid=[
                path
                for spec in source_specs
                if spec["name"] not in replaced
                for path in spec["maps"].values()
            ],
            log=self.logger.info,
        )
        created: Dict[str, str] = {}
        if assign:
            created = self.assign_results(
                written,
                named,
                prefix=assign_prefix,
                suffix=suffix,
                assign_from=assign_from,
                replace=replace,
            )
        return {
            label: {"material": created.get(name), "maps": written[name]}
            for label, name in names.items()
        }

    # ----------------------------------------------------------- helpers
    @classmethod
    def default_output_dir(cls) -> str:
        """Where the maps go when the caller names no directory: the scene
        project's texture folder + ``uv_transfer`` (the same folder in both
        DCCs). Never temp: the maps are wired into the scene's materials, and
        a saved scene must not reference a file the temp sweep deletes.

        Raises:
            ValueError: The scene has no project to write into.
        """
        base = cls.output_base_dir()
        if not base:
            raise ValueError(
                "No project to write the transferred maps into; save the scene, "
                "set a project, or name an output folder."
            )
        return os.path.join(base, "uv_transfer").replace("\\", "/")

    @staticmethod
    def output_base_dir() -> Optional[str]:
        """The directory a RELATIVE output entry is resolved against.

        The file project's texture folder (``DataNodes.scene_source_images_dir``;
        mayatk's folder for a scene in that project) -- the base that makes a
        stored setting portable (it survives the file being moved or copied).
        None without a project (an unsaved file, no workspace set). Twin of
        mayatk's.
        """
        from blendertk.node_utils.data_nodes import DataNodes

        return DataNodes.scene_source_images_dir().replace("\\", "/") or None

    @classmethod
    def resolve_output_dir(cls, entry: Optional[str] = None) -> str:
        """The absolute output directory for a user-typed *entry*.

        Blank -> :meth:`default_output_dir`. Blender's ``//`` prefix is
        expanded first (it means "beside the .blend", and is rooted as far as
        the user is concerned); a rooted path then wins outright, and anything
        else is a subdirectory of :meth:`output_base_dir` -- the portable
        spelling a UI should store (inverse:
        ``ptk.FileUtils.relativize_output_dir``). Falls back to the default
        (which raises without a project) when a relative entry has no project
        to resolve against.
        """
        import bpy

        text = (entry or "").strip()
        if not text:
            return cls.default_output_dir()
        if text.startswith("//"):
            text = bpy.path.abspath(text)
        resolved = ptk.FileUtils.resolve_output_dir(text, cls.output_base_dir())
        return resolved or cls.default_output_dir()

    @staticmethod
    def _source_name(job: Dict[str, Any]) -> Optional[str]:
        """Name of the source material covering the most of *job*'s layout
        (:meth:`pythontk.UvTransfer.dominant_source`), or None."""
        idx = ptk.UvTransfer.dominant_source(job)
        return None if idx is None else job["sources"][idx].get("name")

    def _member_faces(self, members: Sequence[Tuple[Any, Any]]) -> List[Any]:
        """``[(object, face ids)]`` for *members*' faces.

        Each ``(object, target material)`` pair's faces wearing that material
        (``None``: wearing nothing). Resolved before any material is freed (see
        :meth:`assign_results`).
        """
        out: List[Any] = []
        for obj, t_mat in dict.fromkeys(members):
            mats, per_face = self.face_materials(obj)
            if t_mat is not None and t_mat not in mats:
                continue
            index = mats.index(t_mat) if t_mat is not None else -1
            face_ids = np.nonzero(per_face == index)[0]
            if not len(face_ids):
                continue
            out.append((obj, face_ids))
        return out

    @staticmethod
    def _path_key(path: str) -> str:
        """*path* as the filesystem compares it."""
        return os.path.normcase(os.path.abspath(path))

    @classmethod
    def _file_readers(cls) -> Dict[str, set]:
        """``{path: full names of the materials an image node reading it sits in}``
        -- every material, read once (mirror of mayatk's, which narrows to the
        candidates: a node tree walk here is cheap)."""
        import bpy
        from blendertk.mat_utils._mat_utils import _MatUtilsInternal

        readers: Dict[str, set] = {}
        for mat in bpy.data.materials:
            for node in mat.node_tree.nodes if mat.node_tree else ():
                img = node.image if node.type == "TEX_IMAGE" else None
                path = _MatUtilsInternal._abspath(img) if img is not None else ""
                if path:
                    readers.setdefault(path, set()).add(mat.name_full)
        return readers

    def _plan_in_place(
        self, jobs: Dict[str, Dict[str, Any]], rewrite: bool = True
    ) -> Dict[str, str]:
        """Mirror of :meth:`mayatk.TextureTransfer._plan_in_place`; returns the
        outputs skipped, ``{label: why}``.

        ``in_place``: the target materials an output covers, re-used only when
        every one can be -- an output is SKIPPED (nothing written, nothing
        assigned, a warning naming why) for faces that wear no material, a
        material worn outside the targets (a linked duplicate IS a target,
        :meth:`_worn_outside`), or one whose faces lie in two outputs.
        ``paths`` (with *rewrite*): their maps that may be overwritten where
        they are (:meth:`pythontk.UvTransfer.in_place_paths`) -- never an image
        packed into the .blend (the file on disk is not what renders) or one
        read through a Mapping node (:meth:`_placed_maps`).
        """
        import bpy
        from blendertk.mat_utils._mat_utils import _MatUtilsInternal

        targets = self._targets(jobs)
        specs = next(iter(jobs.values()), {}).get("sources") or []
        reads = [path for spec in specs for path in spec["maps"].values()]
        materials = {
            label: list(dict.fromkeys(m for _o, m in job.get("members") or []))
            for label, job in jobs.items()
        }
        outputs = Counter(
            m.name for mats in materials.values() for m in mats if m is not None
        )

        def refusal(mat) -> Optional[str]:
            if mat is None:
                return "its faces wear no material"
            if self._worn_outside(mat, targets):
                return f"{mat.name} is also worn outside this run"
            if outputs[mat.name] > 1:
                return f"{mat.name}'s faces lie in overlapping layouts"
            return None

        skipped: Dict[str, str] = {}
        for label, mats in materials.items():
            why = next((w for w in map(refusal, mats) if w), None)
            if why:
                skipped[label] = why
                self.logger.warning(
                    f"{label} is not overwritten ({why}): nothing is written or "
                    "assigned for it."
                )
        readers = self._file_readers() if rewrite else {}
        packed = [
            _MatUtilsInternal._abspath(img)
            for img in bpy.data.images
            if img.packed_file is not None and _MatUtilsInternal._abspath(img)
        ]
        for label, job in jobs.items():
            if label in skipped:
                continue
            mats = materials[label]
            job["in_place"] = mats
            paths, left = (
                ptk.UvTransfer.in_place_paths(
                    {mat.name: self.material_maps(mat) for mat in mats},
                    reads=reads,
                    readers=readers,
                    locked=packed + self._placed_maps(mats),
                )
                if rewrite
                else ({}, [])
            )
            for name, channel, path, why in left:
                self.logger.warning(
                    f"{name}.{channel}: {os.path.basename(path)} is left as it "
                    f"is ({why}); a transferred {channel} is wired in fresh."
                )
            job["paths"] = paths
        return skipped

    @staticmethod
    def _placed_maps(materials) -> List[str]:
        """Mirror of mayatk: the maps *materials* read through anything but a
        plain UV lookup (a Mapping node that maps: tiling, offset, rotation; a box
        or sphere projection) -- rewritten for the new layout, they would move
        with it, so never rewritten in place."""
        from blendertk.mat_utils._mat_utils import _MatUtilsInternal
        from blendertk.mat_utils.mat_manifest import MatManifest

        def plain(socket) -> bool:
            """Whether *socket* is given the mesh's UVs as they are."""
            if socket is None or not socket.is_linked:
                return True
            node, given = socket.links[0].from_node, socket.links[0].from_socket.name
            if node.type == "MAPPING":
                at, *moved = node.inputs
                still = (1, 1, 1) if node.vector_type != "NORMAL" else ()
                as_is = all(
                    not s.is_linked and tuple(s.default_value) == (still if s.name == "Scale" else (0, 0, 0))
                    for s in moved
                    if s.enabled
                )
                return as_is and plain(at)
            if node.type == "REROUTE":
                return plain(node.inputs[0])
            return node.type == "UVMAP" or (node.type == "TEX_COORD" and given == "UV")

        out: List[str] = []
        for mat in materials:
            for img_node in MatManifest._channel_image_nodes(mat).values():
                if not plain(img_node.inputs.get("Vector")) or img_node.projection != "FLAT":
                    path = _MatUtilsInternal._abspath(img_node.image)
                    if path:
                        out.append(path)
        return out

    @staticmethod
    def _sampled_map(img_node, obj) -> str:
        """The UV map *img_node* reads on *obj*: its UV Map node's, else the
        mesh's active RENDER map (what an unlinked Vector reads)."""
        vector = img_node.inputs.get("Vector")
        if vector is not None and vector.is_linked:
            source = vector.links[0].from_node
            if source.type == "UVMAP" and source.uv_map:
                return source.uv_map
        layer = next((uv for uv in obj.data.uv_layers if uv.active_render), None)
        return layer.name if layer is not None else ""

    def _bind_uv_sets(self, material, channels, uv_sets) -> None:
        """Mirror of mayatk: sample *material*'s written *channels* through the
        UV map their maps were written for (*uv_sets*, ``{target: map}``). An
        unlinked Image Texture reads each object's active RENDER map, so a UV
        Map node names the map wherever a target would read another. A
        material is one graph for every object, so targets that name
        different maps cannot all be served: left as it is, with a warning."""
        from blendertk.mat_utils.mat_manifest import MatManifest

        names = set((uv_sets or {}).values())
        if len(names) != 1:
            if names:
                self.logger.warning(
                    f"{material.name}: its targets were written for different UV "
                    f"maps ({', '.join(sorted(names))}); bound to none of them."
                )
            return
        (name,) = names
        nodes = [
            node
            for channel, node in MatManifest._channel_image_nodes(material).items()
            if channel in channels
        ]
        if all(self._sampled_map(n, self._obj(t)) == name for n in nodes for t in uv_sets):
            return
        tree = material.node_tree
        uv_node = tree.nodes.new("ShaderNodeUVMap")
        uv_node.uv_map = name
        for node in nodes:
            tree.links.new(uv_node.outputs["UV"], node.inputs["Vector"])

    def assign_results(
        self,
        results: Dict[str, Dict[str, str]],
        jobs: Dict[str, Dict[str, Any]],
        suffix: str = "_TRANSFER",
        base_name: Optional[str] = None,
        prefix: str = "",
        assign_from: str = "target",
        replace: Optional[Callable[[str], None]] = None,
    ) -> Dict[str, str]:
        """One ``<prefix><layout><suffix>`` material per output, on its faces.

        *base_name* replaces the layout-derived name (see ``transfer``'s
        ``output_name``): the material becomes ``<base_name>``, or
        ``<base_name>_<layout>`` when the run produced more than one layout.
        The affixes are applied to the result idempotently
        (``ptk.StrUtils.apply_affix``).

        Mirror of mayatk: *jobs* carries each output's ``members`` --
        ``(object, target material)`` pairs, ``None`` for faces that wore
        nothing -- so every face transferred INTO the layout lands on the one
        new material (a job of ``owners`` alone has it made and given to no
        face), copied from the first member's material -- or, with
        *assign_from* ``"source"`` (or no member wearing one), from the source
        material covering the most of the layout -- and wired to the outputs.
        Originals are untouched.

        Mirror of mayatk: a material holding the result's name -- called it,
        or stamped as this output (:attr:`OUTPUT_STAMP`) whatever it is called
        now -- is replaced only when it is this output's own previous result
        (:meth:`_replaceable`); anything else keeps it, and the new one is
        named beside it. :meth:`transfer` names every output past such a holder
        before it writes, so only a direct call meets one here. Every result
        is stamped with its name.

        Mirror of mayatk: *assign_from* ``"in_place"`` wires each re-used
        material (its job's ``in_place``, :meth:`_plan_in_place` -- planned
        here on a direct call, which rewrote nothing), as it is, to whatever of
        its maps was not overwritten where it is and reloads the rest. Nothing
        is copied, renamed, stamped or reassigned; an output it cannot re-use
        is skipped. Every result samples the UV map its maps were written for
        (its job's ``uv_sets``, :meth:`_bind_uv_sets`).

        Returns ``{output label: new (or re-used) material name}``.
        """
        import bpy
        from blendertk.mat_utils._mat_utils import _MatUtilsInternal
        from blendertk.mat_utils.mat_manifest import MatManifest

        targets = self._targets(jobs)
        in_place = assign_from == "in_place"
        if in_place and not any("in_place" in job for job in jobs.values()):
            self._plan_in_place(jobs, rewrite=False)
        reusing: List[Any] = []
        # Mirror of mayatk: resolve EVERY output's faces and make every copy --
        # neither touches a slot -- before anything is freed. A replaced
        # material can be one another output's targets wear (or copy from), and
        # once it is removed their `t_mat` is a dangling StructRNA.
        planned: List[Any] = []
        for label, channels in results.items():
            job = jobs.get(label, {})
            members = job.get("members") or []
            if channels and in_place:  # re-used, or skipped: never a copy
                if job.get("in_place"):
                    kept = [self._material(m) if isinstance(m, str) else m for m in job["in_place"]]
                    reusing.append((label, channels, kept))
                continue
            if not channels or not (members or job.get("owners")):
                continue
            base_mat = next((m for _obj, m in members if m is not None), None)
            if assign_from == "source" or base_mat is None:
                named = self._source_name(jobs[label])
                base_mat = self._material(named or "") or base_mat
            if base_name:
                core = base_name if len(jobs) == 1 else f"{base_name}_{label}"
            else:
                core = label
            new_name = ptk.StrUtils.apply_affix(core, prefix=prefix, suffix=suffix)
            per_object = self._member_faces(members)
            planned.append(
                (label, channels, core, new_name, per_object, base_mat.copy())
            )
        # A copy of a previous result carries its stamp until it is restamped.
        fresh = [new_mat for *_rest, new_mat in planned]
        created: Dict[str, str] = {}
        for label, channels, kept in reusing:
            rewritten = {
                channel: {self._path_key(p) for p in paths}
                for channel, paths in (jobs[label].get("paths") or {}).items()
            }
            for mat in kept:
                maps = self.material_maps(mat)
                wire = {
                    channel: path
                    for channel, path in channels.items()
                    if channel not in maps
                    or self._path_key(maps[channel]) not in rewritten.get(channel, ())
                }
                wired = (
                    MatManifest.restore(mat.name, {"materials": {mat.name: wire}})
                    if wire
                    else 0
                )
                overwritten = len(channels) - len(wire)
                said = (
                    f"Re-used {mat.name}: {overwritten} map(s) overwritten in "
                    f"place, {wired} wired in fresh"
                )
                if wired < len(wire):
                    self.logger.warning(
                        f"{said}; it has no Principled socket for the other "
                        f"{len(wire) - wired}."
                    )
                else:
                    self.logger.info(f"{said}.")
                self._bind_uv_sets(mat, channels, jobs[label].get("uv_sets"))
                self._set_number(mat, jobs[label].get("number") or "")
            # The files changed under their image datablocks.
            changed = set().union(*rewritten.values()) if rewritten else set()
            for img in bpy.data.images:
                path = _MatUtilsInternal._abspath(img)
                if path and self._path_key(path) in changed:
                    img.reload()
            created[label] = kept[0].name
        for label, channels, core, new_name, per_object, new_mat in planned:
            for old in self._holders(core, new_name):
                if any(old == m for m in fresh):  # another output's copy
                    continue
                if not self._replaceable(old, core, targets):
                    self.logger.warning(
                        f"{old.name} is not this output's previous result, so it "
                        "is kept; the result is named beside it."
                    )
                    continue
                if replace:
                    replace(old.name_full)
                else:
                    bpy.data.materials.remove(old)
            new_mat.name = new_name
            new_mat[self.OUTPUT_STAMP] = core
            self._set_number(new_mat, jobs[label].get("number") or "")
            # Drop the copied Principled input links so the restore wires only
            # the outputs (a transferred channel must not keep the source's
            # image behind it).
            node = _MatUtilsInternal._principled_node(new_mat)
            if node is not None:
                nt = new_mat.node_tree
                for sock in node.inputs:
                    for link in list(sock.links):
                        nt.links.remove(link)
            MatManifest.restore(new_mat.name, {"materials": {new_mat.name: channels}})
            self._bind_uv_sets(new_mat, channels, jobs[label].get("uv_sets"))
            # A replaced material left its slot empty, which its faces refill: a
            # re-run would leave one dead slot a pass on every target mesh.
            for obj, face_ids in per_object:
                self._wear([obj], [(new_mat, face_ids)])
            created[label] = new_mat.name
            self.logger.info(f"Assigned {new_mat.name} ({len(channels)} map(s)).")
        return created
