# !/usr/bin/python
# coding=utf-8
"""NURBS surfaces in Blender: what the node groups make of a cage of points is what the formula says
(``ptk.MaNurbsSurface``, which its own test holds against Maya), and each surface of a Blender scene,
Blender's own or a cage a person bends, is a ``nurbsSurface`` of the ``.ma`` and back what it was, twice.

A scene that was Maya's is ``test_maya_scene_trip.py``'s (the fixtures named ``ma_nurbs``).

Run: blender -b --factory-startup --python blendertk/tests/test_ma_nurbs.py
"""

import itertools
import logging
import os
import shutil
import sys
import tempfile
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
for _repo in ("pythontk", "uitk", "blendertk"):
    sys.path.insert(0, os.path.join(ROOT, _repo))

lines = []


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}" + (f" -- {detail}" if detail != "" and not cond else ""))


tmp = tempfile.mkdtemp(prefix="btk_ma_nurbs_")
try:
    import bmesh
    import bpy
    import numpy as np
    import pythontk as ptk
    from mathutils import Euler, Matrix, Vector

    from blendertk.env_utils.ma_file._left_out import LeftOut
    from blendertk.env_utils.ma_file._nurbs_surfaces import Surfaces
    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport
    from blendertk.node_utils._node_groups import NodeGroup, NodeInputs
    from blendertk.node_utils._nurbs_surface import SURFACE_RIVET, NurbsCage
    from blendertk.rig_utils._rig_graph_laid import ON_SURFACE

    chance = np.random.default_rng(4)

    def fresh():
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.context.scene.frame_start, bpy.context.scene.frame_end = 1, 10

    def add(name, data=None):
        obj = bpy.data.objects.new(name, data)
        bpy.context.collection.objects.link(obj)
        return obj

    def even(count, degree, periodic):
        """The knots of a way of *count* points, those of a periodic one that are there twice too."""
        if periodic:
            return [float(at - degree + 1) for at in range(count + degree - 1)]
        return [0.0] * (degree - 1) + [float(at) for at in range(count - degree + 1)] + [float(count - degree)] * (degree - 1)

    def surface(degrees, counts, round_=False, rational=False):
        """A bumpy sheet, or a tube that comes round along V."""
        points = []
        for a in range(counts[0]):
            for b in range(counts[1]):
                turn = 2.0 * np.pi * (b % (counts[1] - degrees[1])) / (counts[1] - degrees[1])
                points.append((a, 1.5 * np.sin(turn), 1.5 * np.cos(turn)) if round_ else (a - 2.0, 0.0, b - 2.0))
        points = np.array(points, "f8")
        if not round_:
            points += chance.uniform(-1.0, 1.0, points.shape) * (0.15, 0.8, 0.15)
        weights = chance.uniform(0.5, 2.0, len(points)) if rational else None
        if rational and round_:
            weights = weights.reshape(counts)[:, np.arange(counts[1]) % (counts[1] - degrees[1])].ravel()
        return ptk.MaNurbsSurface(degrees, (0, 2 * round_), (even(counts[0], degrees[0], False), even(counts[1], degrees[1], round_)), points, weights)

    def stands(obj, name):
        """The frame of the world the group on *obj* gives, held by its point's attribute *name*."""
        whole = obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).evaluated_geometry()
        cloud = whole.pointcloud
        return np.reshape([v for row in cloud.attributes[name].data[0].value for v in row], (4, 4)), whole

    def drawn(obj):
        """Where each vertex *obj* draws stands."""
        shown = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
        mesh = shown.to_mesh()
        points = np.empty(3 * len(mesh.vertices), "f4")
        mesh.vertices.foreach_get("co", points)
        shown.to_mesh_clear()
        return points.reshape(-1, 3) @ np.array(shown.matrix_world)[:3, :3].T + np.array(shown.matrix_world.translation)

    # ---------------------------------------------------------------- the node groups
    fresh()
    PLACED = lambda place, turn, size: Matrix.LocRotScale(Vector(place), Euler(turn), Vector(size))  # noqa: E731
    KINDS = {
        "cubic": (surface((3, 3), (7, 6)), PLACED((1, 2, 3), (0.3, 0.2, 1.0), (2.0, 1.0, 0.4))),
        "rational": (surface((3, 2), (6, 6), rational=True), PLACED((0, 0, 3), (0.3, 0.2, 1.0), (-1.0, 1.4, 0.7))),
        "round": (surface((3, 3), (6, 9), round_=True), PLACED((0, 1, 0), (0.3, 0.0, 0.0), (1.0, 1.3, 0.6))),
        "five": (surface((5, 5), (8, 7)), Matrix()),
        # Tubes of more knots than points, the second of fewer points round than its degree and one.
        "tube": (surface((1, 3), (2, 7), round_=True), PLACED((2, 0, 1), (0.0, 0.4, 0.2), (1.0, 1.0, 1.0))),
        "short": (surface((1, 3), (2, 6), round_=True), PLACED((0, 0, 0), (0.0, 0.4, 0.0), (1.0, 0.8, 1.0))),
        "tight": (surface((2, 5), (3, 8), round_=True, rational=True), Matrix()),
    }
    held = []
    for name, (said, world) in KINDS.items():
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata(said.points[said.own].tolist(), [], [])
        cage = add(name, mesh)
        NurbsCage.dress(cage, said)
        cage.matrix_world = world
        for at in range(4):
            goal, spot = np.array(world @ Vector(said.points[chance.integers(len(said.points))])) + chance.uniform(-1.5, 1.5, 3), chance.uniform(0.0, 1.0, 2)
            place = add(f"{name}_goal{at}")
            place.location = goal
            lays, rides = (add(f"{name}_{what}{at}", bpy.data.meshes.new(what)) for what in ("lays", "rides"))
            ON_SURFACE.wear(lays, ON_SURFACE.name, {"Surface": cage, "Place": place})
            SURFACE_RIVET.wear(rides, SURFACE_RIVET.name, {"Surface": cage, "U Value": float(spot[0]), "V Value": float(spot[1])})
            held.append((name, said, world, goal, spot, lays, rides))
    bpy.context.view_layer.update()
    off = {name: [0.0, 0.0, 0.0] for name in KINDS}
    for name, said, world, goal, spot, lays, rides in held:
        rows = np.array(world)
        seen = said.through(rows.T.ravel())
        nearest, there = seen.at(*seen.nearest(goal))[0], seen.at(*(seen.parameter(way, share) for way, share in enumerate(spot)))[0]
        (laid, _kept), (ridden, _kept2) = stands(lays, ON_SURFACE.STANDS), stands(rides, SURFACE_RIVET.STANDS)
        places = [max(np.abs(frame[:3, 3] - want).max(), 0.0) if frame[3, 3] == 1.0 and not frame[3, :3].any() else np.abs(frame[3, :3] - want).max() for frame, want in ((laid, nearest), (ridden, there))]
        off[name][:2] = np.maximum(off[name][:2], places)
    for name, (said, world) in KINDS.items():
        net = said.through(np.array(world).T.ravel()).drawn(8)[2].reshape(-1, 3)
        points = drawn(bpy.data.objects[name])
        # Each place it draws is one of the net's, and the other way about: the edges that meet are sewn.
        apart = np.sqrt(((points[:, None] - net[None]) ** 2).sum(axis=2))
        off[name][2] = max(apart.min(axis=0).max(), apart.min(axis=1).max())
    check("what is laid on a cage stands at the nearest place of the surface", all(row[0] < 1e-4 for row in off.values()), off)
    check("what rides a cage stands at its place of the surface", all(row[1] < 1e-5 for row in off.values()), off)
    check("a cage draws the surface its points give", all(row[2] < 1e-5 for row in off.values()), off)

    told = {}
    for name, (said, _world) in KINDS.items():
        back = Surfaces.caged(bpy.data.objects[name])
        # one that comes round on fewer spans than its degree is an open one of every point Maya has
        told[name] = back.forms == tuple(form if form != 2 or folds else 0 for form, folds in zip(said.forms, said.folds)) and max(np.abs(np.array(a) - b).max() for a, b in ((back.points, said.points), *zip(back.knots, said.knots)))
    check("and is told as the surface it was dressed as", all(by is not False and by < 1e-5 for by in told.values()), told)

    # Bug, fixed 2026-12-30: the seam was sewn by how far apart its two edges are, of the size of the surface alone, so
    # it opened where the points stand far from their pivot: 22 of 24 there twice at 100 times its size, its shading split.
    fresh()
    tube, sewn = surface((3, 3), (6, 9), round_=True), {}
    ball = surface((3, 3), (6, 9), round_=True)
    ball.points = ball.points * np.repeat([0.0, 0.7, 1.0, 1.0, 0.7, 0.0], 9)[:, None] ** (0, 1, 1)  # drawn to a point at both its ends
    lies = surface((3, 3), (6, 9))
    lies.points = np.array([(a, np.sin(b * np.pi / 4.0) * 1.5, np.cos(b * np.pi / 4.0) * 1.5) for a in range(6) for b in range(9)])  # its last row on its first, none that comes round
    for at, (name, said) in enumerate({"tube": tube, "ball": ball, "lies": lies}.items()):
        for far in (0.0, 100.0, 400.0):
            mesh = bpy.data.meshes.new(name)
            mesh.from_pydata((said.points[said.own] + (0.3 * far, -far, 0.8 * far)).tolist(), [], [])
            cage = add(f"{name}_{far:g}", mesh)
            cage.location.y = 8.0 * at
            NurbsCage.dress(cage, said)
            sewn[cage.name] = len(drawn(cage))
    check("a seam, a pole and two edges that lie on one another are one however far from its pivot it stands", all(sewn[f"{name}_{far}"] == sewn[f"{name}_0"] for name in ("tube", "ball", "lies") for far in (100, 400)), sewn)

    # ------------------------------------------- a cage a person has changed the points of
    fresh()

    def uneven(count, degree):
        """The knots of an open way, held at its ends, its spans of no two lengths alike."""
        return [0.0] * (degree - 1) + [0.0, *np.cumsum(np.arange(1, count - degree + 1) ** 1.5).tolist()] + [float(np.sum(np.arange(1, count - degree + 1) ** 1.5))] * (degree - 1)

    def net(name, at, degrees, counts, round_=False):
        """A cage of uneven knots along each way that has ends, each to be bent by a shape key."""
        said = surface(degrees, counts, round_=round_)
        said.knots = [row if form == 2 else uneven(count, degree) for row, form, count, degree in zip(said.knots, said.forms, said.counts, said.degrees)]
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata(said.points[said.own].tolist(), [], [[int(row) for row in np.searchsorted(said.own, loop)] for loop in said.faces])
        obj = add(name, mesh)
        obj.location.x = 8.0 * at
        NurbsCage.dress(obj, said)
        return obj

    def reshape(obj, gone=(), more=0):
        """Delete the vertices *gone*, or lengthen the net by *more* rows as an extruded last one does."""
        shape = bmesh.new()
        shape.from_mesh(obj.data)
        shape.verts.ensure_lookup_table()
        down = NurbsCage.shape(obj)[2][1]
        for _row in range(more):
            shape.verts.ensure_lookup_table()
            last = shape.verts[-down:]
            row = [shape.verts.new((vert.co.x + 1.0, vert.co.y, vert.co.z + 0.4), vert) for vert in last]
            for a, b, c, d in zip(last, last[1:], row[1:], row):
                shape.faces.new((a, b, c, d))
        bmesh.ops.delete(shape, geom=[shape.verts[at] for at in gone], context="VERTS")
        shape.to_mesh(obj.data)
        shape.free()

    def switch(obj, **words):
        said = NodeInputs(NurbsCage.of(obj))
        for word, value in words.items():
            said[word.replace("_", " ")] = value
        obj.update_tag()

    SHAPES = {}
    for at, (name, degrees, counts, round_, do) in enumerate((
        ("kept", (3, 2), (6, 4), False, lambda obj: None),
        ("grown", (3, 2), (5, 4), False, lambda obj: (reshape(obj, more=1), switch(obj, Points_U=6))),
        ("more", (1, 2), (2, 5), False, lambda obj: (reshape(obj, more=2), switch(obj, Points_U=4))),  # its last row holds knots
        ("fewer", (2, 3), (6, 5), False, lambda obj: (reshape(obj, gone=range(10, 15)), switch(obj, Points_U=5))),
        ("lower", (3, 2), (6, 4), False, lambda obj: switch(obj, Degree_U=2)),
        ("twice", (3, 3), (6, 4), False, lambda obj: (switch(obj, Degree_U=2, Points_U=6), obj.data.attributes["knot_u"].data.foreach_set("value", [0, 0, 0, 1, 2, 2, 2, *[-1] * 17]))),
        ("tube", (2, 3), (4, 9), True, lambda obj: reshape(obj, gone=range(5, 24, 6))),
        ("wide", (2, 3), (4, 9), True, lambda obj: (reshape(obj, more=1), switch(obj, Points_U=5))),
        ("bare", (3, 2), (6, 4), False, lambda obj: [obj.data.attributes.remove(obj.data.attributes[name]) for name in ("knot_u", "knot_v")]),
        ("cut", (3, 2), (6, 4), False, lambda obj: reshape(obj, gone=(9,))),
        ("short", (3, 2), (6, 4), False, lambda obj: switch(obj, Points_U=5)),
        ("strip", (3, 1), (6, 4), False, lambda obj: switch(obj, Points_U=3)),  # too few points for its degree: nothing is drawn
    )):
        obj = SHAPES[name] = net(name, at, degrees, counts, round_)
        do(obj)
        obj.shape_key_add(name="Basis")
        key = obj.shape_key_add(name="up", from_mix=False)
        for point in key.data:
            point.co.y += 0.5 * point.co.x
        for frame, value in ((1, 0.0), (10, 1.0)):
            key.value = value
            key.keyframe_insert("value", frame=frame)

    def seen():
        out = {}
        for frame in (1, 6, 10):
            bpy.context.scene.frame_set(frame)
            out[frame] = {name: drawn(bpy.data.objects[name]) if name in bpy.data.objects and bpy.data.objects[name].type != "EMPTY" else np.zeros((0, 3)) for name in SHAPES}
        return out

    first = seen()
    grid = {name: NurbsCage.shape(obj) is not None for name, obj in SHAPES.items()}
    check("a cage makes a net where its vertices are its points along both ways, and enough of them", [name for name, held in grid.items() if not held] == ["cut", "short", "strip"], grid)
    # What it draws is what it is told as: by its own knots where those are true of it now, else by even ones.
    off = {}
    for name, obj in SHAPES.items():
        said = Surfaces.caged(obj)
        if said is not None:
            lines_ = said.through(np.array(obj.matrix_world).T.ravel()).drawn(8)[2].reshape(-1, 3)
            apart = np.sqrt(((first[1][name][:, None] - lines_[None]) ** 2).sum(axis=2)) if len(first[1][name]) else np.full((1, 1), np.inf)
            off[name] = max(apart.min(axis=0).max(), apart.min(axis=1).max())
    check("each draws what it is told as", len(off) == 9 and all(by < 1e-5 for by in off.values()), off)
    own = {name: tuple(np.ptp(np.diff(np.unique(row))) > 1e-3 for row in NurbsCage.shape(SHAPES[name])[3]) for name in off if name != "tube"}
    check("by its own knots only where they are as many as it has points for", own == {"kept": (True, True), "grown": (False, True), "more": (False, True), "fewer": (False, True), "lower": (False, True), "twice": (False, False), "wide": (False, False), "bare": (False, False)}, own)
    path, heard = os.path.join(tmp, "changed.ma"), []
    bridge, hears = MayaBridge(), logging.Handler()
    hears.emit = lambda record: heard.append(record.getMessage())
    bridge.logger.addHandler(hears)
    reads, read = [], NodeGroup.__dict__["_said"].__func__
    NodeGroup._said = classmethod(lambda cls, tree: reads.append((tree.session_uid, tree.name)) or read(cls, tree))
    try:
        bridge.write_transfer(path)
    finally:
        NodeGroup._said = classmethod(read)
    bridge.logger.removeHandler(hears)
    # Bug, fixed 2026-12-30: the write asked some 100 times a surface whether a modifier is one, and read its group each time.
    often = {name: reads.count((uid, name)) for uid, name in reads}
    check("one write reads each node group once", len(often) > 5 and set(often.values()) == {1}, often)
    text = ptk.MaText.load(path)
    kinds = {name: {node.type for node in text.nodes.values() if node.name.startswith(f"{name}Shape")} for name in SHAPES}
    check("a changed one goes home a surface where it is one", all("nurbsSurface" in kinds[name] for name in off), kinds)
    check("and the mesh it draws where it is none", all(kinds[name] == {"mesh"} for name in ("cut", "short")), kinds)
    said = {what: next((line for line in heard if what in line), "") for what in ("as a mesh", "data of its points")}
    check("which is said, as are the knots that are true of one no more", "(cut, short, strip)" in said["as a mesh"] and said["data of its points"].startswith("9 meshes (grown, more, fewer, lower and 5 more)") and "(knot_u, knot_v)" in said["data of its points"], heard)
    fresh()
    MayaSceneImport(log_level="WARNING").import_scene(path, use_cache=False, reduce_keys=False, scene_settings=True)
    again, apart = seen(), {}
    for frame, rows in first.items():
        for name, points in rows.items():
            there = again[frame][name]
            apart[name] = max(apart.get(name, 0.0), float(np.abs(points - there).max()) if there.shape == points.shape and len(points) else 0.0 if there.shape == points.shape else float("inf"))
    check("and draws at home what it drew, as its shape key plays too", all(by < 2e-5 for by in apart.values()), apart)

    # ------------------------------------------------ every way Blender's own is switched
    fresh()
    CROSS, crowd, none, worst = 4, Surfaces(), [], {}

    def holds(degree, knots):
        """Whether Maya has a way of such knots: none said more often than its degree, a length to its
        first and to its last span (one without crashed it)."""
        return max(map(knots.count, knots)) <= degree and knots[degree - 1] < knots[degree] and knots[-degree - 1] < knots[-degree]

    for order, count, closed, ends, stops in itertools.product(range(2, 7), range(2, 8), (False, True), (False, True), (False, True)):
        if order > count:
            continue  # Blender holds its order down to its points
        case = f"order {order} of {count}{' closed' * closed}{' held' * ends}{' stops' * stops}"
        data = crowd._blank(((count, CROSS),)).copy()
        patch = data.splines[0]
        rows = np.column_stack([chance.uniform(0.0, 3.0, (count * CROSS, 3)), chance.choice([1.0, 0.7, 2.0], count * CROSS)])
        patch.points.foreach_set("co", rows.astype("f4").ravel())
        patch.order_u, patch.order_v, patch.use_cyclic_u, patch.use_endpoint_u, patch.use_bezier_u, patch.use_endpoint_v = order, 3, closed, ends, stops, True
        obj = add("each", data)
        for lap in range(2):
            data.resolution_u, data.resolution_v = 3, 1
            bpy.context.view_layer.update()
            points, said = drawn(obj), Surfaces.patches(data)
            if said is None:  # too few points for its switches: it goes as the mesh it draws
                break
            none += [] if holds(said[0].degrees[0], said[0].knots[0]) and said[0].degrees[0] == order - 1 else [(case, said[0].degrees[0], said[0].knots[0])]
            # Blender draws a way at places evenly apart over the whole of it, so many for each point.
            patch, places = data.splines[0], []
            for way, (many, round_) in enumerate(((3 * patch.point_count_u, patch.use_cyclic_u), (patch.point_count_v, False))):
                places.append(np.linspace(*said[0].domain(way), many, endpoint=not round_))
            net = np.array([said[0].at(u, v)[0] for u in places[0] for v in places[1]])
            worst[case] = max(worst.get(case, 0.0), float(np.abs(points - net).max()) if len(net) == len(points) else float(len(points) - len(net)))
            if said[0].ways is None:
                worst[case] = f"no surface of Blender's own: {said[0].knots[0]}"
                break
            data = obj.data = crowd.make("each", [(said[0], 0)])
    crowd.clear()
    check("a surface runs where Blender draws it, however it is switched, and again as it returns", len(worst) > 100 and all(not isinstance(by, str) and by < 1e-4 for by in worst.values()), {case: by for case, by in worst.items() if isinstance(by, str) or by >= 1e-4})
    check("and is one Maya has", not none, (len(none), none[:3]))

    # -------------------------------------------------------- a Blender scene's own, twice
    fresh()
    ops = bpy.ops.surface
    for name, make in (("sheet", ops.primitive_nurbs_surface_surface_add), ("can", ops.primitive_nurbs_surface_cylinder_add), ("ball", ops.primitive_nurbs_surface_sphere_add), ("tire", ops.primitive_nurbs_surface_torus_add)):
        make(location=(4.0 * len(bpy.data.objects), 0.0, 0.0), rotation=(0.2, 0.4, 0.1))
        bpy.context.object.name = bpy.context.object.data.name = name
    sheet = bpy.data.objects["sheet"].data.splines[0]
    sheet.points[5].co.z += 0.8
    sheet.points[6].co.w = 2.5
    sheet.use_endpoint_u, sheet.order_v = True, 3
    bpy.data.objects["can"].scale = (1.0, -1.4, 0.7)
    red = bpy.data.materials.new("red")
    bpy.data.objects["ball"].data.materials.append(red)
    # two patches of one object, each in a material of its own, the first in the second
    for at in range(2):
        ops.primitive_nurbs_surface_surface_add(location=(4.0 * at, 12.0, 0.0))
    for obj in bpy.data.objects:
        obj.select_set(obj.location.y > 11.0)
    bpy.ops.object.join()
    pair = bpy.context.object
    pair.name = pair.data.name = "pair"
    for material in (red, bpy.data.materials.new("blue")):
        pair.data.materials.append(material)
    pair.data.splines[0].material_index, pair.data.splines[1].material_index = 1, 0
    # a cage a person made and bends by a bone, keyed, and a rider of theirs
    said = surface((3, 3), (6, 5), rational=True)
    mesh = bpy.data.meshes.new("cape")
    mesh.from_pydata(said.points[said.own].tolist(), [], [[int(at) for at in np.searchsorted(said.own, loop)] for loop in said.faces])
    cape = add("cape", mesh)
    cape.location = (0.0, 6.0, 0.0)
    rig = add("rig", bpy.data.armatures.new("rig"))
    rig.location = cape.location
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode="EDIT")
    for name, x in (("root", -2.0), ("tip", 1.0)):
        bone = rig.data.edit_bones.new(name)
        bone.head, bone.tail = (x, 0.0, 0.0), (x, 0.0, 1.0)
    bpy.ops.object.mode_set(mode="OBJECT")
    for name, share in (("root", lambda x: float(np.clip(0.5 - x / 4.0, 0.0, 1.0))), ("tip", lambda x: float(np.clip(0.5 + x / 4.0, 0.0, 1.0)))):
        group = cape.vertex_groups.new(name=name)
        for vertex in mesh.vertices:
            group.add([vertex.index], share(vertex.co.x), "REPLACE")
    skin = cape.modifiers.new("skin", "ARMATURE")
    skin.object = rig
    NurbsCage.dress(cape, said)
    tip = rig.pose.bones["tip"]
    tip.rotation_mode = "XYZ"
    for frame, angle in ((1, 0.0), (10, 0.9)):
        tip.rotation_euler.y = angle
        tip.keyframe_insert("rotation_euler", index=1, frame=frame)

    def shown():
        out = {}
        for frame in (1, 6, 10):
            bpy.context.scene.frame_set(frame)
            out[frame] = {name: drawn(bpy.data.objects[name]) for name in ("sheet", "can", "ball", "tire", "pair", "cape") if name in bpy.data.objects}
        return out

    def words(name):
        """What a surface is made with, as compared: its points are held by what it draws."""
        obj = bpy.data.objects[name]
        if obj.type != "SURFACE":
            degrees, cyclic, counts, knots, _weights = NurbsCage.shape(obj)
            return obj.type, degrees, cyclic, counts, [np.round(row, 5).tolist() for row in knots], [m.type for m in obj.modifiers]
        switches = [f"{switch}_{letter}" for switch in ("order", "use_cyclic", "use_endpoint", "use_bezier", "point_count") for letter in "uv"]
        worn = [obj.data.materials[patch.material_index].name if obj.data.materials else None for patch in obj.data.splines]
        return obj.type, [[getattr(patch, switch) for switch in switches] for patch in obj.data.splines], worn

    first, was = shown(), {name: words(name) for name in ("sheet", "can", "ball", "tire", "pair", "cape")}
    check("each surface is there to send", {name: row[0] for name, row in was.items()} == {"sheet": "SURFACE", "can": "SURFACE", "ball": "SURFACE", "tire": "SURFACE", "pair": "SURFACE", "cape": "MESH"}, was)
    bpy.data.objects["can"].data.splines[0].use_smooth = False
    said = [line for line in LeftOut(bpy.context.scene, bpy.data.objects).sentences() if "surface" in line]
    check("one drawn faceted is said to land smooth", len(said) == 1 and "can" in said[0] and "sheet" not in said[0], said)
    bpy.data.objects["can"].data.splines[0].use_smooth = True
    for lap in (1, 2):
        path = os.path.join(tmp, f"lap{lap}.ma")
        MayaBridge().write_transfer(path)
        text = ptk.MaText.load(path)
        kinds = sorted(node.name for node in text.nodes.values() if node.type == "nurbsSurface" and "intermediateObject" not in node.values)
        check(f"lap {lap}: each is a surface of the file, and none a mesh", len(kinds) == 7 and not [node.name for node in text.nodes.values() if node.type == "mesh"], (kinds, [node.name for node in text.nodes.values() if node.type == "mesh"]))
        check(f"lap {lap}: what bends the cage is a skin of it", [node.type for node in text.nodes.values() if node.type == "skinCluster"] == ["skinCluster"], "")
        fresh()
        MayaSceneImport(log_level="WARNING").import_scene(path, use_cache=False, reduce_keys=False, scene_settings=True)
        now = {name: words(name) if name in bpy.data.objects else None for name in was}
        # Blender's own has the knots of a way that comes round, or stops at its ends, by a switch: the way is the same.
        check(f"lap {lap}: each is back what it was", now == was, {name: (was[name], row) for name, row in now.items() if row != was[name]})
        again, apart = shown(), {}
        for frame, rows in first.items():
            for name, points in rows.items():
                there = again[frame].get(name)
                apart[name] = max(apart.get(name, 0.0), float(np.abs(points - there).max()) if there is not None and there.shape == points.shape else float("inf"))
        check(f"lap {lap}: and draws what it did, as its bone turns too", all(by < 2e-5 for by in apart.values()), apart)
except Exception:  # noqa: BLE001 -- the test's own report
    lines.append("FAIL raised -- " + " | ".join(traceback.format_exc().splitlines()))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\n".join(lines))
print(f"\n===RESULT: {'PASS' if lines and not any(line.startswith('FAIL') for line in lines) else 'FAIL'}===", flush=True)
