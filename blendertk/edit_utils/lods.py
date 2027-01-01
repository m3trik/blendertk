# !/usr/bin/python
# coding=utf-8
"""LOD groups in Blender: read, group, generate and conform to the one
convention -- twin of mayatk's ``LodUtils``.

A LOD group is an object ``<base>`` whose children ``<base>_LOD0..n`` are its
levels, most detailed first (``ptk.LodChain``: the names Unity's importer
reads). Blender has no LOD node, so the group is an Empty that states what an
FBX should make of it: ``fbx_type = "LodGroup"``, the custom property Blender's
FBX exporter writes an Empty's node type from (measured 2026-11-10: a LodGroup
NodeAttribute, which Unreal and Maya read), and ``lod_heights``, its switch
heights (one per level, the cull last).

A level is what the FBX writes: the mesh with its modifier stack applied
(``use_mesh_modifiers``), so triangles are counted on the evaluated mesh and a
generated level is that mesh baked, carrying no modifier of its own. Grouping
keeps every object's own transform (``matrix_basis``) and places the group
where the object's parent space was, so nothing moves and nothing is
re-decomposed.

Adopted, not rebuilt: the Decimate modifier (COLLAPSE), applied off the
evaluated mesh so no operator context is needed -- the best-measured kernel of
the LOD bake-off (2026-11-10: lowest peak deviation in 16 of 20 NIST cases).
``EditUtils.decimate`` was weighed: it applies its modifier in place through an
operator, where a level is baked off a copy's evaluated mesh. Both set the
modifier up one way (``_EditUtilsInternal._collapse``). Each level is measured against LOD0
(``Components.get_surface_deviation``) and none that breaks its shape is kept
(``ptk.LodChain.descend``).

A level whose parts are judged by sight (*part_thinning* under 100, the
default) is made part by part, as in mayatk (``ptk.PartReduction``,
:meth:`LodUtils._reduce_by_parts`): each part takes the lightest form that
keeps its silhouette and does not sink into the part it stands on, and the
triangles left of the target go to the parts whose picture gains most by
them. A tube has whole edges dissolved; any other part is cut out and
collapsed alone. Where parts are not judged by sight, the mesh is reduced as
one and each part that strays too far for its own size is made again from LOD0
(:meth:`LodUtils._mend_parts`), and where a level's parts may go
(*part_thinning* 100), the slivers past *part_deviation* are only left out
(:meth:`LodUtils.drop_broken_parts`).
"""

import logging
from typing import Any, Callable, Dict, Iterator, List, Optional, Sequence, Tuple

import pythontk as ptk

from blendertk.core_utils._core_utils import CoreUtils
from blendertk.edit_utils._edit_utils import _EditUtilsInternal
from blendertk.edit_utils.components import Components
from blendertk.node_utils._node_utils import NodeUtils
from blendertk.rig_utils._rig_utils import RigUtils

logger = logging.getLogger(__name__)


class LodUtils(ptk.HelpMixin):
    """Read, group, generate and conform LOD groups (``ptk.LodChain``)."""

    #: The custom properties a group Empty carries (see the module notes):
    #: the one ``io_scene_fbx`` reads an Empty's node type from.
    FBX_TYPE = "fbx_type"
    HEIGHTS = "lod_heights"
    #: The :meth:`generate` keywords this host honors (a shared panel grays
    #: the rest): Blender's COLLAPSE decimation takes no border flags.
    GENERATE_OPTIONS = ("levels", "ratio", "targets", "unit", "deviation", "part_deviation", "part_thinning")
    #: The face angle under which a level's edge shades soft, where its
    #: normals are rebuilt (:meth:`_reduce_copy`); mayatk's.
    NORMAL_ANGLE = 30.0

    @staticmethod
    def _path(obj) -> str:
        names = []
        while obj is not None:
            names.append(obj.name)
            obj = obj.parent
        return "|" + "|".join(reversed(names))

    @staticmethod
    def _objects(objects) -> List[Any]:
        if objects is None:
            return CoreUtils.selected_objects()
        return [o for o in objects if o is not None]

    @staticmethod
    def triangles(obj) -> Optional[int]:
        """The triangles *obj* writes: its evaluated mesh's (the modifier stack
        applied, as the FBX writes it), or ``None`` for an object that is no
        mesh."""
        if obj is None or obj.type != "MESH" or obj.data is None:
            return None
        return _EditUtilsInternal._triangles(obj)

    @staticmethod
    def _world_bounds(obj, depsgraph=None):
        """*obj*'s world box with its subtree, as written (evaluated meshes,
        evaluated matrices: an original's ``matrix_world`` is stale until the
        scene evaluates): ``((xmin, ymin, zmin), (xmax, ymax, zmax))``, or
        ``None`` when nothing under it has a box."""
        from mathutils import Vector

        depsgraph = depsgraph or CoreUtils._evaluated_depsgraph()
        corners = []
        for node in (obj, *obj.children_recursive):
            if node.type in ("EMPTY", "LIGHT", "CAMERA"):
                continue
            evaluated = node.evaluated_get(depsgraph)
            corners.extend(evaluated.matrix_world @ Vector(c) for c in evaluated.bound_box)
        if not corners:
            return None
        return tuple(min(c[i] for c in corners) for i in range(3)), tuple(max(c[i] for c in corners) for i in range(3))

    # ------------------------------------------------------------ read
    @classmethod
    def groups(cls, objects=None) -> List[Dict[str, Any]]:
        """The LOD groups among *objects* and below them (the whole scene when
        ``None``), as ``ptk.LodChain.groups`` reads them (each level with its
        triangles and its world box, :meth:`_world_bounds`), each with what a
        panel acts on -- mirror of mayatk's: ``node`` (the group's, ``None``
        for levels at the scene root) and ``nodes`` (its levels'), as this
        host passes them (objects), and ``heights`` (:meth:`heights`; none
        without a node)."""
        import bpy

        found = {}
        for obj in (objects if objects is not None else bpy.data.objects):
            for node in (obj, *obj.children_recursive):
                found[cls._path(node)] = node
        groups = ptk.LodChain.groups(cls.nodes(dict(sorted(found.items()))))
        for group in groups:
            levels = [found[path] if path else None for path in group["levels"]]
            present = [level for level in levels if level is not None]
            node = present[0].parent  # the levels' own: *objects* may leave it out
            group["node"], group["nodes"] = node, levels
            group["heights"] = cls.heights(node, len(present)) if node is not None else []
        return groups

    @classmethod
    def nodes(cls, by_path: Dict[str, Any]) -> List[Dict[str, Any]]:
        """``{path: object}`` as ``ptk.LodChain`` reads nodes -- mirror of
        mayatk's: a level with the triangles and world box it writes (the
        evaluated mesh, :meth:`_world_bounds`), counted for levels alone."""
        nodes, depsgraph = [], None
        for path, obj in by_path.items():
            triangles = bounds = None
            if ptk.LodChain.parse(path):
                depsgraph = depsgraph or CoreUtils._evaluated_depsgraph()
                triangles, bounds = cls.triangles(obj), cls._world_bounds(obj, depsgraph)
            nodes.append(
                {"path": path, "parent": path.rpartition("|")[0] or None, "triangles": triangles, "bounds": bounds}
            )
        return nodes

    # ------------------------------------------------------------ the record
    @classmethod
    def heights(cls, group, count: int) -> List[float]:
        """*group*'s switch heights for *count* levels: its ``lod_heights``
        custom property where it states as many, else the default ladder."""
        stated = group.get(cls.HEIGHTS) if group is not None else None
        try:
            heights = [float(h) for h in stated] if stated is not None else []
            if len(heights) == count:
                ptk.LodChain.check_heights(heights)
                return heights
        except (TypeError, ValueError):
            pass
        return ptk.LodChain.default_heights(count)

    @classmethod
    def _heights_at(cls, path: str, count: int) -> List[float]:
        """:meth:`heights` of the group Empty at *path* (``|``-joined, as
        :meth:`groups` names it)."""
        import bpy

        return cls.heights(bpy.data.objects.get(path.rsplit("|", 1)[-1]), count)

    @classmethod
    def export_record(cls, ctx) -> Optional[Any]:
        """The ``lods`` record for the export, or ``None`` when it ships no LOD
        group -- mirror of mayatk's (``FbxUtils.PRODUCERS``)."""
        import bpy
        from blendertk.node_utils.data_nodes import DataNodes

        roots = None
        if ctx.scope:
            roots = [bpy.data.objects.get(str(n).rsplit("|", 1)[-1]) for n in ctx.scope]
            roots = [o for o in roots if o is not None]
        entries = ptk.LodChain.record_groups(
            cls.groups(roots),
            ctx.ships,
            cls._heights_at,
            note=ctx.note,
            paths_of=DataNodes.record_paths,
        )
        if not entries:
            return None
        return ptk.SceneRecords.LODS.make({"groups": entries})

    # ------------------------------------------------------------ author
    @classmethod
    def _new_group(cls, name: str, beside, collection):
        """A group Empty named *name* where *beside*'s parent space is: under
        its parent (the bone or the vertices it follows there too), with its
        parent inverse, at identity -- so an object moved under it with an
        identity parent inverse keeps its world placement."""
        import bpy

        group = bpy.data.objects.new(name, None)
        collection.objects.link(group)
        RigUtils._take_parent_link(group, beside)
        if group.parent_type != "OBJECT":  # its place is an evaluated one
            bpy.context.view_layer.update()
        group[cls.FBX_TYPE] = "LodGroup"
        group.name = name  # a level renamed first has freed the name
        return group

    @classmethod
    @CoreUtils.undoable(name="Set LOD Heights")
    def set_heights(cls, group, heights: Sequence[float]) -> None:
        """Set *group*'s switch heights (one per level, the cull last). One
        undo step."""
        cls._set_heights(group, heights)

    @classmethod
    def _set_heights(cls, group, heights: Sequence[float]) -> None:
        """:meth:`set_heights`' work, pushing no undo step (:meth:`_generate`)."""
        ptk.LodChain.check_heights(heights)
        group[cls.HEIGHTS] = [float(h) for h in heights]

    @classmethod
    @CoreUtils.undoable
    def create_group(
        cls,
        objects=None,
        name: Optional[str] = None,
        heights: Optional[Sequence[float]] = None,
    ):
        """Group *objects* (the selection when ``None``), most detailed first,
        as the levels of one LOD group: each renamed ``<base>_LOD<n>`` under a
        new group Empty ``<base>`` beside the first, world placement kept. One
        undo step. Returns the group, or None for fewer than two objects.

        Blender's selection holds no order, so the selection's levels are
        taken most triangles first (the most detailed is LOD0)."""
        levels = cls._objects(objects)
        if objects is None:
            levels.sort(key=lambda o: cls.triangles(o) or 0, reverse=True)
        if len(levels) < 2:
            return None
        parsed = ptk.LodChain.parse(levels[0].name)
        base = name or (parsed[0] if parsed else levels[0].name)
        collection = levels[0].users_collection[0]
        for index, level in enumerate(levels):  # first: frees <base> for the group
            level.name = ptk.LodChain.level_name(base, index)
        group = cls._new_group(base, levels[0], collection)
        lost = [level.name for level in levels if not NodeUtils._hang_under(level, group)]
        if lost:
            logger.warning("%s has no size where it stands, so none under it has: %s", group.name, ", ".join(lost))
        cls._set_heights(group, heights or ptk.LodChain.default_heights(len(levels)))
        return group

    @classmethod
    def _own_normals(cls, mesh) -> None:
        """Give *mesh* the normals of its own faces where it carries custom
        ones: they are dropped, and its edges marked sharp over
        :attr:`NORMAL_ANGLE`. A level's custom normals are LOD0's, which no
        longer fit the faces a reduction left it."""
        import math

        if mesh.has_custom_normals:
            mesh.attributes.remove(mesh.attributes["custom_normal"])
            mesh.set_sharp_from_angle(angle=math.radians(cls.NORMAL_ANGLE))

    @classmethod
    def _reduce_copy(cls, source, name: str, target: int, collection):
        """A copy of *source* named *name*: its evaluated mesh (the modifier
        stack applied, as the FBX writes LOD0) reduced to about *target*
        triangles by a Decimate (COLLAPSE) modifier last on the stack, baked,
        the copy left with no modifier (a kept one would apply again on
        export).

        Custom normals come through the reduction as values that no longer
        fit the faces left (measured on nine production meshes: up to two
        thirds of a level's area leaning over 60 degrees off its face). A
        level that carries them has its normals rebuilt from its own faces,
        soft under :attr:`NORMAL_ANGLE`, as mayatk rebuilds locked ones;
        normals that are the mesh's own are left as the reduction leaves
        them (:meth:`_own_normals`)."""
        import bpy

        copy = source.copy()
        copy.data = source.data.copy()
        copy.name = name
        collection.objects.link(copy)
        total = cls.triangles(source) or 1
        _EditUtilsInternal._collapse(copy, float(target) / total, True, False)
        depsgraph = CoreUtils._evaluated_depsgraph()  # the window's view layer
        reduced = bpy.data.meshes.new_from_object(copy.evaluated_get(depsgraph))
        cls._own_normals(reduced)
        copy.modifiers.clear()
        old = copy.data
        copy.data = reduced
        reduced.name = name
        if old.users == 0:
            bpy.data.meshes.remove(old)
        return copy

    @staticmethod
    def _remove_level(level) -> None:
        """Remove *level* and the mesh it alone used (a kept one holds its
        name: the next level's mesh would read ``.001``)."""
        import bpy

        data = level.data
        bpy.data.objects.remove(level, do_unlink=True)
        if data is not None and data.users == 0:
            bpy.data.meshes.remove(data)

    @classmethod
    @CoreUtils.undoable(name="Drop Broken LOD Parts")
    def drop_broken_parts(
        cls,
        level,
        lod0,
        *,
        deviation: Optional[float] = None,
        part_deviation: float = ptk.MeshReduction.PART_LIMIT,
    ) -> Tuple[int, int]:
        """Remove from *level* the small parts that no longer hold their own
        shape (``ptk.MeshReduction.broken_parts``) -- twin of mayatk's. A part is
        a shell of *lod0* of its own (a wiper, a bolt, a panel of a combined
        mesh); a small one (``ptk.MeshReduction.PART_SIZE``) that strays past
        *part_deviation* of its own size goes where its remains show more
        than its absence would: it strays little of the mesh's size and most
        of its own, and the level reads better without it. A block set a
        little aside stays, whatever the level's limit allows, and so does a
        part that stands far off the rest or still closes another part's
        opening (a lamp in its socket), and one part always. Both meshes are
        read as written, where they stand in the world. A level that carries
        a modifier is left as it is: the faces it writes are not the ones
        its mesh holds. One undo step.

        Parameters:
            level: The level to remove them from.
            lod0: The mesh it was made from.
            deviation: The level's max deviation, as a percent of *lod0*'s
                size: how far another part's surface may stand once a part
                is gone (``ptk.MeshReduction.SHAPE_LIMIT`` where ``None``).
            part_deviation: How far a small part may stray from its own
                form in *lod0*, as a percent of the part's size.

        Returns:
            ``(parts, triangles)`` removed; ``(0, 0)`` when every part holds.
        """
        return cls._drop_broken_parts(level, lod0, deviation, part_deviation)

    @classmethod
    def _drop_broken_parts(cls, level, lod0, deviation: Optional[float], part_deviation: float) -> Tuple[int, int]:
        """:meth:`drop_broken_parts`' work, pushing no undo step (a level
        made inside :meth:`_generate`)."""
        import math

        import bmesh
        import numpy as np
        from mathutils.bvhtree import BVHTree

        if level.modifiers:
            return 0, 0
        points0, rows0, _faces0 = Components.get_world_triangles([lod0])
        points1, rows1, faces1 = Components.get_world_triangles([level])

        def nearest(points, surface, without):
            spots = np.asarray(points, dtype=float).tolist()
            if without is None:
                return Components.get_surface_distances(spots, [lod0 if surface == "source" else level], triangles=True)
            kept = np.setdiff1d(np.arange(len(rows1)), np.asarray(without, dtype=np.int64))
            if not len(kept):
                return [math.inf] * len(spots), [-1] * len(spots)
            find = BVHTree.FromPolygons(points1.tolist(), rows1[kept].tolist(), all_triangles=True).find_nearest
            found = [find(spot) for spot in spots]
            return (
                [math.inf if distance is None else distance for _spot, _normal, _index, distance in found],
                [-1 if index is None else int(kept[index]) for _spot, _normal, index, _distance in found],
            )

        triangles, parts = ptk.MeshReduction.broken_parts(
            (points0, rows0), (points1, rows1), nearest, deviation=deviation, part_deviation=part_deviation
        )
        if not triangles:
            return 0, 0
        before = CoreUtils._mesh_face_counts(level.data)[0]
        mesh = bmesh.new()
        mesh.from_mesh(level.data)
        mesh.faces.ensure_lookup_table()
        gone = [mesh.faces[face] for face in np.unique(faces1[np.asarray(triangles, dtype=np.int64)]).tolist()]
        bmesh.ops.delete(mesh, geom=gone, context="FACES")
        mesh.to_mesh(level.data)
        mesh.free()
        level.data.update()
        return parts, before - CoreUtils._mesh_face_counts(level.data)[0]

    @staticmethod
    def _drawn(obj) -> tuple:
        """*obj*'s ``(points, triangles)`` in the world."""
        return Components.get_world_triangles([obj])[:2]

    @staticmethod
    def _cut_part(written, faces: Sequence[int], name: str, stands, collection):
        """The part of the Mesh *written* (LOD0 as written) made of the polygons *faces* alone, its materials and
        UVs with it, as an object *name* of *collection*, standing at the matrix *stands*. Twin of mayatk's."""
        import bmesh
        import bpy
        import numpy as np

        mesh, cut = written.copy(), bmesh.new()
        cut.from_mesh(mesh)
        cut.faces.ensure_lookup_table()
        others = np.setdiff1d(np.arange(len(written.polygons)), np.asarray(faces, dtype=np.int64))
        bmesh.ops.delete(cut, geom=[cut.faces[face] for face in others.tolist()], context="FACES")
        cut.to_mesh(mesh)
        cut.free()
        form = bpy.data.objects.new(name, mesh)
        mesh.name = form.name
        collection.objects.link(form)
        form.matrix_world = stands
        return form

    @classmethod
    def _cut_parts(cls, written, parts: Sequence[Sequence[int]], name: str, stands, collection) -> Iterator[Any]:
        """Each of *parts* of the Mesh *written*, its polygons, cut out alone (:meth:`_cut_part`), in their
        order; the caller removes them. The mesh is halved down to them: a copy of the whole for each took as
        long again for every part a mesh has. Twin of mayatk's."""
        import numpy as np

        def cut(mesh, faces):
            return cls._cut_part(mesh, faces, name, stands, collection)

        every = np.unique(np.concatenate([np.asarray(part, dtype=np.int64) for part in parts]))
        stocks = [(cut(written, every), every, list(parts))]
        try:
            while stocks:
                stock, held, own = stocks[-1]
                if len(own) == 1:
                    stocks.pop()
                    yield stock
                    continue
                half = len(own) // 2
                first, rest = (np.unique(np.concatenate(some)) for some in (own[:half], own[half:]))
                stocks.append((cut(stock.data, np.searchsorted(held, first)), first, own[:half]))
                stocks[-2] = cut(stock.data, np.searchsorted(held, rest)), rest, own[half:]
                cls._remove_level(stock)
        finally:
            for stock, *_ in stocks:
                cls._remove_level(stock)

    #: Blender's reducer, as the parts of a mesh are tried by it (``ptk.PartReduction``'s ways).
    WAYS = ("collapse",)

    @classmethod
    def _part_reduction(cls, lod0, written, collection, forms: Dict[int, Any]) -> "ptk.PartReduction":
        """*lod0*'s parts, to be made lighter one by one (``ptk.PartReduction``); *written* is its Mesh as
        written. The parts a reducer is asked of are cut out at the first it is asked, into *forms* by their
        first triangles: the caller removes them. Twin of mayatk's."""
        import numpy as np

        points, rows, faces = Components.get_world_triangles([lod0])
        stands = lod0.evaluated_get(CoreUtils._evaluated_depsgraph()).matrix_world.copy()

        def trial(triangles, _way, ask):
            if not forms:
                alone = reduction.alone
                own = [np.unique(faces[each]) for each in alone]
                cuts = cls._cut_parts(written, own, "lodPartForm", stands, collection)
                forms.update((int(each[0]), form) for each, form in zip(alone, cuts))
            made = cls._reduce_copy(forms[int(triangles[0])], "lodPartTrial", ask, collection)
            drawn = cls._drawn(made)
            wears = Components._drawn_on(made.data, drawn[1])["uvs"]
            cls._remove_level(made)
            return (*drawn, wears)

        drawn_on = Components._drawn_on(written, rows)
        reduction = ptk.PartReduction(points, rows, trial, cls.WAYS, Components._seams(written), **drawn_on)
        return reduction

    @classmethod
    def _reduce_by_parts(cls, lod0, written, name: str, plan: "ptk.PartReduction.Level", collection):
        """The level *name* of *lod0* as *plan* says (``ptk.PartReduction.level``): its Mesh as *written*, the
        edges *plan* names of its tubes dissolved, and its other parts each reduced alone, in triangles.
        Twin of mayatk's."""
        import bmesh
        import numpy as np

        faces = Components.get_world_triangles([lod0])[2]
        stands = lod0.evaluated_get(CoreUtils._evaluated_depsgraph()).matrix_world.copy()
        level = lod0.copy()
        level.data = written.copy()
        level.name = level.data.name = name
        collection.objects.link(level)
        level.modifiers.clear()
        pieces: List[Any] = []
        cuts = None
        try:
            own = [np.unique(faces[np.asarray(triangles, dtype=np.int64)]) for triangles, _way, _ask in plan.lone]
            if own:
                lone = np.concatenate(own)
                cuts = cls._cut_parts(written, own, "lodPartForm", stands, collection)
                for form, (_triangles, _way, ask) in zip(cuts, plan.lone):
                    pieces.append(form)
                    pieces.append(cls._reduce_copy(form, "lodPartMade", ask, collection))
                    pieces.remove(form)
                    cls._remove_level(form)
            mesh = bmesh.new()
            mesh.from_mesh(level.data)
            mesh.verts.ensure_lookup_table()
            mesh.faces.ensure_lookup_table()
            edges = [mesh.edges.get((mesh.verts[a], mesh.verts[b])) for a, b in plan.edges]
            edges = [edge for edge in edges if edge is not None]  # a quad's cut may be none of the mesh's own
            gone = [mesh.verts[vertex] for vertex in plan.vertices]
            if own:
                bmesh.ops.delete(mesh, geom=[mesh.faces[face] for face in lone.tolist()], context="FACES")
            # The vertices by name, not by what is left at them: a corner of a cap whose wall is apart stays.
            bmesh.ops.dissolve_edges(mesh, edges=edges, use_verts=False, use_face_split=False)
            between = [vertex for vertex in gone if vertex.is_valid and len(vertex.link_edges) == 2]
            bmesh.ops.dissolve_verts(mesh, verts=between)
            bmesh.ops.triangulate(mesh, faces=[face for face in mesh.faces if len(face.verts) > 3])
            mesh.to_mesh(level.data)
            mesh.free()
            cls._swap_parts(level, [], pieces)
            cls._own_normals(level.data)  # LOD0's no longer fit
        finally:
            if cuts is not None:
                cuts.close()  # what it holds of the mesh goes now, a reducer that raised included
            for piece in pieces:
                cls._remove_level(piece)
        return level

    @classmethod
    def _mend_parts(
        cls,
        level,
        lod0,
        limit: Optional[float],
        collection,
        *,
        part_deviation: Optional[float] = None,
        thinning: Optional[float] = None,
        tried: Optional[Dict[Any, list]] = None,
    ) -> Tuple[int, int]:
        """Make again each part of *level* that no longer holds its OWN form
        (``ptk.MeshReduction.failing_parts``: a large one that strays past
        *limit* of its own size, one of any size that lost more than
        *thinning* of its silhouette, a small one past *part_deviation*): its
        LOD0 form, alone, is reduced to the fewest triangles that hold it
        (``ptk.MeshReduction.remade``; whole where nothing lighter does) and
        takes the place of what the level kept of it
        (:meth:`_swap_parts`). Both meshes are read as written, where they
        stand in the world; the forms and trials are made in *collection*
        and removed again. A level that carries a modifier is left as it is.
        Twin of mayatk's.

        Parameters:
            tried: What was found for each form of part so far, by
                ``MeshReduction.Part.like``, and added to: fifty collars of one
                form are searched for once, whichever level they are in.

        Returns:
            ``(parts made again, triangles added)``; ``(0, 0)`` when every
            part holds.
        """
        import bmesh
        import bpy
        import numpy as np

        if level.modifiers:
            return 0, 0
        points0, rows0, faces0 = Components.get_world_triangles([lod0])
        points1, rows1, faces1 = Components.get_world_triangles([level])

        def nearest(points, surface, _without):
            spots = np.asarray(points, dtype=float).tolist()
            return Components.get_surface_distances(spots, [lod0 if surface == "source" else level], triangles=True)

        failing = ptk.MeshReduction.failing_parts(
            (points0, rows0),
            (points1, rows1),
            nearest,
            deviation=limit,
            part_deviation=part_deviation,
            thinning=thinning,
        )
        if not failing:
            return 0, 0
        tried = {} if tried is None else tried
        before = CoreUtils._mesh_face_counts(level.data)[0]
        evaluated = lod0.evaluated_get(CoreUtils._evaluated_depsgraph())
        stands = evaluated.matrix_world.copy()
        written = bpy.data.meshes.new_from_object(evaluated)  # LOD0 as written: the polygons faces0 names
        pieces: List[Any] = []
        remains: List[int] = []
        parts = [np.unique(faces0[np.asarray(part.source, dtype=np.int64)]) for part in failing]
        cuts = cls._cut_parts(written, parts, "lodPartForm", stands, collection)
        try:
            for number, (part, form) in enumerate(zip(failing, cuts)):
                mesh = form.data
                pieces.append(form)
                shape = Components.get_shape_check(form)

                def make(count, _strain, form=form, number=number):
                    return cls._reduce_copy(form, f"lodPartTrial{number}_{count}", count, collection)

                whole = CoreUtils._mesh_face_counts(mesh)[0]
                made = None
                if shape is not None:
                    made = ptk.MeshReduction.remade(
                        part, shape, whole, make, cls._drawn, cls._remove_level, tried=tried
                    )
                if made is None:  # nothing lighter holds: the part whole, in triangles as a level is
                    cut = bmesh.new()
                    cut.from_mesh(mesh)
                    bmesh.ops.triangulate(cut, faces=cut.faces[:])
                    cut.to_mesh(mesh)
                    cut.free()
                else:
                    cls._remove_level(form)
                    pieces[-1] = made
                remains.extend(np.unique(faces1[np.asarray(part.reduced, dtype=np.int64)]).tolist())
            cls._swap_parts(level, remains, pieces)
            cls._own_normals(level.data)  # a part made again brought LOD0's
        finally:  # the forms and trials are scratch, whether the swap ran or a trial raised
            cuts.close()
            for piece in pieces:
                cls._remove_level(piece)
            bpy.data.meshes.remove(written)
        return len(failing), CoreUtils._mesh_face_counts(level.data)[0] - before

    @staticmethod
    def _swap_parts(level, remains: Sequence[int], pieces: Sequence[Any]) -> None:
        """*level* without its polygons *remains*, and the meshes of the
        objects *pieces* (standing where their part stands in the world) in
        their place, in the level's own mesh: the level stays the object it
        was, its mesh the one it had. A piece's faces keep their material
        slot: a level is made from LOD0, so it carries LOD0's slots. Twin of
        mayatk's."""
        import bmesh

        mesh = bmesh.new()
        mesh.from_mesh(level.data)
        mesh.faces.ensure_lookup_table()
        bmesh.ops.delete(mesh, geom=[mesh.faces[face] for face in sorted(set(remains))], context="FACES")
        # The level's mesh is in its own space: each piece is brought from
        # where it stands in the world to there.
        inverse = level.matrix_world.inverted()
        for piece in pieces:
            first = len(mesh.verts)
            mesh.from_mesh(piece.data)
            mesh.verts.ensure_lookup_table()
            placed = inverse @ piece.matrix_world
            if any(abs(placed[row][column] - (row == column)) > 1e-9 for row in range(4) for column in range(4)):
                bmesh.ops.transform(mesh, matrix=placed, verts=mesh.verts[first:])
        mesh.to_mesh(level.data)
        mesh.free()
        level.data.update()

    @classmethod
    def _reduce_levels(
        cls,
        lod0,
        base: str,
        goals: Sequence[tuple],
        collection,
        note: Optional[Callable[[str], Any]],
        first: int = 1,
        above: Optional[int] = None,
    ) -> int:
        """The levels below *lod0*: a decimated copy beside it for each of
        *goals* (:meth:`_level_goals`), each held to its max deviation from
        *lod0*'s shape, down to where the mesh reduces no further
        (``ptk.LodChain.descend``: a level that strays past its limit is
        made again at the lightest count that holds). The levels are
        numbered from *first*, under a level of *above* triangles that
        stands already (:meth:`rebuild`'s *keep*). What ended the chain goes
        to *note*, the log when ``None`` -- twin of mayatk's. *lod0*'s
        shape, which every trial is measured against, is read once; goals
        that state no limit are not measured. Each level kept has the parts
        that no longer hold their own form made again (:meth:`_mend_parts`);
        where its goal lets a part's silhouette go (a part thinning of 100,
        or none) and states a part deviation, the small ones past it are left
        out instead (:meth:`drop_broken_parts`). Each is said in one sentence. Each level kept
        has the sharp edges of *lod0* (``ptk.MeshCorners.carry_lines``).

        Returns:
            How many levels were made.
        """
        import bpy

        limits = [goal[1] for goal in goals if goal[1] is not None]
        parted = any(each is not None for goal in goals for each in goal[2:])
        shape = Components.get_shape_check(lod0) if limits else None
        dropped: Dict[int, Tuple[int, int]] = {}
        mended: Dict[int, Tuple[int, int]] = {}

        tried: Dict[Any, list] = {}

        def finish(level, index, limit, part, thinning=None):
            seen = thinning is not None and thinning < 100.0  # its parts are judged by sight
            if part is not None and not seen:
                removed = cls._drop_broken_parts(level, lod0, limit, part)
                if removed[0]:
                    dropped[index] = removed
            if index not in apart and (limit is not None or seen):  # made part by part, each holds
                by_sight = {"part_deviation": part, "thinning": thinning} if seen else {}
                again = cls._mend_parts(level, lod0, limit, collection, tried=tried, **by_sight)
                if again[0]:
                    mended[index] = again
            if limit is not None:
                _EditUtilsInternal._mend_reduced(level, shape, limit)
            elif index not in dropped and index not in mended:
                return None
            return CoreUtils._mesh_face_counts(level.data)[0]

        forms: Dict[int, Any] = {}
        as_written: List[Any] = []
        parts: List["ptk.PartReduction"] = []  # read once, where a level is judged by sight
        apart: set = set()  # the levels made part by part

        def written():
            """The Mesh LOD0 writes."""
            if not as_written:
                evaluated = lod0.evaluated_get(CoreUtils._evaluated_depsgraph())
                as_written.append(bpy.data.meshes.new_from_object(evaluated))
            return as_written[0]

        def measure(level):
            """A level's triangles (baked: its mesh is what it writes), and how far its surface strays from LOD0's in
            percent of its size. One trial answers for every level's limit, so it is known as closely as the lowest
            asks."""
            count = CoreUtils._mesh_face_counts(level.data)[0]
            return count, Components.get_surface_deviation(level, shape, limit=min(limits)) if shape else None

        def by_parts(index, count, limit, part, thinning):
            if not parts:
                parts.append(cls._part_reduction(lod0, written(), collection, forms))
            if parts[0].parts < 2:
                return None
            plan = parts[0].level(count, deviation=limit, part_deviation=part, thinning=thinning)
            level = cls._reduce_by_parts(lod0, written(), ptk.LodChain.level_name(base, index), plan, collection)
            apart.add(index)
            return level, CoreUtils._mesh_face_counts(level.data)[0]

        def make(index, count):
            apart.discard(index)  # a level made part by part was given up for this one
            return cls._reduce_copy(lod0, ptk.LodChain.level_name(base, index), count, collection)

        try:
            kept = ptk.LodChain.descend(
                base,
                cls.triangles(lod0) or 0,
                goals,
                make=make,
                measure=measure,
                discard=cls._remove_level,
                note=note or logger.warning,
                first=first,
                above=above,
                finish=finish if parted or limits else None,
                by_parts=by_parts,
            )
        finally:
            for form in forms.values():
                cls._remove_level(form)
            if as_written:
                bpy.data.meshes.remove(as_written[0])
        # A level finished as heavy as the one above was not kept: nothing is said of it.
        stand = range(first, first + len(kept))
        dropped, mended = ({index: told for index, told in found.items() if index in stand} for found in (dropped, mended))
        for sentence in (ptk.LodChain.left_out(base, dropped), ptk.LodChain.made_again(base, mended)):
            if sentence:
                (note or logger.info)(sentence)
        drawn = Components._drawn_mesh(lod0, CoreUtils._evaluated_depsgraph())[0]
        if kept and not drawn.has_custom_normals:  # else a level's edges are marked by angle (:meth:`_own_normals`)
            was, hard = Components._read_corners(drawn)[0], Components._hard_edges(drawn)
            for level in kept:  # the reducer drops the marks of the edges it collapses
                due = was.carry_lines(hard, Components._read_corners(level.data)[0])
                Components._write_hard_edges(level.data, due)
        return len(kept)

    @classmethod
    def ineligible(
        cls,
        obj,
        levels: int = ptk.LodChain.DEFAULT_LEVELS,
        ratio: float = ptk.LodChain.DEFAULT_RATIO,
        *,
        targets: Any = None,
        unit: str = "percent",
    ) -> Optional[str]:
        """Why :meth:`generate` leaves *obj* alone, or None -- twin of
        mayatk's: a level is a static copy of it, so a deforming mesh (an
        Armature modifier or parent, shape keys), an instanced one (shared mesh
        data), a moving one by its own animation (an action, NLA strips, drivers
        or constraints: what moves above it, a bone too, moves every level,
        which sits under the same parent), one holding other objects, or one
        too light for a lower level (:meth:`generate`'s *levels* and *ratio*,
        or *targets* in *unit*) needs authored LODs; one linked from another
        file is read-only (its levels are made in its own file)."""
        reason = cls._unfit(obj)
        if reason == "no mesh":
            return reason
        if ptk.LodChain.parse(obj.name):
            return "a LOD level already"
        if reason is not None:
            return reason
        if not cls._level_goals(obj, levels, ratio, targets, unit):
            return "too few triangles for a lower level"
        return None

    @staticmethod
    def _unfit(obj) -> Optional[str]:
        """Why no level can be a static copy of *obj*, or None
        (:meth:`ineligible` says the cases)."""
        if obj is None or obj.type != "MESH" or obj.data is None:
            return "no mesh"
        if obj.library is not None or obj.data.library is not None:
            return "linked from another file"  # read-only: it takes no level's name and no group
        bent = obj.parent is not None and obj.parent_type in ("ARMATURE", "LATTICE")
        if bent or obj.data.shape_keys or any(m.type == "ARMATURE" for m in obj.modifiers):
            return "skinned or with blend shapes"
        if obj.data.users > 1:
            return "instanced"
        data = obj.animation_data
        if (data and (data.action or data.drivers or data.nla_tracks)) or obj.constraints:
            return "animated"
        if obj.children:
            return "holds other nodes"
        return None

    @classmethod
    def _level_goals(
        cls,
        obj,
        levels: int,
        ratio: float,
        targets: Any,
        unit: str,
        deviation: Any = ptk.MeshReduction.SHAPE_LIMIT,
        part_deviation: Any = None,
        part_thinning: Any = None,
    ) -> List[tuple]:
        """What each level to make below *obj* is asked to be
        (``ptk.LodChain.goals``: a triangle count as stated, else the ladder,
        or none, the max deviation it is held to, and its part deviation and
        part thinning)."""
        return ptk.LodChain.goals(
            cls.triangles(obj) or 0,
            targets,
            unit,
            deviation=deviation,
            part_deviation=part_deviation,
            part_thinning=part_thinning,
            levels=levels,
            ratio=ratio,
        )

    @classmethod
    @CoreUtils.undoable
    def generate(
        cls,
        objects=None,
        levels: int = ptk.LodChain.DEFAULT_LEVELS,
        ratio: float = ptk.LodChain.DEFAULT_RATIO,
        *,
        heights: Optional[Sequence[float]] = None,
        targets: Any = None,
        unit: str = "percent",
        deviation: Any = ptk.MeshReduction.SHAPE_LIMIT,
        part_deviation: Any = None,
        part_thinning: Any = ptk.LodChain.BY_SIGHT,
        note: Optional[Callable[[str], Any]] = None,
    ) -> List[Any]:
        """Make a LOD group of each mesh in *objects* (the selection when
        ``None``): the mesh becomes ``<name>_LOD0`` under a new group Empty
        ``<name>`` (where its parent space was; it keeps its own transform) and
        each lower level a decimated copy beside it, half the last's triangles
        by default (``ptk.LodChain.ladder``), stopping above the floor. A mesh
        :meth:`ineligible` names is skipped and said (a level is a static copy:
        a skinned, animated or instanced mesh needs authored LODs). No level
        that breaks the mesh is kept: each is measured against LOD0
        (``Components.get_surface_deviation``), and one that strays past its max deviation
        (*deviation*) is made again at the lightest count that holds; the
        counts under it would stray further, so it is the last unless a
        lower level is held to a looser limit. A mesh also reduces no
        further than its pieces allow: the first level that lands over its
        count is its last (``ptk.LodChain.landed``), and a mesh no level can
        be made of is left as it was. An edge of a level that runs along a
        sharp one of LOD0 is sharp, and no other is; where LOD0 has custom
        normals, a level's are rebuilt by angle instead. One undo step.

        Parameters:
            objects: The meshes; the selection when ``None``.
            levels: Levels in all, LOD0 included (the ladder).
            ratio: Each level's share of the last's triangles (the ladder).
            heights: The switch heights; default ``ptk.LodChain.default_heights``.
            targets: Each lower level's target, LOD1's first, in place of the
                ladder (``ptk.LodChain.goals``): a mesh lighter than a
                stated count gets the levels below it. Or
                ``ptk.LodChain.LIGHTEST``: no count, each level the lightest
                that stays within its max deviation, one level per
                *deviation* stated.
            unit: What *targets* state: ``"percent"`` of LOD0's triangles or
                ``"triangles"``.
            deviation: The max deviation each level is held to, as a percent
                of LOD0's size (``ptk.LodChain.check_deviation``): one for
                every level, or one per level. A large part of a combined
                mesh is held to it too, of the part's own size, and its
                texture as its shape: one a level left past it is
                made again on its own from LOD0 (:meth:`_mend_parts`), so a
                level can hold more triangles than asked. ``None``: no level
                is held or measured as a whole.
            part_deviation: How far a small part of a combined mesh may
                stray from its own form, as a percent of the PART's size
                (``ptk.MeshReduction.PART_LIMIT``), one for every level or
                one per level (``ptk.LodChain.check_part_deviation``). One
                past it is made again on its own; at a level whose
                *part_thinning* is 100 or ``None`` it is left out
                (:meth:`drop_broken_parts`), so that level can hold fewer
                triangles than asked. ``None``: 8 (``PART_LIMIT``), or as much
                more or less as *part_thinning* is than 25. No part strays
                further than *deviation* lets the whole mesh.
            part_thinning: How much of its silhouette (the area it covers,
                seen from all around) any part may lose, in percent of it,
                one for every level or one per level
                (``ptk.LodChain.check_part_thinning``), or by default
                ``ptk.LodChain.BY_SIGHT``, each level's own (25 at LOD1,
                twice that at LOD2: ``ptk.LodChain.thinnings``). A part that
                lost more is made again on its own from LOD0, to the fewest
                triangles that hold it, whatever its size. One that would sink
                into the part it stands on is kept rounder, or that part is,
                unless that costs more triangles than it, or as large a surface
                of the mesh, has. 100: at that level a part may go. ``None``: no part is judged by sight.
            note: Where each sentence goes that says a level is not what was
                asked (its parts left out too), or why a mesh's chain ended
                short; the log when ``None``.

        Returns:
            The groups made.

        Raises:
            ValueError: *targets*, *deviation*, *part_deviation* or
                *part_thinning* are out of range or out of order; nothing is
                changed.
        """
        return cls._generate(
            objects,
            levels,
            ratio,
            heights=heights,
            targets=targets,
            unit=unit,
            deviation=deviation,
            part_deviation=part_deviation,
            part_thinning=part_thinning,
            note=note,
        )

    @classmethod
    def _generate(
        cls,
        objects=None,
        levels: int = ptk.LodChain.DEFAULT_LEVELS,
        ratio: float = ptk.LodChain.DEFAULT_RATIO,
        *,
        heights: Optional[Sequence[float]] = None,
        targets: Any = None,
        unit: str = "percent",
        deviation: Any = ptk.MeshReduction.SHAPE_LIMIT,
        part_deviation: Any = None,
        part_thinning: Any = ptk.LodChain.BY_SIGHT,
        note: Optional[Callable[[str], Any]] = None,
    ) -> List[Any]:
        """:meth:`generate`'s work, pushing no undo step: the Scene Exporter's
        Export Copies makes groups it removes again, outside the user's history."""
        import bpy

        ptk.LodChain.check_goals(targets, unit, deviation, levels, part_deviation, part_thinning)
        made, skipped = [], {}
        for mesh in cls._objects(objects):
            reason = cls.ineligible(mesh, levels, ratio, targets=targets, unit=unit)
            if reason is not None:
                if reason != "no mesh":
                    skipped.setdefault(reason, []).append(mesh.name)
                continue
            goals = cls._level_goals(mesh, levels, ratio, targets, unit, deviation, part_deviation, part_thinning)
            if not goals:
                continue
            base = mesh.name
            collection = mesh.users_collection[0]
            mesh.name = ptk.LodChain.level_name(base, 0)
            group = cls._new_group(base, mesh, collection)
            NodeUtils._hang_under(mesh, group)
            kept = cls._reduce_levels(mesh, base, goals, collection, note)
            if not kept:  # it reduces no further: the mesh goes back as it stood
                RigUtils._take_parent_link(mesh, group)
                bpy.data.objects.remove(group, do_unlink=True)
                mesh.name = base
                continue
            cls._set_heights(group, ptk.LodChain.fit_heights(heights, kept + 1))
            made.append(group)
        for reason, names in skipped.items():
            logger.info("Create LODs left %d mesh(es) alone (%s): %s", len(names), reason, ", ".join(sorted(names)))
        return made

    @classmethod
    @CoreUtils.undoable(name="Rebuild LOD Levels")
    def rebuild(
        cls,
        objects=None,
        levels: int = ptk.LodChain.DEFAULT_LEVELS,
        ratio: float = ptk.LodChain.DEFAULT_RATIO,
        *,
        targets: Any = None,
        unit: str = "percent",
        deviation: Any = ptk.MeshReduction.SHAPE_LIMIT,
        part_deviation: Any = None,
        part_thinning: Any = ptk.LodChain.BY_SIGHT,
        keep: int = 0,
        note: Optional[Callable[[str], Any]] = None,
    ) -> List[Any]:
        """Remake the lower levels of each LOD group in *objects* (the
        selection when ``None``; a chosen level names its group) from its
        LOD0, as :meth:`generate` makes them -- twin of mayatk's: for new
        targets, or after LOD0 was edited. The levels below LOD0 (below the
        first *keep* of them) go and decimated copies of LOD0 take their
        place; the levels left switch where they did, and a level added
        switches halfway to the cull (``ptk.LodChain.fit_heights``). Only a
        group that was chosen is rebuilt, never the ones below a chosen
        object. A group held in ``LOD_<n>`` containers (:meth:`conform` it
        first), with no LOD0, with fewer levels than *keep*, or whose LOD0 no
        level can be copied from (:meth:`ineligible`) is left and said; so is
        one whose LOD0 reduces to no lighter level, which keeps the levels it
        had. One undo step.

        Parameters:
            objects: The groups, or levels of them; the selection when ``None``.
            levels: Levels in all, LOD0 included (the ladder).
            ratio: Each level's share of the last's triangles (the ladder).
            targets: Each lower level's target, in place of the ladder, or
                ``ptk.LodChain.LIGHTEST`` (:meth:`generate`).
            unit: What *targets* state: ``"percent"`` or ``"triangles"``.
            deviation: The max deviation each level is held to
                (:meth:`generate`).
            part_deviation: How far a small part of a combined mesh may
                stray (:meth:`generate`).
            part_thinning: How much of its silhouette a part may lose
                (:meth:`generate`).
            keep: How many levels under LOD0 stand as they are, a level
                modeled by hand among them: only the ones below are remade,
                and *targets* (of LOD0 still) state the levels after them.
                Levels are added below a group's own this way.
            note: Where each sentence goes that says a level is not what was
                asked, or why a group's chain ended short; the log when
                ``None``.

        Returns:
            The groups rebuilt.

        Raises:
            ValueError: *targets*, *deviation*, *part_deviation* or
                *part_thinning* are out of range or out of order; nothing is
                changed.
        """
        ptk.LodChain.check_goals(targets, unit, deviation, levels, part_deviation, part_thinning)
        keep = max(int(keep), 0)
        chosen: List[Any] = []
        for obj in cls._objects(objects):
            group = obj.parent if obj.parent is not None and ptk.LodChain.parse(obj.name) else obj
            if not any(group is other for other in chosen):
                chosen.append(group)
        rows = [row for row in cls.groups(chosen) if any(row["node"] is group for group in chosen)] if chosen else []
        rebuilt, left = [], {}
        for row in rows:
            lod0 = row["nodes"][0]
            if row["form"] != "names":
                reason = "held in LOD_<n> containers: conform it first"
            elif lod0 is None:
                reason = "no LOD0"
            elif len(row["nodes"]) <= keep or any(level is None for level in row["nodes"][: keep + 1]):
                reason = f"fewer than {keep} levels under LOD0 to keep"
            else:
                reason = cls._unfit(lod0)
            goals = (
                cls._level_goals(lod0, levels, ratio, targets, unit, deviation, part_deviation, part_thinning)
                if reason is None
                else []
            )
            if reason is None and not goals:
                reason = "too few triangles for a lower level"
            if reason is not None:
                left.setdefault(reason, []).append(row["base"])
                continue
            node = row["node"]
            # The levels it has step aside, their names freed, until new ones
            # stand: a LOD0 that reduces to no lighter level keeps them.
            old = [level for level in row["nodes"][keep + 1 :] if level is not None]
            above = cls.triangles(row["nodes"][keep]) if keep else None
            names = [(level.name, level.data.name if level.data is not None else None) for level in old]
            for level in old:
                level.name = "lod_level_replaced"
                if level.data is not None:
                    level.data.name = "lod_level_replaced"
            kept = cls._reduce_levels(
                lod0, row["base"], goals, lod0.users_collection[0], note, keep + 1, above
            )
            if not kept:
                for level, (name, data_name) in zip(old, names):
                    level.name = name
                    if data_name is not None:
                        level.data.name = data_name
                continue
            for level in old:
                cls._remove_level(level)
            cls._set_heights(node, ptk.LodChain.fit_heights(row["heights"], keep + kept + 1))
            rebuilt.append(node)
        for reason, names in left.items():
            logger.info("Rebuild Levels left %d group(s) alone (%s): %s", len(names), reason, ", ".join(sorted(names)))
        return rebuilt

    @classmethod
    @CoreUtils.undoable(name="Add LOD Levels")
    def add_levels(
        cls,
        group,
        count: int = 1,
        *,
        deviation: Any = ptk.MeshReduction.SHAPE_LIMIT,
        part_deviation: Any = None,
        part_thinning: Any = ptk.LodChain.BY_SIGHT,
        note: Optional[Callable[[str], Any]] = None,
        **switches,
    ) -> List[Any]:
        """Add *count* levels below the ones the LOD group *group* has --
        twin of mayatk's: each at half the triangles of the level above it,
        decimated from LOD0 as :meth:`rebuild` makes levels and held to
        *deviation* (``ptk.LodChain.goals_to_add``); the levels it has stand
        as they are, and each level added switches halfway to the cull. One
        undo step.

        Parameters:
            group: The group's Empty.
            count: How many levels to add.
            deviation: The max deviation the added levels are held to
                (:meth:`generate`); of one per level, the last.
            part_deviation: Their part deviation (:meth:`generate`); of
                one per level, the last.
            part_thinning: Their part thinning, the same way.
            note: Where each sentence goes that says a level is not what was
                asked, or that fewer levels fit than were asked; the log
                when ``None``.
            **switches: :meth:`rebuild`'s other keywords: none here (the
                ``preserve_*`` switches are mayatk's twin's).

        Returns:
            The group, in a list; empty where LOD0 reduces to no lighter
            level (:meth:`rebuild`).

        Raises:
            ValueError: *group* is no group of named levels, each present;
                *count* is below 1 or past what a group holds; its last
                level has too few triangles for another; or *deviation*,
                *part_deviation* or *part_thinning* is out of range. Nothing
                is changed.
        """
        row = next((row for row in cls.groups([group]) if row["node"] is group), None) if group is not None else None
        if row is None or row["form"] != "names" or any(level is None for level in row["nodes"]):
            raise ValueError(f"{getattr(group, 'name', group)} is no LOD group of named levels, each present.")
        goals = ptk.LodChain.goals_to_add(
            row["triangles"],
            count,
            deviation,
            part_deviation=part_deviation,
            part_thinning=part_thinning,
            name=row["base"],
            note=note,
        )
        # None stated is none, never rebuild's own default.
        return cls.rebuild([group], note=note, **{"part_thinning": None, **goals}, **switches)

    @classmethod
    @CoreUtils.undoable(name="Remove LOD Levels")
    def remove_levels(cls, group, levels: Sequence[int]) -> List[Any]:
        """Remove the levels numbered *levels* (LOD1 is 1) from the LOD
        group *group* -- twin of mayatk's: they are removed with the meshes
        they alone used, the levels below move up a number, and each level
        left switches where it did (a level takes with it the switch it came
        in at, ``ptk.LodChain.drop_levels``). One undo step.

        Parameters:
            group: The group's Empty.
            levels: The levels to remove, by number.

        Returns:
            The levels left, LOD0 first.

        Raises:
            ValueError: *group* is no group of named levels, each present; a
                level named is LOD0 or none of its own; or no level would be
                left under LOD0. Nothing is changed.
        """
        row = next((row for row in cls.groups([group]) if row["node"] is group), None) if group is not None else None
        if row is None or row["form"] != "names" or any(level is None for level in row["nodes"]):
            raise ValueError(f"{getattr(group, 'name', group)} is no LOD group of named levels, each present.")
        heights = ptk.LodChain.drop_levels(row["heights"], levels)
        gone = {int(level) for level in levels}
        left = [level for index, level in enumerate(row["nodes"]) if index not in gone]
        for index, level in enumerate(row["nodes"]):
            if index in gone:
                cls._remove_level(level)
        for index, level in enumerate(left):  # upward: each name was freed by the level before
            name = ptk.LodChain.level_name(row["base"], index)
            if level.name != name:
                if level.data is not None and level.data.name == level.name and level.data.users == 1:
                    level.data.name = name
                level.name = name
        cls._set_heights(group, heights)
        return left

    @classmethod
    @CoreUtils.undoable
    def conform(cls, objects=None) -> List[Any]:
        """Turn ``LOD_<n>`` container groups among *objects* (Houdini's, or an
        FBX from Maya's Generate LOD Meshes) into the convention: each
        container's one mesh moves up as ``<mesh>_LOD<n>`` and the emptied
        container goes; a container of several becomes ``<group>_LOD<n>``.
        One undo step. Returns the groups conformed."""
        import bpy

        conformed = []
        for group in cls.groups(objects):
            if group["form"] != "containers" or group["issues"]:
                continue
            holder = group["node"]
            for index, container in enumerate(group["nodes"]):
                inside = list(container.children)
                if len(inside) == 1:
                    level = inside[0]
                    NodeUtils._hang_under(level, holder)
                    # Only Blender's own ".001": a name's dots of its own stay (Wheel.L).
                    level.name = ptk.LodChain.level_name(
                        CoreUtils.strip_dup_suffix(level.name), index
                    )
                    bpy.data.objects.remove(container, do_unlink=True)
                else:
                    container.name = ptk.LodChain.level_name(holder.name, index)
            holder[cls.FBX_TYPE] = "LodGroup"
            conformed.append(holder)
        return conformed
