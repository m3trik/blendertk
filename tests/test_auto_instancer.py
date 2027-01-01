"""blendertk.core_utils.auto_instancer headless test — geometric duplicate discovery,
instancing (shared datablocks), assembly separate/reassemble, remainder combine.
Mirrors mayatk's synthetic auto_instancer test cases (leaf/rotated/scaled/material/
scene-match/canonicalize/production-safety).
Run: blender --background --factory-startup --python blendertk/tests/test_auto_instancer.py
"""
import sys, os, traceback

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)            # blendertk/
MONO = os.path.dirname(REPO)           # _scripts/
for p in (REPO, os.path.join(MONO, "pythontk")):
    if p not in sys.path:
        sys.path.insert(0, p)

lines = []
def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail else ''}")

try:
    import bpy
    import numpy as np
    from collections import Counter
    from mathutils import Euler, Matrix, Vector
    import blendertk as btk
    from blendertk.core_utils.auto_instancer._auto_instancer import AutoInstancer
    from blendertk.core_utils.auto_instancer.assembly_reconstructor import (
        AssemblyReconstructor,
        ASSEMBLY_TAG_ATTR,
    )
    from blendertk.core_utils.auto_instancer.geometry_matcher import GeometryMatcher

    def reset():
        bpy.ops.object.select_all(action="DESELECT")
        for o in list(bpy.data.objects):
            bpy.data.objects.remove(o, do_unlink=True)
        for me in list(bpy.data.meshes):
            if me.users == 0:
                bpy.data.meshes.remove(me)
        for m in list(bpy.data.materials):
            if m.users == 0:
                bpy.data.materials.remove(m)

    def wedge(name, loc, bake=None):
        """Asymmetric mesh (cube with one vertex pulled) — defeats symmetry
        shortcuts so rotated copies exercise the robust PCA path."""
        bpy.ops.mesh.primitive_cube_add(location=(0, 0, 0))
        o = bpy.context.active_object
        o.name = name
        o.data.name = name
        o.data.vertices[0].co = Vector((-2.5, -1.7, -3.1))
        if bake is not None:
            o.data.transform(bake)
        o.location = loc
        bpy.context.view_layer.update()
        return o

    def cube(name, loc, size=2.0, mat=None):
        bpy.ops.mesh.primitive_cube_add(location=loc, size=size)
        o = bpy.context.active_object
        o.name = name
        o.data.name = name
        if mat is not None:
            o.data.materials.append(mat)
        bpy.context.view_layer.update()
        return o

    def sphere(name, loc, mat=None):
        bpy.ops.mesh.primitive_uv_sphere_add(location=loc)
        o = bpy.context.active_object
        o.name = name
        o.data.name = name
        if mat is not None:
            o.data.materials.append(mat)
        bpy.context.view_layer.update()
        return o

    def cone(name, loc, mat=None):
        bpy.ops.mesh.primitive_cone_add(location=loc, vertices=8)
        o = bpy.context.active_object
        o.name = name
        o.data.name = name
        if mat is not None:
            o.data.materials.append(mat)
        bpy.context.view_layer.update()
        return o

    def world_verts(o):
        me = o.data
        n = len(me.vertices)
        buf = np.empty(n * 3, dtype=np.float32)
        me.vertices.foreach_get("co", buf)
        pts = buf.astype(np.float64).reshape(-1, 3)
        w = np.array(o.matrix_world, dtype=float)
        return pts @ w[:3, :3].T + w[:3, 3]

    def max_nn(a, b):
        d = np.linalg.norm(a[:, None, :] - b[None, :, :], axis=2)
        return float(d.min(axis=1).max())

    # ------------------------------------------------------------- 1. leaf instancing (identical copies)
    reset()
    a = wedge("W1", (0, 0, 0))
    b = wedge("W2", (5, 0, 0))
    c = wedge("W3", (0, 7, 0))
    before = {o.name: world_verts(o) for o in (a, b, c)}
    created = btk.AutoInstancer.run_once([a, b, c], combine_non_instanced=False, verbose=False)
    check("leaf: run returned 3 (proto + 2)", len(created) == 3, f"n={len(created)}")
    users = Counter(o.data.name for o in bpy.data.objects if o.type == "MESH")
    check("leaf: one shared datablock x3", sorted(users.values()) == [3], f"{dict(users)}")
    worst = max(max_nn(world_verts(o), before[o.name]) for o in (a, b, c))
    check("leaf: world geometry preserved", worst < 1e-4, f"worst={worst:.6f}")

    # ------------------------------------------------------------- 2. baked-rotation copy (rel transform)
    reset()
    rot = Matrix.Rotation(0.7, 4, Vector((0.3, 1.0, 0.2)).normalized())
    a = wedge("R1", (0, 0, 0))
    b = wedge("R2", (6, 2, 1), bake=rot)
    before = {o.name: world_verts(o) for o in (a, b)}
    created = btk.AutoInstancer.run_once([a, b], combine_non_instanced=False, verbose=False)
    users = Counter(o.data.name for o in bpy.data.objects if o.type == "MESH")
    check("rotated: instanced", sorted(users.values()) == [2], f"{dict(users)}")
    worst = max(max_nn(world_verts(o), before[o.name]) for o in (a, b))
    check("rotated: rel transform places geometry correctly", worst < 0.01,
          f"worst={worst:.5f}")

    # ------------------------------------------------------------- 3. baked-scale copy (scale_tolerance)
    reset()
    a = wedge("S1", (0, 0, 0))
    b = wedge("S2", (8, 0, 0), bake=Matrix.Scale(0.6, 4))
    before = {o.name: world_verts(o) for o in (a, b)}
    # strict mode keeps them distinct...
    btk.AutoInstancer.run_once([a, b], combine_non_instanced=False, verbose=False)
    users = Counter(o.data.name for o in bpy.data.objects if o.type == "MESH")
    check("scaled: strict mode keeps distinct", sorted(users.values()) == [1, 1],
          f"{dict(users)}")
    # ...scale mode instances with the scale on the transform
    created = btk.AutoInstancer.run_once(
        [a, b], scale_tolerance=1.0, combine_non_instanced=False, verbose=False
    )
    users = Counter(o.data.name for o in bpy.data.objects if o.type == "MESH")
    check("scaled: scale_tolerance=1 instances", sorted(users.values()) == [2],
          f"{dict(users)}")
    worst = max(max_nn(world_verts(o), before[o.name]) for o in (a, b))
    check("scaled: world geometry preserved (scale on transform)", worst < 0.01,
          f"worst={worst:.5f}")

    # ------------------------------------------------------------- 4. material gate
    reset()
    mat_a = bpy.data.materials.new("MatA")
    mat_b = bpy.data.materials.new("MatB")
    a = cube("M1", (0, 0, 0), mat=mat_a)
    b = cube("M2", (5, 0, 0), mat=mat_b)
    btk.AutoInstancer.run_once([a, b], combine_non_instanced=False, verbose=False)
    users = Counter(o.data.name for o in bpy.data.objects if o.type == "MESH")
    check("materials: require_same_material blocks", sorted(users.values()) == [1, 1],
          f"{dict(users)}")
    btk.AutoInstancer.run_once(
        [a, b], require_same_material=False, combine_non_instanced=False, verbose=False
    )
    users = Counter(o.data.name for o in bpy.data.objects if o.type == "MESH")
    check("materials: require_same_material=False instances",
          sorted(users.values()) == [2], f"{dict(users)}")

    # ------------------------------------------------------------- 5. combined-mesh scene match
    # (mirror of mayatk's test_auto_instancer_scene: 3 cubes + 2 spheres +
    # 2 cones joined into one mesh; separate_combined must recover them and
    # instance each family; positions must survive.)
    reset()
    mat_a = bpy.data.materials.new("MatA")
    mat_b = bpy.data.materials.new("MatB")
    sources = [
        cube("c0", (0, 0, 0), mat=mat_a),
        cube("c1", (10, 0, 0), mat=mat_a),
        cube("c2", (20, 0, 0), mat=mat_a),
        sphere("s0", (0, 0, 10), mat=mat_b),
        sphere("s1", (10, 0, 10), mat=mat_b),
        cone("k0", (0, 0, 20), mat=mat_a),
        cone("k1", (10, 0, 20), mat=mat_a),
    ]
    expected_centers = [np.array(o.location) for o in sources]
    with bpy.context.temp_override(
        active_object=sources[0],
        selected_objects=sources,
        selected_editable_objects=sources,
    ):
        bpy.ops.object.join()
    combined = sources[0]
    combined.name = "original_combined_mesh"
    created = btk.AutoInstancer.run_once(
        [combined],
        separate_combined=True,
        combine_assemblies=False,
        require_same_material=False,
        tolerance=0.1,
        is_static=False,
        verbose=False,
    )
    mesh_objs = [o for o in bpy.data.objects if o.type == "MESH"]
    users = Counter(o.data.name for o in mesh_objs)
    check("scene: 7 mesh objects out", len(mesh_objs) == 7, f"n={len(mesh_objs)}")
    check("scene: family sharing [2,2,3]", sorted(users.values()) == [2, 2, 3],
          f"{dict(users)}")
    # every expected center is occupied by some produced object (bbox center)
    def bbox_center(o):
        w = world_verts(o)
        return (w.min(axis=0) + w.max(axis=0)) / 2.0
    centers = [bbox_center(o) for o in mesh_objs]
    worst_center = max(
        min(np.linalg.norm(c - e) for c in centers) for e in expected_centers
    )
    check("scene: placements preserved", worst_center < 0.5, f"worst={worst_center:.3f}")

    # ------------------------------------------------------------- 6. remainder combine (defaults)
    reset()
    mat_a = bpy.data.materials.new("MatA")
    mat_b = bpy.data.materials.new("MatB")
    s0 = sphere("sp0", (0, 0, 0), mat=mat_a)      # ~960 fan tris: above micro
    s1 = sphere("sp1", (6, 0, 0), mat=mat_a)
    u0 = cube("u0", (0, 10, 0), size=1.0, mat=mat_a)   # unique micro leftovers
    u1 = cube("u1", (5, 10, 0), size=1.5, mat=mat_a)
    u2 = cube("u2", (10, 10, 0), size=2.5, mat=mat_b)
    created = btk.AutoInstancer.run_once([s0, s1, u0, u1, u2], verbose=False)
    users = Counter(o.data.name for o in bpy.data.objects if o.type == "MESH")
    sphere_shared = 2 in users.values()
    check("remainder: spheres instanced", sphere_shared, f"{dict(users)}")
    mesh_objs = [o for o in bpy.data.objects if o.type == "MESH"]
    # 2 spheres + one combined mesh per material (MatA leftovers joined, MatB alone)
    check("remainder: leftovers merged per material", len(mesh_objs) == 4,
          f"n={len(mesh_objs)} ({[o.name for o in mesh_objs]})")

    # ------------------------------------------------------------- 6b. combine_assemblies=True (slot default path)
    # Two copies of a 2-part unit joined into one mesh; separate_combined
    # with assembly combining ON must rebuild each copy as ONE combined
    # mesh and instance the two copies against each other.
    reset()
    parts = []
    for x in (0.0, 12.0):
        body = cube(f"body{int(x)}", (x, 0, 0), size=2.0)
        knob = cone(f"knob{int(x)}", (x, 0, 1.2))
        parts += [body, knob]
    with bpy.context.temp_override(
        active_object=parts[0],
        selected_objects=parts,
        selected_editable_objects=parts,
    ):
        bpy.ops.object.join()
    combined = parts[0]
    combined.name = "fused_units"
    created = btk.AutoInstancer.run_once(
        [combined],
        separate_combined=True,
        combine_assemblies=True,
        combine_non_instanced=False,
        require_same_material=False,
        verbose=False,
    )
    mesh_objs = [o for o in bpy.data.objects if o.type == "MESH"]
    users = Counter(o.data.name for o in mesh_objs)
    check("assemblies: two combined copies share one datablock",
          sorted(users.values()) == [2], f"{dict(users)}")
    check("assemblies: no leftover assembly empties",
          not [o for o in bpy.data.objects if o.get(ASSEMBLY_TAG_ATTR)],
          f"{[o.name for o in bpy.data.objects]}")

    # ------------------------------------------------------------- 6c. hierarchy mode (chk006 path)
    reset()
    def unit(tag, loc):
        bpy.ops.object.empty_add(location=loc)
        root = bpy.context.active_object
        root.name = f"grp_{tag}"
        a = cube(f"ca_{tag}", (loc[0], loc[1], loc[2] + 1.5))
        b = cone(f"cb_{tag}", (loc[0] + 1.5, loc[1], loc[2]))
        for child in (a, b):
            w = child.matrix_world.copy()
            child.parent = root
            child.matrix_world = w
        bpy.context.view_layer.update()
        return root, a, b

    r1, a1, b1 = unit("one", (0, 0, 0))
    r2, a2, b2 = unit("two", (15, 0, 0))
    created = btk.AutoInstancer.run_once(
        [r1, a1, b1, r2, a2, b2],
        check_hierarchy=True,
        combine_non_instanced=False,
        verbose=False,
    )
    mesh_objs = [o for o in bpy.data.objects if o.type == "MESH"]
    users = Counter(o.data.name for o in mesh_objs)
    check("hierarchy: child meshes instanced across copies",
          sorted(users.values()) == [2, 2], f"{dict(users)}")
    roots = [o.name for o in bpy.data.objects if o.type == "EMPTY"]
    check("hierarchy: both roots survive (one replaced by linked copy)",
          sorted(roots) == ["grp_one", "grp_two"], f"{roots}")

    # ------------------------------------------------------------- 6d. leaf rel-correction preserves member children
    reset()
    rot = Matrix.Rotation(0.7, 4, Vector((0.3, 1.0, 0.2)).normalized())
    a = wedge("C1", (0, 0, 0))
    b = wedge("C2", (6, 2, 1), bake=rot)  # baked copy -> rel != None
    bpy.ops.object.empty_add(location=(6, 2, 4))
    deco = bpy.context.active_object
    deco.name = "decoration"
    w = deco.matrix_world.copy()
    deco.parent = b
    deco.matrix_world = w
    bpy.context.view_layer.update()
    deco_world_before = np.array(deco.matrix_world)
    btk.AutoInstancer.run_once([a, b], combine_non_instanced=False, verbose=False)
    bpy.context.view_layer.update()
    check("children: member's child keeps world pose through rel fold",
          np.allclose(np.array(deco.matrix_world), deco_world_before, atol=1e-5),
          f"delta={np.abs(np.array(deco.matrix_world) - deco_world_before).max():.6f}")
    check("children: child still parented to the converted member",
          deco.parent is not None and deco.parent.name == "C2")

    # ------------------------------------------------------------- 6e. a copy keeps its children and gets none
    reset()
    a, b, c = wedge("P1", (0, 0, 0)), wedge("P2", (8, 0, 0)), wedge("P3", (16, 0, 0))
    for parent, height in ((a, 3), (a, 5), (b, 3)):
        tag = cube(f"tag_{parent.name}_{height}", (0, 0, height), size=0.5)
        tag.parent = parent
    bpy.context.view_layer.update()
    held = {o.name: sorted(child.name for child in o.children) for o in (a, b, c)}
    count = len(bpy.data.objects)
    for run in ("a run", "a repeat"):
        btk.AutoInstancer.run_once([a, b, c], combine_non_instanced=False, verbose=False)
        check(f"children: {run} gives a copy none of the prototype's",
              a.data == b.data == c.data and len(bpy.data.objects) == count
              and held == {o.name: sorted(child.name for child in o.children) for o in (a, b, c)},
              f"{[(o.name, [child.name for child in o.children]) for o in (a, b, c)]}")

    # ------------------------------------------------------------- 6f. remainder combine spares converted members' children
    reset()
    mat_a = bpy.data.materials.new("MatA")
    s0 = sphere("rs0", (0, 0, 0), mat=mat_a)
    s1 = sphere("rs1", (6, 0, 0), mat=mat_a)
    child = cube("keep_me", (6, 0, 2), size=0.8, mat=mat_a)
    wc = child.matrix_world.copy()
    child.parent = s1
    child.matrix_world = wc
    loose = cube("loose", (0, 6, 0), size=1.2, mat=mat_a)
    loose2 = cube("loose2", (3, 6, 0), size=1.7, mat=mat_a)
    bpy.context.view_layer.update()
    btk.AutoInstancer.run_once([s0, s1, child, loose, loose2], verbose=False)
    still = bpy.data.objects.get("keep_me")
    check("remainder: converted member's child survives the combine",
          still is not None and still.parent is not None
          and still.parent.name == "rs1",
          f"alive={still is not None}")

    # ------------------------------------------------------------- 6g. combine preserves children of joined-away sources
    reset()
    mat_a = bpy.data.materials.new("MatA")
    l0 = cube("j0", (0, 0, 0), size=1.0, mat=mat_a)
    l1 = cube("j1", (4, 0, 0), size=1.6, mat=mat_a)
    bpy.ops.object.empty_add(location=(4, 0, 2))  # non-mesh: never a combine candidate
    orphanable = bpy.context.active_object
    orphanable.name = "orphanable"
    wo = orphanable.matrix_world.copy()
    orphanable.parent = l1
    orphanable.matrix_world = wo
    bpy.context.view_layer.update()
    world_before = np.array(orphanable.matrix_world)
    # No instancing possible (unique sizes) -> both cubes go to the combine;
    # l1 is joined away and its Empty child must keep its world pose.
    btk.AutoInstancer.run_once([l0, l1], verbose=False)
    bpy.context.view_layer.update()
    still = bpy.data.objects.get("orphanable")
    check("join: child of joined-away source survives with world pose",
          still is not None
          and np.allclose(np.array(still.matrix_world), world_before, atol=1e-5),
          f"alive={still is not None}")

    # ------------------------------------------------------------- 6h. degenerate (zero-scale) object doesn't abort the run
    reset()
    a = wedge("Z1", (0, 0, 0))
    b = wedge("Z2", (5, 0, 0))
    flat = cube("flat", (0, 8, 0))
    flat.scale = (1.0, 1.0, 0.0)  # singular matrix_world
    bpy.context.view_layer.update()
    created = btk.AutoInstancer.run_once(
        [a, b, flat],
        separate_combined=True,
        combine_non_instanced=False,
        verbose=False,
    )
    users = Counter(o.data.name for o in bpy.data.objects if o.type == "MESH")
    check("degenerate: zero-scale object skipped, run completes",
          users.get("Z1", 0) == 2 or users.get("Z2", 0) == 2, f"{dict(users)}")

    # ------------------------------------------------------------- 6i. zero-vertex meshes in hierarchy mode (no crash)
    reset()
    def empty_mesh_unit(tag, loc):
        bpy.ops.object.empty_add(location=loc)
        root = bpy.context.active_object
        root.name = f"em_{tag}"
        placeholder = bpy.data.objects.new(f"ph_{tag}", bpy.data.meshes.new(f"ph_{tag}"))
        bpy.context.scene.collection.objects.link(placeholder)
        real = cube(f"real_{tag}", (loc[0], loc[1], loc[2] + 1.5))
        for child in (placeholder, real):
            w = child.matrix_world.copy()
            child.parent = root
            child.matrix_world = w
        bpy.context.view_layer.update()
        return root

    empty_mesh_unit("a", (0, 0, 0))
    empty_mesh_unit("b", (10, 0, 0))
    objs = list(bpy.data.objects)
    created = btk.AutoInstancer.run_once(
        objs, check_hierarchy=True, combine_non_instanced=False, verbose=False
    )
    users = Counter(
        o.data.name for o in bpy.data.objects
        if o.type == "MESH" and len(o.data.vertices)
    )
    check("empty-mesh: hierarchy run completes and instances real children",
          sorted(users.values()) == [2], f"{dict(users)}")

    # ------------------------------------------------------------- 6j. second leaf pass (separate + combine_assemblies=False)
    reset()
    parts = []
    for x in (0.0, 12.0):  # two copies of type A: body + knob
        parts.append(cube(f"Abody{int(x)}", (x, 0, 0), size=2.0))
        parts.append(cone(f"Aknob{int(x)}", (x, 0, 1.2)))
    for x in (24.0, 36.0):  # two copies of type B: body + knob + extra
        parts.append(cube(f"Bbody{int(x)}", (x, 0, 0), size=2.0))
        parts.append(cone(f"Bknob{int(x)}", (x, 0, 1.2)))
        parts.append(cube(f"Bextra{int(x)}", (x, 0, -1.4), size=0.8))
    with bpy.context.temp_override(
        active_object=parts[0],
        selected_objects=parts,
        selected_editable_objects=parts,
    ):
        bpy.ops.object.join()
    fused = parts[0]
    fused.name = "two_types"
    created = btk.AutoInstancer.run_once(
        [fused],
        separate_combined=True,
        combine_assemblies=False,
        combine_non_instanced=False,
        require_same_material=False,
        verbose=False,
    )
    empties = [o for o in bpy.data.objects if o.get(ASSEMBLY_TAG_ATTR)]
    check("second pass: 4 tagged assembly groups", len(empties) == 4,
          f"n={len(empties)}")
    users = Counter(o.data.name for o in bpy.data.objects if o.type == "MESH")
    # The shared body geometry must be shared ACROSS the A and B types
    # (the second leaf pass pairs B's parts against A's datablocks).
    check("second pass: cross-type body sharing (some datablock >= 4 users)",
          any(v >= 4 for v in users.values()), f"{dict(users)}")

    # ------------------------------------------------------------- 7. canonicalize preserves custom normals
    reset()
    a = wedge("N1", (0, 0, 0), bake=Matrix.Rotation(0.9, 4, "Z"))
    me = a.data
    skew = []
    for _ in me.loops:
        skew.append(Vector((0.3, 0.4, 0.87)).normalized())
    me.normals_split_custom_set(skew)
    check("normals: custom normals set", me.has_custom_normals)

    before = btk.Components.get_surface_check(a)
    matcher = GeometryMatcher(verbose=False)
    recon = AssemblyReconstructor(matcher=matcher, verbose=False)
    recon.canonicalize_transform(a)
    report = btk.Components.compare_surface(a, before)
    check("normals: world shading preserved through canonicalize", report.ok, report)
    rot_changed = a.matrix_world.to_quaternion().angle > 1e-3
    check("normals: canonicalize actually rotated the transform", rot_changed)

    # ------------------------------------------------------------- 8. production safety
    reset()
    a = cube("P1", (0, 0, 0))
    b = cube("P2", (5, 0, 0))
    bpy.ops.object.camera_add(location=(0, -10, 0))
    cam = bpy.context.active_object
    bpy.ops.object.empty_add(location=(3, 3, 3))
    empty = bpy.context.active_object
    bpy.ops.object.light_add(location=(0, 0, 10))
    light = bpy.context.active_object
    bpy.ops.object.select_all(action="DESELECT")  # empty selection -> scene-wide fallback
    inst = AutoInstancer(combine_non_instanced=False, verbose=False)
    flag_before = inst.check_hierarchy
    created = inst.run(None)  # scene-wide fallback
    check("safety: cubes instanced scene-wide",
          a.data.name == b.data.name, f"{a.data.name} vs {b.data.name}")
    survivors = {o.name for o in bpy.data.objects}
    check("safety: camera/empty/light untouched",
          {cam.name, empty.name, light.name} <= survivors, f"{sorted(survivors)}")
    check("safety: run() does not mutate config",
          inst.check_hierarchy == flag_before)
    # second run is a stable no-op (already-instanced passthrough)
    created2 = inst.run(None)
    users = Counter(o.data.name for o in bpy.data.objects if o.type == "MESH")
    check("safety: second run stable", sorted(users.values()) == [2], f"{dict(users)}")

    # ------------------------------------------------------------- 9. run summary (why matches did / didn't instance)
    reset()
    bpy.ops.mesh.primitive_uv_sphere_add(location=(0, 0, 0)); d0 = bpy.context.active_object; d0.name = "Dense0"
    bpy.ops.mesh.primitive_uv_sphere_add(location=(5, 0, 0)); d1 = bpy.context.active_object; d1.name = "Dense1"
    _, summ = btk.AutoInstancer.run_once([d0, d1], combine_non_instanced=False, verbose=False, return_summary=True)
    check("summary: dense duplicates instanced",
          summ["matched_groups"] == 1 and summ["instanced_groups"] == 1
          and summ["instances_created"] == 1 and summ["simple_groups"] == 0, f"{summ}")

    reset()
    bpy.ops.mesh.primitive_cube_add(location=(0, 0, 0)); t0 = bpy.context.active_object; t0.name = "Tiny0"
    bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0)); t1 = bpy.context.active_object; t1.name = "Tiny1"
    created, summ = btk.AutoInstancer.run_once([t0, t1], combine_non_instanced=True, verbose=False, return_summary=True)
    check("summary: micro duplicates flagged too-simple (combined, not instanced)",
          summ["matched_groups"] == 1 and summ["simple_groups"] == 1
          and summ["instanced_groups"] == 0
          and any(x["reason"] == "too_simple" for x in summ["details"]), f"{summ}")
    check("summary: too-simple text surfaced",
          "too simple" in AutoInstancer.format_summary(summ, len(created)))

    reset()
    bpy.ops.mesh.primitive_cube_add(location=(0, 0, 0)); u0 = bpy.context.active_object; u0.name = "Uq0"
    bpy.ops.mesh.primitive_uv_sphere_add(location=(3, 0, 0)); u1 = bpy.context.active_object; u1.name = "Uq1"
    _, summ = btk.AutoInstancer.run_once([u0, u1], combine_non_instanced=False, verbose=False, return_summary=True)
    check("summary: no matches reported as such",
          summ["matched_groups"] == 0
          and "no identical meshes were found"
          in AutoInstancer.format_summary(summ, 0), f"{summ}")

    reset()
    bpy.ops.mesh.primitive_cube_add(location=(0, 0, 0)); solo = bpy.context.active_object
    check("summary: return_summary defaults off (bare list, backward compatible)",
          isinstance(btk.AutoInstancer.run_once([solo], verbose=False), list))

    # The strategy names are pythontk's engine; only the triangle count is
    # Blender's, injected by the AutoInstancer.
    import pythontk as ptk
    from blendertk.core_utils.auto_instancer.instancing_strategy import (
        InstancingStrategy, StrategyConfig, StrategyType,
    )
    check("InstancingStrategy is ptk's engine (re-exported with config/enum)",
          InstancingStrategy is ptk.InstancingStrategy
          and StrategyConfig is ptk.StrategyConfig and StrategyType is ptk.StrategyType)
    reset()
    bpy.ops.mesh.primitive_cube_add()
    tri_cube = bpy.context.active_object
    strat = btk.AutoInstancer(verbose=False).strategy_analyzer
    check("InstancingStrategy counts the prototype's triangles (cube = 12)",
          strat._get_triangle_count(tri_cube) == 12, str(strat._get_triangle_count(tri_cube)))
    check("InstancingStrategy: a node without a mesh counts 0",
          strat._get_triangle_count(object()) == 0)

    # ------------------------------------------------------------- what a whole group is told by (2026-12-24)
    def holder(name, x, kind=None, prop=wedge):
        """A group at *x* of a *prop* and, beside it, an object of *kind*."""
        root = bpy.data.objects.new(name, None)
        bpy.context.scene.collection.objects.link(root)
        prop = prop(f"{name}_prop", (0, 0, 0))
        data = {
            None: lambda: None,
            "LIGHT": lambda: bpy.data.lights.new("key", "SPOT"),
            "CAMERA": lambda: bpy.data.cameras.new("shot"),
            "CURVE": lambda: bpy.data.curves.new("ctl", "CURVE"),
        }.get(kind, lambda: None)()
        extra = bpy.data.objects.new(f"{name}_extra", data)
        bpy.context.scene.collection.objects.link(extra)
        if kind == "COLLECTION":
            extra.instance_type = "COLLECTION"
            extra.instance_collection = bpy.data.collections.new("props")
        prop.parent = extra.parent = root
        root.location = (x, 0, 0)
        bpy.context.view_layer.update()
        return root

    whole = dict(check_hierarchy=True, combine_non_instanced=False, verbose=False)
    reset()
    kinds = (None, "LIGHT", "CAMERA", "CURVE", "COLLECTION")
    roots = [holder(f"h{i}", i * 9, kind) for i, kind in enumerate(kinds)]
    stood = [(o.name, o.type, o.data) for o in bpy.data.objects if o.name.endswith("_extra")]
    made = btk.AutoInstancer.run_once(roots, **whole)
    left = [(o.name, o.type, o.data) for o in bpy.data.objects if o.name.endswith("_extra")]
    # The one that shows a collection is an empty like the first's, and still shows it.
    check("kinds: a group keeps its own light, camera, curve and collection",
          made == [roots[0], roots[4]] and left == stood
          and bpy.data.objects["h4_extra"].instance_collection is not None,
          f"made={made} left={left}")

    # A narrower spot light was made the first's: only the meshes are shared.
    # Fixed: 2026-12-24
    for kind, setting in (("LIGHT", "spot_size"), ("CAMERA", "lens")):
        reset()
        roots = [holder(f"{setting}{i}", i * 9, kind) for i in range(3)]
        own = bpy.data.objects[f"{setting}1_extra"].data
        setattr(own, setting, 0.5 * getattr(own, setting))
        kept = getattr(own, setting)
        made = btk.AutoInstancer.run_once(roots, **whole)
        now = bpy.data.objects.get(f"{setting}1_extra")
        check(f"kinds: a group keeps its own {setting}, and matches all the same",
              made == roots and now is not None
              and getattr(now.data, setting) == kept, f"made={made}")

    reset()
    rig = bpy.data.objects.new("rig", bpy.data.armatures.new("rig"))
    bpy.context.scene.collection.objects.link(rig)
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode="EDIT")
    bone = rig.data.edit_bones.new("hand")
    bone.head, bone.tail = (0, 0, 1), (0, 0, 4)
    bpy.ops.object.mode_set(mode="OBJECT")
    first, member = holder("first", 0), holder("member", 9)
    member["asset"] = "crate_07"
    member.parent, member.parent_type, member.parent_bone = rig, "BONE", "hand"
    bpy.context.view_layer.update()
    stood = member.matrix_world.copy()
    made = btk.AutoInstancer.run_once([first, member], **whole)
    bpy.context.view_layer.update()
    now = bpy.data.objects["member"]
    check("whole group: a member keeps its custom properties",
          len(made) == 2 and now.get("asset") == "crate_07", f"made={made}")
    check("whole group: a member stays on its bone, where it stood",
          (now.parent, now.parent_type, now.parent_bone) == (rig, "BONE", "hand")
          and max(abs(v) for row in now.matrix_world - stood for v in row) < 1e-5,
          f"{now.parent_type} {now.parent_bone!r} {now.matrix_world.translation}")

    reset()
    # A sphere: what counts under the micro threshold is merged with the rest.
    roots = [holder(f"u{i}", i * 9, prop=sphere) for i in range(3)]
    odd = [cube("odd1", (0, 30, 0)), cone("odd2", (6, 30, 0))]
    try:
        made = btk.AutoInstancer.run_once(
            roots + odd, check_hierarchy=True, combine_non_instanced=True, is_static=True,
            verbose=False,
        )
    except ReferenceError as error:
        made = repr(error)
    shared = {o.data for o in bpy.data.objects if o.name.startswith("u") and o.type == "MESH"}
    meshes = [o for o in bpy.data.objects if o.type == "MESH"]
    check("whole group: a run that merges the rest completes",
          len(made) == 4 and len(shared) == 1 and len(meshes) == 4,
          f"made={made} meshes={meshes}")

    # ------------------------------------------------------------- a frame an object cannot take (2026-12-24)
    def drawn(o):
        return [o.matrix_world @ v.co for v in o.data.vertices]

    def run_and_measure(nodes, **how):
        """What a run made of *nodes*, and how far a point it draws moved."""
        bpy.context.view_layer.update()
        stood = [drawn(o) for o in nodes]
        made = btk.AutoInstancer.run_once(
            nodes, combine_non_instanced=False, verbose=False, log_level="CRITICAL", **how
        )
        bpy.context.view_layer.update()
        return made, max(
            (p - q).length for o, was in zip(nodes, stood) for p, q in zip(drawn(o), was)
        )

    turned = Euler((0.4, 0.2, 0.9)).to_matrix().to_4x4()

    reset()
    parent = bpy.data.objects.new("uneven", None)
    bpy.context.scene.collection.objects.link(parent)
    parent.rotation_euler, parent.scale = (0.3, 0.6, 0.0), (1, 2, 3)
    nodes = [wedge("n0", (0, 0, 0)), wedge("n1", (9, 0, 0)), wedge("n2", (18, 0, 0), bake=turned)]
    nodes[1].parent = nodes[2].parent = parent
    made, apart = run_and_measure(nodes, separate_combined=True)
    check("a frame that would shear beneath an uneven parent is left: nothing drawn moves",
          apart < 5e-3 and len({o.data for o in nodes}) == 1, f"made={made} apart={apart}")

    reset()
    nodes = [wedge("s0", (0, 0, 0)), wedge("s1", (9, 0, 0)), wedge("s2", (18, 0, 0), bake=turned)]
    for o in nodes:
        o.scale = (1, 2, 3)
    made, apart = run_and_measure(nodes)
    check("a turned copy of its own uneven scale, which no turn of it can stand for, is left",
          apart < 2e-3 and made == nodes[:2], f"made={made} apart={apart}")

    for how in (dict(separate_combined=True), {}):
        reset()
        nodes = [wedge(f"c{i}", (i * 9, 0, 0), bake=turned if i == 2 else None) for i in range(3)]
        aim = bpy.data.objects.new("aim", None)
        bpy.context.scene.collection.objects.link(aim)
        aim.rotation_euler = (0.0, 0.5, 0.0)
        held = nodes[2].constraints.new("COPY_ROTATION")
        held.target, held.mix_mode = aim, "ADD"
        made, apart = run_and_measure(nodes, **how)
        check(f"a turned copy a constraint holds is left {how}",
              apart < 5e-3 and nodes[2] not in made, f"made={made} apart={apart}")

    reset()
    nodes = [wedge("u0", (0, 0, 0)), wedge("u1", (0, 0, 0), bake=turned)]
    unseen = bpy.data.collections.new("unseen")
    bpy.context.scene.collection.children.link(unseen)
    nodes[1].users_collection[0].objects.unlink(nodes[1])
    unseen.objects.link(nodes[1])
    bpy.context.view_layer.layer_collection.children[unseen.name].exclude = True
    nodes[1].location = (9, 0, 0)  # Blender evaluates nothing it shows in no view
    made = btk.AutoInstancer.run_once(nodes, combine_non_instanced=False, verbose=False)
    check("a turned copy in an excluded collection stays where it stands",
          len(made) == 2 and (nodes[1].matrix_basis.translation - Vector((9, 0, 0))).length < 1e-3,
          f"made={made} at={nodes[1].matrix_basis.translation}")

    reset()
    nodes = [wedge(f"m{i}", (i * 4, 0, 0)) for i in range(3)]
    unseen = bpy.data.collections.new("unseen")
    bpy.context.scene.collection.children.link(unseen)
    nodes[1].users_collection[0].objects.unlink(nodes[1])
    unseen.objects.link(nodes[1])
    bpy.context.view_layer.layer_collection.children[unseen.name].exclude = True
    btk.AutoInstancer.run_once(nodes, combine_non_instanced=True, verbose=False)
    check("a mesh of an excluded collection is not merged with the rest",
          "m1" in bpy.data.objects and len(bpy.data.objects["m1"].data.vertices) == 8
          and len(bpy.data.objects) == 2,
          f"left={[(o.name, len(o.data.vertices)) for o in bpy.data.objects]}")

    reset()
    nodes = [wedge(f"e{i}", (i * 9, 0, 0)) for i in range(3)]
    bpy.context.view_layer.objects.active = nodes[1]
    bpy.ops.object.mode_set(mode="EDIT")
    try:
        made = btk.AutoInstancer.run_once(
            nodes, check_uvs=True, combine_non_instanced=False, verbose=False
        )
    except TypeError as error:
        made = [repr(error)]
    check("edit mode: a run reads the mesh being edited, and leaves the mode as it was",
          len(made) == 3 and nodes[1].mode == "EDIT", f"made={made} mode={nodes[1].mode}")
    bpy.ops.object.mode_set(mode="OBJECT")

    # ------------------------------------------------------------- what hangs beneath a re-based mesh (2026-12-24)
    reset()
    nodes = [wedge(f"w{i}", (i * 9, 0, 0)) for i in range(3)]
    tag = cube("tag", (0, 4, 0), size=1.0)
    tag.parent = nodes[1]
    bpy.context.view_layer.update()
    stood = [tag.matrix_world @ v.co for v in tag.data.vertices]
    made = btk.AutoInstancer.run_once(
        nodes, separate_combined=True, combine_non_instanced=False, verbose=False
    )
    bpy.context.view_layer.update()
    apart = max((tag.matrix_world @ v.co - at).length for v, at in zip(tag.data.vertices, stood))
    check("separate: what hangs beneath a mesh stays where it was",
          len(made) == 3 and apart < 1e-4, f"made={made} apart={apart}")

    # ------------------------------------------------------------- the same materials on other faces (2026-12-24)
    reset()
    red, gray = bpy.data.materials.new("red"), bpy.data.materials.new("gray")
    dice = []
    for i, face in enumerate((0, 0, 3)):
        die = wedge(f"die{i}", (i * 9, 0, 0))
        die.data.materials.append(gray)
        die.data.materials.append(red)
        die.data.polygons[face].material_index = 1
        dice.append(die)
    btk.AutoInstancer.run_once(dice, combine_non_instanced=False, verbose=False)
    check("materials: a copy that wears them on other faces keeps its own",
          dice[0].data == dice[1].data != dice[2].data,
          f"{[d.data.name for d in dice]}")
    # An object's own slot speaks over its mesh's.
    reset()
    red, gray = bpy.data.materials.new("red"), bpy.data.materials.new("gray")
    pair = [wedge(f"own{i}", (i * 9, 0, 0)) for i in range(2)]
    for i, one in enumerate(pair):
        for wears in (gray, red):
            one.data.materials.append(wears)
        one.data.polygons[2].material_index = 1
    for slot, wears in zip(pair[1].material_slots, (red, gray)):
        slot.link = "OBJECT"
        slot.material = wears
    btk.AutoInstancer.run_once(pair, combine_non_instanced=False, verbose=False)
    check("materials: read from the object's slots",
          pair[0].data != pair[1].data, f"{[d.data.name for d in pair]}")

    # ------------------------------------------------------------- after a run the scene draws and moves as it did (2026-12-24)
    FRAMES = (1, 10)

    def picture():
        """At each of ``FRAMES``, the corners of every mesh drawn, however divided among
        objects (where each stands and looks, what it wears, in which of the two views),
        and where everything else is and what it says."""
        found = {}
        for frame in FRAMES:
            bpy.context.scene.frame_set(frame)
            graph = bpy.context.evaluated_depsgraph_get()
            corners, wears, others = [np.empty((0, 6))], [], {}
            for o in bpy.context.scene.objects:
                now = o.evaluated_get(graph)
                world = np.array(now.matrix_world)
                if o.type != "MESH":
                    others[o.name] = (np.round(world, 3).tolist(), getattr(o.data, "body", ""))
                    continue
                mesh = now.data
                points = np.array([v.co for v in mesh.vertices]) @ world[:3, :3].T + world[:3, 3]
                normals = np.array([n.vector for n in mesh.corner_normals])
                normals = normals @ np.linalg.inv(world[:3, :3])
                normals /= np.linalg.norm(normals, axis=1, keepdims=True)
                # A normal may be ten times as far off as a place.
                vertices = [loop.vertex_index for loop in mesh.loops]
                corners.append(np.hstack((points[vertices], normals / 10)))
                shown = f"{o.visible_get()} {not o.hide_render}"
                names = [slot.material.name if slot.material else "" for slot in now.material_slots]
                for face in mesh.polygons:
                    wears += [f"{names[face.material_index] if names else ''} {shown}"] * face.loop_total
            found[frame] = np.vstack(corners), np.array(wears, dtype=str), others
        return found

    def lost(one, other):
        """What of picture *one* is not in *other*, in words."""
        for frame in FRAMES:
            (a, a_wears, a_rest), (b, b_wears, b_rest) = one[frame], other[frame]
            if a_rest != b_rest or len(a) != len(b):
                return f"frame {frame}: {len(a)} corners, now {len(b)}; {a_rest} {b_rest}"
            for start in range(0, len(a), 1000):
                some, wear = a[start:start + 1000], a_wears[start:start + 1000]
                apart = (some ** 2).sum(1)[:, None] + (b ** 2).sum(1) - 2 * some @ b.T
                gone = ~((apart < 1e-6) & (wear[:, None] == b_wears)).any(1)
                if gone.any():
                    return f"frame {frame}: {gone.sum()} of {len(a)} corners"
        return ""

    leaf = dict(combine_non_instanced=False)
    apart_only = dict(separate_combined=True, combine_assemblies=False, **leaf)

    def check_stays(name, build, users=None, left=(), **options):
        """What *build* makes is drawn after a run as before it, at every frame; its meshes
        have *users* each, and each of *left* is named with its reason."""
        reset()
        nodes = build()
        bpy.context.view_layer.update()
        stood = picture()
        try:
            _, summary = btk.AutoInstancer.run_once(
                nodes, return_summary=True, verbose=False, log_level="CRITICAL", **options
            )
        except Exception as error:  # noqa: BLE001 - one case's, not the rest's
            check(f"stays: {name}", False, repr(error))
            return
        gone = lost(stood, picture())
        said = {row["name"]: row["reason"] for row in summary.get("left", ())}
        shared = [o.data.users for o in btk.AutoInstancer.HOST.live(nodes) if o.data]
        check(f"stays: {name}",
              not gone and users in (None, shared)
              and all(reason in said.get(who, "") for who, reason in left),
              f"{gone} users={shared} left={said}")

    def wedges(count=4, turn=None):
        return [
            wedge(f"w{i}", (i * 9, 0, 0), bake=turned if i == turn else None)
            for i in range(count)
        ]

    def new(name, data=None):
        made = bpy.data.objects.new(name, data)
        bpy.context.scene.collection.objects.link(made)
        return made

    def keyed(o):
        for frame, angle in zip(FRAMES, (0.0, 1.0)):
            o.rotation_euler.x = angle
            o.keyframe_insert("rotation_euler", index=0, frame=frame)

    def driven(o):
        o.driver_add("rotation_euler", 2).driver.expression = "frame * 0.1"

    def constrained(o):
        aim = new("aim")
        keyed(aim)
        o.constraints.new("COPY_ROTATION").target = aim

    def followed(o):
        knob = cube("knob", (9, 5, 2))
        knob.constraints.new("COPY_TRANSFORMS").target = o

    def moved(how, turn):
        def build():
            nodes = wedges(turn=1 if turn else None)
            how(nodes[1])
            return nodes
        return build

    # A keyed or followed copy that had to be turned jumped at the next frame.
    for how, reason in (
        (keyed, "keyed"), (driven, "keyed"), (constrained, "keyed"), (followed, "followed"),
    ):
        for options in (leaf, apart_only):
            check_stays(f"a copy that is {how.__name__}, {options}", moved(how, False),
                        [4] * 4 if options is leaf else None, **options)
            check_stays(f"a turned copy that is {how.__name__}, {options}", moved(how, True),
                        [3, 1, 3, 3], [("w1", reason)], **options)

    # Merged into one that was hidden, all of them were.
    def seen(**settings):
        def build():
            nodes = [cube(f"box{i}", (i * 9, 0, 0), size=1.0 + i) for i in range(4)]
            for name, value in settings.items():
                setattr(nodes[0], name, value)
            return nodes
        return build

    for name, hide in (
        ("hidden with H", lambda o: o.hide_set(True)),
        ("hide_viewport", lambda o: setattr(o, "hide_viewport", True)),
        ("hide_render", lambda o: setattr(o, "hide_render", True)),
    ):
        def build():
            nodes = seen()()
            hide(nodes[0])
            return nodes
        check_stays(f"the rest is not merged into one that is {name}", build,
                    left=[("box0", "hidden")])

    def one_keyed():
        nodes = seen()()
        keyed(nodes[1])
        return nodes
    check_stays("one that is keyed is not merged with the rest", one_keyed,
                left=[("box1", "keyed")])

    # Bug: what a record holds (a bake's objects) was taken for read by another, and left out.
    # Fixed: 2026-12-27
    def recorded(speaker=None):
        def build():
            from blendertk.node_utils.held_blocks import HeldBlocks

            nodes = seen()()
            for o in nodes:
                HeldBlocks.hold(o)
            if speaker:
                variable = bpy.data.speakers.new(speaker).driver_add("volume").driver.variables.new()
                variable.type, variable.targets[0].id = "TRANSFORMS", nodes[1]
            return nodes
        return build
    check_stays("what only a record holds is merged", recorded(), [1])
    check_stays("one a sound reads is not", recorded("Hum"), left=[("box1", "followed by something")])

    # The prototype's own slots speak over its mesh's: the copies took the mesh's.
    def own_slots():
        red, gray = bpy.data.materials.new("red"), bpy.data.materials.new("gray")
        nodes = wedges(3)
        for o in nodes:
            o.data.materials.append(gray if o is nodes[0] else red)
        nodes[0].material_slots[0].link = "OBJECT"
        nodes[0].material_slots[0].material = red
        return nodes
    check_stays("copies wear what they wore, the prototype's in its own slot", own_slots,
                [3] * 3, **leaf)

    # One vertex of many is little on the average: the copy lost its edit.
    def edited():
        nodes = [sphere(f"ball{i}", (i * 5, 0, 0)) for i in range(3)]
        nodes[1].data.vertices[200].co.z += 0.05
        return nodes
    for options in (leaf, dict(check_hierarchy=True, **leaf), apart_only):
        check_stays(f"an edited copy, {options}", edited, [2, 1, 2], **options)

    # Shape keys, weights and a part's own modifiers were lost with the mesh.
    def carrying(give, count=4):
        def build():
            nodes = wedges(count)
            give(nodes[1])
            return nodes
        return build

    def shaped(o):
        o.shape_key_add(name="Basis")
        key = o.shape_key_add(name="wide")
        key.data[0].co.x -= 1
        key.value = 0.5

    def weighted(o):
        o.vertex_groups.new(name="hand").add([0, 1], 0.7, "REPLACE")

    def colored(o):
        layer = o.data.color_attributes.new("tint", "FLOAT_COLOR", "POINT")
        layer.data[3].color = (1, 0, 0, 1)

    def shaded(o):
        o.data.normals_split_custom_set([(0.0, 0.6, 0.8)] * len(o.data.loops))

    for give, reason in (
        (shaped, "own shape keys"), (weighted, "own vertex groups"),
        (colored, "own attribute tint"), (shaded, None),
    ):
        check_stays(f"a copy that is {give.__name__}", carrying(give), [3, 1, 3, 3],
                    [("w1", reason)] if reason else (), **leaf)

    def held_parts():
        """Three groups, the second's part with a modifier of its own."""
        roots = [holder(f"g{i}", i * 9) for i in range(3)]
        thick = bpy.data.objects["g1_prop"].modifiers.new("thick", "ARRAY")
        thick.count = 3
        return roots
    check_stays("a part keeps its own modifiers", held_parts, check_hierarchy=True, **leaf)
    check("stays: a part keeps its own modifiers, by name",
          [m.name for m in bpy.data.objects["g1_prop"].modifiers] == ["thick"])

    # What a merge would lose keeps an object out of it, by name: a note of its own, of its
    # mesh, a place in one more collection. What a tool notes, and what all share, does not.
    # Fixed: 2026-12-25
    def noted(give):
        def build():
            nodes = seen()()
            for o in nodes:
                bpy.data.collections["all"].objects.link(o)
            give(nodes[1])
            btk.XformUtils.store_transforms([nodes[2]])
            nodes[3]["currentUVSet"] = "map1"
            nodes[3]["MapChannel:1"] = "map1"  # 3ds Max's, on every mesh of an FBX file
            nodes[3]["UDP3DSMAX"] = "MapChannel:1 = map1\r\n"
            return nodes
        return build

    def exported(o):
        bpy.data.collections["export"].objects.link(o)
    for name in ("all", "export"):
        bpy.context.scene.collection.children.link(bpy.data.collections.new(name))
    for name, give, left in (
        ("a part number", lambda o: o.__setitem__("part_number", "A-17"),
         [("box1", "own custom properties: part_number")]),
        ("a note on its mesh", lambda o: o.data.__setitem__("note", "x"),
         [("box1", "own custom properties: note")]),
        ("one more collection", exported, ()),
    ):
        check_stays(f"one with {name} is not merged with the rest", noted(give), [1, 1], left)
        # Another run may delete the two: what is read of them goes with this one.
        kept = bpy.data.objects.get("box1")
        check(f"stays: one with {name} keeps it",
              kept is not None and len(bpy.data.objects) == 2
              and (kept.get("part_number") or kept.data.get("note")
                   or "export" in {c.name for c in kept.users_collection}),
              [o.name for o in bpy.data.objects])

    # One that is only in its own collection went into another's mesh, and nothing said so.
    # Fixed: 2026-12-26
    def housed():
        """Two boxes stay in the collection they are made in, three are in one, one alone."""
        nodes = [cube(f"box{i}", (i * 9, 0, 0), size=1.0 + i) for i in range(6)]
        for o, name in zip(nodes[2:], ("all", "all", "all", "export")):
            o.users_collection[0].objects.unlink(o)
            bpy.data.collections[name].objects.link(o)
        return nodes
    check_stays("only what is in one collection is merged", housed, [1, 1, 1])
    homes = sorted((len(o.data.vertices), [c.name for c in o.users_collection])
                   for o in bpy.data.objects)
    check("stays: each collection keeps what it held",
          [at for at, names in homes if len(names) == 1] == [8, 16, 24]
          and homes[0][1] == ["export"] and homes[2][1] == ["all"], homes)
    for name in ("all", "export"):
        bpy.data.collections.remove(bpy.data.collections[name])

    # A face of no width has a normal of rounding noise, and true copies were told apart by
    # it. Fixed: 2026-12-26
    def slivered(smooth, edit=None):
        """Six copies of a box with such a face along an edge, turned and frozen far off,
        the second as *edit* makes it."""
        reset()
        points = np.array(((0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (0, 0, 1), (1, 0, 1),
                           (1, 1, 1), (0, 1, 1), (0.37, 0, 1)), dtype=float) * (3.1, 2.3, 1.7)
        faces = ((3, 2, 1, 0), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7),
                 (4, 5, 8), (8, 5, 6, 7, 4))
        c, s = np.cos(0.7), np.sin(0.7)
        turned = points @ np.array(((c, -s, 0), (s, c, 0), (0, 0, 1)))
        nodes = []
        for i in range(6):
            mesh = bpy.data.meshes.new(f"box{i}")
            moved = turned + np.array((17.3, 31.7, 5.1)) * i
            mesh.from_pydata([tuple(p) for p in moved.tolist()], [], faces)
            mesh.polygons.foreach_set("use_smooth", [smooth] * len(faces))
            if edit and i == 1:
                edit(mesh)
            nodes.append(new(f"box{i}", mesh))
        return nodes

    def facet(mesh):
        """Two sides are shaded the other way."""
        for side in (2, 3):
            mesh.polygons[side].use_smooth = not mesh.polygons[side].use_smooth

    for smooth in (False, True):
        for edit, users in ((None, [6] * 6), (facet, [5, 1, 5, 5, 5, 5])):
            nodes = slivered(smooth, edit)
            bpy.context.view_layer.update()
            stood = [world_verts(o) for o in nodes]
            btk.AutoInstancer.run_once(nodes, verbose=False, **leaf)
            off = max(abs(world_verts(o) - at).max() for o, at in zip(nodes, stood))
            check(f"copies with a face of no width, smooth={smooth}, one facet={bool(edit)}",
                  [o.data.users for o in nodes] == users and off < 1e-4,
                  f"{[o.data.users for o in nodes]} {off}")

    # What goes by the object's own frame or box lay elsewhere on a turned copy, on parts
    # taken apart and on merged meshes. Fixed: 2026-12-26
    def textured(how, turn=1, joined=False):
        def build():
            mat = bpy.data.materials.new("noise")
            tree = btk.MatUtils.get_node_tree(mat, create=True)
            shader = next(n for n in tree.nodes if n.type == "BSDF_PRINCIPLED")
            how(tree, shader.inputs["Base Color"])
            nodes = wedges(3, turn=turn)
            if joined == "sizes":  # no two are copies
                for i, o in enumerate(nodes):
                    o.data.vertices[7].co.x += i
            for o in nodes:
                o.data.materials.append(mat)
            if joined is True:
                nodes = [btk.AutoInstancer.HOST.join(nodes, "joined")]
            return nodes
        return build

    def placed_by(coordinate):
        def how(tree, color):
            noise = tree.nodes.new("ShaderNodeTexNoise")
            tree.links.new(noise.outputs["Color"], color)
            if coordinate:
                source = tree.nodes.new("ShaderNodeTexCoord")
                tree.links.new(source.outputs[coordinate], noise.inputs["Vector"])
        return how

    def in_a_group(tree, color):
        inner = bpy.data.node_groups.new("dirt", "ShaderNodeTree")
        inner.interface.new_socket("Color", in_out="OUTPUT", socket_type="NodeSocketColor")
        out = inner.nodes.new("NodeGroupOutput")
        placed_by("Object")(inner, out.inputs["Color"])
        held = tree.nodes.new("ShaderNodeGroup")
        held.node_tree = inner
        tree.links.new(held.outputs["Color"], color)

    def by_random(tree, color):
        info = tree.nodes.new("ShaderNodeObjectInfo")
        tree.links.new(info.outputs["Random"], color)

    by_frame, moved_too = "goes by its frame (noise)", ("Object", "in a group")
    for name, how in (
        ("none given", placed_by("")), ("Generated", placed_by("Generated")),
        ("Object", placed_by("Object")), ("in a group", in_a_group),
    ):
        check_stays(f"a turned copy of a texture by {name}", textured(how), [2, 1, 2],
                    [("w1", by_frame)], **leaf)
        check_stays(f"unturned copies of a texture by {name}", textured(how, turn=None),
                    [3] * 3, **leaf)
        check_stays(f"parts of a texture by {name}", textured(how, joined=True), [1],
                    [("joined", by_frame)], **apart_only)
        check_stays(f"the rest with a texture by {name}", textured(how, joined="sizes"),
                    [1] * 3, [(f"w{i}", by_frame) for i in range(3)])

        def shifted():
            """Copies whose points stand elsewhere in their frames."""
            nodes = textured(how, turn=None)()
            nodes[1].data.transform(Matrix.Translation((3, 1, 2)))
            return nodes
        check_stays(f"a copy moved in its frame, a texture by {name}", shifted,
                    [2, 1, 2] if name in moved_too else [3] * 3,
                    [("w1", by_frame)] if name in moved_too else (), **leaf)
    check_stays("a turned copy of a texture by its UVs", textured(placed_by("UV")), [3] * 3, **leaf)
    check_stays("parts of a texture by UVs", textured(placed_by("UV"), joined=True),
                **apart_only)
    check("stays: parts of a texture by UVs are apart",
          sum(o.type == "MESH" for o in bpy.data.objects) == 3)
    check_stays("a turned copy of a color each object has", textured(by_random), [3] * 3, **leaf)
    check_stays("the rest with a color each object has", textured(by_random, joined="sizes"),
                [1] * 3, [("w0", by_frame)])

    # One side in another material and no UVs, numbered from another side: no pair.
    # Fixed: 2026-12-26
    def one_side(roll):
        def build():
            red, blue = bpy.data.materials.new("red"), bpy.data.materials.new("blue")
            nodes, n = [], 12
            for at, by in enumerate((0, roll)):
                turns = [2 * np.pi * ((i + by) % n) / n for i in range(n)]
                points = [(float(np.cos(t)), float(np.sin(t)), z) for z in (-1, 1) for t in turns]
                faces = [(i, (i + 1) % n, n + (i + 1) % n, n + i) for i in range(n)]
                faces += [tuple(range(n))[::-1], tuple(range(n, 2 * n))]
                mesh = bpy.data.meshes.new(f"ring{at}")
                mesh.from_pydata(points, [], faces)
                for material in (red, blue):
                    mesh.materials.append(material)
                sides = {(k - by) % n for k in range(3)}
                for face in mesh.polygons:
                    face.material_index = int(face.index not in sides)
                nodes.append(new(f"ring{at}", mesh))
                nodes[-1].location.x = at * 5
            return nodes
        return build
    for roll in (1, 3, 6):
        check_stays(f"a red side numbered from another by {roll}", one_side(roll), [2, 2], **leaf)

    # A run counted groups that shared their meshes before it. Fixed: 2026-12-26
    def shared_groups(others):
        reset()
        first = wedge("part", (0, 0, 0))
        roots = []
        for i in range(4):
            roots.append(new(f"unit{i}"))
            roots[-1].location.x = 9 * i
            part = new(f"part{i}", first.data if i < 4 - others else first.data.copy())
            part.parent = roots[-1]
        bpy.data.objects.remove(first)
        bpy.context.view_layer.update()
        made, summary = btk.AutoInstancer.run_once(
            roots, return_summary=True, check_hierarchy=True, verbose=False, **leaf)
        return summary, btk.AutoInstancer.format_summary(summary, len(made))
    summary, text = shared_groups(0)
    check("what shares its meshes already is not counted as made",
          (summary["instances_created"], summary["instanced_groups"], summary["shared_groups"])
          == (0, 0, 1) and "1 group(s) share their meshes already" in text, f"{summary} {text}")
    summary, text = shared_groups(1)
    check("only what a run made is counted",
          (summary["instances_created"], summary["instanced_groups"]) == (1, 1),
          f"{summary} {text}")

    # ------------------------------------------------------------- the texture each reads (2026-12-25)
    def corners():
        """Where each face corner is in the world, and the UV it reads there."""
        bpy.context.view_layer.update()
        found = []
        for o in bpy.data.objects:
            if o.type == "MESH":
                places = world_verts(o)[[loop.vertex_index for loop in o.data.loops]]
                uvs = np.array([d.vector[:] for d in o.data.uv_layers[0].uv])
                found.append(np.hstack((places, uvs)))
        return np.vstack(found)

    def reads(stood):
        """How far any corner is from one that read the same."""
        now = corners()
        if len(now) != len(stood):
            return np.inf
        return max(ptk.PointCloud.nn_query(a, b)[0].max() for a, b in ((now, stood), (stood, now)))

    def numbered(count=4):
        """Crates of one shape, each of which reads its own cell of one texture."""
        reset()
        nodes = []
        for i in range(count):
            nodes.append(sphere(f"crate{i + 1}", (i * 3, 0, 0)))
            for item in nodes[-1].data.uv_layers[0].uv:
                item.vector = (item.vector + Vector((i % 2, i // 2))) / 2
        return nodes

    # They all read the first one's part of the texture, and nothing said so.
    for mode, options in (("merge off", leaf), ("defaults", {}), ("separate", apart_only)):
        nodes = numbered()
        stood = corners()
        made, summary = btk.AutoInstancer.run_once(
            nodes, return_summary=True, verbose=False, **options)
        text = btk.AutoInstancer.format_summary(summary, len(made))
        check(f"UVs: each numbered crate keeps its number, {mode}",
              reads(stood) < 1e-3 and summary["instances_created"] == 0
              and "3 more have the shape of another mesh and other UVs" in text
              and "crate2, crate3, crate4" in text, f"{reads(stood)} {summary} {text}")
        # Merged into one after, they were named as though they still stood.
        combined = ("3 of them were combined instead: undo this run first" in text,
                    summary["apart_combined"].get("UVs", 0), len(made))
        check(f"UVs: what is left over and merged is said to be, {mode}",
              combined == ((True, 3, 1) if mode == "defaults" else (False, 0, len(made))),
              f"{combined} {text}")
    _, summary = btk.AutoInstancer.run_once(
        numbered(), return_summary=True, check_uvs=False, verbose=False, **leaf)
    check("UVs: with Check UVs off they share one mesh",
          summary["instances_created"] == 3 and not summary["apart"], summary)

    # Turned in its points, a barrel lay on the first one as it stood, and its label turned.
    def barrels():
        bpy.ops.mesh.primitive_cylinder_add(vertices=24, location=(0, 0, 0))
        return bpy.context.active_object

    for body, turns in ((barrels, (30, -45, 180)), (lambda: cube("box", (0, 0, 0)), (90, 180, -90))):
        for check_uvs in (True, False):
            reset()
            nodes = [body()]
            for i, angle in enumerate(turns, 1):
                copy = new(f"copy{i}", nodes[0].data.copy())
                copy.data.transform(Matrix.Rotation(np.radians(angle), 4, "Z"))
                copy.location.x = 4 * i
                nodes.append(copy)
            stood = corners()
            _, summary = btk.AutoInstancer.run_once(
                nodes, return_summary=True, check_uvs=check_uvs, verbose=False, **leaf)
            check(f"UVs: a texture goes with a copy turned by {turns}, check_uvs={check_uvs}",
                  summary["instances_created"] == 3 and reads(stood) < 1e-3,
                  f"{summary} {reads(stood)}")

    # Another set, and which one is rendered, tell two apart; a mesh with none has no say.
    def layered(change):
        reset()
        nodes = [wedge(f"u{i}", (i * 9, 0, 0)) for i in range(3)]
        change(nodes)
        _, summary = btk.AutoInstancer.run_once(
            nodes, return_summary=True, verbose=False, **leaf)
        return summary["instances_created"]

    def second_set(nodes):
        for o in nodes:
            o.data.uv_layers.new(name="light")
        nodes[1].data.uv_layers["light"].active_render = True

    def no_set(nodes):
        for o in nodes:
            o.data.uv_layers.remove(o.data.uv_layers[0])

    check("UVs: one that renders another set stays", layered(second_set) == 1)
    check("UVs: meshes with none are one", layered(no_set) == 2)

    # Equal copies with a doubled face were no pair: two faces found one twin.
    def doubled(nodes):
        import bmesh

        for o in nodes:
            bm = bmesh.new()
            bm.from_mesh(o.data)
            bm.faces.ensure_lookup_table()
            first = bm.faces[0]
            for back in (False, True):
                corner = [bm.verts.new(v.co) for v in first.verts]
                bm.faces.new(corner[::-1] if back else corner)
            bm.to_mesh(o.data)
            bm.free()
        nodes[1].data.transform(Matrix.Rotation(0.7, 4, "Z"))
    check("a doubled face is no difference", layered(doubled) == 2)

    # A mirror goes by the frame it is in, which a turned copy's has to leave.
    def mirrored(o):
        o.modifiers.new("twin", "MIRROR").use_axis = (True, False, False)
    for options in (leaf, apart_only):
        check_stays(f"a turned copy under a mirror, {options}", moved(mirrored, True),
                    [3, 1, 3, 3], [("w1", "goes by its frame (twin)")], **options)

    # Another curve and another text were the first group's after a run.
    def told_apart(kind):
        def build():
            roots = []
            for i in range(3):
                roots.append(holder(f"r{i}", i * 9))
                if kind == "FONT":
                    data = bpy.data.curves.new("sign", "FONT")
                    data.body = f"Room 10{i}"
                else:
                    data = bpy.data.curves.new("path", "CURVE")
                    data.splines.new("POLY").points.add(2 + i)
                new(f"r{i}_sign", data).parent = roots[-1]
            return roots
        return build
    for kind in ("FONT", "CURVE"):
        check_stays(f"a group's own {kind}", told_apart(kind), check_hierarchy=True, **leaf)
        texts = [(len(o.data.splines[0].points) if kind == "CURVE" else o.data.body)
                 for o in sorted(bpy.data.objects, key=lambda o: o.name) if o.name.endswith("_sign")]
        check(f"stays: each group's own {kind}, by what it holds",
              texts == ([3, 4, 5] if kind == "CURVE" else ["Room 100", "Room 101", "Room 102"]),
              texts)

    # What is parented to a vertex goes with the frame the mesh is in.
    def on_a_vertex():
        nodes = wedges(3)
        pin = cube("pin", (0, 3, 0), size=0.5)
        pin.parent, pin.parent_type, pin.parent_vertices = nodes[1], "VERTEX", (2, 0, 0)
        return nodes
    check_stays("what is parented to a vertex, parts apart", on_a_vertex, **apart_only)
    check_stays("what is parented to a vertex", on_a_vertex, [2, 1, 2],
                [("w1", "own followers")], **leaf)

    # An interrupt passed ``except Exception``, and left a copy half made.
    reset()
    nodes = wedges(3, turn=1)
    stood, meshes = picture(), [o.data for o in nodes]
    host = type(btk.AutoInstancer.HOST)
    wear = host._wear
    calls = []
    def interrupted(node, slots):
        calls.append(node)
        if len(calls) == 1:
            raise KeyboardInterrupt
        wear(node, slots)
    host._wear = staticmethod(interrupted)
    try:
        btk.AutoInstancer.run_once(nodes, verbose=False, **leaf)
        ended = "no interrupt"
    except KeyboardInterrupt:
        ended = "interrupted"
    finally:
        host._wear = staticmethod(wear)
    check("stays: an interrupt leaves no half-made copy",
          ended == "interrupted" and [o.data for o in nodes] == meshes
          and not lost(stood, picture()),
          f"{ended} {lost(stood, picture())}")

    # One a person stops in the midst: what was made stays whole, and one undo takes it back.
    reset()
    nodes = [cube(f"box{i}", (5 * i, 0, 0), size=1 + i // 3) for i in range(6)]
    bpy.context.view_layer.update()
    stood = picture()
    bpy.ops.ed.undo_push(message="before")
    try:
        btk.AutoInstancer.run_once(
            nodes, verbose=False, **leaf,
            progress_callback=lambda done, _, at: at != "Making instances" or not done)
        ended = "no stop"
    except ptk.OperationCancelled:
        ended = "stopped"
    made, moved = len({o.data for o in nodes}), lost(stood, picture())
    bpy.ops.ed.undo()  # the objects are read anew: undo makes others
    back = len({bpy.data.objects[f"box{i}"].data for i in range(6)})
    check("stays: a run a person stops is one undo",
          (ended, made, back) == ("stopped", 4, 6) and not moved,
          f"{ended} {made} {back} {moved}")

    # ------------------------------------------------------------------ combined meshes
    # Like any others: those that show the same become one, and a restore after it gives
    # each back what it shows.
    btk.CoreUtils.ensure_image_deps()  # Blender ships no Pillow
    from PIL import Image

    combine = btk.TextureCombine
    artifacts = ptk.TempArtifacts("auto_instancer_combine_btk_test", policy="scoped")
    combined_dir = artifacts.dir_path()

    def crates(wears):
        """A crate wearing each of *wears* (``A`` or ``B``), alike in all else; one of a
        small letter reads another part of the map."""
        reset()
        for name in combine.names():
            combine.forget(name)
        made = {}
        for name, color in (("A", (255, 0, 0)), ("B", (0, 0, 255))):
            path = os.path.join(combined_dir, f"mat{name}.png")
            Image.fromarray(np.full((32, 32, 3), color, np.uint8)).save(path)
            made[name] = mat = bpy.data.materials.new(f"mat{name}")
            btk.MatUtils.get_node_tree(mat, create=True)
            shader = next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
            texture = mat.node_tree.nodes.new("ShaderNodeTexImage")
            texture.image = bpy.data.images.load(path)
            mat.node_tree.links.new(texture.outputs["Color"], shader.inputs["Base Color"])
        nodes = []
        for i, wear in enumerate(wears):
            nodes.append(wedge(f"crate{i}", (i * 9, 0, 0)))
            nodes[-1].data.materials.append(made[wear.upper()])
            if wear.islower():
                for item in nodes[-1].data.uv_layers.active.data:
                    item.uv *= 0.5
        return nodes

    def shown(nodes):
        """The UV of each corner and the material of each face, of each of *nodes*."""
        return [
            (np.array([item.uv[:] for item in o.data.uv_layers.active.data]),
             [o.material_slots[p.material_index].material.name for p in o.data.polygons])
            for o in nodes
        ]

    def same(one, other):
        return all(a[1] == b[1] and np.allclose(a[0], b[0], atol=1e-5)
                   for a, b in zip(one, other))

    def check_combined(name, wears, users):
        """A run over combined crates changes nothing drawn, and a restore after it gives
        each its own back; its meshes have *users* each."""
        nodes = crates(wears)
        first = shown(nodes)
        combine(log_level="ERROR").combine(
            nodes, name="kit", map_size=64, output_dir=combined_dir)
        stood = shown(nodes)
        try:
            btk.AutoInstancer.run_once(
                nodes, is_static=False, verbose=False, log_level="CRITICAL", **leaf)
        except Exception as error:  # noqa: BLE001 - one case's, not the rest's
            check(f"combined: {name}", False, repr(error))
            return
        kept, shared = same(stood, shown(nodes)), [o.data.users for o in nodes]
        combine(log_level="ERROR").restore("kit")
        back = same(first, shown(nodes))
        check(f"combined: {name}",
              kept and back and shared == users and combine.names() == [],
              f"drawn {kept} restored {back} users {shared} {combine.names()}")

    check_combined("equal ones become one and go back together", "AAAAB", [4] * 4 + [1])
    check_combined("what wore another material stays", "AABB", [2] * 4)
    check_combined("what read another part of the map stays", "AAaa", [2] * 4)
    artifacts.cleanup()

    # ------------------------------------------------------------- run_once(select=True)
    reset()
    a = wedge("SEL1", (0, 0, 0))
    b = wedge("SEL2", (6, 0, 0))
    btk.CoreUtils.select([])
    made = btk.AutoInstancer.run_once(  # dynamic: instanced however simple
        [a, b], is_static=False, combine_non_instanced=False, select=True, verbose=False
    )
    check("run_once(select=True) selects and returns what it made",
          bool(made) and set(bpy.context.view_layer.objects.selected) == set(made),
          str(made))

    # --- it leaves Sculpt Mode before its step opens, and an undo there still takes it back --
    if HERE not in sys.path:
        sys.path.insert(0, HERE)
    from scene_states import undone_in_sculpt_mode

    reset()
    cube("A", (0, 0, 0))
    cube("B", (5, 0, 0))
    fault = undone_in_sculpt_mode(
        lambda: AutoInstancer.run_once(
            [bpy.data.objects["A"], bpy.data.objects["B"]], is_static=False, combine_non_instanced=False, verbose=False
        )
    )
    check("in Sculpt Mode, one undo takes it back", not fault, fault)

except Exception as e:
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())

ok = all(l.startswith("OK") for l in lines)
print("===AUTO-INSTANCER===")
print("\n".join(lines))
print("===RESULT: PASS===" if ok else "===RESULT: FAIL===")
