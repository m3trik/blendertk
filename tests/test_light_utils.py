"""blendertk light_utils (world HDRI) headless test.
Run: blender --background --factory-startup --python blendertk/tests/test_light_utils.py
"""

import sys
import os
import math
import tempfile
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
MONO = os.path.dirname(REPO)
for p in (REPO, os.path.join(MONO, "pythontk")):
    if p not in sys.path:
        sys.path.insert(0, p)

lines = []


def check(name, cond, detail=""):
    lines.append(
        f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail else ''}"
    )


try:
    import bpy
    import blendertk as btk

    # generated .hdr fixtures (cleaned in teardown)
    tmp_dir = tempfile.mkdtemp(prefix="btk_hdr_")
    paths = []
    for n in ("env_a", "env_b"):
        img = bpy.data.images.new(n, 8, 4, float_buffer=True)
        img.file_format = "HDR"
        p = os.path.join(tmp_dir, f"{n}.hdr")
        img.filepath_raw = p
        img.save()
        paths.append(p)

    check("no btk environment in a fresh scene", btk.get_world_hdri() is None)

    # ---- set: builds the node rig and applies levels
    world = btk.set_world_hdri(paths[0], strength=2.0, rotation=90.0, visible=True)
    check("set returns the scene world", world is bpy.context.scene.world)
    state = btk.get_world_hdri()
    check(
        "get reports the map",
        state is not None and os.path.basename(state["filepath"]) == "env_a.hdr",
        f"state={state}",
    )
    check("strength applied", abs(state["strength"] - 2.0) < 1e-6)
    check(
        "rotation roundtrips (degrees)",
        abs(state["rotation"] - 90.0) < 1e-4,
        f"rot={state['rotation']:.3f}",
    )
    check(
        "visible -> opaque background",
        state["visible"] and not bpy.context.scene.render.film_transparent,
    )

    nt = world.node_tree
    env = nt.nodes.get("btk_hdri_env")
    bg = next(n for n in nt.nodes if n.bl_idname == "ShaderNodeBackground")
    out = next(n for n in nt.nodes if n.bl_idname == "ShaderNodeOutputWorld")
    # NB: bpy recreates RNA wrappers per access — compare with ==, never `is`.
    check(
        "env -> background -> output linked",
        any(lk.from_node == env and lk.to_node == bg for lk in nt.links)
        and any(lk.from_node == bg and lk.to_node == out for lk in nt.links),
    )
    mapping = nt.nodes.get("btk_hdri_mapping")
    check(
        "mapping drives the env vector",
        any(lk.from_node == mapping and lk.to_node == env for lk in nt.links),
    )
    check(
        "mapping rotation in radians",
        abs(mapping.inputs["Rotation"].default_value[2] - math.radians(90)) < 1e-6,
    )

    # ---- update in place: same nodes, new map + levels
    node_count = len(nt.nodes)
    btk.set_world_hdri(paths[1], strength=0.5, rotation=180.0, visible=False)
    check(
        "update reuses the node rig",
        len(nt.nodes) == node_count,
        f"{node_count} -> {len(nt.nodes)}",
    )
    state = btk.get_world_hdri()
    check("update swaps the map", os.path.basename(state["filepath"]) == "env_b.hdr")
    check(
        "invisible -> transparent film",
        not state["visible"] and bpy.context.scene.render.film_transparent,
    )

    # ---- levels-only update (filepath=None keeps the map)
    btk.set_world_hdri(None, strength=3.0, rotation=45.0, visible=True)
    state = btk.get_world_hdri()
    check(
        "levels-only update keeps the map",
        os.path.basename(state["filepath"]) == "env_b.hdr",
    )
    check(
        "levels-only update applies",
        abs(state["strength"] - 3.0) < 1e-6
        and abs(state["rotation"] - 45.0) < 1e-4
        and state["visible"],
    )

    # ---- clear removes the managed env / mapping / coord nodes (Clear Network)
    check("clear removes a managed environment", btk.clear_world_hdri() is True)
    check("get is None after clear", btk.get_world_hdri() is None)
    check(
        "cleared nodes are gone",
        nt.nodes.get("btk_hdri_env") is None
        and nt.nodes.get("btk_hdri_mapping") is None,
    )
    check(
        "clear on an already-clear world returns False", btk.clear_world_hdri() is False
    )

    # ---- levels-only with nothing assigned -> ValueError (env node already cleared above)
    for img in list(bpy.data.images):
        bpy.data.images.remove(img)
    try:
        btk.set_world_hdri(None)
        check("levels-only without a map raises", False)
    except ValueError:
        check("levels-only without a map raises", True)

    # ---- world ray visibility (Cycles diffuse/glossy — the aiDiffuse/aiSpecular analog) ----
    if bpy.context.scene.world is None:
        bpy.context.scene.world = bpy.data.worlds.new("W")
    rv = btk.set_world_ray_visibility(diffuse=False, glossy=True)
    check(
        "ray visibility reports the applied state",
        rv is not None and rv["diffuse"] is False and rv["glossy"] is True,
        str(rv),
    )
    check(
        "get_world_ray_visibility round-trips",
        btk.get_world_ray_visibility() == {"diffuse": False, "glossy": True},
    )
    # partial update leaves the unspecified component untouched
    btk.set_world_ray_visibility(diffuse=True)
    check(
        "partial ray-visibility update keeps glossy",
        btk.get_world_ray_visibility() == {"diffuse": True, "glossy": True},
    )

    # ---- world importance-sampling resolution (Cycles sample_map_resolution = Arnold Resolution) ----
    bpy.context.scene.render.engine = (
        "CYCLES"  # world.cycles is a Cycles-addon namespace
    )
    applied = btk.set_world_importance_resolution(2048)
    w = bpy.context.scene.world
    check(
        "importance resolution switches to MANUAL and applies the map size",
        applied == 2048
        and w.cycles.sampling_method == "MANUAL"
        and w.cycles.sample_map_resolution == 2048,
        f"applied={applied}",
    )
    check(
        "get_world_importance_resolution round-trips in MANUAL",
        btk.get_world_importance_resolution() == 2048,
    )
    # 0/None restores AUTOMATIC sampling and reports None (Cycles sizes the map itself)
    check(
        "importance resolution 0 restores AUTOMATIC + reports None",
        btk.set_world_importance_resolution(0) is None
        and w.cycles.sampling_method == "AUTOMATIC"
        and btk.get_world_importance_resolution() is None,
    )

    # ---- HdrManager: mayatk's environment API over the world shader ---------
    # (what tentacle's HDR Manager panel drives; the world-HDRI functions above
    # are its engine)
    btk.clear_world_hdri()
    btk.set_world_importance_resolution(0)
    mgr = btk.HdrManager()
    check(
        "HdrManager: no environment -> hdr_env None, the levels at defaults",
        mgr.hdr_env is None
        and mgr.hdr_file_path is None
        and (mgr.rotation, mgr.intensity, mgr.exposure) == (0.0, 1.0, 0.0),
    )
    mgr.rotation = 45.0  # no environment: a no-op, as on mayatk's missing skydome
    check("HdrManager: a level without an environment is a no-op", btk.get_world_hdri() is None)

    world = mgr.create_network(
        hdrMap=paths[0],
        hdrMapVisibility=False,
        intensity=2.0,
        exposure=1.0,
        rotation=90.0,
        resolution=4096,
        samples=8,
        diffuse=0.0,
        specular=1.0,
        preview=True,
    )
    state = btk.get_world_hdri()
    check(
        "HdrManager.create_network builds the environment from the knobs given",
        world == bpy.context.scene.world  # == : bpy hands out fresh wrappers
        and state is not None
        and os.path.basename(state["filepath"]) == "env_a.hdr"
        and abs(state["strength"] - 4.0) < 1e-6
        and abs(state["rotation"] - 90.0) < 1e-4
        and state["visible"] is False,
        f"state={state}",
    )
    check(
        "a build keeps Cycles' automatic map size (resolution reads None)",
        mgr.resolution is None
        and bpy.context.scene.world.cycles.sampling_method == "AUTOMATIC",
    )
    check(
        "a build sets the ray visibility from diffuse / specular",
        (mgr.diffuse, mgr.specular) == (0.0, 1.0),
    )

    mgr.hdr_env = paths[1]
    state = btk.get_world_hdri()
    check(
        "hdr_env swaps the map in place, the levels kept",
        os.path.basename(state["filepath"]) == "env_b.hdr"
        and abs(state["strength"] - 4.0) < 1e-6
        and abs(state["rotation"] - 90.0) < 1e-4
        and state["visible"] is False,
        f"state={state}",
    )
    bad = os.path.join(tmp_dir, "partial.hdr")
    with open(bad, "wb") as fh:  # a 2:1 header whose scanlines never arrive
        fh.write(b"#?RADIANCE\nFORMAT=32-bit_rle_rgbe\n\n-Y 16 +X 32\n\x02\x02\x00\x20")
    mgr.hdr_env = bad
    check(
        "hdr_env refuses an incomplete image",
        os.path.basename(btk.get_world_hdri()["filepath"]) == "env_b.hdr",
    )
    os.remove(bad)

    mgr.rotation = 180.0
    mgr.intensity = 0.5
    mgr.exposure = 0.0
    mgr.visibility = True
    state = btk.get_world_hdri()
    check(
        "each level knob writes the environment",
        abs(state["rotation"] - 180.0) < 1e-4
        and abs(state["strength"] - 0.5) < 1e-6
        and state["visible"] is True
        and mgr.visibility is True,
        f"state={state}",
    )
    mgr.resolution = 2048
    check(
        "resolution switches Cycles to a manual map size",
        mgr.resolution == 2048
        and bpy.context.scene.world.cycles.sampling_method == "MANUAL",
    )
    mgr.create_network(hdrMap=paths[0], resolution=1024)
    check("a build applies resolution while the size is manual", mgr.resolution == 1024)
    check(
        "KNOBS are settable properties; samples / preview are mayatk's alone",
        all(
            isinstance(getattr(btk.HdrManager, k, None), property)
            and getattr(btk.HdrManager, k).fset is not None
            for k in btk.HdrManager.KNOBS
        )
        and "samples" not in btk.HdrManager.KNOBS
        and "preview" not in btk.HdrManager.KNOBS,
    )
    ran = []
    btk.HdrManager.defer_apply(lambda: ran.append(1))
    check("defer_apply runs the edit at once", ran == [1])
    mgr.clear()
    check(
        "clear removes the environment",
        mgr.hdr_env is None and btk.get_world_hdri() is None,
    )
    # import_hdrs: the panel's Add (pythontk's FileUtils.import_files into the
    # texture folder it is handed), on mayatk's signature.
    import inspect

    params = inspect.signature(btk.HdrManager.import_hdrs).parameters
    check(
        "import_hdrs has mayatk's signature",
        [(p.name, p.default) for p in params.values()]
        == [
            ("paths", inspect.Parameter.empty),
            ("folder", inspect.Parameter.empty),
            ("mode", "copy"),
            ("on_conflict", "reuse"),
            ("strict", False),
        ],
    )
    tex_dir = os.path.join(tmp_dir, "sourceimages")
    os.makedirs(tex_dir)
    partial = os.path.join(tmp_dir, "partial.hdr")
    with open(partial, "wb") as fh:  # a 2:1 header whose scanlines never arrive
        fh.write(b"#?RADIANCE\nFORMAT=32-bit_rle_rgbe\n\n-Y 16 +X 32\n\x02\x02\x00\x20")
    imported = btk.HdrManager.import_hdrs([paths[0], partial], tex_dir)
    copied = os.path.normpath(os.path.join(tex_dir, "env_a.hdr"))
    check(
        "import_hdrs copies a complete HDR into sourceimages, leaves an incomplete out",
        imported["added"] == [copied]
        and os.path.isfile(copied)
        and [source for source, _ in imported["skipped"]] == [partial]
        and imported["io"] is True,
        f"result={imported}",
    )
    try:
        btk.HdrManager.import_hdrs([paths[0]], "")
        refused = ""
    except ValueError as error:
        refused = str(error)
    linked = btk.HdrManager.import_hdrs([paths[0]], None, mode="link")
    check(
        "import_hdrs: a copy needs a project, a link does not",
        "set a project" in refused and linked["added"] == [paths[0]],
        f"refused={refused!r} linked={linked}",
    )
    for p in (copied, partial):
        if os.path.exists(p):
            os.remove(p)
    os.rmdir(tex_dir)
    btk.set_world_importance_resolution(0)

    # ---- scale_light_energy: the Maya->Cycles unit dial ----------------------
    # Relative, so it corrects the crossing without flattening the artist's own
    # relative brightnesses -- and must not compound on a SHARED light datablock.
    # The factory-startup scene ships its own "Light" -- clear it so "every light in
    # the file" is a set this test actually controls.
    for _stray in [o for o in bpy.data.objects if o.type == "LIGHT"]:
        bpy.data.objects.remove(_stray, do_unlink=True)
    key = bpy.data.objects.new("KeyLight", bpy.data.lights.new("KeyData", "POINT"))
    bpy.context.scene.collection.objects.link(key)
    key.data.energy = 100.0
    rim = bpy.data.objects.new("RimLight", bpy.data.lights.new("RimData", "POINT"))
    bpy.context.scene.collection.objects.link(rim)
    rim.data.energy = 25.0

    scaled = btk.LightUtils.scale_light_energy(2.0)
    check(
        "scale_light_energy reports every light's NEW power",
        scaled == {"KeyLight": 200.0, "RimLight": 50.0},
        f"{scaled}",
    )
    check(
        "relative brightnesses are preserved (4:1 before and after)",
        scaled["KeyLight"] / scaled["RimLight"] == 4.0,
    )
    check("1.0 is a no-op", btk.LightUtils.scale_light_energy(1.0) == scaled)

    # A linked duplicate shares the datablock; scaling is relative, so touching it
    # once per OBJECT would square the multiplier instead of applying it.
    shared = bpy.data.objects.new("KeyLightCopy", key.data)
    bpy.context.scene.collection.objects.link(shared)
    both = btk.LightUtils.scale_light_energy(2.0, [key, shared])
    check(
        "a shared light datablock scales once, not once per user",
        both == {"KeyLight": 400.0, "KeyLightCopy": 400.0},
        f"{both}",
    )
    check("an explicit subset leaves the others alone", rim.data.energy == 50.0)
    check(
        "no lights matched -> empty, no raise",
        btk.LightUtils.scale_light_energy(2.0, []) == {},
    )

    # --- world_emits: "is the world a light source?" ------------------------
    # Cycles' analog of an aiSkyDomeLight, so an HDRI-only scene has no LIGHT
    # object yet is genuinely lit. Backs the Lightmap Baker's pre-bake guard.
    w = bpy.data.worlds.new("emit_probe")
    btk.MatUtils.get_node_tree(w, create=True)
    bg = next(n for n in w.node_tree.nodes if n.type == "BACKGROUND")

    bg.inputs["Strength"].default_value = 1.0
    bg.inputs["Color"].default_value = (0.5, 0.5, 0.5, 1.0)
    check(
        "world_emits: a lit background is a light source",
        btk.LightUtils.world_emits(w) is True,
    )

    bg.inputs["Strength"].default_value = 0.0
    check("world_emits: zero strength is not", btk.LightUtils.world_emits(w) is False)

    bg.inputs["Strength"].default_value = 1.0
    bg.inputs["Color"].default_value = (0.0, 0.0, 0.0, 1.0)
    check(
        "world_emits: a black background is not", btk.LightUtils.world_emits(w) is False
    )

    check(
        "world_emits: no world at all is not", btk.LightUtils.world_emits(None) is False
    )

    # A linked Strength/Color (HDRI texture, driver, node group) can't be read
    # statically -- assume lit rather than cry "unlit" at a correct setup.
    bg.inputs["Color"].default_value = (0.5, 0.5, 0.5, 1.0)
    tex = w.node_tree.nodes.new("ShaderNodeTexEnvironment")
    w.node_tree.links.new(tex.outputs["Color"], bg.inputs["Color"])
    check(
        "world_emits: a linked background input is assumed lit",
        btk.LightUtils.world_emits(w) is True,
    )

    # ...but a READABLE zero strength is definitive, whatever drives the
    # color -- the linked-input escape hatch must not outrank it.
    bg.inputs["Strength"].default_value = 0.0
    check(
        "world_emits: zero strength beats a linked colour (HDRI at 0 is dark)",
        btk.LightUtils.world_emits(w) is False,
    )

    # The flat-color fallback is for a TREELESS world. It can't be built on 5.x
    # (every world ships a tree, and `use_nodes = False` is deprecated and does
    # not stick -- probed), so the tree's presence, never `use_nodes`, is what
    # selects the branch. Pinned here so the deprecated attribute can't creep back.
    # The flag is probed only where the build still declares it: 6.0 removes it.
    bg.inputs["Strength"].default_value = 1.0
    has_flag = w.bl_rna.properties.get("use_nodes") is not None
    if has_flag:
        w.use_nodes = False  # probe: deprecated use_nodes
    flag = w.use_nodes if has_flag else "absent"  # probe: deprecated use_nodes
    check(
        "world_emits: ignores the deprecated use_nodes flag (reads the tree)",
        w.node_tree is not None and btk.LightUtils.world_emits(w) is True,
        f"use_nodes read back as {flag}",
    )

    # Omitted arg = "ask the scene"; an explicit None = "no world" (they must
    # stay distinguishable -- callers forward a possibly-None scene.world).
    bg.inputs["Strength"].default_value = 1.0
    scene_world_backup = bpy.context.scene.world
    bpy.context.scene.world = w
    check(
        "world_emits: defaults to the scene world", btk.LightUtils.world_emits() is True
    )
    bpy.context.scene.world = None
    check(
        "world_emits: a scene with no world is not lit by one",
        btk.LightUtils.world_emits() is False,
    )
    bpy.context.scene.world = scene_world_backup
    bpy.data.worlds.remove(w)

    # --- set_world_environment: flat-ambient path --------------------------
    # Untested until now, and it hand-rolled the find-or-create-world-and-tree
    # dance (incl. an UNGUARDED deprecated `use_nodes = True`) instead of
    # calling _world_node_tree. These pin the rerouted behavior, especially
    # the no-world-at-all case the hand-rolled version existed to cover.
    bpy.context.scene.world = None
    desc = btk.LightUtils.set_world_environment(color=(0.1, 0.2, 0.3), strength=2.0)
    world = bpy.context.scene.world
    check(
        "set_world_environment creates a world when the scene has none",
        world is not None and world.node_tree is not None,
        f"{world}",
    )
    bg = next((n for n in world.node_tree.nodes if n.type == "BACKGROUND"), None)
    check(
        "flat ambient wires a Background node with the requested colour/strength",
        bg is not None
        and all(
            abs(a - b) < 1e-5
            for a, b in zip(bg.inputs["Color"].default_value[:3], (0.1, 0.2, 0.3))
        )
        and abs(bg.inputs["Strength"].default_value - 2.0) < 1e-5,
        f"{tuple(bg.inputs['Color'].default_value) if bg else None}",
    )
    check(
        "the Background reaches the World Output", bool(bg.outputs["Background"].links)
    )
    check("it reports what it applied", "flat ambient" in desc and "2.0" in desc, desc)
    check(
        "a flat-ambient world is a light source",
        btk.LightUtils.world_emits(world) is True,
    )
    # Re-running on an EXISTING world updates in place rather than stacking nodes.
    btk.LightUtils.set_world_environment(color=(0.5, 0.5, 0.5), strength=1.0)
    bgs = [n for n in bpy.context.scene.world.node_tree.nodes if n.type == "BACKGROUND"]
    check(
        "a second call updates in place (one Background node)",
        len(bgs) == 1,
        f"{len(bgs)} background node(s)",
    )

    for p in paths:
        os.remove(p)
    os.rmdir(tmp_dir)

    # --- lights_from_geometry the way the Lighting menu calls it (mayatk's call) ---
    from mathutils import Vector

    for o in list(bpy.data.objects):
        bpy.data.objects.remove(o, do_unlink=True)
    bpy.ops.mesh.primitive_cube_add(size=1, location=(0, 0, 0))
    lf_plate = bpy.context.view_layer.objects.active  # a floor-level fixture plate
    lf_plate.scale = (2.0, 0.5, 0.02)
    bpy.ops.mesh.primitive_plane_add(size=8, location=(0, 0, 6))  # the ceiling
    bpy.context.view_layer.update()
    btk.CoreUtils.select([])
    check(
        "lights_from_geometry(None), nothing selected -> []",
        btk.LightUtils.lights_from_geometry() == [],
    )
    btk.CoreUtils.select([lf_plate])
    made = btk.LightUtils.lights_from_geometry(None, intensity=250.0, cluster="shell")
    lamp = bpy.data.objects.get(made[0]) if made else None
    check(
        "...the selection; intensity is its power; specular off by default",
        lamp is not None
        and abs(lamp.data.energy - 250.0) < 1e-6
        and lamp.data.specular_factor == 0.0,
        str(made),
    )
    bpy.context.view_layer.update()
    aim = lamp.matrix_world.to_quaternion() @ Vector((0, 0, -1)) if lamp else Vector()
    check(
        "...aimed at the scene's centre: UP from a floor plate under a ceiling",
        aim.z > 0.9,
        f"aim.z={aim.z:.3f}",
    )
    btk.LightUtils.remove_lights()

except Exception:
    traceback.print_exc()
    lines.append("FAIL unhandled exception")

print("\n".join(lines))
ok = all(ln.startswith("OK") for ln in lines) and lines
print(
    f"===RESULT: {'PASS' if ok else 'FAIL'}=== ({sum(1 for ln in lines if ln.startswith('OK'))}/{len(lines)})"
)
