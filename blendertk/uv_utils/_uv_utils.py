# !/usr/bin/python
# coding=utf-8
"""UV utilities — UV-coordinate translation and UV-set cleanup (mirror of mayatk's ``UvUtils``
names where they apply). Operate on the mesh UV layer via bmesh / ``mesh.uv_layers`` → headless.

The unwrap / pack / project / seam operations drive ``bpy.ops.uv.*`` inside
``CoreUtils.edit_mode`` (they poll in Edit Mode), beside the data-level UV helpers (bmesh),
which need no UV editor.

``import bpy`` / ``bmesh`` are deferred into the call bodies (no import side effects). Shares the
mesh primitives with ``edit_utils`` (the canonical home for mesh-bmesh infra).
"""

from collections import namedtuple
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

import pythontk as ptk

from blendertk.core_utils._core_utils import CoreUtils
from blendertk.edit_utils._edit_utils import EditUtils


# Maya's default primary UV-set name — renaming to it gives the Blender export pipeline parity.
DEFAULT_UV_SET = "map1"

# One per processed mesh (mirror of the result rows mayatk's ``cleanup_uv_sets`` reports):
#   object       object name
#   error        reason it was skipped, else None
#   initial_sets the UV-set names before cleanup
#   primary_set  the kept set's ORIGINAL name
#   deleted      names of the removed sets
#   final_name   the kept set's name after any rename
class UvSetCleanupResult(
    namedtuple(
        "UvSetCleanupResult", "object error initial_sets primary_set deleted final_name"
    )
):
    """One processed mesh of :meth:`UvUtils.cleanup_uv_sets`. ``shape`` and
    ``sets_to_delete`` read mayatk's field names, so a panel shared by both
    hosts reads either result."""

    __slots__ = ()

    @property
    def shape(self):
        return self.object

    @property
    def sets_to_delete(self):
        return self.deleted


@dataclass
class PackUvsResult:
    """Per-object outcome of a :meth:`UvUtils.pack_uvs` run (mirror of mayatk's)."""

    engine: str
    succeeded: List[str] = field(default_factory=list)
    failed: List[Tuple[str, str]] = field(default_factory=list)
    atlas_width: int = 0
    atlas_height: int = 0
    # The meshes packed (objects), to measure the resulting texel density over.
    targets: List = field(default_factory=list)
    # The UDIM tile grid packed into: Blender's packer has no grid.
    tiles: Tuple[int, int] = (1, 1)
    # The meshes another engine packed instead, and why (mirror of mayatk's):
    # neither of Blender's packers hands off, so always empty.
    fallbacks: List[str] = field(default_factory=list)
    fallback_reason: str = ""

    def __bool__(self) -> bool:
        return bool(self.succeeded)

    @property
    def objects(self) -> List[str]:
        """The objects that packed, once each."""
        return list(dict.fromkeys(self.succeeded))


@dataclass
class UnfoldResult:
    """What a :meth:`UvUtils.unfold_uvs` run did.

    ``unfolded`` holds the meshes unfolded; ``repaired`` the ``{"total",
    "fixed", "remaining"}`` counts of a non-manifold repair that ran first;
    ``blocked`` what stopped the unfold -- ``"geometry"`` or ``"uvs"`` -- with
    ``components`` the problem components, left selected. Truthy when a mesh
    unfolded.
    """

    unfolded: List = field(default_factory=list)
    repaired: Optional[dict] = None
    blocked: Optional[str] = None
    components: List = field(default_factory=list)

    def __bool__(self) -> bool:
        return bool(self.unfolded)


# ---------------------------------------------------------------- lightmap UVs
# The lightmap goes on a SECOND UV layer (engine "UV2", Unity uv index 1). Detection is
# name-based against the canonical name + the conventional alternatives, mirroring mayatk's
# ``UvDiagnostics.find_lightmap_uv_set`` so a pre-existing / artist lightmap layer is REUSED
# (not duplicated) — real scenes don't name it uniformly.
LIGHTMAP_UV_SET = "Lightmap"
#: The mesh property naming a lightmap layer this pipeline made, the key of
#: mayatk's shape tag (``UvDiagnostics.LIGHTMAP_UV_TAG``): the baker may re-lay
#: such a layer to fill its atlas cell (``LightmapBaker._refittable``).
LIGHTMAP_UV_TAG = "lightmapUVSet"
_LIGHTMAP_UV_NAMES = ("lightmap", "lightmapuv", "uv2", "uvchannel_2", "uvmap.001")
#: Overlapping texels a lightmap layout may carry and still count as clean: a sample
#: lying exactly on the boundary two islands share is claimed by both.
LIGHTMAP_OVERLAP_TOLERANCE: float = 1e-3


# ---------------------------------------------------------------- UV islands / shells


class _UvUtilsInternal(object):
    """Internal helpers for UvUtils."""

    #: Blender's pack footprints, tightest first: ``pack_uvs`` takes the first
    #: whose layout leaves no island on another. CONCAVE (the default) can miss
    #: a folded face (measured, Blender 5.1: a cube with one folded face after
    #: ``average_islands_scale``, 10,585 texels on another island); its hull
    #: (CONVEX) and its box (AABB) cover it.
    PACK_SHAPES = ("CONCAVE", "CONVEX", "AABB")

    @staticmethod
    def _loop_uvs(obj):
        """The active UV layer's per-loop coordinates, ``(loops, 2)`` float32
        (object mode: in edit mode the mesh's layer reads empty)."""
        import numpy as np

        data = obj.data.uv_layers.active.data
        uv = np.empty(len(data) * 2, dtype=np.float32)
        data.foreach_get("uv", uv)
        return uv.reshape(-1, 2)

    @staticmethod
    def _set_loop_uvs(obj, uv) -> None:
        obj.data.uv_layers.active.data.foreach_set("uv", uv.reshape(-1))
        obj.data.update()

    @classmethod
    def _loop_layout(cls, obj, areas: bool = False):
        """*obj*'s active UV layer as ``ptk.UvPack`` takes a layout: ``(uvs,
        triangles, loop ids, triangle world areas or None)`` -- a UV per vertex
        and coordinate, so faces sharing both are one island (as Blender's own
        island linking makes them), *loop ids* mapping each loop onto its UV.
        ``None`` without a layer or a triangle."""
        import numpy as np

        mesh = obj.data
        if mesh.uv_layers.active is None:
            return None
        mesh.calc_loop_triangles()
        count = len(mesh.loop_triangles)
        if not count:
            return None
        uv = cls._loop_uvs(obj).astype(np.float64)
        vert = np.empty(len(mesh.loops), dtype=np.int64)
        mesh.loops.foreach_get("vertex_index", vert)
        loops = np.empty(count * 3, dtype=np.int64)
        mesh.loop_triangles.foreach_get("loops", loops)
        key = np.column_stack([vert, np.round(uv * 1e6).astype(np.int64)])
        _, first, ids = np.unique(key, axis=0, return_index=True, return_inverse=True)
        ids = ids.reshape(-1)
        world = None
        if areas:
            co = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
            mesh.vertices.foreach_get("co", co)
            m = np.asarray(obj.matrix_world, dtype=np.float64)
            pts = co.astype(np.float64).reshape(-1, 3) @ m[:3, :3].T + m[:3, 3]
            p = pts[vert[loops]].reshape(-1, 3, 3)
            world = np.linalg.norm(np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]), axis=1) / 2
        return uv[first], ids[loops].reshape(-1, 3), ids, world

    @classmethod
    def _island_overlaps(cls, meshes, map_size: int, corner=(0.0, 0.0)) -> int:
        """Texels where two islands of *meshes*' active UV layers meet, across
        all of them (``ptk.UvPack.island_overlaps``, the check mayatk holds its
        packs to); *corner* the UDIM tile's lower-left (:meth:`_loop_layout`'s
        islands). Linked duplicates share one mesh, so one layout: read once."""
        import numpy as np

        layouts, seen = [], set()
        for obj in meshes:
            if obj.data.name_full in seen:
                continue
            seen.add(obj.data.name_full)
            layout = cls._loop_layout(obj)
            if layout is not None:
                uvs, tris, _ids, _areas = layout
                layouts.append((uvs - np.asarray(corner, dtype=np.float64), tris))
        return ptk.UvPack.island_overlaps(layouts, map_size)

    @classmethod
    def _xatlas_pack(
        cls, meshes, map_size, udim, coverage, rotate, brute_force, preserve_3d, padding
    ):
        """:meth:`UvUtils.pack_uvs`' xatlas engine (mirror of mayatk's)."""
        import numpy as np

        ptk.UvPack.resolve(required=True)
        shared = {}  # a mesh several objects share packs once
        for obj in meshes:
            if obj.data.uv_layers.active is not None:
                shared.setdefault(obj.data.name_full, obj)
        layouts, owners = [], []
        failed = [(o.name, "no UV map") for o in meshes if o.data.uv_layers.active is None]
        for obj in shared.values():
            layout = cls._loop_layout(obj, areas=preserve_3d)
            if layout is None:
                failed.append((obj.name, "no UV-mapped faces"))
                continue
            layouts.append(layout)
            owners.append(obj)
        if not layouts:
            return PackUvsResult(engine="xatlas", failed=failed)
        pages, resolution, place = ptk.UvPack.box_pages(
            map_size, coverage, ptk.MathUtils.uv_tile_margin(map_size)
        )
        if padding is None:
            padding = cls.calculate_uv_padding(map_size)
        packed = ptk.UvPack.pack_islands(
            [(uvs, tris) for uvs, tris, _ids, _a in layouts],
            padding=int(round(padding)),
            rotate=rotate,
            brute_force=brute_force,
            resolution=resolution,
            pages=pages,
            **({"surface_areas": [a for *_r, a in layouts]} if preserve_3d else {}),
        )
        placed = [place(uvs, page) for uvs, page in zip(packed.uvs, packed.pages)]
        overlap = ptk.UvPack.island_overlaps(
            [(p, tris) for p, (_u, tris, _i, _a) in zip(placed, layouts)], map_size
        )
        if overlap:
            why = f"the pack put {overlap} texel(s) of islands on each other; nothing written"
            return PackUvsResult(
                engine="xatlas", failed=failed + [(o.name, why) for o in owners]
            )
        corner = np.asarray(ptk.MathUtils.udim_to_tile(udim), dtype=np.float64)
        for obj, uvs, (_u, _t, ids, _a) in zip(owners, placed, layouts):
            cls._set_loop_uvs(obj, (uvs[ids] + corner).astype(np.float32))
        packed_names = {o.data.name_full for o in owners}
        done = [o for o in meshes if o.data.name_full in packed_names]
        return PackUvsResult(
            engine="xatlas",
            succeeded=[o.name for o in done],
            failed=failed,
            atlas_width=int(packed.width),
            atlas_height=int(packed.height),
            targets=done,
        )

    @staticmethod
    def _uv_edit(obj, fn):
        """Run ``fn(bm)`` against ``obj``'s bmesh, **mode-aware** (NOT ``@_object_mode``):
        edit mode updates the live edit-bmesh, object mode round-trips through the mesh."""
        import bmesh

        if obj.mode == "EDIT":
            bm = bmesh.from_edit_mesh(obj.data)
            fn(bm)
            bmesh.update_edit_mesh(obj.data)
        else:
            EditUtils._bmesh_edit(obj, fn)

    @staticmethod
    def _uv_read(obj, fn):
        """Read-only variant of :func:`_uv_edit` — no mesh write-back (a get must not touch the
        mesh) and no edit-bmesh update."""
        import bmesh

        if obj.mode == "EDIT":
            fn(bmesh.from_edit_mesh(obj.data))
        else:
            bm = bmesh.new()
            bm.from_mesh(obj.data)
            fn(bm)
            bm.free()

    @staticmethod
    def _uv_bounds(objects):
        """Combined UV bounding box (min_u, min_v, max_u, max_v) across the meshes, or None.

        Running min/max, not a coordinate list — dense (photogrammetry-scale) meshes would
        otherwise materialize tens of millions of tuples. Read-only: a missing UV layer is
        skipped, never created.
        """
        box = [float("inf"), float("inf"), float("-inf"), float("-inf")]

        def _gather(bm):
            uvl = bm.loops.layers.uv.active
            if uvl is None:
                return
            for face in bm.faces:
                for loop in face.loops:
                    uv = loop[uvl].uv
                    if uv.x < box[0]:
                        box[0] = uv.x
                    if uv.y < box[1]:
                        box[1] = uv.y
                    if uv.x > box[2]:
                        box[2] = uv.x
                    if uv.y > box[3]:
                        box[3] = uv.y

        for o in EditUtils._meshes(objects):
            _UvUtilsInternal._uv_read(o, _gather)
        return None if box[0] == float("inf") else tuple(box)

    @staticmethod
    def _face_areas(obj, bm):
        """(world_area_sum, uv_area_sum) over the bmesh's faces.

        World area via Newell's method, UV area via the shoelace formula — both exact for the
        simple (possibly non-convex) polygons real meshes carry; fan-triangulation would
        overcount non-convex UV faces. Read-only: a missing UV layer yields (0, 0).
        """
        from mathutils import Vector

        uvl = bm.loops.layers.uv.active
        if uvl is None:
            return 0.0, 0.0
        mw = obj.matrix_world
        world_sum = uv_sum = 0.0
        for face in bm.faces:
            pts = [mw @ loop.vert.co for loop in face.loops]
            uvs = [loop[uvl].uv for loop in face.loops]
            normal = Vector((0.0, 0.0, 0.0))
            shoelace = 0.0
            for i in range(len(pts)):
                j = (i + 1) % len(pts)
                normal += pts[i].cross(pts[j])
                shoelace += uvs[i].x * uvs[j].y - uvs[j].x * uvs[i].y
            world_sum += normal.length / 2.0
            uv_sum += abs(shoelace) / 2.0
        return world_sum, uv_sum

    @staticmethod
    def _uv_layer_is_empty(layer, eps=1e-9):
        """True when every loop UV sits at the origin — a never-unwrapped ('empty') UV set."""
        return all(abs(d.uv.x) <= eps and abs(d.uv.y) <= eps for d in layer.data)

    @staticmethod
    def _uv_layer_bbox_area(layer):
        """UV bounding-box area of a layer — a cheap 'fill' proxy for ``prefer_largest_area``
        (running min/max so dense meshes don't materialize a coordinate list)."""
        lo_x = lo_y = float("inf")
        hi_x = hi_y = float("-inf")
        for d in layer.data:
            u, v = d.uv.x, d.uv.y
            lo_x, lo_y = (u if u < lo_x else lo_x), (v if v < lo_y else lo_y)
            hi_x, hi_y = (u if u > hi_x else hi_x), (v if v > hi_y else hi_y)
        return 0.0 if lo_x == float("inf") else (hi_x - lo_x) * (hi_y - lo_y)

    @staticmethod
    def _uv_islands(bm, uv_layer, eps=1e-6):
        """Connected UV islands as lists of BMFaces — faces joined across **UV-continuous**
        edges (both sides carry the same UVs at the shared verts; a seam splits the island)."""

        def _uv_at(face, vert):
            for loop in face.loops:
                if loop.vert is vert:
                    return loop[uv_layer].uv
            return None

        def _continuous(face_a, face_b, edge):
            for v in edge.verts:
                a, b = _uv_at(face_a, v), _uv_at(face_b, v)
                if a is None or b is None or (a - b).length > eps:
                    return False
            return True

        parent = {f: f for f in bm.faces}

        def find(x):
            while parent[x] is not x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        for e in bm.edges:
            link = e.link_faces
            if len(link) < 2:
                continue
            first = link[0]
            for other in link[1:]:
                if _continuous(first, other, e):
                    parent[find(first)] = find(other)
        groups = {}
        for f in bm.faces:
            groups.setdefault(find(f), []).append(f)
        return list(groups.values())

    @staticmethod
    def _island_bounds(island, uv_layer):
        """The island's UV bounding box as ``(u_min, v_min, u_max, v_max)``."""
        us = [loop[uv_layer].uv.x for f in island for loop in f.loops]
        vs = [loop[uv_layer].uv.y for f in island for loop in f.loops]
        return (min(us), min(vs), max(us), max(vs))

    @staticmethod
    def _island_bbox_center(island, uv_layer):
        u_min, v_min, u_max, v_max = _UvUtilsInternal._island_bounds(island, uv_layer)
        return (u_min + u_max) / 2.0, (v_min + v_max) / 2.0

    @staticmethod
    def _move_island(island, uv_layer, du, dv):
        for f in island:
            for loop in f.loops:
                loop[uv_layer].uv.x += du
                loop[uv_layer].uv.y += dv

    @staticmethod
    def _distribute_in_a_row(objects, axis, spacing):
        """Lay the targeted islands of *objects* out in a row along *axis*, *spacing*
        apart — Maya's ``texDistributeShells`` (see :func:`distribute_uv_shells`).
        Returns the number of islands moved."""
        comp = 0 if str(axis).lower() == "u" else 1
        meshes = EditUtils._meshes(objects)
        # Pass 1: every targeted island's box, keyed by (mesh index, island index). Island
        # references must not escape the read (an object-mode bmesh is freed when its callback
        # returns), and the island walk is deterministic, so pass 2 re-finds each by index.
        boxes = []
        for m, o in enumerate(meshes):

            def _read(bm, obj=o, m=m):
                uvl = bm.loops.layers.uv.active
                if uvl is None:
                    return
                islands = _UvUtilsInternal._target_islands(obj, bm, uvl)
                for i, island in enumerate(islands):
                    boxes.append(((m, i), _UvUtilsInternal._island_bounds(island, uvl)))

            _UvUtilsInternal._uv_read(o, _read)
        if len(boxes) < 2:
            return 0

        # Maya's order: largest extent along the axis first (its texSortShellsByBounds);
        # the first island moves to the center of the islands' combined box, and each next
        # one sits `spacing` past the last (rightward along U, downward along V), centered
        # on the first's cross-axis center.
        boxes.sort(key=lambda kb: kb[1][comp + 2] - kb[1][comp], reverse=True)
        center_u = (min(b[0] for _, b in boxes) + max(b[2] for _, b in boxes)) / 2.0
        center_v = (min(b[1] for _, b in boxes) + max(b[3] for _, b in boxes)) / 2.0
        first_key, (u0, v0, u1, v1) = boxes[0]
        du, dv = center_u - (u0 + u1) / 2.0, center_v - (v0 + v1) / 2.0
        deltas = {first_key: (du, dv)}
        anchor = u1 + du if comp == 0 else v0 + dv
        for key, (u0, v0, u1, v1) in boxes[1:]:
            if comp == 0:
                du, dv = anchor + spacing - u0, center_v - (v0 + v1) / 2.0
                anchor = u1 + du
            else:
                du, dv = center_u - (u0 + u1) / 2.0, anchor - spacing - v1
                anchor = v0 + dv
            deltas[key] = (du, dv)

        # Pass 2: move each island by its delta.
        moved = 0
        for m, o in enumerate(meshes):

            def _apply(bm, obj=o, m=m):
                nonlocal moved
                uvl = bm.loops.layers.uv.active
                if uvl is None:
                    return
                islands = _UvUtilsInternal._target_islands(obj, bm, uvl)
                for i, island in enumerate(islands):
                    du, dv = deltas.get((m, i), (0.0, 0.0))
                    if abs(du) > 1e-9 or abs(dv) > 1e-9:
                        _UvUtilsInternal._move_island(island, uvl, du, dv)
                        moved += 1

            _UvUtilsInternal._uv_edit(o, _apply)
        return moved

    @staticmethod
    def _target_islands(obj, bm, uv_layer):
        """The islands an operation should act on: in EDIT mode only islands touched by the
        selection (Maya's "selected shells"); in object mode every island."""
        islands = _UvUtilsInternal._uv_islands(bm, uv_layer)
        if obj.mode == "EDIT":
            islands = [isl for isl in islands if any(f.select for f in isl)]
        return islands

    @staticmethod
    def _island_signature(island, uv_layer):
        """Cheap shape signature for similarity matching, invariant to the island's rotation,
        scale and position — the "same topology and shape" test behind Maya's
        ``polyUVStackSimilarShells`` (probed: it stacks a rotated AND a half-size copy onto
        the reference, so size is not part of "similar"). ``(face count, loop count,
        elongation, compactness)``: elongation = sqrt of the ratio of the loop cloud's
        principal variances (1 = isotropic, e.g. a square; 0.5 = a 2:1 rectangle),
        compactness = UV area / total variance (dimensionless; 2 for a single square face,
        1.6 for a 2:1 rectangle). Both are moments of the loop point cloud, so any two
        duplicates agree to floating-point precision whatever their placement."""
        pts = _UvUtilsInternal._island_points(island, uv_layer)
        n = len(pts)
        if n == 0:
            return (len(island), 0, 0.0, 0.0)
        cu = sum(u for u, _ in pts) / n
        cv = sum(v for _, v in pts) / n
        suu = svv = suv = 0.0
        for u, v in pts:
            du, dv = u - cu, v - cv
            suu += du * du
            svv += dv * dv
            suv += du * dv
        suu, svv, suv = suu / n, svv / n, suv / n
        mean = (suu + svv) / 2.0
        half = ((suu - svv) ** 2 / 4.0 + suv * suv) ** 0.5
        lam1, lam2 = mean + half, max(mean - half, 0.0)
        elongation = (lam2 / lam1) ** 0.5 if lam1 > 0.0 else 0.0
        area = 0.0
        for f in island:
            fpts = [loop[uv_layer].uv for loop in f.loops]
            shoelace = 0.0
            for i in range(len(fpts)):
                j = (i + 1) % len(fpts)
                shoelace += fpts[i].x * fpts[j].y - fpts[j].x * fpts[i].y
            area += abs(shoelace) / 2.0
        total_var = suu + svv
        compactness = area / total_var if total_var > 0.0 else 0.0
        return (len(island), n, elongation, compactness)

    @staticmethod
    def _islands_similar(sig_a, sig_b, tolerance):
        """True when two :func:`_island_signature` results match within *tolerance* — Maya's
        ``polyUVStackSimilarShells -tolerance`` UI range (0 = practically identical, 10 = very
        loose), normalized here to a 0-1 fractional difference of the shape descriptors
        (topology — face and loop counts — must match exactly)."""
        faces_a, loops_a, elong_a, comp_a = sig_a
        faces_b, loops_b, elong_b, comp_b = sig_b
        if faces_a != faces_b or loops_a != loops_b:
            return False
        tol = max(tolerance, 0.0) / 10.0

        def _close(x, y):
            # 1e-6 floor: duplicates computed from different coordinates agree only to
            # floating-point precision, and tolerance 0 must still accept them.
            return abs(x - y) <= max(tol * max(abs(x), abs(y)), 1e-6)

        return _close(elong_a, elong_b) and _close(comp_a, comp_b)

    @staticmethod
    def _island_points(island, uv_layer):
        """The island's loop UVs as ``(u, v)`` tuples in face/loop order — the correspondence
        two duplicated islands share (islands come out of :func:`_uv_islands` in face-index
        order, and a duplicate keeps its face and loop order)."""
        return [
            (loop[uv_layer].uv.x, loop[uv_layer].uv.y)
            for f in island
            for loop in f.loops
        ]

    @staticmethod
    def _fit_island_onto(island, uv_layer, ref_points, tolerance):
        """Move *island* onto *ref_points* with one rotate + uniform-scale + translate (a 2D
        Procrustes fit over the loop-order correspondence — Maya's ``polyUVStackSimilarShells``
        result for identical shells: rotated / scaled copies land vertex-for-vertex on the
        reference). Returns the largest UV displacement applied, or ``None`` when the islands
        don't correspond (loop counts differ, or the best fit still leaves a residual above
        the tolerance's fraction of the reference size — a mirrored copy, or a different
        shell that merely shares the bbox signature) — the island is left untouched then and
        the caller falls back to the center stack."""
        from math import atan2, cos, hypot, sin

        pts = _UvUtilsInternal._island_points(island, uv_layer)
        n = len(pts)
        if n == 0 or n != len(ref_points):
            return None
        pu = sum(u for u, _ in pts) / n
        pv = sum(v for _, v in pts) / n
        qu = sum(u for u, _ in ref_points) / n
        qv = sum(v for _, v in ref_points) / n
        sxx = sxy = pp = 0.0
        for (u, v), (ru, rv) in zip(pts, ref_points):
            du, dv, eu, ev = u - pu, v - pv, ru - qu, rv - qv
            sxx += du * eu + dv * ev
            sxy += du * ev - dv * eu
            pp += du * du + dv * dv
        if pp <= 0.0:
            return None
        theta = atan2(sxy, sxx)
        scale = hypot(sxx, sxy) / pp
        c, s = cos(theta) * scale, sin(theta) * scale
        fitted = [
            (qu + c * (u - pu) - s * (v - pv), qv + s * (u - pu) + c * (v - pv))
            for u, v in pts
        ]
        rus, rvs = [u for u, _ in ref_points], [v for _, v in ref_points]
        size = max(max(rus) - min(rus), max(rvs) - min(rvs), 1e-9)
        residual = max(
            hypot(fu - ru, fv - rv) for (fu, fv), (ru, rv) in zip(fitted, ref_points)
        )
        if residual > (max(tolerance, 0.0) / 10.0 + 1e-3) * size:
            return None
        moved = 0.0
        it = iter(fitted)
        for f in island:
            for loop in f.loops:
                u, v = next(it)
                moved = max(
                    moved, hypot(loop[uv_layer].uv.x - u, loop[uv_layer].uv.y - v)
                )
                loop[uv_layer].uv = (u, v)
        return moved

    @staticmethod
    def _reset_face_uv_rect(face, uv_layer):
        """Give *face* (a quad) an axis-aligned rectangular UV footprint, sized from its own 3D
        edge lengths — the anchor shape :func:`straighten_uv_shells` propagates across an island.
        Follow Active Quads reuses whatever UV shape the active face already has rather than
        rectangularizing it, so the seed face needs squaring up first. No-op on a non-quad."""
        if len(face.loops) != 4:
            return False
        verts = [loop.vert for loop in face.loops]
        width = (verts[0].co - verts[1].co).length
        height = (verts[1].co - verts[2].co).length
        if width <= 1e-9 or height <= 1e-9:
            return False
        for loop, (u, v) in zip(
            face.loops, ((0.0, 0.0), (width, 0.0), (width, height), (0.0, height))
        ):
            loop[uv_layer].uv = (u, v)
        return True

    @staticmethod
    def _uv_selected(loop, uv_layer, sync):
        """A loop's UV counts as selected: in UV-sync mode it follows the vertex selection, otherwise
        it carries its own per-loop UV selection flag."""
        return loop.vert.select if sync else loop[uv_layer].select

    @staticmethod
    def _farthest_pair(points):
        """Approximate a point set's two farthest-apart points (a selection's endpoints) in O(n): a
        diameter's endpoints are extremes along some direction, so scan the four ``u+v`` / ``u-v``
        diagonal extremes and take the farthest-apart pair among those four candidates. Exact for the
        "straighten a roughly-linear row of UVs" case (its endpoints ARE the bbox-diagonal extremes),
        and avoids an O(n^2) blow-up when linear-align runs over a dense object-mode UV map."""
        lo_s = hi_s = lo_d = hi_d = points[0]
        for p in points:
            s, d = p.x + p.y, p.x - p.y
            if s < lo_s.x + lo_s.y:
                lo_s = p
            if s > hi_s.x + hi_s.y:
                hi_s = p
            if d < lo_d.x - lo_d.y:
                lo_d = p
            if d > hi_d.x - hi_d.y:
                hi_d = p
        cands = (lo_s, hi_s, lo_d, hi_d)
        a, b, best = cands[0], cands[1], -1.0
        for i in range(len(cands)):
            for j in range(i + 1, len(cands)):
                dist = (cands[i] - cands[j]).length_squared
                if dist > best:
                    best, a, b = dist, cands[i], cands[j]
        return a, b

    @staticmethod
    def _mesh_similarity(a, b):
        """Similarity score (0-1) between two mesh objects from world bounding-box volume +
        vertex count — mirror of mayatk's ``_calculate_mesh_similarity``."""

        def _bb_volume(o):
            import mathutils

            cs = [o.matrix_world @ mathutils.Vector(c) for c in o.bound_box]
            return (
                (max(c.x for c in cs) - min(c.x for c in cs))
                * (max(c.y for c in cs) - min(c.y for c in cs))
                * (max(c.z for c in cs) - min(c.z for c in cs))
            )

        v1, v2 = _bb_volume(a), _bb_volume(b)
        n1, n2 = len(a.data.vertices), len(b.data.vertices)
        volume_similarity = 1 - abs(v1 - v2) / (max(v1, v2) or 1.0)
        vertex_similarity = 1 - abs(n1 - n2) / (max(n1, n2) or 1)
        return (volume_similarity + vertex_similarity) / 2


class UvUtils(_UvUtilsInternal, ptk.LoggingMixin):
    """Namespace mirror of mayatk's ``UvUtils`` (helpers also exposed module-level)."""

    #: The :meth:`pack_uvs` options each packer honors beyond the shared ones
    #: (``map_size``, ``udim``, ``coverage``, ``preserve_3d``): a panel offers,
    #: and sends, an option only while the chosen packer takes it: Blender's
    #: ``uv.pack_islands`` and xatlas. Mirror of mayatk's, but for Skip
    #: Instances: linked duplicates always share one map, which a pack edits
    #: once, so there is nothing for it to switch.
    PACK_ENGINES = {
        "standard": ("rotate", "margin"),
        "xatlas": ("rotate", "brute_force"),
    }

    @staticmethod
    def calculate_uv_padding(map_size: int, normalize: bool = False, factor: int = 256):
        """The texture gutter for a given map size — Blender-side name for the ecosystem rule.

        Delegates to :meth:`pythontk.MathUtils.calculate_uv_padding`, the same primitive
        mayatk's identically-named helper wraps, so a map packed in one DCC (or
        round-tripped through RizomUV) keeps its gutter when repacked in the other. No
        second copy of the rule to drift.

        Parameters:
            map_size (int): Texture size in pixels (width or height).
            normalize (bool): Return the padding as a fraction of the tile instead of pixels.
            factor (int): Divisor setting the gutter. 256 = 1/256 of the tile.

        Returns:
            (float) Padding in pixels, or normalized to UV units when ``normalize``.

        Note the normalized result is map-size-INVARIANT (``(size/256)/size`` == 1/256):
        4 px at 1024, 8 px at 2048, 16 px at 4096 — always the same fraction of the tile.
        """
        return ptk.MathUtils.calculate_uv_padding(
            map_size, normalize=normalize, factor=factor
        )

    @staticmethod
    def move_uvs(objects, du=0.0, dv=0.0):
        """Translate the UVs of the given mesh object(s) by ``(du, dv)`` — "move to UV space"
        (whole UV map)."""

        def _shift(bm):
            uvl = bm.loops.layers.uv.verify()
            for face in bm.faces:
                for loop in face.loops:
                    loop[uvl].uv.x += du
                    loop[uvl].uv.y += dv

        for o in EditUtils._meshes(objects):
            _UvUtilsInternal._uv_edit(o, _shift)

    @staticmethod
    @CoreUtils.undoable
    def move_to_uv_space(objects, u, v, relative=True):
        """Move the UVs of *objects* by ``(u, v)`` — or, with ``relative=False``, onto that
        point — mirror of mayatk's ``UvUtils.move_to_uv_space`` (what tentacle's Shell Xform
        move pad calls). Like :func:`move_uvs`, each mesh's whole UV map moves (Maya moves the
        UVs of the given components)."""
        if relative:
            UvUtils.move_uvs(objects, du=u, dv=v)
            return

        def _place(bm):
            uvl = bm.loops.layers.uv.verify()
            for face in bm.faces:
                for loop in face.loops:
                    loop[uvl].uv = (u, v)

        for o in EditUtils._meshes(objects):
            _UvUtilsInternal._uv_edit(o, _place)

    @staticmethod
    def get_uv_bounds(objects):
        """The UV-space bounding box of *objects*, as one box over the whole input —
        mirror of mayatk's ``get_uv_bounds``.

        Parameters:
            objects: Mesh object(s).

        Returns:
            tuple: ``(u_min, v_min, u_max, v_max)``, or None when the input
            resolves to no UVs.
        """
        # Running min/max rather than collecting every UV: the move pad calls this
        # on each arrow press, and a dense mesh would otherwise allocate a tuple
        # per loop just to reduce it immediately.
        box = []

        def _read(bm):
            uvl = bm.loops.layers.uv.active
            if uvl is None:
                return
            for face in bm.faces:
                for loop in face.loops:
                    uv = loop[uvl].uv
                    if box:
                        box[0] = min(box[0], uv.x)
                        box[1] = min(box[1], uv.y)
                        box[2] = max(box[2], uv.x)
                        box[3] = max(box[3], uv.y)
                    else:
                        box[:] = (uv.x, uv.y, uv.x, uv.y)

        for o in EditUtils._meshes(objects):
            _UvUtilsInternal._uv_read(o, _read)

        return tuple(box) if box else None

    @staticmethod
    def get_uv_triangles(obj, uv_set=None, faces=None):
        """``(N, 3, 2)`` array of *obj*'s UV-space triangles for *uv_set* —
        mirror of mayatk's ``get_uv_triangles``.

        The raw geometry of a UV layout, over Blender's own loop triangulation
        (loop-indexed, so a seam keeps each side's UVs), for UV area / bounds /
        coverage math (:meth:`pythontk.ImgUtils.rasterize_uv_triangles`).

        Parameters:
            obj: A mesh object.
            uv_set: UV layer name. The active layer when omitted.
            faces: Polygon indices: only their triangles (part of a layout).
                Every polygon when omitted.

        Returns:
            ``(N, 3, 2)`` float array of ``(u, v)`` corners; ``(0, 3, 2)`` when
            the layer is missing or the mesh has no faces.
        """
        me = getattr(obj, "data", None)
        if getattr(me, "is_editmode", False):
            # A mesh being edited holds no UV data in its layers (measured, Blender 5.1: a layer's data has
            # length 0 in Edit Mode): the edit is written back, and a copy, which is not being edited, is read.
            import bpy

            obj.update_from_editmode()
            active = me.uv_layers.active.name if me.uv_layers.active else None
            scratch = me.copy()
            try:
                return UvUtils._uv_triangles(scratch, uv_set, faces, active)
            finally:
                bpy.data.meshes.remove(scratch)
        return UvUtils._uv_triangles(me, uv_set, faces)

    @staticmethod
    def _uv_triangles(me, uv_set=None, faces=None, active=None):
        """Body of :meth:`get_uv_triangles` over mesh data *me* (*active*: the layer read when *uv_set* names
        none, for a copy whose own active layer is not its source's)."""
        import numpy as np

        empty = np.zeros((0, 3, 2), dtype=np.float64)
        layers = getattr(me, "uv_layers", None)
        if not layers:
            return empty
        layer = layers.get(uv_set or active) if (uv_set or active) else layers.active
        if layer is None:
            return empty
        me.calc_loop_triangles()
        count = len(me.loop_triangles)
        if not count:
            return empty
        loops = np.empty(count * 3, dtype=np.int64)
        me.loop_triangles.foreach_get("loops", loops)
        # float32, the property's own type: a float64 buffer makes foreach_get
        # convert per element (measured 3x slower, Blender 5.1). The loop-triangle
        # indices measured the same in every int buffer (int32, intc, int64).
        uv = np.empty(len(me.loops) * 2, dtype=np.float32)
        layer.data.foreach_get("uv", uv)
        triangles = uv.astype(np.float64).reshape(-1, 2)[loops].reshape(count, 3, 2)
        if faces is None:
            return triangles
        of_face = np.empty(count, dtype=np.int32)
        me.loop_triangles.foreach_get("polygon_index", of_face)
        return triangles[np.isin(of_face, np.asarray(list(faces), dtype=np.int64))]

    @classmethod
    def get_texture_footprint(cls, path: str, faces: Optional[dict] = None) -> tuple:
        """The part of the map at *path* that *faces* read, as UV triangles: what a change to the map limited
        to a mesh, or to some of its faces, may touch (the Color Swap's *Limit to Selection*;
        ``ptk.ImgUtils.uv_region_mask`` makes its mask). Mirror of mayatk's.

        Each face is read in the UV map its Image Texture node is given (a UV Map node's; the mesh's render UV
        map where it is given none): in each of them, where several nodes of its material read the map.

        Parameters:
            path: The texture file, an absolute path (matched as ``TexturePathEditor.readers`` matches).
            faces: ``{mesh object, or its name: polygon indices, or None for all of it}``. The selection when
                omitted: the selected faces of the meshes in Edit Mode, else the selected meshes whole.

        Returns:
            ``(part, rest)``: ``(N, 3, 2)`` float arrays of ``(u, v)`` corners (:meth:`get_uv_triangles`):
            the triangles of the faces among *faces* that read the map, and of every other face that reads it.
            Both empty where no image reads it.

        Raises:
            ValueError: a node reads the map through a mapping that repeats or offsets it, through coordinates
                that are no UV map, or as a tiled (UDIM) set: the faces' UVs then do not say which texels are
                theirs.
        """
        import bpy
        import numpy as np
        from blendertk.mat_utils._mat_utils import MatUtils
        from blendertk.mat_utils.texture_path_editor import TexturePathEditor

        named = (bpy.data.images.get(name) for name in TexturePathEditor().readers(path))
        images = [image for image in named if image is not None]
        if any(image.source == "TILED" for image in images):
            raise ValueError("The map is a tiled (UDIM) set: no one part to limit to.")
        reading = {}  # material -> the UV maps its nodes read the image through (None: the mesh's render UV map)

        def uv_maps(material) -> set:
            """Asked only of a material a face wears: a node that does not read the map one to one raises."""
            if material not in reading:
                nodes = MatUtils._iter_image_nodes(material.node_tree) if material.node_tree else ()
                reading[material] = {cls._node_uv_map(node) for _chain, node in nodes if node.image in images}
            return reading[material]

        if faces is None:
            picked = {}
            for obj in CoreUtils.selected_objects():
                if obj.type != "MESH":
                    continue
                picked[obj] = None
                if obj.mode == "EDIT":
                    obj.update_from_editmode()
                    chosen = np.zeros(len(obj.data.polygons), dtype=bool)
                    obj.data.polygons.foreach_get("select", chosen)
                    picked[obj] = np.flatnonzero(chosen)
        else:
            picked = {bpy.data.objects.get(o) if isinstance(o, str) else o: ids for o, ids in dict(faces).items()}
        part, rest = [np.zeros((0, 3, 2))], [np.zeros((0, 3, 2))]
        for obj in bpy.data.objects if images else ():
            if obj.type != "MESH" or not len(obj.material_slots):
                continue
            worn = np.zeros(len(obj.data.polygons), dtype=np.int32)
            obj.data.polygons.foreach_get("material_index", worn)
            worn = np.minimum(worn, len(obj.material_slots) - 1)  # past the slots: Blender shows the last one
            for slot, held in enumerate(obj.material_slots):
                ids = np.flatnonzero(worn == slot)
                if held.material is None or not len(ids) or not uv_maps(held.material):
                    continue
                if obj not in picked:
                    mine = ids[:0]
                elif picked[obj] is None:
                    mine = ids
                else:
                    mine = np.intersect1d(ids, np.asarray(list(picked[obj]), dtype=ids.dtype))
                others = np.setdiff1d(ids, mine)
                render = next((layer.name for layer in obj.data.uv_layers if layer.active_render), None)
                for uv_map in sorted({name or render or "" for name in uv_maps(held.material)}):
                    if len(mine):
                        part.append(cls.get_uv_triangles(obj, uv_map or None, faces=mine))
                    if len(others):
                        rest.append(cls.get_uv_triangles(obj, uv_map or None, faces=others))
        return np.concatenate(part), np.concatenate(rest)

    @classmethod
    def _node_uv_map(cls, node, _socket: str = "Vector"):
        """The UV map an Image Texture *node* reads its image through (None: the mesh's render UV map), followed
        back through a Mapping node that changes nothing. Raises ``ValueError`` where it is no plain UV map
        (:meth:`get_texture_footprint`)."""
        if node.type == "TEX_IMAGE" and node.projection != "FLAT":
            raise ValueError("The map is not read through a UV map.")
        socket = node.inputs.get(_socket)
        if socket is None or not socket.is_linked:
            if node.type == "TEX_IMAGE":
                return None
            raise ValueError("The map is not read through a UV map.")
        link = socket.links[0]
        source = link.from_node
        if source.type == "UVMAP":
            return source.uv_map or None
        if source.type == "TEX_COORD" and link.from_socket.name == "UV":
            return None
        if source.type == "MAPPING":
            plain = {"Location": 0.0, "Rotation": 0.0, "Scale": 1.0}
            for name, value in plain.items():
                held = source.inputs[name]
                if held.is_linked or any(abs(float(v) - value) > 1e-6 for v in held.default_value):
                    raise ValueError("The map is placed with a repeat or an offset.")
            return cls._node_uv_map(source)
        raise ValueError("The map is not read through a UV map.")

    @staticmethod
    def get_uv_world_triangles(obj, uv_set=None):
        """*obj*'s UV-space triangles paired with the world-space corners they map —
        mirror of mayatk's ``get_uv_world_triangles``.

        The triangles of :meth:`get_uv_triangles` (Blender's loop triangulation, in
        its order), each with its corners' world positions: what relates a layout to
        the surface it covers. ``ptk.ImgUtils.uv_axis_scale`` reads from them how
        much surface each UV axis spans (a layout stretched to fill its square shows
        its stretch).

        Parameters:
            obj: A mesh object; its own ``matrix_world`` places the corners, so each
                object sharing a mesh stands where it stands.
            uv_set: UV layer name. The active layer when omitted.

        Returns:
            ``(uvs, points)``: ``(N, 3, 2)`` UV corners and ``(N, 3, 3)`` world
            corners, row for row; both empty when the layer is missing or the mesh
            has no faces.
        """
        import numpy as np

        uvs = UvUtils.get_uv_triangles(obj, uv_set)
        if not len(uvs):
            return uvs, np.zeros((0, 3, 3), dtype=np.float64)
        me = obj.data  # its loop triangles are current: get_uv_triangles built them
        loops = np.empty(len(me.loop_triangles) * 3, dtype=np.int64)
        me.loop_triangles.foreach_get("loops", loops)
        vertex_of = np.empty(len(me.loops), dtype=np.int64)
        me.loops.foreach_get("vertex_index", vertex_of)
        co = np.empty(len(me.vertices) * 3, dtype=np.float32)
        me.vertices.foreach_get("co", co)
        w = np.array(obj.matrix_world, dtype=np.float64)
        world = co.astype(np.float64).reshape(-1, 3) @ w[:3, :3].T + w[:3, 3]
        return uvs, world[vertex_of[loops]].reshape(len(uvs), 3, 3)

    @staticmethod
    def get_neighbor_shell_bounds(objects):
        """Per-island UV boxes that share *objects*' UV space, excluding their own —
        mirror of mayatk's ``get_neighbor_shell_bounds``.

        The pool is every mesh whose **active UV layer name** matches the input's:
        that name is what makes two meshes share one UV space, so a mesh on a
        different layer (a lightmap channel, say) is not a neighbor even where
        its UVs occupy the same numbers. Visibility is deliberately not consulted
        — a hidden mesh still owns its place in the layout.

        Unlike the Maya twin this excludes **every** island of the input objects,
        not just the selected ones: :func:`move_uvs` shifts an object's whole UV
        map, so all of its islands travel together and none can be parked
        against.

        Parameters:
            objects: Mesh object(s) — the UVs that are about to move.

        Returns:
            list: ``(u_min, v_min, u_max, v_max)`` per neighboring island,
            unordered. Empty when the input is alone in its UV layer.
        """
        import bpy

        moving = EditUtils._meshes(objects)
        if not moving:
            return []

        uv_names = set()
        for o in moving:
            layer = o.data.uv_layers.active
            if layer is not None:
                uv_names.add(layer.name)
        if not uv_names:
            return []

        moving_data = {o.data for o in moving}
        boxes = []
        for obj in bpy.data.objects:
            if obj.type != "MESH" or obj.data in moving_data:
                continue
            layer = obj.data.uv_layers.active
            if layer is None or layer.name not in uv_names:
                continue

            def _read(bm, out=boxes):
                uvl = bm.loops.layers.uv.active
                if uvl is None:
                    return
                for island in _UvUtilsInternal._uv_islands(bm, uvl):
                    box = None
                    for face in island:
                        for loop in face.loops:
                            uv = loop[uvl].uv
                            box = (
                                (
                                    min(box[0], uv.x),
                                    min(box[1], uv.y),
                                    max(box[2], uv.x),
                                    max(box[3], uv.y),
                                )
                                if box
                                else (uv.x, uv.y, uv.x, uv.y)
                            )
                    if box:
                        out.append(box)

            _UvUtilsInternal._uv_read(obj, _read)
        return boxes

    @classmethod
    # The whole body in the window's view layer + context: windowless, the
    # capture/restore read and wrote the scene's default layer while the
    # transfer's selection landed in the window's.
    @CoreUtils.window_context_override()
    def transfer_uvs_to_similar(cls, source, candidates=None, tolerance=0.9):
        """Transfer UVs from one source mesh to every geometrically similar mesh — mirror of
        mayatk's ``transfer_uvs_to_similar`` (fan one source out to look-alike targets matched
        by bounding-box volume + vertex count).

        Linked duplicates of the source are excluded (they share its mesh datablock, so their
        UVs already match — Blender's analog of Maya's true instances), and each candidate
        linked-duplicate group receives one transfer via a single representative (the shared
        datablock covers the rest). The transfer itself is the native Data-Transfer op with
        **TOPOLOGY** loop mapping — the Blender analog of the component-based
        ``sampleSpace=4`` mtk's transfer uses: the targets are duplicates, so matching by
        topology (not spatial proximity) survives them being moved apart. Run under
        ``window_context_override`` so it works headless / from the Qt-pump state.

        Parameters:
            source: The mesh object whose UVs are copied (must be a single mesh).
            candidates: Pool to search for similar meshes; None (default) = every scene mesh.
            tolerance (float): Minimum similarity score (0-1) a candidate must reach.

        Returns:
            list: the target objects that received the transfer.
        """
        import bpy

        src_meshes = EditUtils._meshes(source)
        if len(src_meshes) != 1:
            raise ValueError(
                f"source must resolve to exactly one mesh (got {len(src_meshes)})."
            )
        src = src_meshes[0]

        pool = EditUtils._meshes(
            candidates if candidates is not None else list(bpy.context.scene.objects)
        )
        seen_data = {src.data.name}  # source + its linked duplicates are excluded
        targets = []
        for t in pool:
            if t is src or t.data.name in seen_data:
                continue
            seen_data.add(t.data.name)  # one representative per linked group
            if cls._mesh_similarity(src, t) >= tolerance:
                targets.append(t)

        if targets:
            with CoreUtils.preserved_selection():
                CoreUtils.select([src, *targets])  # src active
                bpy.ops.object.data_transfer(
                    data_type="UV",
                    loop_mapping="TOPOLOGY",
                    layers_select_src="ACTIVE",
                    layers_select_dst="ACTIVE",
                )
        return sorted(targets, key=lambda o: o.name)

    @staticmethod
    def scale_uvs(objects, su=1.0, sv=1.0, pivot=(0.0, 0.0)):
        """Scale the UVs of the given mesh object(s) by ``(su, sv)`` about ``pivot`` (UV-space
        point, default the 0-1 origin) — whole-map scale, e.g. shrinking a packed map into a
        fraction of its tile anchored at the tile corner (the rizom bridge's UV_AREA math)."""
        pu, pv = pivot

        def _scale(bm):
            uvl = bm.loops.layers.uv.verify()
            for face in bm.faces:
                for loop in face.loops:
                    uv = loop[uvl].uv
                    uv.x = pu + (uv.x - pu) * su
                    uv.y = pv + (uv.y - pv) * sv

        for o in EditUtils._meshes(objects):
            _UvUtilsInternal._uv_edit(o, _scale)

    @staticmethod
    def transform_uvs(objects, flip_u=False, flip_v=False, angle=0.0, per_shell=False):
        """Flip and/or rotate (``angle`` degrees, CCW) the UVs of the given mesh object(s).

        ``per_shell=False`` (default): one shared pivot at the combined UV bounding-box center
        across every targeted object, so a multi-object map stays aligned (whole-map transform).
        ``per_shell=True``: each UV island (:func:`_target_islands` — selection-touched in EDIT
        mode, every island in object mode) transforms independently about its own bbox center.
        """
        import math

        cos_a, sin_a = math.cos(math.radians(angle)), math.sin(math.radians(angle))

        def _rotate(u, v):
            if flip_u:
                u = -u
            if flip_v:
                v = -v
            if angle:
                u, v = u * cos_a - v * sin_a, u * sin_a + v * cos_a
            return u, v

        if per_shell:

            def _apply_per_shell(bm, obj):
                uvl = bm.loops.layers.uv.verify()
                for island in _UvUtilsInternal._target_islands(obj, bm, uvl):
                    pu, pv = _UvUtilsInternal._island_bbox_center(island, uvl)
                    for face in island:
                        for loop in face.loops:
                            uv = loop[uvl].uv
                            u, v = _rotate(uv.x - pu, uv.y - pv)
                            uv.x, uv.y = u + pu, v + pv

            for o in EditUtils._meshes(objects):
                _UvUtilsInternal._uv_edit(
                    o, lambda bm, obj=o: _apply_per_shell(bm, obj)
                )
            return

        box = _UvUtilsInternal._uv_bounds(objects)
        if box is None:
            return
        pu, pv = (box[0] + box[2]) / 2.0, (box[1] + box[3]) / 2.0

        def _apply(bm):
            uvl = bm.loops.layers.uv.verify()
            for face in bm.faces:
                for loop in face.loops:
                    uv = loop[uvl].uv
                    u, v = _rotate(uv.x - pu, uv.y - pv)
                    uv.x, uv.y = u + pu, v + pv

        for o in EditUtils._meshes(objects):
            _UvUtilsInternal._uv_edit(o, _apply)

    @staticmethod
    @CoreUtils.undoable
    def rotate_uvs(objects, angle):
        """Rotate the UVs of *objects* by *angle* degrees, counter-clockwise, about their shared
        centroid — mirror of mayatk's ``UvUtils.rotate_uvs``: the mean of the distinct UV
        points (one per UV vertex, as Maya counts UVs) across every object. Like :func:`move_uvs`,
        each mesh's whole UV map turns. Returns the number of UV points rotated (0: none)."""
        import math

        meshes = EditUtils._meshes(objects)
        points = {}  # (mesh index, vert index, rounded u, rounded v) -> (u, v)
        for m, o in enumerate(meshes):

            def _read(bm, m=m):
                uvl = bm.loops.layers.uv.active
                if uvl is None:
                    return
                for face in bm.faces:
                    for loop in face.loops:
                        uv = loop[uvl].uv
                        key = (m, loop.vert.index, round(uv.x, 6), round(uv.y, 6))
                        points[key] = (uv.x, uv.y)

            _UvUtilsInternal._uv_read(o, _read)
        if not points:
            return 0
        pu = sum(p[0] for p in points.values()) / len(points)
        pv = sum(p[1] for p in points.values()) / len(points)
        cos_a, sin_a = math.cos(math.radians(angle)), math.sin(math.radians(angle))

        def _turn(bm):
            uvl = bm.loops.layers.uv.active
            if uvl is None:
                return
            for face in bm.faces:
                for loop in face.loops:
                    uv = loop[uvl].uv
                    du, dv = uv.x - pu, uv.y - pv
                    uv.x, uv.y = pu + du * cos_a - dv * sin_a, pv + du * sin_a + dv * cos_a

        for o in meshes:
            _UvUtilsInternal._uv_edit(o, _turn)
        return len(points)

    @staticmethod
    @CoreUtils.undoable
    def mirror_uvs(objects, axis="u", per_shell=True, preserve_position=True):
        """Mirror UVs across U or V — mirror of ``mtk.UvUtils.mirror_uvs``.

        ``preserve_position=True`` (default): footprint-preserving reassignment.
        The exact set of UV points stays put; only which UV lands on which point
        changes, matched over the island's distinct UV points as mayatk matches
        its UVs (``ptk.PointCloud.match_one_to_one``: a symmetric island pairs
        outright), so the loops of one point move together and the shell's
        silhouette in UV space is unchanged. ``preserve_position=False`` performs a
        real geometric flip via :func:`transform_uvs` instead.

        ``per_shell=True`` (default): each UV island (:func:`_target_islands`) is its own group,
        mirrored about its own bbox center. ``per_shell=False``: every island of a given object is
        combined into ONE group about that object's own bbox center — a deliberate relaxation of
        Maya's whole-*selection* grouping (which spans every selected object into a single point
        set); grouping stays per-object here so multi-object edit sessions don't need cross-object
        bmesh handles held open simultaneously.

        EDIT mode targets only islands touched by the selection; object mode targets every island.
        """
        axis_norm = (axis or "u").lower()
        flip_u = axis_norm in ("u", "h", "horizontal")
        flip_v = not flip_u

        if not preserve_position:
            UvUtils.transform_uvs(
                objects, flip_u=flip_u, flip_v=flip_v, per_shell=per_shell
            )
            return

        meshes = EditUtils._meshes(objects)
        if not meshes:
            return

        # Phase 1 — read (never held across calls: object-mode bmeshes are freed as soon as the
        # reading callback returns, so islands are captured as plain (face_index, loop_pos, u, v)
        # tuples rather than BMFace/BMLoop references).
        per_obj_islands = []  # [(obj, [island_points, ...])]
        for o in meshes:
            islands = []

            def _read(bm, islands=islands, obj=o):
                uvl = bm.loops.layers.uv.active
                if uvl is None:
                    return
                for island in _UvUtilsInternal._target_islands(obj, bm, uvl):
                    pts = [
                        (f.index, li, loop[uvl].uv.x, loop[uvl].uv.y)
                        for f in island
                        for li, loop in enumerate(f.loops)
                    ]
                    if pts:
                        islands.append(pts)

            _UvUtilsInternal._uv_read(o, _read)
            if islands:
                per_obj_islands.append((o, islands))

        if not per_obj_islands:
            return

        # Phase 2 — group (per_shell: one group per island; else: one group per object) and solve
        # the assignment for each group independently.
        if per_shell:
            groups = [(o, isl) for o, islands in per_obj_islands for isl in islands]
        else:
            groups = [
                (o, [pt for isl in islands for pt in isl])
                for o, islands in per_obj_islands
            ]

        updates = {}  # obj -> {(face_index, loop_pos): (u, v)}
        for o, pts in groups:
            # The loops of one UV point move as one: match the distinct points.
            points = sorted({(u, v) for _, _, u, v in pts})
            us = [u for u, _ in points]
            vs = [v for _, v in points]
            center_u, center_v = (min(us) + max(us)) / 2.0, (min(vs) + max(vs)) / 2.0
            targets = [
                (2 * center_u - u, v) if flip_u else (u, 2 * center_v - v)
                for u, v in points
            ]
            slots = ptk.PointCloud.match_one_to_one(targets, points, 1e-5)
            moved = {point: points[slot] for point, slot in zip(points, slots)}
            obj_map = updates.setdefault(o, {})
            for face_index, loop_pos, u, v in pts:
                obj_map[(face_index, loop_pos)] = moved[(u, v)]

        # Phase 3 — write back, one fresh bmesh handle per object.
        for o, mapping in updates.items():

            def _write(bm, mapping=mapping):
                uvl = bm.loops.layers.uv.verify()
                for f in bm.faces:
                    for li, loop in enumerate(f.loops):
                        coord = mapping.get((f.index, li))
                        if coord is not None:
                            loop[uvl].uv = coord

            _UvUtilsInternal._uv_edit(o, _write)

    @staticmethod
    @CoreUtils.undoable
    @CoreUtils.selected
    def pin_uvs(objects=None, pin=True, selected_only=None, whole_shells=False):
        """Pin / unpin the meshes' UVs -- one undo step; mirror of mayatk's
        ``UvUtils.pin_uvs``. *objects* None is the selection; *selected_only*
        None takes the mode's scope: in Edit Mode the selected vertices' UVs, in
        Object Mode the whole map (:meth:`_pin_uv_loops` has the rest).

        Returns:
            list: The meshes; ``[]`` for none.
        """
        meshes = list(EditUtils._meshes(objects))
        if selected_only is None:
            selected_only = any(o.mode == "EDIT" for o in meshes)
        UvUtils._pin_uv_loops(meshes, pin, selected_only, whole_shells)
        return meshes

    @staticmethod
    def _pin_uv_loops(objects, pin=True, selected_only=True, whole_shells=False):
        """Pin/unpin UVs (bmesh ``pin_uv``). ``selected_only`` restricts to the UVs of selected
        verts (the 3D-edit-mode workflow — no UV editor needed); object mode pins all.
        ``whole_shells`` widens ``selected_only`` to every UV of the islands the selection
        touches (:func:`_target_islands` — the set shell operations such as
        :func:`stack_uv_shells` act on), so a shell pins as a whole."""

        def _pin(bm, obj):
            uvl = bm.loops.layers.uv.verify()
            if selected_only and whole_shells:
                for island in _UvUtilsInternal._target_islands(obj, bm, uvl):
                    for face in island:
                        for loop in face.loops:
                            loop[uvl].pin_uv = pin
                return
            for face in bm.faces:
                for loop in face.loops:
                    if selected_only and not loop.vert.select:
                        continue
                    loop[uvl].pin_uv = pin

        for o in EditUtils._meshes(objects):
            _UvUtilsInternal._uv_edit(o, lambda bm, obj=o: _pin(bm, obj))

    @staticmethod
    def get_texel_density(objects, map_size):
        """Texel density (px per scene unit) of the meshes' faces against a ``map_size`` map —
        mirror of ``mtk.get_texel_density``: ``sqrt(uv_area / world_area) * map_size``.
        Returns 0 when either area is zero."""
        from math import sqrt

        totals = [0.0, 0.0]

        def _accumulate(o):
            def _sum(bm):
                w, u = _UvUtilsInternal._face_areas(o, bm)
                totals[0] += w
                totals[1] += u

            return _sum

        for o in EditUtils._meshes(objects):
            _UvUtilsInternal._uv_read(o, _accumulate(o))
        world_sum, uv_sum = totals
        if not world_sum or not uv_sum:
            return 0
        return sqrt(uv_sum / world_sum) * map_size

    @staticmethod
    @CoreUtils.undoable
    def set_texel_density(objects, density=1.0, map_size=4096):
        """Scale each object's UVs (about its own UV bbox center) to the target texel density —
        mirror of ``mtk.set_texel_density``. Per-OBJECT, not per-UV-shell (documented divergence:
        Maya scales each shell about its own center; shell detection is deferred until needed)."""
        for o in EditUtils._meshes(objects):
            current = UvUtils.get_texel_density(o, map_size)
            if not current:
                continue
            scale = density / current
            box = _UvUtilsInternal._uv_bounds(o)
            pu, pv = (box[0] + box[2]) / 2.0, (box[1] + box[3]) / 2.0

            def _scale(bm):
                uvl = bm.loops.layers.uv.verify()
                for face in bm.faces:
                    for loop in face.loops:
                        uv = loop[uvl].uv
                        uv.x = pu + (uv.x - pu) * scale
                        uv.y = pv + (uv.y - pv) * scale

            _UvUtilsInternal._uv_edit(o, _scale)

    @staticmethod
    @CoreUtils._object_mode
    def delete_extra_uv_sets(objects):
        """Remove all but the first UV map on the given mesh object(s) — "Cleanup UV Sets"."""
        for o in EditUtils._meshes(objects):
            while len(o.data.uv_layers) > 1:
                o.data.uv_layers.remove(o.data.uv_layers[-1])

    @staticmethod
    @CoreUtils._object_mode
    def cleanup_uv_sets(
        objects,
        *,
        remove_empty=True,
        keep_only_primary=False,
        rename_to_map1=True,
        force_rename=False,
        prefer_largest_area=True,
        dry_run=False,
    ):
        """Standardize / clean up the UV sets (``uv_layers``) of the given mesh object(s).

        Blender counterpart of ``mtk.Diagnostics.cleanup_uv_sets`` (same options + report shape):

        - ``prefer_largest_area`` — pick the set with the largest UV footprint as the one to keep,
          instead of the first (index-0) set.
        - ``remove_empty`` — delete non-primary sets whose every UV sits at the origin (unmapped).
        - ``keep_only_primary`` — delete *all* non-primary sets (supersedes ``remove_empty``).
        - ``rename_to_map1`` — rename the kept set to :data:`DEFAULT_UV_SET` (``map1``).
        - ``force_rename`` — when a different set is already named ``map1``, overwrite it (delete the
          clash) instead of skipping the rename.
        - ``dry_run`` — compute the plan and report it, changing nothing.

        Returns one :class:`UvSetCleanupResult` per processed mesh. (Blender can't cheaply reorder
        ``uv_layers`` to index 0 the way Maya does, so the kept set is standardized by *name* only;
        when other sets are removed it lands at index 0 anyway.)
        """
        results = []
        for o in EditUtils._meshes(objects):
            me = o.data
            layers = list(me.uv_layers)
            initial = [layer.name for layer in layers]
            if not layers:
                results.append(
                    UvSetCleanupResult(
                        object=o.name,
                        error="no UV sets",
                        initial_sets=[],
                        primary_set=None,
                        deleted=[],
                        final_name=None,
                    )
                )
                continue

            if prefer_largest_area:
                nonempty = [
                    layer
                    for layer in layers
                    if not _UvUtilsInternal._uv_layer_is_empty(layer)
                ]
                primary = max(
                    nonempty or layers, key=_UvUtilsInternal._uv_layer_bbox_area
                )
            else:
                primary = layers[0]
            primary_name = primary.name

            if keep_only_primary:
                to_delete = [layer for layer in layers if layer != primary]
            elif remove_empty:
                to_delete = [
                    layer
                    for layer in layers
                    if layer != primary and _UvUtilsInternal._uv_layer_is_empty(layer)
                ]
            else:
                to_delete = []

            final_name = primary_name
            if rename_to_map1 and primary_name != DEFAULT_UV_SET:
                # only a 'map1' that will SURVIVE cleanup blocks the rename — one already queued for
                # deletion (keep_only_primary / remove_empty) frees the name, so the rename proceeds.
                clash = next(
                    (
                        layer
                        for layer in layers
                        if layer.name == DEFAULT_UV_SET
                        and layer != primary
                        and layer not in to_delete
                    ),
                    None,
                )
                if clash is None:
                    final_name = DEFAULT_UV_SET
                elif force_rename:
                    final_name = DEFAULT_UV_SET
                    to_delete.append(clash)
                # else: a surviving 'map1' with force off → skip the rename.

            delete_names = [layer.name for layer in to_delete]
            if not dry_run:
                for (
                    name
                ) in delete_names:  # by name — removing invalidates other layer refs
                    layer = me.uv_layers.get(name)
                    if layer is not None:
                        me.uv_layers.remove(layer)
                if final_name != primary_name:
                    kept = me.uv_layers.get(primary_name)
                    if kept is not None:
                        kept.name = final_name

            results.append(
                UvSetCleanupResult(
                    object=o.name,
                    error=None,
                    initial_sets=initial,
                    primary_set=primary_name,
                    deleted=delete_names,
                    final_name=final_name,
                )
            )
        return results

    @classmethod
    def _is_bakeable_lightmap(
        cls, obj, uv_set: str, overlap_tolerance: float = LIGHTMAP_OVERLAP_TOLERANCE
    ) -> bool:
        """Body of :meth:`UvDiagnostics.is_bakeable_lightmap` -- kept here, where
        :meth:`create_lightmap_uvs` asks it (``uv_utils`` ranks below the
        diagnostics)."""
        import numpy as np

        if not uv_set:
            return False  # never the active layer by default: name the lightmap set
        uv_tris = cls.get_uv_triangles(obj, uv_set)
        count = len(uv_tris)
        if not count:
            return False
        me = obj.data  # get_uv_triangles has just refreshed its loop triangles
        verts = np.empty(count * 3, dtype=np.int64)
        me.loop_triangles.foreach_get("vertices", verts)
        co = np.empty(len(me.vertices) * 3, dtype=np.float32)  # see get_uv_triangles
        me.vertices.foreach_get("co", co)
        pts = co.astype(np.float64).reshape(-1, 3)[verts].reshape(count, 3, 3)

        if uv_tris.min() < -1e-4 or uv_tris.max() > 1.0 + 1e-4:
            return False
        e1, e2 = uv_tris[:, 1] - uv_tris[:, 0], uv_tris[:, 2] - uv_tris[:, 0]
        if 0.5 * np.abs(e1[:, 0] * e2[:, 1] - e1[:, 1] * e2[:, 0]).sum() < 1e-6:
            return False  # degenerate: everything stacked on a point or a line
        overlaps, covered = ptk.UvTransfer.layout_overlaps(uv_tris, pts)
        return covered > 0 and overlaps <= overlap_tolerance * covered

    @staticmethod
    def find_lightmap_uv_set(obj):
        """Name of *obj*'s existing lightmap UV layer, or ``None``: the body of
        ``UvDiagnostics.find_lightmap_uv_set`` (mayatk's home for it), kept here for
        the parts below the diagnostics.

        Matches :data:`LIGHTMAP_UV_SET` and the conventional alternatives case-tolerantly (any
        layer whose name contains "lightmap", or one of the known aliases). Never the first
        (index-0 texture) layer — a lightmap is the *second* channel — so an only-layer scene
        returns ``None`` and the baker creates a dedicated one.
        """
        me = getattr(obj, "data", None)
        layers = list(getattr(me, "uv_layers", []) or [])
        if len(layers) < 2:
            # A single UV layer is the texture channel; never treat it as the lightmap.
            return None
        for layer in layers[1:]:
            name = layer.name.strip().lower()
            if "lightmap" in name or name in _LIGHTMAP_UV_NAMES:
                return layer.name
        return None

    @staticmethod
    def reorder_uv_sets(obj, new_order) -> None:
        """Put *obj*'s UV maps in *new_order* (mirror of
        ``mtk.UvUtils.reorder_uv_sets``).

        Blender offers no move -- the UV Maps panel holds add and remove
        alone, and the API no method (measured on 5.1.2) -- so every map from
        the first slot that changes on is rebuilt in order behind it, its UVs
        and name kept, and which map is active and which renders: a bake on
        them stays valid, and whatever names a map by name still finds it.
        UV-editor state on a rebuilt map (pins, selection) is not carried.
        Linked duplicates share the mesh, and so the order. Object mode.

        Raises:
            ValueError: *new_order* does not name exactly the mesh's UV maps.
        """
        import array

        me = getattr(obj, "data", obj)
        layers = me.uv_layers
        names = [layer.name for layer in layers]
        new_order = list(new_order)
        if sorted(names) != sorted(new_order):
            raise ValueError("new_order must match the set of existing UV sets")
        if names == new_order:
            return
        first = next(i for i, (a, b) in enumerate(zip(names, new_order)) if a != b)
        moving = new_order[first:]
        active = layers.active.name if layers.active is not None else None
        render = next((layer.name for layer in layers if layer.active_render), None)
        saved = {}
        for name in moving:
            uvs = array.array("f", [0.0]) * (len(layers[name].data) * 2)
            layers[name].data.foreach_get("uv", uvs)
            saved[name] = uvs
        for name in moving:
            layers.remove(layers[name])
        for name in moving:
            layers.new(name=name, do_init=False).data.foreach_set("uv", saved[name])
        if active is not None:
            layers.active = layers[active]
        if render is not None:
            layers[render].active_render = True
        me.update()

    @staticmethod
    def _to_second_uv_map(obj, name) -> None:
        """Move *obj*'s lightmap layer *name* to its second UV map (index 1),
        the others keeping their order: where every lightmaps record reads a
        map (``ptk.LightmapRecord.UV_SET``) -- one elsewhere is refused at
        publish, by a fix naming :meth:`create_lightmap_uvs`."""
        names = [layer.name for layer in obj.data.uv_layers]
        if len(names) < 2 or names.index(name) == 1:
            return
        order = [n for n in names if n != name]
        order.insert(1, name)
        UvUtils.reorder_uv_sets(obj, order)

    @staticmethod
    def export_uv_layout(objects, uv_set=None):
        """Serialize each mesh's *uv_set* as a per-loop UV array, for another app to replay.

        The transfer format behind the lightmap round trip: Blender owns the whole lightmap
        job (generate the UVs, bake, atlas) and the host application writes the finished
        layout onto its own meshes, instead of authoring a second, different one. Per LOOP
        (face-vertex), never per vertex -- lightmap islands are cut at seams, where a single
        vertex carries several distinct UVs.

        A layout may only be replayed onto the SAME topology, so each entry carries the
        polygon vertex-count sequence and the vertex total as a fingerprint for the receiver
        to check before applying. A Maya -> FBX -> Blender crossing preserves loop order
        exactly (probe-verified: quads, tris and n-gons all keep their per-face-vertex
        sequence with FBX triangulation off), which is what makes the replay a straight
        array write rather than a spatial transfer.

        Returns ``{object_name: {"uv_set", "poly_counts", "num_verts", "uvs"}}``, where
        ``uvs`` is base64 little-endian float32 ``[u0, v0, u1, v1, ...]`` in loop order.
        """
        import array
        import base64
        import sys

        out = {}
        for obj in objects or []:
            me = getattr(obj, "data", None)
            layers = getattr(me, "uv_layers", None)
            if layers is None:
                continue
            name = uv_set or UvUtils.find_lightmap_uv_set(obj) or LIGHTMAP_UV_SET
            layer = layers.get(name)
            if layer is None:
                continue
            buf = array.array("f", [0.0]) * (len(layer.data) * 2)
            layer.data.foreach_get("uv", buf)
            if sys.byteorder != "little":  # pin the wire format, not the host's
                buf.byteswap()
            out[obj.name] = {
                "uv_set": name,
                "poly_counts": [len(p.vertices) for p in me.polygons],
                "num_verts": len(me.vertices),
                "uvs": base64.b64encode(buf.tobytes()).decode("ascii"),
            }
        return out

    @staticmethod
    def apply_uv_layout(layouts, uv_set=None, quiet=False):
        """Write per-loop UV layouts onto meshes (mirror of ``mtk.UvUtils.apply_uv_layout``).

        The receiving half of :meth:`export_uv_layout`'s format. A layout only
        means something on the topology it was read from, so each is checked
        against the mesh's polygon vertex-count sequence and vertex total
        first: a mesh that differs is skipped, never given scrambled UVs. The
        UVs land per LOOP in *uv_set* -- default the layer this mesh already
        calls its lightmap, else the layout's own name, else
        :data:`LIGHTMAP_UV_SET` -- created when missing, without disturbing
        which layer is active or renders.

        Parameters:
            layouts: ``{object or object name: layout}`` as
                :meth:`export_uv_layout` returns them.
            uv_set: Override the layer to write into.
            quiet: Suppress the per-object report of what was written or skipped.

        Returns:
            dict: ``{key: layer name}`` for each mesh written, keyed as given.
        """
        import array
        import base64
        import sys

        import bpy

        applied = {}
        for key, layout in (layouts or {}).items():
            obj = bpy.data.objects.get(key) if isinstance(key, str) else key
            me = getattr(obj, "data", None)
            if not layout or not hasattr(me, "uv_layers"):
                continue
            counts = [len(p.vertices) for p in me.polygons]
            expected = [int(c) for c in layout.get("poly_counts") or []]
            if counts != expected or len(me.vertices) != layout.get("num_verts"):
                # Loud even when quiet, as mayatk's: a silent skip is worse.
                UvUtils.logger.warning(
                    f"[uv-layout] {obj.name}: topology differs; skipped."
                )
                continue
            buf = array.array("f")
            buf.frombytes(base64.b64decode(layout["uvs"]))
            if sys.byteorder != "little":  # the wire format is pinned little-endian
                buf.byteswap()
            if len(buf) != len(me.loops) * 2:
                UvUtils.logger.warning(
                    f"[uv-layout] {obj.name}: wrong UV count; skipped."
                )
                continue
            name = (
                uv_set
                or UvUtils.find_lightmap_uv_set(obj)
                or layout.get("uv_set")
                or LIGHTMAP_UV_SET
            )
            layer = me.uv_layers.get(name)
            if layer is None:
                active = me.uv_layers.active
                layer = me.uv_layers.new(name=name, do_init=False)
                if layer is None:  # Blender's per-mesh UV layer limit
                    UvUtils.logger.warning(
                        f"[uv-layout] {obj.name}: no room for {name!r}; skipped."
                    )
                    continue
                if active is not None:
                    me.uv_layers.active = active
            layer.data.foreach_set("uv", buf)
            me.update()
            if layer.name == UvUtils.find_lightmap_uv_set(obj):
                # Mirror of mayatk's: a lightmap that arrived is marked as a
                # lightmap made here, indistinguishable downstream.
                me[LIGHTMAP_UV_TAG] = layer.name
            applied[key] = layer.name
            if not quiet:
                UvUtils.logger.info(
                    f"[uv-layout] {obj.name}: wrote {len(me.loops)} UVs into "
                    f"'{layer.name}'."
                )
        return applied

    @staticmethod
    # The whole body in the window's view layer + context: windowless, the
    # mode_set / smart_project poll-fail and the selection writes address the
    # scene's default layer, not the one the window shows.
    @CoreUtils.window_context_override()
    def create_lightmap_uvs(
        objects, uv_set=LIGHTMAP_UV_SET, margin=0.02, quiet=True, force=False
    ):
        """Ensure each mesh has a packed, non-overlapping lightmap UV layer (UV2).

        Mirror of ``mtk.UvUtils.create_lightmap_uvs``: a pre-existing lightmap-named layer
        (:func:`find_lightmap_uv_set`) whose layout passes
        ``UvDiagnostics.is_bakeable_lightmap`` (in 0-1, non-overlapping) is REUSED unless
        *force*, moved to the second UV map when it sits elsewhere (:meth:`reorder_uv_sets`,
        its UVs kept); otherwise its layout is regenerated by ``bpy.ops.uv.smart_project``
        (``scale_to_bounds`` packs the islands into the 0-1 square), into that layer or a
        new second ``uv_set`` layer. Reuse is what keeps an artist's layout -- and, through
        the Maya bridge, the Maya scene's own lightmap set -- intact: the bridge writes the
        layout it baked back into Maya, so regenerating replaced a Maya layout with a Smart
        UV Project one on every bake.
        The lightmap layer is left **active** so the subsequent bake targets it (measured:
        Cycles bakes through the ACTIVE layer, not ``active_render``).

        Native-op based (smart_project runs headless from edit mode), so this needs no UV editor.
        A mesh that cannot take its layout (its unwrap fails, or it already holds
        eight layers) is skipped with a warning and the batch goes on (mirror of
        mayatk's: rejections are per object), the mesh back on its active layer and
        holding no layer made for it. Returns the names of the meshes processed, a
        skipped one not among them.
        """
        import bpy
        from blendertk.core_utils._core_utils import CoreUtils

        prior_active = bpy.context.view_layer.objects.active
        prior_mode = getattr(prior_active, "mode", "OBJECT")
        if prior_mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")

        done = []
        seen_data = set()
        try:
            with CoreUtils.preserved_selection():
                for o in EditUtils._meshes(objects):
                    me = o.data
                    name = UvUtils.find_lightmap_uv_set(o)
                    if (
                        name is not None
                        and not force
                        and UvUtils._is_bakeable_lightmap(o, name)
                    ):
                        # Reused at the second UV map, its UVs kept (mirror of
                        # mayatk's): a layer reused where it sat was refused.
                        UvUtils._to_second_uv_map(o, name)
                        me.uv_layers[name].active = True
                        done.append(o.name)
                        continue
                    made = []  # the layers this call adds to the mesh
                    active = me.uv_layers.active.name if me.uv_layers.active else None
                    try:
                        if name is None:
                            if len(me.uv_layers) == 0:
                                # A lightmap is the *second* channel: keep an empty
                                # base (texture) layer so the lightmap lands on index
                                # 1 (Unity uv2), matching the manifest.
                                made.append(me.uv_layers.new(name="UVMap").name)
                            layer = me.uv_layers.new(name=uv_set)
                            if layer is None:
                                raise RuntimeError(
                                    "it already holds the maximum 8 UV layers"
                                )
                            name = layer.name
                            made.append(name)
                        # A new layer lands last: the second UV map is its slot.
                        UvUtils._to_second_uv_map(o, name)
                        me.uv_layers[name].active = True

                        # Linked duplicates share one mesh datablock and therefore
                        # ONE lightmap layer -- unwrap it once per call, not once per
                        # instance (identical result, N-1 redundant smart_projects
                        # saved).
                        if me.name_full in seen_data:
                            done.append(o.name)
                            continue
                        seen_data.add(me.name_full)

                        for x in CoreUtils.selected_objects():
                            x.select_set(False)
                        # Hidden is not a reason to refuse an unwrap: mode_set's poll
                        # rejects a hidden object outright, so one hidden mesh in the
                        # batch used to abort the whole call (and, through the bake, the
                        # whole lightmap job) rather than costing only itself.
                        with CoreUtils.visible_override(o):
                            o.select_set(True)
                            bpy.context.view_layer.objects.active = o
                            bpy.ops.object.mode_set(mode="EDIT")
                            bpy.ops.mesh.select_all(action="SELECT")
                            try:
                                bpy.ops.uv.smart_project(
                                    angle_limit=1.15,
                                    island_margin=margin,
                                    scale_to_bounds=True,
                                )
                            finally:
                                bpy.ops.object.mode_set(mode="OBJECT")
                        # Marked as made here (mayatk's ``lightmapUVSet`` tag, its
                        # key): the baker may re-lay it to fill its atlas cell.
                        me[LIGHTMAP_UV_TAG] = name
                    except BaseException as error:
                        # A mesh whose unwrap fails is skipped, the rest still
                        # unwrapped (mirror of mayatk's). A layer made for it
                        # would sit empty under the lightmap's name, where the
                        # next bake and every export read it.
                        for made_name in reversed(made):
                            made_layer = me.uv_layers.get(made_name)
                            if made_layer is not None:
                                me.uv_layers.remove(made_layer)
                        restore = me.uv_layers.get(active) if active else None
                        if restore is not None:
                            restore.active = True
                        # A linked duplicate after it tries its own unwrap.
                        seen_data.discard(me.name_full)
                        if not isinstance(error, Exception):
                            raise  # a cancel or an exit stops the batch
                        UvUtils.logger.warning(
                            f"[lightmap-uv] {o.name}: skipped ({error})."
                        )
                        continue
                    # The regenerated layout answers to the check that sent it
                    # here (mirror of mayatk's): an unwrap can still overlap, and
                    # faces sharing texels mix each other's light. Named loudly.
                    if not UvUtils._is_bakeable_lightmap(o, name):
                        UvUtils.logger.warning(
                            f"[lightmap-uv] {o.name}: the generated lightmap UVs "
                            "still overlap or leave the 0-1 square; faces sharing "
                            "texels mix each other's light. Unwrap it by hand (or "
                            "with UvUtils.auto_unwrap) for a clean bake."
                        )
                    done.append(o.name)
        finally:
            # preserved_selection has put the active object back: re-enter its mode
            if prior_active is not None and prior_mode != "OBJECT":
                try:
                    bpy.context.view_layer.objects.active = prior_active
                    bpy.ops.object.mode_set(mode=prior_mode)
                except (RuntimeError, ReferenceError):
                    pass
        return done

    @classmethod
    def auto_unwrap(
        cls,
        objects=None,
        method: str = "hard",
        map_size: int = 4096,
        pack: bool = None,
        orient: bool = True,
        engine_params: dict = None,
    ):
        """Automatically unwrap meshes with an external unwrapping engine.

        A true alternative to Blender's built-in Smart UV Project. Each mesh is
        exported to OBJ, unwrapped by the chosen engine, and its UVs
        transferred back — all in one undo step, with each mesh's original UVs
        snapshotted so a failure leaves that mesh untouched.

        Both engines return the input topology unchanged, so UVs map back
        loop-for-loop; no triangulation or spatial sampling is involved.

        Parameters:
            objects: Mesh object(s) to unwrap. None uses the selection. Linked
                duplicates collapse to one representative (shared mesh data).
            method (str): ``"hard"`` — Ministry of Flat, for hard-surface /
                mechanical meshes; topology-aware, artist-like seam placement,
                and it packs its own result. ``"organic"`` — Boundary First
                Flattening, for sculpted / scanned / character meshes;
                conformal flattening with automatic cone singularities. The
                engine keys ``"mof"`` / ``"bff"`` are accepted directly.
            map_size (int): Texture size the packing gutter is derived from;
                also Ministry of Flat's island-spacing resolution.
            pack (bool): What to do with the engine's UVs afterwards. None
                (default) picks per engine: Ministry of Flat's own island
                arrangement is kept and merely scaled into the 0-1 tile (it
                packs into a rectangle that overruns it), while BFF — which
                only flattens — gets a full pack. True forces the full repack;
                False leaves the engine's UVs exactly as produced.
            orient (bool): Rotate islands for a tighter fit when packing.
            engine_params (dict): Extra engine settings forwarded to
                :class:`pythontk.UvUnwrap` (e.g. ``{"separate_hard_edges": True}``
                for Ministry of Flat, ``{"n_cones": 8}`` for BFF).

        Returns:
            (AutoUnwrapResult): ``engine``, ``succeeded`` and ``failed``
            ``(name, reason)`` pairs. Truthy when at least one mesh unwrapped.

        Raises:
            FileNotFoundError: The engine executable isn't installed. The
                message carries its download URL.
            ValueError: No meshes given/selected, or an unknown *method*.
        """
        from blendertk.uv_utils._auto_unwrap import _AutoUnwrapInternal

        return _AutoUnwrapInternal.run(
            cls,
            objects=objects,
            method=method,
            map_size=map_size,
            pack=pack,
            orient=orient,
            engine_params=engine_params,
        )

    @classmethod
    def _pack_shells(cls, obj, map_size: int = 4096, orient: bool = True) -> None:
        """Pack the mesh's UV islands into the 0-1 square without overlap."""
        import bpy

        margin = cls.calculate_uv_padding(map_size, normalize=True)
        CoreUtils.select([obj])
        with CoreUtils.window_context_override():
            bpy.ops.object.mode_set(mode="EDIT")
            try:
                bpy.ops.mesh.select_all(action="SELECT")
                bpy.ops.uv.select_all(action="SELECT")
                bpy.ops.uv.average_islands_scale()
                bpy.ops.uv.pack_islands(rotate=orient, margin=margin)
            finally:
                bpy.ops.object.mode_set(mode="OBJECT")

    @staticmethod
    def _fit_uvs_to_tile(obj) -> None:
        """Scale the mesh's UVs as a whole into 0-1, keeping their layout.

        A uniform, aspect-preserving fit — islands keep their relative
        arrangement and can't gain new overlaps. This is what an externally
        laid-out result needs: Ministry of Flat packs into a *rectangle* whose
        extent routinely runs past 1.0 (~1.5 x 1.8 is typical), so its packing
        is worth keeping but not its scale.

        Data-level (no operator), so it runs headless and needs no UV editor.
        """
        layer = obj.data.uv_layers.active
        if layer is None or not len(layer.data):
            return
        count = len(layer.data)
        buf = [0.0] * (2 * count)
        layer.data.foreach_get("uv", buf)
        us, vs = buf[0::2], buf[1::2]
        min_u, min_v = min(us), min(vs)
        # One scale for both axes -- islands keep their proportions, so the fit
        # can't introduce overlap. Mirrors Maya's polyNormalizeUV(collectively,
        # preserveAspectRatio), which likewise always normalizes.
        span = max(max(us) - min_u, max(vs) - min_v)
        if span <= 1e-9:
            return
        scale = 1.0 / span
        for i in range(count):
            buf[2 * i] = (buf[2 * i] - min_u) * scale
            buf[2 * i + 1] = (buf[2 * i + 1] - min_v) * scale
        layer.data.foreach_set("uv", buf)
        obj.data.update()

    @classmethod
    def transfer_uvs(cls, source, target, tolerance=0.1, match_by_similarity=True):
        """Copy the active UV layer from *source* mesh(es) onto *target* mesh(es).

        Mirror of ``mtk.UvUtils.transfer_uvs``. Two tiers, chosen per pair:
        when the loop counts match the UVs are copied straight across (exact,
        context-free, and the normal case for a tool that rewrites only UVs);
        otherwise ``data_transfer`` maps them spatially.

        Parameters:
            source: Mesh object(s) to read UVs from.
            target: Mesh object(s) to write UVs to.
            tolerance (float): Geometric-similarity tolerance, used only when
                *match_by_similarity* is True.
            match_by_similarity (bool): When True (default), treat the inputs as
                unordered groups and pair them by geometric similarity. Set
                False when the caller already supplies ordered pairs.

        Returns:
            list: ``(source name, target name, how)`` per pair transferred --
                mayatk's shape: *how* is ``"topology"`` for the exact copy and
                ``"nearest"`` for the spatial ``data_transfer`` (a source with
                no UV layer transfers nothing and is left out).
        """
        from blendertk.edit_utils._edit_utils import EditUtils

        sources, targets = EditUtils._meshes(source), EditUtils._meshes(target)
        if match_by_similarity:
            pairs, claimed = [], set()
            for src in sources:
                best, best_score = None, tolerance
                for dst in targets:
                    if dst.name in claimed:
                        continue
                    score = cls._mesh_similarity(src, dst)
                    if score >= best_score:
                        best, best_score = dst, score
                if best is not None:
                    claimed.add(best.name)
                    pairs.append((src, best))
        else:
            if len(sources) != len(targets):
                raise ValueError(
                    "source and target must be the same length when "
                    f"match_by_similarity=False (got {len(sources)} vs {len(targets)})."
                )
            pairs = zip(sources, targets)

        results = []
        for src, dst in pairs:
            how = cls._transfer_uv_pair(src, dst)
            if how is not None:
                results.append((src.name, dst.name, how))
        return results

    @staticmethod
    def _transfer_uv_pair(src, dst):
        """Copy one mesh's active UV layer onto another's; how (``"topology"``,
        ``"nearest"``), or ``None`` when *src* has no UV layer."""
        import bpy

        src_uv = src.data.uv_layers.active
        if src_uv is None:
            return None
        dst_uv = dst.data.uv_layers.active or dst.data.uv_layers.new(name=src_uv.name)

        src_data, dst_data = src_uv.data, dst_uv.data
        count = len(src_data)
        if count == len(dst_data):
            # Bulk C-level copy of the flat (u, v, u, v, ...) buffer -- far
            # faster than per-loop Python assignment on dense meshes, and exact
            # since topology and loop order match.
            buf = [0.0] * (2 * count)
            src_data.foreach_get("uv", buf)
            dst_data.foreach_set("uv", buf)
            dst.data.update()
            return "topology"

        with CoreUtils.window_context_override():
            try:
                if bpy.context.object and bpy.context.object.mode != "OBJECT":
                    bpy.ops.object.mode_set(mode="OBJECT")
            except Exception:  # noqa: BLE001
                pass
            bpy.ops.object.select_all(action="DESELECT")
            dst.select_set(True)
            src.select_set(True)
            bpy.context.view_layer.objects.active = src  # active = transfer SOURCE
            bpy.ops.object.data_transfer(
                use_reverse_transfer=False,
                data_type="UV",
                use_create=True,
                loop_mapping="POLYINTERP_NEAREST",
                layers_select_src="ACTIVE",
                layers_select_dst="ACTIVE",
            )
        return "nearest"

    @staticmethod
    def get_uv_shell_sets(objects=None, whole_shells=False):
        """The UV shells of *objects*' faces, as ``[(object, [face indices]), ...]``.

        Mirror of ``mtk.UvUtils.get_uv_shell_sets`` (bpy objects and face indices
        instead of component strings). The faces are an object's SELECTED faces in
        Edit Mode -- the component selection, read from the live edit mesh -- and
        all of them in Object Mode. Each shell is one UV island of the active UV
        layer (faces joined across UV-continuous edges; a seam splits it), in face
        order; an object with no active layer, or no faces to report, adds none.

        Parameters:
            objects: Mesh objects (or names); None = the selected ones.
            whole_shells (bool): Widen each shell the faces touch to all of its
                faces, instead of returning only those faces grouped by shell. A
                shell-level op (a pack, a gather) needs this -- moving part of a
                shell tears it -- while a face-level op wants the default.

        Returns:
            list: One ``(object, sorted face indices)`` per shell.
        """
        shells = []
        for obj in EditUtils._meshes(
            CoreUtils.selected_objects() if objects is None else objects
        ):

            def _read(bm, obj=obj):
                uvl = bm.loops.layers.uv.active
                if uvl is None:
                    return
                bm.faces.index_update()  # an edit mesh's indices can be stale
                picked = obj.mode != "EDIT"
                for island in _UvUtilsInternal._uv_islands(bm, uvl):
                    faces = [f.index for f in island if picked or f.select]
                    if faces:
                        faces = [f.index for f in island] if whole_shells else faces
                        shells.append((obj, sorted(faces)))

            _UvUtilsInternal._uv_read(obj, _read)
        return shells

    @staticmethod
    def get_uv_coords(objects, pins=False):
        """Snapshot the active-layer UV coordinates per object (``{name: [(u, v), …]}`` in
        face/loop order) — pairs with :func:`set_uv_coords` for stack/unstack-style toggles.
        ``pins=True`` captures the pin state too (``(u, v, pinned)`` triples) so a restore also
        puts back the pins as they were."""
        snapshot = {}
        for o in EditUtils._meshes(objects):
            coords = []

            def _read(bm, coords=coords):
                uvl = bm.loops.layers.uv.active
                if uvl is None:
                    return
                for f in sorted(bm.faces, key=lambda f: f.index):
                    for loop in f.loops:
                        uv = loop[uvl].uv
                        coords.append(
                            (uv.x, uv.y, bool(loop[uvl].pin_uv))
                            if pins
                            else (uv.x, uv.y)
                        )

            _UvUtilsInternal._uv_read(o, _read)
            if coords:
                snapshot[o.name] = coords
        return snapshot

    @staticmethod
    @CoreUtils.undoable
    def set_uv_coords(objects, snapshot):
        """Restore a :func:`get_uv_coords` snapshot (objects whose topology changed since the
        capture restore as far as the loop counts still line up). Entries captured with
        ``pins=True`` restore the pin state as well."""
        for o in EditUtils._meshes(objects):
            coords = snapshot.get(o.name)
            if not coords:
                continue

            def _write(bm, coords=coords):
                uvl = bm.loops.layers.uv.active
                if uvl is None:
                    return
                it = iter(coords)
                for f in sorted(bm.faces, key=lambda f: f.index):
                    for loop in f.loops:
                        try:
                            entry = next(it)
                        except StopIteration:
                            return
                        loop[uvl].uv = (entry[0], entry[1])
                        if len(entry) > 2:
                            loop[uvl].pin_uv = bool(entry[2])

            _UvUtilsInternal._uv_edit(o, _write)

    @staticmethod
    def get_similar_uv_shells(
        objects, tolerance=1.0, include_reference=False, select=False
    ):
        """The UV islands of *objects* (EDIT mode) that share the topology and shape of the
        selected island(s) — the same :func:`_islands_similar` oracle :func:`stack_uv_shells`
        stacks by, so what this finds is exactly what Stack (Similar) will stack. Mirror of
        ``mtk.UvUtils.get_similar_uv_shells``.

        Reference islands are the islands touched by the face selection (the
        :func:`_target_islands` rule — the scope every shell operation here acts on). Returns
        ``{object name: [face indices]}`` of the similar islands (the reference islands too with
        ``include_reference``); ``select=True`` also selects their faces, replacing the current
        selection unless ``include_reference``. Nothing is moved.
        """
        found = {}

        for o in EditUtils._meshes(objects):
            if o.mode != "EDIT":
                continue

            def _find(bm, obj=o):
                uvl = bm.loops.layers.uv.active
                if uvl is None:
                    return
                islands = _UvUtilsInternal._uv_islands(bm, uvl)
                # Reference = islands touched by the face selection (same rule as
                # _target_islands, over THIS island list so identity compares hold).
                refs = [isl for isl in islands if any(f.select for f in isl)]
                if not refs:
                    return
                ref_sigs = [
                    _UvUtilsInternal._island_signature(isl, uvl) for isl in refs
                ]
                ref_ids = {id(isl) for isl in refs}
                hits = []
                for isl in islands:
                    is_ref = id(isl) in ref_ids
                    if is_ref and not include_reference:
                        continue
                    if is_ref or any(
                        _UvUtilsInternal._islands_similar(
                            _UvUtilsInternal._island_signature(isl, uvl), rs, tolerance
                        )
                        for rs in ref_sigs
                    ):
                        hits.append(isl)
                if not hits:
                    return
                found[obj.name] = sorted(f.index for isl in hits for f in isl)
                if select:
                    if not include_reference:
                        for f in bm.faces:
                            f.select = False
                    for isl in hits:
                        for f in isl:
                            f.select = True
                    bm.select_flush_mode()

            _UvUtilsInternal._uv_edit(o, _find)
        return found

    @staticmethod
    @CoreUtils.undoable
    @CoreUtils.selected
    def stack_uv_shells(objects=None, tolerance=None, pin=False):
        """Stack UV islands on top of each other -- one undo step; mirror of
        mayatk's ``UvUtils.stack_uv_shells`` (:meth:`_stack_islands` has the
        rules). *objects* None is the selection; *pin* pins the stacked islands
        whole afterwards (in Edit Mode, the islands the selection touches).

        Returns:
            int: The islands moved (0: nothing stacked); ``[]`` with nothing
            selected.
        """
        meshes = list(EditUtils._meshes(objects))
        moved = UvUtils._stack_islands(meshes, tolerance)
        if moved and pin:
            UvUtils._pin_uv_loops(
                meshes,
                True,
                selected_only=any(o.mode == "EDIT" for o in meshes),
                whole_shells=True,
            )
        return moved

    @staticmethod
    def _stack_islands(objects, tolerance=None):
        """Stack UV islands on top of each other.

        ``tolerance=None`` (default): every targeted island stacks onto the first one found —
        Maya's plain ``texStackShells`` (center stack, no similarity gate). ``tolerance`` given
        (0-10, Maya's ``polyUVStackSimilarShells -tolerance`` range): islands only stack onto
        others whose :func:`_island_signature` matches within that tolerance, and a match is
        rotated / scaled onto the first island of its group so the two overlap exactly
        (:func:`_fit_island_onto`); when the pair has no vertex correspondence (mirrored copy,
        or a look-alike that only shares the signature) it falls back to the center stack. A
        shape with no match anywhere starts its own group and keeps its position — the
        ``polyUVStackSimilarShells`` result.

        In EDIT mode only islands touched by the selection move; object mode targets every
        island. Returns the number of islands moved.
        """
        groups = []  # each: {"sig": signature-or-None, "center": (u, v), "ref": [(u, v), ...]}
        moved = 0

        for o in EditUtils._meshes(objects):

            def _stack(bm, obj=o):
                nonlocal moved
                uvl = bm.loops.layers.uv.active
                if uvl is None:
                    return
                for island in _UvUtilsInternal._target_islands(obj, bm, uvl):
                    center = _UvUtilsInternal._island_bbox_center(island, uvl)
                    sig = (
                        _UvUtilsInternal._island_signature(island, uvl)
                        if tolerance is not None
                        else None
                    )
                    if tolerance is None:
                        group = groups[0] if groups else None
                    else:
                        group = next(
                            (
                                g
                                for g in groups
                                if _UvUtilsInternal._islands_similar(
                                    sig, g["sig"], tolerance
                                )
                            ),
                            None,
                        )
                    if group is None:
                        groups.append(
                            {
                                "sig": sig,
                                "center": center,
                                "ref": _UvUtilsInternal._island_points(island, uvl),
                            }
                        )
                        continue
                    displaced = None
                    if tolerance is not None:
                        displaced = _UvUtilsInternal._fit_island_onto(
                            island, uvl, group["ref"], tolerance
                        )
                    if displaced is None:
                        cu, cv = group["center"]
                        displaced = max(abs(center[0] - cu), abs(center[1] - cv))
                        if displaced > 1e-9:
                            _UvUtilsInternal._move_island(
                                island, uvl, cu - center[0], cv - center[1]
                            )
                    if displaced > 1e-9:
                        moved += 1

            _UvUtilsInternal._uv_edit(o, _stack)
        return moved

    @staticmethod
    @CoreUtils.undoable
    # The whole body in the window's context: follow_active_quads polls the edit
    # object from screen context, and the active write addresses the context's layer.
    @CoreUtils.window_context_override()
    def straighten_uv_shells(objects, mode="LENGTH_AVERAGE"):
        """Rectangularize the targeted UV shell(s) — mirror of Maya's ``texStraightenShell`` — via
        Blender's native Follow Active Quads operator: each island is isolated (selection scoped to
        just its own faces), one of its quads is squared up (:func:`_reset_face_uv_rect`) and set
        active, then ``uv.follow_active_quads`` propagates that rectangle across the rest of the
        island from the 3D edge lengths, straightening the whole shell into a grid.

        Needs EDIT mode with a mesh selection (drives the operator against the live edit-bmesh);
        silently skips objects not currently in Edit Mode. ``mode`` is the operator's own option
        (``EVEN`` / ``LENGTH`` / ``LENGTH_AVERAGE``); ``LENGTH_AVERAGE`` (default) best preserves
        relative face size across an irregular grid. Returns the number of islands straightened.
        """
        import bmesh
        import bpy

        straightened = 0
        for o in EditUtils._meshes(objects):
            if o.mode != "EDIT":
                continue
            bm = bmesh.from_edit_mesh(o.data)
            bm.faces.ensure_lookup_table()
            uvl = bm.loops.layers.uv.active
            if uvl is None:
                continue
            islands = _UvUtilsInternal._target_islands(o, bm, uvl)
            if not islands:
                continue

            prior_active_face = bm.faces.active
            prior_selection = {f: f.select for f in bm.faces}
            prior_active_obj = bpy.context.view_layer.objects.active
            bpy.context.view_layer.objects.active = o

            try:
                for island in islands:
                    if len(island) < 2:
                        continue  # a lone face is already "rectangular" -- nothing to unfold
                    seed = next((f for f in island if len(f.loops) == 4), None)
                    if seed is None or not _UvUtilsInternal._reset_face_uv_rect(
                        seed, uvl
                    ):
                        continue  # no quad to anchor from -- can't seed a grid
                    island_set = set(island)
                    for f in bm.faces:
                        f.select = f in island_set
                    bm.faces.active = seed
                    bmesh.update_edit_mesh(o.data)
                    try:
                        bpy.ops.uv.follow_active_quads(mode=mode)
                        straightened += 1
                    except RuntimeError:
                        pass  # non-grid topology (e.g. triangles/ngons) can't follow a quad chain
            finally:
                for f, sel in prior_selection.items():
                    f.select = sel
                if prior_active_face is not None:
                    bm.faces.active = prior_active_face
                bmesh.update_edit_mesh(o.data)
                bpy.context.view_layer.objects.active = prior_active_obj

        return straightened

    @classmethod
    @CoreUtils.undoable
    @CoreUtils.selected
    @CoreUtils._object_mode  # the layout is read and checked between the packs
    def pack_uvs(
        cls,
        objects=None,
        map_size: int = 1024,
        udim: int = 1001,
        coverage=(1.0, 1.0),
        rotate: bool = True,
        preserve_3d: bool = True,
        padding=None,
        engine: str = "standard",
        margin=None,
        brute_force: bool = False,
    ):
        """Pack the meshes' UV islands into a UDIM tile: Blender's
        ``uv.pack_islands`` over every face, then the map moved into the target
        tile and shrunk to its coverage. One undo step. Mirror of mayatk's
        ``UvUtils.pack_uvs``; :attr:`PACK_ENGINES` names each packer's options.

        ``engine="xatlas"`` packs as mayatk's xatlas engine does
        (``ptk.UvPack``): the box is square pages of exactly its cells' pixel
        size (``ptk.UvPack.box_pages``), density evened from each triangle's
        world area under *preserve_3d*, every island moved as one piece, the
        layout checked for islands on each other before anything is written
        (``ptk.UvPack.island_overlaps``; nothing written when it fails). A
        mesh several objects share is packed once, by either packer: its
        objects read one map (mayatk's *skip_instances*, so always on here).

        Parameters:
            objects: Mesh object(s). None uses the selection.
            map_size (int): Texture size the gutter derives from when neither
                *margin* nor *padding* is given.
            udim (int): Target UDIM tile number, e.g. 1001. ``pack_islands`` has
                no target tile (4.x packs an island into the tile it already
                occupies, ``udim_source="CLOSEST_UDIM"``), so the map moves by
                the delta from the tile actually packed into.
            coverage (tuple): (u, v) fraction of the tile to fill, anchored at
                its bottom-left corner: a whole-map scale about that corner after
                the pack (mayatk's fractional packBox).
            rotate (bool): Let the packer turn islands for a tighter fit.
            preserve_3d (bool): Equalize texel density first
                (``uv.average_islands_scale``).
            padding (float): Island gutter in pixels (mayatk's); None derives it
                from *map_size*.
            engine (str): ``"standard"`` (Blender's packer) or ``"xatlas"``;
                any other name packs with the standard one.
            margin (float): Island gutter in UV units; wins over *padding*
                (standard only).
            brute_force (bool): xatlas only -- its exhaustive placement.

        Returns:
            (PackUvsResult): ``succeeded`` the meshes' names, ``targets`` the
            meshes; ``[]`` with nothing selected. Every layout is held to the
            check mayatk holds its packs to (no texel where two islands meet,
            across the meshes): one that fails is packed again by each
            island's hull, then its box (:attr:`PACK_SHAPES`), and put back as
            it was, every mesh in ``failed``, if none passes.

        Raises:
            ValueError: No mesh among *objects*.
            RuntimeError: The pack refused the meshes (no UV map).
        """
        import math

        import bpy

        meshes = list(EditUtils._meshes(objects))
        if not meshes:
            raise ValueError("No mesh objects to pack.")
        if engine == "xatlas":
            return cls._xatlas_pack(
                meshes, map_size, udim, coverage, rotate, brute_force, preserve_3d, padding
            )
        if margin is None:
            margin = (
                cls.calculate_uv_padding(map_size, normalize=True)
                if padding is None
                else padding / float(map_size)
            )
        original = {
            o: cls._loop_uvs(o) for o in meshes if o.data.uv_layers.active is not None
        }
        u_tile, v_tile = ptk.MathUtils.udim_to_tile(udim)
        overlap = 0
        for attempt, shape in enumerate(cls.PACK_SHAPES):
            try:
                with CoreUtils.edit_mode(meshes):
                    bpy.ops.mesh.select_all(action="SELECT")
                    if preserve_3d and not attempt:
                        bpy.ops.uv.average_islands_scale()
                    bpy.ops.uv.pack_islands(
                        margin=margin, rotate=rotate, shape_method=shape
                    )
            except RuntimeError as error:  # a poll failure without a UV map
                raise RuntimeError("No UVs found on the selection.") from error
            box = cls.get_uv_bounds(meshes)
            if box is not None:
                du, dv = u_tile - math.floor(box[0]), v_tile - math.floor(box[1])
                if du or dv:
                    cls.move_uvs(meshes, du=float(du), dv=float(dv))
                cu, cv = coverage
                if cu != 1.0 or cv != 1.0:
                    cls.scale_uvs(
                        meshes, su=cu, sv=cv, pivot=(float(u_tile), float(v_tile))
                    )
            overlap = cls._island_overlaps(meshes, map_size, (u_tile, v_tile))
            if not overlap:
                return PackUvsResult(
                    engine="standard", succeeded=[o.name for o in meshes], targets=meshes
                )
        for obj, uv in original.items():
            cls._set_loop_uvs(obj, uv)
        why = (
            f"Blender's packer left {overlap} texel(s) of islands on each other "
            f"with every footprint; restored"
        )
        return PackUvsResult(engine="standard", failed=[(o.name, why) for o in meshes])

    @classmethod
    @CoreUtils.undoable
    @CoreUtils.selected
    def auto_project(
        cls,
        objects=None,
        map_size: int = 4096,
        scale_mode: int = 1,
        angle_limit: float = 66.0,
        margin: float = 0.0,
        progress_callback=None,
    ):
        """Project UVs with the host's own automatic projection: Blender's Smart
        UV Project, over the meshes together (one layout) -- Auto Unwrap's
        Standard method, beside :meth:`auto_unwrap`'s external engines. One undo
        step. Mirror of mayatk's ``UvUtils.auto_project`` (``polyAutoProjection``
        there).

        Parameters:
            objects: Mesh object(s). None uses the selection.
            map_size, scale_mode: mayatk's projection settings; Smart UV Project
                takes them for the shared signature.
            angle_limit (float): The projection angle limit, in degrees (1-89).
            margin (float): The island margin, in UV units.
            progress_callback (callable): ``(done, total, name)`` once the
                meshes are projected.

        Returns:
            (AutoUnwrapResult): ``engine`` ``"standard"``; ``[]`` with nothing
            selected, or no mesh in it.
        """
        import math

        import bpy
        from blendertk.uv_utils._auto_unwrap import AutoUnwrapResult

        meshes = list(EditUtils._meshes(objects))
        if not meshes:
            return []
        with CoreUtils.edit_mode(meshes):
            bpy.ops.mesh.select_all(action="SELECT")
            bpy.ops.uv.smart_project(
                angle_limit=math.radians(min(max(angle_limit, 1.0), 89.0)),
                island_margin=margin,
            )
        result = AutoUnwrapResult(engine="standard", succeeded=[o.name for o in meshes])
        if progress_callback:
            progress_callback(len(meshes), len(meshes), "")
        return result

    @classmethod
    @CoreUtils.undoable
    @CoreUtils.selected
    def unfold_uvs(
        cls,
        objects=None,
        optimize: bool = True,
        orient: bool = True,
        stack_similar: bool = True,
        tolerance: float = 1.0,
        map_size: int = 4096,
        repair: bool = False,
        method: str = "angle_based",
        margin: float = 0.0,
    ):
        """Unfold the meshes' UVs along their seams (``uv.unwrap``), then
        optionally relax them (``uv.minimize_stretch``), axis-align each island
        (``uv.align_rotation``) and stack the similar ones. One undo step.
        Mirror of mayatk's ``UvUtils.unfold_uvs``.

        Parameters:
            objects: Mesh object(s). None uses the selection.
            optimize, orient, stack_similar (bool): The passes after the unwrap.
            tolerance (float): Stack Similar's shape tolerance.
            method (str): ``"angle_based"`` or ``"conformal"`` (``uv.unwrap``'s
                method, any case).
            margin (float): Space between the islands, in UV units.
            map_size, repair: mayatk's (``u3dUnfold``'s map size, its
                non-manifold repair); Blender's unwrap rejects no mesh, so they
                are taken for the shared signature.

        Returns:
            (UnfoldResult): ``unfolded`` the meshes' names; ``[]`` with nothing
            selected, or no mesh in it.

        Raises:
            RuntimeError: The unwrap refused the meshes (no UV map).
        """
        import bpy

        meshes = list(EditUtils._meshes(objects))
        if not meshes:
            return []
        try:
            with CoreUtils.edit_mode(meshes):
                bpy.ops.mesh.select_all(action="SELECT")
                bpy.ops.uv.unwrap(method=str(method).upper(), margin=margin)
                if optimize:
                    bpy.ops.uv.minimize_stretch(iterations=10)
                if orient:
                    bpy.ops.uv.align_rotation(method="AUTO")
                if stack_similar:
                    cls._stack_islands(meshes, tolerance)
        except RuntimeError as error:  # a poll failure without a UV map
            raise RuntimeError("No UVs found on the selection.") from error
        return UnfoldResult(unfolded=[o.name for o in meshes])

    @classmethod
    @CoreUtils.undoable
    @CoreUtils.selected
    def cut_uvs(cls, objects=None):
        """Cut UVs: mark UV seams on the selected edges of the meshes in Edit
        Mode. One undo step. Mirror of mayatk's ``UvUtils.cut_uvs`` (which also
        cuts a whole mesh object along every edge; a seam here is an Edit-Mode
        edge's).

        Returns:
            list: The meshes seamed; ``[]`` when no edge was selected.

        Raises:
            ValueError: No mesh among *objects* is in Edit Mode.
        """
        return cls._mark_seams(objects, seam=True)

    @classmethod
    @CoreUtils.undoable
    @CoreUtils.selected
    def sew_uvs(cls, objects=None):
        """Sew UVs: clear the UV seams on the selected edges of the meshes in
        Edit Mode. One undo step. Mirror of mayatk's ``UvUtils.sew_uvs``.

        Returns:
            list: The meshes sewn; ``[]`` when no edge was selected.

        Raises:
            ValueError: No mesh among *objects* is in Edit Mode.
        """
        return cls._mark_seams(objects, seam=False)

    @staticmethod
    def _mark_seams(objects, seam):
        """Set (or clear) the seam flag on the selected edges of the Edit-Mode
        meshes in *objects* (:meth:`cut_uvs` / :meth:`sew_uvs`), on the live
        edit mesh, as ``mesh.mark_seam`` does."""
        import bmesh

        meshes = [o for o in EditUtils._meshes(objects) if o.mode == "EDIT"]
        if not meshes:
            raise ValueError("Select edges in Edit Mode to cut or sew UV seams.")
        marked = []
        for obj in meshes:
            bm = bmesh.from_edit_mesh(obj.data)
            edges = [e for e in bm.edges if e.select]
            for edge in edges:
                edge.seam = seam
            if edges:
                bmesh.update_edit_mesh(obj.data)
                marked.append(obj)
        return marked

    @classmethod
    @CoreUtils.undoable
    @CoreUtils.selected
    def cut_hard_edges(
        cls,
        objects=None,
        low_angle: float = 70.0,
        high_angle: float = 180.0,
        uv_borders: bool = False,
        auto_seams: bool = False,
    ):
        """Mark UV seams on the meshes' hard edges -- those whose dihedral angle
        is in ``[low_angle, high_angle]`` (``EditUtils.select_edges_by_angle``;
        ``mesh.edges_select_sharp`` is a single lower threshold) -- and
        optionally at the current UV island borders (``uv.seams_from_islands``)
        and on the seams a temporary Smart UV Project pass derives
        (:meth:`derive_auto_seams`). One undo step. Mirror of mayatk's
        ``UvUtils.cut_hard_edges``.

        Returns:
            list: The meshes; ``[]`` for none.
        """
        import bpy

        meshes = list(EditUtils._meshes(objects))
        if not meshes:
            return []
        with CoreUtils.edit_mode(meshes):
            bpy.ops.mesh.select_all(action="SELECT")
            if uv_borders:
                try:
                    bpy.ops.uv.seams_from_islands()
                except RuntimeError:
                    pass  # a mesh without a UV map has no islands to seam
            if auto_seams:
                cls.derive_auto_seams(meshes)
            if EditUtils.select_edges_by_angle(
                meshes, low_angle=low_angle, high_angle=high_angle
            ):
                bpy.ops.mesh.mark_seam(clear=False)
        return meshes

    @classmethod
    @CoreUtils.undoable
    @CoreUtils.selected
    def unwrap_cylinder(
        cls,
        objects=None,
        angle=45.0,
        invert_seam=False,
        unfold=True,
        orient=True,
        map_size=4096,
        sew=True,
        taper_angle=20.0,
        camera=None,
        flat_angle=60.0,
        trim_ratio=0.12,
    ):
        """Seam cylinder / tube / turned meshes by crease angle, then unfold:
        Smart UV Project auto-seams a tube by angle (cap rings + one lengthwise
        cut) and unwraps it to clean strips, packed with the map size's gutter
        (:meth:`calculate_uv_padding`, mayatk's rule); *unfold* False only
        marks the edges sharper than *angle* as seams. One undo step. Mirror of
        mayatk's ``UvUtils.unwrap_cylinder``: its band seamer's knobs
        (*invert_seam*, *sew*, *taper_angle*, *camera*, *flat_angle*,
        *trim_ratio*) have no counterpart here and are taken for the shared
        signature.

        Returns:
            list: The meshes; ``[]`` for none.
        """
        import math

        import bpy

        meshes = list(EditUtils._meshes(objects))
        if not meshes:
            return []
        margin = cls.calculate_uv_padding(map_size, normalize=True)
        with CoreUtils.edit_mode(meshes):
            bpy.ops.mesh.select_all(action="SELECT")
            if unfold:
                bpy.ops.uv.smart_project(
                    angle_limit=math.radians(min(max(angle, 1.0), 89.0)),
                    island_margin=margin,
                )
                try:
                    bpy.ops.uv.pack_islands(rotate=orient, margin=margin)
                except TypeError:  # an older pack_islands signature
                    bpy.ops.uv.pack_islands(margin=margin)
            else:  # the crease seams only
                bpy.ops.mesh.select_all(action="DESELECT")
                bpy.ops.mesh.edges_select_sharp(sharpness=math.radians(angle))
                bpy.ops.mesh.mark_seam(clear=False)
        return meshes

    @staticmethod
    def uv_scope_key(objects=None):
        """A key that changes when the UV scope *objects* name changes: object
        names plus, for an Edit-Mode mesh, its selected vertices (the scope
        :meth:`pin_uvs` and :meth:`stack_uv_shells` act on there); an
        Object-Mode mesh's scope is its whole map. What a toggle compares to
        start a fresh cycle on a new selection -- names alone would read a new
        component selection on the same objects as the same scope. Mirror of
        mayatk's ``UvUtils.uv_scope_key``.

        Parameters:
            objects: None reads the selection.
        """
        import bmesh

        if objects is None:
            objects = CoreUtils.selected_objects()
        parts = []
        for obj in sorted(EditUtils._meshes(objects), key=lambda o: o.name):
            if obj.mode == "EDIT":
                bm = bmesh.from_edit_mesh(obj.data)
                selected = tuple(v.index for v in bm.verts if v.select)
                parts.append((obj.name, len(selected), hash(selected)))
            else:
                parts.append((obj.name, -1, 0))  # the whole map
        return tuple(parts)

    @staticmethod
    def export_uv_image():
        """Export the UV layout as an image through the host's own dialog:
        Blender's Export UV Layout (``uv.export_layout``) of the active mesh, its
        file browser. Mirror of mayatk's ``UvUtils.export_uv_image`` (UV
        Snapshot there).

        Returns:
            str: The operator run.

        Raises:
            ValueError: The active object is no mesh with a UV map.
            RuntimeError: Export UV Layout is not available, or refused.
        """
        from blendertk.ui_utils._ui_utils import UiUtils

        obj = CoreUtils.active_object()
        if not (obj and obj.type == "MESH" and obj.data.uv_layers):
            raise ValueError("Create UV Snapshot needs an active mesh with a UV map.")
        if UiUtils.invoke_operator_dialog("uv.export_layout") is None:
            raise RuntimeError(
                "Export UV Layout is not available: enable the UV Layout add-on."
            )
        return "uv.export_layout"

    @staticmethod
    def derive_auto_seams(objects, angle=66.0, margin=0.0):
        """Auto-detect UV seams via a temporary Smart UV Project pass — mirror of Maya's
        ``u3dAutoSeam`` (which likewise exposes no user-tunable angle): each mesh is decomposed
        into islands the way Smart UV Project would, on a scratch UV layer, and those island
        borders are marked as real mesh seams (``uv.seams_from_islands``); the scratch layer is
        then discarded so the mesh's actual UV layers are untouched.

        Needs EDIT mode with a mesh selection (drives the operators against the live edit-mesh);
        silently skips objects not currently in Edit Mode. Returns the number of meshes processed.
        """
        import math

        import bpy

        meshes = [o for o in EditUtils._meshes(objects) if o.mode == "EDIT"]
        if not meshes:
            return 0

        prior_active_index = {}
        for o in meshes:
            me = o.data
            prior_active_index[o] = me.uv_layers.active_index
            layer = me.uv_layers.new(name="_autoseam_tmp", do_init=False)
            me.uv_layers.active = layer

        try:
            bpy.ops.uv.smart_project(
                angle_limit=math.radians(angle), island_margin=margin
            )
            bpy.ops.uv.seams_from_islands(mark_seams=True, mark_sharp=False)
        finally:
            for o in meshes:
                me = o.data
                layer = me.uv_layers.get("_autoseam_tmp")
                if layer is not None:
                    me.uv_layers.remove(layer)
                idx = prior_active_index[o]
                if 0 <= idx < len(me.uv_layers):
                    me.uv_layers.active_index = idx

        return len(meshes)

    @staticmethod
    @CoreUtils.undoable
    def distribute_uv_shells(objects, axis="u", spacing=None):
        """Distribute UV islands along ``axis`` (``"u"`` or ``"v"``).

        ``spacing`` a number — mirror of mayatk's ``UvUtils.distribute_uv_shells`` (Maya's
        ``texDistributeShells``, what tentacle's Shell Xform panel runs): the islands are laid out
        in a row ``spacing`` apart, rightward along U / downward along V, largest first, the first
        centered on the islands' combined box, across every given object.

        ``spacing=None`` (default): the first and last islands keep their centers, the rest space
        evenly between (per object). EDIT mode targets only selection-touched islands.
        Returns the number of islands repositioned."""
        if spacing is not None:
            return _UvUtilsInternal._distribute_in_a_row(objects, axis, float(spacing))
        comp = 0 if axis.lower() == "u" else 1
        moved = 0
        for o in EditUtils._meshes(objects):

            def _distribute(bm, obj=o):
                nonlocal moved
                uvl = bm.loops.layers.uv.active
                if uvl is None:
                    return
                islands = _UvUtilsInternal._target_islands(obj, bm, uvl)
                if len(islands) < 3:
                    return  # endpoints are fixed — nothing to space
                centered = sorted(
                    (
                        (_UvUtilsInternal._island_bbox_center(isl, uvl), isl)
                        for isl in islands
                    ),
                    key=lambda pair: pair[0][comp],
                )
                lo = centered[0][0][comp]
                hi = centered[-1][0][comp]
                step = (hi - lo) / (len(centered) - 1)
                for n, (center, island) in enumerate(centered[1:-1], start=1):
                    delta = (lo + step * n) - center[comp]
                    if abs(delta) > 1e-9:
                        _UvUtilsInternal._move_island(
                            island,
                            uvl,
                            delta if comp == 0 else 0.0,
                            delta if comp == 1 else 0.0,
                        )
                        moved += 1

            _UvUtilsInternal._uv_edit(o, _distribute)
        return moved

    @staticmethod
    @CoreUtils.undoable
    def straighten_uvs(objects, u=True, v=True, angle=30.0):
        """Straighten the selected UV edges — edges within ``angle`` degrees of horizontal
        snap flat in V (``u``), near-vertical edges snap flat in U (``v``); the Maya
        ``texStraightenUVs`` semantics. Co-located loops on a vert (same UV vertex) move
        together so islands never tear. EDIT-mode selection-based. Returns edges snapped."""
        import math

        snapped = 0
        for o in EditUtils._meshes(objects):
            if o.mode != "EDIT":
                continue

            def _straighten(bm):
                nonlocal snapped
                uvl = bm.loops.layers.uv.active
                if uvl is None:
                    return

                def _set_uv_vert(vert, old, new):
                    """Move every co-located loop UV on ``vert`` (one UV vertex = all loops
                    sharing the coordinate)."""
                    for loop in vert.link_loops:
                        if (loop[uvl].uv - old).length <= 1e-6:
                            loop[uvl].uv = new

                for e in (e for e in bm.edges if e.select):
                    for face in e.link_faces:
                        loops = [lo for lo in face.loops if lo.vert in e.verts]
                        if len(loops) != 2:
                            continue
                        uv_a, uv_b = loops[0][uvl].uv.copy(), loops[1][uvl].uv.copy()
                        du, dv = abs(uv_b.x - uv_a.x), abs(uv_b.y - uv_a.y)
                        if du < 1e-9 and dv < 1e-9:
                            continue
                        if (
                            u
                            and math.degrees(math.atan2(dv, du)) <= angle
                            and dv > 1e-9
                        ):
                            mid = (uv_a.y + uv_b.y) / 2.0
                            _set_uv_vert(loops[0].vert, uv_a, (uv_a.x, mid))
                            _set_uv_vert(loops[1].vert, uv_b, (uv_b.x, mid))
                            snapped += 1
                        elif (
                            v
                            and math.degrees(math.atan2(du, dv)) <= angle
                            and du > 1e-9
                        ):
                            mid = (uv_a.x + uv_b.x) / 2.0
                            _set_uv_vert(loops[0].vert, uv_a, (mid, uv_a.y))
                            _set_uv_vert(loops[1].vert, uv_b, (mid, uv_b.y))
                            snapped += 1

            _UvUtilsInternal._uv_edit(o, _straighten)
        return snapped

    @staticmethod
    @CoreUtils.undoable
    def align_uvs(objects, axis="u", mode="avg"):
        """Align the selected UVs — mirror of Maya's ``performAlignUV`` (min/avg/max) and
        ``performLinearAlignUV`` (``mode="linear"``). ``min`` / ``max`` / ``avg`` snap every selected
        UV's U (``axis="u"``) or V (``axis="v"``) to the selection's min / max / arithmetic-mean
        (Maya's avgU is an arithmetic mean, matched here — not the bbox center); ``linear`` projects
        the selected UVs onto the straight line between their two endpoints (axis-agnostic). EDIT mode
        acts on the UV selection, object mode on the whole map. Returns the number of UVs moved."""
        import bpy

        comp = 0 if str(axis).lower() == "u" else 1
        moved = 0
        for o in EditUtils._meshes(objects):

            def _align(bm, obj=o):
                nonlocal moved
                uvl = bm.loops.layers.uv.active
                if uvl is None:
                    return
                if obj.mode == "EDIT":
                    sync = bool(bpy.context.scene.tool_settings.use_uv_select_sync)
                    loops = [
                        loop
                        for f in bm.faces
                        for loop in f.loops
                        if _UvUtilsInternal._uv_selected(loop, uvl, sync)
                    ]
                else:
                    loops = [loop for f in bm.faces for loop in f.loops]
                if len(loops) < 2:
                    return
                if mode == "linear":
                    pts = [loop[uvl].uv.copy() for loop in loops]
                    a, b = _UvUtilsInternal._farthest_pair(pts)
                    ab = b - a
                    denom = ab.length_squared
                    for loop in loops:
                        p = loop[uvl].uv
                        t = (p - a).dot(ab) / denom if denom > 1e-12 else 0.0
                        loop[uvl].uv = a + ab * t
                        moved += 1
                else:
                    vals = [loop[uvl].uv[comp] for loop in loops]
                    target = (
                        min(vals)
                        if mode == "min"
                        else max(vals)
                        if mode == "max"
                        else sum(vals) / len(vals)
                    )
                    for loop in loops:
                        loop[uvl].uv[comp] = target
                        moved += 1

            _UvUtilsInternal._uv_edit(o, _align)
        return moved

    @staticmethod
    @CoreUtils.undoable
    def gather_uv_shells(objects):
        """Gather the targeted UV shells back into the 0-1 tile — mirror of Maya's ``UVGatherShells``:
        each island is shifted by the negative floor of its bbox-center, so a shell sitting in tile
        (2,1) returns to (0,0). EDIT mode targets selection-touched islands, object mode every island.
        Returns the number of islands moved."""
        import math

        moved = 0
        for o in EditUtils._meshes(objects):

            def _gather(bm, obj=o):
                nonlocal moved
                uvl = bm.loops.layers.uv.active
                if uvl is None:
                    return
                for island in _UvUtilsInternal._target_islands(obj, bm, uvl):
                    cu, cv = _UvUtilsInternal._island_bbox_center(island, uvl)
                    du, dv = math.floor(cu), math.floor(cv)
                    if du or dv:
                        _UvUtilsInternal._move_island(island, uvl, -du, -dv)
                        moved += 1

            _UvUtilsInternal._uv_edit(o, _gather)
        return moved

    @staticmethod
    @CoreUtils.undoable
    def gather_to_udim(objects, udim=None, map_size=4096):
        """Move UV shells sitting outside the target UDIM tile into it — mirror of mayatk's
        ``UvUtils.gather_to_udim``, and the cheap alternative to a repack: each stray island keeps
        its sub-tile position via a whole-tile translation (an island straddling the tile's border
        gets the minimal pull-in instead), clamped inside the tile's border padding
        (:meth:`pythontk.MathUtils.uv_tile_margin` — the same margin the packers use). Islands
        already inside the tile do not move; overlaps with resident islands are accepted.

        ``udim=None`` targets the tile most of the input's islands already occupy (majority vote by
        island-bbox center), so the majority stays put. EDIT mode targets selection-touched islands,
        object mode every island. Returns the number of islands moved, or None when the input
        resolves to no UVs.
        """
        meshes = EditUtils._meshes(objects)

        if udim is not None:
            tile = ptk.MathUtils.udim_to_tile(udim)
        else:
            # Vote pass, run only when the target isn't given: it reads bounds
            # only, because in object mode the bmesh is freed when the callback
            # returns — island references must not escape it, so just the tile
            # crosses the pass boundary and islands are re-walked to apply.
            bounds = []
            for o in meshes:

                def _read_bounds(bm, obj=o):
                    uvl = bm.loops.layers.uv.active
                    if uvl is None:
                        return
                    bounds.extend(
                        _UvUtilsInternal._island_bounds(island, uvl)
                        for island in _UvUtilsInternal._target_islands(obj, bm, uvl)
                    )

                _UvUtilsInternal._uv_read(o, _read_bounds)

            tile = ptk.MathUtils.majority_tile(bounds)
            if tile is None:
                return None

        margin = ptk.MathUtils.uv_tile_margin(map_size)
        seen = moved = 0
        for o in meshes:

            def _gather(bm, obj=o):
                nonlocal seen, moved
                uvl = bm.loops.layers.uv.active
                if uvl is None:
                    return
                for island in _UvUtilsInternal._target_islands(obj, bm, uvl):
                    seen += 1
                    du, dv = ptk.MathUtils.fit_into_tile(
                        _UvUtilsInternal._island_bounds(island, uvl), tile, margin
                    )
                    if du or dv:
                        _UvUtilsInternal._move_island(island, uvl, du, dv)
                        moved += 1

            _UvUtilsInternal._uv_edit(o, _gather)
        return moved if seen else None

    @staticmethod
    @CoreUtils.undoable
    def orient_uv_shells(objects, to_edge=False):
        """Orient the selected UV shells — mirror of Maya's ``texOrientShells`` /
        ``UvUtils.orient_shells`` (``to_edge=False`` -> native ``uv.align_rotation`` AUTO: square each
        shell to its nearest axis) and ``texOrientEdge`` (``to_edge=True`` -> EDGE: orient each shell
        so its selected edge runs along U/V). Drives the native operator against the edit-mesh, so it
        needs EDIT mode. Returns 1 if the operator ran, else 0."""
        import bpy

        if not any(o.mode == "EDIT" for o in EditUtils._meshes(objects)):
            return 0
        try:
            bpy.ops.uv.align_rotation(method="EDGE" if to_edge else "AUTO")
            return 1
        except RuntimeError:
            return 0  # e.g. EDGE with no edge selected

    @staticmethod
    def orient_shells(objects, to_edge=False):
        """Orient the selected UV shells — mirror of mayatk's ``UvUtils.orient_shells`` (the
        name tentacle's Shell Xform panel calls): :func:`orient_uv_shells`, one undo step."""
        return UvUtils.orient_uv_shells(objects, to_edge=to_edge)

    @staticmethod
    @CoreUtils.undoable
    def randomize_uv_shells(objects, seed=0):
        """Randomly offset the selected UV shells — mirror of Maya's ``RandomizeShells`` (a per-shell
        random translation; ``seed`` makes it deterministic). Drives ``uv.randomize_uv_transform``
        against the edit-mesh, so it needs EDIT mode. Returns 1 if the operator ran, else 0."""
        import bpy

        if not any(o.mode == "EDIT" for o in EditUtils._meshes(objects)):
            return 0
        try:
            bpy.ops.uv.randomize_uv_transform(
                random_seed=seed,
                use_loc=True,
                loc=(0.5, 0.5),
                use_rot=False,
                use_scale=False,
            )
            return 1
        except RuntimeError:
            return 0
