"""blendertk UsdUtils feature test — export (selection / whole-scene / usdz) + import
round-trip over Blender's native USD runtime (mirror of mayatk's ``env_utils.usd``),
plus cross-validation of pythontk's zero-dep USD author/packager against Blender's
bundled ``pxr`` and importer.

Run: blender --background --factory-startup --python blendertk/tests/test_usd.py
"""

import sys
import os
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
    import pythontk as ptk
    import blendertk as btk
    from blendertk.env_utils.usd import UsdUtils

    check("btk.UsdUtils resolves from env_utils.usd", btk.UsdUtils is UsdUtils)
    check(
        "USD helpers are class-only (not flat on btk)",
        btk.UsdUtils.export_selection_usd is UsdUtils.export_selection_usd
        and not hasattr(btk, "import_usd")
        and not hasattr(btk, "export_selection_usd"),
    )
    check("EXTENSIONS shared with pythontk", UsdUtils.EXTENSIONS == ptk.USD_EXTENSIONS)

    def reset():
        bpy.ops.object.select_all(action="DESELECT")
        for o in list(bpy.data.objects):
            bpy.data.objects.remove(o, do_unlink=True)

    tmp = tempfile.mkdtemp(prefix="btk_usd_")

    # ---- UsdUtils.export(objects=...) + import round-trip -------------------
    reset()
    bpy.ops.mesh.primitive_cube_add()
    cube = bpy.context.active_object
    cube.name = "UsdExportCube"

    out = os.path.join(tmp, "rt.usdc")
    written = UsdUtils.export(filepath=out, objects=[cube])
    check(
        "UsdUtils.export writes the file",
        written == out and os.path.isfile(out) and os.path.getsize(out) > 0,
    )
    # No path: a fresh ptk.TempArtifacts folder per write (its textures/ beside
    # it), never <system temp>/<stem>_bridge.usd + a shared <temp>/textures.
    first = UsdUtils.export(objects=[cube])
    second = UsdUtils.export(objects=[cube])
    _root = os.path.normcase(os.path.realpath(ptk.TempArtifacts.root()))
    check(
        "a default USD export is a fresh temp artifact named for the file",
        all(
            os.path.normcase(os.path.realpath(p)).startswith(_root)
            and os.path.basename(p) == "untitled_bridge.usd"
            and os.path.isfile(p)
            for p in (first, second)
        )
        and os.path.dirname(first) != os.path.dirname(second),
        f"{first} / {second}",
    )
    check("pythontk sniffs the export as crate", ptk.UsdFile.sniff(out) == "usdc")

    reset()
    created = UsdUtils.import_usd(out)
    check(
        "import_usd returns the created objects",
        len(created) >= 1,
        f"{[o.name for o in created]}",
    )
    check(
        "import_usd adds a mesh to the scene",
        any(o.type == "MESH" for o in bpy.data.objects),
    )

    # ---- .usd auto-append + parent-dir creation -----------------------------
    reset()
    bpy.ops.mesh.primitive_cube_add()
    nested = os.path.join(tmp, "sub", "dir", "noext")  # no extension, missing dirs
    w2 = UsdUtils.export(filepath=nested, objects=[bpy.context.active_object])
    check(
        "export appends .usd and creates parent dirs",
        w2 == nested + ".usd" and os.path.isfile(nested + ".usd"),
    )

    # ---- selection_only=False exports the whole scene -----------------------
    reset()
    bpy.ops.mesh.primitive_cube_add(location=(0, 0, 0))
    bpy.ops.mesh.primitive_cube_add(location=(5, 0, 0))
    bpy.ops.object.select_all(action="DESELECT")  # nothing selected
    all_out = os.path.join(tmp, "all.usda")
    written_all = UsdUtils.export(filepath=all_out, selection_only=False)
    check(
        "export(selection_only=False) ignores selection + writes",
        written_all == all_out and os.path.isfile(all_out),
    )
    check("usda export is a text layer", ptk.UsdFile.sniff(all_out) == "usda")
    reset()
    created_all = UsdUtils.import_usd(all_out)
    check(
        "whole-scene export round-trips both meshes",
        sum(1 for o in created_all if o.type == "MESH") == 2,
        f"{[o.name for o in created_all]}",
    )

    # ---- selection export with nothing selected raises ----------------------
    reset()
    try:
        UsdUtils.export(filepath=os.path.join(tmp, "no_sel.usd"))
        check("export with empty selection -> RuntimeError", False)
    except RuntimeError:
        check("export with empty selection -> RuntimeError", True)

    # ---- unknown option is dropped, not fatal -------------------------------
    reset()
    bpy.ops.mesh.primitive_cube_add()
    opt_out = os.path.join(tmp, "opt.usd")
    UsdUtils.export(
        filepath=opt_out,
        objects=[bpy.context.active_object],
        not_a_real_usd_option=True,
    )
    check(
        "unknown usd_export option dropped (export still writes)",
        os.path.isfile(opt_out),
    )
    # The shared option sets spell an option as every Blender version does: one
    # this Blender spells otherwise is handed over in its own spelling, one it
    # does without goes unsaid. Only a name no version knows is warned, once.
    import logging as _log_mod

    class _Warned(_log_mod.Handler):
        def __init__(self):
            super().__init__(_log_mod.WARNING)
            self.messages = []

        def emit(self, record):
            self.messages.append(record.getMessage())

    warned = _Warned()
    usd_logger = _log_mod.getLogger("blendertk.env_utils.usd")
    usd_logger.addHandler(warned)
    try:
        UsdUtils.export(
            filepath=os.path.join(tmp, "opt_spelled.usda"),
            objects=[bpy.context.active_object],
            not_a_real_usd_option=True,
            **UsdUtils.DELIVERABLE_EXPORT_OPTIONS,
        )
    finally:
        usd_logger.removeHandler(warned)
    options = [m for m in warned.messages if "option" in m]
    check(
        "usd_export options: an unknown name is warned once, the deliverable's own set never",
        len(options) == 1
        and "not_a_real_usd_option" in options[0]
        and not [name for name in UsdUtils.DELIVERABLE_EXPORT_OPTIONS if name in options[0]],
        options,
    )

    # ---- native .usdz export + spec verification via pythontk ---------------
    reset()
    bpy.ops.mesh.primitive_uv_sphere_add()
    z_out = os.path.join(tmp, "pkg.usdz")
    written_z = UsdUtils.export(filepath=z_out, objects=[bpy.context.active_object])
    z_ok = os.path.isfile(z_out) and os.path.getsize(z_out) > 0
    check(".usdz export writes a package (scratch layer, shared packager)", z_ok)
    if z_ok:
        report = ptk.UsdzPackager.verify(z_out)
        check(
            "Blender's usdz passes pythontk's spec verifier",
            report["valid"],
            "; ".join(report["issues"][:3]),
        )
        reset()
        created_z = UsdUtils.import_usd(z_out)
        check("usdz round-trips back in", any(o.type == "MESH" for o in created_z))

    # ---- import_usd missing file -> FileNotFoundError -----------------------
    try:
        UsdUtils.import_usd(os.path.join(tmp, "does_not_exist.usd"))
        check("import_usd missing file -> FileNotFoundError", False)
    except FileNotFoundError:
        check("import_usd missing file -> FileNotFoundError", True)

    # ---- an opacity that is coverage is an alpha, whatever states it --------
    # Blender's importer takes an opacity that is a value, or a map of its own, for
    # glass (Transmission), though the surface says it is coverage: a delivered
    # USD's soft shadow arrived as a sheet of black glass (2026-12-07).
    from blendertk.env_utils.upstream_patches import _opacity_layer

    def opacities(imported):
        read = {}
        for obj in (o for o in imported if o.type == "MESH"):
            nodes = obj.data.materials[0].node_tree.nodes
            surface = next(n for n in nodes if n.type == "BSDF_PRINCIPLED")
            read[obj.name] = {}
            for name in ("Alpha", "Transmission Weight"):
                socket = surface.inputs[name]
                source = socket.links[0].from_node.type if socket.links else None
                read[obj.name][name] = source or round(socket.default_value, 3)
            read[obj.name]["math"] = sum(n.type == "MATH" for n in nodes)
        return read

    reset()
    covered = opacities(UsdUtils.import_usd(_opacity_layer(tmp)))
    check(
        "usd: a coverage of one value is the material's alpha",
        covered["even"] == {"Alpha": 0.3, "Transmission Weight": 0.0, "math": 0},
        covered["even"],
    )
    check(
        "usd: a coverage map is wired to the alpha",
        covered["soft"]
        == {"Alpha": "SEPARATE_COLOR", "Transmission Weight": 0.0, "math": 0},
        covered["soft"],
    )
    check(
        "usd: a glass stays one",
        covered["glass"] == {"Alpha": 1.0, "Transmission Weight": 0.7, "math": 0},
        covered["glass"],
    )
    check(
        "usd: the import leaves no hook of its own registered",
        not [c for c in bpy.types.USDHook.__subclasses__() if c.is_registered],
        [c.__name__ for c in bpy.types.USDHook.__subclasses__()],
    )

    # ---- CROSS-VALIDATION: pythontk's zero-dep author vs the real runtime ---
    # Author an OBJ->USDZ with NO pxr/DCC, then make Blender's importer and its
    # bundled pxr accept it — the strongest available proof the hand-authored
    # usda + zip-alignment packaging are spec-correct.
    obj_dir = os.path.join(tmp, "objsrc")
    os.makedirs(obj_dir)
    with open(os.path.join(obj_dir, "quad.obj"), "w") as fh:
        fh.write(
            "mtllib quad.mtl\nv 0 0 0\nv 1 0 0\nv 1 1 0\nv 0 1 0\n"
            "vt 0 0\nvt 1 0\nvt 1 1\nvt 0 1\nvn 0 0 1\n"
            "usemtl m\nf 1/1/1 2/2/1 3/3/1 4/4/1\n"
        )
    with open(os.path.join(obj_dir, "quad.mtl"), "w") as fh:
        fh.write("newmtl m\nmap_Kd quad_d.png\n")
    png = ptk.ImgUtils.encode_png(bytes((255, 255, 255, 255)), 1, 1)
    with open(os.path.join(obj_dir, "quad_d.png"), "wb") as fh:
        fh.write(png)

    authored = ptk.UsdMeshWriter.obj_to_usdz(os.path.join(obj_dir, "quad.obj"))
    check("ptk.obj_to_usdz authors a package", os.path.isfile(authored))

    reset()
    created_a = UsdUtils.import_usd(authored)
    quad = next((o for o in created_a if o.type == "MESH"), None)
    check(
        "Blender imports the zero-dep authored usdz",
        quad is not None,
        f"{[o.name for o in created_a]}",
    )
    if quad is not None:
        check(
            "authored quad has 4 verts / 1 face",
            len(quad.data.vertices) == 4 and len(quad.data.polygons) == 1,
        )
        check("authored quad has UVs", bool(quad.data.uv_layers))
        check(
            "authored material came through",
            len(quad.data.materials) >= 1,
            f"{[m.name for m in quad.data.materials if m]}",
        )

    try:
        from pxr import Usd, UsdGeom  # Blender bundles pxr

        stage = Usd.Stage.Open(authored)
        prim = stage.GetDefaultPrim() if stage else None
        check(
            "bundled pxr opens the authored usdz",
            stage is not None and prim and prim.IsValid(),
        )
        if stage is not None and prim and prim.IsValid():
            mesh = UsdGeom.Mesh(stage.GetPrimAtPath(f"{prim.GetPath()}/Geom"))
            check("pxr reads authored mesh data", len(mesh.GetPointsAttr().Get()) == 4)
    except ImportError:
        lines.append("OK  bundled pxr not present in this Blender (skipped)")

    # ---- bridge USD fast path: import_scene(.usd) skips headless Maya -------
    # A bogus maya_path proves the point: if the bridge tried to convert, the
    # discovery/require step would fail — a USD source must never reach it.
    reset()
    bpy.ops.mesh.primitive_cube_add()
    fp_out = os.path.join(tmp, "fastpath.usdc")
    UsdUtils.export(filepath=fp_out, objects=[bpy.context.active_object])
    reset()
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport

    imported_fp = MayaSceneImport(
        maya_path="X:/definitely/not/maya.exe", log_level="WARNING"
    ).import_scene(fp_out)
    check(
        "bridge USD fast path imports natively (no Maya involved)",
        any(getattr(o, "type", "") == "MESH" for o in imported_fp),
        f"{[getattr(o, 'name', o) for o in imported_fp]}",
    )

    # ---- interchange: Y-up, hidden objects, prim paths, primary UV set ------
    # Production pull 2026-08-22: a .blend landed in Maya rotated +90 X (Z-up
    # stage, mayaUsd converts nothing on import), its hidden bake-source set
    # visible (Blender's exporter skips hidden objects outright, so they were
    # never in the layer at all), and every mesh on UV set ``st``.
    check(
        "INTERCHANGE_EXPORT_OPTIONS convert to Y-up / -Z forward",
        UsdUtils.INTERCHANGE_EXPORT_OPTIONS.get("convert_orientation") is True
        and UsdUtils.INTERCHANGE_EXPORT_OPTIONS.get("export_global_up_selection") == "Y"
        and UsdUtils.INTERCHANGE_EXPORT_OPTIONS.get("export_global_forward_selection")
        == "NEGATIVE_Z",
    )
    check(
        "INTERCHANGE_IMPORT_OPTIONS read every prim, previews on",
        UsdUtils.INTERCHANGE_IMPORT_OPTIONS.get("import_visible_only") is False
        and UsdUtils.INTERCHANGE_IMPORT_OPTIONS.get("import_usd_preview") is True,
    )

    reset()
    bpy.ops.object.empty_add(location=(0, 0, 0))
    grp = bpy.context.active_object
    grp.name = "ic_grp"
    bpy.ops.mesh.primitive_cube_add(location=(0, 0, 5))
    up_cube = bpy.context.active_object
    up_cube.name = "ic_up"
    up_cube.parent = grp
    up_cube.data.uv_layers.new(name="lightmap")  # sorts AHEAD of map1 in USD
    up_cube.data.uv_layers.new(name="map1")
    bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0))
    monitor_hidden = bpy.context.active_object
    monitor_hidden.name = "ic_hidden.001"  # the importer's collision spelling
    monitor_hidden.parent = grp
    monitor_hidden.hide_viewport = True
    monitor_hidden.hide_render = True  # the exporter's RENDER evaluation skips it
    bpy.ops.mesh.primitive_cube_add(location=(-3, 0, 0))
    eye_hidden = bpy.context.active_object
    eye_hidden.name = "ic_eye_hidden"
    eye_hidden.hide_set(True)

    check(
        "hidden_objects: the monitor toggle and the eye, not the visible ones",
        sorted(o.name for o in UsdUtils.hidden_objects())
        == ["ic_eye_hidden", "ic_hidden.001"],
        str([o.name for o in UsdUtils.hidden_objects()]),
    )
    ic_away = bpy.data.collections.new("ic_away")
    bpy.context.scene.collection.children.link(ic_away)
    ic_home = up_cube.users_collection[0]
    ic_away.objects.link(up_cube)
    ic_home.objects.unlink(up_cube)
    ic_away.hide_viewport = True
    bpy.context.view_layer.update()
    check(
        "hidden_objects: one a hidden collection alone hides counts too",
        "ic_up" in {o.name for o in UsdUtils.hidden_objects()},
        str([o.name for o in UsdUtils.hidden_objects()]),
    )
    ic_home.objects.link(up_cube)
    bpy.data.collections.remove(ic_away)
    bpy.context.view_layer.update()
    check(
        "export_prim_path spells the exporter's prim (dots sanitized, parent chain)",
        UsdUtils.export_prim_path(monitor_hidden) == "/ic_grp/ic_hidden_001"
        and UsdUtils.export_prim_path(monitor_hidden, "/root")
        == "/root/ic_grp/ic_hidden_001",
        UsdUtils.export_prim_path(monitor_hidden),
    )
    check(
        "prim_path strips ONLY the importer's .NNN collision suffix",
        UsdUtils.prim_path(monitor_hidden) == "/ic_grp/ic_hidden"
        and UsdUtils.prim_path(up_cube) == "/ic_grp/ic_up",
    )

    ic_out = os.path.join(tmp, "interchange.usda")
    UsdUtils.export(
        filepath=ic_out,
        selection_only=False,
        **dict(UsdUtils.INTERCHANGE_EXPORT_OPTIONS, convert_scene_units="CENTIMETERS"),
    )
    check(
        "export restores the hidden state it revealed for the exporter",
        monitor_hidden.hide_viewport is True
        and monitor_hidden.hide_render is True
        and eye_hidden.hide_get() is True
        and up_cube.hide_viewport is False,
    )
    try:
        from pxr import Usd, UsdGeom

        stage = Usd.Stage.Open(ic_out)
        root = stage.GetPrimAtPath("/ic_grp")
        ops = {
            op.GetOpName(): tuple(round(v, 3) for v in op.Get())
            for op in UsdGeom.Xformable(root).GetOrderedXformOps()
        }
        check(
            "export: the stage is Y-up, the conversion baked on the ROOT prim",
            UsdGeom.GetStageUpAxis(stage) == "Y"
            and ops.get("xformOp:rotateXYZ", ())[:1] == (-90.0,)
            and ops.get("xformOp:scale") == (100.0, 100.0, 100.0),
            f"{UsdGeom.GetStageUpAxis(stage)} {ops}",
        )
        vis = {
            str(p.GetPath()): UsdGeom.Imageable(p).GetVisibilityAttr().Get()
            for p in stage.Traverse()
            if p.GetTypeName() == "Mesh"
        }
        check(
            "export: hidden objects are IN the layer, stamped invisible",
            vis.get("/ic_grp/ic_hidden_001") == "invisible"
            and vis.get("/ic_eye_hidden") == "invisible"
            and vis.get("/ic_grp/ic_up") == "inherited",
            str(vis),
        )
        del stage
    except ImportError:
        pass

    skip_out = os.path.join(tmp, "interchange_skip.usda")
    UsdUtils.export(filepath=skip_out, selection_only=False, include_hidden=False)
    try:
        from pxr import Usd

        stage = Usd.Stage.Open(skip_out)
        names = {str(p.GetPath()) for p in stage.Traverse()}
        check(
            "export(include_hidden=False): the exporter's own behavior, hidden skipped",
            any(n.endswith("/ic_grp/ic_up") for n in names)
            and not any(n.endswith("/ic_hidden_001") for n in names),
            str(sorted(names)),
        )
        del stage
    except ImportError:
        pass

    # A reader reports, it never guesses (ptk.UsdDelivery.report, 2026-12-06),
    # as the FBX import does: a plain stage at DEBUG alone, and a record the
    # stage's note names and it lacks, a warning naming it.
    import json as _json
    import logging as _logging
    import shutil as _shutil

    from pxr import Sdf

    class _Said(_logging.Handler):
        def __init__(self):
            super().__init__(_logging.DEBUG)
            self.records = []

        def emit(self, record):
            self.records.append((record.levelname, record.getMessage()))

    def usd_said(path):
        usd_log = _logging.getLogger("blendertk.env_utils.usd")
        handler, level = _Said(), usd_log.level
        usd_log.addHandler(handler)
        usd_log.setLevel(_logging.DEBUG)
        try:
            UsdUtils.import_scene(path)
        finally:
            usd_log.removeHandler(handler)
            usd_log.setLevel(level)
        return handler.records

    reset()
    said = usd_said(ic_out)
    check(
        "import_scene: a plain stage is said at DEBUG alone",
        ("DEBUG", f"USD interchange.usda: {ptk.HandoffRecord.PLAIN}.") in said
        and not [m for lvl, m in said if lvl == "WARNING"],
        said,
    )
    noted = os.path.join(tmp, "interchange_noted.usda")
    _shutil.copyfile(ic_out, noted)
    layer = Sdf.Layer.FindOrOpen(noted)
    note = ptk.HandoffRecord.block("usd", {"audio": {"version": 1}})
    layer.customLayerData = dict(layer.customLayerData, handoff=_json.dumps(note))
    layer.Save()
    reset()
    said = usd_said(noted)
    check(
        "import_scene: a record the note names and the stage lacks is a warning naming it",
        ("WARNING", f"USD interchange_noted.usda: audio: {ptk.HandoffRecord.MISSING}.") in said,
        said,
    )

    reset()
    created = UsdUtils.import_scene(ic_out)
    by_name = {o.name: o for o in created}
    check(
        "import_scene: every prim arrives, the invisible ones HIDDEN",
        {"ic_hidden_001", "ic_eye_hidden", "ic_up"} <= set(by_name)
        and by_name["ic_hidden_001"].hide_viewport
        and by_name["ic_hidden_001"].hide_render
        and by_name["ic_eye_hidden"].hide_viewport
        and not by_name["ic_up"].hide_viewport,
        str({n: (o.hide_viewport, o.hide_render) for n, o in by_name.items()}),
    )
    world = by_name["ic_up"].matrix_world.translation if "ic_up" in by_name else None
    check(
        "import_scene: Y-up cm layer lands back at its Z-up metre position",
        world is not None and tuple(round(v, 3) for v in world) == (0.0, 0.0, 5.0),
        str(world),
    )
    uv = by_name["ic_up"].data.uv_layers if "ic_up" in by_name else None
    check(
        "import_scene: map1 is the render-active UV map although lightmap sorts first",
        uv is not None
        and uv.active is not None
        and uv.active.name == "map1"
        and uv.get("map1").active_render,
        str([(m.name, m.active, m.active_render) for m in uv] if uv else None),
    )

    # apply_visibility: a group's invisibility hides its children too, by PATH.
    reset()
    bpy.ops.object.empty_add()
    g = bpy.context.active_object
    g.name = "vis_grp"
    bpy.ops.mesh.primitive_cube_add()
    child = bpy.context.active_object
    child.name = "vis_child"
    child.parent = g
    bpy.ops.mesh.primitive_cube_add()
    loose = bpy.context.active_object
    loose.name = "vis_loose"
    vis_out = os.path.join(tmp, "vis.usda")
    g.hide_viewport = True
    UsdUtils.export(
        filepath=vis_out, selection_only=False, **UsdUtils.INTERCHANGE_EXPORT_OPTIONS
    )
    g.hide_viewport = False
    # Blender shows a mesh whose parent is hidden; USD hides a prim with all beneath
    # it, so a hidden parent was taking what the screen shows with it.
    _vis_layer = Sdf.Layer.FindOrOpen(vis_out)
    check(
        "export: a hidden group that holds a shown mesh is not stamped invisible",
        _vis_layer.GetAttributeAtPath("/vis_grp.visibility") is None
        or _vis_layer.GetAttributeAtPath("/vis_grp.visibility").default != "invisible",
        _vis_layer.ExportToString()[:400],
    )
    UsdUtils.mark_invisible(vis_out, [g])
    reset()
    created = UsdUtils.import_scene(vis_out)
    by_name = {o.name: o for o in created}
    check(
        "import_scene: a single-child group stays a group (no parent-xform merge)",
        "vis_grp" in by_name
        and by_name.get("vis_child") is not None
        and by_name["vis_child"].parent is by_name["vis_grp"],
        str(sorted(by_name)),
    )
    check(
        "apply_visibility: an invisible group hides its children (computed), not strangers",
        {"vis_grp", "vis_child", "vis_loose"} <= set(by_name)
        and by_name["vis_grp"].hide_viewport
        and by_name["vis_child"].hide_viewport
        and not by_name["vis_loose"].hide_viewport,
        str({n: o.hide_viewport for n, o in by_name.items()}),
    )

    # apply_visibility: an ANIMATED prim is keyed, inheritance included. Blender's
    # USD importer reads visibility for nothing (probed 5.1: no hidden state, no
    # fcurves), and Blender does not hide a child with its parent -- so a group
    # whose visibility switches needs every descendant keyed. A production pull
    # lost 8 such prims' subtrees (1113 objects) to this, a RenderOpacity fade
    # among them: that fade IS a gap between two opposite visibility keys.
    reset()
    anim_vis = os.path.join(tmp, "anim_vis.usda")
    from pxr import Usd, UsdGeom

    st = Usd.Stage.CreateInMemory()
    grp_vis = UsdGeom.Xform.Define(st, "/av_grp").CreateVisibilityAttr()
    for time, token in ((1, "inherited"), (10, "invisible"), (20, "inherited")):
        grp_vis.Set(token, time)
    UsdGeom.Cube.Define(st, "/av_grp/av_child")
    steady = UsdGeom.Cube.Define(st, "/av_steady").CreateVisibilityAttr()
    for time in (1, 30):  # sampled, but never changing
        steady.Set("inherited", time)
    st.GetRootLayer().Export(anim_vis)

    created = UsdUtils.import_scene(anim_vis)
    by_name = {o.name: o for o in created}

    def vis_keys(obj):
        ad = getattr(obj, "animation_data", None)
        out = []
        for layer in getattr(getattr(ad, "action", None), "layers", []) or []:
            for strip in layer.strips:
                for cbag in strip.channelbags:
                    for fc in cbag.fcurves:
                        if fc.data_path == "hide_viewport":
                            out += [
                                (
                                    round(k.co[0], 1),
                                    bool(round(k.co[1])),
                                    k.interpolation,
                                )
                                for k in fc.keyframe_points
                            ]
        return sorted(out)

    want = [
        (1.0, False, "CONSTANT"),
        (10.0, True, "CONSTANT"),
        (20.0, False, "CONSTANT"),
    ]
    check(
        "apply_visibility: animated visibility arrives as CONSTANT hide keys",
        vis_keys(by_name.get("av_grp")) == want,
        str(vis_keys(by_name.get("av_grp"))),
    )
    check(
        "apply_visibility: a child inherits the group's switch as its OWN keys",
        vis_keys(by_name.get("av_child")) == want,
        str(vis_keys(by_name.get("av_child"))),
    )
    check(
        "apply_visibility: samples that never change the value key nothing",
        vis_keys(by_name.get("av_steady")) == [],
        str(vis_keys(by_name.get("av_steady"))),
    )
    scene = bpy.context.scene
    scene.frame_set(12)
    hidden_mid = {n for n, o in by_name.items() if o.hide_viewport}
    scene.frame_set(25)
    hidden_late = {n for n, o in by_name.items() if o.hide_viewport}
    check(
        "apply_visibility: the keys actually switch the objects at those frames",
        hidden_mid == {"av_grp", "av_child"} and hidden_late == set(),
        f"frame 12 {sorted(hidden_mid)}, frame 25 {sorted(hidden_late)}",
    )
    # The stage must outlive the prim: a temporary one is collected and the prim
    # goes invalid, which reads as "no samples" rather than as an error.
    reopened = Usd.Stage.Open(anim_vis)
    times = UsdUtils._visibility_sample_times(
        reopened.GetPrimAtPath("/av_grp/av_child")
    )
    check(
        "_visibility_sample_times: an ancestor's samples are the child's too",
        times == [1.0, 10.0, 20.0],
        str(times),
    )

    # ---- animated export keeps its meshes (Blender 5.1 exporter bug + fold) ---
    # merge_parent_xform + export_animation DROPS an animated object's Mesh prim
    # (probed on 5.1.2). The engine exports unmerged and folds each Xform+Mesh
    # pair back into one Mesh prim -- including a mesh datablock named like its
    # object and a nested parent, the two shapes a naive namespace edit trips on.
    reset()
    grp = bpy.data.objects.new("fold_grp", None)
    bpy.context.scene.collection.objects.link(grp)
    bpy.ops.mesh.primitive_cube_add()
    mover = bpy.context.active_object
    mover.name = "mover"
    mover.data.name = (
        "mover"  # datablock named like the object (a USD round trip does this)
    )
    mover.parent = grp
    mover.keyframe_insert("location", frame=1)
    mover.location.x += 5
    mover.keyframe_insert("location", frame=10)
    bpy.ops.mesh.primitive_cube_add()
    still = bpy.context.active_object
    still.name = "still"
    still.parent = grp
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, 10
    anim_out = os.path.join(tmp, "anim.usda")
    UsdUtils.export(
        filepath=anim_out,
        objects=[grp, mover, still],
        export_animation=True,
        merge_parent_xform=True,
        use_instancing=False,
        root_prim_path="",
    )
    try:
        from pxr import Usd, UsdGeom

        stage = Usd.Stage.Open(anim_out)
        types = {str(p.GetPath()): p.GetTypeName() for p in stage.Traverse()}
        mover_prim = stage.GetPrimAtPath("/fold_grp/mover")
        translate = mover_prim.GetAttribute("xformOp:translate") if mover_prim else None
        check(
            "animated export: every object is ONE merged Mesh prim (fold)",
            types.get("/fold_grp/mover") == "Mesh"
            and types.get("/fold_grp/still") == "Mesh"
            and not any(k.startswith("/fold_grp/mover/") for k in types),
            str(types),
        )
        check(
            "animated export: the folded Mesh carries the time samples",
            translate is not None and translate.GetNumTimeSamples() >= 2,
            str(translate.GetNumTimeSamples() if translate else None),
        )
        check(
            "animated export: nothing is left to fold",
            ptk.UsdObjects.fold(anim_out) == 0,
        )
    except ImportError:
        pass

    # ---- each skinned mesh's prim, wherever the importer hung it -----------
    # Red on 5.3: its importer hangs a skinned mesh under its armature, so where it hung no
    # longer said its prim, and it lost its skinning method and what hid it.
    def skins_file(path):
        """Four skinned triangles and one plain, three of one name, each its own size."""
        from pxr import Gf, Usd, UsdGeom, UsdSkel

        stage = Usd.Stage.CreateNew(path)
        for prim in ("/w", "/w/sr/geo", "/w/sr/geo/low", "/w/sr/rig"):
            UsdGeom.Xform.Define(stage, prim)
        UsdSkel.Root.Define(stage, "/w/sr")
        rest = [Gf.Matrix4d(1.0)]
        skeleton = UsdSkel.Skeleton.Define(stage, "/w/sr/rig/skel")
        skeleton.CreateJointsAttr(["j"])
        skeleton.CreateBindTransformsAttr(rest)
        skeleton.CreateRestTransformsAttr(rest)
        wide = {"/w/sr/geo/arm": 1, "/w/sr/geo/leg": 2, "/w/sr/geo/low/arm": 3, "/w/sr/rig/arm": 4, "/w/plain": 5}
        for prim, width in wide.items():
            mesh = UsdGeom.Mesh.Define(stage, prim)
            mesh.CreatePointsAttr([(0, 0, 0), (width, 0, 0), (0, 1, 0)])
            mesh.CreateFaceVertexCountsAttr([3])
            mesh.CreateFaceVertexIndicesAttr([0, 1, 2])
            if prim != "/w/plain":
                binding = UsdSkel.BindingAPI.Apply(mesh.GetPrim())
                binding.CreateSkeletonRel().SetTargets([skeleton.GetPath()])
                binding.CreateJointIndicesPrimvar(False, 1).Set([0, 0, 0])
                binding.CreateJointWeightsPrimvar(False, 1).Set([1.0, 1.0, 1.0])
        UsdGeom.Imageable(stage.GetPrimAtPath("/w/sr/geo/leg")).MakeInvisible()
        stage.SetDefaultPrim(stage.GetPrimAtPath("/w"))
        stage.Save()
        return wide

    reset()
    skins_path = os.path.join(tmp, "skins.usda")
    wide = skins_file(skins_path)
    landed = UsdUtils.import_scene(skins_path)
    width_of = {o: round(max(v.co.x for v in o.data.vertices)) for o in landed if o.type == "MESH"}
    told = UsdUtils.prim_paths(skins_path, landed)
    check(
        "each mesh of a USD is told its own prim, a skinned one too",
        {told[o]: width for o, width in width_of.items()} == wide,
        str({o.name: (told[o], width) for o, width in width_of.items()}),
    )
    check(
        "...and the one it hides is hidden",
        {told[o] for o in width_of if o.hide_render} == {"/w/sr/geo/leg"},
        str([told[o] for o in width_of if o.hide_render]),
    )
    for landed_one in landed:
        bpy.data.objects.remove(landed_one, do_unlink=True)

    # ---- a SKINNED, ANIMATED mesh: UV indices and the skinning method -------
    # Both were measured lost on a production module returning from Blender.
    # The animation is load-bearing: it is export_animation that makes Blender
    # split the UV primvar across time (values at the default, indices as a lone
    # sample), which mayaUsd then refuses -- the mesh lands with the right UV
    # COUNT and zero assigned faces. The RAW operator is the unfixed path, so
    # this is red and green in one run.
    reset()
    bpy.ops.object.armature_add(enter_editmode=True)
    arm = bpy.context.object
    edit_bones = arm.data.edit_bones
    second = edit_bones.new("Bone2")
    second.head, second.tail, second.parent = (0, 0, 1), (0, 0, 2), edit_bones[0]
    bpy.ops.object.mode_set(mode="OBJECT")
    bpy.ops.mesh.primitive_cube_add()
    skinned = bpy.context.object
    for bone_name in ("Bone", "Bone2"):
        skinned.vertex_groups.new(name=bone_name).add(
            range(len(skinned.data.vertices)), 0.5, "REPLACE"
        )
    skin_mod = skinned.modifiers.new("Armature", "ARMATURE")
    skin_mod.object = arm
    skin_mod.use_deform_preserve_volume = True  # Blender's dual-quaternion skinning
    arm.keyframe_insert("rotation_euler", frame=1)
    arm.rotation_euler = (0.5, 0.0, 0.0)
    arm.keyframe_insert("rotation_euler", frame=10)
    bpy.context.scene.frame_end = 10

    skin_opts = dict(
        export_animation=True,
        merge_parent_xform=True,
        root_prim_path="",
        selected_objects_only=False,
    )

    def skin_facts(path):
        """(corner count, default index count, authored skinning method) per skin."""
        from pxr import Usd, UsdGeom, UsdSkel

        stage = Usd.Stage.Open(path)
        out = []
        for prim in stage.Traverse():
            if not (prim.IsA(UsdGeom.Mesh) and prim.HasAPI(UsdSkel.BindingAPI)):
                continue
            corners = sum(UsdGeom.Mesh(prim).GetFaceVertexCountsAttr().Get() or [])
            primvar = UsdGeom.PrimvarsAPI(prim).GetPrimvar("st")
            indices = primvar.GetIndices() if primvar else None
            attr = UsdSkel.BindingAPI(prim).GetSkinningMethodAttr()
            out.append(
                (
                    corners,
                    len(indices) if indices else None,
                    str(attr.Get()) if attr and attr.HasAuthoredValue() else None,
                )
            )
        return out

    bpy.ops.object.select_all(action="SELECT")
    raw_path = os.path.join(tmp, "skin_raw.usd")
    bpy.ops.wm.usd_export(filepath=raw_path, **skin_opts)
    raw_facts = skin_facts(raw_path)
    check(
        "the fixture reproduces BOTH defects on the raw exporter",
        bool(raw_facts)
        and all(n != corners or m is not None for corners, n, m in raw_facts),
        f"raw={raw_facts} -- a green here means the fixture stopped testing anything",
    )

    fixed_path = os.path.join(tmp, "skin_fixed.usd")
    UsdUtils.export(filepath=fixed_path, selection_only=False, **skin_opts)
    fixed_facts = skin_facts(fixed_path)
    check(
        "export pins the UV indices to the DEFAULT time",
        bool(fixed_facts) and all(n == corners for corners, n, _ in fixed_facts),
        f"fixed={fixed_facts}",
    )
    check(
        "export stamps Preserve Volume as dualQuaternion",
        bool(fixed_facts) and all(m == "dualQuaternion" for _, _, m in fixed_facts),
        f"fixed={fixed_facts}",
    )
    check(
        "skinning_methods reads back what export stamped",
        set(ptk.UsdLayers.skinning_methods(fixed_path).values()) == {"dualQuaternion"},
        str(ptk.UsdLayers.skinning_methods(fixed_path)),
    )
    skin_mod.use_deform_preserve_volume = False
    linear_path = os.path.join(tmp, "skin_linear.usd")
    UsdUtils.export(filepath=linear_path, selection_only=False, **skin_opts)
    check(
        "a linear skin is stamped classicLinear, not left to a default",
        set(ptk.UsdLayers.skinning_methods(linear_path).values()) == {"classicLinear"},
        str(ptk.UsdLayers.skinning_methods(linear_path)),
    )
    # Blender's importer reads a light's intensity its own way: a sun landed 4 times
    # too bright, any other 10,000 on a centimeter stage, and only the Maya bridge put
    # them right. The shared import lands what the prim states, a light its writer
    # left as a plain transform included. Added: 2026-12-15
    from pxr import Usd as _LUsd, UsdGeom as _LGeom, UsdLux as _LLux

    _stated = {
        "point": {"type": "SphereLight", "intensity": 2.5, "normalize": True, "radius": 0.05},
        "area": {"type": "RectLight", "intensity": 38.0, "normalize": True, "width": 0.8, "height": 0.4},
        "sun": {"type": "DistantLight", "intensity": 3.0, "angle": 2.0, "normalize": True},
    }
    lights_path = os.path.join(tmp, "stated_lights.usda")
    _ls = _LUsd.Stage.CreateNew(lights_path)
    _LGeom.SetStageMetersPerUnit(_ls, 0.01)
    _LGeom.SetStageUpAxis(_ls, _LGeom.Tokens.y)
    _LGeom.Xform.Define(_ls, "/rig")
    for _n, _s in _stated.items():
        _l = getattr(_LLux, _s["type"]).Define(_ls, f"/rig/{_n}")
        _LGeom.XformCommonAPI(_l).SetTranslate((0.0, 300.0, 0.0))
    _ls.GetRootLayer().Save()
    ptk.UsdLightPass.apply(
        lights_path, [ptk.LightTransfer.entry(["rig", n], s) for n, s in _stated.items()]
    )
    _landed = UsdUtils.import_scene(lights_path)
    from blendertk.light_utils.light_statements import LightStatements as _LS

    _read = {o.name: ptk.LightStatement.resolved(s) for o, s in _LS.read(_landed)[0]}
    _off = {
        (n, k): (v, _read.get(n, {}).get(k))
        for n, s in _stated.items()
        for k, v in s.items()
        if (abs((_read.get(n, {}).get(k) or 0.0) / v - 1.0) > 1e-3 if isinstance(v, float) else _read.get(n, {}).get(k) != v)
    }
    check("import_scene lands each light as its prim states it", not _off, str(_off))
    for _o in _landed:
        bpy.data.objects.remove(_o, do_unlink=True)
    # Each light's build stands alone: one that raises never costs the import.
    _build = _LS.build

    def _failing(obj, *args, **kwargs):
        if obj.name.startswith("sun"):
            raise RuntimeError("no such light")
        return _build(obj, *args, **kwargs)

    _LS.build = staticmethod(_failing)
    try:
        _landed = UsdUtils.import_scene(lights_path)
    finally:
        _LS.build = _build
    _names = sorted(o.name for o in _landed)
    check(
        "import_scene lands a file one of whose lights does not build",
        _names == ["area", "point", "rig", "sun"],
        str(_names),
    )
    for _o in _landed:
        bpy.data.objects.remove(_o, do_unlink=True)
    _landed = UsdUtils.import_scene(lights_path, import_lights=False)
    check(
        "import_scene with the lights left out builds none",
        not [o for o in _landed if o.type == "LIGHT"],
        str([(o.name, o.type) for o in _landed]),
    )
    for _o in _landed:
        bpy.data.objects.remove(_o, do_unlink=True)
    # Blender's importer binds a skin and never reads its method (2026-12-15: the
    # shared import lands it, for every caller; it was the Maya bridge's alone).
    for _path, _dual in ((fixed_path, True), (linear_path, False)):
        _landed = UsdUtils.import_scene(_path)
        _mods = [m for o in _landed for m in o.modifiers if m.type == "ARMATURE"]
        check(
            "import_scene deforms a skin by the method its layer states: "
            + ("dual quaternion, Preserve Volume" if _dual else "linear"),
            bool(_mods) and all(m.use_deform_preserve_volume is _dual for m in _mods),
            str([(m.id_data.name, m.use_deform_preserve_volume) for m in _mods]),
        )
        for _o in _landed:
            bpy.data.objects.remove(_o, do_unlink=True)
    check(
        "pinning is idempotent -- a repaired layer reports nothing left to do",
        ptk.UsdLayers.pin_primvar_indices(fixed_path) == 0,
    )

    # ---- container Skeletons are marked for mayaUsd ------------------------
    # Blender writes an armature's DATA as a Skeleton nested under the object's
    # Xform, and mayaUsd imports every Skeleton prim as a joint of its own unless
    # it is marked generated -- the extra joint a bone id then resolved to, 2.4-
    # 2.6 m from the real one (backlog 2026-09-17). The same raw-vs-fixed pair
    # as above; only a pure CONTAINER may be marked (mayaUsd drops the joints of
    # a marked skeleton that carries a transform of its own).
    def skeleton_facts(path):
        """{skeleton path: (Maya:generated, carries its own transform)}."""
        from pxr import Usd, UsdGeom, UsdSkel

        stage = Usd.Stage.Open(path)
        return {
            str(p.GetPath()): (
                p.GetCustomDataByKey("Maya:generated"),
                bool(UsdGeom.Xformable(p).GetOrderedXformOps()),
            )
            for p in stage.Traverse()
            if p.IsA(UsdSkel.Skeleton)
        }

    # The raw operator with the options export() really runs for an animated
    # armature: UNMERGED (then folded). Merged, the raw exporter
    # folds the object into its Skeleton instead -- a prim with a transform.
    bpy.ops.object.select_all(action="SELECT")
    raw_skeleton_path = os.path.join(tmp, "skeleton_raw.usda")
    bpy.ops.wm.usd_export(
        filepath=raw_skeleton_path, **dict(skin_opts, merge_parent_xform=False)
    )
    raw_skeletons = skeleton_facts(raw_skeleton_path)
    check(
        "the raw exporter writes the armature's data as an UNMARKED container",
        bool(raw_skeletons)
        and all(g is None and not own for g, own in raw_skeletons.values()),
        f"raw={raw_skeletons} -- a green here means the fixture stopped testing anything",
    )
    fixed_skeletons = skeleton_facts(fixed_path)
    check(
        "export marks the container Skeleton generated",
        bool(fixed_skeletons) and all(g is True for g, _ in fixed_skeletons.values()),
        f"fixed={fixed_skeletons}",
    )
    check(
        "marking is idempotent -- a marked layer reports nothing left to do",
        ptk.UsdJoints.mark_containers(fixed_path, UsdUtils.CONTAINER_KEY) == 0,
    )

    # A merged export folds a leaf armature's object into its Skeleton, so the
    # prim carries the object's transform: marking it would lose the joints.
    reset()
    bpy.ops.object.armature_add(enter_editmode=False, location=(1.0, 2.0, 3.0))
    leaf_path = os.path.join(tmp, "leaf_armature.usda")
    UsdUtils.export(
        filepath=leaf_path, objects=[bpy.context.object], merge_parent_xform=True
    )
    leaf_skeletons = skeleton_facts(leaf_path)
    check(
        "a merged leaf armature's Skeleton carries its transform and stays unmarked",
        bool(leaf_skeletons)
        and all(own and g is None for g, own in leaf_skeletons.values()),
        f"leaf={leaf_skeletons}",
    )

    # ---- orthographic cameras: Blender's exporter writes only PERSPECTIVE ones ----
    # Probed on 5.1: an ORTHO camera leaves a bare Xform (no Camera prim), so a
    # production pull's only authored camera never reached Maya on the USD route.
    reset()
    ortho_data = bpy.data.cameras.new("ortho_cam")
    ortho_data.type = "ORTHO"
    ortho_data.ortho_scale = 7.5
    ortho_cam = bpy.data.objects.new("ortho_cam", ortho_data)
    bpy.context.scene.collection.objects.link(ortho_cam)
    persp_cam = bpy.data.objects.new("persp_cam", bpy.data.cameras.new("persp_cam"))
    bpy.context.scene.collection.objects.link(persp_cam)
    cam_out = os.path.join(tmp, "cameras.usda")
    UsdUtils.export(filepath=cam_out, selection_only=False, root_prim_path="")
    check(
        "export leaves an ORTHO camera ORTHO (flipped only for the exporter)",
        ortho_data.type == "ORTHO" and persp_cam.data.type == "PERSP",
        f"{ortho_data.type} / {persp_cam.data.type}",
    )
    from pxr import Usd as _Usd, UsdGeom as _UsdGeom

    cam_stage = _Usd.Stage.Open(cam_out)

    def camera_prim(path):
        """The Camera prim an object exported to: the object's own prim when the
        export merged it, else the camera child the exporter nests under it."""
        prim = cam_stage.GetPrimAtPath(path)
        for candidate in [prim] + (list(prim.GetChildren()) if prim else []):
            if candidate and candidate.IsA(_UsdGeom.Camera):
                return _UsdGeom.Camera(candidate)
        return _UsdGeom.Camera()

    ortho_prim = camera_prim("/ortho_cam")
    check(
        "an ORTHO camera exports as an orthographic Camera prim",
        bool(ortho_prim)
        and ortho_prim.GetProjectionAttr().Get() == _UsdGeom.Tokens.orthographic,
        str(
            [
                c.GetTypeName()
                for c in cam_stage.GetPrimAtPath("/ortho_cam").GetChildren()
            ]
        ),
    )
    check(
        "...its width as both apertures (what Blender's own reader takes back)",
        bool(ortho_prim)
        and abs(ortho_prim.GetHorizontalApertureAttr().Get() - 7.5) < 1e-4
        and abs(ortho_prim.GetVerticalApertureAttr().Get() - 7.5) < 1e-4,
    )
    persp_prim = camera_prim("/persp_cam")
    check(
        "a PERSP camera is left perspective",
        bool(persp_prim)
        and persp_prim.GetProjectionAttr().Get() == _UsdGeom.Tokens.perspective,
    )
    reset()
    bpy.ops.wm.usd_import(filepath=cam_out)
    ortho_back = next(
        (
            o
            for o in bpy.data.objects
            if o.type == "CAMERA" and o.name.startswith("ortho")
        ),
        None,
    )
    check(
        "Blender reads the layer back ORTHO at the same ortho_scale",
        ortho_back is not None
        and ortho_back.type == "CAMERA"
        and ortho_back.data.type == "ORTHO"
        and abs(ortho_back.data.ortho_scale - 7.5) < 1e-4,
        str(
            ortho_back
            and (
                ortho_back.type,
                getattr(ortho_back.data, "type", None),
                getattr(ortho_back.data, "ortho_scale", None),
            )
        ),
    )

    # ---- static transforms keep no time samples --------------------------------
    # Blender's writer samples the whole transform of ANY object holding an action,
    # so an object whose only animation is a show/hide ships a per-frame copy of a
    # STATIC transform, and mayaUsd turns the float noise in it into curves:
    # measured on a production round trip, flat +-90/180 deg rotation curves that
    # appeared and vanished pass to pass (+11/-2, then -9/+1) and kept the USD
    # route's fixed point red.
    from pxr import Usd as _Usd, UsdGeom as _UsdGeom

    reset()
    bpy.ops.mesh.primitive_cube_add(location=(2, 0, 0))
    blinker = bpy.context.active_object
    blinker.name = "blinker"
    for frame, hidden in ((1, False), (5, True), (9, False)):
        blinker.hide_viewport = hidden
        blinker.keyframe_insert("hide_viewport", frame=frame)
    blink_out = os.path.join(tmp, "blink.usda")
    UsdUtils.export(
        filepath=blink_out,
        selection_only=False,
        root_prim_path="",
        export_animation=True,
        frame_range=(1, 9),
    )
    blink_stage = _Usd.Stage.Open(blink_out)
    blink_ops = [
        op.GetAttr().GetNumTimeSamples()
        for p in blink_stage.Traverse()
        if p.GetName().startswith("blinker")
        for op in _UsdGeom.Xformable(p).GetOrderedXformOps()
    ]
    check(
        "export: a show/hide-only object's transform carries no time samples",
        bool(blink_ops) and not any(blink_ops),
        str(blink_ops),
    )

    # ---- a .usdz export runs its post-passes before packaging -------------------
    # pxr refuses to SAVE into a package, and every post-pass edits the layer: a
    # hidden object raised inside mark_invisible (and left an unstamped package on
    # disk), as would an ortho camera, a DQ skin or a container skeleton.
    reset()
    bpy.ops.mesh.primitive_uv_sphere_add(location=(3, 0, 0))
    hidden_ball = bpy.context.active_object
    hidden_ball.name = "hidden_ball"
    hidden_ball.hide_set(True)
    pkg_cam_data = bpy.data.cameras.new("pkg_cam")
    pkg_cam_data.type = "ORTHO"
    pkg_cam_data.ortho_scale = 4.0
    pkg_cam = bpy.data.objects.new("pkg_cam", pkg_cam_data)
    bpy.context.scene.collection.objects.link(pkg_cam)
    pkg_out = os.path.join(tmp, "packaged.usdz")
    try:
        written = UsdUtils.export(
            filepath=pkg_out, selection_only=False, root_prim_path=""
        )
        raised = None
    except Exception as error:  # noqa: BLE001 -- the report is the assertion
        written, raised = None, error
    check(
        "a .usdz export with post-pass work does not raise",
        raised is None and written == pkg_out and ptk.UsdFile.sniff(pkg_out) == "usdz",
        repr(raised),
    )
    if raised is None:
        pkg_stage = _Usd.Stage.Open(pkg_out)
        ball = next(
            (p for p in pkg_stage.Traverse() if p.GetName().startswith("hidden_ball")),
            None,
        )
        check(
            "...the hidden object is stamped invisible INSIDE the package",
            ball is not None
            and _UsdGeom.Imageable(ball).ComputeVisibility() == "invisible",
            str(ball and _UsdGeom.Imageable(ball).ComputeVisibility()),
        )
        cams = [p for p in pkg_stage.Traverse() if p.IsA(_UsdGeom.Camera)]
        check(
            "...and the ortho camera is orthographic inside it",
            len(cams) == 1
            and _UsdGeom.Camera(cams[0]).GetProjectionAttr().Get()
            == _UsdGeom.Tokens.orthographic,
            str([c.GetPath() for c in cams]),
        )
        check(
            "...with the scene state restored after the call",
            pkg_cam_data.type == "ORTHO" and hidden_ball.hide_get() is True,
        )

    # ...and the package still carries its textures: the writer puts them beside
    # the scratch layer and the packager pulls them in (Blender's native usdz
    # writer used to), so a textured deliverable cannot lose its maps silently.
    reset()
    bpy.ops.mesh.primitive_cube_add()
    textured = bpy.context.active_object
    image = bpy.data.images.new("pkg_albedo", 4, 4)
    image.filepath_raw = os.path.join(tmp, "pkg_albedo.png")
    image.file_format = "PNG"
    image.save()
    material = bpy.data.materials.new("pkg_mat")
    btk.MatUtils.get_node_tree(material, create=True)
    node = material.node_tree.nodes.new("ShaderNodeTexImage")
    node.image = image
    material.node_tree.links.new(
        node.outputs["Color"],
        material.node_tree.nodes["Principled BSDF"].inputs["Base Color"],
    )
    textured.data.materials.append(material)
    tex_out = os.path.join(tmp, "textured.usdz")
    UsdUtils.export(filepath=tex_out, selection_only=False)
    packed = ptk.UsdFile.list_package(tex_out)
    check(
        "a .usdz export packages its textures (the layer first, the map inside)",
        packed[0].endswith(".usda")
        and any(name.endswith("pkg_albedo.png") for name in packed),
        str(packed),
    )

    # ---- a deliverable under ONE root prim: whole through a reference ----------
    # A reference takes the layer's default prim alone. The writer leaves each
    # root object at the top and every material in a root /_materials scope, so
    # a stage referencing the file lost objects and all materials (measured
    # 2026-11-13: 2 of 3 meshes, 0 bound). The deliverable set is what writes
    # that layout (root_prim_path ""); single_root sets the exporter's own
    # root_prim_path to a root named after the file, over whatever the set says.
    deliverable = dict(UsdUtils.DELIVERABLE_EXPORT_OPTIONS)
    from pxr import Sdf, Usd, UsdGeom, UsdShade

    def through_a_reference(path):
        stage = Usd.Stage.CreateInMemory()
        stage.DefinePrim("/placed").GetReferences().AddReference(path.replace("\\", "/"))
        meshes = [p for p in stage.Traverse() if p.GetTypeName() == "Mesh"]
        bound = [
            m for m in meshes if UsdShade.MaterialBindingAPI(m).ComputeBoundMaterial()[0]
        ]
        return len(meshes), len(bound)

    reset()
    kit = []
    for index in range(2):
        bpy.ops.mesh.primitive_cube_add(location=(index * 3, 0, 0))
        part = bpy.context.active_object
        part.name = f"kit_part{index}"
        paint = bpy.data.materials.new(f"kit_paint{index}")
        btk.MatUtils.get_node_tree(paint, create=True)
        part.data.materials.append(paint)
        kit.append(part)
    bpy.ops.mesh.primitive_cube_add(location=(0, 3, 0))
    child = bpy.context.active_object
    child.name = "kit_child"
    child.data.materials.append(bpy.data.materials["kit_paint0"])
    child.parent = kit[0]
    kit.append(child)

    flat_out = os.path.join(tmp, "flat_kit.usda")
    UsdUtils.export(filepath=flat_out, objects=kit, **deliverable)
    lost = through_a_reference(flat_out)
    check(
        "a flat export loses roots and materials through a reference (the defect)",
        lost[0] < 3 and lost[1] == 0,
        str(lost),
    )
    root_out = os.path.join(tmp, "wall_kit.usda")
    UsdUtils.export(filepath=root_out, objects=kit, single_root=True, **deliverable)
    root_layer = Sdf.Layer.FindOrOpen(root_out)
    check(
        "single_root: one root prim named after the file, the default prim",
        [spec.name for spec in root_layer.rootPrims] == ["wall_kit"]
        and root_layer.defaultPrim == "wall_kit",
        f"{[spec.name for spec in root_layer.rootPrims]} default={root_layer.defaultPrim!r}",
    )
    check(
        "single_root: every mesh and its material arrive through a reference",
        through_a_reference(root_out) == (3, 3),
        str(through_a_reference(root_out)),
    )
    whole = Usd.Stage.Open(root_out)
    opened = [p for p in whole.Traverse() if p.GetTypeName() == "Mesh"]
    check(
        "single_root: the opened file keeps every binding",
        len(opened) == 3
        and all(UsdShade.MaterialBindingAPI(m).ComputeBoundMaterial()[0] for m in opened),
        str([str(p.GetPath()) for p in opened]),
    )
    reset()
    back = UsdUtils.import_usd(root_out)
    check(
        "single_root: the import brings every mesh back with its material",
        sum(1 for o in back if o.type == "MESH") == 3
        and all(o.data.materials and o.data.materials[0] for o in back if o.type == "MESH"),
        str([(o.name, o.type) for o in back]),
    )

    # A deliverable's UV sets are named by their place, as USD's readers know them;
    # the writer names the render-active one alone, and a set left "lightmap" was read
    # by no reader that counts them (Unity's, 2026-12-07). Three sets, the render-active
    # not the first.
    reset()
    bpy.ops.mesh.primitive_cube_add()
    room = bpy.context.active_object
    for uv_name in ("z late.001", "a_lightmap"):
        room.data.uv_layers.new(name=uv_name)
    for uv_index, layer in enumerate(room.data.uv_layers):
        for loop in layer.data:
            loop.uv = (uv_index / 4.0, 0.0)
    room.data.uv_layers["z late.001"].active_render = True
    uv_out = os.path.join(tmp, "uv_room.usda")
    UsdUtils.export(filepath=uv_out, objects=[room], single_root=True, **deliverable)
    uv_stage = Usd.Stage.Open(uv_out)
    uv_mesh = next(p for p in uv_stage.Traverse() if p.GetTypeName() == "Mesh")
    uv_found = {
        v.GetPrimvarName(): round(v.Get()[0][0] * 4)
        for v in UsdGeom.PrimvarsAPI(uv_mesh).GetPrimvars()
        if v.GetTypeName().role == "TextureCoordinate"
    }
    check(
        "a deliverable's UV sets are st, st1, st2: the render-active, then the rest in their order",
        uv_found == {"st": 1, "st1": 0, "st2": 2},
        str(uv_found),
    )
    kept_out = os.path.join(tmp, "uv_kept.usda")
    UsdUtils.export(filepath=kept_out, objects=[room], **dict(UsdUtils.INTERCHANGE_EXPORT_OPTIONS))
    kept_stage = Usd.Stage.Open(kept_out)
    kept_mesh = next(p for p in kept_stage.Traverse() if p.GetTypeName() == "Mesh")
    check(
        "a hand-off keeps the scene's own names",
        kept_mesh.HasAttribute("primvars:a_lightmap") and not kept_mesh.HasAttribute("primvars:st1"),
        str([a.GetName() for a in kept_mesh.GetAttributes() if "primvars" in a.GetName()]),
    )

    # A hidden object's stamp and the root: the passes address prims where the
    # writer put them, so the wrap runs last.
    reset()
    bpy.ops.mesh.primitive_cube_add()
    shown = bpy.context.active_object
    shown.name = "kit_shown"
    bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0))
    hidden_part = bpy.context.active_object
    hidden_part.name = "kit_hidden"
    hidden_part.hide_viewport = True
    hidden_out = os.path.join(tmp, "hidden_kit.usda")
    UsdUtils.export(
        filepath=hidden_out, objects=[shown, hidden_part], single_root=True, **deliverable
    )
    stamped = Usd.Stage.Open(hidden_out)
    hidden_prim = stamped.GetPrimAtPath("/hidden_kit/kit_hidden")
    check(
        "single_root: a hidden object is still stamped invisible under the root",
        bool(hidden_prim)
        and UsdGeom.Imageable(hidden_prim).GetVisibilityAttr().Get() == "invisible",
        str([str(p.GetPath()) for p in stamped.Traverse()]),
    )

    # A package takes its root's name from the package, and the wrap runs on
    # the scratch layer (pxr cannot save into a .usdz).
    reset()
    bpy.ops.mesh.primitive_cube_add()
    boxed_a = bpy.context.active_object
    bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0))
    boxed_b = bpy.context.active_object
    boxed_out = os.path.join(tmp, "boxed.usdz")
    UsdUtils.export(
        filepath=boxed_out, objects=[boxed_a, boxed_b], single_root=True, **deliverable
    )
    default_out = os.path.join(tmp, "default_root.usda")
    UsdUtils.export(filepath=default_out, objects=[boxed_a, boxed_b], single_root=True)
    default_layer = Sdf.Layer.FindOrOpen(default_out)
    check(
        "single_root: the root bears the file's name whatever root the options name",
        [spec.name for spec in default_layer.rootPrims] == ["default_root"]
        and default_layer.defaultPrim == "default_root",
        f"{[spec.name for spec in default_layer.rootPrims]} "
        f"default={default_layer.defaultPrim!r}",
    )
    spelled_out = os.path.join(tmp, "2 wall-kit.usda")
    UsdUtils.export(filepath=spelled_out, objects=[boxed_a, boxed_b], single_root=True)
    spelled_layer = Sdf.Layer.FindOrOpen(spelled_out)
    check(
        "single_root: the root's name is spelled as a prim may be",
        [spec.name for spec in spelled_layer.rootPrims] == ["_2_wall_kit"],
        str([spec.name for spec in spelled_layer.rootPrims]),
    )
    boxed = Usd.Stage.Open(boxed_out)
    check(
        "single_root: a .usdz stands under a root named after the package",
        [p.GetName() for p in boxed.GetPseudoRoot().GetChildren()] == ["boxed"],
        str([p.GetName() for p in boxed.GetPseudoRoot().GetChildren()]),
    )

    # ---- bake_transform_caches: a bake that raises puts the frame back --------
    # The Bake Action engine walks the frames and sets the user's back only when it
    # ends; the frame was restored after the visibility ``finally``, so a raise left
    # the scene on the frame the bake had reached.
    from bpy_extras import anim_utils as _bake_engine

    reset()
    bpy.ops.mesh.primitive_cube_add()
    _cached = bpy.context.active_object
    _cached.constraints.new("TRANSFORM_CACHE")
    _scene = bpy.context.scene
    _scene.frame_set(4)
    _real_bake = _bake_engine.bake_action_objects

    def _bake_then_fail(*_a, **_k):
        _scene.frame_set(9)
        raise RuntimeError("mid-bake")

    _bake_engine.bake_action_objects = _bake_then_fail
    try:
        UsdUtils.bake_transform_caches([_cached], frame_range=(1, 10), clean=False)
        _raised = False
    except RuntimeError:
        _raised = True
    finally:
        _bake_engine.bake_action_objects = _real_bake
    check(
        "bake_transform_caches: a bake that raises puts the frame back",
        _raised and _scene.frame_current == 4,
        f"raised {_raised}, frame {_scene.frame_current}",
    )

    # ...and so does one whose hidden objects fail to go back: that restore
    # raised in the ``finally``, before the frame was set, and its error hid
    # the bake's own. Fixed: 2026-12-03
    from blendertk.env_utils.usd import _UsdUtilsInternal

    _scene.frame_set(4)
    _real_restore = _UsdUtilsInternal._restore_hidden

    def _restore_fails(*_a, **_k):
        raise ValueError("restore")

    _bake_engine.bake_action_objects = _bake_then_fail
    _UsdUtilsInternal._restore_hidden = staticmethod(_restore_fails)
    try:
        UsdUtils.bake_transform_caches([_cached], frame_range=(1, 10), clean=False)
        _surfaced = None
    except Exception as e:  # noqa: BLE001 -- which error surfaced is the finding
        _surfaced = e
    finally:
        _bake_engine.bake_action_objects = _real_bake
        _UsdUtilsInternal._restore_hidden = staticmethod(_real_restore)
    check(
        "bake_transform_caches: a restore that fails too still puts the frame back",
        isinstance(_surfaced, RuntimeError) and _scene.frame_current == 4,
        f"surfaced {_surfaced!r}, frame {_scene.frame_current}",
    )
    _scene.frame_set(1)

    # ---- every export: no data_export carrier, the scene's unit, usdchecker --
    # The carrier holds the records for the FBX hand-off and the Scene
    # Exporter; written to USD (userProperties) nothing read it (2026-12-04).
    from pxr import Usd as _Usd, UsdGeom as _UsdGeom, UsdValidation as _UsdValidation
    from blendertk.node_utils.data_nodes import DataNodes as _DataNodes

    def _prims(path):
        stage = _Usd.Stage.Open(path)
        return sorted(str(p.GetPath()) for p in stage.Traverse())

    def _carried(prims):
        return [p for p in prims if "data_export" in p or "proxy" in p]

    reset()
    bpy.ops.mesh.primitive_cube_add()
    _crate = bpy.context.active_object
    _crate.name = "crate"
    _carrier = _DataNodes.ensure_export()
    _carrier["shots"] = "{}"
    _proxy = bpy.data.objects.new("proxy", None)  # a staged child rides under it
    bpy.context.scene.collection.objects.link(_proxy)
    _proxy.parent = _carrier
    # What a whole-scene write writes or not by visibility, beside the carrier:
    # an object in a collection hidden in the view layer, one hidden in renders.
    _shelf_coll = bpy.data.collections.new("shelf_coll")
    bpy.context.scene.collection.children.link(_shelf_coll)
    for _name, _coll in (("shelf", _shelf_coll), ("unrendered", bpy.context.scene.collection)):
        _obj = bpy.data.objects.new(_name, bpy.data.meshes.new(_name))
        _coll.objects.link(_obj)
    bpy.data.objects["unrendered"].hide_render = True
    bpy.context.view_layer.layer_collection.children["shelf_coll"].hide_viewport = True
    for _ext in (".usda", ".usdz"):
        bpy.ops.object.select_all(action="DESELECT")
        _crate.select_set(True)
        _out = UsdUtils.export(filepath=os.path.join(tmp, f"carrier_sel{_ext}"), objects=[_crate, _carrier])
        _p = _prims(_out)
        check(f"carrier: a selected carrier is left out ({_ext})", not _carried(_p) and any(p.endswith("/crate") for p in _p), _p)
        check(f"carrier: the selection comes back ({_ext})", [o.name for o in bpy.context.selected_objects] == ["crate"])
    # An object selected, then its collection hidden: select_all's DESELECT
    # skips it, so a selection-only write of other objects carried it.
    # Fixed: 2026-12-09
    _shelf_layer = bpy.context.view_layer.layer_collection.children["shelf_coll"]
    _shelf_layer.hide_viewport = False
    bpy.data.objects["shelf"].select_set(True)
    _shelf_layer.hide_viewport = True
    _p = _prims(UsdUtils.export(filepath=os.path.join(tmp, "hidden_sel.usda"), objects=[_crate]))
    check(
        "hidden collection: a selected object in one is not in a write of others",
        not any("shelf" in p for p in _p) and any(p.endswith("/crate") for p in _p),
        _p,
    )
    check("hidden collection: its object's selection comes back", bpy.data.objects["shelf"].select_get())
    _shelf_layer.hide_viewport = False
    bpy.data.objects["shelf"].select_set(False)
    _shelf_layer.hide_viewport = True
    _whole = _prims(UsdUtils.export(filepath=os.path.join(tmp, "carrier_whole.usda"), selection_only=False))
    check("carrier: a whole-scene export leaves it and its subtree out", not _carried(_whole), _whole)
    bpy.ops.object.select_all(action="DESELECT")
    _crate.select_set(True)
    _carrier.hide_viewport = False  # shown by hand: a hidden one is never selected
    _carrier.select_set(True)
    _p = _prims(UsdUtils.export(filepath=os.path.join(tmp, "carrier_selected.usda"), selection_only=True))
    check("carrier: a carrier in the live selection is left out", not _carried(_p), _p)
    check("carrier: the live selection comes back", sorted(o.name for o in bpy.context.selected_objects) == ["crate", "data_export"])
    for _o in (_proxy, _carrier):
        bpy.data.objects.remove(_o, do_unlink=True)
    _bare = _prims(UsdUtils.export(filepath=os.path.join(tmp, "carrier_bare.usda"), selection_only=False))
    check("carrier: the whole scene is written as without one", _whole == _bare, f"{_whole} != {_bare}")
    # A file saved before the private records moved to the scene keeps them on an
    # Empty, numbered where an import brought it: no USD holds one (2026-12-25).
    _private = {_spec.key: "C:/a/private/folder" for _spec in ptk.SceneRecords.private()}
    for _name in (_DataNodes.INTERNAL, f"{_DataNodes.INTERNAL}.001"):
        _old = bpy.data.objects.new(_name, None)
        bpy.context.scene.collection.objects.link(_old)
        bpy.context.view_layer.update()  # its list holds the one removed until then
        for _key, _text in _private.items():
            _old[_key] = _text
        for _label, _args in (("whole", {"selection_only": False}), ("named", {"objects": [_crate, _old]})):
            _out = UsdUtils.export(filepath=os.path.join(tmp, "private.usda"), **_args)
            with open(_out, encoding="utf-8") as _fh:
                _text = _fh.read()
            check(
                f"carrier: no private record is in the USD ({_name}, {_label})",
                "C:/a/private/folder" not in _text and any(p.endswith("/crate") for p in _prims(_out)),
                [k for k in _private if k in _text],
            )
        # What a person grouped under one is theirs: it ships where it stands,
        # the Empty with nothing said on it. Bug: it was left out, no word said.
        _old.location, _old["theirs"] = (0.0, 5.0, 0.0), "said on the Empty"
        _crate.parent = _old
        bpy.context.view_layer.update()
        _at = [round(v, 4) for v in _crate.matrix_world.translation]
        for _label, _args in (
            ("whole", {"selection_only": False}),
            ("named", {"objects": [_crate]}),
            ("animated", {"objects": [_crate], "export_animation": True, "frame_range": (1, 3)}),
        ):
            _out = UsdUtils.export(filepath=os.path.join(tmp, f"grouped_{_label}{_name[13:]}.usda"), **_args)
            with open(_out, encoding="utf-8") as _fh:
                _text = _fh.read()
            _stage = _Usd.Stage.Open(_out)
            _prim = next((p for p in _stage.Traverse() if p.GetName() == "crate"), None)
            _to = _prim and _UsdGeom.Xformable(_prim).ComputeLocalToWorldTransform(1).ExtractTranslation()
            # Y up, in the file: Blender's (x, y, z) is its (x, z, -y).
            _to = _to and [round(v * _UsdGeom.GetStageMetersPerUnit(_stage), 4) + 0.0 for v in (_to[0], -_to[2], _to[1])]
            check(
                f"carrier: what is grouped under {_name} ships where it stands ({_label})",
                _to == _at and "C:/a/private/folder" not in _text and "said on the Empty" not in _text,
                (_to, _at, [k for k in _private if k in _text]),
            )
        _crate.parent = None
        del _old["theirs"]
        check(f"carrier: ...and {_name} is as it was", {k: _old.get(k) for k in _private} == _private)
        bpy.data.objects.remove(_old, do_unlink=True)
    # Nor the folder an older bake kept on a marker, which no write takes off a
    # linked object.
    _marker = '{"map": "crate.exr", "uv_set": "UVMap", "dir": "C:/a/private/folder"}'
    _crate["lightmapInfo"] = _marker
    with open(UsdUtils.export(filepath=os.path.join(tmp, "marker.usda"), selection_only=False), encoding="utf-8") as _fh:
        _text = _fh.read()
    check("a bake marker's folder is in no USD, the marker is", "private/folder" not in _text and "crate.exr" in _text)
    check("...and the scene keeps it", _crate["lightmapInfo"] == _marker)
    del _crate["lightmapInfo"]

    # The stage states the scene's unit and up axis: a box 1 x 1 x 2 m (tall on
    # Blender's Z) is that by extent x metersPerUnit, its tall edge on upAxis.
    # A named unit is the stage's, its values in it (2026-12-05: a 1 BU = 1 cm
    # scene's CENTIMETERS stage stated 0.0001, every value 100 times Maya's
    # centimeters, so the bridge landed each light 100 times too far); unnamed,
    # the scene's own.
    _units = bpy.context.scene.unit_settings
    _prior_units = (_units.system, _units.scale_length)
    try:
        for _system, _scale, _convert, _stated in (
            ("METRIC", 1.0, "METERS", 1.0),
            ("METRIC", 0.01, "METERS", 1.0),
            ("METRIC", 0.01, "CENTIMETERS", 0.01),
            ("NONE", 1.0, "CENTIMETERS", 0.01),
            ("METRIC", 0.01, None, 0.01),
            ("METRIC", 0.0254, "CENTIMETERS", 0.01),
        ):
            reset()
            _units.system, _units.scale_length = _system, _scale
            _bu = 1.0 / (_scale if _system != "NONE" else 1.0)  # BU in a meter
            bpy.ops.mesh.primitive_cube_add(size=_bu, scale=(1.0, 1.0, 2.0))
            bpy.context.active_object.name = "box"
            _named = {} if _convert is None else {"convert_scene_units": _convert}
            _out = UsdUtils.export(
                filepath=os.path.join(tmp, f"unit_{_system}_{_scale}_{_convert}.usda"),
                objects=[bpy.context.active_object],
                **dict(UsdUtils.DELIVERABLE_EXPORT_OPTIONS, **_named),
            )
            _stage = _Usd.Stage.Open(_out)
            _mpu = _UsdGeom.GetStageMetersPerUnit(_stage)
            _up = _UsdGeom.GetStageUpAxis(_stage)
            _size = _UsdGeom.BBoxCache(_Usd.TimeCode.Default(), [_UsdGeom.Tokens.default_]).ComputeWorldBound(
                _stage.GetPseudoRoot()
            ).ComputeAlignedRange().GetSize()
            _meters = [round(e * _mpu, 6) for e in _size]
            _want = [1.0, 1.0, 1.0]
            _want["XYZ".index(_up)] = 2.0
            check(f"units: {_system} scale_length {_scale}, {_convert}: extent x metersPerUnit is meters on upAxis {_up}", _meters == _want, f"{_meters} (mpu {_mpu})")
            check(f"units: {_system} scale_length {_scale}, {_convert}: the stage is in {_stated} m per unit", _mpu == _stated, _mpu)

        # A stage lands at the size it states in a scene of any unit: a 1 m box
        # in a centimeter stage is 100 BU where a BU is 1 cm, 1 BU where it is
        # 1 m (Blender's importer reads a BU as a meter, measured on 5.1).
        _units.system, _units.scale_length = "METRIC", 1.0
        reset()
        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(2.0, 0.0, 0.0))
        bpy.context.active_object.name = "box"
        _cm_stage = UsdUtils.export(
            filepath=os.path.join(tmp, "unit_cm_stage.usda"),
            objects=[bpy.context.active_object],
            **dict(UsdUtils.INTERCHANGE_EXPORT_OPTIONS, convert_scene_units="CENTIMETERS"),
        )
        for _scale in (1.0, 0.01):
            reset()
            _units.system, _units.scale_length = "METRIC", _scale
            _got = UsdUtils.import_scene(_cm_stage)
            _box = next((o for o in _got if o.type == "MESH"), None)
            bpy.context.view_layer.update()
            _dims = [round(d * _scale, 6) for d in _box.dimensions] if _box else None
            _at = [round(v * _scale, 6) for v in _box.matrix_world.translation] if _box else None
            check(f"units: a centimeter stage lands at its size at scale_length {_scale}", _dims == [1.0, 1.0, 1.0] and _at == [2.0, 0.0, 0.0], f"{_dims} at {_at}")
        _units.system, _units.scale_length = "METRIC", 0.01
        _out = UsdUtils.export(
            filepath=os.path.join(tmp, "unit_off.usda"), objects=[bpy.context.active_object], apply_unit_scale=False,
            **dict(UsdUtils.DELIVERABLE_EXPORT_OPTIONS, convert_scene_units="METERS"),
        )
        check("units: apply_unit_scale off writes one BU as one meter", _UsdGeom.GetStageMetersPerUnit(_Usd.Stage.Open(_out)) == 1.0)
    finally:
        _units.system, _units.scale_length = _prior_units

    # usdchecker (UsdValidation): no error on a deliverable, its package or a
    # bridge payload, animated or not.
    reset()
    bpy.ops.mesh.primitive_cube_add()
    _crate = bpy.context.active_object
    _crate.name = "crate"
    _mat = bpy.data.materials.new("crate_mat")
    btk.MatUtils.get_node_tree(_mat, create=True)
    _crate.data.materials.append(_mat)
    _crate.location.z = 0.0
    _crate.keyframe_insert("location", index=2, frame=1)
    _crate.location.z = 5.0
    _crate.keyframe_insert("location", index=2, frame=10)
    _validators = _UsdValidation.ValidationRegistry().GetOrLoadAllValidators()
    check("usdchecker: every validator loads", len(_validators) > 10, len(_validators))

    def _validate(path):
        """The layer's validation errors. Blender's pxr (25.08) raises a
        duplicate-registration error on the FIRST validation of a session that
        has already used UsdShade (the Scope's connectable behavior, already
        registered, stays): raised once, then every validation runs. Not an
        error in the layer, so the run is taken again."""
        try:
            found = _UsdValidation.ValidationContext(_validators).Validate(_Usd.Stage.Open(path))
        except Exception as error:  # noqa: BLE001 -- pxr's Tf.ErrorException
            if "already registered" not in str(error):
                raise
            found = _UsdValidation.ValidationContext(_validators).Validate(_Usd.Stage.Open(path))
        return [f"{e.GetName()}: {e.GetMessage()}" for e in found if e.GetType() == _UsdValidation.ValidationErrorType.Error]
    for _name, _kwargs in (
        ("deliverable.usda", dict(UsdUtils.DELIVERABLE_EXPORT_OPTIONS, export_animation=True, frame_range=(1, 10), single_root=True)),
        ("deliverable.usdz", dict(UsdUtils.DELIVERABLE_EXPORT_OPTIONS, single_root=True)),
        ("payload.usdc", dict(UsdUtils.INTERCHANGE_EXPORT_OPTIONS, convert_scene_units="CENTIMETERS", export_animation=True, frame_range=(1, 10))),
    ):
        try:
            _out = UsdUtils.export(filepath=os.path.join(tmp, _name), objects=[_crate], **_kwargs)
        except Exception as _e:  # noqa: BLE001 -- the step that raised is the finding
            check(f"usdchecker: {_name} exports", False, traceback.format_exc()[-600:])
            continue
        _errors = _validate(_out)
        check(f"usdchecker: no error in {_name}", not _errors, _errors)

    # ---- an object with children is ONE object through a USD --------------------
    # USD keeps geometry at its leaves, so an object with children is written as a
    # transform holding its data beside them, and came back as two: an Empty and a
    # mesh. Each writer says which prim is whose data (ptk.UsdObjects.mark) and the
    # import reads the two as one. Added: 2026-12-07.
    def _part(name, data, parent=None, at=(0.0, 0.0, 0.0)):
        made = bpy.data.objects.new(name, data)
        bpy.context.scene.collection.objects.link(made)
        made.parent = parent
        made.location = at
        return made

    def _face(name, size=1.0):
        data = bpy.data.meshes.new(name)
        data.from_pydata([(0, 0, 0), (size, 0, 0), (0, size, 0)], [], [(0, 1, 2)])
        return data

    def _slide(obj):
        obj.keyframe_insert("location", frame=1)
        obj.location.x += 3.0
        obj.keyframe_insert("location", frame=10)

    def _assembly():
        """Each kind of object with one under it, two of them keyed."""
        reset()
        for data in (bpy.data.meshes, bpy.data.cameras, bpy.data.lights, bpy.data.curves):
            for block in list(data):
                data.remove(block)
        bpy.data.batch_remove(ids=list(bpy.data.cache_files))
        pin = _part("pin", _face("clip"), at=(0.0, 1.0, 0.0))  # its data bears its child's name
        pin["note"] = "kept"
        _slide(pin)
        clip = _part("clip", _face("clip_mesh"), pin, (0.0, 0.0, 2.0))
        _slide(clip)
        _part("tip", _face("tip_mesh"), clip, (0.0, 0.0, 1.0))
        lamp = _part("lamp", bpy.data.lights.new("bulb", "POINT"), pin, (1.0, 0.0, 0.0))
        _part("shade", _face("shade_mesh"), lamp, (0.0, 0.0, 0.5))
        eye = _part("eye", bpy.data.cameras.new("lens"), None, (0.0, -5.0, 0.0))
        eye.data.type = "ORTHO"
        eye.data.ortho_scale = 4.0
        _part("hood", _face("hood_mesh"), eye, (0.0, 0.0, 0.1))
        wire = bpy.data.curves.new("path", "CURVE")
        wire.dimensions = "3D"
        wire.splines.new("POLY").points.add(2)
        _part("bead", _face("bead_mesh"), _part("wire", wire), (0.0, 0.0, 4.0))
        bend = _part("bend", _face("bend_mesh"), None, (0.0, 0.0, 6.0))  # it deforms: a mesh per frame
        push = bend.modifiers.new("push", "DISPLACE")
        push.mid_level = 0.0
        for frame, value in ((1, 0.0), (10, 5.0)):
            push.strength = value
            push.keyframe_insert("strength", frame=frame)
        _part("flag", _face("flag_mesh"), bend, (0.0, 0.0, 1.0))
        dark = _part("dark", _face("dark_mesh"))  # hidden alone: Blender shows what it holds
        dark.hide_viewport = dark.hide_render = True
        _part("lit", _face("lit_mesh"), dark, (0.0, 0.0, 8.0))
        bpy.context.scene.frame_start, bpy.context.scene.frame_end = 1, 10
        bpy.context.view_layer.update()

    def _tree(frame=10):
        bpy.context.scene.frame_set(frame)
        return {
            o.name: (
                o.type,
                o.parent.name if o.parent else None,
                tuple(round(v, 3) for v in o.matrix_world.translation),
                o.hide_viewport,
            )
            for o in bpy.data.objects
        }

    for _moves in (True, False):
        _label = "animated" if _moves else "still"
        _assembly()
        bpy.context.scene.frame_set(10)
        _was = _tree()
        _out = UsdUtils.export(
            filepath=os.path.join(tmp, f"assembly_{_label}.usda"),
            selection_only=False,
            frame_range=(1, 10) if _moves else None,
            **dict(UsdUtils.INTERCHANGE_EXPORT_OPTIONS, export_animation=_moves),
        )
        check(f"{_label}: the export puts a data name back", bpy.data.objects["pin"].data.name == "clip", bpy.data.objects["pin"].data.name)
        _bad = _validate(_out)
        check(f"{_label}: usdchecker finds no error in it", not _bad, _bad)
        reset()
        _got = UsdUtils.import_scene(_out)
        _now = _tree()
        # A curve is USD's own kind of curve here, and everything else what it was.
        check(
            f"{_label}: each object comes back one object, where it stood, with what it held",
            _now == {**_was, "wire": (_now.get("wire", ("",))[0], *_was["wire"][1:])},
            {n: (_was.get(n), _now.get(n)) for n in {*_was, *_now} if _was.get(n) != _now.get(n)},
        )
        check(f"{_label}: import_scene returns them all, each alive", sorted(o.name for o in _got) == sorted(_now), len(_got))
        _pin, _eye = bpy.data.objects.get("pin"), bpy.data.objects.get("eye")
        check(
            f"{_label}: an object's own property stays, and its camera's view",
            _pin.get("note") == "kept" and _eye.data.type == "ORTHO" and abs(_eye.data.ortho_scale - 4.0) < 1e-4,
            (dict(_pin.items()), _eye.data.type),
        )
        _read = {os.path.normcase(bpy.path.abspath(c.filepath)) for c in bpy.data.cache_files}
        check(f"{_label}: what plays streams from the file itself", _read <= {os.path.normcase(_out)} and bool(_read) == _moves, _read)
        if _moves:
            _evaluated = bpy.data.objects["bend"].evaluated_get(bpy.context.evaluated_depsgraph_get())
            _z = max(v.co.z for v in _evaluated.to_mesh().vertices)
            check("animated: a mesh that deforms still does", abs(_z - 5.0) < 1e-3, _z)

    # ---- a mesh with shape keys is ONE object through a USD --------------------
    # USD states shape keys through UsdSkel alone, so the writer sets the mesh in
    # a SkelRoot beside a skeleton of one joint, and the import made a group, the
    # mesh and an armature of it (ptk.UsdJoints.blend_shapes_alone). Fixed: 2026-12-09
    reset()
    bpy.ops.mesh.primitive_cube_add()
    _shaped = bpy.context.active_object
    _shaped.name = "shaped"
    _shaped.shape_key_add(name="Basis")
    _bulge = _shaped.shape_key_add(name="bulge")
    for _point in _bulge.data:
        _point.co = _point.co * 1.5
    for _frame, _value in ((1, 0.0), (10, 1.0)):
        _bulge.value = _value
        _bulge.keyframe_insert("value", frame=_frame)
    bpy.context.scene.frame_set(5)
    _weight = _bulge.value
    _out = UsdUtils.export(
        filepath=os.path.join(tmp, "shaped.usda"),
        objects=[_shaped],
        frame_range=(1, 10),
        **dict(UsdUtils.INTERCHANGE_EXPORT_OPTIONS, export_animation=True),
    )
    reset()
    _got = UsdUtils.import_scene(_out)
    bpy.context.scene.frame_set(5)
    _keys = _got[0].data.shape_keys if len(_got) == 1 and _got[0].type == "MESH" else None
    check(
        "shape keys: a mesh with them comes back one object, its shapes keyed, no armature",
        _keys is not None
        and [o.name for o in bpy.data.objects] == ["shaped"]
        and [k.name for k in _keys.key_blocks] == ["Basis", "bulge"]
        and bool(_keys.animation_data and _keys.animation_data.action)
        and abs(_keys.key_blocks["bulge"].value - _weight) < 1e-4
        and not any(m.type == "ARMATURE" for m in _got[0].modifiers),
        [(o.name, o.type, o.parent and o.parent.name) for o in bpy.data.objects],
    )
    bpy.context.scene.frame_set(1)

    # ---- a scene that holds work keeps its rate; what comes in keeps its speed,
    # as a .ma and an FBX do: the importer keeps a stage's frame numbers. A mesh
    # whose points stream from the file plays at that pace too. Fixed: 2026-12-17
    from pxr import Gf as _pc_gf, Usd as _pc_usd, UsdGeom as _pc_geom, UsdSkel as _pc_skel

    _pc_path = os.path.join(tmp, "paced.usda")
    _pc = _pc_usd.Stage.CreateNew(_pc_path)
    _pc.SetTimeCodesPerSecond(30)
    _pc.SetStartTimeCode(0)
    _pc.SetEndTimeCode(45)
    _pc_geom.SetStageUpAxis(_pc, "Z")
    _pc_geom.SetStageMetersPerUnit(_pc, 1)
    _pc_at = _pc_geom.Xform.Define(_pc, "/pole").AddTranslateOp()
    _pc_cloth = _pc_geom.Mesh.Define(_pc, "/pole/cloth")
    _pc_cloth.CreateFaceVertexCountsAttr([4])
    _pc_cloth.CreateFaceVertexIndicesAttr([0, 1, 2, 3])
    _pc_points = _pc_cloth.CreatePointsAttr()
    _pc_seen = _pc_geom.Xform.Define(_pc, "/pole/flag").CreateVisibilityAttr()
    _pc_free = _pc_geom.Xform.Define(_pc, "/pole/free")
    _pc_free.SetResetXformStack(True)
    _pc_free.AddTranslateOp().Set((0, 7, 0))
    _pc_root = _pc_skel.Root.Define(_pc, "/rig")
    _pc_bones = _pc_skel.Skeleton.Define(_pc, "/rig/bones")
    _pc_bones.CreateJointsAttr(["hip"])
    _pc_bones.CreateBindTransformsAttr([_pc_gf.Matrix4d(1)])
    _pc_bones.CreateRestTransformsAttr([_pc_gf.Matrix4d(1)])
    _pc_walk = _pc_skel.Animation.Define(_pc, "/rig/walk")
    _pc_walk.CreateJointsAttr(["hip"])
    _pc_walk.CreateRotationsAttr([_pc_gf.Quatf(1)])
    _pc_walk.CreateScalesAttr([(1, 1, 1)])
    _pc_moves = _pc_walk.CreateTranslationsAttr()
    _pc_skel.BindingAPI.Apply(_pc_bones.GetPrim()).CreateAnimationSourceRel().SetTargets(["/rig/walk"])
    for _f, _x, _z in ((0, 0, 0), (15, 8, 3), (45, 2, 1)):
        _pc_at.Set((_x, 0, 0), _f)
        _pc_points.Set([(0, 0, _z), (1, 0, _z), (1, 1, _z), (0, 1, _z)], _f)
        _pc_moves.Set([(_x, 0, 0)], _f)
    _pc_seen.Set("inherited", 0)
    _pc_seen.Set("invisible", 30)
    _pc.GetRootLayer().Save()

    def _pc_state(made):
        """Where each thing is at the three seconds that tell the motion, and the scene's clock."""
        scene, rows = bpy.context.scene, []
        fps = scene.render.fps / scene.render.fps_base
        named = {o.name: o for o in made}
        for second in (0.0, 0.5, 1.5):
            scene.frame_set(round(second * fps))
            graph = bpy.context.evaluated_depsgraph_get()
            pole, cloth = (named[n].evaluated_get(graph) for n in ("pole", "cloth"))
            bone = next(o for o in made if o.type == "ARMATURE").pose.bones["hip"].matrix.translation.x
            rows.append((round(pole.matrix_world.translation.x, 2), round(cloth.data.vertices[0].co.z, 2), round(bone, 2)))
        hides = next(c for c in btk.AnimUtils.get_fcurves(named["flag"]) if c.data_path == "hide_viewport")
        free = [round(v, 2) for v in named["free"].matrix_world.translation]
        return fps, rows, [k.co.x for k in hides.keyframe_points if k.co.y][:1], free

    for _how, _read in (
        ("import_scene", lambda: UsdUtils.import_scene(_pc_path)),
        ("a pull", lambda: btk.MayaSceneImport().import_payload(_pc_path)),
    ):
        for _holds, _rate, _gone in ((True, 24.0, 24.0), (False, 30.0, 30.0)):
            bpy.ops.wm.read_factory_settings(use_empty=True)
            bpy.context.scene.render.fps = 24
            bpy.context.scene.frame_start, bpy.context.scene.frame_end = 1, 100
            if _holds:
                bpy.ops.mesh.primitive_cube_add()
            bpy.context.scene.frame_set(12)
            _got = _pc_state(_read())
            _want = (_rate, [(0.0, 0.0, 0.0), (8.0, 3.0, 8.0), (2.0, 1.0, 2.0)], [_gone], [0.0, 7.0, 0.0])
            if _how == "import_scene":  # the parent a prim resets is the pull's to undo
                _got, _want = _got[:3], _want[:3]
            check(f"{_how} into a scene of another rate that {'holds work' if _holds else 'holds nothing'}", _got == _want, _got)
            _span = (bpy.context.scene.frame_start, bpy.context.scene.frame_end)
            check(f"{_how}: the range is {'the scene own' if _holds else 'the file own'}", _span == ((1, 100) if _holds else (0, 45)), _span)
    bpy.ops.wm.read_factory_settings(use_empty=True)

    # ---- a cloud-only texture is named by the import, never opened: that
    # downloads it, and Blender's importer opens each file a material names
    # (compiled: no wrapper reaches it). Fixed: 2026-12-09 ---------------------
    import contextlib
    from unittest import mock as _cl_mock

    @contextlib.contextmanager
    def _unopenable(path):
        """*path* refuses every open while held, as a file a download must make first
        would; a stat still reads it."""
        if os.name != "nt":
            mode = os.stat(path).st_mode
            os.chmod(path, 0)
            try:
                yield
            finally:
                os.chmod(path, mode)
            return
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateFileW.restype = wintypes.HANDLE
        kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        handle = kernel.CreateFileW(path, 0x80000000, 0, None, 3, 0, None)  # read, shared with none
        try:
            yield
        finally:
            kernel.CloseHandle(handle)

    def _cl_clear():
        reset()
        for _blocks in (bpy.data.materials, bpy.data.images):
            for _block in list(_blocks):
                _blocks.remove(_block)

    _cl_clear()
    _cl_png = os.path.join(tmp, "cl_maps", "cl_wall.png")
    os.makedirs(os.path.dirname(_cl_png))
    _cl_image = bpy.data.images.new("cl_wall", 4, 4)
    _cl_image.filepath_raw, _cl_image.file_format = _cl_png, "PNG"
    _cl_image.save()
    bpy.ops.mesh.primitive_cube_add()
    _cl_mat = bpy.data.materials.new("cl_mat")
    _cl_tree = btk.MatUtils.get_node_tree(_cl_mat, create=True)
    _cl_node = _cl_tree.nodes.new("ShaderNodeTexImage")
    _cl_node.image = bpy.data.images.load(_cl_png)
    _cl_tree.links.new(_cl_node.outputs["Color"], _cl_tree.nodes["Principled BSDF"].inputs["Base Color"])
    bpy.context.active_object.data.materials.append(_cl_mat)
    _cl_usd = UsdUtils.export(
        filepath=os.path.join(tmp, "cloud.usda"),
        objects=[bpy.context.active_object],
        **UsdUtils.INTERCHANGE_EXPORT_OPTIONS,
    )
    _cl_here = os.path.normcase(_cl_png)
    for _cl_cloud in (False, True):
        _cl_clear()
        with _cl_mock.patch.object(
            ptk.FileUtils, "is_cloud_placeholder", lambda path: _cl_cloud and os.path.normcase(path) == _cl_here
        ), _unopenable(_cl_png) if _cl_cloud else contextlib.nullcontext():
            UsdUtils.import_usd(_cl_usd)
        _cl_named = [
            (os.path.normcase(os.path.normpath(bpy.path.abspath(n.image.filepath))), n.image.source) if n.image else None
            for m in bpy.data.materials
            for n in (m.node_tree.nodes if m.node_tree else ())
            if n.type == "TEX_IMAGE"
        ]
        check(
            f"import: a texture is named{' and not opened where it is cloud-only' if _cl_cloud else ' where it is here'}",
            _cl_named == [(_cl_here, "FILE")],
            _cl_named,
        )

    # ---- two cloud-only textures of one name, in two folders, name their own
    # files: a stand-in each, in a folder of its own (``TempArtifacts.dir_path``
    # mints one a call); one stand-in path for both would leave every image
    # naming the last. Added: 2026-12-09
    _cl_clear()
    _cl_twins = []
    for _cl_i, _cl_dir in enumerate(("cl_a", "cl_b")):
        _cl_path = os.path.join(tmp, _cl_dir, "cl_same.png")
        os.makedirs(os.path.dirname(_cl_path))
        _cl_img = bpy.data.images.new(f"cl_same{_cl_i}", 4, 4)
        _cl_img.filepath_raw, _cl_img.file_format = _cl_path, "PNG"
        _cl_img.save()
        bpy.ops.mesh.primitive_cube_add(location=(3.0 * _cl_i, 0.0, 0.0))
        _cl_twin_mat = bpy.data.materials.new(f"cl_twin_mat{_cl_i}")
        _cl_twin_tree = btk.MatUtils.get_node_tree(_cl_twin_mat, create=True)
        _cl_twin_node = _cl_twin_tree.nodes.new("ShaderNodeTexImage")
        _cl_twin_node.image = bpy.data.images.load(_cl_path)
        _cl_twin_tree.links.new(
            _cl_twin_node.outputs["Color"], _cl_twin_tree.nodes["Principled BSDF"].inputs["Base Color"]
        )
        bpy.context.active_object.data.materials.append(_cl_twin_mat)
        _cl_twins.append(os.path.normcase(_cl_path))
    _cl_twin_usd = UsdUtils.export(
        filepath=os.path.join(tmp, "cloud_twins.usda"),
        objects=[o for o in bpy.data.objects if o.type == "MESH"],
        **UsdUtils.INTERCHANGE_EXPORT_OPTIONS,
    )
    _cl_clear()
    with _cl_mock.patch.object(
        ptk.FileUtils, "is_cloud_placeholder", lambda path: os.path.normcase(path) in _cl_twins
    ):
        UsdUtils.import_usd(_cl_twin_usd)
    _cl_named = sorted(
        (m.name, os.path.normcase(os.path.normpath(bpy.path.abspath(n.image.filepath))))
        for m in bpy.data.materials
        for n in (m.node_tree.nodes if m.node_tree else ())
        if n.type == "TEX_IMAGE" and n.image
    )
    check(
        "import: two cloud-only textures of one name, in two folders, name their own files",
        [path for _name, path in _cl_named] == _cl_twins,
        _cl_named,
    )

    # ---- a rigid prop's bones are the hierarchy they are, in a deliverable -------
    # Blender writes an armature as a Skeleton and sets what is parented to its
    # bones beside it: a reader that makes nodes of a skin's joints alone found no
    # joint, and each part moved on its own. Added: 2026-12-07.
    import math

    def _prop(skinned):
        """Two bones, the first turning, a part on the second with a light on it."""
        reset()
        arm = bpy.data.armatures.new("PropData")
        rig = _part("Prop", arm, None, (2.0, 0.0, 0.0))
        bpy.context.view_layer.objects.active = rig
        bpy.ops.object.mode_set(mode="EDIT")
        base, tip = arm.edit_bones.new("base.jnt"), arm.edit_bones.new("tip_jnt")
        base.head, base.tail = (0.0, 0.0, 0.0), (0.0, 0.0, 1.0)
        tip.head, tip.tail, tip.parent = (0.0, 0.0, 1.0), (0.0, 0.0, 2.0), base
        bpy.ops.object.mode_set(mode="OBJECT")
        arms = {"arm": "base.jnt", "head": "tip_jnt"}
        for name, bone in arms.items():
            made = _part(name, _face(name + "_mesh"), rig)
            made.parent_type, made.parent_bone = "BONE", bone
            made.location = (0.0, 0.5, 0.25)
        _part("led", bpy.data.lights.new("led", "POINT"), bpy.data.objects["head"], (0.0, 0.0, 0.1))
        if skinned:
            skin = _part("skin", _face("skin_mesh"), rig)
            skin.vertex_groups.new(name="tip_jnt").add([0, 1, 2], 1.0, "REPLACE")
            skin.modifiers.new("Armature", "ARMATURE").object = rig
        pose = rig.pose.bones["base.jnt"]
        pose.rotation_mode = "XYZ"
        for frame, angle in ((1, 0.0), (10, 90.0)):
            pose.rotation_euler.x = math.radians(angle)
            pose.keyframe_insert("rotation_euler", frame=frame)
        bpy.context.scene.frame_start, bpy.context.scene.frame_end = 1, 10

    def _stands(path, frame):
        """``{object: where its prim stands}`` at *frame*, by the prim's name."""
        stage = Usd.Stage.Open(path)
        found = {}
        for prim in stage.Traverse():
            if prim.GetName() in ("arm", "head", "led", "tip_jnt", "base_jnt"):
                world = UsdGeom.Xformable(prim).ComputeLocalToWorldTransform(frame)
                found[prim.GetName()] = tuple(round(v, 4) for v in world.ExtractTranslation())
        return found

    for _moves in (True, False):
        _label = "animated" if _moves else "still"
        for _skinned in (False, True):
            _prop(_skinned)
            _paths = {}
            for _as in (True, False):
                _paths[_as] = UsdUtils.export(
                    filepath=os.path.join(tmp, f"prop_{_label}_{_skinned}_{_as}.usda"),
                    selection_only=False,
                    frame_range=(1, 10) if _moves else None,
                    **dict(UsdUtils.INTERCHANGE_EXPORT_OPTIONS, export_animation=_moves, bones_as_transforms=_as),
                )
            _stage = Usd.Stage.Open(_paths[True])
            _types = {str(p.GetPath()): p.GetTypeName() for p in _stage.Traverse()}
            if _skinned:
                _other = Usd.Stage.Open(_paths[False])
                check(
                    f"{_label}: an armature that skins a mesh stays a skeleton",
                    "Skeleton" in _types.values() and _types == {str(p.GetPath()): p.GetTypeName() for p in _other.Traverse()},
                    _types,
                )
                continue
            check(
                f"{_label}: a rigid prop's bones are transforms with their parts under them",
                _types.get("/Prop/base_jnt/tip_jnt/head/led") == "SphereLight"
                and _types.get("/Prop/base_jnt/arm") == "Mesh"
                and not {"Skeleton", "SkelAnimation", "SkelRoot"} & set(_types.values()),
                _types,
            )
            for _frame in (1, 5, 10):
                bpy.context.scene.frame_set(_frame)
                _rig = bpy.data.objects["Prop"]
                _want = {n: bpy.data.objects[n].matrix_world.translation for n in ("arm", "head", "led")}
                for _bone in _rig.pose.bones:
                    _want[_bone.name.replace(".", "_")] = (_rig.matrix_world @ _bone.matrix).translation
                _got = _stands(_paths[True], _frame) if _moves or _frame == 10 else None
                check(
                    f"{_label}: each stands where Blender has it at frame {_frame}",
                    _got is None
                    or all(max(abs(a - b) for a, b in zip(_got[n], (v[0], v[2], -v[1]))) < 1e-3 for n, v in _want.items()),  # Y up there
                    (_got, _want),
                )
            _bad = _validate(_paths[True])
            check(f"{_label}: usdchecker finds no error in it", not _bad, _bad)
            check(
                f"{_label}: a hand-off keeps the armature",
                "def Skeleton" in open(_paths[False], encoding="utf-8").read(),
            )
    check("a deliverable asks for it", UsdUtils.DELIVERABLE_EXPORT_OPTIONS["bones_as_transforms"] and "bones_as_transforms" not in UsdUtils.INTERCHANGE_EXPORT_OPTIONS)

    import shutil

    shutil.rmtree(tmp, ignore_errors=True)

except Exception as e:
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())

ok = all(line.startswith("OK") for line in lines)
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
