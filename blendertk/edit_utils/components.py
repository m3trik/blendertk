# !/usr/bin/python
# coding=utf-8
"""Component-level mesh operations — mirror of mayatk's ``core_utils.components``.

So far the normals operations a panel shared by both hosts calls (tentacle's
``slots/normals.py``), each with mayatk's name and signature, over the
``EditUtils`` bmesh helpers, and the bake cage's measure
(:meth:`Components.get_standoff_distances`). In ``edit_utils`` rather than mayatk's
``core_utils``: the kernel may not import the helpers it composes. ``objects``
``None`` takes the selection (``CoreUtils.selected``); in Edit Mode an
operation acts on the selected components, as Maya's do.

``import bpy`` is deferred into the call bodies (no import side effects).
"""

import contextlib

from blendertk.core_utils._core_utils import CoreUtils
from blendertk.edit_utils._edit_utils import EditUtils
from blendertk.xform_utils.matrices import Matrices


class _ComponentsInternal(object):
    """Internal helpers for Components."""

    @staticmethod
    def _transfer_order(objects):
        """The transfer's meshes, the source first: *objects*, or for ``None`` the
        selection with the active mesh first (it must be selected); ``[]`` with
        nothing selected.

        Raises:
            ValueError: No selected active mesh for ``None``, or fewer than two meshes.
        """
        if objects is None:
            selection = CoreUtils.selected_objects()
            if not selection:
                return []
            active = CoreUtils.active_object()
            if active is None or active not in selection or active.type != "MESH":
                raise ValueError("Select target mesh(es) with the source mesh active.")
            objects = [active] + [o for o in selection if o != active]
        meshes = _ComponentsInternal._meshes(objects)
        if len(meshes) < 2:
            raise ValueError("Transfer needs a source mesh and one or more target meshes.")
        return meshes

    @staticmethod
    def _meshes(objects):
        return [o for o in objects or () if getattr(o, "type", None) == "MESH"]

    @staticmethod
    def _scope(objects):
        """``(meshes, selected_only)``: the meshes of *objects* that hold a component
        selection in Edit Mode, each to be set at that selection alone; with none,
        all of them whole, as Maya's operations take components or objects."""
        meshes = _ComponentsInternal._meshes(objects)
        held = [
            o
            for o in _ComponentsInternal._edit_meshes(meshes)
            if o.data.total_vert_sel
        ]
        return (held, True) if held else (meshes, False)

    @staticmethod
    def _edit_meshes(objects):
        """The meshes of *objects* in Edit Mode: what a component operation acts
        on, Blender's component selection existing only there."""
        import pythontk as ptk

        return [
            o
            for o in ptk.make_iterable(objects or ())
            if getattr(o, "type", None) == "MESH" and getattr(o, "mode", None) == "EDIT"
        ]

    @staticmethod
    @contextlib.contextmanager
    def _worked_out(objects):
        """The depsgraph with every one of *objects* worked out in it: Blender applies no constraint, no
        modifier and no shape key to what no view shows, so that is shown meanwhile."""
        depsgraph = CoreUtils._evaluated_depsgraph()  # the window layer's
        unseen = [obj for obj in objects if not obj.evaluated_get(depsgraph).is_evaluated]
        with CoreUtils.evaluable_override(unseen) if unseen else contextlib.nullcontext():
            yield CoreUtils._evaluated_depsgraph()

    @staticmethod
    def _drawn_world(obj, depsgraph):
        """Where *obj* stands. What no view shows Blender does not evaluate, so its
        ``matrix_world`` is an old one: then it is read of its authored matrices, which
        leave its constraints out."""
        evaluated = obj.evaluated_get(depsgraph)
        return evaluated.matrix_world if evaluated.is_evaluated else Matrices.authored_world(obj)

    @staticmethod
    def _drawn_mesh(obj, depsgraph):
        """``(mesh, matrix)``: the mesh of the mesh object *obj* as it is drawn, its modifiers
        applied, and its world matrix as numpy, ``(4, 4)``, a row each.

        Blender applies no modifier to an object that no view shows (hidden, or in a collection
        that is excluded): what is read is the mesh without them. So it is in Edit Mode, whose
        evaluated mesh is empty, with the edits made there."""
        import numpy as np

        if obj.data.is_editmode:
            obj.update_from_editmode()
            mesh = obj.data
        else:
            mesh = obj.evaluated_get(depsgraph).data
        return mesh, np.array(_ComponentsInternal._drawn_world(obj, depsgraph), dtype=float)

    @staticmethod
    def _read_corners(mesh, matrix=None):
        """The Mesh *mesh* (``ptk.MeshCorners``) and its corners' normals, moved by
        *matrix* (numpy, ``(4, 4)``) when one is given (``SurfaceRead.corners``)."""
        from blendertk.edit_utils._surface_read import SurfaceRead

        corners, normals = SurfaceRead.corners(mesh)
        if matrix is None:
            return corners, normals
        return corners.placed(matrix), corners.turned(normals, matrix)

    @staticmethod
    def _write_normals(mesh, corners, own, normals, shown=None):
        """Give the Mesh *mesh* custom *normals* (object space, by corner of *corners*,
        *mesh* as read); *own* are those it has, in any space. *shown*, the same faces as
        they are drawn, bent by shape keys or a skin, has the normals look so there.

        An edge where they part turns hard, one where only its *own* did turns soft,
        and the others keep their mark. A face marked flat with an edge that turns soft
        is marked smooth, its other edges hard.
        """
        import numpy as np

        from blendertk.edit_utils._surface_read import SurfaceRead

        rows = SurfaceRead.rows
        ends = [tuple(pair) for pair in np.sort(rows(mesh.edges, "vertices", 2, np.int32), axis=1).tolist()]
        parted, was_parted = corners.parted(normals), corners.parted(own)
        parted = np.array([pair in parted for pair in ends], dtype=bool)
        soft = np.array([pair in was_parted for pair in ends], dtype=bool) & ~parted
        hard = rows(mesh.edges, "use_edge_sharp", kind=bool)
        smooth = rows(mesh.polygons, "use_smooth", kind=bool)
        edges = rows(mesh.loops, "edge_index", kind=np.int32)
        faces = np.repeat(np.arange(len(smooth)), corners.counts)
        rounded = ~smooth & (np.bincount(faces, soft[edges], len(smooth)) > 0)
        hard[edges[rounded[faces]]] = True
        smooth |= rounded
        parted[edges[~smooth[faces]]] = False  # hard by the flat face beside it, with no mark
        mesh.polygons.foreach_set("use_smooth", smooth)
        mesh.edges.foreach_set("use_edge_sharp", (hard & ~soft) | parted)
        mesh.normals_split_custom_set(normals.tolist())
        if shown is not None:  # a custom normal is stored as it leans off the face's own
            for kind, name in (("polygons", "use_smooth"), ("edges", "use_edge_sharp")):
                getattr(shown, kind).foreach_set(name, rows(getattr(mesh, kind), name, kind=bool))
            shown.normals_split_custom_set(normals.tolist())
            leans = rows(shown.attributes["custom_normal"].data, "value", 2, np.int32)
            mesh.attributes["custom_normal"].data.foreach_set("value", leans.reshape(-1))
        mesh.update()

    @staticmethod
    def _hard_edges(mesh):
        """The edges of the Mesh *mesh* marked sharp: ``(k, 2)`` vertex numbers, the lower first."""
        import numpy as np

        from blendertk.edit_utils._surface_read import SurfaceRead

        marked = SurfaceRead.rows(mesh.edges, "use_edge_sharp", kind=bool)
        return np.sort(SurfaceRead.rows(mesh.edges, "vertices", 2, np.int32)[marked], axis=1).astype(np.int64)

    @staticmethod
    def _seams(mesh):
        """The edges of the Mesh *mesh* that its look is parted along: where the UVs of any layer, or
        the materials, of the faces on either side are not the same. ``(k, 2)`` vertex numbers, the lower
        first; an edge of one face is none. Twin of mayatk's."""
        import numpy as np

        from blendertk.edit_utils._surface_read import SurfaceRead

        corners = _ComponentsInternal._read_corners(mesh)[0]
        worn = SurfaceRead.rows(mesh.polygons, "material_index", kind=np.int32)
        found = corners.parted(np.repeat(worn.astype(float), corners.counts)[:, None], 0.5)
        for layer in mesh.uv_layers:
            found |= corners.parted(SurfaceRead.rows(layer.uv, "vector", 2, np.float32).astype(float), 1e-5)
        return np.array(sorted(found), dtype=np.int64).reshape(-1, 2)

    @staticmethod
    def _drawn_on(mesh, triangles):
        """What is drawn on the Mesh *mesh*, by the corners of its *triangles* as
        :meth:`Components.get_world_triangles` names them: its ``uvs`` and its ``colors``, each layer
        ``(m, 3, channels)``, as ``ptk.PartReduction`` takes them. Twin of mayatk's."""
        import numpy as np

        from blendertk.edit_utils._surface_read import SurfaceRead

        held = _ComponentsInternal._read_corners(mesh)[0]
        corners = held.triangles
        if not np.array_equal(held.vertices[corners], triangles):
            corners = corners[:, ::-1]  # drawn the other way round
        uvs = [SurfaceRead.rows(layer.uv, "vector", 2, np.float32).astype(float)[corners] for layer in mesh.uv_layers]
        return {"uvs": uvs, "colors": list(SurfaceRead._colors(mesh, held.vertices[corners], corners).values())}

    @staticmethod
    def _write_hard_edges(mesh, hard):
        """Mark the edges *hard* of the Mesh *mesh*, as :meth:`_hard_edges` reads them, sharp, and no
        other between two faces. Before its custom normals, which are stored by the edges marked."""
        import numpy as np

        from blendertk.edit_utils._surface_read import SurfaceRead

        rows, wide = SurfaceRead.rows, [len(mesh.vertices), 1]
        marked = rows(mesh.edges, "use_edge_sharp", kind=bool)
        inner = np.bincount(rows(mesh.loops, "edge_index", kind=np.int32), minlength=len(marked)) > 1
        ends = np.sort(rows(mesh.edges, "vertices", 2, np.int32), axis=1).astype(np.int64)
        due = np.where(inner, np.isin(ends @ wide, hard @ wide), marked)
        if (due != marked).any():
            mesh.edges.foreach_set("use_edge_sharp", due)
            mesh.update()

    @staticmethod
    def _shown_otherwise(obj, corners, depsgraph):
        """The mesh object *obj* as it is drawn, as a Mesh for the caller to remove, where it has the
        faces of its own mesh, *corners* as read, and stands otherwise: bent by shape keys or a skin.
        ``None`` where it does not."""
        import bpy
        import numpy as np

        shown = Components._drawn_mesh(obj, depsgraph)[0]
        drawn = Components._read_corners(shown)[0]
        if shown is obj.data or not drawn.same_faces(corners) or np.allclose(drawn.points, corners.points, atol=1e-6):
            return None
        return bpy.data.meshes.new_from_object(obj.evaluated_get(depsgraph), depsgraph=depsgraph)

    @staticmethod
    def _give_normals(meshes, space):
        """The normals of the first of *meshes*, evaluated, to the rest (:meth:`Components.transfer_normals`)."""
        import bpy
        import numpy as np

        in_world, by_place = space == "world", space in ("world", "local")
        depsgraph = CoreUtils._evaluated_depsgraph()
        drawn, matrix = Components._drawn_mesh(meshes[0], depsgraph)
        sources = [Components._read_corners(drawn, matrix if in_world else None)]
        if not by_place:  # where its modifiers make faces, its own are those to match
            sources.append(Components._read_corners(meshes[0].data))
        # Objects can share a mesh: each takes the normals once, the source's none.
        editable = CoreUtils._editable(meshes[1:], "transfer_normals", data=True)
        targets = {o.data: o for o in reversed(editable) if o.data != meshes[0].data}
        asked, copies = [], []
        try:
            for mesh, obj in targets.items():
                matrix = np.array(Components._drawn_world(obj, depsgraph), dtype=float) if in_world else None
                rest = Components._read_corners(mesh)[0]
                source, given = next((s for s in sources if s[0].same_faces(rest)), sources[0])
                shown = Components._shown_otherwise(obj, rest, depsgraph)
                if shown:
                    copies.append(shown)
                    if not by_place and source.same_faces(rest):  # those of the mesh at rest are for it at rest
                        bent = Components._read_corners(shown)[0]
                        shown = shown if source.most_like(rest, bent) == 1 else None
                corners, own = Components._read_corners(shown or mesh, matrix)
                normals = source.carry_normals(given, corners, own, by_place)
                if in_world:
                    normals = corners.turned(normals, matrix, back=True)
                asked.append((mesh, corners, own, normals, shown))
            for each in asked:
                Components._write_normals(*each)
        finally:
            for copy in copies:
                bpy.data.meshes.remove(copy)

    @staticmethod
    def _run_edit_op(objects, idname, **props):
        """Run the edit-mesh operator *idname* (``"mesh.poke"``) on the Edit-Mode
        selection. Returns the meshes of *objects* in Edit Mode; ``[]``, with
        nothing run, when none is (entering Edit Mode on the user's behalf would
        act on a selection they cannot see).

        Raises:
            RuntimeError: Blender refused (its report).
        """
        import bpy

        meshes = _ComponentsInternal._edit_meshes(objects)
        if not meshes:
            return []
        group, name = idname.split(".")
        # The window context: edit-mesh operators poll ``edit_object`` from
        # screen context, dead in the Qt-pump state.
        with CoreUtils.window_context_override():
            getattr(getattr(bpy.ops, group), name)(**props)
        return meshes

    @staticmethod
    def _require_operator(idname, label, addon):
        """Raise unless the add-on operator *idname* is registered: the add-on
        is the canonical implementation (wrap-if-present, never rebuilt)."""
        from blendertk.ui_utils._ui_utils import UiUtils

        if UiUtils.get_operator(idname) is None:
            raise RuntimeError(
                f"{label} needs the {addon} add-on: install it from "
                "Edit > Preferences > Get Extensions, then retry."
            )


class Components(_ComponentsInternal):
    """Component-level mesh operations — mirror of mayatk's ``Components``."""

    @staticmethod
    @CoreUtils.undoable
    @CoreUtils.selected
    def crease_edges(edges=None, amount=None, angle=None):
        """Crease the meshes *edges* (subdivision sharpness): in Edit Mode their
        selected edges, else every edge; optionally soften or harden them by angle.

        Mirror of mayatk's ``Components.crease_edges`` (``polyCrease`` /
        ``polySoftEdge``), over :meth:`EditUtils.crease_edges`: the Subdivision
        Surface edge crease, and the edges' smooth flag for *angle*. ``None``
        takes the selection; with nothing selected, ``[]``.

        Parameters:
            edges (list/None): Mesh objects (a Blender edge selection lives in
                Edit Mode); others are dropped.
            amount (float, optional): Maya's 0 (none) to 10 (full) scale; ``None``
                leaves the crease.
            angle (float, optional): Harden the edges sharper than it (degrees)
                and soften the rest; ``None`` leaves them.

        Returns:
            list: The meshes acted on; ``[]`` with nothing selected.
        """
        meshes = Components._meshes(edges)
        if meshes and (amount is not None or angle is not None):
            EditUtils.crease_edges(meshes, amount=amount, angle=angle)
        return meshes

    @staticmethod
    @CoreUtils.undoable
    def transfer_creased_edges(frm=None, to=None):
        """Copy the edge creases of the mesh *frm* to the meshes *to* with Blender's
        Data Transfer, each edge from the nearest source edge.

        Mirror of mayatk's ``Components.transfer_creased_edges`` (edge id to edge
        id there). ``frm`` ``None`` takes the selection: the active mesh is the
        source (it must be selected), the other selected meshes the targets --
        Blender's convention, where Maya's source is the first selected. ``to``
        is read only with an explicit ``frm``.

        Returns:
            list: The target meshes; ``[]`` with nothing selected.

        Raises:
            ValueError: No selected active mesh for ``None``, fewer than two
                meshes, or the operator's own report.
        """
        objects = None
        if frm is not None:
            targets = list(to) if isinstance(to, (list, tuple, set)) else [to]
            objects = [frm] + [o for o in targets if o is not None]
        return Components.transfer_mesh_data(
            objects, "CREASE", edge_mapping="NEAREST"
        )

    @staticmethod
    @CoreUtils.undoable
    @CoreUtils.selected
    def set_edge_hardness(
        objects,
        angle_threshold,
        upper_hardness=None,
        lower_hardness=None,
        unlock_normals=False,
    ):
        """Mark edges hard or soft by their angle against ``angle_threshold``.

        Edges at or above it take ``upper_hardness``, below it ``lower_hardness``
        (Maya's 0..180; Blender edges are binary, so under 90 is hard, ``None``
        leaves that bucket). Custom split normals are Blender's locked normals
        and block the update: ``unlock_normals`` clears them first; without it
        the meshes carrying them are left untouched and returned. In Edit Mode only
        the selected edges are set (and the normals cleared at their vertices), the
        others keeping their flag and look.

        Returns:
            list: The names of the meshes skipped for locked normals; empty when
            the operation ran (or had nothing to do).
        """
        if upper_hardness is None and lower_hardness is None:
            return []
        meshes, selected_only = Components._scope(objects)
        if unlock_normals:
            EditUtils.clear_custom_split_normals(meshes, selected_only=selected_only)
        else:
            locked = [o.name for o in meshes if EditUtils.has_custom_split_normals([o])]
            if locked:
                return locked
        EditUtils.set_edge_hardness(
            meshes,
            angle=angle_threshold,
            upper_hardness=upper_hardness,
            lower_hardness=lower_hardness,
            selected_only=selected_only,
        )
        return []

    @staticmethod
    @CoreUtils.undoable
    @CoreUtils.selected
    def average_normals(objects, by_uv_shell=False):
        """Average the normals of *objects* (soften every edge); ``by_uv_shell``
        keeps UV-island borders hard, so each shell smooths on its own. In Edit
        Mode, of the selected components."""
        meshes, selected_only = Components._scope(objects)
        EditUtils.average_normals(
            meshes, by_uv_shell=by_uv_shell, selected_only=selected_only
        )

    @staticmethod
    @CoreUtils.undoable
    @CoreUtils.selected
    def set_edge_softness(objects, soft=True):
        """Soften (``soft=True``, smooth shading) or harden the edge normals of
        *objects*; in Edit Mode, of the selected components."""
        meshes, selected_only = Components._scope(objects)
        EditUtils.set_shading(meshes, smooth=soft, selected_only=selected_only)

    @staticmethod
    @CoreUtils.undoable
    @CoreUtils.selected
    def set_to_face_normals(objects):
        """Set the vertex normals of *objects* to their faces' (flat shading); in
        Edit Mode, of the selected components."""
        meshes, selected_only = Components._scope(objects)
        EditUtils.set_shading(meshes, smooth=False, selected_only=selected_only)

    @staticmethod
    @CoreUtils.undoable
    @CoreUtils.selected
    def reverse_normals(objects, mode=0):
        """Reverse the normals of *objects* by Maya's ``polyNormal`` modes:
        0 Reverse, 1 Propagate, 2 Conform, 3 Reverse and Extract, 4 Reverse and
        Propagate. Propagate and Extract are seeded by the selected faces."""
        meshes = Components._meshes(objects)
        if mode == 1:
            EditUtils.propagate_normals(meshes)
        elif mode == 2:
            EditUtils.conform_normals(meshes)
        elif mode == 3:
            EditUtils.extract_reversed_faces(meshes)
        elif mode == 4:
            EditUtils.propagate_normals(meshes, reverse=True)
        else:
            meshes, selected_only = Components._scope(objects)
            EditUtils.flip_normals(meshes, selected_only=selected_only)

    @staticmethod
    @CoreUtils.undoable
    @CoreUtils.selected
    def toggle_normal_lock(objects):
        """Lock the normals of *objects* (bake them as custom split normals), or
        unlock them (clear those) when every mesh is locked already. A mesh a
        library holds is left as it is, and said.

        Returns:
            True when now locked, False when unlocked, None when *objects* hold
            no mesh of this file.
        """
        meshes = CoreUtils._editable(Components._meshes(objects), "toggle_normal_lock", data=True)
        if not meshes:
            return None
        if EditUtils.has_custom_split_normals(meshes):
            EditUtils.clear_custom_split_normals(meshes)
            return False
        EditUtils.add_custom_split_normals(meshes)
        return True

    @staticmethod
    @CoreUtils.undoable
    @CoreUtils._object_mode
    def transfer_normals(objects, space="world"):
        """Transfer normals from the first mesh of *objects* to the rest, as
        custom split normals.

        ``None`` takes the selection, the active mesh as the source (it must be
        selected); with nothing selected, ``[]`` (mayatk's ``CoreUtils.selected``
        contract).

        ``space`` is mayatk's. ``"world"`` and ``"local"`` go by where the meshes
        stand (in the world, or each in its own space): corner to corner where the
        same mesh stands in the same place, else each corner from the nearest
        surface that looks its way (``ptk.MeshCorners.carry``), so hard edges stay
        hard. ``"component"`` and ``"topology"`` go by number, wherever the meshes
        stand, and need the same faces. In the world a normal keeps its direction
        in the world, else its direction on the object. Not Blender's Data Transfer:
        its nearest face is a tie at every edge, so hard ones went soft (measured).

        A target bent by shape keys or a skin shows them as it stands; matched by
        number with a mesh shaped as it is at rest, at rest. Objects can share a mesh:
        it takes the normals once, as the first of them stands, and the source's own
        takes none. A mesh a library holds is left as it is, and said.

        Raises:
            ValueError: Before anything changes: an unknown ``space``, fewer than two
                meshes, no selected active mesh for ``None``, or by number without the
                same faces.
        """
        spaces = ("world", "local", "component", "topology")
        if space not in spaces:
            raise ValueError(f"space parameter must be one of: {', '.join(spaces)}")
        meshes = Components._transfer_order(objects)
        if not meshes:
            return []
        with Components._worked_out(meshes):
            Components._give_normals(meshes, space)
        return None  # mayatk's, once it ran

    @staticmethod
    def transfer_mesh_data(objects, data_type, **options):
        """Copy *data_type* from the first mesh of *objects* to the rest with Blender's
        Data Transfer (``object.data_transfer``): the primitive under the transfer
        operations (UVs, colors, weights, creases). Normals: :meth:`transfer_normals`, across no
        hard edge.

        ``None`` takes the selection, the active mesh as the source (it must be
        selected); with nothing selected, ``[]`` (mayatk's ``CoreUtils.selected``
        contract). Blender's vocabulary, so no mayatk twin: an operation a panel
        shared by both hosts calls is named for what it transfers
        (``transfer_creased_edges``). No undo step of its own: its callers are.

        Parameters:
            objects (list/None): The meshes, the source first; others are dropped.
            data_type (str): ``object.data_transfer``'s ``data_type`` (``"UV"``,
                ``"CUSTOM_NORMAL"``, ``"VGROUP_WEIGHTS"``, ``"COLOR_VERTEX"``,
                ``"CREASE"`` ...).
            **options: The operator's other properties (``vert_mapping``,
                ``edge_mapping``, ``layers_select_src`` ...); ``loop_mapping``
                defaults to ``"POLYINTERP_NEAREST"`` (nearest face, interpolated).

        Returns:
            (list): The target meshes; ``[]`` with nothing selected.

        Raises:
            ValueError: No selected active mesh for ``None``, fewer than two
                meshes, or the operator's own report.
        """
        import bpy

        meshes = Components._transfer_order(objects)
        if not meshes:
            return []
        source, targets = meshes[0], meshes[1:]
        options = {"loop_mapping": "POLYINTERP_NEAREST", **options}
        with CoreUtils.window_context_override():
            with bpy.context.temp_override(
                active_object=source,
                object=source,
                selected_objects=meshes,
                selected_editable_objects=meshes,
            ):
                try:
                    bpy.ops.object.data_transfer(data_type=data_type, **options)
                except RuntimeError as error:  # the operator's own report
                    raise ValueError(str(error)) from error
        return targets

    # ------------------------------------------------------------------ polygon operations
    # Mirrors of mayatk's (tentacle's polygons panel calls them): ``None`` takes
    # the selection, and the Edit-Mode selection of its meshes is what they act
    # on; ``[]`` comes back when no selected mesh is in Edit Mode.

    @staticmethod
    @CoreUtils.undoable
    @CoreUtils.selected
    def extrude(components=None, keep_faces_together=True, divisions=1, thickness=0.0):
        """Extrude the Edit-Mode selection (``mesh.extrude_region``, or each face
        on its own), *divisions* times, each step pushed along the normals by its
        share of *thickness* (``transform.shrink_fatten``). One undo step. Mirror
        of mayatk's ``Components.extrude`` (whose extrude manipulator Blender
        lacks: *thickness* 0 extrudes in place, divisions stacked there).

        Returns:
            list: The meshes extruded; ``[]`` with none in Edit Mode.

        Raises:
            RuntimeError: No 3D viewport for a non-zero *thickness* (checked
                before anything changes), or Blender refused.
        """
        import bpy

        meshes = Components._edit_meshes(components)
        if not meshes:
            return []
        ctx = None
        if thickness:
            ctx = CoreUtils.get_view3d_context()
            if not ctx:
                raise RuntimeError(
                    "No 3D viewport available: open a 3D view to extrude with a "
                    "thickness."
                )
            # ``get_view3d_context`` may give ``region=None``; shrink_fatten takes none.
            ctx = {k: v for k, v in ctx.items() if v is not None}
        op = (
            bpy.ops.mesh.extrude_region
            if keep_faces_together
            else bpy.ops.mesh.extrude_faces_move
        )
        steps = max(int(divisions), 1)
        for _ in range(steps):
            with CoreUtils.window_context_override():
                op()
            if ctx:  # shrink_fatten needs a VIEW_3D region
                with bpy.context.temp_override(**ctx):
                    bpy.ops.transform.shrink_fatten(value=thickness / steps)
        return meshes

    @staticmethod
    @CoreUtils.undoable
    @CoreUtils.selected
    def inset_faces(faces=None, offset=0.1, depth=0.0, individual=False):
        """Inset the selected faces (``mesh.inset``: *offset* is its thickness).
        One undo step. Mirror of mayatk's ``Components.inset_faces``.

        Returns:
            list: The meshes inset; ``[]`` with none in Edit Mode.
        """
        return Components._run_edit_op(
            faces, "mesh.inset", thickness=offset, depth=depth, use_individual=individual
        )

    @staticmethod
    @CoreUtils.undoable
    @CoreUtils.selected
    def divide_faces(faces=None, u=True, v=True, cuts=1, tris=False):
        """Divide the selected faces with ``mesh.subdivide`` (*cuts* each way),
        triangulating the result with *tris*. One undo step. Mirror of mayatk's
        ``Components.divide_faces``: *u* / *v* are its one-direction splits,
        which Blender's subdivide has no face pattern for, so they are accepted
        for the shared signature and a face always divides both ways (tentacle
        shows the U / V boxes in Maya only).

        Returns:
            list: The meshes divided; ``[]`` with none in Edit Mode.
        """
        import bpy

        meshes = Components._edit_meshes(faces)
        if not meshes:
            return []
        with CoreUtils.window_context_override():
            bpy.ops.mesh.subdivide(number_cuts=max(int(cuts), 1))
            if tris:
                bpy.ops.mesh.quads_convert_to_tris()
        return meshes

    @staticmethod
    @CoreUtils.undoable
    def circularize(components=None):
        """Reshape the selected loop into an even circle with the LoopTools
        add-on's Circle. One undo step. Mirror of mayatk's. The add-on is checked
        first, so a missing one is named even with nothing selected.

        Returns:
            list: The meshes; ``[]`` with none in Edit Mode.

        Raises:
            RuntimeError: LoopTools is not installed, or Blender refused.
        """
        Components._require_operator("mesh.looptools_circle", "Circularize", "LoopTools")
        if components is None:
            components = CoreUtils.selected_objects()
        return Components._run_edit_op(components, "mesh.looptools_circle")

    @staticmethod
    @CoreUtils.undoable
    @CoreUtils.selected
    def fill_holes(components=None):
        """Cap the holes bounded by the selected border edges (``mesh.fill_holes``,
        any number of sides). One undo step. Mirror of mayatk's.

        Returns:
            list: The meshes; ``[]`` with none in Edit Mode.
        """
        return Components._run_edit_op(components, "mesh.fill_holes", sides=0)

    @staticmethod
    @CoreUtils.undoable
    @CoreUtils.selected
    def symmetrize(components=None):
        """Mirror the selected components across the mesh's X axis
        (``mesh.symmetrize``). One undo step. Mirror of mayatk's.

        Returns:
            list: The meshes; ``[]`` with none in Edit Mode.
        """
        return Components._run_edit_op(components, "mesh.symmetrize")

    @staticmethod
    @CoreUtils.undoable
    @CoreUtils.selected
    def bridge_edges(edges=None):
        """Bridge the selected edge loops (``mesh.bridge_edge_loops``). One undo
        step. Mirror of mayatk's ``Components.bridge_edges``.

        Returns:
            list: The meshes; ``[]`` with none in Edit Mode.
        """
        return Components._run_edit_op(edges, "mesh.bridge_edge_loops")

    @staticmethod
    @CoreUtils.undoable
    def collapse_components(components=None):
        """Collapse each selected face region to a point; merge selected loose
        vertices and edges at one center (``mesh.merge``). One undo step. Mirror
        of mayatk's ``Components.collapse_components``.

        Faces count only while face select mode is on: in vertex mode a face
        whose vertices are all picked reads as selected too, and loose picks
        must merge at one center. An edge picked beside faces collapses with its
        region (``COLLAPSE`` works per connected region), so nothing is skipped.

        Returns:
            tuple: ``(meshes, [])``; ``([], [])`` with nothing selected in Edit Mode.
        """
        import bmesh
        import bpy

        meshes = Components._edit_meshes(
            components if components is not None else CoreUtils.selected_objects()
        )
        picked = [
            o for o in meshes if any(v.select for v in bmesh.from_edit_mesh(o.data).verts)
        ]
        if not picked:
            return [], []
        face_mode = bpy.context.scene.tool_settings.mesh_select_mode[2]
        faces = face_mode and any(
            any(f.select for f in bmesh.from_edit_mesh(o.data).faces) for o in picked
        )
        with CoreUtils.window_context_override():
            bpy.ops.mesh.merge(type="COLLAPSE" if faces else "CENTER")
        return picked, []

    @staticmethod
    @CoreUtils.undoable
    def connect_components(components=None):
        """Connect the selected vertices (in pick order, else across their
        faces) with new edges: ``mesh.vert_connect_path``, falling back to
        ``mesh.vert_connect``. One undo step. Mirror of mayatk's (Maya's
        interactive Connect tool there).

        Success is judged by the edge count: the path op raises "Invalid
        selection order" without a pick history, and the fallback can finish
        while connecting nothing.

        Returns:
            list: The mesh; ``[]`` with no mesh or nothing connected.
        """
        import bmesh
        import bpy

        obj = CoreUtils.ensure_component_mode("mesh")
        if obj is None:
            return []
        before = len(bmesh.from_edit_mesh(obj.data).edges)
        for op in (bpy.ops.mesh.vert_connect_path, bpy.ops.mesh.vert_connect):
            try:
                with CoreUtils.window_context_override():
                    op()
                break
            except RuntimeError:  # unordered / cross-face picks the path op rejects
                continue
        if len(bmesh.from_edit_mesh(obj.data).edges) == before:
            return []
        return [obj]

    @staticmethod
    @CoreUtils.undoable
    @CoreUtils.selected
    def poke_faces(faces=None):
        """Add a center vertex to each selected face (``mesh.poke``). One undo
        step. Mirror of mayatk's.

        Returns:
            list: The meshes; ``[]`` with none in Edit Mode.
        """
        return Components._run_edit_op(faces, "mesh.poke")

    @staticmethod
    def slide_edges(edges=None):
        """Slide the selected edge loops interactively: edge select mode, then
        Blender's modal ``transform.edge_slide`` under a 3D-viewport override.
        Mirror of mayatk's (Maya's Slide Edge tool). Not undoable here: the modal
        pushes its own undo step on confirm.

        Returns:
            bool: True: the slide is running.

        Raises:
            ValueError: No mesh is active or selected.
            RuntimeError: No 3D viewport, or Blender refused.
        """
        import bpy

        if CoreUtils.ensure_component_mode("mesh", "edge") is None:
            raise ValueError("Slide needs an active or selected mesh.")
        ctx = CoreUtils.get_view3d_context()
        if not ctx:
            raise RuntimeError("No 3D viewport available: open a 3D view to slide edges.")
        ctx = {k: v for k, v in ctx.items() if v is not None}
        with bpy.context.temp_override(**ctx):
            bpy.ops.transform.edge_slide("INVOKE_DEFAULT")
        return True

    @staticmethod
    @CoreUtils.undoable
    @CoreUtils.selected
    def offset_edge_loops(edges=None):
        """Add an edge loop on each side of the selected edges
        (``mesh.offset_edge_loops``). One undo step. Mirror of mayatk's.

        Returns:
            list: The meshes; ``[]`` with none in Edit Mode.
        """
        return Components._run_edit_op(edges, "mesh.offset_edge_loops")

    @staticmethod
    @CoreUtils.undoable
    def edit_edge_flow(edges=None):
        """Move the selected edge loops to follow the surface curvature with the
        Edit Mesh Tools (or Loop Flow) add-on's Set Flow. One undo step. Mirror
        of mayatk's. The add-on is checked first, so a missing one is named even
        with nothing selected.

        Returns:
            list: The meshes; ``[]`` with none in Edit Mode.

        Raises:
            RuntimeError: The add-on is not installed, or Blender refused.
        """
        Components._require_operator(
            "mesh.set_edge_flow", "Edit Edge Flow", "Edit Mesh Tools (or Loop Flow)"
        )
        if edges is None:
            edges = CoreUtils.selected_objects()
        return Components._run_edit_op(edges, "mesh.set_edge_flow")

    @staticmethod
    def adjusted_distance_between_vertices(
        p1=None, p2=None, adjust=0.0, as_percentage=False
    ):
        """The distance between two points, adjusted by *adjust* (an amount, or
        a percentage with *as_percentage*). Mirror of mayatk's.

        Parameters:
            p1, p2: Points ``(x, y, z)``. Both ``None``: the active mesh's two
                selected vertices in Edit Mode, in its local space (where
                Blender's merge measures).

        Returns:
            (float/None): The distance; ``None`` when called with ``None`` and
                the selection is not exactly two vertices.
        """
        import pythontk as ptk

        if p1 is None and p2 is None:
            import bmesh

            active = CoreUtils.active_object()
            if not (active and active.type == "MESH" and active.mode == "EDIT"):
                return None
            coords = [tuple(v.co) for v in bmesh.from_edit_mesh(active.data).verts if v.select]
            if len(coords) != 2:
                return None
            p1, p2 = coords
        distance = ptk.distance_between_points(p1, p2)
        return distance * (1 + adjust / 100) if as_percentage else distance + adjust

    #: Points sampled per mesh by :meth:`get_standoff_distances` — mirror of
    #: ``mtk.Components.STANDOFF_SAMPLES``. That query wants a MAXIMUM over a
    #: mesh's points, and the region standing furthest off the target is an
    #: area of the mesh rather than one stray vertex, so a strided sample lands
    #: in it; the cap keeps a production-density source from turning the query
    #: into a minutes-long closest-point loop.
    STANDOFF_SAMPLES = 300

    @staticmethod
    def _world_meshes(objects):
        """``[(object, points, triangles, faces)]`` for each mesh in *objects*
        as it is written: the depsgraph-evaluated geometry in world space
        (:meth:`_drawn_mesh`), as numpy arrays (``(n, 3)`` floats, ``(m, 3)``
        vertex indices, ``(m,)`` the polygon each triangle is of).

        Modifiers are the norm here and the FBX export bakes them, so
        ``obj.data`` would be a mesh that is not the one written (a Subsurf
        or Solidify source would come out short)."""
        import pythontk as ptk

        objects, meshes = _ComponentsInternal._meshes(ptk.make_iterable(objects)), []
        with _ComponentsInternal._worked_out(objects) as depsgraph:
            for obj in objects:
                mesh, matrix = _ComponentsInternal._drawn_mesh(obj, depsgraph)
                if len(mesh.vertices):
                    meshes.append((obj, *CoreUtils._world_triangles(mesh, matrix)))
        return meshes

    @classmethod
    def get_surface_points(cls, objects, count: int, seed: int = 0):
        """World-space points spread evenly over the surface of the meshes in
        *objects*, by area (``ptk.MathUtils.sample_triangles``) -- mirror of
        ``mtk.Components.get_surface_points``. A measure of a surface is
        taken from these: its vertices would weigh a region by how finely it
        is cut, and say nothing of the middle of a large face.

        *count* points over all the meshes together; the same meshes and
        *seed* give the same points. Returns ``(x, y, z)`` tuples: none when
        there is no mesh, no area, or a vertex that is no finite number.
        Read off the evaluated geometry (:meth:`_world_meshes`).
        """
        import pythontk as ptk

        points, triangles, _faces = cls.get_world_triangles(objects)
        if not len(points):
            return []
        spread = ptk.MathUtils.sample_triangles(points, triangles, count, seed)
        return [tuple(point) for point in spread.tolist()]

    @classmethod
    def get_world_triangles(cls, objects):
        """The meshes in *objects* as triangles in the world, joined as one:
        plain arrays for a measure numpy makes (a mesh's parts,
        ``ptk.MeshReduction.broken_parts``) -- mirror of
        ``mtk.Components.get_world_triangles``.

        Returns ``(points, triangles, faces)`` as numpy arrays: every vertex
        in world space ``(n, 3)``, each triangle's three vertices ``(m, 3)``
        (in loop-triangle order, the one :meth:`get_surface_distances` names
        a triangle by; wound to face as it is drawn, under a mirrored
        transform too) and the polygon each triangle is of ``(m,)``. A later
        mesh's vertices and polygons are numbered on from the one before.
        Empty arrays for no mesh. Read off the evaluated geometry
        (:meth:`_world_meshes`).
        """
        import numpy as np

        points, triangles, faces, vertex_offset, face_offset = [], [], [], 0, 0
        for obj, world, corners, polygons in cls._world_meshes(objects):
            points.append(world)
            triangles.append(corners.astype(np.int64) + vertex_offset)
            faces.append(polygons.astype(np.int64) + face_offset)
            vertex_offset += len(world)
            face_offset += int(polygons.max()) + 1 if len(polygons) else 0
        if not points:
            return np.zeros((0, 3)), np.zeros((0, 3), dtype=np.int64), np.zeros(0, dtype=np.int64)
        return np.concatenate(points), np.concatenate(triangles), np.concatenate(faces)

    @classmethod
    def get_shape_check(cls, objects):
        """The shape of the meshes in *objects*, read once where they stand, to hold any number of
        changed ones to (:meth:`compare_shape`, :meth:`get_surface_deviation`) -- mirror of
        ``mtk.Components.get_shape_check``. Read as they are written (:meth:`_world_meshes`).

        ``None`` where they hold no surface (no face, or all of it scaled to nothing), so one such
        mesh stops no batch.
        """
        import pythontk as ptk

        try:
            return ptk.ShapeCheck(*cls.get_world_triangles(objects))
        except ValueError:
            return None

    @classmethod
    def compare_shape(cls, objects, original, limits=None, precision=None):
        """Whether the meshes in *objects* still have the shape of those in *original*
        (``ptk.ShapeCheck``) -- mirror of ``mtk.Components.compare_shape``: how far either surface
        strays from the other and where, faces turned over or left with no width, parts lost, holes
        opened. The two need no vertex or face in common, and are compared where they stand in the
        world, as they are written (:meth:`_world_meshes`). Changes nothing.

        *original* is meshes, or their :meth:`get_shape_check`, for a caller that compares many
        with it; *limits* the most of each fault that passes (``ptk.ShapeLimits()`` where
        ``None``); *precision* how closely the stray is known, in percent of the original's size
        (``ptk.ShapeCheck.PRECISION`` where ``None``). Returns the ``ptk.ShapeReport``: ``ok``,
        ``issues`` (each a sentence), and what was read, its faces numbered as
        :meth:`get_world_triangles` numbers them. Raises ``ValueError`` where *original* holds no
        surface.
        """
        import pythontk as ptk

        check = original
        if original is not None and not isinstance(original, ptk.ShapeCheck):
            check = cls.get_shape_check(original)
        if check is None:
            raise ValueError("The original holds no surface to compare with.")
        return check.compare(
            *cls.get_world_triangles(objects), limits=limits or ptk.ShapeLimits(), precision=precision
        )

    @classmethod
    def get_surface_deviation(cls, mesh, reference, *, limit=None):
        """How far *mesh*'s surface strays from *reference*'s at the farthest, either way, as a
        percent of *reference*'s size: the "max deviation" a reduction is held to
        (``ptk.ShapeCheck.stray``), measured in the world on the meshes as written -- mirror of
        ``mtk.Components.get_surface_deviation``.

        *reference* is a mesh, or what :meth:`get_shape_check` read of it, for a caller that
        measures many against it; *limit* the percent it is held to, where whether it holds is what is asked (one
        that surely stays within it is measured no closer, which is many times as fast).
        ``math.inf`` for a *mesh* with no surface, or blown up; ``None`` when *reference* has none
        to measure against.
        """
        import pythontk as ptk

        check = reference
        if reference is not None and not isinstance(reference, ptk.ShapeCheck):
            check = cls.get_shape_check(reference)
        if check is None:
            return None
        return check.stray(*cls.get_world_triangles(mesh), limit=limit)

    @classmethod
    def get_surface_check(cls, objects):
        """What the meshes in *objects* (all beneath them included) carry besides their shape, read
        once where they stand, to hold any number of changed ones to (:meth:`compare_surface`):
        normals, hard edges, every color attribute, in linear light, and the material of each face
        -- mirror of ``mtk.Components.get_surface_check``. Several are read as one, each as it is
        drawn (:meth:`_drawn_mesh`); one that no view shows, as it would be.

        Returns the ``ptk.SurfaceCheck``; ``None`` where they hold no surface (no face, or all of
        it scaled to nothing), so one such mesh stops no batch.
        """
        import pythontk as ptk
        from blendertk.edit_utils._surface_read import SurfaceRead

        try:
            return ptk.SurfaceCheck(SurfaceRead.meshes(objects))
        except ValueError:
            return None

    @classmethod
    def compare_surface(cls, objects, original, limits=None):
        """Whether the meshes in *objects* still carry what those in *original* do besides their
        shape (``ptk.SurfaceCheck``) -- mirror of ``mtk.Components.compare_surface``: how far a
        normal leans and a color is off at each face's corner, which edges are hard no more, which
        color attributes are gone, which faces wear another material, by its name. By face and vertex
        where the two have the same, else by the place each corner stands at in the world, so after a
        reduction, a cut or a trip through a file too. Changes nothing.

        *original* is meshes, or their :meth:`get_surface_check`, for a caller that compares many
        with it, or that changes the original itself; *limits* the most of each fault that passes
        (``ptk.SurfaceLimits()`` where ``None``; ``ptk.SurfaceLimits(lines=None)`` for a trip
        through a file that writes its own hard edges). Returns the ``ptk.SurfaceReport``: ``ok``,
        ``issues`` (each a sentence), and what was read, its faces numbered as
        :meth:`get_world_triangles` numbers them. Raises ``ValueError`` where *original* holds no
        surface.
        """
        import pythontk as ptk
        from blendertk.edit_utils._surface_read import SurfaceRead

        check = original
        if original is not None and not isinstance(original, ptk.SurfaceCheck):
            check = cls.get_surface_check(original)
        if check is None:
            raise ValueError("The original holds no surface to compare with.")
        return check.compare(SurfaceRead.meshes(objects), limits)

    @classmethod
    def get_surface_distances(cls, points, target, triangles: bool = False):
        """How far each of *points* (world space) is from the closest point
        of *target*'s surface -- mirror of ``mtk.Components.get_surface_distances``.

        Exact in the world under any transform: the search tree is built from
        the meshes where they stand (``BVHTree.FromPolygons``), where
        ``Object.closest_point_on_mesh`` searches the mesh's own space, and
        the closest point there is not the closest in the world once a scale
        is not uniform.

        The nearest of several *target* meshes wins, so they behave as one
        shell. Returns one distance a point, in order; with *triangles*,
        ``(distances, triangles)``: the triangle each point is nearest too,
        as its row in :meth:`get_world_triangles` of *target* (-1 for a point
        that is no number). Empty when *target* holds no mesh with a face.
        Read off the evaluated geometry (:meth:`_world_meshes`).
        """
        import math

        from mathutils.bvhtree import BVHTree

        trees, first = [], 0
        for _, world, corners, _polygons in cls._world_meshes(target):
            if len(corners):  # no face: no surface to be near
                trees.append((BVHTree.FromPolygons(world.tolist(), corners.tolist(), all_triangles=True), first))
            first += len(corners)
        if not trees or not len(points):
            return ([], []) if triangles else []
        if len(trees) == 1 and not triangles:  # the usual case, one mesh: no inner loop a point
            find = trees[0][0].find_nearest
            # None: a point that is no number
            return [math.inf if distance is None else distance for distance in [find(point)[3] for point in points]]
        distances, named = [], []
        for point in points:
            nearest, triangle = math.inf, -1
            for tree, start in trees:
                _spot, _normal, index, distance = tree.find_nearest(point)
                if distance is not None and distance < nearest:  # None: a point that is no number
                    nearest, triangle = distance, start + index
            distances.append(nearest)
            named.append(triangle)
        return (distances, named) if triangles else distances

    @classmethod
    def get_standoff_distances(cls, objects, target, sample_limit=None):
        """Measure how far each mesh in *objects* stands off *target*'s surface —
        mirror of ``mtk.Components.get_standoff_distances``
        (:meth:`get_surface_distances`, the furthest).

        For every mesh in *objects*, returns the GREATEST world-space distance
        from any of its sampled points to the closest point on the nearest
        *target* mesh — "how far out would a surface have to travel from the
        target to enclose this mesh". A bounding box cannot answer that: a mesh
        standing off an INTERIOR surface (a light fixture under a ceiling, a
        door inset in its opening) is wholly inside the target's box, so every
        box-derived measure reads zero for it.

        ``sample_limit`` points are taken per mesh, strided over its vertex
        order (``None`` -> :attr:`STANDOFF_SAMPLES`; ``0`` -> every point).
        Returns ``{object name: distance}``, empty when either side has no mesh.

        Measured on the DEPSGRAPH-EVALUATED geometry, both sides
        (:meth:`_world_meshes`): measuring ``obj.data`` would size the cage for
        a mesh that is not the one being baked.
        """
        limit = cls.STANDOFF_SAMPLES if sample_limit is None else int(sample_limit)
        sampled = {}
        for obj, world, _corners, _polygons in cls._world_meshes(objects):
            count = len(world)
            step = 1 if limit <= 0 or count <= limit else -(-count // limit)
            sampled[obj.name] = world[::step].tolist()
        # One pass over every source's points: the target is prepared once.
        reach = cls.get_surface_distances([p for points in sampled.values() for p in points], target)
        if not reach:  # no source point, or no target mesh
            return {}
        distances, start = {}, 0
        for name, points in sampled.items():
            distances[name] = max(reach[start : start + len(points)])
            start += len(points)
        return distances

    #: The Transfer menu (:meth:`get_transfer_types` / :meth:`transfer`): label ->
    #: (the transfer, what it copies). Data Transfer copies one data layer at a time,
    #: so Maya's Attribute Values is its granular items here, and Maya's Shading Sets
    #: is Material Slots; Maya's Maps (a render bake) and Vertex Order (an interactive
    #: reindex) have no Blender operator.
    _TRANSFERS = {
        "UVs": ("_transfer_uvs", "The active UV map, source → targets."),
        "Vertex Colors": (
            "_transfer_vertex_colors",
            "The active color attribute, in its own domain (point or face corner).",
        ),
        "Vertex Group Weights": (
            "_transfer_vertex_weights",
            "Every vertex group's weights, matched by name.",
        ),
        "Custom Normals": ("_transfer_custom_normals", "The custom split normals."),
        "Material Slots": (
            "_transfer_material_slots",
            "The source's material slots, and so its shading.",
        ),
    }

    @classmethod
    def get_transfer_types(cls):
        """The Transfer menu: ``{label: what it copies}`` in menu order, each a
        transfer :meth:`transfer` runs. Mirror of mayatk's
        ``Components.get_transfer_types`` (Maya's Transfer items there)."""
        return {label: spec[1] for label, spec in cls._TRANSFERS.items()}

    @classmethod
    @CoreUtils.undoable
    def transfer(cls, objects, transfer_type):
        """Copy a :meth:`get_transfer_types` layer from the first mesh of *objects*
        to the rest (Data Transfer, or the material-slot copy). Mirror of mayatk's
        ``Components.transfer``.

        Parameters:
            objects (list/None): The meshes, the source first; ``None`` takes the
                selection, the active mesh the source (it must be selected) --
                Blender's convention, where Maya's source is the first selected.
            transfer_type (str): A :meth:`get_transfer_types` label.

        Returns:
            list: ``[source, *targets]``; ``[]`` with nothing selected.

        Raises:
            ValueError: An unknown type, no selected active mesh for ``None``, fewer
                than two meshes, or Blender's own report.
        """
        spec = cls._TRANSFERS.get(transfer_type)
        if spec is None:
            raise ValueError(
                f"Unknown transfer '{transfer_type}': {', '.join(cls._TRANSFERS)}."
            )
        meshes = cls._transfer_order(objects)
        if meshes:
            getattr(cls, spec[0])(meshes)
        return meshes

    @staticmethod
    def _transfer_uvs(meshes):
        Components.transfer_mesh_data(
            meshes, "UV", layers_select_src="ACTIVE", layers_select_dst="ACTIVE"
        )

    @staticmethod
    def _transfer_vertex_colors(meshes):
        """The source's active color attribute, matched to its domain, so painted
        per-vertex and per-corner colors both transfer (a mesh with none: points,
        ``geometry.color_attribute_add``'s own default)."""
        attrs = getattr(meshes[0].data, "color_attributes", None)
        active = attrs.active_color if attrs else None
        data_type = (
            "COLOR_CORNER" if active is not None and active.domain == "CORNER" else "COLOR_VERTEX"
        )
        Components.transfer_mesh_data(
            meshes,
            data_type,
            vert_mapping="NEAREST",
            layers_select_src="ACTIVE",
            layers_select_dst="ACTIVE",
        )

    @staticmethod
    def _transfer_vertex_weights(meshes):
        Components.transfer_mesh_data(
            meshes,
            "VGROUP_WEIGHTS",
            vert_mapping="NEAREST",
            layers_select_src="ALL",
            layers_select_dst="NAME",
        )

    @staticmethod
    def _transfer_custom_normals(meshes):
        Components.transfer_normals(meshes)

    @staticmethod
    def _transfer_material_slots(meshes):
        """``object.material_slot_copy`` from the source, under an override naming
        the source and targets: it reads the context object and selection, screen
        context and dead in the Qt-pump state."""
        import bpy

        source = meshes[0]
        with CoreUtils.window_context_override():
            with bpy.context.temp_override(
                active_object=source,
                object=source,
                selected_objects=meshes,
                selected_editable_objects=meshes,
            ):
                try:
                    bpy.ops.object.material_slot_copy()
                except RuntimeError as error:  # the operator's own report
                    raise ValueError(str(error)) from error
