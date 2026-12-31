"""blendertk bridge feature test: export_selection_fbx + RizomUVBridge send-script / discovery.

Run: blender --background --factory-startup --python blendertk/tests/test_bridges.py

Covers the export-and-hand-off foundation shared by the Substance / Marmoset / RizomUV bridges
(the actual app launch is not exercised — it would open RizomUV / Painter / Toolbag).
"""

import sys
import os
import shutil
import tempfile
import traceback
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
MONO = os.path.dirname(REPO)
# uitk: a full ``send()`` reads the bridge's parameter registry (uitk.bridge's
# Qt-free AttributeSpec), which the Marmoset bake-source checks drive.
for p in (REPO, os.path.join(MONO, "pythontk"), os.path.join(MONO, "uitk")):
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
    from blendertk.uv_utils.rizom_bridge._rizom_bridge import RizomUVBridge

    def reset():
        bpy.ops.object.select_all(action="DESELECT")
        for o in list(bpy.data.objects):
            bpy.data.objects.remove(o, do_unlink=True)
        for m in list(bpy.data.materials):
            bpy.data.materials.remove(m)

    tmp = tempfile.mkdtemp(prefix="btk_bridge_")

    # ---- export_selection_fbx -----------------------------------------------
    reset()
    bpy.ops.mesh.primitive_cube_add()
    cube = bpy.context.active_object
    bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0))
    other = bpy.context.active_object
    bpy.ops.object.select_all(action="DESELECT")
    cube.select_set(True)  # prior selection = {cube}

    out = os.path.join(tmp, "sel.fbx")
    written = btk.FbxUtils.export_selection_fbx(filepath=out, objects=[cube])
    check(
        "export_selection_fbx writes the file",
        written == out and os.path.isfile(out) and os.path.getsize(out) > 0,
    )
    check(
        "export_selection_fbx restores the prior selection",
        cube.select_get() and not other.select_get(),
    )

    bpy.ops.object.select_all(action="DESELECT")
    try:
        btk.FbxUtils.export_selection_fbx(filepath=os.path.join(tmp, "empty.fbx"))
        check("export_selection_fbx with nothing selected -> RuntimeError", False)
    except RuntimeError:
        check("export_selection_fbx with nothing selected -> RuntimeError", True)

    default_path = btk.FbxUtils.export_selection_fbx(objects=[cube])
    check(
        "export_selection_fbx default temp path",
        default_path.endswith("_bridge.fbx") and os.path.isfile(default_path),
    )
    os.remove(default_path)

    # ---- windowless (Qt event-pump timer) context ----------------------------
    # tentacle drives the bridge slots from a bpy.app.timers callback where
    # bpy.context.window is None: bpy.context.selected_objects raises AttributeError
    # (and io_scene_fbx's exporter reads it internally). Before the fix, the export
    # aborted with "Nothing selected to export." even with a valid selection + output
    # dir -- the reported Substance/Marmoset bug. FbxUtils.export now reads selection
    # window-independently and runs the operators under window_context_override().
    bpy.ops.object.select_all(action="DESELECT")
    cube.select_set(True)  # prior selection = {cube}
    win_out = os.path.join(tmp, "windowless.fbx")
    with bpy.context.temp_override(window=None):
        win_written = btk.FbxUtils.export_selection_fbx(
            filepath=win_out, objects=[cube]
        )
    check(
        "export_selection_fbx works with context.window=None (Qt-timer state)",
        win_written == win_out
        and os.path.isfile(win_out)
        and os.path.getsize(win_out) > 0,
    )
    check(
        "export_selection_fbx restores selection from the windowless state",
        cube.select_get() and not other.select_get(),
    )

    # objects given but all unresolvable -> guard raises, but the prior selection is restored
    # (the guard lives inside the try/finally, so DESELECT doesn't strand the caller's selection).
    bpy.ops.object.select_all(action="DESELECT")
    cube.select_set(True)
    try:
        btk.FbxUtils.export_selection_fbx(
            filepath=os.path.join(tmp, "unresolved.fbx"), objects=["__nope__"]
        )
        check("export_selection_fbx unresolved objects -> RuntimeError", False)
    except RuntimeError:
        check("export_selection_fbx unresolved objects -> RuntimeError", True)
    check(
        "export_selection_fbx restores selection after a guard raise",
        cube.select_get() and not other.select_get(),
    )

    # ---- Maya MEL FBX option names (vendored templates) ----------------------
    # The Substance/Marmoset templates are vendored verbatim from mayatk and carry Maya MEL FBX
    # names (FBXExportEmbeddedTextures) that mean nothing to Blender's export_scene.fbx. FbxUtils
    # must translate them, else the export faults with 'keyword "FBXExport..." unrecognized'.
    from blendertk.env_utils.fbx_utils import FbxUtils

    t = FbxUtils._translate_fbx_options(
        {"FBXExportEmbeddedTextures": True, "use_tspace": True}
    )
    check(
        "_translate_fbx_options maps FBXExportEmbeddedTextures -> Blender kwargs",
        t == {"use_tspace": True, "embed_textures": True, "path_mode": "COPY"},
        str(t),
    )
    t2 = FbxUtils._translate_fbx_options({"FBXExportEmbeddedTextures": False})
    check(
        "_translate_fbx_options False embed -> embed_textures False, no COPY",
        t2 == {"embed_textures": False},
        str(t2),
    )
    t3 = FbxUtils._translate_fbx_options(
        {"FBXExportSomethingMayaOnly": True, "embed_textures": True}
    )
    check(
        "_translate_fbx_options drops unmapped FBXExport* Maya-only names",
        t3 == {"embed_textures": True},
        str(t3),
    )

    bpy.ops.object.select_all(action="DESELECT")
    cube.select_set(True)
    maya_out = btk.FbxUtils.export_selection_fbx(
        filepath=os.path.join(tmp, "maya_opt.fbx"),
        objects=[cube],
        FBXExportEmbeddedTextures=True,  # the exact key from Substance's templates/new_project.py
    )
    check(
        "export_selection_fbx accepts a Maya MEL FBX name (no 'unrecognized keyword')",
        os.path.isfile(maya_out) and os.path.getsize(maya_out) > 0,
    )

    # A typo'd *Blender* kwarg must still error loudly (translation only touches FBXExport* keys).
    try:
        btk.FbxUtils.export_selection_fbx(
            filepath=os.path.join(tmp, "typo.fbx"),
            objects=[cube],
            not_a_real_kwarg=True,
        )
        check("real Blender-kwarg typo still errors (not silently dropped)", False)
    except (TypeError, RuntimeError):
        check("real Blender-kwarg typo still errors (not silently dropped)", True)

    # The *real* merged payload each bridge sends: engine _DEFAULT_FBX_OPTIONS (Blender-native) +
    # the template's embed option. Both bugs (windowless selection, Maya FBX name) blocked every
    # prior export, so this default set had never actually reached export_scene.fbx -- lock in that
    # every key is a valid kwarg.
    from blendertk.mat_utils.substance_bridge._substance_bridge import (
        _DEFAULT_FBX_OPTIONS as _SUB_FBX,
    )
    from blendertk.mat_utils.marmoset_bridge._marmoset_bridge import (
        _DEFAULT_FBX_OPTIONS as _MAR_FBX,
    )

    # ---- the USD carrier on the bake bridges (mirror of mayatk's pins) --------
    # The panel renders the Format combo only where the active template echoes
    # ``__CARRIER__``, so the engine's ``carriers`` and every send template must
    # agree; the USD option set must actually export through Blender's operator.
    import re as _re

    from blendertk.mat_utils.substance_bridge import _substance_bridge as _sub_mod
    from blendertk.mat_utils.marmoset_bridge import _marmoset_bridge as _mar_mod

    for _mod, _cls, _templates in (
        (_mar_mod, "MarmosetBridge", ("bake", "import", "lookdev")),
        (_sub_mod, "SubstanceBridge", ("new_project", "update_mesh")),
    ):
        check(
            f"{_cls} offers fbx then usd",
            getattr(_mod, _cls).carriers == ("fbx", "usd"),
        )
        for _stem in _templates:
            _txt = (_mod._TEMPLATE_DIR / f"{_stem}.py").read_text(encoding="utf-8")
            check(
                f"{_cls} {_stem}.py echoes __CARRIER__ (surfaces the Format combo)",
                bool(_re.search(r"__CARRIER__", _txt)),
            )
    # What tentacle's shared Marmoset / Substance Bridge panels read off the
    # engine CLASS (its HostBridge): the registry, the template folder and the
    # (template, mode) list the combo opens on. Mirror of mayatk's.
    for _mod, _cls, _initial in (
        (_mar_mod, "MarmosetBridge", ("bake", _mar_mod.ROUND_TRIP)),
        (_sub_mod, "SubstanceBridge", ("new_project", _sub_mod.SEND_TO)),
    ):
        _bridge_cls = getattr(_mod, _cls)
        _modes = _bridge_cls.list_template_modes()
        check(
            f"{_cls}: registry, template folder and modes come off the class",
            {"SCOPE", "BAKE_SOURCE_SET"} <= set(_bridge_cls.params_registry().PARAMS)
            and _bridge_cls.TEMPLATE_DIR == _mod._TEMPLATE_DIR
            and _initial in _modes,
            f"{_modes}",
        )
    for _name, _opts in (
        ("substance", _sub_mod._DEFAULT_USD_OPTIONS),
        ("marmoset", _mar_mod._DEFAULT_USD_OPTIONS),
    ):
        bpy.ops.object.select_all(action="DESELECT")
        cube.select_set(True)
        _u = os.path.join(tmp, f"{_name}_payload.usd")
        try:
            btk.UsdUtils.export_selection_usd(filepath=_u, objects=[cube], **_opts)
            check(
                f"{_name} _DEFAULT_USD_OPTIONS payload exports",
                os.path.isfile(_u) and os.path.getsize(_u) > 0,
            )
        except Exception as e:  # noqa: BLE001
            check(f"{_name} _DEFAULT_USD_OPTIONS payload exports", False, repr(e))

    for _name, _defaults, _extra in (
        (
            "substance",
            _SUB_FBX,
            {"FBXExportEmbeddedTextures": True},
        ),  # templates/new_project.py
        ("marmoset", _MAR_FBX, {}),
    ):
        bpy.ops.object.select_all(action="DESELECT")
        cube.select_set(True)
        _merged = dict(_defaults)
        _merged.update(_extra)
        _p = os.path.join(tmp, f"{_name}_payload.fbx")
        try:
            btk.FbxUtils.export_selection_fbx(filepath=_p, objects=[cube], **_merged)
            check(
                f"{_name} _DEFAULT_FBX_OPTIONS payload exports",
                os.path.isfile(_p) and os.path.getsize(_p) > 0,
            )
        except Exception as e:
            check(f"{_name} _DEFAULT_FBX_OPTIONS payload exports", False, repr(e))

    # ---- RizomUVBridge.build_send_script --------------------------------------
    rb = RizomUVBridge()
    script = rb.build_send_script(
        "C:/tmp/mesh.fbx",
        load_uvs=True,
        import_groups=False,
        load_uvw_props=True,
        load_textures=False,
    )
    check(
        "build_send_script: ZomLoad with forward-slashed path",
        'ZomLoad({File={Path="C:/tmp/mesh.fbx"' in script,
    )
    check(
        "build_send_script: Lua booleans map the toggles",
        "XYZUVW=true" in script
        and "ImportGroups=false" in script
        and "UVWProps=true" in script,
    )
    check(
        "build_send_script: no texture block when disabled",
        "ZomLoadTexture" not in script,
    )

    # textured object -> a pcall-wrapped ZomLoadTexture per on-disk texture
    img_path = os.path.join(tmp, "TexA_Diffuse.png")
    gen = bpy.data.images.new("_g", 4, 4)
    gen.filepath_raw = img_path
    gen.file_format = "PNG"
    gen.save()
    bpy.data.images.remove(gen)
    mat = btk.create_mat("standard", name="RZ")
    nt = mat.node_tree
    img = bpy.data.images.load(img_path)
    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.image = img
    bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf is not None:
        nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
    btk.assign_mat([cube], mat)
    script_t = rb.build_send_script(
        "C:/tmp/mesh.fbx", objects=[cube], load_textures=True
    )
    check(
        "build_send_script: pcall ZomLoadTexture for existing texture",
        "ZomLoadTexture" in script_t
        and "pcall(function()" in script_t
        and "TexA_Diffuse.png" in script_t.replace("\\", "/"),
    )

    # ---- a hidden app run can be shown, and cancelled -------------------------
    # A hidden RizomUV / Toolbag waiting on a dialog can't be answered (mirror of
    # mayatk, 2026-10-19). The Marmoset panel's Show App Window (SHOW_APP_WINDOW,
    # off by default, on the bake template -- the one with a roundtrip) shows
    # Toolbag for that run; Esc held during a hidden bake (the CancelScope the
    # panel's @Cancelable Send activates; a real run polls it) ends Toolbag: the
    # log says so and OperationCancelled reaches the caller, never an ordinary
    # failure. The RizomUV half is test_rizom_roundtrip.py's.
    import ast
    import logging
    from unittest import mock as _show_mock

    import pythontk as ptk
    from blendertk.mat_utils.marmoset_bridge import parameters as _mm_params
    from blendertk.mat_utils.marmoset_bridge._marmoset_engine import (
        MarmosetEngine as _MmEngine,
        ROUND_TRIP as _MM_RT,
        _TEMPLATE_DIR as _MM_TEMPLATES,
    )

    _mm_show = _mm_params.PARAMS.get("SHOW_APP_WINDOW")
    check(
        "Marmoset Show App Window is an off-by-default toggle whose tooltip says why",
        _mm_show is not None
        and (_mm_show.kind, _mm_show.default) == ("bool", False)
        and "dialog" in _mm_show.tooltip,
        repr(_mm_show),
    )
    with open(os.path.join(_MM_TEMPLATES, "bake.py"), encoding="utf-8") as fh:
        _mm_bake_keys = _mm_params.Parameters.referenced_keys(fh.read())
    check("...its row is on the bake template", "SHOW_APP_WINDOW" in _mm_bake_keys)

    _mm_model = os.path.join(tmp, "show_model.fbx")
    open(_mm_model, "wb").close()
    _mm_run_path = "blendertk.mat_utils.marmoset_bridge._marmoset_engine.AppLauncher.run"

    class _MmWarnings(logging.Handler):
        def __init__(self):
            super().__init__(logging.WARNING)
            self.messages = []

        def emit(self, record):
            self.messages.append(record.getMessage())

    def _mm_roundtrip(params, run, warned):
        """One standalone bake roundtrip through *run*, its warnings into
        *warned*; returns the patched run."""
        engine = _MmEngine(toolbag_path="not-used.exe")
        engine.logger.addHandler(warned)
        try:
            with _show_mock.patch(_mm_run_path, side_effect=run) as patched:
                engine.send(
                    model_path=_mm_model,
                    output_dir=os.path.join(tmp, "mm_show"),
                    template="bake",
                    mode=_MM_RT,
                    params=params,
                )
        finally:
            engine.logger.removeHandler(warned)
        return patched

    def _mm_bakes_nothing(exe, args=None, timeout=None, **kwargs):
        return _show_mock.MagicMock(returncode=0, stdout="", stderr="")

    _mm_hidden = []
    for _params in ({}, {"SHOW_APP_WINDOW": False}, {"SHOW_APP_WINDOW": True}):
        _patched = _mm_roundtrip(_params, _mm_bakes_nothing, _MmWarnings())
        _mm_hidden.append(_patched.call_args.kwargs.get("hidden"))
    check(
        "Show App Window shows Toolbag for the roundtrip, as ROUNDTRIP_HIDDEN = False does",
        _mm_hidden == [True, True, False],
        _mm_hidden,
    )

    def _mm_cancelled(exe, args=None, timeout=None, **kwargs):
        ptk.CancelScope.check()  # the checkpoint a hidden run polls
        raise AssertionError("the run never reached its checkpoint")

    _mm_scope = ptk.CancelScope("Toolbag")
    _mm_scope.cancel("escape")
    _mm_warned, _mm_raised = _MmWarnings(), None
    try:
        with _mm_scope.activate():
            _mm_roundtrip({}, _mm_cancelled, _mm_warned)
    except ptk.OperationCancelled as error:
        _mm_raised = error
    except Exception as error:  # reported by the check below
        _mm_raised = error
    check(
        "Esc during a hidden bake raises OperationCancelled",
        isinstance(_mm_raised, ptk.OperationCancelled),
        repr(_mm_raised),
    )
    check(
        "...and the log says the roundtrip was cancelled",
        any("cancelled" in m for m in _mm_warned.messages),
        _mm_warned.messages,
    )

    def _decorated_cancelable(path, cls_name, method="b000"):
        """Whether *cls_name.method* in *path* carries ``@Cancelable(...)`` -- read
        from source: the slots module needs Qt, which --background lacks."""
        with open(path, encoding="utf-8") as fh:
            tree = ast.parse(fh.read())
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and node.name == cls_name:
                for item in node.body:
                    if isinstance(item, ast.FunctionDef) and item.name == method:
                        return any(
                            isinstance(d, ast.Call)
                            and getattr(d.func, "id", getattr(d.func, "attr", ""))
                            == "Cancelable"
                            for d in item.decorator_list
                        )
        return False

    # (The Marmoset Send is tentacle's shared panel now; its test pins it.)
    for _subpath, _module, _slots_cls in (
    ):
        check(
            f"{_slots_cls}.b000 runs in the dispatcher's CancelScope (@Cancelable)",
            _decorated_cancelable(
                os.path.join(REPO, "blendertk", *_subpath, _module), _slots_cls
            ),
        )

    # A bake ROUNDTRIP consumes its own hand-off artifacts (Toolbag runs
    # blocking, the maps are relocated beside the .blend), so they must stage
    # in a temp dir the run then removes -- not beside the .blend, where they
    # used to silt up the project. A send_to's Toolbag reads them AFTER we
    # return, so those must survive. Added: 2026-08-18
    import pythontk as ptk

    from blendertk.mat_utils.marmoset_bridge._marmoset_bridge import (
        MarmosetBridge as _MarBridge,
        ROUND_TRIP as _RT,
        SEND_TO as _ST,
    )
    from blendertk.mat_utils.marmoset_bridge.marmoset_bake import (
        MarmosetBake as _MarBake,
    )

    def _request(mode):
        return ptk.HandoffRequest(template="bake", mode=mode, params={}, extras={})

    # The maps are the roundtrip's ONE durable output and get a destination of
    # their own beside the .blend -- so the hand-off dir is free to be scratch.
    check(
        "a bake has no texture folder while the .blend is unsaved",
        _MarBake.HOST.texture_dir() == "",
        repr(_MarBake.HOST.texture_dir()),
    )
    _blend = os.path.join(tmp, "asset.blend")
    bpy.ops.wm.save_as_mainfile(filepath=_blend)
    # The file project's texture folder, mayatk's rule (its sourceImages rule,
    # else an existing sourceimages/ or textures/ folder) + "baked".
    from blendertk.node_utils.data_nodes import DataNodes as _DN

    check(
        "a bake's texture folder is <file project texture folder>/baked once saved",
        os.path.normcase(os.path.normpath(_MarBake.HOST.texture_dir()))
        == os.path.normcase(os.path.join(_DN.scene_source_images_dir(), "baked"))
        and _DN.scene_project_root() is not None
        and os.path.normcase(_DN.scene_project_root()) == os.path.normcase(tmp),
        _MarBake.HOST.texture_dir(),
    )
    # A roundtrip's saved Toolbag scene outlives its scratch hand-off: the
    # file project's data/marmoset (mayatk's rule). Added: 2026-10-13
    check(
        "toolbag_scene_dir is <file project>/data/marmoset",
        os.path.normcase(os.path.normpath(_MarBridge.toolbag_scene_dir()))
        == os.path.normcase(os.path.join(tmp, "data", "marmoset")),
        _MarBridge.toolbag_scene_dir(),
    )
    _sd_req = _request(_RT)
    _MarBridge()._produce_scene_dir(_sd_req)
    check(
        "a roundtrip with no Output Dir saves its .tbscene in the project",
        _sd_req.get("scene_dir") == _MarBridge.toolbag_scene_dir(),
        _sd_req.get("scene_dir"),
    )
    _sd_req = _request(_ST)
    _MarBridge()._produce_scene_dir(_sd_req)
    check("...a send_to saves none", not _sd_req.get("scene_dir"))
    # Substance: with no Output Dir the mesh Painter's project is built from
    # goes to the file project's cache/substance (mayatk's rule), never temp,
    # and a render falls back to the project's images folder. Added: 2026-10-13
    from blendertk.mat_utils.substance_bridge._substance_bridge import (
        SubstanceBridge as _SubBridge,
    )

    _sub = _SubBridge()
    check(
        "substance mesh cache is <file project>/cache/substance",
        os.path.normcase(os.path.normpath(_sub._mesh_cache_dir() or ""))
        == os.path.normcase(os.path.join(tmp, "cache", "substance")),
        _sub._mesh_cache_dir(),
    )
    check(
        "a script's own output falls back to <file project>/images",
        os.path.normcase(os.path.normpath(_sub._project_dir("images") or ""))
        == os.path.normcase(os.path.join(tmp, "images")),
        _sub._project_dir("images"),
    )

    _bridge = _MarBridge()
    _bridge.logger.setLevel("CRITICAL")

    check(
        "a roundtrip stages scoped, a send_to detached",
        _bridge._scratch_policy(_request(_RT)) == "scoped"
        and _bridge._scratch_policy(_request(_ST)) == "detached",
    )

    rt_req = _request(_RT)
    rt_dir = _bridge._scratch_dir(rt_req, "handoff")
    check(
        "roundtrip scratch is a real dir under the system temp dir",
        os.path.isdir(rt_dir)
        and os.path.normcase(rt_dir).startswith(
            os.path.normcase(tempfile.gettempdir())
        ),
        rt_dir,
    )
    # Every dir the run opens shares ONE root, so one cleanup takes them all.
    rt_stage = _bridge._scratch_dir(rt_req, "asset_staging")
    check(
        "a run's scratch dirs share one root",
        os.path.dirname(rt_stage) == os.path.dirname(rt_dir),
        f"{rt_dir} | {rt_stage}",
    )
    _bridge._discard_scratch(rt_req, {})
    check(
        "a clean roundtrip takes its whole scratch away",
        not os.path.exists(rt_dir) and not os.path.exists(rt_stage),
        rt_dir,
    )

    # The guard: with the .blend unsaved the maps land IN the scratch, so it
    # must survive -- deleting it would destroy the bake. Routed through the
    # real ``_delivered_paths``, which is what reads the result dict.
    keep_req = _request(_RT)
    keep_dir = _bridge._scratch_dir(keep_req, "handoff")
    _bridge._discard_scratch(
        keep_req,
        {"outputs": [os.path.join(keep_dir, "MAT_Base_Color.tga")], "texture_dir": ""},
    )
    check("scratch holding the run's output is kept", os.path.isdir(keep_dir), keep_dir)
    __import__("shutil").rmtree(os.path.dirname(keep_dir), ignore_errors=True)

    # send_to hands its files to a DETACHED Toolbag: nothing may delete them.
    st_req = _request(_ST)
    st_dir = _bridge._scratch_dir(st_req, "handoff")
    _bridge._discard_scratch(st_req, {})
    check("send_to hand-off artifacts outlive the call", os.path.isdir(st_dir), st_dir)

    # ---- exe discovery: graceful, never raises ------------------------------
    resolved = RizomUVBridge().rizom_path
    check(
        "rizom_path returns None or a str (no raise)",
        resolved is None or isinstance(resolved, str),
        f"{resolved}",
    )

    # ---- the scene clock, as a hand-off states it -----------------------------
    import ast as _ast

    import bpy as _bpy

    from blendertk.env_utils._env_utils import EnvUtils as _EnvUtils

    _scene = _bpy.context.scene
    _scene.render.fps, _scene.render.fps_base = 30, 1.0
    _scene.frame_start, _scene.frame_end = 1, 90
    _scene.use_preview_range = True  # Blender's inner range == Maya's playback range
    _scene.frame_preview_start, _scene.frame_preview_end = 10, 40
    _scene.frame_current = 12
    _want_clock = _EnvUtils.scene_settings()
    check(
        "scene clock reader itself reads the preview range as the playback range",
        _want_clock["fps"] == 30.0
        and (_want_clock["frame_start"], _want_clock["frame_end"]) == (10, 40)
        and (_want_clock["anim_start"], _want_clock["anim_end"]) == (1, 90),
        str(_want_clock),
    )
    _mtk_templates = os.path.join(
        MONO, "mayatk", "mayatk", "env_utils", "blender_bridge", "templates"
    )

    # Non-default values, so that no reading can pass by coincidence; put it back, so a check appended after this one cannot silently inherit
    # 30 fps and an enabled preview range. The file's `reset()` clears objects and
    # materials, never the scene clock.
    _scene.use_preview_range = False
    _scene.render.fps = 24

    # ---- mayatk's send templates, run here: what stays of the payload ---------
    # The interactive import is its payload's last reader, so it removes it; the
    # save's goes when the sender's run ends, so the .blend names nothing of it
    # (2026-12-06). Every function is compiled, not the module run: the save
    # template's last lines are the child's exit.
    import pythontk as _ptk

    def _send_template(name, **rendered):
        path = os.path.join(_mtk_templates, name)
        with open(path, encoding="utf-8") as fh, open(
            os.path.join(_mtk_templates, "_landing.py"), encoding="utf-8"
        ) as landing:  # the text both scripts name (BlenderBridge.render_context)
            module = _ast.parse(fh.read().replace("__LANDING__", landing.read()))
        body = [n for n in module.body if isinstance(n, (_ast.Import, _ast.ImportFrom, _ast.FunctionDef))]
        ns = dict(
            OPTIONS={"include_animation": True},
            CLEAR_SCENE=True,
            FRAME_VIEW=False,
            **rendered,
        )
        exec(compile(_ast.Module(body=body, type_ignores=[]), path, "exec"), ns)
        return ns

    if os.path.isfile(os.path.join(_mtk_templates, "import.py")):
        with _ptk.TempArtifacts("btk_send_templates", policy="scoped") as _store:
            _bpy.ops.wm.read_factory_settings(use_empty=True)
            _maps = os.path.join(_store.dir_path(), "maps")
            os.makedirs(_maps)
            _png = os.path.join(_maps, "wall.png")
            _img = _bpy.data.images.new("wall_src", 4, 4)
            _img.filepath_raw, _img.file_format = _png, "PNG"
            _img.save()
            _img = _bpy.data.images.load(_png)
            _mat = _bpy.data.materials.new("wall_MAT")
            _tree = btk.MatUtils.get_node_tree(_mat, create=True)
            _tex = _tree.nodes.new("ShaderNodeTexImage")
            _tex.image = _img
            _tree.links.new(
                _tex.outputs["Color"],
                next(n for n in _tree.nodes if n.type == "BSDF_PRINCIPLED").inputs["Base Color"],
            )
            _bpy.ops.mesh.primitive_cube_add()
            _bpy.context.active_object.name = "crate"
            _bpy.context.active_object.data.materials.append(_mat)
            _sent = os.path.join(_store.dir_path(), "sent.ma")
            _writer = btk.MayaBridge(maya_path="C:/fake/maya.exe")
            _writer._produce(
                [_bpy.context.active_object],
                _ptk.HandoffRequest(
                    template="import", mode="send_to", params=_writer.merge_params(None), extras={"payload_path": _sent}
                ),
            )
            _again = shutil.copy2(_sent, os.path.join(_store.dir_path(), "again.ma"))
            _script = os.path.splitext(_sent)[0] + ".py"
            open(_script, "w").close()
            _bpy.ops.wm.read_factory_settings(use_empty=True)
            for _name, _hidden in (("old", False), ("old_hidden", True)):
                _old = _bpy.data.objects.new(_name, None)
                _bpy.context.scene.collection.objects.link(_old)
                _old.hide_viewport = _hidden
            _send_template("import.py", PAYLOAD=_sent)["main"]()
            check(
                "mayatk/import.py: Clear Scene takes a hidden object too",
                [o.name for o in _bpy.data.objects] == ["crate"],
                f"{[o.name for o in _bpy.data.objects]}",
            )
            _read = [i.filepath for i in _bpy.data.images if i.source == "FILE"]
            check(
                "mayatk/import.py removes its payload and its script once the scene has it",
                "crate" in _bpy.data.objects
                and not os.path.exists(_sent)
                and not os.path.exists(_script),
                f"{sorted(os.listdir(os.path.dirname(_sent)))}",
            )
            check(
                "mayatk/import.py: a texture is the sending scene's own file, spelled plainly",
                _read == [_png] and _bpy.data.images["wall.png"].packed_file is None,
                f"{_read} != {[_png]}",
            )

            # A save that fails leaves nothing where the .blend was to be.
            _sent = _again
            _lost = os.path.join(_store.dir_path(), "lost.blend")
            _ns = _send_template(
                "_save_scene.py",
                PAYLOAD=_sent,
                OUT_FILE=os.path.join(_sent, "lost.blend"),  # under a file: no such folder
                OUT_PART=os.path.join(_sent, "lost.part.blend"),
            )
            try:
                _ns["main"]()
                _failed = False
            except Exception:
                _failed = True
            check(
                "mayatk/_save_scene.py: a failed save leaves no .blend",
                _failed and [n for n in os.listdir(os.path.dirname(_lost)) if n.startswith("lost")] == [],
                f"{_failed} {sorted(os.listdir(os.path.dirname(_lost)))}",
            )

            # A save that dies before its rename leaves no .blend: it saved straight to
            # __OUT_FILE__, so an app that died part way through left a non-empty file
            # the run counted as finished, which replaced the user's (2026-12-09).
            _out = os.path.join(_store.dir_path(), "room.blend")
            _part = os.path.join(_store.dir_path(), "room.part.blend")
            _replace = os.replace

            def _died(src, dst, *args, **kwargs):
                if os.path.normcase(os.path.abspath(src)) == os.path.normcase(_part):
                    raise SystemExit(3)
                return _replace(src, dst, *args, **kwargs)

            _ns = _send_template("_save_scene.py", PAYLOAD=_sent, OUT_FILE=_out, OUT_PART=_part)
            os.replace = _died
            try:
                _ns["main"]()
                _died_mid_save = False
            except SystemExit:
                _died_mid_save = True
            finally:
                os.replace = _replace
            check(
                "mayatk/_save_scene.py: a save that dies before its rename leaves no .blend",
                _died_mid_save and not os.path.exists(_out) and os.path.isfile(_part),
                f"{_died_mid_save} {sorted(os.listdir(os.path.dirname(_out)))}",
            )
            os.remove(_part)
            _ns["main"]()
            _bpy.ops.wm.open_mainfile(filepath=_out)
            check(
                "mayatk/_save_scene.py: the saved file holds the payload's objects",
                "crate" in _bpy.data.objects and not os.path.exists(_part),
                f"{[o.name for o in _bpy.data.objects]}",
            )
            _bpy.ops.wm.read_factory_settings(use_empty=True)

    # ---- the conversions: a death before the rename leaves no artifact --------
    # Each wrote its artifact in place: an app that died part way through its
    # export or save left a non-empty file the run counted as finished (the exit
    # code is advisory), which the pull imported or cached. Each writes its part
    # (ScriptRunner.part_path, __OUT_PART__) and renames it last (2026-12-09):
    # blendertk's own bake and its re-save of a bake into the project, run here (the
    # conversions are write_transfer: test_maya_bridge).
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport as _MSI

    def _run_dying(main, part):
        """Run *main* with the rename of *part* dying (the app's death at the
        write's last step; every other rename runs); whether it died there."""
        real = os.replace

        def _replace_or_die(src, dst, *args, **kwargs):
            if os.path.normcase(os.path.abspath(src)) == os.path.normcase(os.path.abspath(part)):
                raise SystemExit(3)
            return real(src, dst, *args, **kwargs)

        os.replace = _replace_or_die
        try:
            main()
        except SystemExit:
            return True
        finally:
            os.replace = real
        return False

    with _ptk.TempArtifacts("btk_conversion_dies", policy="scoped") as _store:
        _folder = _store.dir_path()
        _bpy.ops.wm.read_factory_settings(use_empty=True)
        _bpy.ops.mesh.primitive_cube_add()
        _bpy.context.active_object.name = "crate"
        _blend = os.path.join(_folder, "room.blend")
        _bpy.ops.wm.save_as_mainfile(filepath=_blend, copy=True)
        _payload = os.path.join(_folder, "room.fbx")
        _bpy.ops.export_scene.fbx(filepath=_payload)
        # blendertk's bake, rendered by its own renderer.
        _out = os.path.join(_folder, "bake.blend")
        _part = _ptk.ScriptRunner.part_path(_out)
        _source = _MSI().render_bake_script(_payload, _out)
        _module = _ast.parse(_source)
        _ns = {}
        exec(
            compile(
                _ast.Module(
                    body=[n for n in _module.body if not isinstance(n, (_ast.Try, _ast.Expr))],
                    type_ignores=[],
                ),
                "_bake_scene.py",
                "exec",
            ),
            _ns,
        )
        _died = _run_dying(_ns["main"], _part)
        check(
            "_bake_scene.py: a bake that dies before its rename leaves no .blend",
            _died and not os.path.exists(_out) and os.path.isfile(_part),
            f"{_died} {sorted(os.listdir(_folder))}",
        )
        if os.name == "nt":  # a reader blocks no rename elsewhere
            shutil.copy2(_part, _out)
            with open(_out, "rb") as _reader, mock.patch(
                "time.sleep", side_effect=lambda _: _reader.close()
            ):
                _ns["main"]()
                _met = _reader.closed
            check(
                "_bake_scene.py: a bake over a .blend another program reads waits for it",
                _met and not os.path.exists(_part),
                f"{_met} {sorted(os.listdir(_folder))}",
            )

        # Its re-save of a bake from temp into the project's slot, the same way.
        _slot = os.path.join(_folder, "slot.blend")
        _part = _ptk.ScriptRunner.part_path(_slot)
        _rehomed = {}

        class _Bakes:
            def rehome(self, baked_path, project, produce):
                produce(baked_path, _slot, {"source": "C:/elsewhere/room.ma"})
                return _slot

        def _run_here(app, script_text, *, artifact, launch_args=None, **_kwargs):
            """The runner, in this Blender: the bake opened, the script run, the
            run judged by its artifact."""
            _bpy.ops.wm.open_mainfile(filepath=launch_args("script.py")[2])
            _rehomed["died"] = _run_dying(lambda: exec(script_text, {}), _part)
            if not os.path.isfile(artifact):
                raise RuntimeError(f"no artifact {artifact}")

        _saved = (
            _ptk.ForeignSceneImport.__dict__["bake_source"],
            _ptk.ForeignSceneImport.__dict__["_bakes"],
            _ptk.ScriptRunner.__dict__["run_script_to_artifact"],
        )
        _MSI.bake_source = classmethod(lambda cls, path: "C:/elsewhere/room.ma")
        _MSI._bakes = classmethod(lambda cls: _Bakes())
        _ptk.ScriptRunner.run_script_to_artifact = staticmethod(_run_here)
        try:
            _MSI().rehome_bake(_blend, project=_folder)
            _refused = False
        except RuntimeError:
            _refused = True
        finally:
            _MSI.bake_source, _MSI._bakes, _ptk.ScriptRunner.run_script_to_artifact = _saved
        check(
            "rehome_bake: a re-save that dies before its rename leaves no bake",
            _refused and _rehomed.get("died") and not os.path.exists(_slot) and os.path.isfile(_part),
            f"{_refused} {_rehomed} {sorted(os.listdir(_folder))}",
        )
        _bpy.ops.wm.read_factory_settings(use_empty=True)
    _scene = _bpy.context.scene

    # ---- the Substance bake source ships its HIDDEN members too ----------------
    # Blender's FBX export is selection-based and drops whatever it cannot select,
    # so a high-poly mesh hidden by its own flags or by its collection left the
    # bake source without it. The set's collection used to reveal the
    # collection-hidden ones as a side effect -- in the viewport and the render
    # too -- until it became render-neutral (``bake_sets.BakeSet``); the export
    # reveals its members for the write alone and puts every flag back.
    import pythontk as _hp_ptk
    from blendertk.mat_utils.bake_sets import BakeSourceSet
    from blendertk.mat_utils.substance_bridge._substance_bridge import (
        SubstanceBridge,
    )

    def _fbx_models(path):
        """The Model names an FBX on disk carries (empty when there is no file)."""
        found = set()
        if path and os.path.isfile(path):
            for _rec in _hp_ptk.FbxFile.load(path, raw_payloads=False).iter_objects():
                _props = _rec["props"]
                if _rec["name"] == "Model" and _props and isinstance(_props[0], int):
                    found.add(_hp_ptk.FbxFile.display_name(_props[1]))
        return found

    reset()
    hp_home = bpy.data.collections.new("hp_hidden_home")
    bpy.context.scene.collection.children.link(hp_home)
    hp_objs = []
    for i, name in enumerate(("hp_shown", "hp_flagged", "hp_in_hidden")):
        bpy.ops.mesh.primitive_cube_add(location=(i * 3, 0, 0))
        hp_objs.append(bpy.context.active_object)
        hp_objs[-1].name = name
    hp_shown, hp_flagged, hp_in_hidden = hp_objs
    hp_flagged.hide_viewport = True
    hp_flagged.hide_set(True)
    for c in list(hp_in_hidden.users_collection):
        c.objects.unlink(hp_in_hidden)
    hp_home.objects.link(hp_in_hidden)
    hp_home.hide_viewport = True
    hp_home.hide_render = True
    BakeSourceSet.define(hp_objs)
    hp_written = SubstanceBridge()._export_bake_source(
        os.path.join(tmp, "hp_asset.fbx"),
        dict(_SUB_FBX),
        {"BAKE_SOURCE_SET"},
        _hp_ptk.HandoffRequest(),
    )
    hp_models = _fbx_models(hp_written)
    check(
        "the Substance bake source ships its hidden members too",
        {"hp_shown", "hp_flagged", "hp_in_hidden"} <= hp_models,
        f"{hp_written} -> {sorted(hp_models)}",
    )
    # One companion name across both bridges and both DCCs (mayatk's
    # ``BakeSourceSet.companion_path``); Blender's Substance send used to write
    # ``<stem>_high.fbx`` while every other one wrote ``<stem>_source.fbx``.
    check(
        "the Substance bake source lands at <stem>_source.fbx",
        os.path.normcase(str(hp_written))
        == os.path.normcase(os.path.join(tmp, "hp_asset_source.fbx")),
        str(hp_written),
    )
    check(
        "...and the export leaves every hide flag as it found it",
        hp_flagged.hide_viewport
        and hp_flagged.hide_get()
        and hp_home.hide_viewport
        and hp_home.hide_render
        and not hp_in_hidden.visible_get()
        and hp_in_hidden.name not in bpy.context.scene.collection.objects,
    )
    BakeSourceSet.clear()

    # A member that GROUPS the source ships what is under it. Blender's FBX
    # writes exactly the objects it is handed, never a subtree, so the bare
    # member list sent an Empty to Painter and none of its meshes (Maya's
    # exporter writes the subtree, which is what mayatk's twin relies on).
    reset()
    hp_grp = bpy.data.objects.new("hp_grp", None)
    bpy.context.scene.collection.objects.link(hp_grp)
    bpy.ops.mesh.primitive_cube_add()
    hp_grp_child = bpy.context.active_object
    hp_grp_child.name = "hp_grp_child"
    hp_grp_child.parent = hp_grp
    BakeSourceSet.define([hp_grp])
    hp_grp_models = _fbx_models(
        SubstanceBridge()._export_bake_source(
            os.path.join(tmp, "hp_grp.fbx"),
            dict(_SUB_FBX),
            {"BAKE_SOURCE_SET"},
            _hp_ptk.HandoffRequest(),
        )
    )
    check(
        "a grouping member ships the meshes under it to Painter",
        "hp_grp_child" in hp_grp_models,
        str(sorted(hp_grp_models)),
    )
    BakeSourceSet.clear()

    # ---- BakeSourceSet: one bake-source set, legacy files adopted -----------
    # Mirror of mayatk's ``bake_sets.BakeSourceSet`` (canonical
    # ``bakeBridge_source``). A .blend saved while the set was the Substance
    # bridge's ``HighPolySet`` carries a collection stamped
    # ``btk_substance_high_poly``: it must read transparently, migrate on the
    # next define, and go on a clear -- a file never keeps two competing sets.
    # Added: 2026-09-27
    try:
        reset()
        bpy.ops.mesh.primitive_cube_add()
        bs_a = bpy.context.active_object
        bs_a.name = "bs_a"
        bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0))
        bs_b = bpy.context.active_object
        bs_b.name = "bs_b"

        def _legacy_set(members):
            col = bpy.data.collections.new("substanceBridge_highPoly")
            col["btk_substance_high_poly"] = True
            bpy.context.scene.collection.children.link(col)
            for obj in members:
                col.objects.link(obj)
            return col

        def _stamped():
            return [
                c
                for c in bpy.data.collections
                if "btk_substance_high_poly" in c or BakeSourceSet.STAMP in c
            ]

        _legacy_set([bs_a])
        check(
            "a legacy HighPolySet collection reads as the bake source",
            BakeSourceSet.exists()
            and [o.name for o in BakeSourceSet.members()] == ["bs_a"],
            str([o.name for o in BakeSourceSet.members()]),
        )
        BakeSourceSet.define([bs_b])
        _cols = _stamped()
        check(
            "define migrates the legacy collection to the canonical set",
            len(_cols) == 1
            and _cols[0].name == BakeSourceSet.SET_NAME == "bakeBridge_source"
            and BakeSourceSet.STAMP in _cols[0]
            and "btk_substance_high_poly" not in _cols[0]
            and [o.name for o in BakeSourceSet.members()] == ["bs_b"],
            str([(c.name, list(c.keys())) for c in _cols]),
        )
        check(
            "member_names reads the members' names (the Bake Source row's tooltip)",
            BakeSourceSet.member_names() == ["bs_b"],
            str(BakeSourceSet.member_names()),
        )
        from blendertk.core_utils._core_utils import CoreUtils as _CoreUtils

        _CoreUtils.select([bs_a], mode="replace")
        _picked = BakeSourceSet.select()
        check(
            "select makes the set's members the selection",
            [o.name for o in _picked] == ["bs_b"]
            and bs_b.select_get()
            and not bs_a.select_get(),
            str([o.name for o in _picked]),
        )
        _legacy_set([bs_a])  # a stray legacy beside the canonical one
        BakeSourceSet.clear()
        check(
            "clear removes the canonical AND a stray legacy set; members stay",
            not BakeSourceSet.exists()
            and not _stamped()
            and bs_a.name in bpy.context.scene.objects
            and bs_b.name in bpy.context.scene.objects,
            str([c.name for c in _stamped()]),
        )
    except Exception as e:  # noqa: BLE001
        check("BakeSourceSet storage + legacy adoption", False, repr(e))
        lines.append(traceback.format_exc())

    # ---- the Marmoset bake send ships the Bake Source set --------------------
    # Set From Selection stored the set and told the artist the next send would
    # ship it, while ``_produce`` exported the scope alone and paired by name
    # suffix only: the set did nothing (measured: a set + a selected target
    # wrote scene.fbx with the target, no companion, SOURCE_MODEL_FILE = "").
    # Mirror of mayatk's test_split_bake_objects_routes_high_set_members /
    # test_bake_produce_exports_high_companion. Added: 2026-09-27
    try:
        from unittest import mock as _mm_mock

        from blendertk.mat_utils.marmoset_bridge._marmoset_bridge import (
            MarmosetBridge as _MmBridge,
            SEND_TO as _MM_SEND_TO,
        )

        reset()
        bpy.ops.mesh.primitive_cube_add(size=2.0)
        mm_tgt = bpy.context.active_object
        mm_tgt.name = "mm_tgt"
        # A plain member the artist has hidden -- the usual state of a bake
        # source while the target is being worked on.
        bpy.ops.mesh.primitive_cube_add(size=2.4)
        mm_src = bpy.context.active_object
        mm_src.name = "mm_src"
        # A member that only GROUPS source geometry.
        mm_grp = bpy.data.objects.new("mm_src_grp", None)
        bpy.context.scene.collection.objects.link(mm_grp)
        bpy.ops.mesh.primitive_uv_sphere_add(radius=1.3)
        mm_child = bpy.context.active_object
        mm_child.name = "mm_src_child"
        mm_child.parent = mm_grp
        # The source's textured material: the surface-transfer bake samples it,
        # so it has to reach the manifest.
        _mm_img = os.path.join(tmp, "MmSrc_BaseColor.png")
        _gen = bpy.data.images.new("_mm", 4, 4)
        _gen.filepath_raw = _mm_img
        _gen.file_format = "PNG"
        _gen.save()
        bpy.data.images.remove(_gen)
        mm_mat = btk.create_mat("standard", name="MM_SRC_MAT")
        _nt = mm_mat.node_tree
        _tex = _nt.nodes.new("ShaderNodeTexImage")
        _tex.image = bpy.data.images.load(_mm_img)
        _bsdf = next(n for n in _nt.nodes if n.type == "BSDF_PRINCIPLED")
        _nt.links.new(_tex.outputs["Color"], _bsdf.inputs["Base Color"])
        btk.assign_mat([mm_src], mm_mat)
        mm_src.hide_viewport = True
        mm_src.hide_set(True)
        BakeSourceSet.define([mm_src, mm_grp])

        mm_out = os.path.join(tmp, "mm_out")

        class _MmErrors(__import__("logging").Handler):
            """Collects the bridge's ERROR records (its logger is the panel's log)."""

            def __init__(self):
                super().__init__(level=40)
                self.messages = []

            def emit(self, record):
                self.messages.append(record.getMessage())

        def _mm_send(objects, template="bake"):
            """One send_to, launch stubbed; returns ({file: path}, [error messages]).

            The launch stub answers ``None``, so every send ends on the engine's
            "Could not launch" error -- AFTER ``_produce`` has written what it
            writes, which is all these checks read.
            """
            __import__("shutil").rmtree(mm_out, ignore_errors=True)
            errors = _MmErrors()
            with _mm_mock.patch(
                "blendertk.mat_utils.marmoset_bridge._marmoset_engine"
                ".AppLauncher.launch",
                return_value=None,
            ):
                bridge = _MmBridge(toolbag_path="not-used.exe")
                bridge.logger.setLevel("ERROR")
                bridge.logger.addHandler(errors)
                try:
                    bridge.send(
                        objects=objects,
                        output_dir=mm_out,
                        output_name="scene",
                        template=template,
                        mode=_MM_SEND_TO,
                    )
                finally:
                    bridge.logger.removeHandler(errors)
            files = (
                {f: os.path.join(mm_out, f) for f in os.listdir(mm_out)}
                if os.path.isdir(mm_out)
                else {}
            )
            return files, errors.messages

        bpy.ops.object.select_all(action="DESELECT")
        mm_tgt.select_set(True)
        _files, _errs = _mm_send([mm_tgt])
        _primary = _fbx_models(_files.get("scene.fbx"))
        _companion = _fbx_models(_files.get("scene_source.fbx"))
        check(
            "a bake send ships the Bake Source set as <base>_source.fbx",
            {"mm_src", "mm_src_child"} <= _companion and "mm_tgt" not in _companion,
            f"{sorted(_files)} -> {sorted(_companion)}",
        )
        check(
            "...and the scoped target alone as <base>.fbx",
            "mm_tgt" in _primary and not {"mm_src", "mm_src_child"} & _primary,
            str(sorted(_primary)),
        )
        _script = _files.get("scene_bake_send_to.py")
        _script_txt = (
            open(_script, encoding="utf-8").read() if _script else ""
        ).replace("\\", "/")
        check(
            "the rendered bake script imports the companion into the High side",
            'SOURCE_MODEL_FILE = r"' in _script_txt
            and "scene_source.fbx" in _script_txt,
            next(
                (ln for ln in _script_txt.splitlines() if "SOURCE_MODEL_FILE =" in ln),
                "",
            ),
        )
        check(
            "the two-file flow writes no name-suffix pairs sidecar",
            "scene.bake_pairs.json" not in _files,
            str(sorted(_files)),
        )
        import json as _mm_json

        _manifest = {}
        if "scene.materials.json" in _files:
            with open(_files["scene.materials.json"], encoding="utf-8") as fh:
                _manifest = _mm_json.load(fh)
        check(
            "the manifest carries the source's material (the transfer samples it)",
            "MM_SRC_MAT" in (_manifest.get("materials") or {}),
            str(sorted(_manifest.get("materials") or {})),
        )
        # The auto cage is measured source -> target, keyed by source mesh.
        check(
            "the auto cage is measured from the set's meshes to the target",
            "mm_src_child"
            in _script_txt.split("CAGE_STANDOFFS =", 1)[-1].split("\n", 1)[0],
            next(
                (ln for ln in _script_txt.splitlines() if "CAGE_STANDOFFS =" in ln),
                "",
            ),
        )
        check(
            "the companion export leaves hide flags and selection as it found them",
            mm_src.hide_viewport
            and mm_src.hide_get()
            and [o.name for o in btk.selected_objects()] == ["mm_tgt"],
            str([o.name for o in btk.selected_objects()]),
        )

        # "Entire Scene" hands the set's members in with the target.
        _files, _errs = _mm_send([mm_tgt, mm_src, mm_grp, mm_child])
        _primary = _fbx_models(_files.get("scene.fbx"))
        check(
            "a scope holding the source too never ships it on the target side",
            "mm_tgt" in _primary
            and not {"mm_src", "mm_src_child", "mm_src_grp"} & _primary
            and {"mm_src", "mm_src_child"}
            <= _fbx_models(_files.get("scene_source.fbx")),
            str(sorted(_primary)),
        )

        _files, _errs = _mm_send([mm_src])
        check(
            "a scope of set members only is refused (there is no bake target)",
            "scene.fbx" not in _files and any("no bake target" in m for m in _errs),
            f"{sorted(_files)} {_errs}",
        )
        # A member under an unrelated group Empty: the scope closure adds that
        # Empty as an ancestor and it stays on the target side, but an Empty is
        # no bake target -- the send shipped it alone as scene.fbx. mayatk drops
        # a member's ancestors, so its scope was refused. Added: 2026-09-27
        mm_holder = bpy.data.objects.new("mm_holder", None)
        bpy.context.scene.collection.objects.link(mm_holder)
        mm_src.parent = mm_holder
        try:
            _files, _errs = _mm_send([mm_src])
        finally:
            mm_src.parent = None
            bpy.data.objects.remove(mm_holder, do_unlink=True)
        check(
            "...and so is a member under a group Empty (an Empty is no bake target)",
            "scene.fbx" not in _files and any("no bake target" in m for m in _errs),
            f"{sorted(_files)} {_errs}",
        )

        # Only the bake splits: lookdev ships its scope as it always has.
        _files, _errs = _mm_send([mm_tgt], template="lookdev")
        check(
            "a non-bake send ignores the Bake Source set",
            "scene_source.fbx" not in _files and "scene.fbx" in _files,
            str(sorted(_files)),
        )
        BakeSourceSet.clear()
    except Exception as e:  # noqa: BLE001
        check("Marmoset bake send ships the Bake Source set", False, repr(e))
        lines.append(traceback.format_exc())

    # ---- a scoped GROUP ships the subtree it names ----------------------------
    # Blender's FBX writes exactly the objects it is handed, never their
    # children, so a send of a selected Empty shipped the Empty alone (measured:
    # Marmoset bake + lookdev, Substance import and the RizomUV send each wrote
    # only `grp` for a group of two meshes). Maya's export-selection writes the
    # subtree; the texture bridges now close the scope over the hierarchy the
    # way the export-mixin bridges already did. Added: 2026-09-27
    try:
        import json as _gs_json

        from blendertk.mat_utils.marmoset_bridge._marmoset_bridge import (
            MarmosetBridge as _GsMarmoset,
        )

        reset()
        gs_grp = bpy.data.objects.new("gs_grp", None)
        bpy.context.scene.collection.objects.link(gs_grp)
        gs_sub = bpy.data.objects.new("gs_sub", None)
        bpy.context.scene.collection.objects.link(gs_sub)
        gs_sub.parent = gs_grp
        for _name, _parent, _x in (("gs_a", gs_grp, 0), ("gs_b", gs_sub, 3)):
            bpy.ops.mesh.primitive_cube_add(location=(_x, 0, 0))
            _obj = bpy.context.active_object
            _obj.name = _name
            _obj.parent = _parent
        # A textured material on the NESTED mesh: the manifest must reach it too.
        _gs_img = os.path.join(tmp, "GsMat_BaseColor.png")
        _gen = bpy.data.images.new("_gs", 4, 4)
        _gen.filepath_raw = _gs_img
        _gen.file_format = "PNG"
        _gen.save()
        bpy.data.images.remove(_gen)
        gs_mat = btk.create_mat("standard", name="GS_MAT")
        _nt = gs_mat.node_tree
        _tex = _nt.nodes.new("ShaderNodeTexImage")
        _tex.image = bpy.data.images.load(_gs_img)
        _bsdf = next(n for n in _nt.nodes if n.type == "BSDF_PRINCIPLED")
        _nt.links.new(_tex.outputs["Color"], _bsdf.inputs["Base Color"])
        btk.assign_mat([bpy.data.objects["gs_b"]], gs_mat)
        _gs_tree = {"gs_grp", "gs_sub", "gs_a", "gs_b"}

        def _gs_read(folder):
            manifest = {}
            path = os.path.join(folder, "scene.materials.json")
            if os.path.isfile(path):
                with open(path, encoding="utf-8") as fh:
                    manifest = _gs_json.load(fh)
            return (
                _fbx_models(os.path.join(folder, "scene.fbx")),
                sorted(manifest.get("materials") or {}),
            )

        for _template in ("bake", "lookdev"):
            _dir = os.path.join(tmp, f"gs_mar_{_template}")
            _bridge = _GsMarmoset(toolbag_path="not-used.exe")
            _bridge.logger.setLevel("CRITICAL")
            _req = _hp_ptk.HandoffRequest(
                template=_template,
                mode="send_to",
                params=_bridge.merge_params({}),
                extras={"output_dir": _dir, "output_name": "scene"},
            )
            _bridge._tool(_req).produce([gs_grp], _req)
            _models, _mats = _gs_read(_dir)
            check(
                f"a Marmoset {_template} send of a group ships its subtree",
                _gs_tree <= _models and "GS_MAT" in _mats,
                f"{sorted(_models)} mats={_mats}",
            )

        _sub_bridge = SubstanceBridge()
        _sub_bridge.logger.setLevel("CRITICAL")
        _dir = os.path.join(tmp, "gs_sub")
        _req = _hp_ptk.HandoffRequest(
            template="new_project",
            mode="send_to",
            params={},
            extras={"output_dir": _dir, "output_name": "scene", "target": "new"},
        )
        if _sub_bridge._preflight([gs_grp], _req):
            _sub_bridge._produce([gs_grp], _req)
        _models, _mats = _gs_read(_dir)
        check(
            "a Substance send of a group ships its subtree",
            _gs_tree <= _models and "GS_MAT" in _mats,
            f"{sorted(_models)} mats={_mats}",
        )

        # The panel's Update answer rides ``send(adopt_recorded_mesh=True)``: a
        # keyword ``send`` does not name falls into its catch-all and is dropped
        # with a warning, and the send is refused again (found in review).
        from unittest import mock as _adopt_mock

        with _adopt_mock.patch.object(_sub_bridge, "_run") as _adopt_run, _adopt_mock.patch.object(
            _sub_bridge.logger, "warning"
        ) as _adopt_warned:
            _sub_bridge.send(objects=[gs_grp], template="update_mesh", adopt_recorded_mesh=True)
            _adopted = _adopt_run.call_args.args[1].get("adopt_recorded_mesh")
            _sub_bridge.send(objects=[gs_grp], template="update_mesh")
            _unasked = _adopt_run.call_args.args[1].get("adopt_recorded_mesh")
        check(
            "a confirmed update of another scene's mesh reaches the send",
            _adopted is True and not _unasked and not _adopt_warned.called,
            f"adopted={_adopted} unasked={_unasked} warned={_adopt_warned.called}",
        )

        # Visible Only ships no hidden child, and the pairs sidecar must agree
        # with the file: it classified the group's HIDDEN `_source` child (which
        # never shipped) while the export left it out.
        _hid = bpy.data.objects["gs_b"]
        _hid.name = "gs_hidden_source"
        _hid.hide_set(True)
        _dir = os.path.join(tmp, "gs_visible")
        _bridge = _GsMarmoset(toolbag_path="not-used.exe")
        _bridge.logger.setLevel("CRITICAL")
        _req = _hp_ptk.HandoffRequest(
            template="bake",
            mode="send_to",
            params=_bridge.merge_params({"SCOPE": "visible"}),
            extras={"output_dir": _dir, "output_name": "scene"},
        )
        _bridge._tool(_req).produce([gs_grp, gs_sub, bpy.data.objects["gs_a"]], _req)
        _pairs = {}
        _pairs_path = os.path.join(_dir, "scene.bake_pairs.json")
        if os.path.isfile(_pairs_path):
            with open(_pairs_path, encoding="utf-8") as fh:
                _pairs = _gs_json.load(fh)
        check(
            "Visible Only: the pairs sidecar classifies only what shipped",
            "gs_hidden_source" not in _fbx_models(os.path.join(_dir, "scene.fbx"))
            and "gs_hidden_source" not in _pairs,
            str(_pairs),
        )
    except Exception as e:  # noqa: BLE001
        check("a scoped group ships its subtree", False, repr(e))
        lines.append(traceback.format_exc())

    # ---- the last sent Painter mesh follows its scene ---------------------------
    # Measured 2026-12-15: a file sent before its first save, then renamed or
    # moved, had its own Update Mesh refused as another scene's.
    try:
        # The record's Blender half, through what Blender itself does to a file
        # (mayatk's test covers the shared engine, never this binding): the mesh
        # and the .blend that sent it, kept with the scene.
        from blendertk.mat_utils.substance_bridge._substance_bridge import SubstanceBridge as _Sub

        _sub_bridge = _Sub()
        _sub_bridge.logger.setLevel("CRITICAL")
        _sent_root = os.path.join(tmp, "sent_mesh")
        _hp_ptk.Workspace.create(_sent_root, create_dirs=False)

        def _sent_file(*parts):
            return os.path.join(_sent_root, *parts).replace("\\", "/")

        def _same(a, b):
            return os.path.normcase(os.path.realpath(a or "")) == os.path.normcase(os.path.realpath(b))

        def _owns(mesh):
            return _sub_bridge.recorded_mesh_conflict() is None and _same(_Sub._recorded_export_path(), mesh)

        def _said():
            return f"{_Sub._recorded_export_path()!r} conflict={_sub_bridge.recorded_mesh_conflict()!r}"

        _mesh = _sent_file("cache", "substance", "a.fbx")
        bpy.ops.wm.read_factory_settings(use_empty=True)
        _Sub._record_export_path(_mesh.replace("/", "\\"))
        check("a mesh sent from an unsaved file is its own", _owns(_mesh), _said())
        bpy.ops.wm.save_as_mainfile(filepath=_sent_file("a.blend"))
        check("and still its own once the file is saved", _owns(_mesh), _said())
        bpy.ops.wm.save_as_mainfile(filepath=_sent_file("b.blend"))
        check(
            "a Save As copy is told whose mesh it names",
            _same(_sub_bridge.recorded_mesh_conflict(), _sent_file("a.blend")),
            _said(),
        )
        os.rename(_sent_file("a.blend"), _sent_file("renamed.blend"))
        bpy.ops.wm.open_mainfile(filepath=_sent_file("renamed.blend"))
        check("a renamed file owns the mesh it sent", _owns(_mesh), _said())

        # The archived file's Painter project may still read the mesh: an Update
        # Mesh asks until one is confirmed (SceneStoreBase.written_here).
        bpy.ops.wm.save_as_mainfile(filepath=_sent_file("next.blend"))
        os.rename(_sent_file("renamed.blend"), _sent_file("archived.blend"))
        for _when in ("archived after a Save As", "archived, and this one saved again"):
            check(
                f"the mesh of a file {_when} is still that file's",
                _same(_sub_bridge.recorded_mesh_conflict(), _sent_file("renamed.blend")),
                _said(),
            )
            bpy.ops.wm.save_as_mainfile(filepath=_sent_file("next.blend"))
        _Sub._record_export_path(_mesh)  # what a confirmed Update Mesh ends with
        check("a confirmed Update Mesh makes it this file's", _owns(_mesh), _said())
        bpy.ops.wm.save_as_mainfile(filepath=_sent_file("next.blend"))
        check("and it stays so once saved", _owns(_mesh), _said())
        os.rename(_sent_file("archived.blend"), _sent_file("renamed.blend"))
        bpy.ops.wm.open_mainfile(filepath=_sent_file("renamed.blend"))

        _scene = bpy.context.scene
        _Sub.SENT_MESH.clear(_Sub._scene_store())
        _scene[_Sub.EXPORT_RECORD_KEY] = _mesh
        _scene[_Sub.EXPORT_SCENE_KEY] = _sent_file("renamed.blend")
        check("a file from before the record is read", _owns(_mesh), _said())
        del _scene[_Sub.EXPORT_SCENE_KEY]
        check(
            "a record from before the sender was kept names no scene: asked once",
            _sub_bridge.recorded_mesh_conflict() == "",
            _said(),
        )
        _Sub._record_export_path(_mesh)
        check(
            "the next send moves it over",
            _owns(_mesh) and _Sub.EXPORT_RECORD_KEY not in _scene,
            _said(),
        )
    except Exception as e:  # noqa: BLE001
        check("the last sent Painter mesh follows its scene", False, repr(e))
        lines.append(traceback.format_exc())
    finally:
        bpy.ops.wm.read_factory_settings(use_empty=True)

    # ---- a Marmoset bake roundtrip puts the baked maps back ---------------------
    # The panel's Assign Material row did nothing in Blender: the bridge had no
    # ``_deliver``, so a roundtrip left the maps on disk and the scene as it was.
    # The bake tool's way back on a .blend: a material per texture set, by names
    # and files a re-bake finds again. The Toolbag leg is stood in for here and
    # proven live. Added: 2026-09-27
    try:
        import json as _bk_json
        from unittest import mock as _bk_mock

        from blendertk.mat_utils.game_shader import GameShader as _BkGameShader
        from blendertk.mat_utils.marmoset_bridge._marmoset_bridge import (
            MarmosetBridge as _BkBridge,
            ROUND_TRIP as _BK_RT,
        )
        from blendertk.mat_utils.marmoset_bridge.marmoset_bake import MarmosetBake as _BkBake

        reset()
        bk_maps = os.path.join(tmp, "bk_maps")
        os.makedirs(bk_maps, exist_ok=True)

        def _bk_png(name, rgb):
            path = os.path.join(bk_maps, name)
            img = bpy.data.images.new("_bk", 4, 4)
            img.pixels[:] = [c / 255.0 for c in rgb + (255,)] * 16
            img.filepath_raw = path
            img.file_format = "PNG"
            img.save()
            bpy.data.images.remove(img)
            return path

        bk_outputs = [
            _bk_png("BK_A_Base_Color.png", (200, 40, 40)),
            _bk_png("BK_A_Normal_OpenGL.png", (128, 128, 255)),
            _bk_png("BK_B_Base_Color.png", (40, 200, 40)),
        ]
        bpy.ops.mesh.primitive_cube_add()
        bk_tgt = bpy.context.active_object
        bk_tgt.name = "bk_tgt"
        for _mname in ("BK_A", "BK_B"):
            bk_tgt.data.materials.append(btk.create_mat("standard", name=_mname))
        for _i, _poly in enumerate(bk_tgt.data.polygons):
            _poly.material_index = 0 if _i < 3 else 1

        def _bk_slots(obj):
            return [s.material.name if s.material else None for s in obj.material_slots]

        def _bk_images(mat):
            return sorted(
                os.path.basename(n.image.filepath)
                for n in (mat.node_tree.nodes if mat and mat.node_tree else [])
                if n.type == "TEX_IMAGE" and n.image
            )

        def _bk_deliver(assignments, aliases=None, packing=None, assign=True):
            """What the bake tool makes of a roundtrip that brought back *bk_outputs*."""
            bridge = _BkBridge(toolbag_path="not-used.exe")
            bridge.logger.setLevel("CRITICAL")
            warnings_seen = []
            bridge.logger.warning = lambda msg, *a, **k: warnings_seen.append(
                str(msg) % a if a else str(msg)
            )
            request = _hp_ptk.HandoffRequest(
                template="bake",
                mode=_BK_RT,
                params={"ASSIGN_MATERIAL": assign},
                extras={
                    "output_name": "scene",
                    "bake_assignments": assignments,
                    "texture_set_aliases": aliases or {},
                    "source_packing": packing or {},
                },
            )
            result = {"outputs": list(bk_outputs), "texture_dir": bk_maps}
            payload = _hp_ptk.Payload(primary="unused.fbx")
            return bridge._tool(request).land(result, [], payload, request), warnings_seen

        bk_assign = _BkBake.HOST.worn([bk_tgt])
        check(
            "the export records which target meshes wore which material",
            bk_assign == {"BK_A": ["bk_tgt"], "BK_B": ["bk_tgt"]},
            str(bk_assign),
        )

        _res, _ = _bk_deliver(bk_assign, assign=False)
        check(
            "Assign Material off leaves the scene alone",
            "materials" not in (_res or {}) and _bk_slots(bk_tgt) == ["BK_A", "BK_B"],
            str(_bk_slots(bk_tgt)),
        )

        _calls = []
        _real_create = _BkGameShader.create_network

        def _spy_create(self, textures, *a, **kw):
            _calls.append((kw.get("name"), kw))
            return _real_create(self, textures, *a, **kw)

        with _bk_mock.patch.object(_BkGameShader, "create_network", _spy_create):
            _res, _ = _bk_deliver(bk_assign, packing={"BK_A": "MSAO", "BK_B": "ORM"})
        first_a = bpy.data.materials.get("BK_A_BAKED")
        check(
            "a bake roundtrip builds <mat>_BAKED per texture set, slot by slot",
            (_res or {}).get("materials")
            == {"BK_A": "BK_A_BAKED", "BK_B": "BK_B_BAKED"}
            and _bk_slots(bk_tgt) == ["BK_A_BAKED", "BK_B_BAKED"],
            f"{(_res or {}).get('materials')} {_bk_slots(bk_tgt)}",
        )
        check(
            "...each wired from its own set's maps",
            "BK_A_Base_Color.png" in _bk_images(first_a)
            and "BK_B_Base_Color.png"
            in _bk_images(bpy.data.materials.get("BK_B_BAKED"))
            and "BK_B_Base_Color.png" not in _bk_images(first_a),
            f"{_bk_images(first_a)}",
        )
        check(
            "...restoring each source's packed layout (MSAO / ORM)",
            any(n == "BK_A_BAKED" and kw.get("mask_map") for n, kw in _calls)
            and any(n == "BK_B_BAKED" and kw.get("orm_map") for n, kw in _calls)
            and not any(n == "BK_B_BAKED" and kw.get("mask_map") for n, kw in _calls),
            str(
                [(n, sorted(k for k, v in kw.items() if v is True)) for n, kw in _calls]
            ),
        )

        # A re-bake: the meshes now wear <mat>_BAKED, the maps are filed under
        # the source name (the aliases), and the rebuild REPLACES the material.
        first_ptr = first_a.as_pointer()
        _again = _BkBake.HOST.worn([bk_tgt])
        _aliases = _BkBake.texture_set_aliases(_again)
        _res, _ = _bk_deliver(_again, aliases=_aliases)
        _now = bpy.data.materials.get("BK_A_BAKED")
        check(
            "a re-bake replaces <mat>_BAKED instead of stacking a .001",
            _aliases == {"BK_A_BAKED": "BK_A", "BK_B_BAKED": "BK_B"}
            and _bk_slots(bk_tgt) == ["BK_A_BAKED", "BK_B_BAKED"]
            and _now is not None
            and _now.as_pointer() != first_ptr
            and not [
                m.name for m in bpy.data.materials if m.name.startswith("BK_A_BAKED.")
            ],
            f"{_bk_slots(bk_tgt)} {[m.name for m in bpy.data.materials]}",
        )

        # A partial re-bake: another mesh still wears the earlier BK_B_BAKED,
        # so it stays (Blender would strip that mesh) and the rebuild says so.
        bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0))
        bk_other = bpy.context.active_object
        bk_other.name = "bk_other"
        bk_other.data.materials.append(bpy.data.materials["BK_B_BAKED"])
        _again = _BkBake.HOST.worn([bk_tgt])
        _res, _warned = _bk_deliver(
            _again, aliases=_BkBake.texture_set_aliases(_again)
        )
        check(
            "a partial re-bake keeps the earlier material another mesh still wears",
            _bk_slots(bk_other) == ["BK_B_BAKED"]
            and _bk_slots(bk_tgt)[1] not in (None, "BK_B_BAKED")
            and any("still worn" in w for w in _warned),
            f"other={_bk_slots(bk_other)} tgt={_bk_slots(bk_tgt)} {_warned}",
        )

        # The export half: a source reading a PACKED map gets it unpacked for
        # Toolbag (which samples whole images per field), and the layout is
        # recorded for the rewire above.
        reset()
        _orm = _bk_png("BkSrc_ORM.png", (255, 128, 0))
        bpy.ops.mesh.primitive_cube_add(size=2.2)
        bk_src = bpy.context.active_object
        bk_src.name = "bk_src_source"
        _src_mat = btk.create_mat("standard", name="BK_SRC")
        _nt = _src_mat.node_tree
        _tex = _nt.nodes.new("ShaderNodeTexImage")
        _tex.image = bpy.data.images.load(_orm)
        _bsdf = next(n for n in _nt.nodes if n.type == "BSDF_PRINCIPLED")
        _nt.links.new(_tex.outputs["Color"], _bsdf.inputs["Roughness"])
        btk.assign_mat([bk_src], _src_mat)
        bpy.ops.mesh.primitive_cube_add(size=2.0)
        bk_low = bpy.context.active_object
        bk_low.name = "bk_low"
        btk.assign_mat([bk_low], btk.create_mat("standard", name="BK_LOW_BAKED"))
        _dir = os.path.join(tmp, "bk_produce")
        _bridge = _BkBridge(toolbag_path="not-used.exe")
        _bridge.logger.setLevel("CRITICAL")
        _req = _hp_ptk.HandoffRequest(
            template="bake",
            mode=_BK_RT,
            params=_bridge.merge_params({"AUTO_CAGE": False}),
            extras={"output_dir": _dir, "output_name": "scene"},
        )
        _bridge._tool(_req).produce([bk_low, bk_src], _req)
        with open(os.path.join(_dir, "scene.materials.json"), encoding="utf-8") as fh:
            _rough = (
                (_bk_json.load(fh).get("materials") or {}).get("BK_SRC") or {}
            ).get("roughness", "")
        check(
            "a packed source map is unpacked for Toolbag and its layout recorded",
            _req.extras.get("source_packing") == {"BK_SRC": "ORM"}
            and _rough
            and "_staging" in _rough.replace("\\", "/")
            and not _rough.endswith("BkSrc_ORM.png"),
            f"{_req.extras.get('source_packing')} roughness={_rough}",
        )
        check(
            "...and the export records the assignments and the filing aliases",
            _req.extras.get("bake_assignments")
            == {"BK_LOW_BAKED": ["bk_low"], "BK_SRC": ["bk_src_source"]}
            and _req.extras.get("texture_set_aliases") == {"BK_LOW_BAKED": "BK_LOW"},
            f"{_req.extras.get('bake_assignments')} {_req.extras.get('texture_set_aliases')}",
        )
        _bridge._discard_scratch(_req, {})
    except Exception as e:  # noqa: BLE001
        check("a Marmoset bake roundtrip puts the baked maps back", False, repr(e))
        lines.append(traceback.format_exc())

    # ---- what a Marmoset bake sends and brings back, whole -----------------------
    # A bake as a person sees it: the files staged and what they hold, the lines
    # the panel shows, the maps wired back. Toolbag alone is stood in for, and it
    # is read through ``send`` only, so the pins hold wherever the bake's steps
    # are kept. Mirror of mayatk's TestWhatABakeSends. Added: 2026-12-24
    try:
        import json as _pn_json
        import re as _pn_re
        from pathlib import Path as _PnPath
        from unittest import mock as _pn_mock

        from blendertk.mat_utils.marmoset_bridge._marmoset_bridge import (
            MarmosetBridge as _PnBridge,
            MarmosetEngine as _PnEngine,
            ROUND_TRIP as _PN_RT,
            _TEMPLATE_DIR as _PN_TEMPLATES,
        )

        class _PnSend:
            """One bake roundtrip of *objects* and all it left: ``files``,
            ``manifest``, ``staged``, ``script``, ``said``, ``result``."""

            def __init__(self, folder, objects, *maps, **kwargs):
                self.root = os.path.join(tmp, folder).replace("\\", "/")
                self.out = f"{self.root}/out"
                self.maps = maps
                self.staged, self.script, self.said = {}, "", []
                os.makedirs(self.root, exist_ok=True)
                bridge = _PnBridge(toolbag_path="fake_toolbag.exe")
                listener = logging.Handler(level=logging.INFO)
                listener.emit = lambda record: self.said.append(self._read(record))
                level = bridge.logger.level
                bridge.logger.addHandler(listener)
                bridge.logger.setLevel("INFO")
                try:
                    with _pn_mock.patch(_mm_run_path, side_effect=self._toolbag):
                        self.result = bridge.send(
                            objects=objects,
                            output_dir=self.out,
                            texture_dir=f"{self.root}/maps",
                            output_name="scene",
                            mode=_PN_RT,
                            **kwargs,
                        )
                finally:
                    bridge.logger.setLevel(level)
                    bridge.logger.removeHandler(listener)
                self.files = sorted(os.listdir(self.out))

            def _read(self, record):
                line = _pn_re.sub(r"<[^>]+>", "", f"{record.levelname}: {record.getMessage()}")
                line = line.replace("\\", "/").replace(self.root, "PROJECT")
                return _pn_re.sub(r"\S+/blender_marmoset_bridge_\w+", "SCRATCH", line)

            def _toolbag(self, exe, args=None, **_):
                self.script = _PnPath(args[-1]).read_text(encoding="utf-8")
                for slots in self.manifest.values():
                    for path in slots.values():
                        folder = os.path.dirname(path)
                        if "_staging" in folder and os.path.isfile(path):
                            self.staged[os.path.basename(folder)] = sorted(os.listdir(folder))
                for name in self.maps:
                    os.replace(_bk_png(name, (200, 40, 40)), os.path.join(self.stated("OUTPUT_DIR"), name))
                return _pn_mock.MagicMock(returncode=0, stdout="", stderr="")

            def stated(self, name):
                line = next(ln for ln in self.script.splitlines() if ln.startswith(f"{name} = "))
                return ast.literal_eval(line.split(" = ", 1)[1])

            def document(self, name):
                with open(f"{self.out}/{name}", encoding="utf-8") as fh:
                    return _pn_json.load(fh)

            @property
            def manifest(self):
                return self.document("scene.materials.json")["materials"]

        def _pn_scene():
            """A target worn by an earlier bake, and a source whose roughness is packed."""
            reset()
            made = []
            for name, material, size in (("pin_tgt", "PIN_BAKED", 2.0), ("pin_src_mesh", "PIN_SRC", 4.0)):
                bpy.ops.mesh.primitive_cube_add(size=size)
                bpy.context.active_object.name = name
                btk.assign_mat([bpy.context.active_object], btk.create_mat("standard", name=material))
                made.append(bpy.context.active_object)
            tree = bpy.data.materials["PIN_SRC"].node_tree
            image = tree.nodes.new("ShaderNodeTexImage")
            image.image = bpy.data.images.load(_bk_png("PinSrc_ORM.png", (255, 128, 0)))
            shader = next(n for n in tree.nodes if n.type == "BSDF_PRINCIPLED")
            tree.links.new(image.outputs["Color"], shader.inputs["Roughness"])
            return made

        _PN_BACK = [
            "INFO: Auto Maps: baking AO, Normal_OpenGL, Roughness, from the source materials' wired textures; the "
            "per-map toggles are not read (pass AUTO_MAPS=False to choose the roster by hand).",
            "INFO: Toolbag script written: PROJECT/out/scene_{template}_round_trip.py",
            "INFO: Running Toolbag hidden (timeout 1800s) ...",
            "INFO: \nRoundtrip generated 1 map file(s): PROJECT/maps\n\u258e PIN_Base_Color.png",
            "INFO: Restoring source texture template 'ORM' for 'PIN_BAKED' (baked components repack on wire).",
            "INFO: Building 'PIN_BAKED' from 1 baked map(s) ...",
            "INFO: Replaced the previous bake's 'PIN_BAKED' (re-bakes overwrite rather than accumulate).",
            "INFO: Assigned 'PIN_BAKED' to 1 mesh(es), 1 slot(s) (was 'PIN_BAKED').",
            "INFO: Staged hand-off artifacts cleaned up: SCRATCH",
        ]

        def _pn_check(label, sent, files, before, template="bake"):
            """*sent* staged *files* beside its model, manifest and script, said *before*
            and then what every bake says, and put its map back."""
            check(
                f"{label}: the files staged",
                sent.files
                == sorted(["scene.fbx", "scene.materials.json", f"scene_{template}_round_trip.py", *files]),
                repr(sent.files),
            )
            rough = sent.manifest.get("PIN_SRC", {}).get("roughness", "")
            check(
                f"{label}: a packed map is sent as its parts, from the run's scratch",
                rough.endswith("/scene_staging/PinSrc_Roughness.png")
                and list(sent.manifest) == ["PIN_SRC"]
                and sent.staged
                == {"scene_staging": ["PinSrc_AO.png", "PinSrc_Metallic.png", "PinSrc_Roughness.png"]},
                f"{sent.manifest} {sent.staged}",
            )
            said = before + [line.format(template=template) for line in _PN_BACK]
            check(
                f"{label}: the lines the panel shows",
                sent.said == said,
                repr([pair for pair in zip(sent.said, said) if pair[0] != pair[1]] or sent.said),
            )
            result = sent.result or {}
            check(
                f"{label}: the maps wired back",
                result.get("materials") == {"PIN_BAKED": "PIN_BAKED"}
                and [path.replace("\\", "/") for path in result.get("outputs") or []]
                == [f"{sent.root}/maps/PIN_Base_Color.png"],
                repr(result),
            )

        def _pn_cage(sent, source):
            reach = sent.stated("CAGE_STANDOFFS")
            return (
                list(reach) == [source]
                and abs(reach[source] - 3**0.5) < 1e-5
                and abs(sent.stated("CAGE_HOST_DIAGONAL") - 12**0.5) < 1e-5
            )

        def _pn_with_a_set(folder, template="bake"):
            """A bake with a Bake Source set, through *template*."""
            target, source = _pn_scene()
            BakeSourceSet.define([source])
            sent = _PnSend(folder, [target], "bake_PIN_BAKED_Base_Color.png", template=template)
            BakeSourceSet.clear()
            _pn_check(
                folder,
                sent,
                ["scene_source.fbx"],
                [
                    "INFO: Exporting FBX ...",
                    "INFO: FBX written: PROJECT/out/scene.fbx",
                    "INFO: Exporting bake source (1 mesh(es)) ...",
                    "INFO: Bake source written: PROJECT/out/scene_source.fbx",
                    "INFO: Building material manifest ...",
                    "INFO: Unpacked packed maps: 1 material slot(s) now point at single-channel components.",
                    "INFO: Manifest written: PROJECT/out/scene.materials.json",
                    "INFO: Cage measured over 1 source mesh(es): the furthest stands 1.732 off the bake target "
                    "(pin_src_mesh).",
                ],
                template,
            )
            check(
                f"{folder}: the script reads the source's file and the cage, and no pairs",
                sent.stated("SOURCE_MODEL_FILE").endswith("/out/scene_source.fbx")
                and sent.stated("PAIRS_FILE") == ""
                and _pn_cage(sent, "pin_src_mesh"),
                repr(sent.stated("CAGE_STANDOFFS")),
            )

        _pn_with_a_set("a bake with a source set")

        _pn_tgt, _pn_src = _pn_scene()
        _pn_src.name, _pn_tgt.name = "pin_part_source", "pin_part_target"
        _pn = _PnSend(
            "a bake paired by name",
            [_pn_tgt, _pn_src],
            "bake_PIN_BAKED_Base_Color.png",
            template="bake",
            params={"LOW_SUFFIX": "_target"},
        )
        _pn_check(
            "a bake paired by name",
            _pn,
            ["scene.bake_pairs.json"],
            [
                "INFO: Exporting FBX ...",
                "INFO: FBX written: PROJECT/out/scene.fbx",
                "INFO: Building material manifest ...",
                "INFO: Unpacked packed maps: 1 material slot(s) now point at single-channel components.",
                "INFO: Manifest written: PROJECT/out/scene.materials.json",
                "INFO: Bake-pairs sidecar (2 mesh(es) pre-classified) written: PROJECT/out/scene.bake_pairs.json",
                "INFO: Cage measured over 1 source mesh(es): the furthest stands 1.732 off the bake target "
                "(pin_part_source).",
            ],
        )
        check(
            "a bake paired by name: which mesh is which side",
            _pn.document("scene.bake_pairs.json") == {"pin_part_target": "target", "pin_part_source": "source"}
            and _pn_cage(_pn, "pin_part_source"),
            repr(_pn.document("scene.bake_pairs.json")),
        )

        # A person's own script reaches the bake's steps as the bundled one does:
        # by its header, or by its name where it is a copy from before the header.
        _pn_text = (_PnPath(_PN_TEMPLATES) / "bake.py").read_text(encoding="utf-8")
        _pn_text = "\n".join(line for line in _pn_text.splitlines() if not line.startswith("# Tool:"))
        for _pn_name, _pn_header, _pn_label in (
            ("bake", "", "a person's own copy of the bake from before it named its tool"),
            ("my_bake", "# Tool: bake", "a person's own script that names the bake's tool"),
        ):
            _pn_own = _PnPath(tmp) / f"own_{_pn_name}"
            _pn_own.mkdir()
            (_pn_own / f"{_pn_name}.py").write_text(f"{_pn_header}\n{_pn_text}\n", encoding="utf-8")
            _pn_dirs = staticmethod(lambda own=_pn_own: (own, _PnPath(_PN_TEMPLATES)))
            with _pn_mock.patch.object(_PnEngine, "template_dirs", _pn_dirs):
                _pn_with_a_set(_pn_label, _pn_name)
    except Exception as e:  # noqa: BLE001
        check("what a Marmoset bake sends and brings back", False, repr(e))
        lines.append(traceback.format_exc())
    finally:
        BakeSourceSet.clear()


    shutil.rmtree(tmp, ignore_errors=True)

except Exception as e:
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())

ok = all(line.startswith("OK") for line in lines)
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
