"""blendertk.core_utils._core_utils headless test — the window-independent context readers
(``selected_objects`` / ``active_object`` / ``get_areas``).

Regression guard for the "tentacle Blender operations report *nothing selected* while an object
IS selected" bug: the slots run from tentacle's Qt event-pump timer, a context where
``bpy.context.window`` is None, and the screen-context members ``bpy.context.selected_objects`` /
``active_object`` are empty there. ``btk.selected_objects()`` / ``btk.active_object()`` must read
the window-independent ``view_layer.objects`` instead. ``bpy.context.temp_override(window=None)``
reproduces the exact failing condition headlessly.

Run: blender --background --factory-startup --python blendertk/tests/test_core_utils.py
"""
import sys, os, traceback
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)            # blendertk/
MONO = os.path.dirname(REPO)           # _scripts/
for p in (HERE, REPO, os.path.join(MONO, "pythontk")):
    if p not in sys.path:
        sys.path.insert(0, p)

lines = []
def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail else ''}")

try:
    import bpy
    import blendertk as btk
    from scene_states import linked, tried

    def reset():
        bpy.ops.object.select_all(action="DESELECT")
        for o in list(bpy.data.objects):
            bpy.data.objects.remove(o, do_unlink=True)

    # --- one cube, selected + active -------------------------------------------------------
    reset()
    bpy.ops.mesh.primitive_cube_add()
    cube = bpy.context.view_layer.objects.active
    for o in bpy.context.view_layer.objects:
        o.select_set(False)
    cube.select_set(True)
    bpy.context.view_layer.objects.active = cube

    # 1. normal reads (window present)
    check("selected_objects() -> [cube]", btk.selected_objects() == [cube])
    check("active_object() -> cube", btk.active_object() is cube)
    check(
        "CoreUtils.active_view_layer() is the context's layer",
        btk.CoreUtils.active_view_layer() == bpy.context.view_layer,
    )
    check("selected_objects() matches view_layer.objects.selected",
          btk.selected_objects() == [o for o in bpy.context.view_layer.objects.selected])

    # leaf_name: a node's name as shown (mayatk's); suspended_refresh: a no-op hold
    check("CoreUtils.leaf_name: an object's name, a string as it is, a path's leaf",
          (btk.CoreUtils.leaf_name(cube), btk.CoreUtils.leaf_name("Lamp"),
           btk.CoreUtils.leaf_name("|grp|Lamp")) == (cube.name, "Lamp", "Lamp"))
    held = False
    with btk.CoreUtils.suspended_refresh():
        held = True
    check("CoreUtils.suspended_refresh runs its block as it is", held)
    # strip_dup_suffix: Blender's collision suffix runs past .999 to .1000
    # (measured on 5.1); a name's own dot is not one.
    _stripped = [
        btk.CoreUtils.strip_dup_suffix(n)
        for n in ("Cube.001", "Cube.1000", "ns:door.002", "v1.5", "Cube")
    ]
    check(
        "CoreUtils.strip_dup_suffix: .001 and .1000 stripped, a name's own dot kept",
        _stripped == ["Cube", "Cube", "ns:door", "v1.5", "Cube"],
        str(_stripped),
    )

    # 2. THE REGRESSION: from a window-less context (the Qt event-pump timer condition), the
    #    screen-context members go empty while the view-layer readers stay correct.
    with bpy.context.temp_override(window=None):
        raw_sel = list(getattr(bpy.context, "selected_objects", None) or [])
        raw_active = getattr(bpy.context, "active_object", None)
        check("precondition: temp_override(window=None) empties bpy.context.selected_objects",
              raw_sel == [], f"raw={ [o.name for o in raw_sel] }")
        check("precondition: temp_override(window=None) nulls bpy.context.active_object",
              raw_active is None, f"raw={raw_active!r}")
        check("selected_objects() survives window=None -> [cube]",
              btk.selected_objects() == [cube], f"got={ [o.name for o in btk.selected_objects()] }")
        check("active_object() survives window=None -> cube",
              btk.active_object() is cube, f"got={btk.active_object()!r}")

    # 3. empty selection -> empty list / None active (no crash)
    bpy.ops.object.select_all(action="DESELECT")
    bpy.context.view_layer.objects.active = None
    check("selected_objects() empty -> []", btk.selected_objects() == [])
    check("active_object() no active -> None", btk.active_object() is None)

    # 4. get_areas — the same window-independence contract for area iteration: a
    #    ``context.screen.areas`` loop crashes with AttributeError when window is None (the
    #    display/selection viewport toggles' bug); get_areas resolves through the window
    #    manager instead, so its result is IDENTICAL with and without a context window.
    #    (Even --background keeps one window with the default screen, so the list is
    #    usually non-empty here — the contract is type-filtered + window-independent,
    #    not empty.)
    baseline = btk.get_areas("VIEW_3D")
    check("get_areas returns only VIEW_3D areas",
          all(a.type == "VIEW_3D" for a in baseline), f"got={ [a.type for a in baseline] }")
    with bpy.context.temp_override(window=None):
        check("precondition: window=None nulls bpy.context.screen",
              getattr(bpy.context, "screen", None) is None)
        check("get_areas survives window=None (identical result)",
              btk.get_areas("VIEW_3D") == baseline)

    # 5. multi-select is order-independent set membership
    reset()
    bpy.ops.mesh.primitive_cube_add(); a = bpy.context.view_layer.objects.active
    bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0)); b = bpy.context.view_layer.objects.active
    a.select_set(True); b.select_set(True)
    with bpy.context.temp_override(window=None):
        check("selected_objects() window=None sees both of a multi-selection",
              set(btk.selected_objects()) == {a, b},
              f"got={ sorted(o.name for o in btk.selected_objects()) }")

    # --- 6. _rebind_pil_globals repairs BOTH un-provisioned states ------------------------
    # Blender's bundled Python ships no Pillow, so ``import pythontk`` at startup takes the
    # ImportError branch of its guarded PIL imports; ``ensure_image_deps`` pip-installs Pillow
    # later in the session and calls this to make the already-imported modules see it.
    # A guard that binds only ``Image = None`` leaves its other names UNDEFINED, and an
    # undefined name is a NameError at the call site — which is how the Material Converter died
    # with "name 'ImageOps' is not defined" while Pillow was installed and importable.
    # pythontk binds them all now; blendertk still runs against whatever pythontk is installed,
    # so the repair must cover the absent case too.
    import types
    from blendertk.core_utils._core_utils import _CoreUtilsInternal

    def _pil_importable():
        try:
            import PIL  # noqa: F401
            return True
        except ImportError:
            return False

    if not _pil_importable():  # --factory-startup drops the user-modules dir from sys.path
        _mods = bpy.utils.user_resource("SCRIPTS", path="modules", create=False)
        if _mods and os.path.isdir(_mods) and _mods not in sys.path:
            sys.path.insert(0, _mods)

    if not _pil_importable():
        check("_rebind_pil_globals (SKIPPED — no Pillow in this interpreter)", True)
    else:
        WATCHED = (
            "pythontk.img_utils._img_utils",
            "pythontk.core_utils.engines.textures.map_factory._map_factory",
            "pythontk.core_utils.engines.textures.map_factory.processor",
        )
        # Single-name guards (``Image`` only), deliberately NOT in the repair's
        # hand-listed set — pass 1 has to reach them by walking loaded pythontk
        # modules, or the Map Converter's optimize/mask paths stay dead in Blender
        # while Pillow is installed.
        UNLISTED = (
            "pythontk.core_utils.engines.textures.map_optimizer",
            "pythontk.img_utils.mask_generator",
            "pythontk.img_utils.ktx2_encoder",
        )
        NEEDED = ("Image", "ImageOps", "ImageEnhance", "ImageFilter",
                  "ImageChops", "ImageDraw", "ImageMode")
        saved = {name: sys.modules.get(name) for name in WATCHED + UNLISTED}
        try:
            # Stub each watched module in the OLD pythontk shape: only ``Image`` exists (as
            # None); every other PIL name was never created by the failed ``from PIL import``.
            for name in WATCHED + UNLISTED:
                stub = types.ModuleType(name)
                stub.Image = None
                sys.modules[name] = stub

            _CoreUtilsInternal._rebind_pil_globals()

            check(
                "_rebind_pil_globals reaches guards outside its hand-listed set",
                all(getattr(sys.modules[n], "Image", None) is not None for n in UNLISTED),
                f"unrepaired={[n for n in UNLISTED if getattr(sys.modules[n], 'Image', None) is None]}",
            )

            unrepaired = [
                f"{name.rsplit('.', 1)[-1]}.{n}"
                for name in WATCHED
                for n in NEEDED
                if getattr(sys.modules[name], n, None) is None
            ]
            check("_rebind_pil_globals binds names that were never created (not just None)",
                  not unrepaired, f"unrepaired={unrepaired}")

            # And it must never clobber a binding that already works.
            sentinel = object()
            for name in WATCHED + UNLISTED:
                sys.modules[name].ImageOps = sentinel
            _CoreUtilsInternal._rebind_pil_globals()
            check("_rebind_pil_globals leaves an already-bound name alone",
                  all(sys.modules[n].ImageOps is sentinel for n in WATCHED + UNLISTED))
        finally:
            for name, mod in saved.items():
                if mod is None:
                    sys.modules.pop(name, None)
                else:
                    sys.modules[name] = mod

    # ---- user_config_path: the one resolver behind every config-dir sidecar
    # (recent-files.txt, blendertk_script_output.json, blendertk_ui_state.json)
    cfg = btk.user_config_path("x.json")
    check("user_config_path resolves under Blender's CONFIG dir",
          cfg is not None and os.path.basename(cfg) == "x.json"
          and os.path.dirname(cfg) == bpy.utils.user_resource("CONFIG"), str(cfg))
    check("user_config_path(base=...) honors the sandbox override",
          btk.user_config_path("x.json", base=os.path.join("a", "b")) == os.path.join("a", "b", "x.json"))
    check("get_recent_files still reads through it (list)", isinstance(btk.get_recent_files(), list))

    # ---- _mesh_face_counts: the ONE fan-count primitive behind the scene audit /
    # _mesh_metrics / AutoInstancer / InstancingStrategy.
    # Pins it against the per-polygon Python idiom it replaced -- the counts must be
    # identical on a mesh carrying tris, quads AND ngons, or the five call sites drift.
    import bmesh
    from blendertk.core_utils._core_utils import _CoreUtilsInternal

    def old_idiom(me):
        """The pre-unification loop: fan count + ngon count, one RNA read per face."""
        tris = ngons = 0
        for poly in me.polygons:
            n = len(poly.vertices)
            tris += max(n - 2, 0)
            if n > 4:
                ngons += 1
        return tris, ngons

    reset()
    mixed = bpy.data.meshes.new("btk_mixed_faces")
    bm = bmesh.new()
    verts = [bm.verts.new((float(i), float(i % 3), 0.0)) for i in range(24)]
    bm.verts.ensure_lookup_table()
    bm.faces.new(verts[0:3])     # tri
    bm.faces.new(verts[3:6])     # tri
    bm.faces.new(verts[6:10])    # quad
    bm.faces.new(verts[10:14])   # quad
    bm.faces.new(verts[14:19])   # 5-gon
    bm.faces.new(verts[19:24])   # 5-gon
    bm.to_mesh(mixed)
    bm.free()

    check("mixed fixture really carries tris + quads + ngons",
          sorted(len(f.vertices) for f in mixed.polygons) == [3, 3, 4, 4, 5, 5])
    check("_mesh_face_counts == the loop idiom on tris+quads+ngons",
          _CoreUtilsInternal._mesh_face_counts(mixed) == old_idiom(mixed),
          f"fast={_CoreUtilsInternal._mesh_face_counts(mixed)} loop={old_idiom(mixed)}")
    check("_mesh_face_counts returns the hand-computed (tris, ngons)",
          _CoreUtilsInternal._mesh_face_counts(mixed) == (1 + 1 + 2 + 2 + 3 + 3, 2),
          str(_CoreUtilsInternal._mesh_face_counts(mixed)))

    # A denser, subdivided mesh: same answer as the loop, no clamping drift.
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=40, y_subdivisions=40)
    grid = bpy.context.view_layer.objects.active
    check("_mesh_face_counts == the loop idiom on a dense all-quad grid",
          _CoreUtilsInternal._mesh_face_counts(grid.data) == old_idiom(grid.data),
          f"{len(grid.data.polygons)} polys")

    # Degenerate / non-bpy inputs must not raise (the auto-instancer passes objects
    # whose .data may be missing, and InstancingStrategy is exercised with doubles).
    check("_mesh_face_counts(None) -> (0, 0)", _CoreUtilsInternal._mesh_face_counts(None) == (0, 0))
    check("_mesh_face_counts(empty mesh) -> (0, 0)",
          _CoreUtilsInternal._mesh_face_counts(bpy.data.meshes.new("btk_empty")) == (0, 0))

    class _FakePoly:
        def __init__(self, n): self.vertices = tuple(range(n))

    class _FakeMesh:
        polygons = [_FakePoly(3), _FakePoly(4), _FakePoly(6)]

    check("_mesh_face_counts falls back for a non-bpy sequence (test double)",
          _CoreUtilsInternal._mesh_face_counts(_FakeMesh()) == (1 + 2 + 4, 1),
          str(_CoreUtilsInternal._mesh_face_counts(_FakeMesh())))

    # The five call sites agree with the primitive.
    from blendertk.edit_utils._edit_utils import _EditUtilsInternal
    from blendertk.core_utils.auto_instancer._auto_instancer import AutoInstancer

    expected_tris = old_idiom(grid.data)[0]
    check("EditUtils._mesh_metrics 'triangle' matches the primitive",
          _EditUtilsInternal._mesh_metrics(grid, ["triangle"]) == [expected_tris],
          str(_EditUtilsInternal._mesh_metrics(grid, ["triangle"])))
    check("InstancingStrategy._get_triangle_count matches the primitive",
          AutoInstancer(verbose=False).strategy_analyzer._get_triangle_count(grid)
          == expected_tris)
    reset()

    # ---- ensure_packages: resolver-aware install into the TAIL-precedence dir ----
    # The provisioning policy must (a) target scripts\addons\modules — natively on
    # sys.path AFTER bundled site-packages, so a provisioned dist can never shadow a
    # bundled one — and (b) go through PackageManager.install_targeted (pip-resolver
    # plan + --no-deps apply), never a raw resolver-blind `pip install --target`.
    import os as _os
    import shutil as _shutil_pin
    from blendertk.core_utils import _core_utils as _cu_mod

    # A test run names its own packages dir (run_tests.py pins BLENDERTK_PACKAGES_DIR
    # inside its temp root) so a provisioning under test never writes the user's
    # profile: the profile default is read with the pin lifted, the pin honored.
    _pin = _os.environ.pop("BLENDERTK_PACKAGES_DIR", None)
    try:
        profile_dir, legacy_dir = _cu_mod._CoreUtilsInternal._engine_install_dirs()
        _os.environ["BLENDERTK_PACKAGES_DIR"] = _os.path.join(
            HERE, "temp_tests", "_packages_pin"
        )
        pinned_dir = _cu_mod._CoreUtilsInternal._engine_install_dirs()[0]
    finally:
        _os.environ.pop("BLENDERTK_PACKAGES_DIR", None)
        if _pin is not None:
            _os.environ["BLENDERTK_PACKAGES_DIR"] = _pin
        _shutil_pin.rmtree(_os.path.join(HERE, "temp_tests", "_packages_pin"), True)
    check("engine install dir is scripts/addons/modules (tail precedence)",
          _os.path.normpath(profile_dir).lower().endswith(_os.path.normpath("scripts/addons/modules")),
          profile_dir)
    check("BLENDERTK_PACKAGES_DIR names the install dir (a test run's sandbox)",
          _os.path.normcase(pinned_dir)
          == _os.path.normcase(_os.path.join(HERE, "temp_tests", "_packages_pin")),
          pinned_dir)
    target_dir = _cu_mod._CoreUtilsInternal._engine_install_dirs()[0]
    check("legacy dir is the old top-precedence scripts/modules",
          _os.path.normpath(legacy_dir).lower().endswith(_os.path.normpath("scripts/modules"))
          and "addons" not in _os.path.normpath(legacy_dir).lower().split(_os.sep)[-2],
          legacy_dir)

    class _RecorderPM:
        captured = None
        def __init__(self, python_path=None):
            type(self).captured_python = python_path
        def install_targeted(self, specs, target_dir, upgrade=False):
            type(self).captured = {"specs": list(specs), "target_dir": target_dir, "upgrade": upgrade}
            return []

    _real_pm = _cu_mod.ptk.PackageManager
    try:
        _cu_mod.ptk.PackageManager = _RecorderPM
        got = btk.CoreUtils.ensure_packages({"zz-absent-probe-pkg": "zz_absent_probe_pkg"})
        check("ensure_packages routes through install_targeted", _RecorderPM.captured is not None,
              str(_RecorderPM.captured))
        if _RecorderPM.captured:
            check("ensure_packages targets addons/modules",
                  _os.path.normpath(_RecorderPM.captured["target_dir"]) == _os.path.normpath(target_dir),
                  _RecorderPM.captured["target_dir"])
            check("ensure_packages passes the missing spec",
                  _RecorderPM.captured["specs"] == ["zz-absent-probe-pkg"])
        check("ensure_packages returns [] for a still-missing pkg", got == [])

        # tail-append branch: when the dir is absent from sys.path it must be APPENDED
        # (bundled site-packages keeps import precedence), never insert(0)'d.
        _norm_target = _os.path.normpath(target_dir)
        _removed = [q for q in sys.path if _os.path.normpath(q) == _norm_target]
        for q in _removed:
            sys.path.remove(q)
        try:
            btk.CoreUtils.ensure_packages({"zz-absent-probe-pkg": "zz_absent_probe_pkg"})
            _idx = [i for i, q in enumerate(sys.path) if _os.path.normpath(q) == _norm_target]
            check("ensure_packages re-adds the dir at the TAIL of sys.path",
                  bool(_idx) and _idx[0] >= len(sys.path) - 1, f"idx={_idx} len={len(sys.path)}")
        finally:
            sys.path[:] = [q for q in sys.path if _os.path.normpath(q) != _norm_target]
            sys.path.extend(_removed)
    finally:
        _cu_mod.ptk.PackageManager = _real_pm

    # ---- ensure_packages: FOUND is not IMPORTABLE -------------------------------------------
    # A 4.x profile carried to 5.1 by *Load Previous Settings* brings a Pillow built for
    # CPython 3.11: ``find_spec("PIL")`` finds it (``PIL/__init__`` is pure Python) while
    # ``from PIL import Image`` fails on ``_imaging``, so ensure_image_deps reported PIL
    # available and never provisioned. Sandboxed stand-in: a package whose top level
    # imports and whose compiled-core probe does not, with its dist-info in the install
    # dir -- exactly what leaves pip's plan "already satisfied".
    import shutil as _shutil

    _sandbox = _os.path.join(HERE, "temp_tests", "_ensure_packages")
    _pkg = _os.path.join(_sandbox, "zzcarried")
    _shutil.rmtree(_sandbox, ignore_errors=True)
    _os.makedirs(_pkg)
    with open(_os.path.join(_pkg, "__init__.py"), "w") as fh:
        fh.write("")
    with open(_os.path.join(_pkg, "core.py"), "w") as fh:
        fh.write("raise ImportError('built for another Python (stand-in for _imaging)')\n")
    _stale_info = _os.path.join(_sandbox, "zz_carried-1.0.dist-info")
    _os.makedirs(_stale_info)

    class _RepairPM:
        """pip stand-in: plans only what has no dist-info, then installs a working build."""

        calls = []

        def __init__(self, python_path=None):
            pass

        def install_targeted(self, specs, target_dir, upgrade=False):
            satisfied = _os.path.isdir(_stale_info)
            type(self).calls.append((list(specs), satisfied))
            if satisfied:
                return []  # what pip does while the carried dist-info is present
            with open(_os.path.join(_pkg, "core.py"), "w") as fh:
                fh.write("OK = True\n")
            _os.makedirs(_os.path.join(target_dir, "zz_carried-2.0.dist-info"))
            return ["zz-carried==2.0"]

    _real_dirs = _cu_mod._CoreUtilsInternal._engine_install_dirs
    _probes = _cu_mod._CoreUtilsInternal.__dict__.get("_IMPORT_PROBES")
    try:
        _cu_mod.ptk.PackageManager = _RepairPM
        _cu_mod._CoreUtilsInternal._engine_install_dirs = staticmethod(
            lambda: (_sandbox, _os.path.join(_sandbox, "_legacy"))
        )
        if isinstance(_probes, dict):
            _probes["zzcarried"] = "zzcarried.core"
        sys.path.append(_sandbox)
        got = btk.CoreUtils.ensure_packages({"zz-carried": "zzcarried"})
        check(
            "ensure_packages: a found-but-unimportable package is provisioned, not "
            "reported available",
            got == ["zzcarried"]
            and _RepairPM.calls == [(["zz-carried"], False)]
            and not _os.path.isdir(_stale_info),
            f"got={got} pip calls (specs, plan-satisfied)={_RepairPM.calls}",
        )
        check(
            "ensure_packages: Pillow is proven by PIL.Image (it loads _imaging)",
            isinstance(_probes, dict) and _probes.get("PIL") == "PIL.Image",
            f"probes={_probes}",
        )
    finally:
        _cu_mod.ptk.PackageManager = _real_pm
        _cu_mod._CoreUtilsInternal._engine_install_dirs = staticmethod(_real_dirs)
        if isinstance(_probes, dict):
            _probes.pop("zzcarried", None)
        sys.path[:] = [q for q in sys.path if q != _sandbox]
        for _name in [n for n in sys.modules if n.split(".")[0] == "zzcarried"]:
            del sys.modules[_name]
        _shutil.rmtree(_sandbox, ignore_errors=True)

    # --- preserved_selection: mtk.CoreUtils.preserved_selection's mirror ---------------------
    # The selection -- and, Blender having one apart from it, the active object -- comes
    # back after a block that changed it; objects the block removed are dropped, an empty
    # prior selection comes back empty, and the restore never raises.
    reset()
    bpy.ops.mesh.primitive_cube_add()
    pa = bpy.context.view_layer.objects.active
    bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0))
    pb = bpy.context.view_layer.objects.active
    bpy.ops.mesh.primitive_cube_add(location=(6, 0, 0))
    pc = bpy.context.view_layer.objects.active
    _vl = bpy.context.view_layer

    def _sel_state():
        return (
            _vl.objects.active,
            sorted(o.name for o in _vl.objects if o.select_get()),
        )

    _ps = getattr(btk.CoreUtils, "preserved_selection", None)
    check("preserved_selection exists (mayatk's CoreUtils mirror)", _ps is not None)
    if _ps is not None:
        for o in _vl.objects:
            o.select_set(o in (pa, pb))
        _vl.objects.active = pb
        with _ps() as captured:
            for o in _vl.objects:
                o.select_set(o == pc)
            _vl.objects.active = pc
        check(
            "preserved_selection: yields the selection and restores it + the active",
            sorted(o.name for o in captured) == sorted([pa.name, pb.name])
            and _sel_state() == (pb, sorted([pa.name, pb.name])),
            f"{_sel_state()}",
        )
        with _ps():
            bpy.data.objects.remove(pb, do_unlink=True)
            pc.select_set(True)
        check(
            "preserved_selection: an object the block removed is dropped",
            _sel_state()[1] == [pa.name],
            f"{_sel_state()}",
        )
        # link -> an operator -> unlink leaves the layer's base list due a rebuild, and
        # a select_set INSIDE a live ``view_layer.objects`` loop triggers it mid-walk:
        # measured, the relinked object was skipped and stayed selected. (Readers that
        # only build a list are unaffected -- measured the same sequence, all correct.)
        bpy.ops.mesh.primitive_cube_add(location=(9, 0, 0))  # pc mid-list, not last
        for o in _vl.objects:
            o.select_set(o == pa)
        _vl.objects.active = pa
        with _ps():
            bpy.context.scene.collection.objects.link(pc)
            pc.select_set(True)
            _vl.objects.active = pc
            bpy.ops.object.mode_set(mode="EDIT")
            bpy.ops.object.mode_set(mode="OBJECT")
            bpy.context.scene.collection.objects.unlink(pc)
        check(
            "preserved_selection: an object relinked around an operator is restored "
            "too (the layer is rebuilt before the restore walks it)",
            _sel_state() == (pa, [pa.name]),
            f"{_sel_state()}",
        )
        for o in _vl.objects:
            o.select_set(False)
        _vl.objects.active = None
        with _ps():
            pa.select_set(True)
            _vl.objects.active = pa
        check(
            "preserved_selection: an empty prior selection comes back empty",
            _sel_state() == (None, []),
            f"{_sel_state()}",
        )
        try:
            with _ps():
                pa.select_set(True)
                raise ValueError("boom")
        except ValueError:
            _raised = True
        else:
            _raised = False
        check(
            "preserved_selection: a raising body still restores, and re-raises",
            _raised and _sel_state() == (None, []),
        )

    # --- preserved_frame: mtk.CoreUtils.preserved_frame's mirror ----------------------------
    # The frame, and its subframe, come back after a block that walked the timeline, after one
    # that raised part-way, and around each call of a decorated function.
    _scn = bpy.context.scene
    _scn.frame_set(3, subframe=0.25)
    with btk.CoreUtils.preserved_frame() as _frame:
        _scn.frame_set(9)
    check(
        "preserved_frame: yields the frame and puts it back, its subframe too",
        (_frame, _scn.frame_current, round(_scn.frame_subframe, 4)) == (3, 3, 0.25),
        f"{(_frame, _scn.frame_current, _scn.frame_subframe)}",
    )
    try:
        with btk.CoreUtils.preserved_frame(_scn):
            _scn.frame_set(12)
            raise ValueError("mid-walk")
    except ValueError:
        _raised = True
    else:
        _raised = False
    check(
        "preserved_frame: a raising body still puts the frame back, and re-raises",
        _raised and _scn.frame_current == 3,
        f"raised {_raised}, frame {_scn.frame_current}",
    )

    @btk.CoreUtils.preserved_frame()
    def _walk(to):
        bpy.context.scene.frame_set(to)

    _walk(5)
    _walk(7)
    check(
        "preserved_frame: decorates a function, the frame back after each call",
        _scn.frame_current == 3,
        f"frame {_scn.frame_current}",
    )
    _scn.frame_set(1)

    # --- frame_player: how a sampler goes to a frame ----------------------------------------
    # Bug, fixed 2026-12-23: Blender may read a driven property of an object with another driver
    # before it is worked out, the value of the frame before. A sampler read it, and a rig that
    # was right was refused. One is evaluated again at each frame, and no other object is.
    # Bug, fixed 2026-12-30: the whole scene was, six times over for one driven property, so each frame of
    # a scene of many rigs took six times as long for the one that has it.
    _evaluated, _again = [], []

    def _count(scene, _graph=None):
        if scene == _scn:
            _evaluated.append((scene.frame_current, round(scene.frame_subframe, 4)))

    def _count_again(_scene, graph):
        _again.append({update.id.original.name for update in graph.updates if isinstance(update.id, bpy.types.Object)})

    def _settled(at, times):
        """The whole scene twice at *at*, and what was evaluated between, *times* less those two, one object."""
        return _evaluated == [at] * 2 and _again == [{_held.name}] * (times - 2)

    _beside = bpy.data.objects.new("beside", None)  # it moves, and nothing of it may be late
    _scn.collection.objects.link(_beside)
    _beside.driver_add("location", 0).driver.expression = "frame"

    _held = bpy.data.objects.new("held", None)
    _scn.collection.objects.link(_held)
    _held["own"] = 0.0
    bpy.app.handlers.frame_change_post.append(_count)
    bpy.app.handlers.depsgraph_update_post.append(_count_again)
    try:
        _held.driver_add('["own"]').driver.expression = "frame"
        btk.CoreUtils.frame_player(_scn)(4)
        check("frame_player: a driven property alone is evaluated once", _evaluated == [(4, 0.0)] and not _again, (_evaluated, _again))
        _held.driver_add("location", 0).driver.expression = "frame"
        del _evaluated[:], _again[:]
        btk.CoreUtils.frame_player()(5, 0.5)
        check("frame_player: beside another driver, it alone until it is settled", _settled((5, 0.5), btk.CoreUtils.SETTLED_CUSTOM), (_evaluated, _again))
        check("frame_player: and each says the frame's own", abs(_held.location.x - 5.5) < 1e-4 and abs(_held["own"] - 5.5) < 1e-4, (_held.location.x, _held["own"]))
        # Bug, fixed 2026-12-30: over a run of frames too the whole scene was evaluated twice at each and what follows
        # that object four times more: of 1.15 seconds a frame of 8,195 objects 0.84, for one object of them.
        del _evaluated[:], _again[:]
        _scenes, _read = len(bpy.data.scenes), []
        with btk.CoreUtils.frames_played(_scn) as _go:
            for _at in (6, 7, 8):
                _go(_at)
                _read.append((round(_held.location.x, 4), round(_held["own"], 4), round(_held.evaluated_get(_scn.view_layers[0].depsgraph)["own"], 4)))
        check("frames_played: over a run of frames the scene is evaluated once at each, and at its own again", _evaluated[:3] == [(6, 0.0), (7, 0.0), (8, 0.0)] and {*_evaluated[3:]} == {(5, 0.5)}, _evaluated)
        check("frames_played: each says the frame's own", _read == [(float(at),) * 3 for at in (6, 7, 8)], _read)
        check("frames_played: the frame is back after, and nothing of it stays", (_scn.frame_current, round(_scn.frame_subframe, 4), len(bpy.data.scenes)) == (5, 0.5, _scenes) and _held.users_scene == (_scn,), (_scn.frame_current, len(bpy.data.scenes)))
        # Bug, fixed 2026-12-31: what has a driver that reads its own scene was looked for once an object: 200 of them
        # among 2,400 drivers took 14 seconds before the first frame, for 0.2.
        _twin = _held.copy()
        _scn.collection.objects.link(_twin)
        _asked, _theirs = [], btk.CoreUtils._by_their_scene
        with mock.patch.object(btk.CoreUtils, "_by_their_scene", staticmethod(lambda objects: _asked.append(len(objects)) or _theirs(objects))):
            with btk.CoreUtils.frames_played(_scn) as _go:
                _go(6)
        check("frames_played: whose driver reads the scene it is in is asked for all at once, here and by the scene apart", _asked == [2, 2], _asked)
        bpy.data.objects.remove(_twin)
        # Bug, fixed 2026-12-29: a driven bone slips as a custom property does, and was read as it came
        # (Blender 5.3.1: a bone of 100 behind on 23 of a hundred frames), so an exported rig hitched.
        bpy.data.objects.remove(_held)
        _held = bpy.data.objects.new("held", bpy.data.armatures.new("held"))
        _scn.collection.objects.link(_held)
        bpy.context.view_layer.objects.active = _held
        bpy.ops.object.mode_set(mode="EDIT")
        _held.data.edit_bones.new("bone").tail = (0.0, 1.0, 0.0)
        bpy.ops.object.mode_set(mode="OBJECT")
        _held.driver_add('pose.bones["bone"].location', 0).driver.expression = "frame"
        del _evaluated[:]
        btk.CoreUtils.frame_player()(6)
        check("frame_player: a driven bone alone is evaluated once", _evaluated == [(6, 0.0)], _evaluated)
        _held.driver_add("hide_render").mute = True
        del _evaluated[:], _again[:]
        btk.CoreUtils.frame_player()(7)
        check("frame_player: beside another driver of its object, muted too, it alone until it is settled", _settled((7, 0.0), btk.CoreUtils.SETTLED), (_evaluated, _again))
        _held.animation_data.drivers.find('pose.bones["bone"].location', index=0).mute = True
        del _evaluated[:]
        btk.CoreUtils.frame_player()(8)
        check("frame_player: one that is muted itself plays nothing to settle", _evaluated == [(8, 0.0)], _evaluated)
        # A constraint that is cleared, a modifier that is applied, leaves its driver behind: Blender still
        # writes the held values back for it (5.1.2: 330 of 72,000 reads late when it was passed over).
        _held.driver_remove("hide_render")
        _held.constraints.new("COPY_LOCATION").driver_add("influence").driver.expression = "1"
        _held.constraints.clear()
        _held.animation_data.drivers.find('pose.bones["bone"].location', index=0).mute = False
        del _evaluated[:], _again[:]
        btk.CoreUtils.frame_player()(9)
        check("frame_player: beside the driver of what is gone, it alone until it is settled", _settled((9, 0.0), btk.CoreUtils.SETTLED), (_evaluated, _again))
        _held.animation_data.drivers.find('pose.bones["bone"].location', index=0).data_path = 'pose.bones["gone"].location'
        del _evaluated[:]
        btk.CoreUtils.frame_player()(10)
        check("frame_player: the driver of a bone that is gone plays nothing to settle", _evaluated == [(10, 0.0)], _evaluated)
    finally:
        bpy.app.handlers.frame_change_post.remove(_count)
        bpy.app.handlers.depsgraph_update_post.remove(_count_again)
        bpy.data.objects.remove(_held)

    # --- scene_apart: what is worked out costs what is asked for ---------------------------------
    _scn.frame_set(3)
    _near = bpy.data.objects.new("near", None)
    _scn.collection.objects.link(_near)
    _near.parent = _beside
    _near.keyframe_insert("location", frame=1)
    _far = bpy.data.objects.new("far", None)
    _scn.collection.objects.link(_far)
    _scn.view_layers[0].update()
    _scenes = len(bpy.data.scenes)
    with btk.CoreUtils.scene_apart([_near]) as _apart:
        btk.CoreUtils.frame_player(_apart)(9)
        _graph = _apart.view_layers[0].depsgraph
        check("scene_apart: an object, and what it hangs under, stand at the frame gone to there", abs(_near.evaluated_get(_graph).matrix_world.translation.x - 9.0) < 1e-6)
        check("scene_apart: nothing else is worked out", not _far.evaluated_get(_graph).is_evaluated and {held.name for held in _graph.objects} == {"near"}, [held.name for held in _graph.objects])
        check("scene_apart: the scene and its objects stay where they are", _scn.frame_current == 3 and abs(_near.matrix_world.translation.x - 3.0) < 1e-6 and abs(_beside.location.x - 3.0) < 1e-6, (_scn.frame_current, _beside.location.x))
    check("scene_apart: it is gone after", len(bpy.data.scenes) == _scenes and _near.name in _scn.objects)
    # Bug, fixed 2026-12-30: what is hidden was not worked out there at all, though it was asked for.
    _near.hide_viewport = True
    _near.keyframe_insert("hide_viewport", frame=1)
    _scn.frame_set(4)
    with btk.CoreUtils.scene_apart([_near]) as _apart:
        btk.CoreUtils.frame_player(_apart)(7)
        check("scene_apart: a hidden object stands at the frame too, one a key hides", abs(_near.evaluated_get(_apart.view_layers[0].depsgraph).matrix_world.translation.x - 7.0) < 1e-6)
    check("scene_apart: and is hidden after, by its key", _near.hide_viewport and not btk.CoreUtils.animating_fcurves(_near)[-1].mute)
    btk.CoreUtils.evaluate([_near])
    check("evaluate: a hidden object is worked out", abs(_near.matrix_world.translation.x - 4.0) < 1e-6 and _near.hide_viewport, _near.matrix_world.translation.x)

    # Bug, fixed 2026-12-30: a driver that reads a property of the scene it is worked out in found none in a scene apart,
    # and Blender took it for broken from then on, till the file was opened again.
    _scn["gain"], _width = 2.0, _scn.render.resolution_x
    _scn.render.resolution_x = 1234
    for _index, _path in enumerate(('["gain"]', "render.resolution_x")):
        _driver = _far.driver_add("location", _index).driver
        _driver.type, _variable = "AVERAGE", _driver.variables.new()
        _variable.type = "CONTEXT_PROP"
        _variable.targets[0].context_property, _variable.targets[0].data_path = "ACTIVE_SCENE", _path
    _driver = _far.driver_add("location", 2).driver  # and one that names the scene, which stays where it is meanwhile
    _driver.type, _variable = "AVERAGE", _driver.variables.new()
    _variable.targets[0].id_type = "SCENE"
    _variable.targets[0].id, _variable.targets[0].data_path = _scn, "frame_current"
    _far["own"] = 0.0
    _far.driver_add('["own"]').driver.expression = "frame"  # beside the others: settled at each frame
    _by_far = bpy.data.objects.new("by_far", None)
    _scn.collection.objects.link(_by_far)
    _by_far.constraints.new("COPY_LOCATION").target = _far
    _scn.frame_set(5)
    _drivers = [_fc.driver for _fc in _far.animation_data.drivers][:2]
    for _what, _objs in (("what has such a driver", [_far]), ("what follows it", [_by_far])):
        btk.CoreUtils.evaluate(_objs)
        check(f"evaluate: {_what} reads the scene it is in", [_driver.is_valid for _driver in _drivers] == [True, True] and tuple(_by_far.matrix_world.translation)[:2] == (2.0, 1234.0), ([_driver.is_valid for _driver in _drivers], tuple(_by_far.matrix_world.translation)))
    with btk.CoreUtils.scene_apart([_by_far]) as _apart:
        btk.CoreUtils.frame_player(_apart)(9)
        _stood = tuple(_by_far.evaluated_get(_apart.view_layers[0].depsgraph).matrix_world.translation)
    check("scene_apart: as it does at a frame gone to there", _stood == (2.0, 1234.0, 9.0) and _scn.frame_current == 5, (_stood, _scn.frame_current))
    with btk.CoreUtils.frames_played(_scn) as _go:
        _go(6)
        _stood = tuple(_far.evaluated_get(_scn.view_layers[0].depsgraph).location)
    check("frames_played: and over a run of frames", _stood == (2.0, 1234.0, 6.0) and all(_driver.is_valid for _driver in _drivers), _stood)
    _scn["gain"] = 7.0
    _scn.update_tag()
    _far.update_tag()
    _scn.frame_set(8)
    check("scene_apart: such a driver goes on after", round(_far.location.x, 4) == 7.0, _far.location.x)
    del _scn["gain"]
    _scn.render.resolution_x = _width
    for _obj in (_near, _far, _beside, _by_far):
        bpy.data.objects.remove(_obj)
    _scn.frame_set(1)

    # --- select: Blender's cmds.select (replace / add / remove, the first one active) -------
    reset()
    bpy.ops.mesh.primitive_cube_add()
    sa = bpy.context.view_layer.objects.active
    bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0))
    sb_ = bpy.context.view_layer.objects.active
    bpy.ops.mesh.primitive_cube_add(location=(6, 0, 0))
    sc = bpy.context.view_layer.objects.active
    _vl = bpy.context.view_layer
    done = btk.CoreUtils.select([sb_, None, sa])
    check(
        "select: replaces the selection, skips None, makes the first active",
        done == [sb_, sa] and _sel_state() == (sb_, sorted([sa.name, sb_.name])),
        f"{done} {_sel_state()}",
    )
    btk.CoreUtils.select([sc], mode="add")
    check("select: add keeps the rest", len(_sel_state()[1]) == 3 and _vl.objects.active == sc)
    btk.CoreUtils.select([sa, sc], mode="remove")
    check("select: remove deselects only those", _sel_state()[1] == [sb_.name], f"{_sel_state()}")
    btk.CoreUtils.select([])
    check("select: replace with nothing clears the active too", _sel_state() == (None, []))
    sc.hide_set(True)
    check("select: a hidden object takes no select and is left out",
          btk.CoreUtils.select([sa, sc]) == [sa], f"{_sel_state()}")
    sc.hide_set(False)
    # measured: removing objects, then linking a new one, left the layer's iteration
    # reading a stale ``None`` until the active object was read (the resync)
    for o in list(bpy.data.objects):
        bpy.data.objects.remove(o, do_unlink=True)
    fresh = bpy.data.objects.new("fresh", bpy.data.meshes.new("fresh"))
    bpy.context.scene.collection.objects.link(fresh)  # data API: no operator resync
    check("select: right after removals (a stale layer entry) still selects",
          btk.CoreUtils.select([fresh]) == [fresh] and _vl.objects.active == fresh)
    try:
        btk.CoreUtils.select([fresh], mode="toggle")
    except ValueError:
        check("select: an unknown mode raises ValueError", True)
    else:
        check("select: an unknown mode raises ValueError", False)

    # --- edit_mode: the Edit-Mode bracket (scope alone, then prior state back) --------------
    reset()
    bpy.ops.mesh.primitive_cube_add()
    m1 = bpy.context.view_layer.objects.active
    bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0))
    m2 = bpy.context.view_layer.objects.active
    bpy.ops.curve.primitive_bezier_curve_add(location=(6, 0, 0))
    crv = bpy.context.view_layer.objects.active
    vl = bpy.context.view_layer
    for o in (m1, m2, crv):
        o.select_set(True)
    vl.objects.active = crv
    inside = {}
    with btk.CoreUtils.edit_mode([m1, m2]) as scope:
        inside["scope"] = list(scope)
        inside["modes"] = (m1.mode, m2.mode, crv.mode)
        inside["crv_selected"] = crv.select_get()
        inside["active"] = vl.objects.active
    check(
        "edit_mode: the scope alone enters Edit Mode, the first one active",
        inside["scope"] == [m1, m2]
        and inside["modes"] == ("EDIT", "EDIT", "OBJECT")
        and not inside["crv_selected"]
        and inside["active"] == m1,
        f"{inside}",
    )
    check(
        "edit_mode: prior selection, active object and Object Mode come back",
        (m1.mode, m2.mode) == ("OBJECT", "OBJECT")
        and all(o.select_get() for o in (m1, m2, crv))
        and vl.objects.active == crv,
    )
    # a prior Edit Mode on another object is re-entered on exit
    for o in vl.objects:
        o.select_set(o == m1)
    vl.objects.active = m1
    bpy.ops.object.mode_set(mode="EDIT")
    with btk.CoreUtils.edit_mode([m2]):
        inside["m1"] = m1.mode
    check(
        "edit_mode: the prior active object's own Edit Mode is left, then restored",
        inside["m1"] == "OBJECT" and m1.mode == "EDIT" and m2.mode == "OBJECT",
        f"inside={inside['m1']} after={m1.mode}/{m2.mode}",
    )
    bpy.ops.object.mode_set(mode="OBJECT")
    # the body raising still restores, and the error reaches the caller
    try:
        with btk.CoreUtils.edit_mode([m2]):
            raise ValueError("boom")
    except ValueError:
        raised = True
    else:
        raised = False
    check(
        "edit_mode: a raising body restores the state and re-raises",
        raised and m2.mode == "OBJECT" and vl.objects.active == m1,
    )

    # what is put away is edited with the rest, and stays put away
    m2.hide_set(True)
    kept = bpy.data.collections.new("kept")
    bpy.context.scene.collection.children.link(kept)
    m3 = bpy.data.objects.new("m3", m1.data.copy())
    kept.objects.link(m3)
    vl.layer_collection.children["kept"].exclude = True
    got = {}
    try:
        with btk.CoreUtils.edit_mode([m1, m2, m3]) as scope:
            got["inside"] = [o.mode for o in scope]
    except Exception as e:  # noqa: BLE001
        got["raised"] = repr(e)
    got["after"] = [o.mode for o in (m1, m2, m3)]
    got["away"] = (m2.hide_get(), list(m3.users_collection) == [kept])
    check(
        "edit_mode: a hidden mesh and one in an excluded collection are edited, and stay put away",
        got == {"inside": ["EDIT"] * 3, "after": ["OBJECT"] * 3, "away": (True, True)},
        f"{got}",
    )
    m2.hide_set(False)
    bpy.data.objects.remove(m3)
    bpy.data.collections.remove(kept)

    # the Qt-pump state: bpy.context.window is None, so context.view_layer falls back to the
    # scene's DEFAULT layer, while window_context_override enters windows[0] -- whose layer
    # the user may have switched. The prior state must be captured INSIDE the override.
    # Measured before the fix: the window layer's selected mesh entered Edit Mode beside the
    # scope (the body's operator would run on it too), that layer's selection came back as
    # the default layer's, and a curve scope left the mesh in Edit Mode.
    wins = bpy.context.window_manager.windows
    check("edit_mode (pump): precondition -- a window to override into", len(wins) > 0)
    if len(wins):
        win = wins[0]
        default_vl = bpy.context.scene.view_layers[0]
        win_vl = bpy.context.scene.view_layers.new("WindowLayer")
        prior_win_vl = win.view_layer
        win.view_layer = win_vl
        try:
            def pump_state():
                for o in default_vl.objects:
                    o.select_set(o == crv, view_layer=default_vl)
                default_vl.objects.active = crv
                for o in win_vl.objects:
                    o.select_set(o == m1, view_layer=win_vl)
                win_vl.objects.active = m1

            def win_state():
                return (
                    win_vl.objects.active,
                    [o for o in win_vl.objects if o.select_get(view_layer=win_vl)],
                )

            pump_state()
            with bpy.context.temp_override(window=None):
                outer = bpy.context.view_layer
                with btk.CoreUtils.window_context_override():
                    inner = bpy.context.view_layer
            check(
                "edit_mode (pump): precondition -- the override switches the view layer",
                outer == default_vl and inner == win_vl,
                f"outside={outer.name} inside={inner.name}",
            )
            with bpy.context.temp_override(window=None):
                with btk.CoreUtils.edit_mode([m2]):
                    inside["pump"] = (m1.mode, m2.mode)
            check(
                "edit_mode (pump): only the scope enters Edit Mode",
                inside["pump"] == ("OBJECT", "EDIT"),
                f"(m1, m2) = {inside['pump']}",
            )
            check(
                "edit_mode (pump): the window layer's selection + active come back, "
                "the default layer's are untouched",
                win_state() == (m1, [m1])
                and default_vl.objects.active == crv
                and [o for o in default_vl.objects if o.select_get(view_layer=default_vl)]
                == [crv]
                and (m1.mode, m2.mode) == ("OBJECT", "OBJECT"),
                f"window layer: {win_state()[0].name} {[o.name for o in win_state()[1]]}",
            )
            # the window-independent READERS resolve the same layer the override enters:
            # measured before the fix, all three read the scene default (crv) while every
            # operator run under the override acted on the window layer's m1.
            pump_state()
            with bpy.context.temp_override(window=None):
                got = (
                    btk.CoreUtils._active_view_layer(),
                    btk.selected_objects(),
                    btk.active_object(),
                )
            check(
                "readers (pump): _active_view_layer / selected_objects / active_object "
                "resolve the window's layer, not the scene default",
                got == (win_vl, [m1], m1),
                f"layer={got[0].name} sel={[o.name for o in got[1]]} "
                f"active={getattr(got[2], 'name', None)}",
            )

            # ...and so do the engine paths that pair a layer read with a write or an
            # operator. Each case starts from pump_state() (window layer: m1 selected +
            # active; default layer: crv), runs windowless, and checks the WINDOW layer
            # got the effect while the default layer was left alone. Measured before the
            # fix: the exports restored the default layer's selection into the window's,
            # the hidden-object export dropped a window-hidden mesh, the selectors wrote
            # the default layer, and the lightmap unwrap poll-failed.
            import shutil

            art = os.path.join(HERE, "temp_tests", "_core_utils_pump")
            os.makedirs(art, exist_ok=True)
            mat = bpy.data.materials.new("PumpMat")
            m2.data.materials.clear()
            m2.data.materials.append(mat)

            def default_untouched():
                return default_vl.objects.active == crv and [
                    o for o in default_vl.objects if o.select_get(view_layer=default_vl)
                ] == [crv]

            def usd_has_m2(path):
                with open(path, encoding="utf-8") as fh:
                    return btk.UsdUtils.sanitize_prim_name(m2.name) in fh.read()

            def hide_m2_in_window():
                m2.hide_set(True, view_layer=win_vl)

            def visible_inside():
                with btk.CoreUtils.visible_override([m2]):
                    return m2.visible_get(view_layer=win_vl)

            # The Lightmap Baker's reads: a light in a collection EXCLUDED from the
            # window's layer only (the bake renders the window's layer), and the
            # Scope / selection API its shared panel calls.
            def window_light():
                coll = bpy.data.collections.get("PumpLights")
                if coll is None:
                    coll = bpy.data.collections.new("PumpLights")
                    bpy.context.scene.collection.children.link(coll)
                    lamp = bpy.data.objects.new(
                        "PumpLamp", bpy.data.lights.new("PumpLamp", "POINT")
                    )
                    coll.objects.link(lamp)
                win_vl.layer_collection.children[coll.name].exclude = True

            def lamp_row():
                rows = btk.LightmapBaker._light_rows(bpy.context.scene)
                return next((r for r in rows if "PumpLamp" in r), "")

            def preserved_inside():
                with btk.CoreUtils.preserved_selection():
                    with btk.CoreUtils.window_context_override():
                        for o in bpy.context.view_layer.objects:
                            o.select_set(o == m2)
                        bpy.context.view_layer.objects.active = m2

            cases = [
                # name, setup, run (windowless), expectation(result) on the window layer
                (
                    "FbxUtils.export restores the window layer's selection",
                    None,
                    lambda: btk.FbxUtils.export(
                        os.path.join(art, "a.fbx"), objects=[m2]
                    ),
                    lambda r: win_state() == (m1, [m1]),
                ),
                (
                    "UsdUtils.export restores the window layer's selection",
                    None,
                    lambda: btk.UsdUtils.export(
                        os.path.join(art, "a.usda"), objects=[m2]
                    ),
                    lambda r: win_state() == (m1, [m1]),
                ),
                (
                    "UsdUtils.export(include_hidden) ships a mesh hidden in the window "
                    "layer and hides it there again",
                    hide_m2_in_window,
                    lambda: btk.UsdUtils.export(
                        os.path.join(art, "b.usda"), objects=[m2], include_hidden=True
                    ),
                    lambda r: usd_has_m2(os.path.join(art, "b.usda"))
                    and m2.hide_get(view_layer=win_vl)
                    and not m2.hide_get(view_layer=default_vl),
                ),
                (
                    "visible_override reveals in the window layer, then re-hides",
                    hide_m2_in_window,
                    visible_inside,
                    lambda r: r is True and m2.hide_get(view_layer=win_vl),
                ),
                (
                    "preserved_selection restores the window layer's selection",
                    None,
                    preserved_inside,
                    lambda r: win_state() == (m1, [m1]),
                ),
                (
                    "DisplayUtils.get_visible_geometry reads the window layer",
                    hide_m2_in_window,
                    lambda: btk.DisplayUtils.get_visible_geometry(),
                    lambda r: m1 in r and m2 not in r,
                ),
                (
                    "MatUtils.select_by_material selects in the window layer",
                    None,
                    lambda: btk.MatUtils.select_by_material(mat),
                    lambda r: win_state() == (m2, [m2]),
                ),
                (
                    "EditUtils.get_similar_mesh(select) selects in the window layer",
                    None,
                    lambda: btk.EditUtils.get_similar_mesh(
                        [m1], vertex=True, face=True, select=True
                    ),
                    lambda r: win_state() == (m2, [m2]),
                ),
                (
                    "Selection.select_by_type selects in the window layer",
                    None,
                    lambda: btk.Selection.select_by_type(
                        "Polygon Meshes", objects=[m2, crv]
                    ),
                    lambda r: win_state() == (m2, [m2]),
                ),
                (
                    "LightmapWebExport.export_glb(objects=) exports windowless, from "
                    "the window layer",
                    None,
                    lambda: btk.LightmapWebExport(
                        resolution=64, samples=1, device=None
                    ).export_glb(
                        os.path.join(art, "a.glb"), objects=[m2], texture_max_size=None
                    ),
                    lambda r: os.path.isfile(os.path.join(art, "a.glb")),
                ),
                (
                    "UvUtils.create_lightmap_uvs runs windowless and restores the "
                    "window layer's selection",
                    None,
                    lambda: btk.UvUtils.create_lightmap_uvs([m2]),
                    lambda r: r == [m2.name] and win_state() == (m1, [m1]),
                ),
                (
                    "LightmapBaker.preflight refuses a light the window layer excludes",
                    window_light,
                    lambda: btk.LightmapBaker(
                        include_environment=False, device=None
                    ).preflight(),
                    lambda r: isinstance(r, str),
                ),
                (
                    "LightmapBaker._light_rows reports the window layer's visibility",
                    window_light,
                    lamp_row,
                    lambda r: "viewport_visible=False" in r,
                ),
                (
                    "LightmapBaker.scope_meshes('visible') reads the window layer",
                    hide_m2_in_window,
                    lambda: btk.LightmapBaker.scope_meshes("visible"),
                    lambda r: m1 in r and m2 not in r,
                ),
                (
                    "LightmapBaker.select selects in the window layer",
                    None,
                    lambda: btk.LightmapBaker.select([m2]),
                    lambda r: r == [m2] and win_state() == (m2, [m2]),
                ),
            ]
            try:
                for name, setup, run, expect in cases:
                    pump_state()
                    m2.hide_set(False, view_layer=win_vl)
                    m2.hide_set(False, view_layer=default_vl)
                    if setup:
                        setup()
                    try:
                        with bpy.context.temp_override(window=None):
                            result = run()
                        ok, detail = expect(result), ""
                    except Exception as e:  # noqa: BLE001 -- a raise is a failed case
                        ok, detail = False, f"raised {e!r}"
                    act, sel = win_state()
                    check(
                        f"consumer (pump): {name}; default layer untouched",
                        ok and default_untouched(),
                        detail
                        or f"window: {getattr(act, 'name', None)} "
                        f"{[o.name for o in sel]}",
                    )
            finally:
                m2.hide_set(False, view_layer=win_vl)
                bpy.data.materials.remove(mat)
                shutil.rmtree(art, ignore_errors=True)
                _lamps = bpy.data.collections.get("PumpLights")
                if _lamps is not None:
                    for _o in list(_lamps.objects):
                        bpy.data.objects.remove(_o)
                    bpy.data.collections.remove(_lamps)

            # The windowless DEPSGRAPH: ``bpy.context.evaluated_depsgraph_get()`` is the
            # default layer's, which never evaluates a collection excluded there, and
            # ``evaluated_get`` then hands back the ORIGINAL object -- no modifiers.
            # Measured before the fix: the Scene Audit counted the subdivided cube (on
            # screen in the window's layer) at its 12 base triangles, not 48.
            coll = bpy.data.collections.new("PumpWindowOnly")
            bpy.context.scene.collection.children.link(coll)
            sub = m2.copy()
            sub.data = m2.data.copy()
            coll.objects.link(sub)
            sub.modifiers.new("Sub", "SUBSURF").levels = 1
            default_vl.layer_collection.children[coll.name].exclude = True
            try:
                dg_get = getattr(btk.CoreUtils, "_evaluated_depsgraph", None)
                with bpy.context.temp_override(window=None):
                    faces = (
                        len(sub.evaluated_get(dg_get()).data.polygons) if dg_get else None
                    )
                    audit = btk.SceneAnalyzer._collect(
                        [sub], False, collect_materials=False, collect_textures=False
                    )
                tris = [r["tris"] for r in audit["meshes"]]
                check(
                    "depsgraph (pump): the window layer's evaluated depsgraph, and the "
                    "Scene Audit reads it",
                    faces == 24 and tris == [48],
                    f"evaluated faces={faces} (24 subdivided, 6 raw) audit tris={tris}",
                )
                # the Marmoset cage's unit match measures the EVALUATED target: an
                # Array of the subdivided cube has a diagonal of ~4.1, the raw cube 3.5
                sub.modifiers.new("Arr", "ARRAY").count = 2
                from blendertk.mat_utils.marmoset_bridge.marmoset_bake import MarmosetBake

                with bpy.context.temp_override(window=None):
                    diagonal = MarmosetBake.HOST.standoffs([sub], [sub])[1]
                check(
                    "depsgraph (pump): the Marmoset bake measures its target as the "
                    "window layer's evaluated mesh",
                    diagonal is not None and diagonal > 3.8,
                    f"diagonal={diagonal} (~4.1 evaluated, 3.5 raw)",
                )
            finally:
                bpy.data.objects.remove(sub)
                bpy.data.collections.remove(coll)
            pump_state()
            with bpy.context.temp_override(window=None):
                with btk.CoreUtils.edit_mode([crv]):
                    inside["pump_crv"] = (crv.mode, m1.mode)
            check(
                "edit_mode (pump): a curve scope enters Edit Mode, and nothing is left there",
                inside["pump_crv"] == ("EDIT", "OBJECT")
                and all(o.mode == "OBJECT" for o in (m1, m2, crv)),
                f"inside (crv, m1) = {inside['pump_crv']}, after m1={m1.mode}",
            )
        finally:
            # the real window is back in context, still showing the window layer
            win_vl.objects.active = m1
            if m1.mode != "OBJECT":
                bpy.ops.object.mode_set(mode="OBJECT")
            win.view_layer = prior_win_vl
            bpy.context.scene.view_layers.remove(win_vl)

    # --- undo pushes land from a WINDOW-LESS context (a Qt panel's slot) -----------------
    # Qt input reaches a panel's slots through GHOST's native message dispatch, where
    # ``bpy.context.window`` / ``screen`` are None: ``ed.undo_push`` fails its poll there
    # ("context is incorrect"), every caller swallowed it, and the edit took NO step -- one
    # Ctrl+Z reverted the user's previous operation with it and Redo dropped the edit
    # (measured in GUI Blender 5.1 through a native-dispatched message; headless,
    # ``temp_override(window=None)`` fails the same poll).
    import contextlib
    import logging
    from unittest import mock

    from blendertk.core_utils._core_utils import CoreUtils, _CoreUtilsInternal

    def windowless():
        return bpy.context.temp_override(window=None)

    def undo_round(edit):
        """(edited, after ONE undo, previous op kept, after redo) for *edit* run windowless."""
        reset()
        ob = bpy.data.objects.new("UndoProbe", None)
        bpy.context.scene.collection.objects.link(ob)
        bpy.ops.ed.undo_push(message="baseline")
        bpy.data.objects["UndoProbe"]["prev"] = 1
        bpy.ops.ed.undo_push(message="previous op")
        with windowless():
            edit(bpy.data.objects["UndoProbe"])

        def state():
            o = bpy.data.objects.get("UndoProbe")
            return (o.get("edit"), "prev" in o.keys()) if o else None

        edited = state()
        bpy.ops.ed.undo()
        undone = state()
        bpy.ops.ed.redo()
        return edited, undone, state()

    def chunk_edit(o):
        with CoreUtils.undo_chunk("Windowless edit"):
            o["edit"] = 2

    def push_edit(o):
        o["edit"] = 2
        CoreUtils.undo_push("Windowless edit")

    @CoreUtils.undoable
    def undoable_edit(o):
        o["edit"] = 2

    @CoreUtils.undoable
    def nested_undoable(o):
        o["inner"] = 1

    def nested_edit(o):
        # Maya's chunks nest, and a Blender chunk does too: global undo is off inside
        # the outer one, so a nested undoable's or chunk's push records nothing and the
        # outer push is the one step (the Wheel Rig's build nests freeze_transforms).
        with CoreUtils.undo_chunk("Outer edit"):
            nested_undoable(o)
            with CoreUtils.undo_chunk("Inner edit"):
                o["edit"] = 2

    for name, edit in (
        ("undo_chunk", chunk_edit),
        ("undo_push", push_edit),
        ("undoable", undoable_edit),
        ("nested undo_chunk / undoable", nested_edit),
    ):
        try:
            got = undo_round(edit)
        except Exception as e:
            got = f"raised {type(e).__name__}: {e}"
        check(
            f"undo: windowless {name} is one step (undo reverts it alone, redo restores)",
            got == ((2, True), (None, True), (2, True)),
            f"(edited, undone, redone)={got}",
        )

    # undo_checkpoint is ONE step for a driver build: pushed AFTER the body, the drivers
    # recompiled after the push. Pushed BEFORE it (as it was), no step held the build, so
    # Undo re-read only datablocks that differed between two steps: an edit to an EXISTING
    # one survived it (measured 2026-10-17 on a tube rig: its bind stayed on the mesh while
    # the armature was freed), and Redo could not bring the build back.
    @CoreUtils.undo_checkpoint
    def checkpoint_build():
        bpy.context.scene.collection.objects.link(bpy.data.objects.new("Built", None))
        bpy.data.objects["UndoProbe"]["edit"] = 2

    def built_state():
        o = bpy.data.objects.get("UndoProbe")
        return ("Built" in bpy.data.objects, o.get("edit"), "prev" in o.keys())

    try:
        reset()
        ob = bpy.data.objects.new("UndoProbe", None)
        bpy.context.scene.collection.objects.link(ob)
        bpy.ops.ed.undo_push(message="baseline")
        bpy.data.objects["UndoProbe"]["prev"] = 1
        bpy.ops.ed.undo_push(message="previous op")
        with windowless():
            checkpoint_build()
        built = built_state()
        bpy.ops.ed.undo()
        undone = built_state()
        bpy.ops.ed.redo()
        got = (built, undone, built_state())
    except Exception as e:
        got = f"raised {type(e).__name__}: {e}"
    check(
        "undo: undo_checkpoint is one step -- new AND existing datablocks undo, redo restores",
        got == ((True, 2, True), (False, None, True), (True, 2, True)),
        f"(built, after one undo, after redo)={got}",
    )

    # Still no window to push with -> False, and ONE warning per session, never silence.
    records = []
    handler = logging.Handler()
    handler.emit = records.append
    core_log = logging.getLogger("blendertk.core_utils._core_utils")
    core_log.addHandler(handler)
    try:
        _CoreUtilsInternal._undo_push_warned = False
        with mock.patch.object(
            CoreUtils, "window_context_override", contextlib.nullcontext
        ), windowless():
            first = CoreUtils.undo_push("No window")
            second = CoreUtils.undo_push("No window")
        warned = [r for r in records if r.levelno >= logging.WARNING]
        check(
            "undo_push: no window at all -> False, warned ONCE",
            first is False and second is False and len(warned) == 1,
            f"first={first} second={second} warnings={len(warned)}",
        )
    except Exception as e:
        check("undo_push: no window at all -> False, warned ONCE", False, repr(e))
    finally:
        core_log.removeHandler(handler)
        _CoreUtilsInternal._undo_push_warned = False

    # In Sculpt Mode a step of Blender's holds the sculpted mesh alone: undone back to a
    # stroke, or to the entering of the mode, a tool's step left all that the tool did
    # (measured on 5.1). So the tool's chunk takes one step more, from before it.
    def mode_state():
        o = bpy.data.objects["Sculpted"]
        return o.get("edit"), round(max(v.co.z for v in o.data.vertices), 3)

    def in_mode(mode, strokes=1):
        """A grid in *mode* with *strokes* sculpted, if that is the mode: each lifts it by 1."""
        if bpy.context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        reset()
        bpy.ops.mesh.primitive_grid_add(x_subdivisions=2, y_subdivisions=2)
        bpy.context.object.name = "Sculpted"
        bpy.data.objects["Sculpted"].data.color_attributes.new("c", "FLOAT_COLOR", "POINT")
        bpy.ops.ed.undo_push(message="baseline")
        bpy.ops.object.mode_set("EXEC_DEFAULT", True, mode=mode)
        for _ in range(strokes if mode == "SCULPT" else 0):
            bpy.ops.sculpt.mesh_filter("EXEC_DEFAULT", True, type="INFLATE", strength=1.0)
        return _CoreUtilsInternal._undo_pushed

    def states_of(*steps):
        """The state now, and after each of *steps* (``undo``, ``redo``)."""
        said = [mode_state()]
        for step in steps:
            getattr(bpy.ops.ed, step)()
            said.append(mode_state())
        return said

    def tool(may_cancel=False, begins=False, cancels=False, edits=True):
        with CoreUtils.undo_chunk("Tool", may_cancel=may_cancel) as step:
            if begins:
                step.begin()
            if edits:
                bpy.data.objects["Sculpted"]["edit"] = 2
            if cancels:
                step.cancel()

    def nested_tool(may_cancel):
        with CoreUtils.undo_chunk("Outer", may_cancel=may_cancel):
            tool()
            tool(may_cancel=True, begins=True)

    try:
        # a panel's slot runs with no window, where Blender says OBJECT whatever the mode is
        for strokes, where in ((0, contextlib.nullcontext), (1, contextlib.nullcontext), (1, windowless)):
            for said, edit in {
                "a chunk": tool,
                "one that may be canceled, begun": lambda: tool(True, True),
                "nested ones": lambda: nested_tool(False),
                "nested ones in one that may be canceled": lambda: nested_tool(True),
            }.items():
                before = in_mode("SCULPT", strokes)
                with where():
                    edit()
                pushed = _CoreUtilsInternal._undo_pushed - before
                got = states_of("undo", "redo", "undo", "undo")
                done, undone = (2, float(strokes)), (None, float(strokes))
                check(
                    f"undo: in Sculpt Mode after {strokes} stroke(s), {said}"
                    f"{' with no window' if where is windowless else ''}: one undo takes the tool back "
                    "and leaves the strokes, a redo brings it, one undo more shows nothing",
                    got == [done, undone, done, undone, undone] and pushed == 2,
                    f"{got} {pushed} steps",
                )
        before = in_mode("SCULPT", 2)
        tool(may_cancel=True, cancels=True, edits=False)
        with CoreUtils.undo_chunk("Canceled", may_cancel=True) as outer:
            outer.cancel()
            tool(edits=False)  # as a preview's passes run
        got = states_of("undo")
        check(
            "undo: in Sculpt Mode a canceled chunk, and what is nested in one, leaves no step",
            got == [(None, 2.0), (None, 1.0)] and _CoreUtilsInternal._undo_pushed == before,
            f"{got} {_CoreUtilsInternal._undo_pushed - before} steps",
        )
        for mode in ("OBJECT", "EDIT", "VERTEX_PAINT", "WEIGHT_PAINT", "TEXTURE_PAINT"):
            before = in_mode(mode)
            tool()
            pushed = _CoreUtilsInternal._undo_pushed - before
            got = states_of("undo", "redo")
            check(
                f"undo: in {mode} a tool takes the one step it did",
                got == [(2, 0.0), (None, 0.0), (2, 0.0)] and pushed == 1,
                f"{got} {pushed} steps",
            )
        bpy.context.preferences.edit.use_global_undo = False
        before = in_mode("SCULPT")
        tool()
        check("undo: global undo stays as the person has it", not bpy.context.preferences.edit.use_global_undo)
    except Exception as e:
        check("undo: Sculpt Mode", False, f"raised {type(e).__name__}: {e}")
    finally:
        bpy.context.preferences.edit.use_global_undo = True
        if bpy.context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")

    # Every push goes through the one helper: a direct ``ed.undo_push`` call anywhere else
    # in the package fails its poll in exactly the context the panels run in.
    import ast

    pkg_root = os.path.join(REPO, "blendertk")
    direct, unsaid, unbegun = [], [], []
    #: What hands its chunk on, or never edits under it: who begins it then.
    _BEGUN_ELSEWHERE = {
        ("blendshape_host.py", "one_undo"): "the edit's first write (_begins)",
        ("preview.py", "run"): "canceled at once: a pass takes no step",
        ("preview.py", "undo_step"): "commit() and apply() open a plain chunk inside",
        ("texture_path_editor.py", "repath"): "_repath_nodes and _repoint_lightmaps, in one of their own",
        ("texture_path_editor.py", "rename_lightmap"): "rename_texture_file, whose chunk is in it",
        ("_mat_utils.py", "rename_texture_file"): "_rename_texture_file, in one of its own",
        ("_articulated_rig.py", "_step"): "each edit, past its checks (test_articulated_rig)",
    }
    for dirpath, _dirs, files in os.walk(pkg_root):
        if "__pycache__" in dirpath:
            continue
        for fn in files:
            if not fn.endswith(".py"):
                continue
            path = os.path.join(dirpath, fn)
            with open(path, encoding="utf-8") as fh:
                tree = ast.parse(fh.read())
            allowed = set()
            if fn == "_core_utils.py":
                for f in ast.walk(tree):
                    if isinstance(f, ast.FunctionDef) and f.name == "undo_push":
                        allowed.update(id(n) for n in ast.walk(f))
            for f in ast.walk(tree):
                cancelable = [
                    n
                    for n in (ast.walk(f) if isinstance(f, ast.FunctionDef) else ())
                    if isinstance(n, ast.Call) and "undo_chunk(" in ast.unparse(n) and "may_cancel" in [k.arg for k in n.keywords]
                ]
                if not cancelable or (fn, f.name) in _BEGUN_ELSEWHERE:
                    continue
                handles = [
                    f"{ast.unparse(item.optional_vars)}.begin()"
                    for n in ast.walk(f)
                    if isinstance(n, ast.With)
                    for item in n.items
                    if item.context_expr in cancelable and item.optional_vars
                ]
                inner = [
                    n
                    for n in ast.walk(f)
                    if isinstance(n, ast.Call) and ast.unparse(n.func).endswith("undo_chunk") and n not in cancelable
                ]
                if len(handles) < len(cancelable) or not (inner or all(h in ast.unparse(f) for h in handles)):
                    unbegun.append(f"{fn}:{f.lineno} {f.name}()")
            for n in ast.walk(tree):
                for item in n.items if isinstance(n, ast.With) else ():
                    call, name = item.context_expr, item.optional_vars
                    if not (isinstance(call, ast.Call) and ast.unparse(call.func).endswith("undo_chunk") and name):
                        continue
                    canceled = f"{ast.unparse(name)}.cancel()"
                    if "may_cancel" not in [k.arg for k in call.keywords] and canceled in ast.unparse(n):
                        unsaid.append(f"{fn}:{n.lineno}")
                if (
                    isinstance(n, ast.Call)
                    and ast.unparse(n.func) == "bpy.ops.ed.undo_push"
                    and id(n) not in allowed
                ):
                    rel = os.path.relpath(path, pkg_root).replace(os.sep, "/")
                    direct.append(f"{rel}:{n.lineno}")
    check(
        "static: every undo push goes through CoreUtils.undo_push",
        not direct,
        "; ".join(direct),
    )
    # Else a refused edit in Sculpt Mode leaves the step pushed ahead of it.
    check("static: a chunk that may be canceled says so (may_cancel)", not unsaid, "; ".join(unsaid))
    # Else an undo in Sculpt Mode leaves what it did.
    check("static: a chunk that may be canceled says when it changes the scene (begin)", not unbegun, "; ".join(unbegun))

    # --- static guard: no view-layer access outside the window override -----------------
    # The runtime cases above pin a sample; this pins every site. Windowless,
    # ``context.view_layer`` and a bare ``select_set`` / ``select_get`` / ``hide_set`` /
    # ``hide_get`` / ``visible_get`` address the scene's DEFAULT layer, while the operators
    # run under ``window_context_override`` (and ``selected_objects`` / ``active_object``)
    # act on the window's. So such an access sits inside the override (a ``with`` block,
    # or a function decorated with it or ``_object_mode``) or passes ``view_layer=``;
    # the allowlist names each deliberate exception and why. The same holds for the
    # screen-context members (``bpy.context.selected_objects`` / ``active_object`` /
    # ``object`` / ``selected_editable_objects``: empty or ABSENT windowless -- read
    # ``CoreUtils.selected_objects()`` / ``active_object()``; ``mode``: OBJECT windowless,
    # whatever it is) and for
    # ``bpy.context.evaluated_depsgraph_get()`` (the default layer's depsgraph, which
    # never evaluates a collection excluded there -- use ``CoreUtils._evaluated_depsgraph()``).
    import ast

    _GUARDS = (
        "window_context_override",
        "temp_override",
        "edit_mode",
        "_object_mode",
        "_active_mode",
        "_operating_on",
    )
    _LAYER_CALLS = ("select_set", "select_get", "hide_set", "hide_get", "visible_get")
    _SCREEN = ("selected_objects", "active_object", "object", "selected_editable_objects", "mode")
    _ALLOW = {
        ("anim_utils/blendshape_animator/blendshape_host.py", "name"): "a shortcut: one "
        "in view in any layer is in a scene, and users_scene tells of the rest",
        ("edit_utils/selection.py", "select_island"): "BMFace.select_set on an edit "
        "bmesh, not an Object's view-layer state",
        ("core_utils/diagnostics/mesh_diag.py", "_reselect_faces"): "BMFace.select_set "
        "on an edit bmesh, not an Object's view-layer state",
        ("mat_utils/emissive_groups.py", "select"): "BMFace.select_set on an edit "
        "bmesh (its objects' select_set passes view_layer=)",
        ("core_utils/_core_utils.py", "visible_override"): "reveals on the context's "
        "AND the window's layer on purpose",
        ("core_utils/diagnostics/scene_audit.py", "_visible"): "explicit view_layer "
        "param; bare only as its None fallback",
        ("display_utils/outliner_tint.py", "_draw_impl"): "draw callback: runs with "
        "its window in context",
        ("edit_utils/target_weld.py", "_edit_meshes"): "modal operator's own context",
        ("edit_utils/target_weld.py", "_do_weld"): "modal operator's own context",
        ("edit_utils/target_weld.py", "_source_xy"): "modal operator's own context",
        ("edit_utils/selection.py", "_on_depsgraph"): "the None probe for a render "
        "handler context; the read goes through _active_view_layer",
        ("edit_utils/selection.py", "_safe_select_set"): "context-relative helper: "
        "select_by_type runs it under the override",
        ("edit_utils/selection.py", "_hide_get_safe"): "context-relative helper "
        "(select_by_type)",
        ("edit_utils/selection.py", "_select_uv_overlap"): "context-relative helper "
        "(select_by_type)",
        ("testing/_trial_reading.py", "read"): "a trial runs in a background Blender's own "
        "window",
        ("testing/_trial_scenes.py", "_start"): "build() only, under its override",
        ("env_utils/usd.py", "_reveal"): "context-relative: export runs it under its "
        "override, bake_transform_caches evaluates in the context's layer",
        ("env_utils/usd.py", "_restore_hidden"): "context-relative (see _reveal)",
        ("env_utils/usd.py", "hidden_objects"): "context-relative (see _reveal)",
        ("mat_utils/texture_baker.py", "_bake_one"): "only called from bake(), under "
        "its override",
        ("uv_utils/_auto_unwrap.py", "_restore_mode"): "run() only, under its "
        "override",
    }

    def _dotted(node):
        parts = []
        while isinstance(node, ast.Attribute):
            parts.append(node.attr)
            node = node.value
        if isinstance(node, ast.Name):
            parts.append(node.id)
        return ".".join(reversed(parts))

    def _layer_access(node):
        """A view-layer access that resolves the CONTEXT's layer, or None."""
        if isinstance(node, ast.Attribute) and node.attr == "view_layer":
            return "context.view_layer" if _dotted(node.value).endswith("context") else None
        if isinstance(node, ast.Attribute) and node.attr in _SCREEN:
            return f"bpy.context.{node.attr}" if _dotted(node.value) == "bpy.context" else None
        if not isinstance(node, ast.Call):
            return None
        if (
            isinstance(node.func, ast.Attribute)
            and node.func.attr == "evaluated_depsgraph_get"
            and _dotted(node.func.value) == "bpy.context"
        ):
            return "bpy.context.evaluated_depsgraph_get()"
        if (
            isinstance(node.func, ast.Name)
            and node.func.id == "getattr"
            and len(node.args) > 1
            and getattr(node.args[1], "value", None) in _SCREEN
            and _dotted(node.args[0]) == "bpy.context"
        ):
            return f"getattr(bpy.context, {node.args[1].value!r})"
        if (
            isinstance(node.func, ast.Name)
            and node.func.id == "getattr"
            and len(node.args) > 1
            and getattr(node.args[1], "value", None) == "view_layer"
            and _dotted(node.args[0]).endswith("context")
        ):
            return "getattr(context, 'view_layer')"
        if (
            isinstance(node.func, ast.Attribute)
            and node.func.attr in _LAYER_CALLS
            and not any(k.arg == "view_layer" for k in node.keywords)
        ):
            return node.func.attr
        return None

    def _unguarded(tree):
        parents = {c: p for p in ast.walk(tree) for c in ast.iter_child_nodes(p)}
        for node in ast.walk(tree):
            kind = _layer_access(node)
            parent = parents.get(node)
            if kind is None or (  # ``view_layer.update()`` evaluates, never selects
                isinstance(parent, ast.Attribute) and parent.attr == "update"
            ):
                continue
            func, guarded, cur = None, False, node
            while cur in parents and not guarded:
                cur = parents[cur]
                if isinstance(cur, ast.With):
                    guarded = any(
                        g in ast.unparse(i.context_expr) for i in cur.items for g in _GUARDS
                    )
                elif isinstance(cur, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    func = func or cur.name
                    guarded = any(
                        g in ast.unparse(d) for d in cur.decorator_list for g in _GUARDS
                    )
            if not guarded:
                yield func, node.lineno, kind

    pkg_root = os.path.join(REPO, "blendertk")
    stray, seen = [], set()
    for dirpath, dirnames, filenames in os.walk(pkg_root):
        # templates run in their own headless Blender, where the context has a window
        dirnames[:] = [d for d in dirnames if d not in ("__pycache__", "templates")]
        for fname in filenames:
            if not fname.endswith(".py"):
                continue
            path = os.path.join(dirpath, fname)
            rel = os.path.relpath(path, pkg_root).replace(os.sep, "/")
            with open(path, encoding="utf-8") as fh:
                tree = ast.parse(fh.read())
            for func, lineno, kind in _unguarded(tree):
                if (rel, func) in _ALLOW:
                    seen.add((rel, func))
                else:
                    stray.append(f"{rel}:{lineno} {func}() {kind}")
    check(
        "static: every view-layer access runs under the window override "
        f"({len(seen)} allowlisted sites)",
        not stray,
        "; ".join(stray[:12]) + (f" (+{len(stray) - 12} more)" if len(stray) > 12 else ""),
    )
    check(
        "static: no stale allowlist entries",
        set(_ALLOW) <= seen,
        "; ".join(f"{r}:{f}" for r, f in sorted(set(_ALLOW) - seen)),
    )

    # A select_set / hide_set INSIDE a live ``<view_layer>.objects`` loop rebuilds the
    # base list mid-walk when a collection link changed around an operator earlier in
    # the callback, and the walk skips the relinked object (measured; see the
    # preserved_selection case). Such loops walk a ``list(...)`` of the objects.
    live = []
    for dirpath, dirnames, filenames in os.walk(pkg_root):
        dirnames[:] = [d for d in dirnames if d not in ("__pycache__", "templates")]
        for fname in filenames:
            if not fname.endswith(".py"):
                continue
            path = os.path.join(dirpath, fname)
            with open(path, encoding="utf-8") as fh:
                tree = ast.parse(fh.read())
            for node in ast.walk(tree):
                it = getattr(node, "iter", None) if isinstance(node, ast.For) else None
                if isinstance(it, ast.IfExp):
                    it = it.body
                layer = getattr(it, "value", None)
                if not (
                    isinstance(it, ast.Attribute)
                    and it.attr == "objects"
                    and (  # a path through a layer, or the resolver's own call
                        "view_layer" in _dotted(layer)
                        or _dotted(layer) == "vl"
                        or isinstance(layer, ast.Call)
                        and _dotted(layer.func).endswith("_active_view_layer")
                    )
                ):
                    continue
                writes = any(
                    isinstance(n, ast.Call)
                    and isinstance(n.func, ast.Attribute)
                    and n.func.attr in ("select_set", "hide_set")
                    for stmt in node.body
                    for n in ast.walk(stmt)
                )
                if writes:
                    rel = os.path.relpath(path, pkg_root).replace(os.sep, "/")
                    live.append(f"{rel}:{node.lineno}")
    check(
        "static: no select_set / hide_set inside a live view_layer.objects loop",
        not live,
        "; ".join(live),
    )

    # Replacing the selection is ``CoreUtils.select``: a hand-written loop over the
    # layer's objects calling ``select_set`` misses the resync (a stale entry reads None).
    loops = []
    for dirpath, dirnames, filenames in os.walk(pkg_root):
        dirnames[:] = [d for d in dirnames if d not in ("__pycache__", "templates")]
        for fname in filenames:
            if not fname.endswith(".py"):
                continue
            path = os.path.join(dirpath, fname)
            with open(path, encoding="utf-8") as fh:
                tree = ast.parse(fh.read())
            for node in ast.walk(tree):
                if not isinstance(node, ast.For):
                    continue
                it = node.iter
                if isinstance(it, ast.Call) and _dotted(it.func) == "list" and it.args:
                    it = it.args[0]
                if not (
                    isinstance(it, ast.Attribute)
                    and it.attr == "objects"
                    and ("view_layer" in _dotted(it.value) or _dotted(it.value) == "vl")
                ):
                    continue
                if any(
                    isinstance(n, ast.Call)
                    and isinstance(n.func, ast.Attribute)
                    and n.func.attr == "select_set"
                    for stmt in node.body
                    for n in ast.walk(stmt)
                ):
                    rel = os.path.relpath(path, pkg_root).replace(os.sep, "/")
                    loops.append(f"{rel}:{node.lineno}")
    check(
        "static: selection is set through CoreUtils.select, not a layer loop",
        not loops,
        "; ".join(loops),
    )

    # --- ensure_component_mode / ensure_object_mode: Maya's component / object mode ----------
    # (mayatk's names: what a Slots class shared by both hosts calls through ``self.tk``)
    reset()
    bpy.ops.mesh.primitive_cube_add()
    cm_mesh = bpy.context.view_layer.objects.active
    bpy.ops.curve.primitive_bezier_curve_add(location=(4, 0, 0))
    cm_curve = bpy.context.view_layer.objects.active
    cm_vl = bpy.context.view_layer
    cm_modes = bpy.context.scene.tool_settings
    btk.CoreUtils.select([cm_mesh, cm_curve])
    cm_vl.objects.active = cm_curve  # the active object is not of the type asked for
    got = btk.CoreUtils.ensure_component_mode("mesh", "edge")
    check(
        "ensure_component_mode: a selected mesh that is not active is made active, edited",
        got is cm_mesh
        and cm_mesh.mode == "EDIT"
        and cm_vl.objects.active is cm_mesh
        and cm_curve.mode == "OBJECT",
        f"got={getattr(got, 'name', got)} modes={cm_mesh.mode}/{cm_curve.mode}",
    )
    check(
        "ensure_component_mode: the component mask is set",
        tuple(cm_modes.mesh_select_mode) == (False, True, False),
        f"{tuple(cm_modes.mesh_select_mode)}",
    )
    got = btk.CoreUtils.ensure_component_mode("MESH", "VERT")
    check(
        "ensure_component_mode: already editing -> the same object, Blender's names too",
        got is cm_mesh
        and cm_mesh.mode == "EDIT"
        and tuple(cm_modes.mesh_select_mode) == (True, False, False),
    )
    check(
        "ensure_object_mode: Edit Mode is left, True returned",
        btk.CoreUtils.ensure_object_mode() is True and cm_mesh.mode == "OBJECT",
    )
    check("ensure_object_mode: a no-op in Object Mode", btk.CoreUtils.ensure_object_mode() is True)
    btk.CoreUtils.select([cm_curve])
    check(
        "ensure_component_mode: no object of the type -> None, nothing entered",
        btk.CoreUtils.ensure_component_mode("mesh") is None and cm_curve.mode == "OBJECT",
    )
    check(
        "ensure_component_mode: a curve enters Edit Mode for the curve type",
        btk.CoreUtils.ensure_component_mode("curve") is cm_curve and cm_curve.mode == "EDIT",
    )
    btk.CoreUtils.ensure_object_mode()
    # the Qt-pump state (no context window): both still act on the window's layer
    btk.CoreUtils.select([cm_mesh])
    with bpy.context.temp_override(window=None):
        got = btk.CoreUtils.ensure_component_mode("mesh")
        pump_mode = cm_mesh.mode
        left = btk.CoreUtils.ensure_object_mode()
    check(
        "ensure_component_mode / ensure_object_mode work windowless (the Qt-pump state)",
        got is cm_mesh and pump_mode == "EDIT" and left is True and cm_mesh.mode == "OBJECT",
        f"got={getattr(got, 'name', got)} inside={pump_mode} after={cm_mesh.mode}",
    )

    # ---- Edit Mode left for a block: exactly those that were in it are in it again.
    # Bug, fixed 2026-12-30: all that was selected was taken in, and what was not left out.
    btk.CoreUtils.ensure_object_mode()
    em = {}
    for em_name in "abc":
        bpy.ops.mesh.primitive_cube_add()
        em[em_name] = bpy.context.view_layer.objects.active
    btk.CoreUtils.select([em["a"], em["b"]])
    bpy.ops.object.mode_set(mode="EDIT")
    btk.CoreUtils.select([em["c"], em["a"]])
    cm_vl.objects.active = em["a"]
    em_look = lambda: ({n: (o.mode, o.select_get()) for n, o in em.items()}, cm_vl.objects.active)  # noqa: E731
    em_was, em_in = em_look(), {}
    with btk.CoreUtils._in_object_mode():
        em_in["_in_object_mode"] = {o.mode for o in em.values()}
    em_after = {"_in_object_mode": em_look()}
    with btk.CoreUtils.edit_mode([em["c"]]):
        em_in["edit_mode"] = {o.mode for n, o in em.items() if n != "c"}
    em_after["edit_mode"] = em_look()
    for em_name in em_in:
        check(f"{em_name}: Edit Mode is left by all, and entered by those that were in it", em_in[em_name] == {"OBJECT"} and em_after[em_name] == em_was, f"{em_in[em_name]} {em_was} {em_after[em_name]}")
    btk.CoreUtils.ensure_object_mode()

    # ---- animating_fcurves: the fcurves animating one ID, through the slot
    # assigned to it (the kernel's reader, for a part below anim_utils: Emissive
    # Groups reads a node tree's). A slotted action holding two IDs' channels
    # hands each owner its own; a holder it gave no slot, none. Added: 2026-11-26
    _owners = [bpy.data.objects.new(n, None) for n in ("anim_owner_a", "anim_owner_b", "anim_slotless")]
    for _o in _owners:
        bpy.context.scene.collection.objects.link(_o)
    _a, _b, _c = _owners
    _a.keyframe_insert("location", index=0, frame=1)
    _shared = _a.animation_data.action
    _b.animation_data_create()
    _b.animation_data.action = _shared
    _b.animation_data.action_slot = _shared.slots.new(id_type="OBJECT", name="anim_owner_b")
    _b.keyframe_insert("rotation_euler", index=2, frame=1)
    _c.animation_data_create()
    _c.animation_data.action = _shared

    def _channels(owner):
        return sorted((fc.data_path, fc.array_index) for fc in btk.CoreUtils.animating_fcurves(owner))

    check(
        "animating_fcurves: each owner of one slotted action reads only its own channels",
        len(_shared.slots) == 2
        and (_channels(_a), _channels(_b), _channels(_c))
        == ([("location", 0)], [("rotation_euler", 2)], []),
        (len(_shared.slots), _channels(_a), _channels(_b), _channels(_c)),
    )
    check(
        "animating_fcurves: an ID nothing animates has none",
        btk.CoreUtils.animating_fcurves(bpy.data.objects.new("anim_none", None)) == [],
    )

    # ---- driver_plays: whether a driver gives another value as the scene plays, as far
    # as what it reads does. Added: 2026-12-29
    _names = ("plays_read", "plays_kid", "plays_led", "plays_strip", "plays_still", "plays_host")
    _read, _kid, _led, _strip, _still, _host = (bpy.data.objects.new(n, None) for n in _names)
    for _o in (_read, _kid, _led, _strip, _still, _host):
        bpy.context.scene.collection.objects.link(_o)
        _o["on"] = _o["off"] = 1.0
    _kid.parent = _read
    _read.keyframe_insert('["on"]', frame=1)
    _read.keyframe_insert("location", index=0, frame=1)
    _led.constraints.new("COPY_LOCATION").target = _still
    _strip.keyframe_insert('["on"]', frame=1)
    _anim = _strip.animation_data
    _anim.nla_tracks.new().strips.new("held", 1, _anim.action).select = False
    _anim.action = None

    def _driven(owner, path, *reads, text=""):
        """A driver of *owner*'s *path* that reads *reads*, ``(an object, a data path; none: where it stands)``."""
        fc = owner.driver_add(path)
        fc.driver.type = "SCRIPTED" if text else "SUM"
        for name, (end, at) in zip("ab", reads):
            var = fc.driver.variables.new()
            var.name, var.type = name, "SINGLE_PROP" if at else "TRANSFORMS"
            if at:
                var.targets[0].id_type = end.id_type
            var.targets[0].id = end
            if at:
                var.targets[0].data_path = at
        fc.driver.expression = text or fc.driver.expression
        return fc

    _driven(_still, '["on"]', (_read, '["on"]'))
    _driven(_still, '["off"]', (_read, '["off"]'))
    # what a path reaches in another data-block, or that is worked out as the scene is
    _shape, _bones = bpy.data.meshes.new("plays_shape"), bpy.data.armatures.new("plays_bones")
    _shape.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
    _worn, _rig, _calm, _corner = (bpy.data.objects.new(f"plays_{n}", d) for n, d in (("worn", _shape), ("rig", _bones), ("calm", bpy.data.meshes.new("plays_calm")), ("corner", None)))
    for _o in (_worn, _rig, _calm, _corner):
        bpy.context.scene.collection.objects.link(_o)
    _shape["on"] = _shape["off"] = 1.0
    _shape.keyframe_insert('["on"]', frame=1)
    for _n in ("Basis", "on", "off"):
        _worn.shape_key_add(name=_n)
    _shape.shape_keys.key_blocks["on"].keyframe_insert("value", frame=1)
    _paint = bpy.data.materials.new("plays_paint")
    _dials = [_paint.node_tree.nodes.new("ShaderNodeValue") for _n in range(2)]
    _dials[0].outputs[0].keyframe_insert("default_value", frame=1)
    _bevel = _calm.modifiers.new("cut", "BEVEL")
    _bevel.keyframe_insert("width", frame=1)
    _corner.parent, _corner.parent_type = _worn, "VERTEX"
    _posed = bpy.data.objects.new("plays_posed", _bones)
    bpy.context.scene.collection.objects.link(_posed)
    bpy.context.view_layer.objects.active = _rig
    bpy.ops.object.mode_set(mode="EDIT")
    _bones.edit_bones.new("b").tail = (0, 1, 0)
    bpy.ops.object.mode_set(mode="OBJECT")
    _rig.pose.bones["b"].keyframe_insert("location", frame=1)
    _bones.bones["b"].keyframe_insert("use_inherit_rotation", frame=1)
    _calm["on"] = 1.0
    _calm.keyframe_insert('["on"]', frame=1)
    _calm.animation_data.nla_tracks.new().strips.new("held", 1, _calm.animation_data.action).select = True
    _calm.animation_data.action = None
    bpy.context.view_layer.objects.active = _calm
    _calm.select_set(True)
    _area = bpy.context.screen.areas[0]
    _area.type, _was = "NLA_EDITOR", _area.type
    with bpy.context.temp_override(area=_area, region=next(r for r in _area.regions if r.type == "WINDOW")):
        bpy.ops.nla.meta_add()
    _area.type = _was
    check("_nla_fcurves: those of a strip in a meta strip too", [(s.name, fc.data_path) for s, fc in btk.CoreUtils._nla_fcurves(_calm) if fc.data_path == '["on"]'] == [("held", '["on"]')], [s.type for s in _calm.animation_data.nla_tracks[0].strips])
    _tells = {
        "a number its mesh is keyed by": (True, [(_worn, 'data["on"]')], ""),
        "one its mesh is not": (False, [(_worn, 'data["off"]')], ""),
        "a shape key that is keyed": (True, [(_worn, 'data.shape_keys.key_blocks["on"].value')], ""),
        "that by its number": (True, [(_worn, "data.shape_keys.key_blocks[1].value")], ""),
        "a shape key that is not": (False, [(_worn, 'data.shape_keys.key_blocks["off"].value')], ""),
        "a node of a material that is keyed": (True, [(_paint, f'node_tree.nodes["{_dials[0].name}"].outputs[0].default_value')], ""),
        "one of it that is not": (False, [(_paint, f'node_tree.nodes["{_dials[1].name}"].outputs[0].default_value')], ""),
        "where a bone's head is": (True, [(_rig, 'pose.bones["b"].head.x')], ""),
        "how a bone stands": (True, [(_rig, 'pose.bones["b"].matrix[3][0]')], ""),
        "a number of a bone that is not keyed": (False, [(_rig, 'pose.bones["b"].scale.x')], ""),
        "how wide a thing is": (True, [(_worn, "dimensions.x")], ""),
        "a point of a mesh": (True, [(_worn, "data.vertices[0].co.x")], ""),
        "a number told from one that is keyed": (True, [(_calm, 'modifiers["cut"].width_pct')], ""),
        "where one stands on a corner of a mesh": (True, [(_corner, "")], ""),
        "where that mesh stands": (False, [(_worn, "")], ""),
        "where one stands whose bones hang as their own data plays": (True, [(_posed, "")], ""),
        "nothing that is there": (True, [(_worn, "gone.x")], ""),
        "a number nothing keys, of one that is keyed": (False, [(_read, '["off"]')], ""),
        "a number that is keyed": (True, [(_read, '["on"]')], ""),
        "one of three that are keyed": (True, [(_read, "location.x")], ""),
        "a number a clip keys": (True, [(_strip, '["on"]')], ""),
        "a number driven by one that is keyed": (True, [(_still, '["on"]')], ""),
        "a number driven by one that is not": (False, [(_still, '["off"]')], ""),
        "where one stands that nothing moves": (False, [(_still, "")], ""),
        "where one stands under one that is keyed": (True, [(_kid, "")], ""),
        "the matrix of that": (True, [(_kid, "matrix_world[0][3]")], ""),
        "where one stands that is led": (True, [(_led, "")], ""),
        "the scene's frame": (True, [(bpy.context.scene, "frame_current")], ""),
        "the frame, by its name": (True, [(_read, '["off"]')], "a if frame > 4 else 0"),
        "a formula of its own numbers": (False, [(_read, '["off"]')], "min(a, 1e3) * sin(pi / 2) if a else 0"),
        "a function of a person's": (True, [(_read, '["off"]')], "mine(a)"),
        "nothing": (False, [], "1.0"),
    }
    _told = {}
    for _name, (_want, _reads, _text) in _tells.items():
        _told[_name] = btk.CoreUtils.driver_plays(_driven(_host, '["on"]', *_reads, text=_text))
        _host.driver_remove('["on"]')
    check("driver_plays: a driver plays as what it reads does", _told == {n: row[0] for n, row in _tells.items()}, {n: v for n, v in _told.items() if v != _tells[n][0]})

    # ---- purge_unused_data: the shared Edit panel's Optimize (Blender)
    _orphan = bpy.data.meshes.new("PurgeMe")
    _removed = btk.CoreUtils.purge_unused_data()
    check(
        "purge_unused_data removes an unused mesh and counts it",
        _removed >= 1 and "PurgeMe" not in bpy.data.meshes,
        _removed,
    )

    # ---- one undo takes back what a tool did to an OBJECT while a mesh was in Edit Mode, and
    # leaves the person's own mesh edit before it: Blender stores the edited mesh alone there.
    @CoreUtils.undoable
    @CoreUtils._object_mode
    def moves_the_object(obj):
        obj.location.x = 7.0

    def edited_state():
        obj = bpy.data.objects["Edited"]
        obj.update_from_editmode()
        return obj.mode, obj.location.x, round(obj.data.vertices[0].co.z, 3)

    try:
        reset()
        bpy.ops.mesh.primitive_cube_add(size=2)
        bpy.context.view_layer.objects.active.name = "Edited"
        bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.ed.undo_push(message="baseline")
        bpy.ops.transform.translate(value=(0, 0, 1))
        bpy.ops.ed.undo_push(message="the person's edit")
        moves_the_object(bpy.data.objects["Edited"])
        got = [edited_state()]
        for step in (bpy.ops.ed.undo, bpy.ops.ed.redo, bpy.ops.ed.undo, bpy.ops.ed.undo):
            step()
            got.append(edited_state())
        bpy.ops.object.mode_set(mode="OBJECT")
    except Exception as e:
        got = f"raised {type(e).__name__}: {e}"
    moved, before = ("EDIT", 7.0, 0.0), ("EDIT", 0.0, 0.0)
    check(
        "undo: an object changed from Edit Mode comes back, the person's edit before it kept",
        got == [moved, before, moved, before, ("EDIT", 0.0, -1.0)],
        got,
    )

    # ---- what no view shows stands where it stands for a tool too: Blender does not evaluate it,
    # so its matrix_world is old, or none at all after an undo or a file is opened.
    @CoreUtils._object_mode
    def stands_at(objects):
        return [round(o.matrix_world.translation.x, 3) for o in objects]

    # one a script has just moved or reshaped is read as it is now
    reset()
    bpy.ops.mesh.primitive_cube_add(size=2)
    o = bpy.context.view_layer.objects.active
    o.location.x = 5
    for vert in o.data.vertices:
        vert.co.x *= 3
    o.data.update()
    got = CoreUtils._object_mode(lambda objects: [(o.matrix_world.translation.x, o.bound_box[0][0]) for o in objects])([o])
    check("_object_mode: an object changed since the last evaluation is read as it is", got == [(5.0, -3.0)], got)

    def unseen(kind):
        """A 2 m cube under a group at x=2, itself at x=3 under it, shown to no view as *kind* says."""
        reset()
        top = bpy.context.scene.collection
        group = bpy.data.objects.new("grp", None)
        group.location.x = 2
        top.objects.link(group)
        bpy.ops.mesh.primitive_cube_add(size=2)
        o = bpy.context.view_layer.objects.active
        o.name, o.parent, o.location.x = "unseen", group, 3
        if kind == "hide_viewport":
            o.hide_viewport = True
        else:
            layer = bpy.data.collections.new("put away")
            top.children.link(layer)
            layer.objects.link(o)
            for home in [c for c in o.users_collection if c != layer]:
                home.objects.unlink(o)
            bpy.context.view_layer.layer_collection.children["put away"].exclude = True
        return o

    for kind in ("hide_viewport", "excluded"):
        o = unseen(kind)
        homes, flag = [c.name for c in o.users_collection], o.hide_viewport
        got = stands_at([o])
        check(f"_object_mode: an object no view shows is evaluated first ({kind})", got == [5.0], got)
        check(
            f"_object_mode: and is as hidden after ({kind})",
            [c.name for c in o.users_collection] == homes and o.hide_viewport == flag and not o.visible_get(),
        )
        with CoreUtils._operating_on([o], "tool") as taken:
            shown = [t.select_get() for t in taken]
            is_active = bpy.context.view_layer.objects.active == o
        check(f"_operating_on: takes the select while the block runs ({kind})", shown == [True] and is_active, shown)
        check(
            f"_operating_on: and is put away again ({kind})",
            [c.name for c in o.users_collection] == homes and o.hide_viewport == flag and not o.visible_get(),
        )
    reset()

    # ---- edit_mode with nothing it can edit says so in plain words
    reset()
    bpy.ops.mesh.primitive_cube_add()
    theirs = linked(bpy.context.view_layer.objects.active)
    said = tried(lambda: CoreUtils.edit_mode([theirs]).__enter__())
    check("edit_mode: none can be edited: a plain sentence, naming them",
          "RuntimeError" in said and theirs.name in said.partition("RuntimeError")[2] and "poll" not in said, said)

    # ---- all_ids: Blender 5.2 lists every datablock again in one collection of them all
    reset()
    bpy.ops.mesh.primitive_cube_add()
    every = CoreUtils.all_ids()
    check("all_ids: each datablock once, of every kind",
          len(every) == len(set(every)) and {"OBJECT", "MESH", "SCENE"} <= {held.id_type for held in every}, len(every))

    # ---- frame_rate: Blender keeps it as two numbers
    scene, off = bpy.context.scene, []
    was = scene.render.fps, scene.render.fps_base
    for rate in (24, 23.976, 29.97, 59.94, 0.5, 12.5, 240):
        CoreUtils.set_frame_rate(rate)
        off += [(rate, CoreUtils.frame_rate())] if abs(CoreUtils.frame_rate(scene) - rate) > 1e-5 * rate else []
    check("frame_rate: is what set_frame_rate set, a fractional one too", not off, off)
    scene.render.fps, scene.render.fps_base = was

    # ---- layer_collection: what a view layer has for a collection, however deep
    outer, inner, loose = (bpy.data.collections.new(name) for name in ("outer", "inner", "loose"))
    scene.collection.children.link(outer)
    outer.children.link(inner)
    held = [entry.collection for entry in CoreUtils.layer_collections()]
    check("layer_collections: the scene's own first, each before those in it",
          held[0] == scene.collection and held.index(outer) < held.index(inner), held)
    CoreUtils.layer_collection(inner).exclude = True
    other = scene.view_layers.new("other")
    check("layer_collection: found in the layer asked for",
          bpy.context.view_layer.layer_collection.children["outer"].children["inner"].exclude
          and not CoreUtils.layer_collection(inner, other).exclude and CoreUtils.layer_collection(loose) is None)
    scene.view_layers.remove(other)

    # ---- preserved_unkeyed: a frame step plays the keys over what a person set
    reset()
    bpy.ops.mesh.primitive_cube_add()
    keyed = bpy.context.view_layer.objects.active
    for frame, place in ((1, (0, 0, 0)), (20, (5, 0, 0))):
        keyed.location = place
        keyed.keyframe_insert("location", frame=frame)
    scene.frame_set(7)
    keyed.location = (0, 9, 0)
    reads = CoreUtils.scene_reads_time()
    check("scene_reads_time: asks the scene and leaves it", reads and tuple(keyed.location) == (0, 9, 0), tuple(keyed.location))
    with CoreUtils.preserved_unkeyed(), CoreUtils.preserved_frame():
        CoreUtils.frame_player()(1)
        within = tuple(keyed.location)
    check("preserved_unkeyed: what is not keyed is as it was set", within == (0, 0, 0) and tuple(keyed.location) == (0, 9, 0), (within, tuple(keyed.location)))
    # what only looks at the frames holds it by itself (not the motion and deform checks: ``test_motion_check``)
    keyed.shape_key_add(name="Basis")
    shape = keyed.shape_key_add(name="up")
    for frame, value in ((1, 0.0), (20, 1.0)):
        shape.value = value
        shape.keyframe_insert("value", frame=frame)
    for name, look in {
        "ScaleKeys' distance": lambda: btk.ScaleKeys._sample_motion_distance(keyed, 1, 20, 4),
        "bake_blend_shapes' samples": lambda: btk.AnimUtils._sample_blend_shapes([keyed], (1, 20)),
    }.items():
        scene.frame_set(7)
        keyed.location, shape.value = (0, 9, 0), 0.75
        look()
        stands = tuple(keyed.location), shape.value, scene.frame_current
        check(f"{name}: what a person set and did not key is as it was set", stands == ((0, 9, 0), 0.75, 7), stands)

    # ---- reveal: a mesh hidden by what a property of its own plays (fixed 2026-12-30: Blender 5.1 went down)
    reset()
    blinks = []
    for at in range(4):
        mesh = bpy.data.meshes.new(f"blinks{at}")
        mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
        blinks.append(bpy.data.objects.new(mesh.name, mesh))
        scene.collection.objects.link(blinks[-1])
        for frame, on in ((1, 1.0), (20, 0.0)):
            mesh["on"] = on
            mesh.keyframe_insert('["on"]', frame=frame)
        for flag in ("hide_viewport", "hide_render"):
            driver = blinks[-1].driver_add(flag).driver
            read = driver.variables.new()
            read.name, read.targets[0].id_type = "a", "MESH"
            read.targets[0].id, read.targets[0].data_path = mesh, '["on"]'
            driver.expression = "abs(a) < 0.5"
    seen = []
    for _turn in range(12):
        scene.frame_set(1)
        scene.frame_set(20)
        with CoreUtils.evaluable_override(blinks):
            seen.append(all(obj.visible_get() for obj in blinks))
    check("evaluable_override: shows a mesh that a property of its own hides", all(seen) and all(obj.hide_viewport for obj in blinks), seen)

except Exception as e:
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())

ok = all(l.startswith("OK") for l in lines)
print("\n===CORE-UTILS-SELECTION===")
print("\n".join(lines))
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
