# !/usr/bin/python
# coding=utf-8
"""Mesh-editing utilities — reduce/decimate, coplanar dissolve, triangulate / tris-to-quads,
subdivide, and Subdivision-Surface levels.

``decimate`` / ``dissolve_coplanar`` mirror mayatk's ``EditUtils`` names. The triangulate /
tris-to-quads / subdivide helpers use Blender-idiomatic names (Maya routes these through mel,
so there's no mtk name to mirror). bmesh ops act on ``obj.data`` directly (no edit mode); the
modifier helpers bake via ``modifier_apply`` (guarded into OBJECT mode). All **headless-testable**.

``import bpy`` / ``bmesh`` are deferred into the call bodies (no import side effects).
"""

import logging
import math
from typing import Any, Callable, List, Optional

import pythontk as ptk

from blendertk.core_utils._core_utils import (
    CoreUtils,
)  # shared OBJECT-mode guard + window-independent selection read
from blendertk.edit_utils._mirrored_copies import MirroredCopies
from blendertk.node_utils._node_utils import NodeUtils  # keep-transform reparent

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------- normals / shading


# ---------------------------------------------------------------- cleanup


# NOTE: ``find_problem_geometry`` (+ its ``_is_convex`` / ``_is_planar`` helpers) and
# ``clean_geometry`` moved to
# ``core_utils/diagnostics/mesh_diag.py`` (``MeshDiagnostics``) — mirror of mayatk, where mesh
# problem-detection lives in ``Diagnostics`` not ``EditUtils``. Reached as
# ``btk.Diagnostics.find_problem_geometry`` (class-only — diagnostics is a submodule, not a flat
# ``_*_utils`` root); ``mesh_diag`` imports ``_bmesh_each`` / ``_object_mode`` here.


# ---------------------------------------------------------------- crease (subsurf edge crease)


# ---------------------------------------------------------------- mirror / cut-on-axis
_AXIS_INDEX = {"x": 0, "y": 1, "z": 2}


# ---------------------------------------------------------------- wedge / snap-closest-verts


# ----------------------------------------------------------------------------
# Object-array primitives — shared by the duplicate_linear / _radial / _grid tools
# (each has its own panel, but they all build copies the same way, so these stay
# here in the shared edit engine rather than duplicated per tool).
# ----------------------------------------------------------------------------


# Stable metric order so two objects compare element-for-element via ptk.are_similar.
_SIMILAR_FLAG_ORDER = (
    "vertex",
    "edge",
    "face",
    "triangle",
    "shell",
    "uvcoord",
    "area",
    "world_area",
    "bounding_box",
)


class _EditUtilsInternal(object):
    """Internal helpers for EditUtils."""

    #: ``decimate``'s former symmetry switch: an object axis now.
    _former_symmetry = staticmethod(
        ptk.Deprecation.values(
            {True: "x", False: None},
            what="EditUtils.decimate symmetry",
            remove_in="0.34.0",
            since="2026-12-14",
            reason="A symmetry is the object axis it is held about: 'x', 'y', 'z' or None.",
        )
    )

    @staticmethod
    def _meshes(objects):
        """The meshes among *objects* (objects or their names)."""
        return [
            o for o in CoreUtils.get_objects(objects) if getattr(o, "type", None) == "MESH"
        ]

    @staticmethod
    def _solid(objects, tool) -> list:
        """Those of *objects* a plane of the world can cut or mirror: one with a scale of zero is left out,
        and *tool* says so."""
        flat = [obj.name for obj in objects if CoreUtils._is_flat(obj)]
        if flat:
            print(f"[{tool}] Skipped {', '.join(flat)}: a scale is zero.")
        return [obj for obj in objects if obj.name not in flat]

    @staticmethod
    def _reshapable(objects, tool) -> list:
        """Those of *objects* that Blender gives another mesh: not what a library holds, nor an override of
        it, which *tool* names."""
        overrides = [obj.name for obj in objects if obj.override_library]
        if overrides:
            print(f"[{tool}] Skipped {', '.join(overrides)}: an override of a library's object.")
        return CoreUtils._editable([obj for obj in objects if not obj.override_library], tool)

    @staticmethod
    def _bmesh_edit(obj, fn, keep_normals=False):
        """Run ``fn(bm)`` against a bmesh built from ``obj``'s data, then write it back (headless).
        A mesh a library holds is left as it is, and said. With *keep_normals* its custom normals point
        after as they did (:meth:`_hold_normals`), whatever *fn* does to the faces round them."""
        import bmesh

        if not CoreUtils._editable([obj], "edit", data=True):
            return
        if keep_normals:
            _EditUtilsInternal._hold_normals(obj)
        bm = bmesh.new()
        bm.from_mesh(obj.data)
        fn(bm)
        bm.to_mesh(obj.data)
        bm.free()
        obj.data.update()
        if keep_normals:
            _EditUtilsInternal._put_normals(obj)

    #: The corner attribute :meth:`_hold_normals` keeps a mesh's custom normals in.
    _HELD_NORMALS = "btk_held_normals"

    @staticmethod
    def _hold_normals(obj, world=True):
        """Keep the custom normals of *obj*, as they point in the world (*world* off: in its own space), in an
        attribute of its mesh, which a cut blends and a join carries along: Blender's own are angles from a
        normal that changes with the faces round it. Nothing for a mesh with none. A reduction, which blends
        across borders, takes :meth:`_hold_look`."""
        import numpy as np

        mesh = obj.data
        if mesh.has_custom_normals:
            normals = np.empty(len(mesh.loops) * 3, dtype=np.float32)
            mesh.corner_normals.foreach_get("vector", normals)
            normals = normals.reshape(-1, 3)
            if world:
                normals = normals @ np.linalg.pinv(np.array(obj.matrix_world.to_3x3()))
            held = mesh.attributes.new(_EditUtilsInternal._HELD_NORMALS, "FLOAT_VECTOR", "CORNER")
            held.data.foreach_set("vector", normals.astype(np.float32).ravel())

    @staticmethod
    def _put_normals(obj, world=True):
        """Give *obj* the custom normals :meth:`_hold_normals` kept in its mesh, *world* as it was there, or in
        one joined to it: a corner of a mesh that had none keeps Blender's own."""
        import numpy as np

        mesh = obj.data
        held = mesh.attributes.get(_EditUtilsInternal._HELD_NORMALS)
        if held is None:
            return
        normals = np.empty(len(mesh.loops) * 3, dtype=np.float32)
        held.data.foreach_get("vector", normals)
        mesh.attributes.remove(held)
        if len(normals):
            normals = normals.reshape(-1, 3)
            if world:
                normals = normals @ np.array(obj.matrix_world.to_3x3())
            normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-12)
            mesh.normals_split_custom_set(normals.tolist())

    @staticmethod
    def _bmesh_each(objects, fn):
        """Apply the bmesh edit ``fn(bm)`` to every mesh in ``objects``."""
        for o in _EditUtilsInternal._meshes(objects):
            _EditUtilsInternal._bmesh_edit(o, fn)

    @staticmethod
    def _cut_offsets(
        amount, span, distribution="linear", weight_bias=0.5, weight_curve=2.0
    ):
        """Signed axis offsets (from the pivot) for ``amount`` cuts across ``span`` — mirror of
        ``mtk``'s ``_cut_offsets``. Each cut lands at ``(f - 0.5) * span`` where ``f`` is a
        :class:`pythontk.ProgressionCurves` curve evaluated on a symmetric ``t`` in ``[0, 1]``:
        ``"linear"`` yields the historical even fill; non-linear modes warp interior density
        toward one end while endpoints stay at ``±span/2``."""
        return ptk.ProgressionCurves.centered_offsets(
            amount, span, distribution, weight_bias, weight_curve
        )

    @staticmethod
    def _face_shells(bm):
        """The shells (edge-connected face islands) of ``bm``, each a list of its faces."""
        return ptk.IterUtils.group_linked(bm.faces, (e.link_faces for e in bm.edges))

    @staticmethod
    def _edit_mesh_each(meshes, fn):
        """Run ``fn(bm, obj) -> int`` against each mesh's **live edit** bmesh, entering/restoring the
        OBJECT↔EDIT round-trip as needed (multi-object edit) and flushing edits per mesh. Returns the
        summed ``fn`` contributions (``fn`` returns the count it produced, ``0`` to skip flushing that
        mesh).

        Use this for ops that act on the user's **component selection** (edges/verts): that selection
        lives on the mesh data and survives the mode toggle, so the same captured components are seen on
        every call (e.g. the Preview path's Object→Edit→Object cycle) — unlike :func:`_bmesh_edit`, which
        rebuilds a detached bmesh from object data and would drop the selection. ``meshes`` must be a
        non-empty list of mesh objects (callers filter via :func:`_meshes` and raise their own
        domain-specific message)."""
        import bpy
        import bmesh

        def run(meshes):
            total = 0
            for o in meshes:
                n = fn(bmesh.from_edit_mesh(o.data), o)
                if n:
                    bmesh.update_edit_mesh(o.data)
                    total += n
            return total

        # The window's view layer + context: windowless, mode_set poll-fails.
        with CoreUtils.window_context_override():
            if getattr(CoreUtils.active_object(), "mode", "OBJECT") == "EDIT":
                return run(meshes)
            with CoreUtils._operating_on(meshes, "edit") as taken:
                if not taken:
                    return 0
                bpy.ops.object.mode_set(mode="EDIT")
                try:
                    return run(taken)
                finally:
                    bpy.ops.object.mode_set(mode="OBJECT")

    @staticmethod
    def _apply_modifier(obj, mod_name, shared=False):
        """Apply the modifier *mod_name* of *obj*, one that takes it (:meth:`_bakeable`, asked before the
        modifier is made). Blender applies none to a mesh that linked duplicates share: *obj* gets one of
        its own, or, with *shared*, they all get what is made."""
        import bpy

        mesh = obj.data
        with CoreUtils._operating_on([obj], "modifier_apply") as taken:
            if taken:
                bpy.ops.object.modifier_apply(modifier=mod_name, single_user=mesh.users > 1)
        if shared and obj.data != mesh:
            name = mesh.name
            mesh.user_remap(obj.data)
            bpy.data.meshes.remove(mesh)
            obj.data.name = name

    @staticmethod
    def _bakeable(meshes, tool, note=None) -> list:
        """Those of *meshes* a modifier can be applied to: this file's own that can be selected
        (``CoreUtils._operating_on``), and without shape keys, where Blender applies none that makes or
        takes away points. Any other is left out, and said (*note*; the log)."""
        with CoreUtils.preserved_selection(), CoreUtils._operating_on(meshes, tool) as taken:
            meshes = list(taken)
        for o in meshes:
            if o.data.shape_keys:
                (note or logger.warning)(f"{o.name} is left as it is: no modifier can be applied to its shape keys.")
        return [o for o in meshes if not o.data.shape_keys]

    @staticmethod
    def _show_as(objects, source):
        """Put *objects* in *source*'s collections alone, and hide them where it is hidden."""
        homes = list(source.users_collection)
        layer = CoreUtils.active_view_layer()
        for obj in objects:
            for home in [c for c in obj.users_collection if c not in homes]:
                home.objects.unlink(obj)
            for flag in ("hide_viewport", "hide_render", "hide_select"):
                setattr(obj, flag, getattr(source, flag))
            if source.hide_get(view_layer=layer):
                obj.hide_set(True, view_layer=layer)

    @staticmethod
    def _collapse(obj, ratio, triangulate, symmetry, vgroup=None):
        """A Decimate (COLLAPSE) modifier last on *obj*'s stack, keeping
        *ratio* of its faces, symmetric about *symmetry* (an object axis,
        ``"x"``; ``None``: not held); *vgroup* limits it to that group's
        vertices."""
        mod = obj.modifiers.new(name="Decimate", type="DECIMATE")
        mod.decimate_type = "COLLAPSE"
        mod.ratio = max(0.0, min(1.0, ratio))
        mod.use_collapse_triangulate = triangulate
        if vgroup is not None:
            mod.vertex_group = vgroup.name
            mod.vertex_group_factor = 1.0  # 0 disables the weighting entirely
        if symmetry:
            mod.use_symmetry = True
            mod.symmetry_axis = symmetry.upper()
        return mod

    @staticmethod
    def _triangles(obj) -> int:
        """The triangles *obj* writes: its evaluated mesh's (the modifier
        stack applied)."""
        return CoreUtils._mesh_face_counts(obj.evaluated_get(CoreUtils._evaluated_depsgraph()).data)[0]

    @staticmethod
    @CoreUtils._object_mode
    def _decimate_meshes(meshes, scoped, target, unit, limit, hard_edges, preserve_quads, symmetry, apply, say):
        """Worker for :meth:`EditUtils.decimate` — ``scoped`` are the meshes (a subset of ``meshes``)
        that were in Edit Mode at call time and so decimate only across their selected components.
        Runs in Object Mode (``modifier_apply`` needs it); the Edit-Mode selection is flushed onto
        ``Mesh.vertices[].select`` on the way out, so it is still readable here. Returns the
        processed objects."""
        import bmesh
        import bpy

        from blendertk.edit_utils.components import Components

        internal = _EditUtilsInternal
        done, made = [], set()  # a mesh that linked duplicates share is reduced once, for them all
        looks = []
        for o in internal._bakeable(meshes, "decimate", say) if apply else meshes:
            me = o.data
            if apply and me in made:
                done.append(o)
                continue
            if apply:
                looks.append((o, internal._hold_look(me, hard_edges)))
            if o in scoped:
                pct = max(0.0, min(99.0, 100.0 - float(target)))
                selected = [v.index for v in me.vertices if v.select]
                if not selected:
                    continue  # empty selection: Blender's own edit-mode Decimate is a no-op
                # Selected verts weight 1, everything else 0: an edge with an unweighted end never
                # collapses, so the collapsible region is exactly the faces whose verts are all
                # selected (Blender's edit-mode Decimate scopes by vertex selection the same way).
                is_sel = [False] * len(me.vertices)
                for i in selected:
                    is_sel[i] = True
                if not preserve_quads:  # scope the pre-triangulation to that region too
                    internal._bmesh_edit(
                        o,
                        lambda bm: bmesh.ops.triangulate(
                            bm,
                            faces=[
                                f
                                for f in bm.faces
                                if all(is_sel[v.index] for v in f.verts)
                            ],
                        ),
                    )
                n_region = sum(
                    1 for f in me.polygons if all(is_sel[i] for i in f.vertices)
                )
                if not n_region:
                    continue  # verts/edges only — nothing the collapse could remove
                # The modifier's ratio is against the WHOLE mesh's face count, so an unadjusted
                # ratio would collapse the region as far as it can go. Fold the region's share in
                # so the percent reads as "of the SELECTED faces" (what edit-mode Decimate does).
                ratio = 1.0 - (pct / 100.0) * (n_region / len(me.polygons))
                vgroup = o.vertex_groups.new(name="Decimate")
                vgroup.add(selected, 1.0, "REPLACE")
                # (a whole-mesh pre-triangulate would reach outside the selection — done above instead)
                mod = internal._collapse(o, ratio, False, symmetry, vgroup)
                if apply:
                    vg_name = vgroup.name
                    internal._apply_modifier(o, mod.name, shared=True)
                    # (re-fetch: the apply invalidates the RNA handle)
                    o.vertex_groups.remove(o.vertex_groups[vg_name])
                made.add(o.data)
                done.append(o)
                continue

            total = internal._triangles(o)
            count = ptk.MeshReduction.count(total, target, unit) if target is not None else None

            def reduce_to(asked, o=o, total=total):
                mod = internal._collapse(o, float(asked) / max(total, 1), not preserve_quads, symmetry)
                if apply:
                    internal._apply_modifier(o, mod.name, shared=True)
                    made.add(o.data)
                return o

            mends = apply and not preserve_quads
            stands = Components.get_shape_check(o) if mends or limit is not None else None
            if limit is None:  # made in place: nothing to measure, nothing to discard
                fit = ptk.MeshReduction.reduce(
                    o.name,
                    total,
                    make=reduce_to,
                    measure=lambda _made, o=o: (internal._triangles(o), None),
                    discard=lambda _made: None,
                    count=count,
                    note=say,
                )
                if fit.made is not None and mends:
                    internal._mend_reduced(o, stands)
                done.append(o)
                continue
            # Held: trials on copies that share the mesh, each with the modifier
            # live, measured as written against the mesh as it stands; the count
            # that holds is then made in place.
            home = o.users_collection[0] if o.users_collection else bpy.context.scene.collection
            asked, trials = {}, []

            def make(wanted, o=o, total=total, home=home):
                trial = o.copy()
                home.objects.link(trial)
                internal._collapse(trial, float(wanted) / max(total, 1), not preserve_quads, symmetry)
                asked[trial.name] = wanted
                trials.append(trial.name)
                return trial

            def measure(trial, stands=stands):
                return internal._triangles(trial), Components.get_surface_deviation(trial, stands, limit=limit)

            def discard(trial):
                bpy.data.objects.remove(trial, do_unlink=True)

            try:
                fit = ptk.MeshReduction.reduce(
                    o.name, total, make=make, measure=measure, discard=discard, count=count, limit=limit, note=say
                )
                kept = asked[fit.made.name] if fit.made is not None else None
            finally:  # the one that held, and any a failure left standing
                for name in trials:
                    if name in bpy.data.objects:
                        discard(bpy.data.objects[name])
            if kept is not None:
                reduce_to(kept)
                if mends:
                    internal._mend_reduced(o, stands, limit)
            done.append(o)
        for o, look in looks:
            internal._put_look(o.data, look)
        if apply:  # ``_apply_modifier`` narrows the selection to its last target; re-select what
            # we touched so the mode restore re-enters multi-object Edit Mode.
            CoreUtils.select(done, "add")
        return done

    @staticmethod
    def _hold_look(mesh, hard_edges):
        """What *mesh* carries, as it is, for :meth:`_put_look`: ``(corners, normals, colors, hard)``,
        *normals* its custom ones, ``None`` for a mesh with none, and *hard* its edges marked sharp,
        ``None`` unless *hard_edges*."""
        from blendertk.edit_utils._surface_read import SurfaceRead
        from blendertk.edit_utils.components import Components

        colors = {
            layer.name: SurfaceRead.rows(layer.data, "color", 4)
            for layer in mesh.color_attributes
            if layer.domain == "CORNER"
        }
        corners, normals = SurfaceRead.corners(mesh)
        hard = Components._hard_edges(mesh) if hard_edges else None
        return corners, normals if mesh.has_custom_normals else None, colors, hard

    @staticmethod
    def _put_look(mesh, look):
        """Give *mesh*, reduced since, the look of its place on the mesh as it was (:meth:`_hold_look`):
        each corner its colors and custom normals, each edge its mark. Blender blends the colors on
        either side of a border, carries a custom normal over as numbers that only mean it where it
        was, and drops the marks of the edges it collapses."""
        from blendertk.edit_utils.components import Components

        was, normals, colors, hard = look
        now, own = Components._read_corners(mesh)
        if was.same_faces(now):
            return
        if hard is not None:
            Components._write_hard_edges(mesh, was.carry_lines(hard, now))
        if not (colors or normals is not None):
            return
        pins = was.pins(now)
        for name, value in colors.items():
            value = was.carry(value, now, pins=pins)
            mesh.color_attributes[name].data.foreach_set("color", value.astype("f4").reshape(-1))
        if normals is not None:
            taken = was.carry_normals(normals, now, own, pins=pins)
            # Its edges have their marks where they were put: only one the normals part at takes another.
            Components._write_normals(mesh, now, own if hard is None else taken, taken)
        mesh.update()

    @staticmethod
    def _mend_reduced(o, stands, limit=None):
        """The triangles of *o* that a reduction left with no width, folded back
        over their neighbors or on edge, taken away (``ptk.MeshReduction.mends``:
        an edge flipped, or a vertex merged into the one at its place or at a flap's foot): held
        to *stands*, the mesh as it was (its ``ptk.ShapeCheck``), and to *limit*, its
        max deviation, if any. An edge stays where a flip would show: along a UV seam
        (not where a map's halves meet at one end, as at a ball's pole), between
        materials, and a hard one the flip would soften. Only a mesh of
        triangles is read. Returns how many edges were mended. Mirror of mayatk's."""
        from blendertk.edit_utils.components import Components

        mended = 0
        if stands is None or o.modifiers:  # nothing to be held to, or not yet made
            return 0
        for _pass in range(20):  # each leaves fewer: one mended may free the one beside it
            points, triangles, faces = Components.get_world_triangles(o)
            if len(set(faces)) != len(triangles):
                break
            made = _EditUtilsInternal._mend_once(o, points, triangles, stands, limit)
            if not made:
                break
            mended += made
        return mended

    @staticmethod
    def _mend_once(o, points, triangles, stands, limit):
        """One pass of :meth:`_mend_reduced` over *o*'s *triangles*."""
        import bmesh
        import pythontk as ptk

        mesh = bmesh.new()
        try:
            mesh.from_mesh(o.data)
            mesh.verts.ensure_lookup_table()
            maps = mesh.loops.layers.uv.values()

            def edge(u, v):
                return mesh.edges.get((mesh.verts[u], mesh.verts[v]))

            def free(u, v, w):
                between = edge(u, v)
                sides = between.link_faces
                if len(sides) != 2 or sides[0].material_index != sides[1].material_index or between.seam:
                    return False
                if not between.smooth and any(edge(w, end).smooth for end in (u, v)):
                    return False
                corners = [{loop.vert.index: loop for loop in side.loops} for side in sides]
                return all(any(corners[0][end][uv].uv == corners[1][end][uv].uv for end in (u, v)) for uv in maps)

            flips, merges = ptk.MeshReduction.mends(stands, points, triangles, limit, free)
            for u, v in flips:
                bmesh.ops.rotate_edges(mesh, edges=[edge(u, v)], use_ccw=False)
            if merges:
                bmesh.ops.weld_verts(mesh, targetmap={mesh.verts[v]: mesh.verts[u] for u, v in merges})
            if flips or merges:
                mesh.to_mesh(o.data)
                o.data.update()
        finally:
            mesh.free()
        return len(flips) + len(merges)

    @staticmethod
    @CoreUtils._object_mode
    def _dissolve_coplanar_meshes(
        meshes, scoped, angle_tolerance, delimit, preserve_borders, apply
    ):
        """Worker for :meth:`EditUtils.dissolve_coplanar` — ``scoped`` are the meshes that were in
        Edit Mode at call time; those dissolve only among their selected verts/edges (bmesh
        ``dissolve_limit``, the same solver the PLANAR Decimate modifier runs, which itself has no
        vertex-group input). Returns the processed objects."""
        import bmesh

        limit = math.radians(angle_tolerance)
        delimit = set(delimit or ())
        done, made = [], set()  # as in _decimate_meshes
        narrowed = False
        for o in _EditUtilsInternal._bakeable(meshes, "dissolve_coplanar") if apply else meshes:
            if apply and o.data in made:
                done.append(o)
                continue
            if o in scoped:
                if not any(e.select for e in o.data.edges):
                    continue  # nothing to dissolve between

                def _dissolve(bm):
                    bmesh.ops.dissolve_limit(
                        bm,
                        angle_limit=limit,
                        use_dissolve_boundaries=not preserve_borders,
                        verts=[v for v in bm.verts if v.select],
                        edges=[e for e in bm.edges if e.select],
                        delimit=delimit,
                    )

                _EditUtilsInternal._bmesh_edit(o, _dissolve)
                done.append(o)
                continue
            mod = o.modifiers.new(name="Decimate", type="DECIMATE")
            mod.decimate_type = "DISSOLVE"
            mod.angle_limit = limit
            mod.use_dissolve_boundaries = not preserve_borders
            if delimit:
                mod.delimit = delimit
            if apply:
                _EditUtilsInternal._apply_modifier(o, mod.name, shared=True)
                made.add(o.data)
                narrowed = True
            done.append(o)
        if narrowed:  # see _decimate_meshes
            CoreUtils.select(done, "add")
        return done

    @staticmethod
    def _edge_is_uv_seam(edge, uv_layer):
        """True when ``edge`` lies on a UV-island boundary — the UV coords of its shared verts differ
        between the two adjacent faces (the standard UV-seam test). Interior, exactly-two-face edges only."""
        if len(edge.link_faces) != 2:
            return False
        f1, f2 = edge.link_faces
        for v in edge.verts:
            uv1 = next((loop[uv_layer].uv for loop in f1.loops if loop.vert is v), None)
            uv2 = next((loop[uv_layer].uv for loop in f2.loops if loop.vert is v), None)
            if uv1 is None or uv2 is None:
                return False
            if (uv1 - uv2).length > 1e-6:
                return True
        return False

    @staticmethod
    def _selected_edges(bm):
        """The selected edges of ``bm``, else those of its selected vertices (Maya's conversion
        of a vertex selection to edges)."""
        return {e for e in bm.edges if e.select} or {
            e for v in bm.verts if v.select for e in v.link_edges
        }

    @staticmethod
    def _smooth_faces(faces, given):
        """Shade ``faces`` smooth, their edges outside ``given`` keeping their look: a flat face's
        edges all look hard whatever their flag, so its other edges turn sharp."""
        for face in faces:
            if face.smooth:
                continue
            face.smooth = True
            for edge in face.edges:
                if edge not in given and len(edge.link_faces) == 2:
                    edge.smooth = False

    @staticmethod
    @CoreUtils._object_mode
    def _clear_selected_split_normals(objects):
        """Clear the custom split normals at the vertices of the selected edges; returns the number
        of meshes changed. The mesh's other normals stay, and its other edges keep their look: one
        sharp under normals that hid it (as an import can state it) turns smooth."""
        changed = 0
        for o in _EditUtilsInternal._meshes(objects):
            me = o.data
            if not me.has_custom_normals:
                continue
            normals = [n.vector.copy() for n in me.corner_normals]
            starts = [polygon.loop_start for polygon in me.polygons]
            touched = set()

            def _corner(face, vert):
                at = next(i for i, loop in enumerate(face.loops) if loop.vert is vert)
                return normals[starts[face.index] + at]

            def _f(bm):
                given = _EditUtilsInternal._selected_edges(bm)
                verts = {v for e in given for v in e.verts}
                touched.update(v.index for v in verts)
                for edge in {e for v in verts for e in v.link_edges} - given:
                    if edge.smooth or len(edge.link_faces) != 2:
                        continue
                    a, b = edge.link_faces
                    if all((_corner(a, v) - _corner(b, v)).length < 1e-3 for v in edge.verts):
                        edge.smooth = True

            _EditUtilsInternal._bmesh_edit(o, _f)
            if touched:
                for loop in me.loops:
                    if loop.vertex_index in touched:
                        normals[loop.index] = (0.0, 0.0, 0.0)  # Blender's own normal
                me.normals_split_custom_set(normals)
                changed += 1
        return changed

    @staticmethod
    @CoreUtils._object_mode
    def _set_custom_split_normals(objects, add):
        """Add/clear custom split normals on the given mesh object(s); returns the number of meshes
        actually changed. Meshes already in the target state are skipped: the operator merely returns
        ``{'CANCELLED'}`` for them (it does NOT raise), so counting the loop would report every mesh
        as changed."""
        import bpy

        op = (
            bpy.ops.mesh.customdata_custom_splitnormals_add
            if add
            else bpy.ops.mesh.customdata_custom_splitnormals_clear
        )
        changed = 0
        for o in _EditUtilsInternal._meshes(objects):
            if o.data.has_custom_normals == add:
                continue
            try:
                # Named, not made active: one that no view layer holds cannot be.
                with bpy.context.temp_override(object=o, active_object=o, mesh=o.data):
                    op()
                changed += 1
            except RuntimeError:
                pass  # poll refusal (library-linked / non-editable mesh) — skip it, keep the batch going
        return changed

    @staticmethod
    def _crease_layer(bm):
        """The bmesh edge-crease float layer: the ``crease_edge`` attribute."""
        return bm.edges.layers.float.get("crease_edge") or bm.edges.layers.float.new(
            "crease_edge"
        )

    @staticmethod
    def _manip_point(obj):
        """World point matching Blender's active Transform Pivot Point setting — the Blender
        analog of Maya's polyMirrorFace ``"manip"`` pivot (wherever the on-screen manipulator
        currently sits). ``mirror``/``cut_along_axis`` process one object at a time, so the
        per-selection modes (``ACTIVE_ELEMENT`` / ``INDIVIDUAL_ORIGINS`` / ``MEDIAN_POINT``) all
        collapse to that object's own origin; only ``CURSOR`` and ``BOUNDING_BOX_CENTER`` resolve
        to something else."""
        import bpy

        mode = bpy.context.scene.tool_settings.transform_pivot_point
        if mode == "CURSOR":
            return bpy.context.scene.cursor.location.copy()
        if mode == "BOUNDING_BOX_CENTER":
            from blendertk.xform_utils._xform_utils import XformUtils

            mn, mx = XformUtils.get_world_bbox(obj)
            return (mn + mx) / 2.0
        return obj.matrix_world.translation.copy()

    #: Pivot keys whose frame is the object's own, not the world's. Mirrors
    #: mayatk's set of the same name, minus the two pivots Blender has no
    #: equivalent for ("original" needs bake history, "baked" a rotate pivot).
    OBJECT_FRAME_PIVOTS = frozenset({"object", "manip"})

    #: Values ``axis_frame`` accepts. ``"auto"`` derives the frame from the
    #: pivot; the rest name it outright.
    AXIS_FRAMES = frozenset({"auto", "world"} | set(OBJECT_FRAME_PIVOTS))

    @staticmethod
    def _resolve_axis_frame(pivot, axis_frame=None):
        """The frame name the axes come from, or ``None`` for world axes.

        ONE parameter answers "which axes", so every value stays meaningful:
        ``None`` / ``"auto"`` derives it from the pivot (a pivot in
        :attr:`OBJECT_FRAME_PIVOTS` brings its own frame, anything else —
        including a tuple — is world), ``"world"`` forces world axes, and any
        other frame name forces THAT frame whatever the pivot is. The last case
        is the one a pivot alone cannot express: keeping an exact world POINT
        while still tilting the plane into the object, which is what mayatk's
        ``cut_along_axis`` needs when it hands its follow-on mirror a bare
        tuple. Same vocabulary as ``mtk.EditUtils``' ``axis_frame``.
        """
        internal = _EditUtilsInternal
        if axis_frame is not None and axis_frame != "auto":
            if axis_frame not in internal.AXIS_FRAMES:
                raise ValueError(
                    f"axis_frame must be one of {sorted(internal.AXIS_FRAMES)}, "
                    f"got {axis_frame!r}"
                )
            return None if axis_frame == "world" else axis_frame
        if isinstance(pivot, str) and pivot in internal.OBJECT_FRAME_PIVOTS:
            return pivot
        return None

    @staticmethod
    def _plane_frame(obj, axis, pivot, axis_frame=None, box_of=None):
        """World-space ``(point, unit normal)`` of the mirror/cut plane for ``axis`` about ``pivot``.

        ``pivot``: ``"manip"`` (Blender's current Transform Pivot Point, see :func:`_manip_point`),
        ``"object"`` (object origin, **object-local** axis), ``"world"`` (world origin),
        ``"center"`` (world-bbox center), ``"xmin"`` / ``"xmax"`` / … (that world-bbox face), or a
        world ``(x, y, z)`` point. ``"object"`` and ``"manip"`` are OBJECT-frame — the plane tilts
        with the object (mirroring mayatk's ``OBJECT_FRAME_PIVOTS``); the rest use world axes,
        and ``"manip"`` still takes its POINT from the pivot setting. The normal is the unsigned
        +axis direction — callers carry the axis sign separately (it only picks a side, never the
        plane itself).

        ``axis_frame`` overrides which axes the normal comes from without touching
        the point — see :func:`_resolve_axis_frame`. ``box_of``: the objects whose bounding
        box a box pivot is of, else ``obj``'s own.
        """
        from mathutils import Vector

        from blendertk.xform_utils._xform_utils import XformUtils

        base = str(axis).lstrip("-").lower()
        idx = _AXIS_INDEX[base]
        n = Vector((0.0, 0.0, 0.0))
        n[idx] = 1.0

        # "object" and "manip" are OBJECT-frame pivots: the plane tilts with the
        # object. Mirrors mayatk's OBJECT_FRAME_PIVOTS, which has always included
        # "manip" -- until 2026-08-21 this returned the manip POINT with a WORLD
        # axis, so mirror(pivot="manip") on a rotated object tilted the plane in
        # Maya and stayed world-aligned here, and the twins produced different
        # geometry from the same call. Only the AXES changed; the point still
        # comes from Blender's Transform Pivot Point setting.
        # One normal for every branch below: the FRAME decides which axes it
        # comes from, the PIVOT only decides where the plane sits. Keeping the
        # two separate is what lets a caller name an exact world point and still
        # tilt the plane into the object (or the reverse).
        if _EditUtilsInternal._resolve_axis_frame(pivot, axis_frame) is not None:
            n = (obj.matrix_world.to_3x3() @ n).normalized()

        if pivot == "manip":
            return _EditUtilsInternal._manip_point(obj), n
        if pivot == "object":
            return obj.matrix_world.translation.copy(), n
        if isinstance(pivot, (tuple, list)) and len(pivot) == 3:
            return Vector(pivot), n
        if pivot == "world":
            return Vector((0.0, 0.0, 0.0)), n
        mn, mx = XformUtils._combined_bbox(box_of or [obj])
        p = (mn + mx) / 2.0
        if isinstance(pivot, str) and len(pivot) == 4 and pivot[1:] in ("min", "max"):
            face_idx = _AXIS_INDEX[pivot[0]]
            p[face_idx] = (mn if pivot.endswith("min") else mx)[face_idx]
        return p, n  # "center" (or unknown -> bbox center)

    @staticmethod
    def _world_reflection(point, normal):
        """World-space reflection matrix across the plane ``(point, normal)``."""
        from mathutils import Matrix

        return (
            Matrix.Translation(point)
            @ Matrix.Scale(-1.0, 4, normal)
            @ Matrix.Translation(-point)
        )

    @staticmethod
    def _local_reflection(obj, point, normal):
        """The world reflection across plane ``(point, normal)`` expressed in ``obj``-local coords
        (exact under any object matrix, including non-uniform scale)."""
        m = obj.matrix_world
        refl_w = _EditUtilsInternal._world_reflection(point, normal)
        return m.inverted() @ refl_w @ m

    @staticmethod
    def _local_bisect_plane(obj, point, normal):
        """World plane -> ``obj``-local ``(plane_co, plane_no)`` for ``bmesh.ops.bisect_plane``
        (plane normals are covectors: local normal = M3ᵀ·world normal, side-preserving)."""
        m = obj.matrix_world
        return m.inverted() @ point, (m.to_3x3().transposed() @ normal).normalized()

    @staticmethod
    def _rounding(mesh) -> float:
        """How far apart two readings of one point of *mesh* may lie, in its own units. Points are
        single precision, so it grows with their numbers: a hundredfold in a scene of centimeters."""
        import numpy as np

        points = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
        mesh.vertices.foreach_get("co", points)
        return 1e-6 * float(np.abs(points).max(initial=0.0))

    @staticmethod
    def _reflect(bm, verts, faces, refl, across):
        """Reflect *verts* of *bm* by the local matrix *refl*, each where every shape key has it too, and
        reverse the winding of *faces*. The normals held for them (:meth:`_hold_normals`) are reflected
        across the plane, whose normal in the world is *across*."""
        import bmesh

        shapes = bm.verts.layers.shape.values()
        for v in verts:
            v.co = refl @ v.co
            for shape in shapes:
                v[shape] = refl @ v[shape]
        held = bm.loops.layers.float_vector.get(_EditUtilsInternal._HELD_NORMALS)
        if held is not None:
            for face in faces:
                for corner in face.loops:
                    corner[held] = corner[held].reflect(across)
        bmesh.ops.reverse_faces(bm, faces=faces)

    @staticmethod
    def _flip_mesh(obj, axis_index):
        """Mirror the mesh of *obj*, every shape of it, along an axis of its own, its faces still outward and
        its custom normals mirrored with it."""
        from mathutils import Matrix, Vector

        across = Vector([float(i == axis_index) for i in range(3)])
        flip = Matrix.Scale(-1.0, 4, across)
        internal = _EditUtilsInternal
        internal._hold_normals(obj, world=False)
        internal._bmesh_edit(obj, lambda bm: internal._reflect(bm, bm.verts, bm.faces[:], flip, across))
        internal._put_normals(obj, world=False)

    @staticmethod
    def _to_mirror(objects, children) -> tuple:
        """``(nodes, tops)`` of a mirror of *objects*: those and, with *children*, all under them, and for each
        the highest of them that it is, or is under, whose plane it takes."""
        nodes = [obj for obj in CoreUtils.get_objects(objects) if hasattr(obj, "matrix_world")]
        if children:
            nodes += [child for obj in nodes for child in obj.children_recursive]
        nodes = list(dict.fromkeys(nodes))
        known, tops = set(nodes), {}
        for obj in nodes:
            top = over = obj
            while over is not None:
                top, over = (over if over in known else top), over.parent
            tops[obj] = top
        return nodes, tops

    @staticmethod
    def _mirror_planes(tops, axis, pivot, axis_frame=None) -> dict:
        """``{top: (point, normal)}``: the plane of each of :meth:`_to_mirror`'s *tops*, a box pivot's being of
        all that is mirrored with it."""
        planes = {}
        for top in dict.fromkeys(tops.values()):
            drawn = [obj for obj, over in tops.items() if over == top and obj.type != "EMPTY"]
            planes[top] = _EditUtilsInternal._plane_frame(top, axis, pivot, axis_frame, box_of=drawn)
        return planes

    @staticmethod
    def _duplicate_reflect(bm, refl, across, weld=None, threshold=1e-3):
        """Duplicate all geometry in ``bm`` and reflect the copy (:meth:`_reflect`) by the local matrix
        ``refl``, across the plane of world normal ``across``. ``weld=(point, normal)`` (local) merges verts within
        ``threshold`` of that plane — the mirror seam, which stands on the plane in every shape key."""
        import bmesh

        dup = bmesh.ops.duplicate(bm, geom=bm.verts[:] + bm.edges[:] + bm.faces[:])[
            "geom"
        ]
        verts = [g for g in dup if isinstance(g, bmesh.types.BMVert)]
        faces = [g for g in dup if isinstance(g, bmesh.types.BMFace)]
        _EditUtilsInternal._reflect(bm, verts, faces, refl, across)
        if weld is not None:
            p, n = weld
            near = [v for v in bm.verts if abs((v.co - p).dot(n)) <= threshold]
            doubles = bmesh.ops.find_doubles(bm, verts=near, dist=threshold)["targetmap"]
            for shape in bm.verts.layers.shape.values()[1:]:  # the first is the mesh itself
                for v, kept in doubles.items():  # between a point and its reflection: on the plane
                    kept[shape] = (v[shape] + kept[shape]) / 2
            bmesh.ops.weld_verts(bm, targetmap=doubles)

    @staticmethod
    def _link_like(new, src):
        """Link ``new`` into the same collection(s) as ``src`` (scene root as fallback)."""
        import bpy

        colls = src.users_collection or (bpy.context.scene.collection,)
        for c in colls:
            c.objects.link(new)

    @staticmethod
    def _copy_object(src, instance=True):
        """A linked duplicate (``instance=True`` — shared data) or a full copy of ``src``, where it
        stands, linked into the same collections. As Maya's duplicate it has no animation and no
        constraint of its source's, which would put it back on the source; nor do the shape keys of a
        full copy."""
        new = src.copy()
        if not instance and src.data is not None:
            new.data = src.data.copy()
            keys = getattr(new.data, "shape_keys", None)
            if keys:
                keys.animation_data_clear()
        _EditUtilsInternal._link_like(new, src)
        if new.animation_data or new.constraints:
            new.animation_data_clear()
            new.constraints.clear()
            new.matrix_world = src.matrix_world
        return new

    @staticmethod
    def _group_under_empty(copies, name, center=False):
        """Parent ``copies`` under a fresh Empty named ``name`` without moving them. By default the
        Empty sits at the world origin (Maya's group transform); ``center=True`` puts it at the
        selection's average origin (Maya's "group + center pivot"). Returns the Empty."""
        import bpy

        empty = bpy.data.objects.new(name, None)
        _EditUtilsInternal._link_like(empty, copies[0])
        if center:
            import mathutils

            loc = sum(
                (c.matrix_world.translation for c in copies), mathutils.Vector()
            ) / len(copies)
            empty.location = loc
            inv = mathutils.Matrix.Translation(-loc)  # keep children in world space
            for c in copies:
                c.parent = empty
                c.matrix_parent_inverse = inv
        else:
            for c in copies:
                c.parent = empty  # empty at identity → no matrix_parent_inverse needed
        return empty

    @staticmethod
    def _group_parts_by_material(parts_by_source):
        """Parent each source's separated parts under one Empty per material --
        mirror of mayatk's ``_group_results_by_material``: groups named
        ``{source}_{suffix}_grp``, parts ``{source}_{suffix}`` (one) or
        ``{source}_{suffix}_{inner}`` (several); suffixes A, B, ... (numeric
        past 26). Returns the Empties."""
        groups = []
        for source, parts in parts_by_source:
            buckets = {}
            for part in parts:
                buckets.setdefault(_EditUtilsInternal._material_key(part), []).append(
                    part
                )
            suffixes = ptk.StrUtils.sequential_suffixes(len(buckets))
            for suffix, members in zip(suffixes, buckets.values()):
                inner = (
                    [""]
                    if len(members) == 1
                    else [
                        f"_{s}"
                        for s in ptk.StrUtils.sequential_suffixes(
                            len(members), lowercase=True
                        )
                    ]
                )
                for member, tail in zip(members, inner):
                    member.name = f"{source}_{suffix}{tail}"
                groups.append(
                    _EditUtilsInternal._group_under_empty(
                        members, f"{source}_{suffix}_grp", center=True
                    )
                )
        return groups

    @staticmethod
    def _join_copies(copies, name):
        """Join ``copies`` into a single mesh named ``name`` (object-level op, headless-safe).

        Hidden ones are joined with the rest (``CoreUtils._operating_on``); one that cannot be
        selected is left as it is. Only the objects actually about to be joined are made
        single-user and have their children reparented onto the surviving object, in place, keyed
        ones too — ``bpy.ops.object.join`` deletes the non-active sources and would otherwise
        orphan their children at their bare ``matrix_basis`` placement.
        """
        with CoreUtils._operating_on(copies, "combine_objects", data=False) as selected:
            if len(selected) < 2 or copies[0] not in selected:
                return copies[0]
            return _EditUtilsInternal._join_selected(selected, name)

    @staticmethod
    def _join_selected(selected, name):
        """Worker for :meth:`_join_copies`: join what is selected into the first, the active one."""
        import bpy
        from blendertk.edit_utils._joined_modifiers import JoinedModifiers

        kept = selected[0]
        for c in selected:  # join chokes on multi-user or a library's data — make each single-user first
            if c.data is not None and (c.data.users > 1 or not c.data.is_editable):
                c.data = c.data.copy()
        # join merges UV maps BY NAME: a source whose UVs live in "UVChannel_1" lands
        # in a separate map and reads as unmapped in the result's primary one (verified
        # live, Blender 5.1). Align every map by index to the surviving object's names
        # (mirror of mayatk's ``_align_uv_sets``); a map already named like any of
        # them, or whose target name already exists on that mesh, is left for the
        # by-name merge.
        ref = [uv.name for uv in kept.data.uv_layers]
        for c in selected[1:]:
            layers = c.data.uv_layers
            for layer, target in zip(list(layers), ref):
                if layer.name not in ref and target not in layers:
                    layer.name = target
        layer = CoreUtils.active_view_layer()
        layer.update()
        for c in selected[1:]:
            for child in list(c.children):
                if child.parent_type == "OBJECT":
                    over = c.matrix_world @ child.matrix_parent_inverse
                else:  # a vertex of what goes: the child hangs from the whole
                    over = child.matrix_world @ child.matrix_basis.inverted_safe()
                child.parent, child.parent_type = kept, "OBJECT"
                child.matrix_parent_inverse = kept.matrix_world.inverted_safe() @ over
        layer.update()
        modifiers = JoinedModifiers(selected)
        for c in selected:
            _EditUtilsInternal._hold_normals(c)
            if (kept.matrix_world.inverted_safe() @ c.matrix_world).determinant() < 0:
                c.data.flip_normals()  # the join moves the points alone: mirrored, they would face in
        bpy.ops.object.join()
        _EditUtilsInternal._put_normals(kept)
        said = modifiers.said(kept)
        kept.name = name
        if said:
            logger.warning(f"combine_objects: {name} has its own modifiers alone: {said}.")
        return kept

    @staticmethod
    def _count_shells(mesh):
        """Number of connected vertex components (shells) in the mesh data ``mesh`` — Maya's
        polyEvaluate ``shell``."""
        import numpy as np

        ends = np.empty(len(mesh.edges) * 2, dtype=np.int32)
        mesh.edges.foreach_get("vertices", ends)
        return len(set(ptk.MathUtils.connected_components(len(mesh.vertices), ends.reshape(-1, 2))))

    @staticmethod
    def _mesh_metrics(obj, flags):
        """The requested similarity metrics for ``obj`` in ``_SIMILAR_FLAG_ORDER`` order (mirror of
        mayatk's polyEvaluate flags) so two objects compare element-for-element."""
        import bmesh

        me = obj.data
        m = {}
        if "vertex" in flags:
            m["vertex"] = len(me.vertices)
        if "edge" in flags:
            m["edge"] = len(me.edges)
        if "face" in flags:
            m["face"] = len(me.polygons)
        if (
            "triangle" in flags
        ):  # fan-triangulation count (n-2 per face), no recompute needed
            m["triangle"] = CoreUtils._mesh_face_counts(me)[0]
        if "uvcoord" in flags:
            uv = me.uv_layers.active
            m["uvcoord"] = len(uv.data) if uv else 0
        if "area" in flags:
            m["area"] = round(sum(p.area for p in me.polygons), 6)
        if "bounding_box" in flags:
            m["bounding_box"] = [round(d, 6) for d in obj.dimensions]
        if "shell" in flags:
            m["shell"] = _EditUtilsInternal._count_shells(me)
        if "world_area" in flags:
            bm = bmesh.new()
            bm.from_mesh(me)
            bm.transform(obj.matrix_world)
            m["world_area"] = round(sum(f.calc_area() for f in bm.faces), 6)
            bm.free()
        return [m[k] for k in _SIMILAR_FLAG_ORDER if k in m]

    @staticmethod
    def _materials_of(obj):
        """The object's assigned material names (empty slots dropped)."""
        return [s.material.name for s in obj.material_slots if s.material]

    @staticmethod
    def _material_key(obj):
        """Hashable grouping key for an object's material assignment — mirror of mayatk's
        ``group_objects_by_material``: no material -> ``"None"``; one -> its name; many -> the
        sorted tuple of names."""
        mats = _EditUtilsInternal._materials_of(obj)
        if not mats:
            return "None"
        if len(mats) == 1:
            return mats[0]
        return tuple(sorted(set(mats)))

    @staticmethod
    def _world_bbox_center(obj):
        """World-space axis-aligned bounding-box center of ``obj`` (Maya's ``xform -ws -bb`` midpoint),
        used to cluster objects by proximity. Delegates to the canonical ``xform_utils.get_world_bbox``."""
        from blendertk.xform_utils._xform_utils import XformUtils

        mn, mx = XformUtils.get_world_bbox(obj)
        return tuple((mn + mx) / 2.0)

    @staticmethod
    def _resample_polyline(points, n):
        """Resample an ordered list of points to exactly ``n`` points, evenly by arc length."""
        if len(points) == n:
            return [p.copy() for p in points]
        seglen = [0.0]
        for a, b in zip(points, points[1:]):
            seglen.append(seglen[-1] + (b - a).length)
        total = seglen[-1]
        if total == 0 or n < 2:
            return [points[0].copy() for _ in range(n)]
        out = []
        for i in range(n):
            target = total * i / (n - 1)
            j = 0
            while j < len(seglen) - 2 and seglen[j + 1] < target:
                j += 1
            seg = seglen[j + 1] - seglen[j]
            t = 0.0 if seg == 0 else (target - seglen[j]) / seg
            out.append(points[j].lerp(points[j + 1], t))
        return out


class EditUtils(_EditUtilsInternal):
    """Namespace mirror of mayatk's ``EditUtils`` (helpers also exposed module-level)."""

    @staticmethod
    def get_symmetry():
        """The active mesh's symmetry (its mirror flags): what tentacle's symmetry
        panel mirrors. Mirror of mayatk's ``EditUtils.get_symmetry`` (Maya's
        scene-wide ``symmetricModelling`` there).

        Returns:
            dict: ``enabled`` (any axis mirrored); ``axes`` (the mirrored axes,
                several possible); ``space`` (``"object"``, or ``"topo"`` when
                mirrored vertices are matched by topology; ``None`` with no
                active mesh); ``by_axis`` (always True: Blender's topology
                matching still mirrors across the axes).
        """
        active = CoreUtils.active_object()
        mesh = active.data if active is not None and active.type == "MESH" else None
        if mesh is None:
            return {"enabled": False, "axes": [], "space": None, "by_axis": True}
        axes = [a for a in "xyz" if getattr(mesh, f"use_mirror_{a}")]
        return {
            "enabled": bool(axes),
            "axes": axes,
            "space": "topo" if mesh.use_mirror_topology else "object",
            "by_axis": True,
        }

    @staticmethod
    @CoreUtils.undoable
    def set_symmetry(axis=None, state=True, space=None):
        """Set the selected meshes' symmetry: an axis on or off, and/or matching
        mirrored vertices by topology. Mirror of mayatk's
        ``EditUtils.set_symmetry`` (Maya's modeling symmetry is one scene-wide
        setting; Blender's is per mesh, several axes at once).

        Parameters:
            axis (str, optional): ``"x"``, ``"y"`` or ``"z"``.
            state (bool): On or off, for *axis*.
            space (str, optional): ``"object"`` (match by position) or ``"topo"``
                (by topology). Blender mirrors in object space only.

        Returns:
            dict: The resulting :meth:`get_symmetry` (the active mesh's).

        Raises:
            ValueError: No mesh selected, or a *space* Blender has no analog of.
        """
        if space not in (None, "object", "topo"):
            raise ValueError(
                "Blender mirrors in object space, by position or by topology; "
                f"not {space!r}."
            )
        meshes = [o for o in CoreUtils.selected_objects() if o.type == "MESH"]
        if not meshes:
            raise ValueError("Select a mesh: Blender sets symmetry per mesh.")
        for obj in meshes:
            if space is not None:
                obj.data.use_mirror_topology = space == "topo"
            if axis is not None:
                setattr(obj.data, f"use_mirror_{axis.lower()}", bool(state))
        CoreUtils.tag_redraw("VIEW_3D")  # a write from the Qt pump repaints nothing
        return EditUtils.get_symmetry()

    @staticmethod
    def hook_bind_inverse(target, obj):
        """The ``matrix_inverse`` a Hook modifier needs so its geometry does **not jump** at bind time.

        A Blender Hook deforms a vertex as ``obj⁻¹ · target · matrix_inverse · obj · v``; for that to be
        the identity at bind (no displacement until the target actually moves), ``matrix_inverse`` must be
        ``target.matrix_world⁻¹ · obj.matrix_world``. Shared by every hook-binder in this package
        (``DynamicPipe`` curve-CP hooks, ``CurtainRig`` mesh-vertex hooks) so the bind stays correct
        regardless of where each object sits — read both ``matrix_world``\\ s *after* a
        ``view_layer.update()`` (they are lazy).

        Args:
            target (bpy.types.Object): The hook's control object (``modifier.object``).
            obj (bpy.types.Object): The object carrying the Hook modifier (curve or mesh).

        Returns:
            mathutils.Matrix: The value to assign to ``modifier.matrix_inverse``.
        """
        return target.matrix_world.inverted() @ obj.matrix_world

    @staticmethod
    def hook_curve_point(curve, point_index, target, name=None, falloff_type="NONE"):
        """Hook control point *point_index* of *curve* to *target* so moving the target moves that point
        live — the curve-control-point bind shared by ``DynamicPipe`` (locator-driven pipe) and
        ``TubeRig`` (Spline-IK driver curve). Rigid by default (``falloff_type='NONE'`` → no radius
        falloff, so the hook ``center`` is irrelevant). Reads ``target``/``curve`` ``matrix_world``, so
        settle the depsgraph (``view_layer.update()``) before calling. Returns the modifier."""
        mod = curve.modifiers.new(name=name or f"Hook_{point_index}", type="HOOK")
        mod.object = target
        mod.falloff_type = falloff_type
        mod.vertex_indices_set([point_index])
        mod.matrix_inverse = EditUtils.hook_bind_inverse(target, curve)
        return mod

    #: The keywords each Decimate algorithm honors -- ``"reduce"``
    #: (:meth:`decimate`) and ``"planar"`` (:meth:`dissolve_coplanar`): what a
    #: panel offers per algorithm. Twin of mayatk's ``DECIMATE_OPTIONS``. The
    #: collapse cannot hold borders or UV borders; the planar dissolve can
    #: (``use_dissolve_boundaries``, delimit SHARP / UV).
    DECIMATE_OPTIONS = {
        "reduce": ("target", "deviation", "preserve_hard_edges", "preserve_quads", "symmetry"),
        "planar": (
            "angle_tolerance",
            "preserve_borders",
            "preserve_hard_edges",
            "preserve_uv_borders",
        ),
    }

    @staticmethod
    @CoreUtils.selected
    @CoreUtils.undoable
    @ptk.Deprecation.parameter(
        "percentage",
        new="target",
        transform=lambda removed: 100.0 - max(0.0, min(99.0, float(removed))),
        remove_in="0.34.0",
        since="2026-12-13",
        reason="A target states what is kept, as a LOD level's does: 100 less the percent removed.",
    )
    def decimate(
        objects=None,
        *,
        target: Optional[float] = 50.0,
        unit: str = "percent",
        deviation: Optional[float] = None,
        preserve_hard_edges: bool = True,
        preserve_quads: bool = True,
        symmetry: Optional[str] = None,
        apply: bool = True,
        delete_history: bool = True,
        note: Optional[Callable[[str], Any]] = None,
    ):
        """Reduce meshes to a target, held to a max deviation from their shape, via a Decimate
        (COLLAPSE) modifier — mirror of ``mtk.EditUtils.decimate``.

        Stated as every reduction here is (``ptk.MeshReduction``): how light (``target``: in
        ``unit``, a percent of each mesh's triangles kept, 100 leaving it as it is, or a triangle
        count) and how true (``deviation``: how far the reduced surface may stray from the mesh's,
        as a percent of the mesh's size, ``Components.get_surface_deviation``; ``None`` is not
        held). A mesh whose target would stray past the deviation is reduced to the lightest count
        that holds instead; with ``target`` ``None``, to the lightest within the deviation. Each
        mesh that came out other than as asked is said in one sentence (``note``; the log when
        ``None``).

        ``preserve_hard_edges`` keeps the edges marked sharp so: one of the reduced mesh that runs
        along one is marked, and no other is (Blender's reducer drops the marks of the edges it
        collapses). ``preserve_quads`` keeps quads (skips collapse-triangulate); ``symmetry`` is the object
        axis the reduction is held symmetric about (``ptk.MeshReduction.SYMMETRY_AXES``: ``"x"``
        mirrors across the plane through the object's origin that its Y and Z axes span; ``None``:
        not held; ``True``, the former switch, is ``"x"`` with a deprecation notice). ``apply``
        bakes the modifier (destructive, matching Maya's ``replaceOriginal``) and gives each corner
        the colors and custom normals of its place on the mesh as it was, which Blender's blends;
        pass ``False`` to keep it live, at the count found, the look as Blender's reducer leaves it.

        **Mode-aware** (like :meth:`crease_edges`): a mesh that is in **Edit Mode** is decimated only
        across its **selected components** — the mayatk twin's "handed faces, reduce those" — with
        Blender's own edit-mode Decimate semantics: the percent is of the SELECTED faces, unselected
        geometry (and so the region's outline) is held fixed, and an empty selection is a no-op. That
        path drives the modifier through a temporary vertex group (removed again on ``apply``; with
        ``apply=False`` the live modifier keeps a ``Decimate`` group). A triangle count and a max
        deviation are asked of whole meshes (Object Mode). A mesh that linked duplicates share is
        reduced once and they all show it; one with shape keys is left as it is, and said, as
        Blender applies no modifier to it. Returns the processed objects.

        ``objects`` None takes the selection (``[]``, nothing runs, when it is empty). One undo
        step. ``delete_history`` is Maya's (construction history): Blender keeps none, so it is
        accepted for the shared call and ignored. Raises ``ValueError`` before anything changes,
        saying what was asked wrong.
        """
        meshes = _EditUtilsInternal._meshes(objects)
        if not meshes:
            return []
        scoped = [
            o for o in meshes if o.mode == "EDIT"
        ]  # read BEFORE the worker leaves Edit Mode
        limit = ptk.MeshReduction.check_limit(deviation)
        symmetry = ptk.MeshReduction.check_symmetry(_EditUtilsInternal._former_symmetry(symmetry))
        whole = target is not None and unit == "percent" and isinstance(target, (int, float)) and target >= 100.0
        if target is None and limit is None:
            raise ValueError("State a target or a max deviation; none given.")
        if target is not None and not whole:
            ptk.MeshReduction.check_target(target, unit)
        else:
            ptk.MeshReduction.check_unit(unit)
        if scoped and (target is None or unit != "percent" or limit is not None):
            raise ValueError(
                "Selected faces are reduced by a percent of themselves: "
                "a triangle count or a max deviation is asked of a whole mesh."
            )
        if whole:  # all of it kept: nothing to remove
            return meshes
        return _EditUtilsInternal._decimate_meshes(
            meshes,
            scoped,
            target,
            unit,
            limit,
            preserve_hard_edges,
            preserve_quads,
            symmetry,
            apply,
            note or logger.warning,
        )

    @staticmethod
    @CoreUtils.undoable(name="Straighten Topology")
    def straighten_topology(
        objects=None, turn: str = "auto", circularize: float = 0.0, spacing: float = 0.0
    ):
        """Run a mesh's edge lines straight, keeping its shape, bends and outline
        (``ptk.QuadFlow``). One undo step. Mirror of mayatk's.

        A tube (a pipe, a hose, a sleeve) has each edge loop turned square to its path and
        the twist taken out, which also gives a pinched bend its width back. A panel's inside
        vertices slide along its surface until its rows and columns run straight, and so does
        any other vertex four edges meet at. Quads cut into triangles are read as quads. No
        component is made or removed: UVs, materials and sharp edges stay on theirs, and each
        shape key moves with the mesh, vertex by vertex.

        Parameters:
            objects (list, optional): Meshes; ``None``: the selection. In Edit Mode a mesh is
                worked on at its selection: selected faces (face select mode) are a region
                whose border with other faces stays; of vertices or edges, only those
                selected move. With nothing selected in any, the whole mesh; hidden faces
                are left alone.
            turn (str): Which end of a tube turns to let its twist out: ``"auto"`` (the one
                fewer loops are in line with), ``"other"``, ``"both"`` (each by half) or
                ``"neither"`` (the twist is spread along it). An end joined to other faces
                always stays.
            circularize (float): Make a true circle of each tube loop within this share of its
                radius of one (0.1: a tenth). 0: every loop keeps its shape.
            spacing (float): How far to slide a tube's loops along its path to an even spacing,
                closer together where it bends (1: all the way). 0: every loop keeps its place.

        Returns:
            (dict/list): ``{object: ptk.StraightenResult}``, in world space (one result for
                objects that share a mesh); ``[]`` with nothing to act on.

        Raises:
            ValueError: *turn* is no such choice, or no edge line runs through what is given.
        """
        import bmesh
        import bpy
        from mathutils import Vector

        meshes = _EditUtilsInternal._meshes(
            objects if objects is not None else CoreUtils.selected_objects()
        )
        by_face = bpy.context.scene.tool_settings.mesh_select_mode[2]
        shared = {}  # a mesh is worked on once, as the first of its objects stands
        for o in meshes:
            shared.setdefault(o.data, []).append(o)

        def picked(mesh):
            """What is selected of a mesh in Edit Mode, as ``ptk.QuadFlow`` takes it."""
            if by_face and any(f.select for f in mesh.faces):
                return {"region": [i for i, f in enumerate(mesh.faces) if f.select]}
            vertices = [i for i, v in enumerate(mesh.verts) if v.select]
            return {"vertices": vertices} if vertices else {}

        edited = {d: bmesh.from_edit_mesh(d) for d, own in shared.items() if own[0].mode == "EDIT"}
        scopes = {data: picked(mesh) for data, mesh in edited.items()}
        results = {}
        for data, owners in shared.items():
            o, editing, scope = owners[0], data in edited, scopes.get(data, {})
            if editing:
                if not scope and any(scopes.values()):
                    continue  # something is picked, and it is not here
                mesh = edited[data]
                mesh.verts.ensure_lookup_table()
                vertices, faces = mesh.verts, [[v.index for v in f.verts] for f in mesh.faces]
                if not scope and any(f.hide for f in mesh.faces):
                    scope = {"region": [i for i, f in enumerate(mesh.faces) if not f.hide]}
            else:
                vertices, faces = data.vertices, [list(f.vertices) for f in data.polygons]
            world = o.matrix_world
            flow = ptk.QuadFlow([tuple(world @ v.co) for v in vertices], faces, **scope)
            result = flow.straighten(turn, circularize, spacing)
            results.update(dict.fromkeys(owners, result))
            if not result.moved:
                continue
            local = world.inverted()
            keys = [] if editing or not o.data.shape_keys else o.data.shape_keys.key_blocks
            for i in result.moved:
                place = local @ Vector(result.points[i])
                shift = place - vertices[i].co
                vertices[i].co = place
                for key in keys:  # each shape is held as its own points: all move together
                    key.data[i].co += shift
            if editing:
                bmesh.update_edit_mesh(o.data)
            else:
                o.data.update()
        ptk.StraightenResult.check_read(results.values())
        return results or []

    @staticmethod
    @CoreUtils.selected
    @CoreUtils.undoable
    def dissolve_coplanar(
        objects=None,
        angle_tolerance=1.0,
        delimit=None,
        preserve_borders=True,
        apply=True,
        preserve_hard_edges=False,
        preserve_uv_borders=False,
    ):
        """Dissolve near-coplanar faces via a Decimate (PLANAR) modifier — mirror of
        ``mtk.EditUtils.dissolve_coplanar``. ``angle_tolerance`` is the max dihedral angle (degrees)
        treated as coplanar (~0 is lossless on hard-surface). ``delimit`` is the set of boundaries the
        dissolve must NOT cross (the planar Decimate ``delimit`` flags — any of ``NORMAL`` /
        ``MATERIAL`` / ``SEAM`` / ``SHARP`` / ``UV``), so hard edges / UV island borders survive.
        ``preserve_borders`` (default True) holds open mesh boundaries fixed (the Blender analog of
        Maya reduce's *Keep Border* — it drives the modifier's ``use_dissolve_boundaries`` inverse).
        ``apply`` bakes the modifier.

        **Mode-aware** (like :meth:`decimate`): a mesh in **Edit Mode** dissolves only among its
        **selected** verts/edges — a selected face region collapses within itself and keeps its outline
        (bmesh ``dissolve_limit``, always applied: the PLANAR modifier has no vertex-group input). In
        Object Mode the whole mesh. Returns the processed objects.

        ``objects`` None takes the selection (``[]``, nothing runs, when it is empty). One undo
        step. ``preserve_hard_edges`` / ``preserve_uv_borders`` are mayatk's keywords for the
        ``SHARP`` / ``UV`` delimits, added to *delimit*.
        """
        if preserve_hard_edges or preserve_uv_borders:
            delimit = set(delimit or ())
            if preserve_hard_edges:
                delimit.add("SHARP")
            if preserve_uv_borders:
                delimit.add("UV")
        meshes = _EditUtilsInternal._meshes(objects)
        scoped = [
            o for o in meshes if o.mode == "EDIT"
        ]  # read BEFORE the worker leaves Edit Mode
        return _EditUtilsInternal._dissolve_coplanar_meshes(
            meshes, scoped, angle_tolerance, delimit, preserve_borders, apply
        )

    @staticmethod
    @CoreUtils.selected
    @CoreUtils.undoable
    @CoreUtils._object_mode
    def triangulate(objects=None):
        """Triangulate all faces of the given mesh object(s) (bmesh, headless) -- mirror of
        ``mtk.EditUtils.triangulate``. None takes the selection. One undo step. Returns the
        meshes triangulated, ``[]`` (nothing runs) when there are none."""
        import bmesh

        _EditUtilsInternal._bmesh_each(
            objects, lambda bm: bmesh.ops.triangulate(bm, faces=bm.faces[:])
        )
        return _EditUtilsInternal._meshes(objects)

    @staticmethod
    @CoreUtils.selected
    @CoreUtils.undoable
    def quadrangulate(objects=None, angle=40.0):
        """Quadrangulate -- mirror of ``mtk.EditUtils.quadrangulate``: merge adjacent
        triangles into quads where the face / shape angle is within *angle* degrees
        (:meth:`tris_to_quads`). None takes the selection. One undo step. Returns the
        meshes, ``[]`` (nothing runs) when there are none."""
        EditUtils.tris_to_quads(objects, angle=angle)
        return _EditUtilsInternal._meshes(objects)

    @staticmethod
    @CoreUtils._object_mode
    def tris_to_quads(objects, angle=40.0):
        """Merge adjacent triangles back into quads where the face/shape angle is within ``angle``
        degrees (bmesh ``join_triangles``, headless). Blender-idiomatic name for "quadrangulate"."""
        import bmesh

        limit = math.radians(angle)

        def _join(bm):
            bmesh.ops.join_triangles(
                bm,
                faces=bm.faces[:],
                angle_face_threshold=limit,
                angle_shape_threshold=limit,
                cmp_seam=False,
                cmp_sharp=False,
                cmp_uvs=False,
                cmp_materials=False,
            )

        _EditUtilsInternal._bmesh_each(objects, _join)

    @staticmethod
    @CoreUtils.selected
    @CoreUtils.undoable
    @CoreUtils._object_mode
    def subdivide_mesh(objects=None, cuts=1):
        """Subdivide every edge ``cuts`` times, grid-filling faces (bmesh, headless) — "Add Divisions"
        (mirror of ``mtk.EditUtils.subdivide_mesh``). None takes the selection. One undo step.
        Returns the meshes, ``[]`` (nothing runs) when there are none."""
        import bmesh

        def _sub(bm):
            bmesh.ops.subdivide_edges(
                bm, edges=bm.edges[:], cuts=cuts, use_grid_fill=True
            )

        _EditUtilsInternal._bmesh_each(objects, _sub)
        return _EditUtilsInternal._meshes(objects)

    @staticmethod
    @CoreUtils.undoable
    def merge_vertices(objects=None, tolerance=0.001, selected_only=None):
        """Merge the vertices within *tolerance* (Blender's Merge by Distance).
        One undo step. Mirror of mayatk's ``EditUtils.merge_vertices``.

        Parameters:
            objects (list, optional): Meshes; ``None``: the selection.
            tolerance (float): The maximum merge distance (each mesh's local space).
            selected_only (bool, optional): Merge only the selected vertices of
                the meshes in Edit Mode (``mesh.remove_doubles``). ``None``: when
                a mesh is in Edit Mode. Otherwise every vertex of every mesh.

        Returns:
            list: The meshes merged; ``[]`` with none.
        """
        import bmesh
        import bpy

        meshes = _EditUtilsInternal._meshes(
            objects if objects is not None else CoreUtils.selected_objects()
        )
        if not meshes:
            return []
        editing = [o for o in meshes if o.mode == "EDIT"]
        if selected_only is None:
            selected_only = bool(editing)
        if selected_only:
            if not editing:
                return []
            with CoreUtils.window_context_override():
                bpy.ops.mesh.remove_doubles(threshold=tolerance)
            return editing
        for o in meshes:
            if o.mode == "EDIT":
                bm = bmesh.from_edit_mesh(o.data)
                bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=tolerance)
                bmesh.update_edit_mesh(o.data)
            else:
                _EditUtilsInternal._bmesh_edit(
                    o,
                    lambda bm: bmesh.ops.remove_doubles(
                        bm, verts=bm.verts[:], dist=tolerance
                    ),
                )
        return meshes

    #: Boolean operations (mayatk's names) -> the Boolean modifier's.
    _BOOLEAN_OPERATIONS = {
        "union": "UNION",
        "difference": "DIFFERENCE",
        "intersection": "INTERSECT",
    }

    @staticmethod
    @CoreUtils.undoable
    def boolean_objects(objects=None, operation="difference", interactive=False):
        """Boolean meshes with Boolean modifiers: the first is the base (for
        ``None``, the active mesh), the rest its operands. One undo step. Mirror
        of mayatk's ``EditUtils.boolean_objects``.

        Parameters:
            objects (list, optional): Meshes, base first. ``None``: the selection.
            operation (str): ``"union"``, ``"difference"`` or ``"intersection"``.
            interactive (bool): Keep the modifiers live (non-destructive)
                instead of applying them.

        Returns:
            list: The base; ``[]`` with fewer than two meshes.

        Raises:
            ValueError: An unknown *operation*.
        """
        kind = EditUtils._BOOLEAN_OPERATIONS.get(operation)
        if kind is None:
            raise ValueError(
                f"Unknown boolean operation {operation!r}: "
                f"use one of {sorted(EditUtils._BOOLEAN_OPERATIONS)}."
            )
        if objects is None:
            meshes = _EditUtilsInternal._meshes(CoreUtils.selected_objects())
            active = CoreUtils.active_object()
            if active in meshes:  # base first (Maya's order-matters convention)
                meshes = [active] + [o for o in meshes if o != active]
        else:
            meshes = _EditUtilsInternal._meshes(objects)
        if len(meshes) < 2:
            return []
        base = EditUtils.boolean_op(meshes, operation=kind, apply=not interactive)
        return [base] if base is not None else []

    @staticmethod
    @CoreUtils.undoable
    @CoreUtils._object_mode
    def boolean_op(objects, operation="DIFFERENCE", apply=True):
        """Boolean the first mesh by the remaining ones via Boolean modifiers (the §5 map for
        Maya's boolean macros). ``operation``: ``UNION`` / ``DIFFERENCE`` / ``INTERSECT``.
        ``apply`` bakes each modifier (destructive, matching Maya) into a mesh of the base's own.
        Returns the base object; ``None`` with fewer than two meshes, or a base that takes none
        (shape keys, a library's)."""
        objs = _EditUtilsInternal._meshes(objects)
        if len(objs) < 2:
            return None
        base, operands = objs[0], objs[1:]
        if apply and not _EditUtilsInternal._bakeable([base], "boolean_op"):
            return None
        for operand in operands:
            mod = base.modifiers.new(name="Boolean", type="BOOLEAN")
            mod.operation = operation
            mod.object = operand
            if apply:
                _EditUtilsInternal._apply_modifier(base, mod.name)
        return base

    @staticmethod
    def set_subdivision(objects, viewport_levels=None, render_levels=None, ensure=True):
        """Set Subdivision-Surface levels on the given mesh object(s), kept **live** (non-destructive
        smooth preview — the Blender analog of Maya's smooth-mesh preview / smoothLevel).

        Ensures a Subsurf modifier exists (unless ``ensure=False``) and sets the given viewport /
        render levels. An object a library holds is left out, and named. Returns the objects changed.
        """
        changed = []
        for o in CoreUtils._editable(_EditUtilsInternal._meshes(objects), "set_subdivision"):
            mod = next((m for m in o.modifiers if m.type == "SUBSURF"), None)
            if mod is None:
                if not ensure:
                    continue
                mod = o.modifiers.new(name="Subdivision", type="SUBSURF")
            if viewport_levels is not None:
                mod.levels = int(viewport_levels)
            if render_levels is not None:
                mod.render_levels = int(render_levels)
            changed.append(o)
        return changed

    @staticmethod
    @CoreUtils.selected
    @CoreUtils.undoable
    @CoreUtils._object_mode
    def apply_subdivision(objects=None):
        """Bake the live Subsurf modifier into real geometry — the destructive counterpart of
        :func:`set_subdivision` and the Blender analog of Maya's *smooth preview → polygons*
        (``performSmoothMeshPreviewToPolygon``; mirror of ``mtk.EditUtils.apply_subdivision``).
        None takes the selection. One undo step. Returns the objects whose modifier was applied.
        """
        applied = []
        for o in _EditUtilsInternal._bakeable(_EditUtilsInternal._meshes(objects), "apply_subdivision"):
            # show_viewport gate: a disabled Subsurf isn't a visible preview — and modifier_apply
            # raises on disabled modifiers, which would abort the batch mid-way.
            mod = next(
                (m for m in o.modifiers if m.type == "SUBSURF" and m.show_viewport),
                None,
            )
            if mod is not None:
                _EditUtilsInternal._apply_modifier(o, mod.name)
                applied.append(o)
        return applied

    @staticmethod
    @CoreUtils._object_mode
    def set_shading(objects, smooth=True, selected_only=False):
        """Set smooth (averaged vertex normals) or flat (face normals) shading — the Blender
        analog of Maya soften/harden-all and set-normals-to-face (bmesh, headless).

        ``selected_only`` mirrors Maya's component scope (soften/harden acts on the *selected*
        components). Face selections take precedence: the selected faces get their shading set,
        plus the edges fully *contained* in the selection (both link faces selected — Maya's
        polySoftEdge-on-faces contained-edge semantics; boundary edges to unselected neighbors are
        left alone). Face precedence matters because ``bmesh.from_mesh`` flushes a face selection
        down to its boundary edges, so a pure edge read would spill onto neighboring faces. A pure
        edge selection sets the edges' smooth flag (a selected vertex stands for its edges);
        softening also smooth-shades the bordering faces, since per-edge smoothing is invisible on
        flat-shaded faces, and keeps those faces' other edges looking hard. The ``_object_mode``
        round-trip has already flushed the caller's Edit-Mode selection to the mesh data this
        reads. Falls back to whole-object when nothing is component-selected (Maya: acts on the
        whole selection).
        """

        def _f(bm):
            sel_faces = [f for f in bm.faces if f.select] if selected_only else []
            sel_edges = (
                _EditUtilsInternal._selected_edges(bm) if selected_only else set()
            )
            if sel_faces:
                selset = set(sel_faces)
                for f in sel_faces:
                    f.smooth = smooth
                for e in bm.edges:
                    lf = e.link_faces
                    if lf and all(f in selset for f in lf):
                        e.smooth = smooth
            elif sel_edges:
                if smooth:
                    faces = {f for e in sel_edges for f in e.link_faces}
                    _EditUtilsInternal._smooth_faces(faces, sel_edges)
                for e in sel_edges:
                    e.smooth = smooth
            else:
                for face in bm.faces:
                    face.smooth = smooth

        _EditUtilsInternal._bmesh_each(objects, _f)

    @staticmethod
    @CoreUtils._object_mode  # bmesh on obj.data reads/writes STALE data while the object is in Edit Mode
    def average_normals(objects, by_uv_shell=False, selected_only=False):
        """Average vertex normals by softening edges — Blender mirror of ``mtk.Components.average_normals``
        (Maya's ``polySoftEdge a=180``). Softens all faces/edges (smooth shading — normals are averaged
        across shared faces). With ``by_uv_shell`` the edges on UV-island boundaries stay sharp, so each
        UV shell is smoothed independently (smooth within islands, hard at the UV seams — the common
        game-art normal setup). ``selected_only`` restricts it to the selected edges, the others keeping
        their look. bmesh on ``obj.data`` (headless). Returns the count processed."""

        def _f(bm):
            edges = (
                _EditUtilsInternal._selected_edges(bm)
                if selected_only
                else set(bm.edges)
            )
            faces = {f for e in edges for f in e.link_faces} if selected_only else bm.faces
            _EditUtilsInternal._smooth_faces(faces, edges)
            uv = bm.loops.layers.uv.active if by_uv_shell else None
            for edge in edges:  # smooth == not sharp; UV-island boundaries stay hard
                edge.smooth = uv is None or not _EditUtilsInternal._edge_is_uv_seam(
                    edge, uv
                )

        meshes = _EditUtilsInternal._meshes(objects)
        _EditUtilsInternal._bmesh_each(meshes, _f)
        return len(meshes)

    @staticmethod
    @CoreUtils.undoable
    def select_edges_by_angle(objects=None, low_angle=0.0, high_angle=180.0):
        """Select interior edges whose dihedral (face) angle is within ``[low_angle, high_angle]``
        degrees, on the given mesh object(s) — the Blender analog of Maya's Select-Edges-By-Angle
        *range* (native ``mesh.edges_select_sharp`` takes only a single lower threshold).

        Given ``objects`` must already be in Edit Mode (the edit-mode object set is passed in
        rather than read from ``bpy.context``, which is unreliable from a deferred call); ``None``
        (mayatk's signature, one undo step) puts the active or first selected mesh there with the
        edge mask, and returns ``[]`` when there is none. Boundary edges (not exactly two faces)
        are excluded. Replaces the current edge selection; returns the number of edges selected."""
        import bmesh

        if objects is None:
            if CoreUtils.ensure_component_mode("mesh", "edge") is None:
                return []
            objects = [
                o for o in CoreUtils.selected_objects() if o.type == "MESH" and o.mode == "EDIT"
            ]
        lo, hi = math.radians(low_angle), math.radians(high_angle)
        total = 0
        for obj in _EditUtilsInternal._meshes(objects):
            if obj.mode != "EDIT":
                continue
            bm = bmesh.from_edit_mesh(obj.data)
            bm.select_mode = {"EDGE"}
            for seq in (bm.verts, bm.edges, bm.faces):
                for el in seq:
                    el.select = False
            for e in bm.edges:
                if len(e.link_faces) == 2 and lo <= e.calc_face_angle() <= hi:
                    e.select = True
                    total += 1
            bm.select_flush_mode()
            bmesh.update_edit_mesh(obj.data)
        return total

    @staticmethod
    @CoreUtils._object_mode
    def set_edge_hardness(
        objects, angle=30.0, upper_hardness=0, lower_hardness=180, selected_only=False
    ):
        """Smooth-shade, then mark interior edges hard/soft by their dihedral angle relative to
        ``angle`` — Blender split normals follow sharp edges automatically (mirror of ``mtk``
        set-normals-by-angle). Boundary edges (one face) are left untouched. bmesh, headless.

        Edges with angle ≥ ``angle`` get ``upper_hardness``; edges below get ``lower_hardness``.
        Blender edges are binary sharp/smooth, so the Maya 0..180 hardness *value* collapses to
        hard (< 90) / soft (≥ 90); ``None`` (the Maya -1 "disable") leaves that bucket as-is. The
        defaults (upper 0 = hard, lower 180 = soft) reproduce plain mark-sharp-by-angle.
        ``selected_only`` sets the selected edges alone, the others keeping their flag and look.
        """
        limit = math.radians(angle)

        def _smooth_for(
            hardness,
        ):  # -> edge.smooth value, or None to leave the edge unchanged
            if hardness is None:
                return None
            return (
                hardness >= 90.0
            )  # smooth (soft) when leaning soft, sharp (hard) when leaning hard

        upper = _smooth_for(upper_hardness)
        lower = _smooth_for(lower_hardness)

        def _f(bm):
            edges = (
                _EditUtilsInternal._selected_edges(bm) if selected_only else bm.edges
            )
            targets = {}
            for edge in edges:
                if len(edge.link_faces) != 2:
                    continue
                target = upper if edge.calc_face_angle() >= limit else lower
                if target is not None:
                    targets[edge] = target
            # A soft edge shows only between smooth faces.
            faces = (
                {f for e, soft in targets.items() if soft for f in e.link_faces}
                if selected_only
                else bm.faces
            )
            _EditUtilsInternal._smooth_faces(faces, targets)
            for edge, soft in targets.items():
                edge.smooth = soft

        _EditUtilsInternal._bmesh_each(objects, _f)

    @staticmethod
    def clear_custom_split_normals(objects, selected_only=False):
        """Clear custom split normals on the given mesh object(s) — the Blender analog of Maya's
        "unlock normals". Imported assets (FBX / Marmoset) carry custom split normals that override
        smooth/flat shading and silently block a re-smoothing pass, so this is run first by the
        set-normals-by-angle path. ``selected_only`` clears them at the vertices of the selected
        edges alone, the other edges keeping their look. Returns the number of meshes cleared.
        """
        if selected_only:
            return _EditUtilsInternal._clear_selected_split_normals(objects)
        return _EditUtilsInternal._set_custom_split_normals(objects, add=False)

    @staticmethod
    def add_custom_split_normals(objects):
        """Bake the current normals of the given mesh object(s) as custom split normals — the Blender
        analog of Maya's "lock normals" (the shading is pinned as-is, so later smooth/flat/angle
        passes no longer move it). Returns the number of meshes locked.
        """
        return _EditUtilsInternal._set_custom_split_normals(objects, add=True)

    @staticmethod
    @CoreUtils._object_mode
    def has_custom_split_normals(objects):
        """True when EVERY mesh in ``objects`` carries custom split normals (i.e. its normals are
        "locked"), mirroring the all-or-nothing state read of Maya's lock/unlock toggle — a mixed
        selection reads as unlocked, so a toggle locks it whole. False for an empty/mesh-less
        selection. Guarded into OBJECT mode so the read sees flushed mesh data, not a live bmesh.
        """
        meshes = _EditUtilsInternal._meshes(objects)
        return bool(meshes) and all(o.data.has_custom_normals for o in meshes)

    @staticmethod
    @CoreUtils._object_mode
    def flip_normals(objects, selected_only=False):
        """Reverse face winding / normals (bmesh ``reverse_faces``, headless). ``selected_only``
        restricts to the selected faces (Maya parity: Reverse acts on the face selection when one
        exists — falls back to all faces when nothing is component-selected)."""
        import bmesh

        def _f(bm):
            faces = [f for f in bm.faces if f.select] if selected_only else []
            bmesh.ops.reverse_faces(bm, faces=faces or bm.faces[:])

        _EditUtilsInternal._bmesh_each(objects, _f)

    @staticmethod
    @CoreUtils._object_mode
    def recalculate_normals(objects, inside=False):
        """Recalculate consistent face normals, outward by default / inward if ``inside`` (bmesh)."""
        import bmesh

        def _f(bm):
            bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
            if inside:
                bmesh.ops.reverse_faces(bm, faces=bm.faces[:])

        _EditUtilsInternal._bmesh_each(objects, _f)

    @staticmethod
    @CoreUtils._object_mode
    def propagate_normals(objects, reverse=False):
        """Maya ``polyNormal`` Propagate (normalMode 1) / Reverse-and-Propagate (mode 4):
        every shell containing a selected face becomes consistent with the selected face's
        original orientation (``reverse=True`` → with its *reversed* orientation). Shells with
        no selected face are untouched (Maya parity: the selection seeds the direction). Of
        several selected in one shell, the face of the lowest index seeds it."""
        import bmesh

        def _f(bm):
            for shell in _EditUtilsInternal._face_shells(bm):
                seed = next((f for f in shell if f.select), None)
                if seed is None:
                    continue
                want = seed.normal.copy()
                if reverse:
                    want.negate()
                bmesh.ops.recalc_face_normals(bm, faces=shell)
                if seed.normal.dot(want) < 0:
                    bmesh.ops.reverse_faces(bm, faces=shell)

        _EditUtilsInternal._bmesh_each(objects, _f)

    @staticmethod
    @CoreUtils._object_mode
    def conform_normals(objects):
        """Maya ``polyNormal`` Conform (normalMode 2): make every face normal in each object
        consistent, agreeing with the original majority direction — recalc consistency, then
        flip everything back if the recalc inverted more than half the faces."""
        import bmesh

        def _f(bm):
            before = {f.index: f.normal.copy() for f in bm.faces}
            bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
            flipped = sum(1 for f in bm.faces if f.normal.dot(before[f.index]) < 0)
            if flipped * 2 > len(bm.faces):
                bmesh.ops.reverse_faces(bm, faces=bm.faces[:])

        _EditUtilsInternal._bmesh_each(objects, _f)

    @staticmethod
    @CoreUtils._object_mode
    def extract_reversed_faces(objects):
        """Maya ``polyNormal`` Reverse-and-Extract (normalMode 3): duplicate the selected
        faces in place and reverse the duplicates — double-sided geometry from a one-sided
        selection. No-op for meshes with no face selection."""
        import bmesh

        def _f(bm):
            faces = [f for f in bm.faces if f.select]
            if not faces:
                return
            dup = bmesh.ops.duplicate(bm, geom=faces)
            bmesh.ops.reverse_faces(
                bm, faces=[g for g in dup["geom"] if isinstance(g, bmesh.types.BMFace)]
            )

        _EditUtilsInternal._bmesh_each(objects, _f)

    @staticmethod
    def crease_edges(objects, amount=10.0, angle=None):
        """Set Subdivision-Surface edge crease on the given mesh object(s) — mirror of Maya's
        ``crease_edges(amount, angle)``. ``amount`` is the Maya 0–10 scale (``polyCrease``), stated as
        the Blender 0–1 crease that shows as sharp (``ptk.MaSmooth.share``); ``None`` leaves it.

        When ``angle`` (degrees) is given it also softens/hardens the same edges by it — the Blender
        equivalent of Maya's ``polySoftEdge -angle``: an edge whose dihedral angle **exceeds** ``angle``
        is marked sharp (hard), otherwise smooth (soft). So ``angle=0`` hardens every edge and
        ``angle=180`` softens every edge; boundary/wire edges (no dihedral) are left untouched.

        **Mode-aware** (so it is NOT ``@_object_mode``-guarded): in EDIT mode it acts on the *selected*
        edges (the marking-menu workflow); in OBJECT mode it acts on all edges of the object.
        """
        import bmesh

        value = None if amount is None else float(ptk.MaSmooth.share(amount))
        threshold = None if angle is None else math.radians(angle)

        def _apply(bm, selected_only):
            # fetch (creating if needed) the crease layer BEFORE touching edges — adding a custom
            # data layer invalidates any pre-collected BMEdge references.
            cl = None if value is None else _EditUtilsInternal._crease_layer(bm)
            for e in bm.edges:
                if selected_only and not e.select:
                    continue
                if cl is not None:  # amount None leaves the crease
                    e[cl] = value
                if threshold is not None:
                    try:
                        e.smooth = e.calc_face_angle() <= threshold
                    except ValueError:
                        pass  # boundary / wire edge has no dihedral angle — leave it

        for o in _EditUtilsInternal._meshes(objects):
            if o.mode == "EDIT":
                bm = bmesh.from_edit_mesh(o.data)
                _apply(bm, selected_only=True)
                bmesh.update_edit_mesh(o.data)
            else:
                _EditUtilsInternal._bmesh_edit(
                    o, lambda bm: _apply(bm, selected_only=False)
                )
        return value

    #: The ``mergeMode`` values :meth:`mirror` does -- mirror of mayatk's,
    #: without 2 (extrude: bridging the seam needs edge-loop matching).
    MIRROR_MERGE_MODES = (-1, 0, 1)

    @staticmethod
    @CoreUtils.undoable
    @CoreUtils._object_mode
    def mirror(
        objects,
        axis="x",
        pivot="object",
        mergeMode=-1,
        delete_original=False,
        merge_threshold=0.001,
        center_pivot=None,
        axis_frame=None,
        children=False,
        keys=False,
    ):
        """Mirror the objects given across an axis plane — mirror of ``mtk.EditUtils.mirror``. One undo step.

        ``mergeMode``: ``-1`` makes each its mirror image as a **separate object** (``<name>_mirror``): a mesh
        with every shape of its shape keys, a curve, or an Empty. Its origin and its axes are mirrored with
        its points, so a rig's copy plays as the image of the rig. Any other object is left out, and named.
        ``0`` mirrors a mesh into itself, its seam left unwelded; ``1`` welds it (``merge_threshold``).
        Objects given with their parent keep that hierarchy, and take the plane of the highest one given.
        ``delete_original`` (mergeMode ``-1`` only): the copy takes its source's place and name, and what else
        was under the source, where it stands.
        A merge makes shared (linked) mesh data single-user first: mirroring in place would otherwise rewrite
        every linked duplicate's geometry; edit the shared datablock directly if you want that. The
        bounding-box *center* pivot (symmetrize) is not handled here — route it through
        :func:`cut_along_axis` ``(delete=True, mirror=True)`` like the Maya slot does.
        ``center_pivot``: ``True`` gives each result an origin on its own bounding-box center, ``False`` none.
        By default (``None``) a merged one alone, whose old origin is meaningless once the halves are combined.
        Not one a constraint, a changing turn or a changing size plays about: it would move.
        One with a scale of zero is left out, and named.
        ``axis_frame`` picks which axes the plane is normal to — ``None``/``"auto"``
        derives it from the pivot, ``"world"`` forces world axes, ``"object"`` /
        ``"manip"`` force the object's. Same vocabulary as ``mtk.EditUtils.mirror``.
        ``children``: mirror all that is under the objects too. ``keys`` (mergeMode ``-1`` only): give each copy
        its source's keys, mirrored; without them it stands still, and it never has the source's constraints,
        drivers or skin, whose pose its mesh holds. Exact at every frame, except across an axis that is turned against a copy under no parent:
        each key is exact there, and what is between two is eased anew.
        Returns the created objects (mergeMode ``-1``) or the modified sources.
        """
        internal = _EditUtilsInternal
        nodes, tops = internal._to_mirror(objects, children)
        planes = internal._mirror_planes(tops, axis, pivot, axis_frame)
        if mergeMode < 0:
            copies = MirroredCopies(_AXIS_INDEX[str(axis).lstrip("-").lower()], internal._flip_mesh, keys=keys)
            across = {top: internal._world_reflection(*plane) for top, plane in planes.items()}
            out = copies.make(internal._solid(nodes, "mirror"), across)
            if center_pivot:
                copies.center_pivots()
            if delete_original:
                copies.replace_sources("mirror")
            copies.say("mirror")
            return out

        out = []
        meshes = internal._meshes(nodes)
        if nodes and not meshes:
            print(f"[mirror] Skipped {', '.join(obj.name for obj in nodes[:6])}: no mesh was given to merge.")
        for obj in CoreUtils._editable(internal._solid(meshes, "mirror"), "mirror"):
            # Always fork shared data first (see docstring) — via the canonical helper,
            # which re-checks the object-user count so a pair mirrored together doesn't
            # copy the datablock twice and orphan the original.
            NodeUtils.uninstance(obj)
            if not CoreUtils._editable([obj], "mirror", data=True):
                continue
            point, normal = planes[tops[obj]]
            refl = internal._local_reflection(obj, point, normal)
            weld = internal._local_bisect_plane(obj, point, normal) if mergeMode >= 1 else None
            internal._bmesh_edit(
                obj,
                lambda bm, r=refl, n=normal, w=weld: internal._duplicate_reflect(
                    bm, r, n, weld=w, threshold=merge_threshold
                ),
                keep_normals=True,
            )
            out.append(obj)
        if center_pivot is not False and out:
            # Combined into the same object, its old origin is off to one side of the doubled result: center
            # it on the bounding box (BOUNDS = Maya's centerPivots); the shared helper also drops any stale
            # freeze-location bake the moved origin invalidates.
            from blendertk.xform_utils._xform_utils import XformUtils

            XformUtils._center_if_still(out)
        return out

    @staticmethod
    @CoreUtils.undoable
    @CoreUtils._object_mode
    def mirror_instance(objects, axis="x", pivot="object", axis_frame=None, children=False, keys=False):
        """Mirror as **linked duplicates**: each object gets a copy that shares its data, reflected across the
        mirror plane — mirror of ``mtk.EditUtils.mirror_instance``.

        The counterpart to :func:`mirror`, which builds new geometry. Here the halves stay live (edit either,
        both follow) because the reflection lives entirely in the copy's transform, as a negative scale on the
        highest one given of a hierarchy. Blender flips the winding for display, so normals still read
        outward. Tradeoff: a mirrored linked duplicate can't have its normals corrected per-copy — the mesh
        datablock is shared. Use :func:`mirror` when the halves must diverge, or when baking to an engine
        that dislikes negative scale.

        ``axis`` / ``pivot`` / ``axis_frame`` / ``children`` / ``keys`` take the same vocabulary as
        :func:`mirror` (the axis sign only picks a side for the bounding-box pivots, never the plane, so it is
        stripped). Returns the new objects.
        """
        internal = _EditUtilsInternal
        nodes, tops = internal._to_mirror(objects, children)
        planes = internal._mirror_planes(tops, axis, pivot, axis_frame)
        copies = MirroredCopies(
            _AXIS_INDEX[str(axis).lstrip("-").lower()], internal._flip_mesh, linked=True, keys=keys
        )
        out = copies.make(nodes, {top: internal._world_reflection(*plane) for top, plane in planes.items()})
        copies.say("mirror_instance")
        return out

    @staticmethod
    @CoreUtils.undoable
    @CoreUtils._object_mode
    def cut_along_axis(
        objects,
        axis="x",
        pivot="center",
        amount=1,
        offset=0.0,
        spacing=0.0,
        distribution="linear",
        weight_bias=0.5,
        weight_curve=2.0,
        invert=False,
        delete=False,
        mirror=False,
        merge_threshold=1e-4,
        center_pivot=True,
        axis_frame=None,
        children=False,
    ):
        """Cut mesh object(s) along an axis — mirror of ``mtk.EditUtils.cut_along_axis``. One undo step.

        ``amount`` cuts distributed across a span centered on the pivot (+ ``offset`` along the
        signed axis). ``spacing`` sets the span (``0`` = the legacy even-fill of the axis
        length, ``span/(amount+1)`` apart; ``>0`` fixes the per-cut gap for ``"linear"``);
        ``distribution`` warps where cuts land within it via the same
        :class:`pythontk.ProgressionCurves` as ``DuplicateLinear`` — ``weight_bias``
        (``"weighted"`` only) and ``weight_curve`` (non-linear modes) tune the curve.
        ``delete`` clears the **+axis** side beyond the
        deepest cut (Maya convention: ``"x"`` deletes the +X half — slots invert the UI sign).
        ``mirror`` (with ``delete``) reflects the surviving half across that cut plane and
        welds the seam — the bounding-box-center *symmetrize* used by the Mirror panel; the
        object gets a mesh of its own first, so its linked duplicates stay whole.
        ``center_pivot`` (default True): when this is a symmetrize (``mirror and delete``),
        the object becomes a combined result whose old origin is off-center, so re-center it
        on its own bounding box, unless something plays about it (as :func:`mirror`). Plain cuts (no
        ``mirror``) leave the origin alone.
        ``axis_frame`` picks which axes the cuts run along — ``None``/``"auto"`` derives it
        from the pivot, ``"world"`` forces world axes, ``"object"`` / ``"manip"`` force the
        object's. The cut, the delete and the mirror all share the one plane resolved here,
        so unlike Maya's they cannot disagree about the frame. An object with a scale of zero is
        left out, and named.
        ``children`` (with ``mirror`` and ``delete``): make all the meshes under each object symmetric with it,
        across the one plane of the whole; one that lies past it is left with no points.
        """
        import bmesh
        from mathutils import Vector

        if invert:
            axis = axis[1:] if str(axis).startswith("-") else f"-{axis}"
        sign = -1.0 if str(axis).startswith("-") else 1.0
        if amount < 1:
            return

        symmetrized = []  # combined results (mirror+delete) to re-center afterwards
        planes, whole = {}, bool(children and delete and mirror)
        if whole:
            objects, tops = _EditUtilsInternal._to_mirror(objects, True)
            of_top = _EditUtilsInternal._mirror_planes(tops, axis, pivot, axis_frame)
            planes = {obj: of_top[top] for obj, top in tops.items()}
        objects = CoreUtils._editable(_EditUtilsInternal._meshes(objects), "cut_along_axis")
        for obj in _EditUtilsInternal._solid(objects, "cut_along_axis"):
            if delete and mirror:  # before a face goes: an instance keeps both its halves
                NodeUtils.uninstance(obj)
            point, normal = planes.get(obj) or _EditUtilsInternal._plane_frame(
                obj, axis, pivot, axis_frame
            )
            corners = [obj.matrix_world @ Vector(c) for c in obj.bound_box]
            dots = [(c - point).dot(normal) for c in corners]
            span = max(dots) - min(dots)
            if span <= 0 and (not whole or abs(dots[0]) <= 1e-5):  # on the plane it is its own image
                continue
            # Span from the first to the last cut: an explicit ``spacing`` fixes it,
            # else the legacy even-fill (identical to the old span/(amount+1) stepping).
            if spacing and spacing > 0:
                cut_span = spacing * (amount - 1)
            elif amount > 1:
                cut_span = span * (amount - 1) / (amount + 1)
            else:
                cut_span = 0.0
            rel = [
                offset * sign + o
                for o in _EditUtilsInternal._cut_offsets(
                    amount, cut_span, distribution, weight_bias, weight_curve
                )
            ]

            rounding = _EditUtilsInternal._rounding(obj.data)

            def _cut(bm, obj=obj, rel=rel, point=point, normal=normal, rounding=rounding):
                deepest = max(rel) if sign > 0 else min(rel)
                for d in rel:
                    p_l, n_l = _EditUtilsInternal._local_bisect_plane(
                        obj, point + d * normal, normal * sign
                    )
                    bmesh.ops.bisect_plane(
                        bm,
                        geom=bm.verts[:] + bm.edges[:] + bm.faces[:],
                        dist=rounding,
                        plane_co=p_l,
                        plane_no=n_l,
                        clear_inner=False,
                        # clears the side plane_no points to (the signed axis), as it cuts: a second
                        # cut in the same place would leave slivers
                        clear_outer=delete and d == deepest,
                    )

                if delete and mirror:
                    seam = point + deepest * normal
                    _EditUtilsInternal._duplicate_reflect(
                        bm,
                        _EditUtilsInternal._local_reflection(obj, seam, normal),
                        normal,
                        weld=_EditUtilsInternal._local_bisect_plane(obj, seam, normal),
                        threshold=max(merge_threshold, 1e-5, 4 * rounding),
                    )

            if not CoreUtils._editable([obj], "cut_along_axis", data=True):
                continue
            _EditUtilsInternal._bmesh_edit(obj, _cut, keep_normals=True)
            if delete and mirror and obj.data.vertices:
                symmetrized.append(obj)
        # Symmetrize combines the reflected half back into the object; its old origin is now
        # off the center of the doubled result, so re-center it on the bounding box (matches
        # the merge path in `mirror`). Plain cuts don't reach here — origin left untouched.
        if center_pivot and symmetrized:
            from blendertk.xform_utils._xform_utils import XformUtils

            XformUtils._center_if_still(symmetrized)

    @staticmethod
    @CoreUtils.undoable
    def wedge(objects=None, angle=None, divisions=None):
        """Wedge the selected faces about a selected hinge edge — mirror of Maya's
        ``WedgePolygon`` (``bmesh.ops.spin``: the faces sweep ``angle`` degrees around the edge
        in ``divisions`` steps, extruding the arc).

        **Edit-mode workflow** (mode-aware, like ``crease_edges``): select the face(s) plus one
        edge of those faces (the active edge wins when several are selected). The sweep is
        oriented to rotate the faces *outward* along their average normal. Returns the number
        of meshes wedged.
        """
        import bmesh
        from mathutils import Matrix, Vector

        # mayatk's signature: None takes the selection, at Maya's Wedge
        # defaults (90 degrees in 4 steps). One undo step.
        if objects is None:
            objects = CoreUtils.selected_objects()
        angle = 90.0 if angle is None else angle
        divisions = 4 if divisions is None else divisions
        wedged = 0
        for o in _EditUtilsInternal._meshes(objects):
            if o.mode != "EDIT":
                continue
            bm = bmesh.from_edit_mesh(o.data)
            faces = [f for f in bm.faces if f.select]
            active = bm.select_history.active
            hinge = None
            # the hinge must bound a selected face (Maya: "edges from the selected faces") —
            # an active edge elsewhere on the mesh is not a valid pivot
            if isinstance(active, bmesh.types.BMEdge) and any(
                f.select for f in active.link_faces
            ):
                hinge = active
            if hinge is None:  # fall back to any selected edge bounding a selected face
                hinge = next(
                    (
                        e
                        for e in bm.edges
                        if e.select and any(f.select for f in e.link_faces)
                    ),
                    None,
                )
            if not faces or hinge is None:
                continue
            cent = (hinge.verts[0].co + hinge.verts[1].co) / 2.0
            axis = (hinge.verts[1].co - hinge.verts[0].co).normalized()
            # orient the sweep outward: a small probe rotation of the face center should move
            # WITH the average face normal, not against it
            face_center = sum((f.calc_center_median() for f in faces), Vector()) / len(
                faces
            )
            normal = sum((f.normal for f in faces), Vector())
            probe = (Matrix.Rotation(0.1, 4, axis) @ (face_center - cent)) + cent
            if (probe - face_center).dot(normal) < 0:
                axis = -axis
            bmesh.ops.spin(
                bm,
                geom=faces,
                cent=cent,
                axis=axis,
                angle=math.radians(angle),
                steps=max(int(divisions), 1),
                use_duplicate=False,
            )
            # the hinge verts sit ON the spin axis, so each step duplicates them in place,
            # leaving degenerate zero-area quads along the hinge — weld everything on the axis
            on_axis = [
                v
                for v in bm.verts
                if ((v.co - cent) - (v.co - cent).dot(axis) * axis).length <= 1e-6
            ]
            if on_axis:
                bmesh.ops.remove_doubles(bm, verts=on_axis, dist=1e-6)
            bmesh.update_edit_mesh(o.data)
            wedged += 1
        return wedged

    @staticmethod
    @CoreUtils._object_mode
    def snap_closest_verts(obj_a, obj_b, tolerance=10.0):
        """Snap each vertex of ``obj_a`` onto the closest vertex of ``obj_b`` within
        ``tolerance`` (world units) — mirror of ``mtk.EditUtils.snap_closest_verts``.
        KD-tree lookup; returns the number of vertices moved. (Maya's ``freeze_transforms``
        flag was a ``cmds`` world-query workaround and is not mirrored — the world math here
        is exact under any transform.)
        """
        from mathutils import kdtree

        verts_b = obj_b.data.vertices
        tree = kdtree.KDTree(len(verts_b))
        mb = obj_b.matrix_world
        for i, v in enumerate(verts_b):
            tree.insert(mb @ v.co, i)
        tree.balance()

        ma = obj_a.matrix_world
        ma_inv = ma.inverted()
        moved = 0
        for v in obj_a.data.vertices:
            co, _i, dist = tree.find(ma @ v.co)
            if co is not None and dist <= tolerance:
                v.co = ma_inv @ co
                moved += 1
        if moved:
            obj_a.data.update()
        return moved

    @staticmethod
    def snap_to_grid(objects=None, grid_size=1.0, axes="xyz"):
        """Snap to the nearest grid point — mirror of ``mtk.Snap.snap_to_grid``. In EDIT mode snaps the
        active mesh's **selected vertices** (world space); otherwise snaps each object's **origin**.
        ``axes`` filters which of x/y/z snap (e.g. ``"xy"``). Returns the number of items snapped.
        """
        import bpy
        from mathutils import Vector

        if grid_size <= 0:
            return 0
        mask = [a in axes.lower() for a in ("x", "y", "z")]

        def _snap(co):
            return Vector(
                [round(c / grid_size) * grid_size if m else c for c, m in zip(co, mask)]
            )

        active = CoreUtils.active_object()
        if active and active.type == "MESH" and active.mode == "EDIT":
            import bmesh

            bm = bmesh.from_edit_mesh(active.data)
            mw, inv = active.matrix_world, active.matrix_world.inverted()
            moved = 0
            for v in bm.verts:
                if v.select:
                    v.co = inv @ _snap(mw @ v.co)
                    moved += 1
            if moved:
                bmesh.update_edit_mesh(active.data)
            return moved

        objs = [
            o
            for o in (objects if objects is not None else CoreUtils.selected_objects())
            or []
            if o
        ]

        def _ancestor_depth(o):
            depth, p = 0, o.parent
            while p is not None:
                depth += 1
                p = p.parent
            return depth

        # Process ancestors before descendants: a simple parent's ``location`` snap
        # (below) re-anchors its children, so a child snapped first would be shoved
        # back off-grid with no re-snap. The per-object depsgraph flush already
        # relies on this order ("a snapped ancestor re-anchors children processed
        # later"); enforce it here so caller/selection order can't break it.
        objs.sort(key=_ancestor_depth)

        def _has_delta(o):
            # Delta transforms shift the world origin away from ``location`` even
            # without a parent; these RNA props are always current (no depsgraph).
            return (
                any(v != 0.0 for v in o.delta_location)
                or any(v != 0.0 for v in o.delta_rotation_euler)
                or tuple(o.delta_rotation_quaternion) != (1.0, 0.0, 0.0, 0.0)
                or tuple(o.delta_scale) != (1.0, 1.0, 1.0)
            )

        # ``matrix_world`` is lazily evaluated, so it can read stale (identity) right
        # after a ``location``/transform change — reading it then would snap a (0,0,0)
        # origin and zero the object. Flush the depsgraph before relying on it, but
        # only when some object needs the world-matrix path (simple unparented
        # objects use their always-current local ``location``).
        needs_matrix = {o.name for o in objs if o.parent is not None or _has_delta(o)}
        if needs_matrix:
            bpy.context.view_layer.update()
        dirty = False
        for o in objs:
            if o.name not in needs_matrix:
                # World origin == local ``location`` for an unparented, delta-free
                # object; use it directly (always current, no depsgraph dependency).
                o.location = _snap(o.location)
                dirty = True  # a snapped ancestor re-anchors children processed later
            else:
                # Snap the world origin so the object lands on the world grid
                # (matches ``mtk.Snap.snap_to_grid``, which snaps the world pivot).
                # Reassign the whole matrix — Blender back-solves ``matrix_basis``
                # through the parent (an in-place translation write may not propagate).
                #
                # Flush per object once anything was written this loop: both the
                # ``matrix_world`` read and the setter's back-solve (through the
                # parent's cached object_to_world) otherwise see a snapped
                # ancestor's PRE-snap matrix, leaving the child off-grid by
                # exactly the ancestor's snap delta.
                if dirty:
                    bpy.context.view_layer.update()
                    dirty = False
                mw = o.matrix_world.copy()
                mw.translation = _snap(mw.translation)
                o.matrix_world = mw
                dirty = True
        return len(objs)

    @staticmethod
    def snap_to_surface(
        source_meshes, target, offset=0.0, threshold=None, invert=False
    ):
        """Project the source meshes' vertices onto the closest point of ``target``'s surface —
        mirror of ``mtk.Snap.snap_to_surface`` (uses ``Object.closest_point_on_mesh`` in place of
        Maya's ``MFnMesh.getClosestPoint``). Vertices closer than ``offset`` to the surface are pushed
        out to exactly ``offset`` along the surface normal (signed: a vertex poking *through* the
        surface counts as negative distance and is pushed back out). ``threshold`` skips vertices
        farther than that from the surface (``None`` = no limit); ``invert`` flips the inside/outside
        sense (use when the target's normals point inward). Returns the number of vertices moved.
        """
        sources = [
            o
            for o in ptk.make_iterable(source_meshes)
            if getattr(o, "type", None) == "MESH"
        ]
        if getattr(target, "type", None) != "MESH" or not sources:
            return 0
        offset = offset or 0.0
        tmw = target.matrix_world
        tinv = tmw.inverted()
        tnorm = (
            tmw.to_3x3().inverted().transposed()
        )  # normal-transform matrix (handles non-uniform scale)

        total = 0
        for src in sources:
            smw = src.matrix_world
            sinv = smw.inverted()
            moved = 0
            for v in src.data.vertices:
                world = smw @ v.co
                ok, loc, nrm, _idx = target.closest_point_on_mesh(tinv @ world)
                if not ok:
                    continue
                closest = tmw @ loc
                normal = (tnorm @ nrm).normalized()
                to_vert = world - closest
                dist = to_vert.length
                if threshold is not None and dist > threshold:
                    continue
                signed = dist if to_vert.dot(normal) >= 0 else -dist
                if invert:
                    normal = -normal
                    signed = -signed
                if signed < offset:
                    v.co = sinv @ (closest + normal * offset)
                    moved += 1
            if moved:
                src.data.update()
                total += moved
        return total

    @staticmethod
    def get_similar_mesh(
        objects=None,
        *,
        tolerance=0.0,
        inc_orig=False,
        select=False,
        vertex=False,
        edge=False,
        face=False,
        triangle=False,
        shell=False,
        uvcoord=False,
        area=False,
        world_area=False,
        bounding_box=False,
    ):
        """Find scene mesh objects similar to ``objects`` by topology / area / bounding-box metrics —
        Blender mirror of mayatk's ``EditUtils.get_similar_mesh`` (Maya's polyEvaluate-based object-level
        *Select Similar*). Each enabled metric (vertex / edge / face / triangle / shell / uvcoord / area /
        world_area / bounding_box) is compared against the reference object(s) via the SHARED
        ``ptk.are_similar`` within ``tolerance``; an object matches when it is similar to ANY reference
        across ALL enabled metrics. ``objects=None`` uses the current selection. Returns the matched
        objects (plus the originals when ``inc_orig``); selects them when ``select``. Headless-testable.
        """
        import bpy

        refs = _EditUtilsInternal._meshes(
            objects if objects is not None else CoreUtils.selected_objects()
        )
        flags = {
            n
            for n, on in (
                ("vertex", vertex),
                ("edge", edge),
                ("face", face),
                ("triangle", triangle),
                ("shell", shell),
                ("uvcoord", uvcoord),
                ("area", area),
                ("world_area", world_area),
                ("bounding_box", bounding_box),
            )
            if on
        }
        if not refs or not flags:
            return []
        ref_metrics = [_EditUtilsInternal._mesh_metrics(r, flags) for r in refs]
        # Pool + selection must stay within the active view layer — select_set() raises on objects
        # that aren't in it (other scenes / excluded collections), and they're not valid matches anyway.
        # the window's view layer (windowless: the scene's default)
        with CoreUtils.window_context_override():
            view_objects = list(bpy.context.view_layer.objects)
            matched = []
            for o in (m for m in view_objects if m.type == "MESH"):
                if o in refs or o in matched:
                    continue
                om = _EditUtilsInternal._mesh_metrics(o, flags)
                if any(
                    ptk.are_similar(rm, om, tolerance=tolerance) for rm in ref_metrics
                ):
                    matched.append(o)
            result = matched + (refs if inc_orig else [])
            if select:
                for o in view_objects:
                    o.select_set(False)
                for o in result:
                    o.select_set(True)
                if result:
                    bpy.context.view_layer.objects.active = result[0]
        return result

    @staticmethod
    def ungroup_objects(objects=None):
        """Dissolve the given group Empties (or the selection's) — mirror of mayatk's
        ``EditUtils.ungroup_objects`` and the inverse of ``_group_under_empty``.

        Each Empty's children are reparented one level up (to the Empty's own parent, or to
        the world) with their **world transforms preserved**, then the emptied Empty is
        removed. Only ``EMPTY`` objects count as groups — Maya's "transform with no shape" —
        so meshes / armatures / lights in the selection are skipped rather than deleted.

        The freed children are left selected, mirroring what Maya's ``ungroup`` does: this
        drives a hotkey, and clearing the selection would strand the user mid-operation.

        Returns the freed children. Headless-testable (no ``bpy.ops``).
        """
        import bpy

        if objects is None:
            objects = CoreUtils.selected_objects()
        # Dedupe: the same group passed twice would hit ``remove()`` on an
        # already-freed datablock, raising ReferenceError and skipping every
        # later group. Maya's twin guards the same case with an objExists
        # check; bpy frees the pointer instead, so dedupe up front (Objects are
        # hashable, and dict.fromkeys keeps the caller's order).
        groups = list(dict.fromkeys(o for o in objects if o.type == "EMPTY"))
        if not groups:
            return []

        def _depth(obj):
            d, p = 0, obj.parent
            while p:
                d, p = d + 1, p.parent
            return d

        # Deepest first, so dissolving an inner group hands its children to the outer
        # one and they get freed too on the outer group's turn.
        groups.sort(key=_depth, reverse=True)

        freed = []
        for grp in groups:
            # A leaf under nested groups is handed up once per level, so dedupe.
            for child in NodeUtils.set_parent(list(grp.children), grp.parent):
                if child not in freed:
                    freed.append(child)
            bpy.data.objects.remove(grp, do_unlink=True)

        # select_set() raises on objects outside the active view layer (other scenes /
        # excluded collections) — those simply can't be selected.
        # the window's view layer (windowless: the scene's default)
        with CoreUtils.window_context_override():
            view_objects = set(bpy.context.view_layer.objects)
            selectable = [o for o in freed if o in view_objects]
            for obj in selectable:
                obj.select_set(True)
            if selectable:
                bpy.context.view_layer.objects.active = selectable[0]
        return freed

    @staticmethod
    @CoreUtils.undoable
    @CoreUtils._object_mode
    def separate_objects(
        objects=None,
        *,
        by_material=False,
        group_by_material=False,
        rename=False,
        center_pivots=True,
        uninstance=True,
        select=False,
    ):
        """Separate mesh(es) into loose parts, or one object per material (``by_material``) — Blender
        mirror of mayatk's ``EditUtils.separate_objects`` (``mesh.separate`` LOOSE/MATERIAL). Optionally
        renames the results (``<base>``, ``<base>_part01`` …) and centers their origins on geometry, unless
        a constraint, a changing turn or a changing size plays about them.
        Returns the newly-created objects (the originals are not included). Headless-testable.
        ``@_object_mode``: the ``select_all``/``mode_set`` dance below poll-fails when called from
        Edit Mode (its siblings ``combine_objects``/``boolean_op`` were guarded; this one wasn't).

        ``uninstance`` (default True, mirroring ``mtk.separate_objects``): make each mesh
        single-user first. ``mesh.separate`` edits the datablock in place, so separating a
        linked duplicate silently DELETES the separated faces from every sibling sharing the
        mesh (verified live, Blender 5.1) — same hazard as Maya's instanced separate.
        """
        import bpy

        objs = _EditUtilsInternal._meshes(
            objects if objects is not None else CoreUtils.selected_objects()
        )
        objs = _EditUtilsInternal._reshapable(objs, "separate_objects")
        if not objs:
            return []
        if uninstance:
            # Local import: NodeUtils pulls in xform_utils lazily; keep this edge lazy too.
            from blendertk.node_utils._node_utils import NodeUtils

            NodeUtils.uninstance(objs)
        sep_type = "MATERIAL" if by_material else "LOOSE"
        new_objects = []
        # (source name, its parts) for group_by_material: mayatk parents the
        # results under per-material groups, which are Empties here. ``select``
        # selects the results (the parts, or the groups) after; one undo step.
        by_source = []
        for obj in objs:
            before = set(bpy.data.objects)
            with CoreUtils._operating_on([obj], "separate_objects") as taken:
                if not taken:
                    continue
                bpy.ops.object.mode_set(mode="EDIT")
                bpy.ops.mesh.select_all(action="SELECT")
                try:
                    bpy.ops.mesh.separate(type=sep_type)
                except RuntimeError:
                    pass
                bpy.ops.object.mode_set(mode="OBJECT")
            parts = [o for o in bpy.data.objects if o not in before]
            _EditUtilsInternal._show_as(parts, obj)  # it was shown to be separated
            if parts:  # something actually separated — post-process only then (no-op shouldn't mutate)
                produced = [obj] + parts  # the source keeps one part
                if center_pivots:
                    from blendertk.xform_utils._xform_utils import XformUtils

                    # Through XformUtils, not a raw origin_set: moving the
                    # origin invalidates any stored freeze-location bake on the
                    # source (Blender's origin IS the translate reference), and
                    # only that path drops it. A stale bake would make a later
                    # Un-Freeze double-apply the translation.
                    XformUtils._center_if_still(produced, mode="median")
                if rename and not group_by_material:
                    base = obj.name.split(".")[0]
                    for i, p in enumerate(produced):
                        p.name = base if i == 0 else f"{base}_part{i:02d}"
                new_objects.extend(parts)
                by_source.append((obj.name.split(".")[0], produced))
        if group_by_material and by_source:
            new_objects = _EditUtilsInternal._group_parts_by_material(by_source)
        if select and new_objects:
            CoreUtils.select(new_objects)
        return new_objects

    @staticmethod
    @CoreUtils.undoable
    @CoreUtils._object_mode
    def combine_objects(
        objects=None,
        *,
        group_by_material=False,
        cluster_by_distance=False,
        threshold=10000.0,
        uninstance=True,
    ):
        """Combine mesh objects into one — Blender mirror of mayatk's ``EditUtils.combine_objects``
        (``object.join``). Plain: join everything into the first object's mesh. ``group_by_material``:
        join per material assignment instead (each result has one material set; objects whose material
        sets differ stay separate), and with ``cluster_by_distance`` each material group is further
        split by spatial proximity (``threshold`` world units, via the shared
        ``ptk.PointCloud.cluster_by_distance``). Returns the combined object (plain) or the list
        of combined objects (grouped). Headless-safe.

        ``uninstance`` (default True, mirroring ``mtk.combine_objects``): make each mesh
        single-user first. ``object.join`` builds the result IN the active object's datablock,
        so a linked duplicate sharing that mesh silently mutates into the combined geometry
        (verified live, Blender 5.1) — the same sibling-loss hazard as Maya's instanced combine.

        Skinned objects on one armature stay skinned. The result has the first object's modifiers alone:
        one warning names what each of the others loses, its skin on another armature or a modifier the first
        has not with the same settings, and whether one they share gives the whole another shape: a Mirror goes
        by the first object's place then, an Array by the whole mesh. What cannot be joined (a library's, an
        override, one that nothing can select) is left out, and named; with fewer than two left nothing is
        done, and ``None`` comes back.
        """
        objs = _EditUtilsInternal._meshes(
            objects if objects is not None else CoreUtils.selected_objects()
        )
        objs = _EditUtilsInternal._reshapable(objs, "combine_objects")
        with CoreUtils.preserved_selection(), CoreUtils._operating_on(objs, "combine_objects", data=False) as taken:
            objs = list(taken)
        if len(objs) < 2:
            return None
        if uninstance:
            # Local import: NodeUtils pulls in xform_utils lazily; keep this edge lazy too.
            from blendertk.node_utils._node_utils import NodeUtils

            NodeUtils.uninstance(objs)

        if not group_by_material:
            return _EditUtilsInternal._join_copies(objs, objs[0].name)

        groups = {}
        for o in objs:
            groups.setdefault(_EditUtilsInternal._material_key(o), []).append(o)

        if cluster_by_distance:
            group_lists = []
            for members in groups.values():
                if len(members) < 2:
                    group_lists.append(members)
                    continue
                centers = [_EditUtilsInternal._world_bbox_center(o) for o in members]
                for idxs in ptk.PointCloud.cluster_by_distance(centers, threshold):
                    group_lists.append([members[i] for i in idxs])
        else:
            group_lists = list(groups.values())

        return [
            _EditUtilsInternal._join_copies(members, members[0].name)
            for members in group_lists
            if len(members) >= 2
        ]

    @staticmethod
    @CoreUtils.undoable
    def detach_components(
        components=None,
        duplicate=True,
        separate=True,
        keep_faces_together=True,
        center_pivot=True,
        *,
        separate_each=None,
    ):
        """Detach the active mesh's selected faces — Blender mirror of mayatk's
        ``EditUtils.detach_components``. Edit-mode workflow (acts on the active mesh's current
        face selection):

          ``duplicate``      leave the originals in place and extract a COPY.
          ``separate``       move the extracted faces into a NEW object (off = split them off in
                             place via ``mesh.split``, staying within the same mesh; returns []).
          ``separate_each``  each extracted face comes apart on its own — a separate object with
                             ``separate`` on (edge-split the extract into face islands, then split
                             into loose parts), or a loose island within the source mesh with
                             ``separate`` off (mayatk's ``keepFacesTogether=False`` in place).
          ``center_pivot``   give each newly created object its own centered pivot (split geo /
                             multiple objects are centered separately) instead of inheriting the
                             source's off-in-the-corner origin. Only the in-place ``separate=False``
                             path (no new object) skips it, and an object something plays about.

        Returns the newly created object(s). Requires an active mesh already in EDIT mode (the op
        is selection-based — silently entering edit mode would extract the wrong thing).
        """
        import bpy

        # mayatk's signature (one undo step): *components* is the Edit-Mode
        # selection here, and ``separate_each`` the legacy spelling of
        # ``not keep_faces_together``.
        if separate_each is None:
            separate_each = not keep_faces_together
        # The window's view layer + context: the mesh.* ops poll the edit object from
        # screen context (windowless, mesh.separate refused 'Selection not supported in
        # object mode'), and select_set / the active write address the scene's default
        # layer.
        with CoreUtils.window_context_override():
            active = bpy.context.view_layer.objects.active
            if not (active and active.type == "MESH" and active.mode == "EDIT"):
                return []

            def _centered(objs):
                # Center each result's origin separately (BOUNDS = Maya's centerPivots), so the
                # detached piece(s) don't keep the source's off-in-the-corner origin. The shared
                # helper is @_object_mode-guarded (headless-safe) and restores edit mode after.
                if center_pivot and objs:
                    from blendertk.xform_utils._xform_utils import XformUtils

                    XformUtils._center_if_still(objs)
                return objs

            if duplicate:  # extract a copy: duplicate the selection in place first
                bpy.ops.mesh.duplicate()
            # detach in place — keep the geometry within the same object
            if not separate:
                # edge_split disconnects along EVERY selected edge, so the faces come apart from
                # each other as well as from the body — mayatk's keepFacesTogether=False in place.
                if separate_each:
                    bpy.ops.mesh.edge_split()
                else:
                    bpy.ops.mesh.split()
                return []

            before = set(bpy.data.objects)
            bpy.ops.mesh.separate(type="SELECTED")
            new = [o for o in bpy.data.objects if o not in before]
            if not (separate_each and new):
                return _centered(new)

            # explode each extract into one object per face: with everything selected, edge-split
            # turns every face into its own loose island, then LOOSE separate gives one object each.
            bpy.ops.object.mode_set(mode="OBJECT")
            # ONE snapshot for the whole explode: the loop only ever ADDS objects (LOOSE
            # separate leaves the source in place and nothing is removed), so the single
            # post-loop difference is exactly the union of the per-iteration differences --
            # without re-walking the whole bpy.data.objects RNA collection twice per source.
            before_explode = set(bpy.data.objects)
            for obj in new:
                bpy.ops.object.select_all(action="DESELECT")
                obj.select_set(True)
                bpy.context.view_layer.objects.active = obj
                bpy.ops.object.mode_set(mode="EDIT")
                bpy.ops.mesh.select_all(action="SELECT")
                bpy.ops.mesh.edge_split()
                try:
                    bpy.ops.mesh.separate(type="LOOSE")
                except RuntimeError:
                    pass
                bpy.ops.object.mode_set(mode="OBJECT")
            exploded = [o for o in bpy.data.objects if o not in before_explode]
            return _centered(new + exploded)

    @staticmethod
    @CoreUtils._object_mode
    def get_overlapping_faces(objects, delete=False, select=True, round_ndigits=5):
        """Find faces geometrically coincident with another face — doubled geometry on *distinct*
        vertex sets (mirror of ``mtk.get_overlapping_faces``). Faces are grouped by the multiset of
        their rounded LOCAL vertex coordinates; within each coincident group all but the first count as
        overlapping. ``delete`` removes the overlaps; otherwise (``select``) they are flagged so
        entering Edit Mode shows them. bmesh on ``obj.data`` (``@_object_mode``-guarded). Returns the
        number of overlapping faces found across ``objects``."""
        import bmesh

        total = 0
        for o in _EditUtilsInternal._meshes(objects):
            bm = bmesh.new()
            bm.from_mesh(o.data)
            groups = {}
            for face in bm.faces:
                key = tuple(
                    sorted(
                        (
                            round(v.co.x, round_ndigits),
                            round(v.co.y, round_ndigits),
                            round(v.co.z, round_ndigits),
                        )
                        for v in face.verts
                    )
                )
                groups.setdefault(key, []).append(face)
            dupes = [f for fs in groups.values() if len(fs) > 1 for f in fs[1:]]
            total += len(dupes)
            if delete:
                if dupes:
                    bmesh.ops.delete(bm, geom=dupes, context="FACES")
                    bm.to_mesh(o.data)
                    o.data.update()
            elif select:
                for comp in (bm.verts, bm.edges, bm.faces):
                    for c in comp:
                        c.select_set(False)
                for f in dupes:
                    f.select_set(True)
                bm.select_flush(True)
                bm.to_mesh(o.data)
                o.data.update()
            bm.free()
        return total

    @staticmethod
    @CoreUtils._object_mode
    def get_overlapping_duplicates(
        objects: Optional[List] = None,
        retain: Optional[List] = None,
        select: bool = False,
        delete: bool = False,
        round_ndigits: int = 5,
    ):
        """Find duplicate mesh objects overlapping in world space — mirror of
        ``mtk.get_overlapping_duplicates``. Each mesh is fingerprinted by vertex/face count, its rounded
        world-space bounding box, and a sample of world-space vertex positions; objects sharing a
        fingerprint are duplicates.

        ``objects`` is the pool to scan (``None`` = every scene mesh). ``retain`` (e.g. the current
        selection) flips the search to *"duplicates **of** the retained objects, omitting them"*: only
        groups containing a retained object are reported, and the retained ones are kept. With no
        ``retain`` the first of each group is kept and the rest reported. Returns the list of
        duplicate objects.

        Parameters:
            objects: The objects (or their names) to scan; ``None`` is every scene mesh.
            retain: Objects (or their names) whose duplicates alone are reported.
            select: Select the duplicates.
            delete: Delete the duplicates.
            round_ndigits: Decimal places positions are compared at.
        """
        import bpy
        from mathutils import Vector

        pool = (
            _EditUtilsInternal._meshes(objects)
            if objects is not None
            else [o for o in bpy.data.objects if o.type == "MESH"]
        )
        retain_set = (
            set(_EditUtilsInternal._meshes(retain)) if retain is not None else set()
        )
        pool = list(
            dict.fromkeys([*pool, *retain_set])
        )  # ensure retained are grouped, preserve order

        def _r(p):
            return (
                round(p.x, round_ndigits),
                round(p.y, round_ndigits),
                round(p.z, round_ndigits),
            )

        def _fingerprint(o):
            me = o.data
            n = len(me.vertices)
            if not n:
                return None
            mw = o.matrix_world
            # bbox from the 8 object-space corners (cheap + consistent for duplicates) rather than a
            # full world-space pass over every vertex; a sample of verts disambiguates same-bbox shapes.
            corners = [mw @ Vector(c) for c in o.bound_box]
            xs, ys, zs = (
                [p.x for p in corners],
                [p.y for p in corners],
                [p.z for p in corners],
            )
            bbox = (
                round(min(xs), round_ndigits),
                round(min(ys), round_ndigits),
                round(min(zs), round_ndigits),
                round(max(xs), round_ndigits),
                round(max(ys), round_ndigits),
                round(max(zs), round_ndigits),
            )
            step = max(1, n // 8)  # up to ~8 evenly-spaced sampled verts
            sample = tuple(_r(mw @ me.vertices[i].co) for i in range(0, n, step))
            return (n, len(me.polygons), bbox, sample)

        groups = {}
        for o in pool:
            fp = _fingerprint(o)
            if fp is not None:
                groups.setdefault(fp, []).append(o)

        duplicates = []
        for grp in groups.values():
            if len(grp) < 2:
                continue
            if retain_set:
                if not any(o in retain_set for o in grp):
                    continue  # only groups containing a retained object are of interest
                duplicates.extend(o for o in grp if o not in retain_set)
            else:
                duplicates.extend(grp[1:])  # keep the first of each group

        if select:
            CoreUtils.select(duplicates)
        if delete:
            for o in duplicates:
                bpy.data.objects.remove(o, do_unlink=True)
        return duplicates

    @staticmethod
    @CoreUtils.undoable
    def delete_selected():
        """Delete the selection: in Edit Mode, the selected components of the active
        select mode (deleting a face selection by its vertices would take every
        neighboring face too); otherwise, after leaving any other mode, the selected
        objects. Mirror of mayatk's ``EditUtils.delete_selected``.

        Raises:
            RuntimeError: Blender refused (leaving the mode, the operator's poll).
        """
        import bpy

        active = CoreUtils.active_object()
        # mesh.delete / object.delete / mode_set poll screen context, dead in the
        # Qt-pump state.
        with CoreUtils.window_context_override():
            if active is not None and active.mode == "EDIT":
                vert, edge, face = bpy.context.tool_settings.mesh_select_mode
                bpy.ops.mesh.delete(type="FACE" if face else "EDGE" if edge else "VERT")
                return
            CoreUtils.ensure_object_mode()
            if CoreUtils.selected_objects():
                bpy.ops.object.delete()

    #: The Convert menu (:meth:`get_conversion_types` / :meth:`convert_objects`):
    #: label -> the ``object.convert`` target, or None for Instance to Object --
    #: Maya's ``convertInstanceToObject``: a linked duplicate shares one data-block
    #: as a Maya instance shares one shape, so each object takes its own copy
    #: (``make_single_user``).
    _CONVERSIONS = {
        "Mesh": "MESH",
        "Curve": "CURVE",
        "Point Cloud": "POINTCLOUD",
        "Hair Curves": "CURVES",
        "Grease Pencil": "GREASEPENCIL",
        "Instance to Object": None,
    }

    @classmethod
    def get_conversion_types(cls):
        """The Convert menu: ``{label: object.convert target}`` in menu order, each
        a conversion :meth:`convert_objects` runs; Blender's own Object > Convert
        targets, listed for any source as Blender lists them (one that does not
        apply leaves the object as it is). Mirror of mayatk's
        ``EditUtils.get_conversion_types``. A copy: editing it changes nothing."""
        return dict(cls._CONVERSIONS)

    @classmethod
    @CoreUtils.undoable
    @CoreUtils.selected
    def convert_objects(cls, objects, conversion):
        """Convert *objects* (``None``: the selection) by a :meth:`get_conversion_types`
        label, in Object Mode. Mirror of mayatk's ``EditUtils.convert_objects``.

        Returns:
            list: The selection the conversion left; ``[]`` with nothing selected.

        Raises:
            ValueError: An unknown *conversion*.
            RuntimeError: Blender refused it (leaving the mode, the operator's poll).
        """
        import bpy

        if conversion not in cls._CONVERSIONS:
            raise ValueError(
                f"Unknown conversion '{conversion}': {', '.join(cls._CONVERSIONS)}."
            )
        objects = [o for o in ptk.make_iterable(objects) if o is not None]
        CoreUtils.ensure_object_mode()
        if set(objects) != set(CoreUtils.selected_objects()):
            CoreUtils.select(objects)
        target = cls._CONVERSIONS[conversion]
        # convert / make_single_user read the context selection: screen context,
        # dead in the Qt-pump state.
        with CoreUtils.window_context_override():
            if target is None:
                bpy.ops.object.make_single_user(object=True, obdata=True)
            else:
                bpy.ops.object.convert(target=target)
        return CoreUtils.selected_objects()

    @staticmethod
    def _loft_profiles(
        objects=None, *, close=False, reverse_normals=False, section_spans=1
    ):
        """Loft a mesh surface across a sequence of profile curves / mesh edge-loops — a Blender mesh
        equivalent of Maya's ``loft`` (Blender ships no native NURBS loft). Each profile's ordered
        points are resampled to a common count and consecutive profiles are bridged with quad faces.

        ``close`` bridges the last profile back to the first (periodic in the loft direction);
        ``section_spans`` inserts that many linearly-interpolated rings between consecutive profiles;
        ``reverse_normals`` flips the result's winding. Profiles come from the selected curve/mesh
        objects in selection order (evaluated to ordered polylines). Returns the new lofted object,
        or None when fewer than two usable profiles are present. Mesh-based (no NURBS surface), so the
        Maya NURBS-surface params (degree / uniform parameterization / tolerance) don't apply.
        """
        import bpy

        pool = (
            ptk.make_iterable(objects)
            if objects is not None
            else CoreUtils.selected_objects()
        )
        depsgraph = CoreUtils._evaluated_depsgraph()  # the window layer's
        profiles = []
        for o in pool:
            if o.type not in ("CURVE", "MESH"):
                continue
            ev = o.evaluated_get(depsgraph)
            me = ev.to_mesh()
            pts = [o.matrix_world @ v.co for v in me.vertices]
            ev.to_mesh_clear()
            if len(pts) >= 2:
                profiles.append(pts)
        if len(profiles) < 2:
            return None

        n = max(len(p) for p in profiles)
        rings = [_EditUtilsInternal._resample_polyline(p, n) for p in profiles]

        if (
            section_spans and section_spans > 1
        ):  # interpolate extra rings between profiles
            dense = []
            for a, b in zip(rings, rings[1:]):
                dense.append(a)
                for s in range(1, section_spans):
                    t = s / section_spans
                    dense.append([a[i].lerp(b[i], t) for i in range(n)])
            dense.append(rings[-1])
            rings = dense

        if close:
            rings.append([p.copy() for p in rings[0]])

        verts = [tuple(co) for ring in rings for co in ring]
        faces = []
        for r in range(len(rings) - 1):
            for c in range(n - 1):
                a, b = r * n + c, r * n + c + 1
                d, e = (r + 1) * n + c, (r + 1) * n + c + 1
                faces.append((a, b, e, d))
        if reverse_normals:
            faces = [tuple(reversed(f)) for f in faces]

        mesh = bpy.data.meshes.new("Loft")
        mesh.from_pydata(verts, [], faces)
        mesh.update()
        obj = bpy.data.objects.new("Loft", mesh)
        bpy.context.scene.collection.objects.link(obj)
        return obj
