"""``EditUtils.straighten_topology`` on live meshes, headless.
Run: blender --background --factory-startup --python blendertk/tests/test_straighten_topology.py

The geometry itself is pythontk's (``test_quad_flow``): here, what Blender adds -- modes,
selections, transforms, shape keys, undo -- mirroring mayatk's test of the same name.
"""

import math
import os
import sys
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
MONO = os.path.dirname(REPO)
for p in (REPO, os.path.join(MONO, "pythontk")):
    if p not in sys.path:
        sys.path.insert(0, p)

lines = []
SIDES = 12


def check(name, cond, detail=""):
    lines.append(
        f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail else ''}"
    )


try:
    import bmesh
    import bpy
    import numpy as np
    from mathutils import Euler, Matrix

    import blendertk as btk

    def reset():
        if bpy.context.object and bpy.context.object.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        bpy.ops.object.select_all(action="SELECT")
        bpy.ops.object.delete()

    def pipe(spins=(0, 0, 0, 20, 40, 60, 80)):
        """An open pipe up Z, each loop turned by so many degrees."""
        verts = [
            (math.cos(math.radians(30 * j + s)), math.sin(math.radians(30 * j + s)), i)
            for i, s in enumerate(spins)
            for j in range(SIDES)
        ]
        faces = [
            (
                i * SIDES + j,
                i * SIDES + (j + 1) % SIDES,
                (i + 1) * SIDES + (j + 1) % SIDES,
                (i + 1) * SIDES + j,
            )
            for i in range(len(spins) - 1)
            for j in range(SIDES)
        ]
        mesh = bpy.data.meshes.new("pipe")
        mesh.from_pydata(verts, [], faces)
        o = bpy.data.objects.new("pipe", mesh)
        bpy.context.collection.objects.link(o)
        bpy.ops.object.select_all(action="DESELECT")
        o.select_set(True)
        bpy.context.view_layer.objects.active = o
        bpy.context.view_layer.update()
        return o

    def points(o):
        if o.mode == "EDIT":
            return np.array([v.co[:] for v in bmesh.from_edit_mesh(o.data).verts])
        return np.array([v.co[:] for v in o.data.vertices])

    def spread(x):
        """How far the pipe's loops stand from one another round its axis."""
        x = np.asarray(x).reshape(-1, SIDES, 3)[:, :, :2]
        return float(np.abs(x - x[:1]).max())

    reset()
    o = pipe()
    results = btk.EditUtils.straighten_topology()
    result = results[o]
    check(
        "a twisted pipe is one tube",
        (result.tubes, result.panels, result.left) == (1, 0, []),
    )
    check("its twist is told", abs(result.twist - 80) < 1e-3, result.twist)
    check("its loops line up", spread(points(o)) < 1e-4, spread(points(o)))
    straight = points(o)

    o = pipe()
    o.matrix_world = (
        Matrix.Translation((5, 6, 7))
        @ Euler((0.5, 0.7, 0.9)).to_matrix().to_4x4()
        @ Matrix.Scale(2, 4)
    )
    bpy.context.view_layer.update()
    btk.EditUtils.straighten_topology([o])
    check(
        "a moved, turned and scaled one is read as it stands",
        np.abs(points(o) - straight).max() < 1e-4,
    )

    # --- Edit Mode: the selection
    def edit(o, mode, picked):
        bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.mesh.select_mode(type=mode)
        bpy.ops.mesh.select_all(action="DESELECT")
        bm = bmesh.from_edit_mesh(o.data)
        items = bm.faces if mode == "FACE" else bm.verts
        items.ensure_lookup_table()
        for i in picked:
            items[i].select_set(True)
        bm.select_flush_mode()
        bmesh.update_edit_mesh(o.data)

    reset()
    o = pipe((0, 0, 0, 35, 40, 60, 80))
    edit(o, "VERT", range(3 * SIDES, 4 * SIDES))
    result = btk.EditUtils.straighten_topology()[o]
    check("selected vertices alone move", {v // SIDES for v in result.moved} == {3})
    check(
        "... and stay in Edit Mode, selected",
        o.mode == "EDIT"
        and sum(v.select for v in bmesh.from_edit_mesh(o.data).verts) == SIDES,
    )
    x = points(o)[3 * SIDES]
    check(
        "... halfway between their neighbors",
        abs(math.degrees(math.atan2(x[1], x[0])) - 20) < 1e-3,
    )

    reset()
    o = pipe((0, 0, 0, 35, 45, 60, 95))
    edit(o, "FACE", range(2 * SIDES, 5 * SIDES))
    result = btk.EditUtils.straighten_topology()[o]
    check(
        "selected faces hold their border", {v // SIDES for v in result.moved} == {3, 4}
    )

    reset()
    o = pipe()
    edit(o, "VERT", ())
    btk.EditUtils.straighten_topology()
    check("nothing picked in Edit Mode: the whole mesh", spread(points(o)) < 1e-4)

    # --- shape keys move with their mesh
    reset()
    o = pipe()
    o.shape_key_add(name="Basis")
    key = o.shape_key_add(name="Lift")
    for d in key.data:
        d.co.z += 1
    btk.EditUtils.straighten_topology([o])
    basis, lift = (
        np.array([d.co[:] for d in k.data]) for k in o.data.shape_keys.key_blocks
    )
    check("a shape key's basis runs straight", spread(basis) < 1e-4, spread(basis))
    check(
        "... and its shapes keep what they add",
        np.abs(lift - basis - (0, 0, 1)).max() < 1e-4,
    )

    # --- options
    reset()
    o = pipe()
    before = points(o)
    btk.EditUtils.straighten_topology([o], turn="neither")
    ends = np.r_[0:SIDES, 6 * SIDES : 7 * SIDES]
    check(
        "neither end turns when so asked", np.abs(points(o) - before)[ends].max() < 1e-6
    )
    o = pipe((0,) * 7)
    for v in o.data.vertices[SIDES : 2 * SIDES]:
        v.co = (v.co.x, v.co.y * 0.95, 1.6)
    btk.EditUtils.straighten_topology([o], circularize=0.1, spacing=1)
    x = points(o).reshape(7, SIDES, 3)
    check(
        "near-circles are rounded",
        np.ptp(np.linalg.norm(x[:, :, :2], axis=2), axis=1).max() < 1e-3,
    )
    check("loops are spaced evenly", np.abs(np.diff(x[:, 0, 2]) - 1).max() < 0.01)

    # --- several objects
    reset()
    a, b = pipe(), pipe()
    a.select_set(True)
    before = points(b)
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.context.tool_settings.mesh_select_mode = (False, False, True)
    for o in (a, b):
        mesh = bmesh.from_edit_mesh(o.data)
        for f in mesh.faces:
            f.select_set(o is a)
        bmesh.update_edit_mesh(o.data)
    results = btk.EditUtils.straighten_topology()
    check(
        "in Edit Mode a mesh with nothing picked beside one with a pick is left alone",
        spread(points(a)) < 1e-3
        and np.abs(points(b) - before).max() < 1e-6
        and list(results) == [a],
    )
    bpy.ops.object.mode_set(mode="OBJECT")

    reset()
    a = pipe()
    bpy.ops.object.mode_set(mode="EDIT")
    mesh = bmesh.from_edit_mesh(a.data)
    before = points(a)
    for f in mesh.faces:
        f.select_set(False)
    for f in mesh.faces[4 * SIDES :]:
        f.hide_set(True)
    bmesh.update_edit_mesh(a.data)
    btk.EditUtils.straighten_topology()
    moved = np.flatnonzero(np.linalg.norm(points(a) - before, axis=1) > 1e-6)
    check(
        "hidden faces are left alone",
        len(moved) and moved.max() < 4 * SIDES,
        moved.tolist(),
    )
    bpy.ops.object.mode_set(mode="OBJECT")

    reset()
    alone, shared = pipe(), pipe()
    for v, w in zip(alone.data.vertices, shared.data.vertices):
        if SIDES <= v.index < 2 * SIDES:
            v.co.z = w.co.z = 1.6
    copies = [bpy.data.objects.new(f"copy{i}", shared.data) for i in range(2)]
    for o in copies:
        bpy.context.collection.objects.link(o)
    btk.EditUtils.straighten_topology([alone], spacing=0.5)
    results = btk.EditUtils.straighten_topology([shared, *copies], spacing=0.5)
    check(
        "a mesh several objects share is worked on once",
        np.abs(points(alone) - points(shared)).max() < 1e-5
        and len(results) == 3
        and len({id(r) for r in results.values()}) == 1,
    )

    # --- one undo step
    reset()
    o = pipe()
    bpy.ops.ed.undo_push(message="made")
    btk.EditUtils.straighten_topology([o])
    bpy.ops.ed.undo()
    check("one undo step puts it back", spread(points(bpy.data.objects["pipe"])) > 0.5)

    # --- a mesh made of triangles that were quads
    reset()
    o = pipe()
    mesh = bmesh.new()
    mesh.from_mesh(o.data)
    bmesh.ops.triangulate(mesh, faces=mesh.faces[:])
    mesh.to_mesh(o.data)
    mesh.free()
    (result,) = btk.EditUtils.straighten_topology([o]).values()
    # Which edge of a leaning quad was the cut is lost: the straighter one runs lengthwise, so a
    # vertex may line up with its neighbor's neighbor.
    x = points(o)
    angles = np.degrees(np.arctan2(x[:, 1], x[:, 0]))
    off = (angles - angles[0] + 180 / SIDES) % (360 / SIDES) - 180 / SIDES
    check(
        "a triangulated pipe lines up loop to loop",
        (result.tubes, result.left) == (1, []) and np.abs(off).max() < 1e-3,
        np.abs(off).max(),
    )

    # --- poles: neither a tube nor a panel holds the whole mesh
    reset()
    bpy.ops.mesh.primitive_cube_add()
    o = bpy.context.active_object
    mesh = bmesh.new()
    mesh.from_mesh(o.data)
    bmesh.ops.subdivide_edges(mesh, edges=mesh.edges[:], cuts=7, use_grid_fill=True)
    rng = np.random.default_rng(4)
    for v in mesh.verts:
        place = np.array(v.co) / np.linalg.norm(v.co) + rng.uniform(-0.04, 0.04, 3)
        v.co = place / np.linalg.norm(place)
    mesh.to_mesh(o.data)
    mesh.free()

    def total():
        x = points(o)
        return sum(
            np.linalg.norm(x[e.vertices[0]] - x[e.vertices[1]]) for e in o.data.edges
        )

    before = total()
    (result,) = btk.EditUtils.straighten_topology([o]).values()
    check(
        "a ball with poles runs straight",
        result.crossings > 300 and total() < 0.99 * before,
        (result.crossings, before, total()),
    )
    check("... and stays a ball", np.linalg.norm(points(o), axis=1).min() > 0.97)

    # --- nothing to act on
    reset()
    check("nothing selected: []", btk.EditUtils.straighten_topology() == [])
    bpy.ops.mesh.primitive_ico_sphere_add()
    refused = []
    for kwargs in ({}, {"turn": "left"}):
        try:
            btk.EditUtils.straighten_topology([bpy.context.active_object], **kwargs)
        except ValueError as error:
            refused.append(str(error))
    check(
        "a mesh of triangles, and an unknown end, are refused in words",
        len(refused) == 2,
        refused,
    )

except Exception as e:
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())

ok = all(ln.startswith("OK") for ln in lines)
print("\n===STRAIGHTEN-TOPOLOGY===")
print("\n".join(lines))
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
