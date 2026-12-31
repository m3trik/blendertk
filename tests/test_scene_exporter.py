"""Scene Exporter engine test — Blender port of mayatk's ``test_scene_exporter.py``, scoped to
the FBX export-option preset feature this port closed (``SceneExporter``'s ``cmb000`` preset
gap — save/delete/list plus the open-directory/edit slots; the task/check pipeline itself is
covered by ``test_smart_bake.py``'s ``_run_task_manager_wiring_checks``).

Needs **bpy, not Qt** — it drives ``SceneExporter``'s preset API (``pythontk.PresetStore``-
backed named JSON dicts of ``export_scene.fbx`` kwargs; see ``_scene_exporter.py``'s module
docstring for why this design was picked over Blender's native operator-preset system) directly,
then proves a saved preset's kwargs actually reach — and are accepted by — a real
``bpy.ops.export_scene.fbx`` call through :meth:`SceneExporter.perform_export`.

The shared panel (tentacle's ``slots/tools/scene_exporter.py``, tested there) calls this same
engine API for its FBX Preset row (``presets``, ``fbx_preset_dir``, ``edit_fbx_preset``,
``fbx_preset_metadata`` / ``restore_fbx_preset``) and its Scope row (``objects_to_export``) --
exercising those calls is the meaningful, headlessly-testable surface here; the file-manager
window ``edit_fbx_preset`` opens is patched out, so an automated suite pops no OS windows.

``save_fbx_preset`` / ``delete_fbx_preset`` are covered below as the *programmatic* preset
surface: the panel's Add/Delete buttons were dropped (2026-08-06) in favor of managing the
preset directory directly through ``b007``, since a preset is a plain JSON file.

Run: blender --background --factory-startup --python blendertk/tests/test_scene_exporter.py
"""

import sys
import os
import json
import shutil
import tempfile
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
MONO = os.path.dirname(REPO)
# uitk is needed even though this suite drives no widgets: ``task_definitions``
# / ``check_definitions`` build their tooltips with ``TooltipFormat`` (lazily
# imported, Qt-free by design), and the block at "task/check definitions" below
# renders every one of them. Same convention as the other uitk-touching suites
# (test_smart_bake, test_hierarchy_sync, ...).
for p in (REPO, os.path.join(MONO, "pythontk"), os.path.join(MONO, "uitk")):
    if p not in sys.path:
        sys.path.insert(0, p)

import pythontk as ptk  # noqa: E402 -- after the sibling paths above

# Isolate PresetStore's user tier in a scratch dir for this run — never touch the real
# %LOCALAPPDATA%/uitk store (pythontk.core_utils.user_config.user_config_root honors this).
_PRESETS_ROOT = tempfile.mkdtemp(prefix="btk_scnexp_presets_")
os.environ["UITK_PRESETS_ROOT"] = _PRESETS_ROOT
# Likewise the per-user cache the run logs land in, when the runner's sandbox
# has not already redirected it.
_CACHE_ROOT = None
if not os.environ.get("PYTHONTK_CACHE_ROOT"):
    _CACHE_ROOT = tempfile.mkdtemp(prefix="btk_scnexp_cache_")
    os.environ["PYTHONTK_CACHE_ROOT"] = _CACHE_ROOT

lines = []


def check(name, cond, detail=""):
    lines.append(
        f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail else ''}"
    )


try:
    import bpy
    from blendertk.mat_utils._mat_utils import MatUtils
    from blendertk.env_utils.scene_exporter import _scene_exporter as _exporter_module
    from blendertk.env_utils.scene_exporter._scene_exporter import SceneExporter

    # The game-asset baseline, restated: what a run with no preset chosen writes
    # with. It is the shipped ``game_asset`` preset; the engine holds no copy.
    _GAME_ASSET = {
        "mesh_smooth_type": "FACE",
        "use_tspace": True,
        "embed_textures": True,
        "path_mode": "COPY",
        "bake_anim": True,
        "bake_anim_use_nla_strips": False,
        "bake_anim_use_all_actions": False,
        "use_custom_props": True,
        "object_types": ["EMPTY", "ARMATURE", "MESH"],
    }

    def reset_scene():
        bpy.ops.object.select_all(action="DESELECT")
        for o in list(bpy.data.objects):
            bpy.data.objects.remove(o, do_unlink=True)

    tmp = tempfile.mkdtemp(prefix="btk_scnexp_")

    # ---- run log: ONE per .blend in the user cache, never one per export beside it ---------
    # (mirror of mayatk; ptk.SceneExporterBase.log_file_path / RunLog)
    import logging as _std_logging
    from unittest.mock import patch as _patch

    _exp = SceneExporter()
    # ---- fbx_preset_summary (mirror of mayatk's): the panel's FBX Preset tooltip
    # lists what the chosen preset sets. Added: 2026-11-27
    _summary = _exp.fbx_preset_summary("game_asset")
    check(
        "a preset's summary lists what it sets, in the dialog's words",
        "Baked Animation: on" in _summary and "Object Types: EMPTY, ARMATURE, MESH" in _summary,
        _summary,
    )
    check(
        "...never what every export sets itself (the deliverable carries its media)",
        not any(line.startswith(("Embed Textures", "Path Mode")) for line in _summary),
        _summary,
    )
    check(
        "no preset, or one that does not exist, says nothing",
        _exp.fbx_preset_summary(None) == [] and _exp.fbx_preset_summary("no_such_preset") == [],
    )
    _exp._saved_scene_path = lambda: os.path.join(tmp, "shot1", "hero.blend")
    _log = _exp.log_file_path()
    check(
        "the run log is the .blend's, in the user cache",
        os.path.basename(_log).startswith("hero_")
        and _log.endswith(".log")
        and os.path.dirname(_log) != tmp,
        _log,
    )
    _exp._saved_scene_path = lambda: os.path.join(tmp, "shot2", "hero.blend")
    check(
        "a same-named .blend elsewhere keeps its own log", _exp.log_file_path() != _log
    )

    # REGRESSION (2026-10-13): the log opened before the FBX preset loaded and the
    # export set resolved, and both exits there skipped the finally that closes
    # it -- the file stayed locked on Windows until the next run (mayatk fixed
    # its copy 2026-09-15).
    def _file_handlers(exp):
        return [
            h for h in exp.logger.handlers if isinstance(h, _std_logging.FileHandler)
        ]

    reset_scene()
    bpy.ops.mesh.primitive_cube_add()
    _cube = bpy.context.active_object
    _abort_dir = os.path.join(tmp, "abort")
    os.makedirs(_abort_dir, exist_ok=True)
    _exp = SceneExporter()
    with _patch.object(_exp, "_initialize_objects", return_value=[]):
        _r = _exp.perform_export(
            export_dir=_abort_dir, objects=[_cube], create_log_file=True
        )
    check("an empty export set returns False", _r is False, _r)
    check("an empty export set closes the run log", not _file_handlers(_exp))
    _raised = False
    with _patch.object(
        _exp, "load_fbx_export_preset", side_effect=RuntimeError("bad preset")
    ):
        try:
            _exp.perform_export(
                export_dir=_abort_dir,
                objects=[_cube],
                preset_file="bad",
                create_log_file=True,
            )
        except RuntimeError:
            _raised = True
    check("a preset that will not load raises", _raised)
    check("a preset that will not load closes the run log", not _file_handlers(_exp))
    # An export writes the file as it rests (AnimUtils.at_rest), whatever frame it was saved on: a production export
    # ran at frame 1054 and delivered its doors swung open as their rest pose. Mirror of mayatk's TestExportAtRest.
    _scene = bpy.context.scene
    _scene.frame_start, _scene.frame_end = 1, 1200
    _scene.frame_set(1054)
    _frames = []

    def _at(objects=None, *args, **kwargs):
        _frames.append(_scene.frame_current)
        return []

    with _patch.object(_exp, "_initialize_objects", side_effect=_at):
        _exp.perform_export(export_dir=_abort_dir, objects=[_cube])
    check("an export runs at the first frame, and the frame is put back", _frames == [1] and _scene.frame_current == 1054,
          f"{_frames} {_scene.frame_current}")
    _scene.frame_set(1)
    _exp.close_file_handlers()
    check(
        "no log lands beside the export",
        not [f for f in os.listdir(_abort_dir) if f.endswith(".log")],
        os.listdir(_abort_dir),
    )

    # ---- store identity: the FBX tier must NOT be the window-template dir ------------------
    # REGRESSION (2026-08-19): PRESET_NAME was "scene_exporter", which resolved the user
    # tier to the SAME directory the panel's uitk PresetManager stores window templates
    # in — the FBX combo listed window templates, a template named like a shipped preset
    # shadowed it, and the two stores fought over one .active sidecar.
    from pathlib import Path as _Path

    _store = SceneExporter._preset_store()
    check(
        "FBX preset user tier is blendertk/fbx_presets, not the window-template dir",
        str(_store.user_dir).replace("\\", "/").endswith("blendertk/fbx_presets"),
        f"{_store.user_dir}",
    )

    # ---- legacy migration: FBX presets stranded in the window-template dir ----------------
    _legacy = _Path(_PRESETS_ROOT) / "blendertk" / "scene_exporter"
    _legacy.mkdir(parents=True, exist_ok=True)
    (_legacy / "wintemplate.json").write_text(
        json.dumps({"_meta": {"version": 1}, "chk001": True}), encoding="utf-8"
    )
    (_legacy / "stranded_fbx.json").write_text(
        json.dumps({"bake_anim": False, "global_scale": 3.0}), encoding="utf-8"
    )
    (_legacy / "default.json").write_text(  # value-equal shadow of the shipped built-in
        json.dumps(_GAME_ASSET), encoding="utf-8"
    )
    (_legacy / ".active").write_text(
        json.dumps({"name": "stranded_fbx"}), encoding="utf-8"
    )
    SceneExporter._legacy_fbx_presets_migrated = False  # re-arm the one-shot guard
    _store = SceneExporter._preset_store()
    check(
        "migration moves a stranded FBX preset into the fbx_presets tier",
        (_Path(_store.user_dir) / "stranded_fbx.json").is_file()
        and not (_legacy / "stranded_fbx.json").exists(),
    )
    check(
        "migration leaves window templates in place",
        (_legacy / "wintemplate.json").is_file(),
    )
    check(
        "migration drops a built-in-identical shadow instead of promoting it",
        not (_legacy / "default.json").exists()
        and not (_Path(_store.user_dir) / "default.json").exists(),
    )
    check(
        "migration clears the cross-store .active pointer",
        not (_legacy / ".active").exists(),
    )
    # A pointer to a window template that STAYS is the template store's own, and
    # the store files a punctuated name under its sanitized stem ("win (A)" is
    # win _A_.json): looked up by the name as typed, it read as dangling and the
    # user's active template was cleared.
    (_legacy / "win _A_.json").write_text(
        json.dumps({"_meta": {"version": 1}, "chk001": False}), encoding="utf-8"
    )
    (_legacy / ".active").write_text(json.dumps({"name": "win (A)"}), encoding="utf-8")
    SceneExporter._legacy_fbx_presets_migrated = False
    SceneExporter._preset_store()
    check(
        "migration keeps a window template's .active, whatever its name",
        (_legacy / ".active").is_file(),
    )
    check(
        "migrated preset loads through the store",
        SceneExporter._preset_store().load("stranded_fbx")
        == {"bake_anim": False, "global_scale": 3.0},
    )

    # ---- the built-in presets are discoverable, and each holds what its name says ----------
    names = SceneExporter.list_fbx_presets()
    check(
        "list_fbx_presets() includes both shipped built-ins (default + game_asset)",
        {"default", "game_asset"} <= set(names),
        f"{names}",
    )

    default_path = SceneExporter.fbx_preset_path("default")
    check(
        "fbx_preset_path resolves the built-in default.json",
        bool(default_path)
        and os.path.isfile(default_path)
        and default_path.endswith("default.json"),
        f"{default_path}",
    )
    with open(default_path, "r", encoding="utf-8") as fh:
        on_disk_default = json.load(fh)

    # The shipped "default" preset must be Blender's OWN export_scene.fbx defaults --
    # what the user gets from File > Export > FBX -- not this tool's opinion (which
    # ships as "game_asset"). Pinned against the LIVE operator RNA so the file cannot
    # drift from the running Blender, and cannot be hand-fabricated.
    _rna = bpy.ops.export_scene.fbx.get_rna_type()
    _live_defaults = {}
    for _k in on_disk_default:
        _p = _rna.properties[_k]
        _live_defaults[_k] = (
            sorted(_p.default_flag)
            if (_p.type == "ENUM" and _p.is_enum_flag)
            else _p.default
        )
    check(
        "shipped default.json IS Blender's live export_scene.fbx defaults",
        on_disk_default == _live_defaults,
        f"{on_disk_default} != {_live_defaults}",
    )
    check(
        "default preset carries no pipeline-owned props (scope/path stay the panel's)",
        not (
            {"use_selection", "use_visible", "filepath", "check_existing"}
            & set(on_disk_default)
        ),
        f"{sorted(on_disk_default)}",
    )

    game_asset_path = SceneExporter.fbx_preset_path("game_asset")
    with open(game_asset_path, "r", encoding="utf-8") as fh:
        on_disk_game_asset = json.load(fh)
    check(
        "shipped game_asset.json holds the game-asset baseline",
        on_disk_game_asset == _GAME_ASSET,
        f"{on_disk_game_asset} != {_GAME_ASSET}",
    )
    check(
        "the baseline is held once, in the shipped preset (no copy in the engine)",
        not hasattr(_exporter_module, "_DEFAULT_FBX_OPTIONS")
        and SceneExporter.DEFAULT_FBX_PRESET == "game_asset",
    )

    # The take-structure invariant survives a preset carrying Blender's own values:
    # both bake_anim_* flags default True, which makes the exporter skip the
    # scene-range take entirely (per-action, start-zeroed takes instead). Checked
    # through the PUBLIC path -- verify_fbx_preset is what perform_export writes
    # from and what the settings report discloses, so the guarantee has to hold
    # there, not merely in the private helper.
    _exp_take = SceneExporter(log_level="INFO")
    _exp_take.load_fbx_export_preset("default")
    _resolved_default = _exp_take.verify_fbx_preset()
    check(
        "the stock 'default' preset still resolves to ONE scene-range take",
        _resolved_default["bake_anim"] is True
        and _resolved_default["bake_anim_use_nla_strips"] is False
        and _resolved_default["bake_anim_use_all_actions"] is False,
        f"{_resolved_default}",
    )
    check(
        "the rest of the stock preset survives the take invariant untouched",
        all(
            _resolved_default[k] == v
            for k, v in on_disk_default.items()
            if k not in ("bake_anim_use_nla_strips", "bake_anim_use_all_actions")
            and k not in SceneExporter._SELF_CONTAINED_FBX_OPTIONS
        ),
        f"{_resolved_default}",
    )
    # ...save whether the deliverable carries its media: pinned over any preset
    # (nothing ships beside a deliverable).
    check(
        "the stock preset's FBX carries its media",
        all(
            _resolved_default[k] == v
            for k, v in SceneExporter._SELF_CONTAINED_FBX_OPTIONS.items()
        ),
        f"{_resolved_default}",
    )
    _opts_off = {"bake_anim": False, "bake_anim_use_all_actions": True}
    _exp_take._force_scene_range_take(_opts_off)
    check(
        "the take invariant is a no-op when animation isn't baked",
        _opts_off["bake_anim_use_all_actions"] is True,
    )
    _exp_take.load_fbx_export_preset(None)

    # ---- save_fbx_preset seeds from the game-asset baseline when options=None --------------
    default_copy_path = SceneExporter.save_fbx_preset("my_default_copy")
    check(
        "save_fbx_preset(options=None) seeds from the game-asset baseline",
        os.path.isfile(default_copy_path)
        and SceneExporter._preset_store().load("my_default_copy") == _GAME_ASSET,
    )

    # ---- save a real override preset + list/tier resolution --------------------------------
    SceneExporter.save_fbx_preset("lo_poly", {"bake_anim": False, "global_scale": 2.0})
    names = SceneExporter.list_fbx_presets()
    check(
        "list_fbx_presets() includes user-saved presets alongside the built-in",
        {"default", "my_default_copy", "lo_poly"} <= set(names),
        f"{names}",
    )
    check(
        "PresetStore reports 'lo_poly' as a user-tier preset",
        SceneExporter._preset_store().source("lo_poly") == "user",
    )
    check(
        "PresetStore reports 'default' as a built-in-tier preset (not yet shadowed)",
        SceneExporter._preset_store().source("default") == "builtin",
    )

    # ---- load + verify: partial override merges OVER the built-in defaults -----------------
    # INFO, not the WARNING default: verify_fbx_preset's settings report is
    # gated on isEnabledFor(INFO), and a gated report is dead code under a
    # suite that never raises the level — which is how a bad reference inside
    # one ships unnoticed. The checks below call it four times, so this alone
    # keeps that branch executing.
    exp = SceneExporter(log_level="INFO")
    resolved = exp.load_fbx_export_preset("lo_poly", verify=True)
    check(
        "load_fbx_export_preset merges a partial preset over the built-in defaults",
        resolved["bake_anim"] is False
        and resolved["global_scale"] == 2.0
        and resolved["mesh_smooth_type"] == _GAME_ASSET["mesh_smooth_type"]
        and resolved["embed_textures"] == _GAME_ASSET["embed_textures"],
        f"{resolved}",
    )

    # ---- no preset chosen (None) is the game_asset preset, the user's own where they keep one
    exp.load_fbx_export_preset(None)
    check(
        "load_fbx_export_preset(None) loads the shipped game_asset preset",
        exp.verify_fbx_preset() == _GAME_ASSET,
        f"{exp.verify_fbx_preset()}",
    )
    SceneExporter.save_fbx_preset("game_asset", {**_GAME_ASSET, "global_scale": 5.0})
    exp.load_fbx_export_preset(None)
    check(
        "a user's own game_asset preset is what a run with none chosen loads",
        exp.verify_fbx_preset().get("global_scale") == 5.0,
        f"{exp.verify_fbx_preset()}",
    )
    SceneExporter.delete_fbx_preset("game_asset")
    exp.load_fbx_export_preset(None)
    check(
        "with their copy deleted, the shipped game_asset is back",
        exp.verify_fbx_preset() == _GAME_ASSET,
        f"{exp.verify_fbx_preset()}",
    )

    # ---- unknown preset name raises RuntimeError (not a silent no-op) ----------------------
    try:
        exp.load_fbx_export_preset("does_not_exist_xyz")
        check("load_fbx_export_preset(unknown name) raises RuntimeError", False)
    except RuntimeError:
        check("load_fbx_export_preset(unknown name) raises RuntimeError", True)

    # ---- a user preset cannot ship an unreadable carrier -----------------------------------
    # A preset carrying use_custom_props: false (or an object_types without EMPTY)
    # would export the data_export Empty holding nothing — the failure that looks
    # most like success. The write-site guard forces both halves back on whenever
    # the carrier is in the export set, same rule as the hand-off bridges.
    from blendertk.node_utils.data_nodes import DataNodes as _DN

    _carrier = _DN.ensure_export()
    hostile = dict(object_types="MESH", use_custom_props=False)
    exp._force_carrier_readability([_carrier], hostile)
    check(
        "carrier in export set -> hostile preset options repaired",
        hostile["use_custom_props"] is True and "EMPTY" in hostile["object_types"],
        f"{hostile}",
    )
    untouched = dict(use_custom_props=False)
    exp._force_carrier_readability([], untouched)
    check(
        "carrier not in export set -> preset options left alone",
        untouched["use_custom_props"] is False,
    )
    bpy.data.objects.remove(_carrier, do_unlink=True)

    # ---- a preset cannot strip what a GLB requires (mirror of mayatk) ----------------------
    # The shipped "default" preset carries Blender's own use_tspace=False; under it a GLB
    # shipped no TANGENT and the viewer invented the normal-map basis (measured in Maya,
    # where the persisted preset did exactly this to a production assembly).
    from types import SimpleNamespace as _NS

    _glb_opts = dict(use_tspace=False, object_types="MESH")
    exp._force_glb_requirements(_glb_opts, _NS(create_glb=True))
    check(
        "GLB run -> a preset's use_tspace=False is repaired, content choices kept",
        _glb_opts["use_tspace"] is True and _glb_opts["object_types"] == "MESH",
        f"{_glb_opts}",
    )
    _fbx_opts = dict(use_tspace=False)
    exp._force_glb_requirements(_fbx_opts, _NS(create_glb=False))
    check(
        "FBX-only run -> the preset's tangent choice stands",
        _fbx_opts["use_tspace"] is False,
        f"{_fbx_opts}",
    )
    # A delivered FBX keeps its native lights and cameras, a GLB run's one FBX
    # too, and the GLB built from it carries them as glTF means them
    # (ptk.MeshConvert.state_glb_lights). Bug: an fbx_glb run's FBX
    # dropped its lights for its GLB's sake. Fixed: 2026-12-05.
    for _glb_run in (True, False):
        _lit_opts = dict(object_types=["CAMERA", "EMPTY", "LIGHT", "MESH"])
        exp._force_glb_requirements(_lit_opts, _NS(create_glb=_glb_run))
        check(
            f"{'GLB' if _glb_run else 'FBX-only'} run -> the FBX keeps the "
            "preset's lights and cameras",
            sorted(_lit_opts["object_types"]) == ["CAMERA", "EMPTY", "LIGHT", "MESH"],
            f"{_lit_opts}",
        )

    # ---- a user preset shadows a built-in of the same name ("duplicate to edit") -----------
    SceneExporter.save_fbx_preset("default", {"path_mode": "STRIP"})
    check(
        "saving 'default' as a user preset shadows the built-in",
        SceneExporter._preset_store().source("default") == "user"
        and SceneExporter._preset_store().load("default")["path_mode"] == "STRIP",
    )
    deleted = SceneExporter.delete_fbx_preset("default")
    check(
        "deleting the shadowing 'default' reverts source() back to builtin",
        deleted and SceneExporter._preset_store().source("default") == "builtin",
    )

    # ---- delete_fbx_preset: built-ins are read-only, user presets are removable ------------
    check(
        "delete_fbx_preset on a built-in-only name is a no-op (returns False)",
        SceneExporter.delete_fbx_preset("default") is False,
    )
    check(
        "delete_fbx_preset removes a user preset (returns True) and it drops from list()",
        SceneExporter.delete_fbx_preset("lo_poly") is True
        and "lo_poly" not in SceneExporter.list_fbx_presets(),
    )

    # ---- fbx_preset_dir() is the writable directory presets were actually saved to ---------
    preset_dir = SceneExporter.fbx_preset_dir()
    check(
        "fbx_preset_dir() is the writable dir 'my_default_copy' was saved under",
        os.path.isfile(os.path.join(preset_dir, "my_default_copy.json")),
        f"{preset_dir}",
    )

    # ---- the shared panel's engine API (mirror of mayatk's) ---------------------------------
    # The FBX Preset combo's presets and refresh, the preset an export preset embeds, the
    # edit surface, the Scope row's object sets, the panel-facing constants, and mayatk's
    # preset_file= keyword.
    import base64 as _api_b64
    from unittest import mock as _api_mock

    _api = SceneExporter()
    SceneExporter.save_fbx_preset("a_sorts_first", {"path_mode": "STRIP"})
    _api_presets = _api.presets
    check(
        "presets: every preset keyed and valued by its name, game_asset leading, no 'None'",
        "None" not in _api_presets
        and list(_api_presets)[0] == "game_asset"
        and list(_api_presets)[1:]
        == [n for n in SceneExporter.list_fbx_presets() if n != "game_asset"]
        and all(_api_presets[n] == n for n in _api_presets)
        and {"a_sorts_first", "my_default_copy"} <= set(_api_presets),
        f"{_api_presets}",
    )
    SceneExporter.delete_fbx_preset("a_sorts_first")
    _api_presets = _api.presets
    check(
        "refresh_fbx_presets returns the fresh presets",
        _api.refresh_fbx_presets() == _api_presets,
    )
    _api_meta = _api.fbx_preset_metadata("my_default_copy")
    with open(SceneExporter.fbx_preset_path("my_default_copy"), "rb") as _api_fh:
        _api_bytes = _api_fh.read()
    check(
        "fbx_preset_metadata embeds the preset's JSON file under its name",
        _api_meta.get("fbx_preset_name") == "my_default_copy"
        and _api_b64.b64decode(_api_meta["fbx_preset_data"]) == _api_bytes,
        f"{_api_meta}",
    )
    check(
        "fbx_preset_metadata of no preset / an unknown one is empty",
        _api.fbx_preset_metadata(None) == {}
        and _api.fbx_preset_metadata("no_such_preset_xyz") == {},
    )
    check(
        "restore_fbx_preset leaves a preset that exists here alone",
        _api.restore_fbx_preset(_api_meta) is None,
    )
    _api_restored = _api.restore_fbx_preset(
        dict(_api_meta, fbx_preset_name="restored_copy")
    )
    check(
        "restore_fbx_preset saves a missing one as a user preset",
        bool(_api_restored)
        and os.path.isfile(_api_restored)
        and SceneExporter._preset_store().source("restored_copy") == "user"
        and "restored_copy" in _api.refresh_fbx_presets(),
        f"{_api_restored}",
    )
    SceneExporter.delete_fbx_preset("restored_copy")
    check(
        "restore_fbx_preset ignores an incomplete or unreadable embedding",
        _api.restore_fbx_preset(None) is None
        and _api.restore_fbx_preset({"fbx_preset_name": "x_only"}) is None
        and _api.restore_fbx_preset(
            {"fbx_preset_name": "x_bad", "fbx_preset_data": "bm90IGpzb24="}
        )
        is None
        and "x_bad" not in SceneExporter.list_fbx_presets(),
    )
    with _api_mock.patch.object(
        ptk.FileUtils, "open_explorer", return_value=True
    ) as _api_opened:
        _api.edit_fbx_preset("game_asset")
    check(
        "edit_fbx_preset shadows a built-in into the user tier, then opens its JSON",
        SceneExporter._preset_store().source("game_asset") == "user"
        and _api_opened.call_args is not None
        and _api_opened.call_args.args[0]
        == SceneExporter.fbx_preset_path("game_asset"),
        f"{_api_opened.call_args}",
    )
    SceneExporter.delete_fbx_preset("game_asset")
    with _api_mock.patch.object(ptk.FileUtils, "open_explorer") as _api_opened:
        _api.edit_fbx_preset(None)
    check("edit_fbx_preset with nothing selected opens nothing", not _api_opened.called)
    check(
        "the panel-facing constants: blendertk's export presets, and Exclude "
        "HDR kept under the Visible scope",
        SceneExporter.EXPORT_PRESET_DIR == "blendertk/scene_exporter"
        and SceneExporter.EXCLUDE_HDR_IN_VISIBLE_SCOPE is True,
    )
    _api_dep = SceneExporter()
    with _api_mock.patch.object(_api_dep, "_initialize_objects", return_value=[]):
        _api_dep.perform_export(export_dir=tmp, objects=[], preset_file="my_default_copy")
    check(
        "perform_export takes mayatk's preset_file= (a preset name here)",
        _api_dep.preset_file == "my_default_copy",
    )
    from blendertk.core_utils._core_utils import CoreUtils as _ScopeCore
    from blendertk.node_utils.data_nodes import DataNodes as _ScopeDN

    reset_scene()
    bpy.ops.mesh.primitive_cube_add()
    _scope_cube = bpy.context.active_object
    _scope_empty = bpy.data.objects.new("ScopeEmpty", None)
    _scope_internal = bpy.data.objects.new(_ScopeDN.INTERNAL, None)
    for _scope_obj in (_scope_empty, _scope_internal):
        bpy.context.scene.collection.objects.link(_scope_obj)
    # A fresh link reads stale in view_layer.objects until the layer updates,
    # and the Visible scope walks exactly that collection.
    bpy.context.view_layer.update()
    _ScopeCore.select([_scope_empty, _scope_internal])
    _scope_visible = SceneExporter.objects_to_export("visible")
    check(
        "objects_to_export: Selected minus data_internal, All every mesh, "
        "Visible the visible geometry",
        SceneExporter.objects_to_export("selected") == [_scope_empty]
        and SceneExporter.objects_to_export("all") == [_scope_cube]
        and _scope_cube in _scope_visible
        and _scope_empty not in _scope_visible
        and SceneExporter.objects_to_export("bogus") == _scope_visible,
        f"selected={SceneExporter.objects_to_export('selected')} visible={_scope_visible}",
    )

    # ---- end-to-end: perform_export threads a saved preset's kwargs into a REAL
    # bpy.ops.export_scene.fbx call (the literal parity requirement: presets aren't just
    # stored, they're actually consumed on export). ------------------------------------------
    reset_scene()
    bpy.ops.mesh.primitive_cube_add()
    cube = bpy.context.active_object
    cube.name = "PresetExportCube"
    bpy.ops.object.select_all(action="DESELECT")
    cube.select_set(True)

    SceneExporter.save_fbx_preset(
        "half_scale", {"global_scale": 0.5, "bake_anim": False}
    )
    exp2 = SceneExporter()
    out_dir = os.path.join(tmp, "export")
    os.makedirs(out_dir, exist_ok=True)
    result = exp2.perform_export(
        export_dir=out_dir,
        objects=[cube],
        preset_file="half_scale",
        output_name="preset_test",
        export_visible=True,
    )
    out_file = os.path.join(out_dir, "preset_test.fbx")
    check(
        "perform_export(preset_file=...) writes the file using the preset's resolved kwargs",
        result is True and os.path.isfile(out_file) and os.path.getsize(out_file) > 0,
        f"result={result} exists={os.path.isfile(out_file)}",
    )

    # ---- a delivered FBX states each light as its statement, by the FBX
    # convention (2026-12-08): Blender's writer states a point's watts times
    # 100, which an engine's importer shows about 800 times too dim. ------------
    from blendertk.light_utils.light_statements import LightStatements as _SlStatements

    _sl_data = bpy.data.lights.new("DeliveredLamp", "POINT")
    _sl_data.energy = 100.0
    _sl_lamp = bpy.data.objects.new("DeliveredLamp", _sl_data)
    bpy.context.scene.collection.objects.link(_sl_lamp)
    SceneExporter.save_fbx_preset(
        "with_lights", {"object_types": ["EMPTY", "LIGHT", "MESH"], "bake_anim": False}
    )
    SceneExporter().perform_export(
        export_dir=out_dir,
        objects=[cube, _sl_lamp],
        preset_file="with_lights",
        output_name="lit_test",
        export_visible=True,
    )
    SceneExporter.delete_fbx_preset("with_lights")
    _sl_file = ptk.FbxFile.load(os.path.join(out_dir, "lit_test.fbx"), raw_payloads=False)
    _sl_rows = {light["name"]: light["rows"] for light in _sl_file.lights()}
    _sl_want = ptk.MeshConvert.fbx_light_values(
        ptk.LightStatement.punctual(_SlStatements.read([_sl_lamp])[0][0][1]),
        _sl_file.meters_per_unit(),
    )
    check(
        "a delivered FBX states a light as its statement, by the FBX convention",
        abs(_sl_rows.get("DeliveredLamp", {}).get("Intensity", 0.0) / _sl_want["Intensity"] - 1.0)
        < 1e-6,
        (_sl_rows, _sl_want),
    )
    bpy.data.objects.remove(_sl_lamp, do_unlink=True)

    # ---- the FBX is finished in a LOCAL stage and delivered once (mirror of
    # mayatk, production 2026-10-08): a synced output folder held the
    # just-written file and refused the in-place rewrite. Every pass that
    # rewrites the file sees the staged copy, never the output folder's. ---------
    from unittest import mock as _stage_mock
    from blendertk.env_utils.fbx_utils import FbxUtils as _StageFbxUtils

    _seen_stage = {}
    _real_finish = _StageFbxUtils.finish_deliverable

    def _spy_finish(path, *a, **k):
        _seen_stage["finish"] = path
        return _real_finish(path, *a, **k)

    with _stage_mock.patch.object(
        _StageFbxUtils, "finish_deliverable", staticmethod(_spy_finish)
    ):
        staged_ok = SceneExporter().perform_export(
            export_dir=out_dir,
            objects=[cube],
            output_name="staged_test",
            export_visible=True,
        )
    check(
        "the FBX is finished away from the output folder and delivered once",
        staged_ok is True
        and os.path.isfile(os.path.join(out_dir, "staged_test.fbx"))
        and "finish" in _seen_stage
        and os.path.normcase(os.path.dirname(os.path.abspath(_seen_stage["finish"])))
        != os.path.normcase(os.path.abspath(out_dir))
        and not [n for n in os.listdir(out_dir) if n.endswith(".part")],
        f"ok={staged_ok} seen={_seen_stage}",
    )

    # ---- an invalid kwarg key in a preset surfaces a clear error (not a silent partial
    # export) -- proves the resolved dict is genuinely forwarded as **kwargs to
    # bpy.ops.export_scene.fbx (a real operator-property KeyError), not merely stored. --------
    SceneExporter.save_fbx_preset("bogus", {"not_a_real_fbx_kwarg_xyz": 123})
    exp3 = SceneExporter()
    try:
        exp3.perform_export(
            export_dir=out_dir,
            objects=[cube],
            preset_file="bogus",
            output_name="bogus_test",
            export_visible=True,
        )
        check("perform_export with an invalid preset kwarg raises", False)
    except RuntimeError:
        check("perform_export with an invalid preset kwarg raises", True)

    # ---- data_export carrier: the metadata channels actually reach the FBX -------------------
    # The whole Blender→Unity metadata hand-off hangs on three defaults working together:
    # use_custom_props=True, an Empty-inclusive object_types, and the export_data_node task
    # folding the carrier into the export set. Prove it end-to-end with a real FBX round-trip
    # (export → wipe scene → re-import) rather than asserting on option dicts alone.
    check(
        "the game_asset preset enables the metadata carrier (use_custom_props + EMPTY)",
        on_disk_game_asset.get("use_custom_props") is True
        and "EMPTY" in on_disk_game_asset.get("object_types", []),
        f"{on_disk_game_asset}",
    )

    from blendertk.node_utils.data_nodes import DataNodes
    from blendertk.env_utils.fbx_utils import FbxUtils

    reset_scene()
    bpy.ops.mesh.primitive_cube_add()
    cube = bpy.context.active_object
    cube.name = "CarrierExportCube"

    # Author a REAL lightmap marker and publish through the producer, exactly
    # like a bake commit: export_data_node now refreshes every producer
    # (FbxUtils.publish), so a hand-stamped channel with no scene
    # state behind it would be correctly regenerated away as stale.
    from blendertk.light_utils.lightmap_baker.lightmap_records import LightmapRecords

    cube[LightmapRecords.LIGHTMAP_INFO_PROP] = json.dumps(
        {"map": "CarrierExportCube_Lightmap.exr", "intensity": 1.0}
    )
    LightmapRecords.refresh_export_metadata()
    payload = DataNodes.read(ptk.Scope.DELIVERABLE, "lightmaps")
    check(
        "authoring-time publish stamps the carrier from the marker",
        isinstance(payload, str) and "CarrierExportCube" in payload,
        f"{payload!r}",
    )
    check(
        "ensure_export/get_export_node agree on the carrier (mayatk API parity)",
        DataNodes.ensure_export() is DataNodes.get_export_node(create=False),
    )

    # Hide the carrier first — the write must show it for its use_selection
    # funnel (and hide it again after), or the metadata is silently dropped.
    carrier = DataNodes.get_export_node(create=False)
    carrier.hide_set(True)
    carrier.hide_select = True

    exp4 = SceneExporter()
    result = exp4.perform_export(
        export_dir=out_dir,
        objects=[cube],
        output_name="carrier_test",
        export_visible=True,
        tasks={"export_data_node": True},
    )
    carrier_file = os.path.join(out_dir, "carrier_test.fbx")
    check(
        "perform_export with export_data_node writes the FBX",
        result is True and os.path.isfile(carrier_file),
        f"result={result} exists={os.path.isfile(carrier_file)}",
    )
    # Cleared for the write only: a restore runs AFTER it (restore-point
    # audit, 2026-09-24 -- the carrier used to be left visible for good).
    check(
        "the hidden carrier is hidden again after the export",
        carrier.hide_get() and carrier.hide_select,
        f"hide_get={carrier.hide_get()} hide_select={carrier.hide_select}",
    )

    # The scene-data sidecar records what shipped: decoded carrier channels +
    # exported hierarchy paths (`TaskManager.write_scene_data_sidecar`).
    from blendertk.env_utils.hierarchy_sync.scene_data_sidecar import SceneDataSidecar

    sc_data = SceneDataSidecar.read_data(carrier_file) or {}
    sc_md = sc_data.get("lightmaps")
    check(
        "scene-data sidecar written beside the FBX with the decoded channel",
        isinstance(sc_md, dict)
        and sc_md.get("version") == ptk.SceneRecords.LIGHTMAPS.version,
        f"{sc_data!r}",
    )
    sc_paths = SceneDataSidecar.read_manifest(carrier_file) or set()
    check(
        "sidecar hierarchy section covers the export set",
        "CarrierExportCube" in sc_paths,
        f"{sorted(sc_paths)}",
    )

    reset_scene()
    imported = FbxUtils.import_fbx(carrier_file, use_custom_props=True)
    imported_carrier = next(
        (o for o in imported if o.name.startswith(DataNodes.EXPORT)), None
    )
    check(
        "data_export Empty rides into the FBX (hidden carrier included)",
        imported_carrier is not None,
        f"imported={[o.name for o in imported]}",
    )
    check(
        "the lightmaps record survives the FBX round-trip as a user property",
        imported_carrier is not None
        and ptk.SceneRecords.LIGHTMAPS.without_ids(json.loads(imported_carrier.get("lightmaps") or "null"))
        == json.loads(payload),
        f"{imported_carrier.get('lightmaps') if imported_carrier else None!r}",
    )

    # No carrier in scene → the task is a clean no-op (still exports the mesh).
    reset_scene()
    bpy.ops.mesh.primitive_cube_add()
    lone = bpy.context.active_object
    lone.name = "NoCarrierCube"
    exp5 = SceneExporter()
    result = exp5.perform_export(
        export_dir=out_dir,
        objects=[lone],
        output_name="no_carrier_test",
        export_visible=True,
        tasks={"export_data_node": True},
    )
    check(
        "export_data_node no-ops cleanly when the scene has no carrier",
        result is True and os.path.isfile(os.path.join(out_dir, "no_carrier_test.fbx")),
        f"result={result}",
    )
    check(
        "metadata-free export leaves no sidecar",
        SceneDataSidecar.read_manifest(os.path.join(out_dir, "no_carrier_test.fbx"))
        is None,
    )
    # Carrier present in the scene but NOT in the export set → its channels
    # did not ship, so nothing is recorded (and with nothing else to record,
    # no sidecar at all).
    DataNodes.write(ptk.Scope.DELIVERABLE, "test_channel", json.dumps({"v": 1}))
    exp5.task_manager.objects = [lone]
    exp5.task_manager.write_scene_data_sidecar()
    check(
        "carrier outside the export set records no data",
        SceneDataSidecar.read_manifest(os.path.join(out_dir, "no_carrier_test.fbx"))
        is None,
    )

    # --- hierarchy baseline: on the .blend, not the deliverable's name --------
    # Mirror of mayatk. blendertk has no hierarchy CHECK yet (a declared
    # PARITY_GAPS entry), so this covers the WRITER: the record has to exist and
    # roll forward from the day the writer does, or the check lands with no
    # history behind it.
    from blendertk.env_utils.hierarchy_sync.hierarchy_baseline import HierarchyBaseline

    DataNodes.write(ptk.Scope.PRIVATE, HierarchyBaseline.ATTR_NAME, "")
    _hb_dir = os.path.join(out_dir, "baseline")
    os.makedirs(_hb_dir, exist_ok=True)
    _hb_tm = exp5.task_manager
    _hb_tm.objects = [lone]
    _hb_tm.run = _hb_tm.run.replace(export_path=os.path.join(_hb_dir, "asset.fbx"))
    _hb_tm.write_scene_data_sidecar()
    _hb_first = HierarchyBaseline.read()
    check("baseline recorded on the .blend", bool(_hb_first))

    # The SAME scene exported under a different name keeps the same record --
    # the bug this replaced keyed it by the output stem, so a rename silently
    # started over and the next export passed no matter what had changed.
    _hb_tm.run = _hb_tm.run.replace(
        export_path=os.path.join(_hb_dir, "WIP_prod_thing_v007.fbx")
    )
    _hb_tm.write_scene_data_sidecar()
    check(
        "an output rename does not reset the baseline",
        HierarchyBaseline.read() == _hb_first,
        f"{sorted(HierarchyBaseline.read())} != {sorted(_hb_first)}",
    )

    # A second scope accumulates rather than replacing the first.
    _hb_other = bpy.data.objects.new("OtherAsset", None)
    bpy.context.scene.collection.objects.link(_hb_other)
    _hb_tm.objects = [_hb_other]
    _hb_tm.run = _hb_tm.run.replace(export_path=os.path.join(_hb_dir, "other.fbx"))
    _hb_tm.write_scene_data_sidecar()
    _hb_both = HierarchyBaseline.read()
    check(
        "a second export scope accumulates, it does not replace",
        _hb_first <= _hb_both and len(_hb_both) > len(_hb_first),
        f"first={sorted(_hb_first)} both={sorted(_hb_both)}",
    )

    # An unreadable channel is "no baseline", not a crash -- and is reported as
    # LOST rather than silently replaced.
    DataNodes.write(ptk.Scope.PRIVATE, HierarchyBaseline.ATTR_NAME, "{not json")
    check("an unreadable baseline reads empty", HierarchyBaseline.read() == set())
    check("an unreadable baseline is flagged", HierarchyBaseline.is_unreadable())
    DataNodes.write(ptk.Scope.PRIVATE, HierarchyBaseline.ATTR_NAME, "")

    # After a GLB build the sidecar records the lightmap manifest the build
    # reported (mirror of mayatk's): the build corrects the manifest to the
    # encoded map and the scalar restoring the bake range, while the scene's
    # still names the pre-encode .exr at 1.0. An FBX-only run records the
    # scene's, and a failed build forgets the last build's report.
    # Added: 2026-09-15; the build's report replaced the GLB read 2026-10-20
    from unittest import mock as _sg_mock

    reset_scene()
    bpy.ops.mesh.primitive_cube_add()
    _sg_cube = bpy.context.active_object
    _sg_cube.name = "SidecarGlbCube"
    _sg_entry = {"name": "SidecarGlbCube", "map": "room_Lightmap.exr", "intensity": 1.0}
    _sg_scene = {"version": ptk.SceneRecords.LIGHTMAPS.version, "objects": [_sg_entry]}
    _sg_shipped = {
        "version": 1,
        "objects": [dict(_sg_entry, map="room_Lightmap.png", intensity=0.5)],
    }
    DataNodes.write(ptk.Scope.DELIVERABLE, "lightmaps", json.dumps(_sg_scene))
    _sg_glb = os.path.join(out_dir, "sidecar_glb.glb")
    _sg_fbx = os.path.join(out_dir, "sidecar_glb.fbx")
    _sg_tm = SceneExporter().task_manager
    _sg_tm.run = _sg_tm.run.replace(export_path=_sg_fbx)
    _sg_tm.objects = [_sg_cube]
    _sg_tm.export_data_node()
    with _sg_mock.patch.object(
        ptk.GlbPipeline,
        "build",
        return_value={"glb": _sg_glb, "lightmap_manifest": _sg_shipped},
    ):
        _sg_built = _sg_tm.create_glb(_sg_fbx, announce=False)
    _sg_tm.write_scene_data_sidecar(glb_path=_sg_built)
    _sg_data = SceneDataSidecar.read_data(_sg_fbx) or {}
    check(
        "after a GLB build the sidecar records the manifest the build reported",
        _sg_built == _sg_glb and _sg_data.get("lightmaps") == _sg_shipped,
        f"{_sg_built!r} {_sg_data!r}",
    )
    _sg_tm.write_scene_data_sidecar()
    _sg_data = SceneDataSidecar.read_data(_sg_fbx) or {}
    check(
        "...and without a GLB it records the scene's",
        _sg_data.get("lightmaps") == _sg_scene,
        f"{_sg_data!r}",
    )
    with _sg_mock.patch.object(
        ptk.GlbPipeline, "build", side_effect=RuntimeError("no converter")
    ):
        _sg_tm.create_glb(_sg_fbx, announce=False)
    _sg_tm.write_scene_data_sidecar(glb_path=_sg_glb)
    _sg_data = SceneDataSidecar.read_data(_sg_fbx) or {}
    check(
        "...and a failed build forgets the last build's report",
        getattr(_sg_tm, "_glb_lightmap_manifest", "never set") is None
        and _sg_data.get("lightmaps") == _sg_scene,
        f"{getattr(_sg_tm, '_glb_lightmap_manifest', 'never set')!r} {_sg_data!r}",
    )

    # ---- Animation Output: the key tasks edit a COPY for the write -----------------------
    # Mirror of mayatk's gate. Before it (measured 2026-09-27), an export with
    # optimize / snap / tie on left the scene's curves edited for good: 4 curves
    # and 10 keys came back as 3 and 9 -- the 1.5 key snapped to 2, bookends
    # tied in, the flat run thinned, the static rot.z curve deleted -- and tie
    # and optimize are on by default. Export Copies (the default) now swaps a
    # copy of each action in for the write and hands the original back.
    # Added: 2026-09-27
    from blendertk.env_utils.fbx_utils import FbxUtils as _ao_fbx
    from blendertk.anim_utils._anim_utils import AnimUtils as _ao_anim

    _AO_TASKS = {
        "optimize_keys": "flat",
        "snap_keys_to_frame": True,
        "tie_all_keyframes": True,
    }

    def _ao_cube(name):
        bpy.ops.mesh.primitive_cube_add()
        c = bpy.context.active_object
        c.name = name
        c.location = (0.0, 0.0, 0.0)
        c.keyframe_insert("location", index=0, frame=1.5)  # snap: 1.5 -> 2
        c.location = (2.0, 0.0, 0.0)
        c.keyframe_insert("location", index=0, frame=10)
        c.location = (0.0, 0.0, 0.0)
        c.keyframe_insert("location", index=1, frame=1)  # ends at 5: untied
        c.location = (0.0, 1.0, 0.0)
        c.keyframe_insert("location", index=1, frame=5)
        for _f, _v in ((1, 0.0), (4, 0.0), (7, 0.0), (10, 3.0)):  # flat run: 4 goes
            c.location = (0.0, 0.0, _v)
            c.keyframe_insert("location", index=2, frame=_f)
        for _f in (1, 10):  # static: the whole curve goes
            c.rotation_euler = (0.0, 0.0, 0.5)
            c.keyframe_insert("rotation_euler", index=2, frame=_f)
        return c

    def _ao_keys(obj):
        """Every key of every curve -- time, value, both handles, interpolation."""
        return {
            f"{fc.data_path}[{fc.array_index}]": [
                (
                    round(k.co.x, 5),
                    round(k.co.y, 5),
                    round(k.handle_left.x, 5),
                    round(k.handle_left.y, 5),
                    round(k.handle_right.x, 5),
                    round(k.handle_right.y, 5),
                    k.interpolation,
                )
                for k in fc.keyframe_points
            ]
            for fc in _ao_anim.get_fcurves([obj])
        }

    def _ao_times(obj):
        return {p: [k[0] for k in keys] for p, keys in _ao_keys(obj).items()}

    def _ao_ids(obj):
        """The action and each fcurve by pointer: what 'handed back' has to keep."""
        return (
            obj.animation_data.action.as_pointer(),
            sorted(fc.as_pointer() for fc in _ao_anim.get_fcurves([obj])),
        )

    def _ao_export(label, objects, **extra):
        exp = SceneExporter()
        exp.confirm = lambda question: False
        return exp.perform_export(
            export_dir=out_dir,
            objects=objects,
            output_name=label,
            export_visible=True,
            tasks=dict(_AO_TASKS, **extra),
        )

    _AO_EDITED = {
        "location[0]": [1.0, 2.0, 10.0],
        "location[1]": [1.0, 5.0, 10.0],
        "location[2]": [1.0, 7.0, 10.0],
    }

    # (a) Export Copies is the default: every key is handed back, by identity.
    reset_scene()
    _ao_c = _ao_cube("GateDefaultCube")
    _ao_before, _ao_ids0 = _ao_keys(_ao_c), _ao_ids(_ao_c)
    _ao_times0 = _ao_times(_ao_c)
    _ao_actions0 = sorted(a.name for a in bpy.data.actions)
    _ao_ok = _ao_export("gate_default", [_ao_c])
    check(
        "Animation Output default: an export hands the scene's keys back",
        _ao_ok is True and _ao_keys(_ao_c) == _ao_before,
        f"ok={_ao_ok} before={_ao_times0} after={_ao_times(_ao_c)}",
    )
    check(
        "...the same action and fcurves, and no copy left behind",
        _ao_ids(_ao_c) == _ao_ids0
        and sorted(a.name for a in bpy.data.actions) == _ao_actions0,
        f"actions={sorted(a.name for a in bpy.data.actions)}",
    )

    # (b) Non-destructive is not inert: the WRITE sees the edited curves.
    reset_scene()
    _ao_c = _ao_cube("GateWriteCube")
    _ao_at_write = {}
    _ao_orig_write = _ao_fbx.export_selection_fbx

    def _ao_spy(*args, **kwargs):
        _ao_at_write.update(_ao_times(_ao_c))
        return _ao_orig_write(*args, **kwargs)

    _ao_fbx.export_selection_fbx = _ao_spy
    try:
        _ao_ok = _ao_export("gate_write", [_ao_c])
    finally:
        _ao_fbx.export_selection_fbx = _ao_orig_write
    check(
        "...while the write gets the snapped, tied and optimized curves",
        _ao_ok is True and _ao_at_write == _AO_EDITED,
        f"at_write={_ao_at_write}",
    )
    check(
        "...and the scene gets its own back after it",
        _ao_times(_ao_c).get("location[0]") == [1.5, 10.0]
        and "rotation_euler[2]" in _ao_times(_ao_c),
        f"{_ao_times(_ao_c)}",
    )

    # (c) Scene Keys (In Place) is the other half: the edits stay.
    reset_scene()
    _ao_c = _ao_cube("GateInPlaceCube")
    _ao_ok = _ao_export("gate_in_place", [_ao_c], animation_write_back=True)
    check(
        "Animation Output in place: the scene keeps the key edits",
        _ao_ok is True and _ao_times(_ao_c) == _AO_EDITED,
        f"{_ao_times(_ao_c)}",
    )

    # (d) The gate is a deferred restore: a manager driven directly hands the
    # keys back from run_deferred_restores, and only there.
    reset_scene()
    _ao_c = _ao_cube("GateManagerCube")
    _ao_tm = SceneExporter().task_manager
    _ao_tm.objects = [_ao_c]
    _ao_tm.run_tasks({"snap_keys_to_frame": True})
    _ao_mid = _ao_times(_ao_c).get("location[0]")
    _ao_tm.run_deferred_restores()
    check(
        "snap edits the keys for the write; run_deferred_restores hands them back",
        _ao_mid == [2.0, 10.0] and _ao_times(_ao_c).get("location[0]") == [1.5, 10.0],
        f"mid={_ao_mid} after={_ao_times(_ao_c).get('location[0]')}",
    )

    # (d2) An export object deleted before the restore costs only itself: the
    # restore still runs to the end and drops the copy it held.
    reset_scene()
    _ao_c = _ao_cube("GateDeletedCube")
    _ao_keep = _ao_cube("GateKeptCube")
    _ao_actions0 = sorted(a.name for a in bpy.data.actions)
    _ao_tm = SceneExporter().task_manager
    _ao_tm.objects = [_ao_c, _ao_keep]
    _ao_tm.run_tasks({"snap_keys_to_frame": True})
    _ao_warned = []
    _ao_tm.logger.warning = lambda message, *a, **k: _ao_warned.append(message)
    bpy.data.objects.remove(_ao_c, do_unlink=True)
    try:
        _ao_tm.run_deferred_restores()
    finally:
        del _ao_tm.logger.warning
    _ao_actions1 = sorted(
        a.name for a in bpy.data.actions if a.name != "GateDeletedCubeAction"
    )
    check(
        "a deleted export object: the rest are handed back and no copy is left",
        not _ao_warned
        and _ao_times(_ao_keep).get("location[0]") == [1.5, 10.0]
        and _ao_actions1 == [n for n in _ao_actions0 if n != "GateDeletedCubeAction"],
        f"warned={_ao_warned} kept={_ao_times(_ao_keep).get('location[0]')} "
        f"actions={sorted(a.name for a in bpy.data.actions)}",
    )

    # (d3) An object whose every curve is static: optimize empties its copy and
    # the empty is released with its animation data (``_release_emptied``).
    # The restore still hands the object its own action: before (2026-12-06,
    # review), it skipped an object holding no animation data and left the
    # original at 0 users, gone at the next save. A Smart Bake whose baked
    # curves all go is the same case one restore earlier (its session's).
    reset_scene()
    bpy.ops.mesh.primitive_cube_add()
    _ao_still = bpy.context.active_object
    _ao_still.name = "GateStaticCube"
    for _f in (1, 10):
        _ao_still.location = (1.0, 0.0, 0.0)
        _ao_still.keyframe_insert("location", index=0, frame=_f)
    bpy.ops.object.empty_add()
    _ao_anchor = bpy.context.active_object
    _ao_anchor.name = "GateStillAnchor"
    bpy.ops.object.empty_add()
    _ao_rider = bpy.context.active_object
    _ao_rider.name = "GateStillRider"
    _ao_rider.constraints.new("COPY_LOCATION").target = _ao_anchor
    for _f in (1, 10):
        _ao_rider.rotation_euler = (0.0, 0.0, 0.25)
        _ao_rider.keyframe_insert("rotation_euler", index=2, frame=_f)
    _ao_still_before = (_ao_keys(_ao_still), _ao_keys(_ao_rider))
    _ao_still_actions = (_ao_still.animation_data.action, _ao_rider.animation_data.action)
    _ao_actions0 = sorted(a.name for a in bpy.data.actions)
    _ao_ok = _ao_export(
        "gate_static", [_ao_still, _ao_anchor, _ao_rider], smart_bake=True
    )

    def _ao_held(obj):
        ad = obj.animation_data
        return ad.action if ad is not None else None

    check(
        "a curve set the tasks empty: each object comes back on its own action",
        _ao_ok is True
        and (_ao_held(_ao_still), _ao_held(_ao_rider)) == _ao_still_actions
        and (_ao_keys(_ao_still), _ao_keys(_ao_rider)) == _ao_still_before,
        f"ok={_ao_ok} held={_ao_held(_ao_still)!r}, {_ao_held(_ao_rider)!r}",
    )
    check(
        "...with no copy and no bake left behind",
        sorted(a.name for a in bpy.data.actions) == _ao_actions0,
        f"actions={sorted(a.name for a in bpy.data.actions)}",
    )

    # (e) One action on two objects through ONE slot, plus a constrained object
    # Smart Bake swaps onto a fresh action: the restores unwind LIFO -- the
    # bake's session first, then the copies -- and every object is back on its
    # original action and slot, with no copy left.
    reset_scene()
    _ao_c = _ao_cube("GateSharedCube")
    bpy.ops.mesh.primitive_cube_add()
    _ao_twin = bpy.context.active_object
    _ao_twin.name = "GateSharedTwin"
    _ao_twin.animation_data_create()
    _ao_twin.animation_data.action = _ao_c.animation_data.action
    _ao_twin.animation_data.action_slot = _ao_c.animation_data.action_slot
    bpy.ops.object.empty_add()
    _ao_follow = bpy.context.active_object
    _ao_follow.name = "GateFollower"
    _ao_con = _ao_follow.constraints.new("COPY_LOCATION")
    _ao_con.target = _ao_c
    _ao_follow.rotation_euler = (0.0, 0.0, 0.0)
    _ao_follow.keyframe_insert("rotation_euler", index=0, frame=1.5)
    _ao_follow.rotation_euler = (1.0, 0.0, 0.0)
    _ao_follow.keyframe_insert("rotation_euler", index=0, frame=10)
    _ao_before = (_ao_keys(_ao_c), _ao_keys(_ao_follow))
    _ao_action, _ao_slot = _ao_c.animation_data.action, _ao_c.animation_data.action_slot
    _ao_follow_action = _ao_follow.animation_data.action
    _ao_actions0 = sorted(a.name for a in bpy.data.actions)
    _ao_ok = _ao_export("gate_shared", [_ao_c, _ao_twin, _ao_follow], smart_bake=True)
    check(
        "a shared slot and a Smart Bake unwind together: every key handed back",
        _ao_ok is True
        and (_ao_keys(_ao_c), _ao_keys(_ao_follow)) == _ao_before
        and not _ao_con.mute,
        f"ok={_ao_ok} cube={_ao_times(_ao_c)} follower={_ao_times(_ao_follow)} "
        f"mute={_ao_con.mute}",
    )
    check(
        "...on the original actions and slot, with no copy left",
        _ao_twin.animation_data.action == _ao_action
        and _ao_twin.animation_data.action_slot == _ao_slot
        and _ao_follow.animation_data.action == _ao_follow_action
        and sorted(a.name for a in bpy.data.actions) == _ao_actions0,
        f"twin={_ao_twin.animation_data.action and _ao_twin.animation_data.action.name} "
        f"actions={sorted(a.name for a in bpy.data.actions)}",
    )

    # (f) A run that stops before its write names what its tasks KEPT, and only
    # that: at Export Copies the snap kept nothing (its copy is dropped with the
    # run), at Scene Keys (In Place) it kept the key edits -- and never the
    # material cleanup and texture rewrites a fixed list claimed.
    # Added: 2026-09-15; the default half 2026-09-27.
    import logging as _bk_logging

    class _BlockedLog(_bk_logging.Handler):
        def __init__(self):
            super().__init__(level=_bk_logging.WARNING)
            self.messages = []

        def emit(self, record):
            self.messages.append(record.getMessage())

    def _bk_blocked_run(**extra):
        reset_scene()
        bpy.ops.mesh.primitive_cube_add()
        cube = bpy.context.active_object
        cube.name = "BlockedKeysCube"
        cube.location = (0.0, 0.0, 0.0)
        cube.keyframe_insert("location", index=0, frame=1.5)  # the snap moves it
        cube.keyframe_insert("location", index=1, frame=1)  # ends at 1: untied
        cube.location = (2.0, 0.0, 0.0)
        cube.keyframe_insert("location", index=0, frame=10)
        exp = SceneExporter()
        exp.confirm = lambda question: False
        log = _BlockedLog()
        exp.logger.addHandler(log)
        try:
            result = exp.perform_export(
                export_dir=out_dir,
                objects=[cube],
                output_name="blocked_keys",
                export_visible=True,
                tasks=dict(
                    {"snap_keys_to_frame": True, "check_untied_keyframes": True},
                    **extra,
                ),
            )
        finally:
            exp.logger.removeHandler(log)
        blocked = [m for m in log.messages if "Export blocked" in m]
        return result, blocked, log.messages, _ao_times(cube).get("location[0]")

    _bk_result, _bk_blocked, _bk_all, _bk_x = _bk_blocked_run()
    check(
        "a blocked export returns False and says so once",
        _bk_result is False and len(_bk_blocked) == 1,
        f"{_bk_result} {_bk_all}",
    )
    check(
        "...and at Export Copies claims no kept edit, handing the keys back",
        bool(_bk_blocked) and "Kept in" not in _bk_blocked[0] and _bk_x == [1.5, 10.0],
        f"{_bk_blocked} x={_bk_x}",
    )
    _bk_result, _bk_blocked, _bk_all, _bk_x = _bk_blocked_run(animation_write_back=True)
    check(
        "...at Scene Keys (In Place) it names the key edits the snap kept",
        _bk_result is False
        and bool(_bk_blocked)
        and "key edits" in _bk_blocked[0]
        and _bk_x == [2.0, 10.0],
        f"{_bk_blocked} x={_bk_x}",
    )
    check(
        "...and no material or texture edit that never happened",
        bool(_bk_blocked)
        and "material" not in _bk_blocked[0]
        and "texture" not in _bk_blocked[0],
        f"{_bk_blocked}",
    )

    # (g) A task that RAISES stops the run before its write too (mirror of
    # mayatk): the staged edits unwind, what the tasks kept is named, and the
    # error goes on to the caller. It used to leave the run silently -- no
    # word of the key edits a write-back snap had already kept.
    # Added: 2026-09-27
    from blendertk.env_utils.scene_exporter.task_manager import TaskManager as _rt_TM

    def _rt_raising_run(**extra):
        reset_scene()
        cube = _ao_cube("RaisingTaskCube")
        exp = SceneExporter()
        exp.confirm = lambda question: False
        log = _BlockedLog()
        exp.logger.addHandler(log)
        boom = RuntimeError("tie exploded")

        def _explode(self):
            raise boom

        real_tie = _rt_TM.__dict__.get("tie_all_keyframes")
        _rt_TM.tie_all_keyframes = _explode
        raised = None
        try:
            exp.perform_export(
                export_dir=out_dir,
                objects=[cube],
                output_name="raising_task",
                export_visible=True,
                tasks=dict(_AO_TASKS, **extra),
            )
        except RuntimeError as error:
            raised = error
        finally:
            if real_tie is None:
                del _rt_TM.tie_all_keyframes
            else:
                _rt_TM.tie_all_keyframes = real_tie
            exp.logger.removeHandler(log)
        stopped = [m for m in log.messages if "Export stopped by an error" in m]
        return raised is boom, stopped, _ao_times(cube).get("location[0]")

    _rt_ok, _rt_stopped, _rt_x = _rt_raising_run(animation_write_back=True)
    check(
        "a raising task re-raises and names the key edits the run kept",
        _rt_ok
        and len(_rt_stopped) == 1
        and "tie exploded" in _rt_stopped[0]
        and "key edits" in _rt_stopped[0]
        and _rt_x == [2.0, 10.0],
        f"reraised={_rt_ok} {_rt_stopped} x={_rt_x}",
    )
    _rt_ok, _rt_stopped, _rt_x = _rt_raising_run()
    check(
        "...and at Export Copies it claims nothing kept and hands the keys back",
        _rt_ok
        and len(_rt_stopped) == 1
        and "Kept in" not in _rt_stopped[0]
        and _rt_x == [1.5, 10.0],
        f"reraised={_rt_ok} {_rt_stopped} x={_rt_x}",
    )

    # (h) A Smart Bake that raises inside an export stages nothing: bake()
    # rolled itself back before the error reached the task, in write-back
    # mode too (a partial bake is never a kept edit).
    from blendertk.anim_utils.smart_bake._smart_bake import SmartBake as _rb_SB

    for _rb_extra in ({}, {"animation_write_back": True}):
        reset_scene()
        for _rb_sid in reversed(_rb_SB.list_sessions()):
            _rb_SB.restore(_rb_sid)
        _rb_target = bpy.data.objects.new("RbExportTarget", None)
        bpy.context.collection.objects.link(_rb_target)
        for _f, _x in ((1, 0.0), (10, 10.0)):
            _rb_target.location.x = _x
            _rb_target.keyframe_insert("location", index=0, frame=_f)
        _rb_cube = _ao_cube("RbExportCube")
        _rb_con = _rb_cube.constraints.new("COPY_LOCATION")
        _rb_con.target = _rb_target
        _rb_action = _rb_cube.animation_data.action
        _rb_actions0 = sorted(a.name for a in bpy.data.actions)
        _rb_real = _ao_anim.__dict__["bake_keys"]

        def _rb_bake_then_raise(*args, **kwargs):
            _rb_real.__func__(*args, **kwargs)
            raise RuntimeError("nla.bake exploded")

        _ao_anim.bake_keys = staticmethod(_rb_bake_then_raise)
        _rb_raised = None
        try:
            SceneExporter().perform_export(
                export_dir=out_dir,
                objects=[_rb_cube, _rb_target],
                output_name="raising_bake",
                export_visible=True,
                tasks=dict({"smart_bake": True}, **_rb_extra),
            )
        except RuntimeError as error:
            _rb_raised = error
        finally:
            _ao_anim.bake_keys = _rb_real
        check(
            "a Smart Bake raising mid-export re-raises and leaves the scene as found "
            f"({'in place' if _rb_extra else 'export copies'})",
            _rb_raised is not None
            and "nla.bake exploded" in str(_rb_raised)
            and _rb_cube.animation_data.action == _rb_action
            and not _rb_con.mute
            and not _rb_action.use_fake_user
            and sorted(a.name for a in bpy.data.actions) == _rb_actions0
            and not list(_rb_SB.list_sessions()),
            f"raised={_rb_raised!r} action={_rb_cube.animation_data.action.name} "
            f"mute={_rb_con.mute} fake={_rb_action.use_fake_user} "
            f"actions={sorted(a.name for a in bpy.data.actions)} "
            f"sessions={list(_rb_SB.list_sessions())}",
        )

    # ---- a keyed emissive weight ships in the render_effects record ----------------------
    # An emissive group is materials (2026-11-07), and Blender's FBX exporter ships no
    # material animation: the record states the copy's weight curve, the write staging
    # no node for it. Prove the full pipeline: the FBX's record carries the curve and
    # the material's entry, and the scene gains no node.
    from blendertk.mat_utils.emissive_groups import EmissiveGroups

    def _glowing(obj, name):
        """Give *obj* a material that glows (a group's base needs one)."""
        from blendertk.mat_utils._mat_utils import MatUtils as _GlowMatUtils

        mat = bpy.data.materials.new(name)
        tree = _GlowMatUtils.get_node_tree(mat, create=True)
        next(n for n in tree.nodes if n.type == "BSDF_PRINCIPLED").inputs[
            "Emission Strength"
        ].default_value = 1.0
        obj.data.materials.append(mat)
        return mat

    reset_scene()
    bpy.ops.mesh.primitive_cube_add()
    kw = bpy.context.active_object
    kw.name = "KeyedWeightCube"
    _glowing(kw, "WeightMat")
    EmissiveGroups.add_group("glow", {"KeyedWeightCube": [0]})
    EmissiveGroups.key_weight("glow", value=1.0, frame=1)
    EmissiveGroups.key_weight("glow", value=0.0, frame=10)

    exp6 = SceneExporter()
    result = exp6.perform_export(
        export_dir=out_dir,
        objects=[kw],
        output_name="keyed_weight_test",
        export_visible=True,
        tasks={"export_data_node": True},
    )
    keyed_file = os.path.join(out_dir, "keyed_weight_test.fbx")
    check(
        "perform_export with a keyed weight writes the FBX",
        result is True and os.path.isfile(keyed_file),
        f"result={result}",
    )
    check(
        "the export adds no node to the scene but the carrier",
        {o.name for o in bpy.data.objects} <= {"KeyedWeightCube", DataNodes.EXPORT, DataNodes.INTERNAL},
        f"{[o.name for o in bpy.data.objects]}",
    )
    _kw_record = ptk.FbxMedia.record(keyed_file, ptk.SceneRecords.VISIBILITY.key) or {}
    _kw_keys = ptk.MeshConvert.record_curves(_kw_record).get("", {}).get(("WeightMat_glow", "emission")) or []
    check(
        "the keyed weight rides the FBX in the record, on from frame 1 and off from frame 10",
        _kw_keys
        and abs(_kw_keys[0][1] - 1.0) < 0.01
        and abs(_kw_keys[-1][1]) < 0.01
        and abs(next(t for t, v, _i in _kw_keys if v < 0.01) * (bpy.context.scene.render.fps / bpy.context.scene.render.fps_base) - 9.0) < 0.01,
        f"{_kw_keys[:3]} .. {_kw_keys[-2:]}",
    )
    check(
        "the record's material entry names the copy its curve does (what a reader joins on)",
        [m.get("material") for m in _kw_record.get("materials") or ()] == ["WeightMat_glow"],
        f"{_kw_record.get('materials')!r}",
    )

    # ---- weight curves keyed OUTSIDE the scene range still ship --------------------------
    # A shotless file's one take is the SCENE frame range, and the record cuts each
    # curve to it, so a weight keyed past scene.frame_end would ship as the one value
    # it holds there. The range task is a user checkbox that may be off, as here, so
    # export_data_node widens the range itself — and the widen must be undone with the
    # rest of the staged state once the file is on disk.
    reset_scene()
    bpy.ops.mesh.primitive_cube_add()
    kw2 = bpy.context.active_object
    kw2.name = "LateKeyedCube"
    _glowing(kw2, "LateMat")
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, 250
    EmissiveGroups.add_group("late", {"LateKeyedCube": [0]})
    EmissiveGroups.key_weight("late", value=1.0, frame=300)
    EmissiveGroups.key_weight("late", value=0.0, frame=320)

    exp7 = SceneExporter()
    result = exp7.perform_export(
        export_dir=out_dir,
        objects=[kw2],
        output_name="late_keyed_test",
        export_visible=True,
        tasks={"export_data_node": True},
    )
    late_file = os.path.join(out_dir, "late_keyed_test.fbx")
    check(
        "perform_export with out-of-range keyed weights writes the FBX",
        result is True and os.path.isfile(late_file),
        f"result={result}",
    )
    check(
        "the widened frame range is restored after the write",
        (scene.frame_start, scene.frame_end) == (1, 250),
        f"actual=({scene.frame_start},{scene.frame_end})",
    )

    # Without the widen the one take stops at 250 and the record states the 1.0
    # the curve holds there, its fall at 320 left out.
    _late = ptk.MeshConvert.record_curves(
        ptk.FbxMedia.record(late_file, ptk.SceneRecords.VISIBILITY.key)
    ).get("", {}).get(("LateMat_late", "emission")) or []
    check(
        "keys past scene.frame_end ship in full, in the take's own seconds",
        _late
        and abs(_late[0][1] - 1.0) < 0.01
        and abs(_late[-1][0] * (bpy.context.scene.render.fps / bpy.context.scene.render.fps_base) - 319.0) < 0.01
        and abs(_late[-1][1]) < 0.01,
        f"{_late[:2]} .. {_late[-2:]}",
    )

    # ---- check_valid_paths is scoped to the textures that actually ship ------------------
    # Bug (mirrored from mayatk): the check walked EVERY FILE image datablock in the
    # .blend, so it failed the export over the World/HDR environment texture and over
    # zero-user images orphaned by a duplicate-material cleanup — neither of which the
    # FBX ever carries. Scope is now `_get_export_images()` (the images feeding the
    # materials assigned to `self.objects`); linked libraries stay whole-file.
    reset_scene()
    for img in list(bpy.data.images):
        if img.source == "FILE":
            bpy.data.images.remove(img)

    tex_dir = os.path.join(tmp, "textures")
    os.makedirs(tex_dir, exist_ok=True)
    good_tex = os.path.join(tex_dir, "assigned.png")
    with open(good_tex, "wb") as fh:
        fh.write(b"PNGDATA")

    bpy.ops.mesh.primitive_cube_add()
    tex_cube = bpy.context.active_object
    tex_cube.name = "PathScopeCube"
    mat = bpy.data.materials.new("PathScopeMat")
    MatUtils.get_node_tree(mat, create=True)
    tex_node = mat.node_tree.nodes.new("ShaderNodeTexImage")
    tex_node.image = bpy.data.images.load(good_tex)
    tex_cube.data.materials.append(mat)

    # An unassigned image with a broken path — the Blender analog of Maya's
    # skydome HDR / orphaned file node.
    stray = bpy.data.images.new("stray_env_hdr", 1, 1)
    stray.source = "FILE"
    stray.filepath = os.path.join(tex_dir, "machine_shop_8k.hdr")

    # ---- captionless rows must carry a row label (mirrors mayatk) ------------
    # A QCheckBox labels itself via setText and a Separator via title, but a
    # ComboBox / QLineEdit / spin-box row renders as a bare control. These fields
    # ship with a default value so their placeholder is never visible -- without
    # a caption the user just sees "16" with no idea it is a size budget.
    _tm_defs = SceneExporter().task_manager
    _defs = {**_tm_defs.task_definitions, **_tm_defs.check_definitions}
    # The panel still opens when a row no longer fits pythontk's (it is left out, or its
    # tooltip is blank), so this is where that shows (mirrors mayatk).
    _misfits = ptk.ExportRows.mismatches(_tm_defs._task_part(), _tm_defs._check_part())
    check(
        "every row of the panel fits the shared tables",
        not _misfits,
        detail=f"{_misfits}",
    )
    _captionless = {
        "ComboBox",
        "QLineEdit",
        "SpinBox",
        "DoubleSpinBox",
        "QSpinBox",
        "QDoubleSpinBox",
    }
    _missing = [
        name
        for name, params in _defs.items()
        if params.get("widget_type") in _captionless and not params.get("set_row_label")
    ]
    check(
        "every captionless definition row supplies set_row_label",
        _missing == [],
        f"unlabelled={_missing}",
    )

    # ---- Below floor: a depth spin box, 0 = OFF (mirrors mayatk, 2026-09-13) --
    _bf_spec = _tm_defs.check_definitions["check_objects_below_floor"]
    check(
        "the below-floor check is a depth spin box, OFF at zero, under a fresh objectName",
        _bf_spec["widget_type"] == "SpinBox"
        and _bf_spec["object_name"] == "floor_depth"
        and _bf_spec["setCustomDisplayValues"] == {0: "OFF"}
        and _bf_spec["value_method"] == "value"
        and _bf_spec["setValue"] == _tm_defs._DEFAULT_FLOOR_TOLERANCE,
        detail=f"{_bf_spec}",
    )
    bpy.ops.mesh.primitive_cube_add(size=2.0, location=(0.0, 0.0, -0.75))
    _bf_cube = bpy.context.active_object  # min z = -1.75
    _tm_defs.objects = [_bf_cube]
    check(
        "0, None and False disable the check; True means the default depth; a depth is a limit",
        _tm_defs.check_objects_below_floor(0)[0]
        and _tm_defs.check_objects_below_floor(None)[0]
        and _tm_defs.check_objects_below_floor(False)[0]
        and not _tm_defs.check_objects_below_floor(True)[0]
        and not _tm_defs.check_objects_below_floor(1.0)[0]
        and _tm_defs.check_objects_below_floor(2.0)[0],
        detail=f"{_tm_defs.check_objects_below_floor(True)}",
    )
    bpy.data.objects.remove(_bf_cube, do_unlink=True)

    # ---- Duplicate Names: one check, four widths (mirrors mayatk) -------------
    # Added: 2026-08-29. The check was Empty-only, so a duplicate bone name
    # (which breaks skinning and retargeting on import) or a duplicate mesh
    # name shipped unreported. Each tier must catch what the narrower one
    # cannot, and catch nothing more. Blender force-uniques object names, so
    # every collision here is the auto ".001" suffix the check strips.
    _dn_tm = _tm_defs

    def _dn_link(obj):
        bpy.context.scene.collection.objects.link(obj)
        return obj

    def _dn_empty(name):
        return _dn_link(bpy.data.objects.new(name, None))

    def _dn_mesh(name):
        return _dn_link(bpy.data.objects.new(name, bpy.data.meshes.new(name)))

    def _dn_rig(name, bone):
        """An armature object called *name* carrying one bone called *bone*."""
        obj = _dn_link(bpy.data.objects.new(name, bpy.data.armatures.new(name)))
        bpy.context.view_layer.objects.active = obj
        bpy.ops.object.mode_set(mode="EDIT")
        edit_bone = obj.data.edit_bones.new(bone)
        edit_bone.head, edit_bone.tail = (0, 0, 0), (0, 0, 1)
        bpy.ops.object.mode_set(mode="OBJECT")
        return obj

    def _dn_run(objects, scope):
        _dn_tm.objects = objects
        return _dn_tm.check_duplicate_names(scope)

    _dn_empties = [_dn_empty("SNAP"), _dn_empty("SNAP")]
    _dn_ok, _dn_msgs = _dn_run(_dn_empties, "locators")
    check(
        "Locators tier flags two Empties sharing a base name",
        not _dn_ok and any("SNAP" in m for m in _dn_msgs),
        f"ok={_dn_ok} msgs={_dn_msgs}",
    )
    check(
        "the retired pre-dial check stays removed (2026-09-21)",
        not hasattr(_dn_tm, "check_duplicate_locator_names"),
    )
    _dn_ok, _dn_msgs = _dn_tm.check_duplicate_names("al")
    check(
        "an unknown scope fails loudly instead of narrowing",
        # "al" falls through the resolver to its widest branch's neighbor --
        # a NARROWER tier than asked for, which would pass on that basis.
        not _dn_ok and any("Unknown duplicate-name scope" in m for m in _dn_msgs),
        f"ok={_dn_ok} msgs={_dn_msgs}",
    )
    check(
        "OFF short-circuits before touching the scene",
        all(
            _dn_tm.check_duplicate_names(v) == (True, [])
            for v in (None, False, "", "OFF")
        ),
        "a falsy scope still ran the scan",
    )

    # Bones share the FBX node namespace: DISTINCT armature objects, one bone
    # name between them -- so only the bone half can be what collides.
    _dn_rigs = [_dn_rig("RIG_A", "spine"), _dn_rig("RIG_B", "spine")]
    check(
        "Locators tier ignores a bone collision",
        _dn_run(_dn_rigs, "locators")[0],
        "the Empty-only tier flagged armature bones",
    )
    _dn_ok, _dn_msgs = _dn_run(_dn_rigs, "joints")
    check(
        "Locators & Joints tier flags a bone name shared across armatures",
        not _dn_ok and any("spine" in m for m in _dn_msgs),
        f"ok={_dn_ok} msgs={_dn_msgs}",
    )

    # A constrained pair: inert to every narrower tier, caught by Connected.
    _dn_props = [_dn_mesh("PROP"), _dn_mesh("PROP")]
    for _dn_obj in _dn_props:
        _dn_obj.constraints.new(type="COPY_LOCATION").target = _dn_empties[0]
    check(
        "Connected & Animated is the narrowest tier that flags a constrained pair",
        _dn_run(_dn_props, "locators")[0]
        and _dn_run(_dn_props, "joints")[0]
        and not _dn_run(_dn_props, "connected")[0],
        f"scopes={[_dn_run(_dn_props, s)[0] for s in ('locators', 'joints', 'connected')]}",
    )

    # Inert geometry: only the widest tier has any reason to look at it.
    _dn_crates = [_dn_mesh("CRATE"), _dn_mesh("CRATE")]
    check(
        "All Export Objects is the only tier that flags inert geometry",
        all(_dn_run(_dn_crates, s)[0] for s in ("locators", "joints", "connected"))
        and not _dn_run(_dn_crates, "all")[0],
        f"all_tier={_dn_run(_dn_crates, 'all')}",
    )

    _dn_spec = _dn_tm.check_definitions["check_duplicate_names"]
    _dn_keys = list(_dn_spec)
    check(
        "the check renders as a labelled scope combo opening on Locators",
        _dn_spec["widget_type"] == "ComboBox"
        and _dn_spec["set_row_label"] == "Duplicate Names"
        and list(_dn_spec["add"])
        == [
            "OFF",
            "Locators",
            "Locators & Joints",
            "Connected & Animated",
            "All Export Objects",
        ]
        and _dn_spec["add"]["OFF"] is None
        # ``add`` lands the combo on index 0 (OFF), so the default index has
        # to be applied AFTER it -- set_attributes walks the dict in order.
        and _dn_keys.index("add") < _dn_keys.index("setCurrentIndex")
        and list(_dn_spec["add"])[_dn_spec["setCurrentIndex"]] == "Locators",
        f"spec={ {k: v for k, v in _dn_spec.items() if k != 'setToolTip'} }",
    )
    check(
        "the pre-dial key is gone from the panel definitions",
        "check_duplicate_locator_names" not in _dn_tm.check_definitions,
        "the retired checkbox still renders a row",
    )

    for _dn_obj in _dn_empties + _dn_rigs + _dn_props + _dn_crates:
        bpy.data.objects.remove(_dn_obj, do_unlink=True)
    _dn_tm.objects = None

    # ---- image_paths_scope: the snapshot -> mutate -> restore scope ------------
    # Added: 2026-08-16
    from blendertk.mat_utils._mat_utils import MatUtils as _MU

    _ip_orig = tex_node.image.filepath
    with _MU.image_paths_scope([tex_node.image], new_path="//staged/x.png"):
        _ip_inside = tex_node.image.filepath
    check(
        "image_paths_scope repaths on entry and restores on exit",
        _ip_inside.endswith("x.png") and tex_node.image.filepath == _ip_orig,
        f"inside={_ip_inside} after={tex_node.image.filepath}",
    )
    try:
        with _MU.image_paths_scope([tex_node.image]):
            tex_node.image.filepath = "//elsewhere/y.png"
            raise RuntimeError("body failed halfway")
    except RuntimeError:
        pass
    check(
        "image_paths_scope restores despite a raise in the body",
        tex_node.image.filepath == _ip_orig,
        f"after={tex_node.image.filepath}",
    )

    # Unsaved paint lives only in memory and every repath reloads from disk, so
    # a painted, unsaved image came back as the file after every staged export
    # (restore-point audit, 2026-09-24).
    def _ip_png(name, rgba):
        path = os.path.join(tmp, name)
        img = bpy.data.images.new(name, 4, 4)
        img.pixels.foreach_set(list(rgba) * 16)
        img.filepath_raw = path
        img.file_format = "PNG"
        img.save()
        bpy.data.images.remove(img)
        return path

    _ip_src = _ip_png("ip_paint.png", (1.0, 0.0, 0.0, 1.0))
    _ip_staged = _ip_png("ip_staged.png", (0.0, 1.0, 0.0, 1.0))
    _ip_img = bpy.data.images.load(_ip_src)
    _ip_img.pixels.foreach_set([0.0, 0.0, 1.0, 1.0] * 16)  # painted, not saved
    _ip_img.update()
    _ip_path, _ip_painted = _ip_img.filepath, list(_ip_img.pixels)
    with _MU.image_paths_scope([_ip_img], new_path=_ip_staged):
        _ip_during = list(_ip_img.pixels)[:4]
    check(
        "image_paths_scope hands unsaved paint back, still unsaved",
        _ip_img.filepath == _ip_path
        and list(_ip_img.pixels) == _ip_painted
        and _ip_img.is_dirty,
        f"inside={_ip_during} after={list(_ip_img.pixels)[:4]} "
        f"dirty={_ip_img.is_dirty}",
    )
    bpy.data.images.remove(_ip_img)

    # ---- Texture Template: check + task keyed off ONE selection (mirrors mayatk) ----
    # The combobox (cmb005) is the single definition; b000 folds it into
    # convert_textures (task phase) and check_material_compatibility (check
    # phase). The check runs post-conversion, judged against the CHOSEN
    # template: a residual MSAO fails a glTF template but is native to (and
    # passes) an HDRP one. The verdict is asked of the maps the materials record
    # names (MaterialRecords.entries, the one reader of the file's materials);
    # patched at that read / MatConverter so this pins the keying, the
    # pass-through default, and the delegation.
    from blendertk.env_utils import material_records as _material_records
    from blendertk.mat_utils import _mat_utils as _mu

    _real_entries = _material_records.MaterialRecords.__dict__["entries"]
    _real_update = _mu.MatConverter.convert_materials
    try:
        tm_mc = SceneExporter().task_manager

        def _stub(*entries):
            """Patch MaterialRecords.entries to return *entries* (bound on access)."""
            _material_records.MaterialRecords.entries = classmethod(
                lambda cls, *a, **k: list(entries)
            )

        _stub({"name": "M", "metallicTexture": "probe_MSAO.png"})
        passed, msgs = tm_mc.check_material_compatibility("glTF 2.0")
        check(
            "check_material_compatibility fails a residual MSAO on a glTF template",
            passed is False
            and any("MSAO" in m for m in msgs)
            and any("probe_MSAO.png" in m for m in msgs),
            f"passed={passed} msgs={msgs}",
        )

        passed, msgs = tm_mc.check_material_compatibility("Unity HDRP")
        check(
            "check_material_compatibility passes the same MSAO on an HDRP template",
            passed is True,
            f"msgs={msgs}",
        )

        _stub({"name": "M", "metallicTexture": "probe_ORM.png"})
        passed, msgs = tm_mc.check_material_compatibility("glTF 2.0")
        check(
            "check_material_compatibility passes an ORM mask on a glTF template",
            passed is True,
            f"msgs={msgs}",
        )

        # A loose source set must never trip it: an AO or emissive map declares
        # no packing workflow and is not a foreign PACKING.
        _stub(
            {
                "name": "M",
                "metallicTexture": "probe_Metallic.png",
                "roughnessTexture": "probe_Roughness.png",
                "occlusionTexture": "probe_AO.png",
                "emissiveTexture": "probe_Emissive.png",
            }
        )
        passed, msgs = tm_mc.check_material_compatibility("glTF 2.0")
        check(
            "check_material_compatibility passes a loose source set",
            passed is True,
            f"msgs={msgs}",
        )

        # 'As Authored' (falsy template), and a reader failure, both pass.
        passed, msgs = tm_mc.check_material_compatibility(None)
        check(
            "check_material_compatibility no-ops without a template",
            passed is True and msgs == [],
            f"passed={passed} msgs={msgs}",
        )

        def _boom(cls, *a, **k):
            raise RuntimeError("boom")

        _material_records.MaterialRecords.entries = classmethod(_boom)
        passed, msgs = tm_mc.check_material_compatibility("glTF 2.0")
        check(
            "check_material_compatibility survives a scene-read failure",
            passed is True and msgs == [],
            f"passed={passed} msgs={msgs}",
        )

        # convert_textures: delegates to MatConverter with the template as its
        # config, scoped to the export materials; no-template is a no-op. In
        # write-back mode (Texture Output = Scene Files) the config IS the
        # template — the plain in-place migration.
        calls = []
        _mu.MatConverter.convert_materials = classmethod(
            lambda cls, materials=None, config=None, **k: calls.append(
                (list(materials or []), config)
            )
        )
        tm_ct = SceneExporter().task_manager
        tm_ct.objects = [tex_cube]
        tm_ct.run = tm_ct.run.replace(texture_write_back=True)
        tm_ct.convert_textures(None)
        check(
            "convert_textures no-ops without a template",
            calls == [],
            f"calls={calls}",
        )
        tm_ct.convert_textures("glTF 2.0")
        check(
            "convert_textures delegates to MatConverter with the template config",
            len(calls) == 1 and calls[0][1] == "glTF 2.0" and calls[0][0],
            f"calls={calls}",
        )
        check(
            "convert_textures invalidates the material cache",
            tm_ct._cached_materials is None,
            f"cached={tm_ct._cached_materials}",
        )
        check(
            "convert_textures write-back stages no restore (permanent)",
            "convert_textures" not in tm_ct._deferred_restores,
            f"restores={list(tm_ct._deferred_restores)}",
        )

        # Texture Output = Export Copies (the default): the converter writes into
        # this run's staging dir, the images are repathed for the write, and
        # the deferred restore puts every original filepath back and removes
        # a temp staging dir. Added: 2026-08-16
        calls.clear()
        img_orig = tex_node.image.filepath
        seen = {}

        def _fake_repath(cls, materials=None, config=None, **k):
            seen["config"] = config
            tex_node.image.filepath = os.path.join(
                config["move_to_folder"], "PathScope_ORM.png"
            )
            return {}

        _mu.MatConverter.convert_materials = classmethod(_fake_repath)
        tm_st = SceneExporter().task_manager
        tm_st.objects = [tex_cube]
        tm_st.run = tm_st.run.replace(output_format="glb")  # temp staging
        tm_st.run = tm_st.run.replace(texture_write_back=False)
        tm_st.convert_textures("glTF 2.0")
        cfg = seen.get("config") or {}
        staging = cfg.get("move_to_folder")
        check(
            "convert_textures (Export Copies) runs the converter into a staging dir",
            isinstance(cfg, dict)
            and cfg.get("preset") == "glTF 2.0"
            and bool(staging)
            and os.path.isdir(staging),
            f"config={cfg}",
        )
        check(
            "convert_textures (Export Copies) repaths the export images for the write",
            tex_node.image.filepath != img_orig
            and "convert_textures" in tm_st._deferred_restores,
            f"filepath={tex_node.image.filepath}",
        )
        tm_st.run_deferred_restores()
        check(
            "convert_textures (Export Copies) restores the original paths + temp dir",
            tex_node.image.filepath == img_orig and not os.path.exists(staging),
            f"filepath={tex_node.image.filepath} staging_exists={os.path.exists(staging)}",
        )

        # A MatConverter exception must not abort the pipeline (TaskFactory
        # re-raises task exceptions): the guard defers to the paired check,
        # which gates cleanly on the actual post-task state.
        def _boom_update(cls, materials=None, config=None, **k):
            raise RuntimeError("unreadable texture")

        _mu.MatConverter.convert_materials = classmethod(_boom_update)
        tm_ct._cached_materials = ["primed"]
        try:
            tm_ct.convert_textures("glTF 2.0")
            raised = False
        except Exception:
            raised = True
        check(
            "convert_textures failure defers to the check (no raise)",
            raised is False and tm_ct._cached_materials is None,
            f"raised={raised} cached={tm_ct._cached_materials}",
        )
    finally:
        _material_records.MaterialRecords.entries = _real_entries
        _mu.MatConverter.convert_materials = _real_update

    tm_paths = SceneExporter().task_manager
    tm_paths.objects = [tex_cube]
    passed, msgs = tm_paths.check_valid_paths(True)
    check(
        "check_valid_paths ignores images outside the export materials",
        passed is True,
        f"msgs={msgs}",
    )

    # ... but a genuinely missing map on an export material still fails.
    tex_node.image.filepath = os.path.join(tex_dir, "gone.png")
    tm_paths._cached_materials = None
    passed, msgs = tm_paths.check_valid_paths(True)
    check(
        "check_valid_paths still fails on a missing EXPORT texture",
        passed is False and any("gone" in m or tex_node.image.name in m for m in msgs),
        f"msgs={msgs}",
    )

    # ---- packed + UDIM images in the texture checks (mirrors mayatk's semantics) ----------
    # Bugs: a PACKED image with a stale disk path failed check_valid_paths (and its stale
    # path is still exempt from check_path_length) even though the FBX embeds it from memory; a
    # TILED (UDIM) image was invisible to check_valid_paths entirely (get_image_records is
    # FILE-only), so a deleted tile set passed.
    reset_scene()
    bpy.ops.mesh.primitive_cube_add()
    pu_cube = bpy.context.active_object
    pu_cube.name = "PackedUdimCube"
    pu_mat = bpy.data.materials.new("PackedUdimMat")
    MatUtils.get_node_tree(pu_mat, create=True)
    pu_cube.data.materials.append(pu_mat)

    # A real PNG on disk, loaded then PACKED, then its disk copy deleted and the stored
    # path left absolute-and-stale — the embedded bytes are what ship, not the path.
    packed_src = os.path.join(tex_dir, "packed_src.png")
    gen = bpy.data.images.new("packed_gen", 4, 4)
    gen.filepath_raw = packed_src
    gen.file_format = "PNG"
    gen.save()
    bpy.data.images.remove(gen)
    packed_img = bpy.data.images.load(packed_src)
    packed_img.pack()
    os.remove(packed_src)
    packed_img.filepath = os.path.join(tex_dir, "stale_dir", "packed_src.png")
    pu_mat.node_tree.nodes.new("ShaderNodeTexImage").image = packed_img

    tm_pu = SceneExporter().task_manager
    tm_pu.objects = [pu_cube]
    passed, msgs = tm_pu.check_valid_paths(True)
    check(
        "check_valid_paths passes a PACKED image with a stale disk path",
        passed is True,
        f"msgs={msgs}",
    )
    passed, msgs = tm_pu.check_path_length(20)
    check(
        "check_path_length skips a PACKED image (ships embedded)",
        passed is True,
        f"msgs={msgs}",
    )

    # Bug: the pass that names two materials' same-named maps apart runs on every export and
    # read the maps through the optimizer's door, so "1 packed image(s) skipped — not
    # optimized" was logged with Optimize Textures off. The note is the optimizer's alone.
    tm_note = SceneExporter().task_manager
    tm_note.objects = [pu_cube]
    _note_said = []
    tm_note.logger.info = lambda message, *a, **k: _note_said.append(str(message))
    try:
        tm_note.name_textures_apart()
        check(
            "naming maps apart says nothing of what the optimizer skips",
            not any("not optimized" in m for m in _note_said),
            f"said={_note_said}",
        )
        tm_note._export_texture_sources()
        check(
            "the optimizer's own read still names the packed image it skips",
            any("packed image(s) skipped" in m and "packed_src" in m for m in _note_said),
            f"said={_note_said}",
        )
    finally:
        del tm_note.logger.info

    # An over-long path fails, and 0 ("OFF") disables the gate entirely.
    long_img = bpy.data.images.new("long_path_img", 4, 4)
    long_img.filepath = os.path.join(tex_dir, *(["d"] * 40), "long.png")
    pu_mat.node_tree.nodes.new("ShaderNodeTexImage").image = long_img
    passed, msgs = tm_pu.check_path_length(60)
    check(
        "check_path_length fails an over-long texture path",
        passed is False and any("long_path_img" in m for m in msgs),
        f"msgs={msgs}",
    )
    passed, msgs = tm_pu.check_path_length(0)
    check(
        "check_path_length OFF disables the gate",
        passed is True,
        f"msgs={msgs}",
    )
    pu_mat.node_tree.nodes.remove(
        next(n for n in pu_mat.node_tree.nodes if getattr(n, "image", None) is long_img)
    )
    bpy.data.images.remove(long_img)

    # A TILED (UDIM) image whose tile set does not exist on disk must now FAIL ...
    udim_missing = bpy.data.images.new("udim_missing", 4, 4, tiled=True)
    udim_missing.filepath = os.path.join(tex_dir, "udim_missing.<UDIM>.png")
    pu_mat.node_tree.nodes.new("ShaderNodeTexImage").image = udim_missing
    passed, msgs = tm_pu.check_valid_paths(True)
    check(
        "check_valid_paths fails a TILED image with no tiles on disk",
        passed is False and any("udim_missing" in m for m in msgs),
        f"msgs={msgs}",
    )
    # ... and pass once its first declared tile (1001) exists.
    with open(os.path.join(tex_dir, "udim_missing.1001.png"), "wb") as fh:
        fh.write(b"PNGDATA")
    passed, msgs = tm_pu.check_valid_paths(True)
    check(
        "check_valid_paths passes a TILED image whose first tile exists",
        passed is True,
        f"msgs={msgs}",
    )

    # ---- the same gates for a u#_v# set, which Blender stores as <UVTILE> (a
    # create_pbr_material build of *.u1_v1 + *.u2_v1 tiles does, measured 5.1). The
    # helpers substituted <UDIM> alone, so a valid UVTILE set read as missing and
    # its tiles were never size-probed.
    uvtile = bpy.data.images.new("uvtile_set", 4, 4, tiled=True)
    uvtile.filepath = os.path.join(tex_dir, "uvtile_set.<UVTILE>.png")
    pu_mat.node_tree.nodes.new("ShaderNodeTexImage").image = uvtile
    passed, msgs = tm_pu.check_valid_paths(True)
    check(
        "check_valid_paths fails a UVTILE image with no tiles on disk",
        passed is False and any("uvtile_set" in m for m in msgs),
        f"msgs={msgs}",
    )
    with open(os.path.join(tex_dir, "uvtile_set.u1_v1.png"), "wb") as fh:
        fh.write(b"\0" * 1024)
    passed, msgs = tm_pu.check_valid_paths(True)
    check(
        "check_valid_paths passes a UVTILE image whose first tile (u1_v1) exists",
        passed is True,
        f"msgs={msgs}",
    )
    with open(os.path.join(tex_dir, "uvtile_set.u2_v1.png"), "wb") as fh:
        fh.write(b"\0" * (2 * 1024 * 1024))  # 2 MB -- the tile that must be probed
    passed, msgs = tm_pu.check_texture_file_size(1)
    check(
        "check_texture_file_size probes the largest existing UVTILE tile",
        passed is False and any("uvtile_set.u2_v1" in m for m in msgs),
        f"msgs={msgs}",
    )
    pu_mat.node_tree.nodes.remove(
        next(n for n in pu_mat.node_tree.nodes if getattr(n, "image", None) is uvtile)
    )
    bpy.data.images.remove(uvtile)

    # ---- UDIM size gate: getsize on the raw <UDIM> token path raised OSError into a
    # silent continue, so multi-GB tile sets passed unmeasured. The largest existing
    # tile is now the probe.
    udim_big = bpy.data.images.new("udim_big", 4, 4, tiled=True)
    udim_big.filepath = os.path.join(tex_dir, "udim_big.<UDIM>.png")
    pu_mat.node_tree.nodes.new("ShaderNodeTexImage").image = udim_big
    with open(os.path.join(tex_dir, "udim_big.1001.png"), "wb") as fh:
        fh.write(b"\0" * 1024)  # 1 KB — under the gate
    with open(os.path.join(tex_dir, "udim_big.1002.png"), "wb") as fh:
        fh.write(b"\0" * (2 * 1024 * 1024))  # 2 MB — the tile that must be probed
    passed, msgs = tm_pu.check_texture_file_size(1)  # 1 MB gate
    check(
        "check_texture_file_size probes the largest existing UDIM tile",
        passed is False and any("udim_big.1002" in m for m in msgs),
        f"msgs={msgs}",
    )
    passed, msgs = tm_pu.check_texture_file_size(4)
    check(
        "UDIM tile set under the gate still passes the size check",
        passed is True,
        f"msgs={msgs}",
    )
    # The size gate is a SpinBox (int), but saved templates and direct calls can
    # still hand the limit over as text.
    passed, msgs = tm_pu.check_texture_file_size("1")
    check(
        "check_texture_file_size applies numeric text ('1') as a 1 MB gate",
        passed is False and any("udim_big.1002" in m for m in msgs),
        f"msgs={msgs}",
    )
    passed, msgs = tm_pu.check_texture_file_size("abc")
    check(
        "non-numeric size text skips the check instead of raising",
        passed is True,
        f"msgs={msgs}",
    )
    # The row is read by pythontk's one reading (ExportProfile.
    # texture_size_limit_bytes), which both exporters share: a negative limit
    # is OFF, not a gate every map fails.
    passed, msgs = tm_pu.check_texture_file_size(-1)
    check(
        "a negative size limit is OFF (ptk.ExportProfile.texture_size_limit_bytes)",
        passed is True and msgs == [],
        f"msgs={msgs}",
    )
    # The failure names the fix by the Optimize Textures dial the run used: a
    # production "Optimize" run failed this gate and read as if the pass never
    # ran -- without a ceiling it never resamples (mirrors mayatk, 2026-09-13).
    for optimize, max_size, expected in (
        (False, None, "Optimize Textures is OFF"),
        (True, None, "no size ceiling"),
        (True, 1024, "clamped to 1024 px"),
    ):
        tm_pu.run = tm_pu.run.replace(optimize_textures=optimize)
        tm_pu.run = tm_pu.run.replace(texture_max_size=max_size)
        passed, msgs = tm_pu.check_texture_file_size(1)
        check(
            f"check_texture_file_size names the remedy ({expected})",
            passed is False and any(expected in m for m in msgs),
            f"msgs={msgs}",
        )
    tm_pu.run = tm_pu.run.replace(optimize_textures=False)
    tm_pu.run = tm_pu.run.replace(texture_max_size=None)
    # A GLB-only export ships no scene map (its GLB pass re-encodes each one),
    # so the check steps aside; FBX + GLB still gates and names the FBX as the
    # carrier (mirrors mayatk, 2026-09-13).
    tm_pu.run = tm_pu.run.replace(output_format="glb")
    passed, msgs = tm_pu.check_texture_file_size(1)
    check(
        "check_texture_file_size steps aside for GLB-only output",
        passed is True and msgs == [],
        f"msgs={msgs}",
    )
    tm_pu.run = tm_pu.run.replace(output_format="fbx_glb")
    passed, msgs = tm_pu.check_texture_file_size(1)
    check(
        "check_texture_file_size names the FBX as the carrier for FBX + GLB",
        passed is False and "the FBX" in msgs[0],
        f"msgs={msgs}",
    )
    tm_pu.run = tm_pu.run.replace(output_format="fbx")

    # Drop this section's datablocks so the later embed-texture FBX writes don't
    # trip over the deliberately-stale packed/UDIM images (log noise only).
    reset_scene()
    bpy.data.materials.remove(pu_mat)
    for _img in (packed_img, udim_missing, udim_big):
        bpy.data.images.remove(_img)

    # ---- GLB-only ordering: a failed FBX→GLB conversion must NOT roll the scene-data
    # sidecar (hierarchy-diff baseline) forward — no deliverable, no record. ------------------
    reset_scene()
    bpy.ops.mesh.primitive_cube_add()
    gcube = bpy.context.active_object
    gcube.name = "GlbOrderCube"
    gcube[LightmapRecords.LIGHTMAP_INFO_PROP] = json.dumps(
        {"map": "GlbOrderCube_Lightmap.exr", "intensity": 1.0}
    )
    LightmapRecords.refresh_export_metadata()

    # ---- USD output format (mirror of mayatk) --------------------------------

    usd_dir = os.path.join(tmp, "usd_format")
    os.makedirs(usd_dir, exist_ok=True)
    bpy.ops.mesh.primitive_cube_add()
    ucube = bpy.context.active_object
    ucube.name = "UsdFormatCube"
    exp_usd = SceneExporter()
    result = exp_usd.perform_export(
        export_dir=usd_dir,
        objects=[ucube],
        output_name="usd_format.fbx",  # a typed .fbx must not leak into the name
        export_visible=True,
        tasks={"output_format": "usd"},
    )
    usd_path = exp_usd.export_path
    check(
        "usd output format writes one .usdz package, the layer under a root "
        "layer, and nothing beside it",
        result is True
        and os.path.basename(usd_path) == "usd_format.usdz"
        and os.path.isfile(usd_path)
        and ptk.UsdFile.is_usd_file(usd_path)
        and os.listdir(usd_dir) == ["usd_format.usdz"]
        and ptk.UsdFile.list_package(usd_path)[:2] == ["usd_format.usda", "usd_format.usdc"],
        f"result={result} path={usd_path} beside={os.listdir(usd_dir)}",
    )
    try:
        from pxr import Usd

        stage = Usd.Stage.Open(usd_path)
        names = {prim.GetName() for prim in stage.Traverse()}
        check(
            "usd output format: the object is a prim in the layer",
            "UsdFormatCube" in names,
            str(sorted(names)),
        )
        # A stage referencing a file receives its default prim alone: the
        # writer's flat layout (each root object, a root /_materials scope)
        # lost objects and every material through one (measured 2026-11-13).
        # The deliverable stands under one root prim named after the file.
        from pxr import UsdShade

        bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0))
        ucube_b = bpy.context.active_object
        ucube_b.name = "UsdFormatCubeB"
        for painted in (ucube, ucube_b):
            paint = bpy.data.materials.new(f"{painted.name}_paint")
            MatUtils.get_node_tree(paint, create=True)
            painted.data.materials.append(paint)
        exp_kit = SceneExporter()
        exp_kit.perform_export(
            export_dir=usd_dir,
            objects=[ucube, ucube_b],
            output_name="usd_kit",
            export_visible=True,
            tasks={"output_format": "usd"},
        )
        kit_stage = Usd.Stage.Open(exp_kit.export_path)
        placed = Usd.Stage.CreateInMemory()
        placed.DefinePrim("/placed").GetReferences().AddReference(
            exp_kit.export_path.replace("\\", "/")
        )
        placed_meshes = [p for p in placed.Traverse() if p.GetTypeName() == "Mesh"]
        check(
            "usd output format: several objects stand under one root prim named "
            "after the file, whole through a reference",
            [p.GetName() for p in kit_stage.GetPseudoRoot().GetChildren()] == ["usd_kit"]
            and str(kit_stage.GetDefaultPrim().GetPath()) == "/usd_kit"
            and len(placed_meshes) == 2
            and all(
                UsdShade.MaterialBindingAPI(m).ComputeBoundMaterial()[0]
                for m in placed_meshes
            ),
            f"{[p.GetName() for p in kit_stage.GetPseudoRoot().GetChildren()]} "
            f"meshes={len(placed_meshes)}",
        )
        ucube_b.data.materials.clear()
        ucube.data.materials.clear()
        bpy.data.objects.remove(ucube_b, do_unlink=True)
    except ImportError:
        pass

    # inert knobs are reported, and animation samples only its own span
    from blendertk.env_utils.usd import UsdUtils

    captured_usd = {}

    def _fake_usd_export(
        filepath=None, objects=None, selection_only=True, frame_range=None, **opts
    ):
        from pxr import Sdf

        captured_usd["frame_range"] = frame_range
        captured_usd["opts"] = dict(opts)
        Sdf.Layer.CreateNew(filepath).Save()  # the layer the package is made of
        return filepath

    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, 100
    ucube.keyframe_insert("location", frame=5)
    ucube.location.z += 1
    ucube.keyframe_insert("location", frame=12)
    orig_usd = UsdUtils.export
    UsdUtils.export = staticmethod(_fake_usd_export)
    try:
        exp_usd2 = SceneExporter()
        exp_usd2.perform_export(
            export_dir=usd_dir,
            objects=[ucube],
            output_name="usd_anim",
            export_visible=True,
            preset_file="game_asset",
            tasks={"output_format": "usd", "set_bake_animation_range": True},
        )
    finally:
        UsdUtils.export = orig_usd
        ucube.animation_data_clear()
    check(
        "usd output format samples only the animated span",
        tuple(captured_usd.get("frame_range") or ()) == (5, 12)
        and captured_usd["opts"].get("export_animation") is True
        and captured_usd["opts"].get("generate_preview_surface") is True,
        str(captured_usd),
    )

    # No layer write ships a carrier (UsdUtils.export leaves every one out,
    # tests/test_usd.py): the writer forces nothing for one (2026-12-04: it
    # forced export_custom_properties so the carrier rode as userProperties
    # nothing read). Its records ride the package's root layer instead
    # (tests/test_scene_exporter_dependencies.py).
    from blendertk.node_utils.data_nodes import DataNodes as _UsdDataNodes

    usd_carrier_existed = _UsdDataNodes.get_export_node(create=False) is not None
    usd_carrier_copy = _UsdDataNodes.ensure_export()
    captured_usd.clear()
    UsdUtils.export = staticmethod(_fake_usd_export)
    try:
        SceneExporter()._write_usd(
            os.path.join(usd_dir, "usd_carrier_copy.usdz"), [usd_carrier_copy]
        )
    finally:
        UsdUtils.export = orig_usd
        if not usd_carrier_existed:
            bpy.data.objects.remove(usd_carrier_copy, do_unlink=True)
    check(
        "usd output format forces no custom properties for a carrier",
        "export_custom_properties" not in (captured_usd.get("opts") or {}),
        str(captured_usd),
    )

    glb_dir = os.path.join(tmp, "glb_order")
    os.makedirs(glb_dir, exist_ok=True)
    exp8 = SceneExporter()
    # Deterministic conversion failure (ptk.MeshConvert is environment-dependent).
    exp8.task_manager.create_glb = lambda fbx_path=None, announce=True: None
    result = exp8.perform_export(
        export_dir=glb_dir,
        objects=[gcube],
        output_name="glb_order_fail",
        export_visible=True,
        tasks={"export_data_node": True, "output_format": "glb"},
    )
    check(
        "glb-only export reports failure when the conversion produces no file",
        result is False
        and not os.path.exists(os.path.join(glb_dir, "glb_order_fail.glb")),
        f"result={result}",
    )
    check(
        "failed glb-only conversion leaves NO scene-data sidecar",
        SceneDataSidecar.read_manifest(os.path.join(glb_dir, "glb_order_fail.fbx"))
        is None,
    )

    # ... and with a working conversion the deliverable lands AND the sidecar is written.
    def _fake_glb(fbx_path=None, announce=True):
        p = os.path.splitext(fbx_path)[0] + ".glb"
        with open(p, "wb") as fh:
            fh.write(b"GLBDATA")
        return p

    exp9 = SceneExporter()
    exp9.task_manager.create_glb = _fake_glb
    import io as _io

    _panel_text = _io.StringIO()
    _panel = _std_logging.StreamHandler(_panel_text)
    exp9.logger.addHandler(_panel)
    result = exp9.perform_export(
        export_dir=glb_dir,
        objects=[gcube],
        output_name="glb_order_ok",
        export_visible=True,
        tasks={"export_data_node": True, "output_format": "glb"},
    )
    check(
        "glb-only export succeeds once the conversion yields a file",
        result is True and os.path.isfile(os.path.join(glb_dir, "glb_order_ok.glb")),
        f"result={result}",
    )
    check(
        "sidecar IS written once the glb deliverable is confirmed",
        "GlbOrderCube"
        in (
            SceneDataSidecar.read_manifest(os.path.join(glb_dir, "glb_order_ok.fbx"))
            or set()
        ),
    )
    exp9.logger.removeHandler(_panel)
    # The run's last line opens the shipped GLB in the WebXR preview, through
    # the panel's dispatcher (mirror of mayatk's). Added: 2026-10-14
    import html as _html
    import re
    from types import SimpleNamespace as _NS
    from unittest import mock as _mock
    from urllib.parse import urlsplit as _urlsplit

    from blendertk.env_utils.webxr_preview import WebXrPreview as _WebXr
    from blendertk.ui_utils._ui_utils import UiUtils as _UiUtils
    from blendertk.ui_utils.blender_ui_handler import BlenderUiHandler as _Handler

    _Handler.wire_log_links()  # as the UI wires the panel's links
    _last = _panel_text.getvalue().strip().splitlines()[-1]
    _href = re.search(r'href="(action://preview[^"]+)"', _last)
    check("a GLB export ends with an Open in WebXR link", _href is not None, _last)
    if _href:
        _parts = _urlsplit(_html.unescape(_href.group(1)))
        _url = _NS(
            scheme=lambda: _parts.scheme,
            host=lambda: _parts.netloc,
            query=lambda: _parts.query,
        )
        with _mock.patch.object(_WebXr, "preview_file", return_value=True) as _shown:
            _handled = _UiUtils.dispatch_log_link(_url)
        check(
            "clicking it shows that GLB in the WebXR preview",
            _handled
            and os.path.normcase(_shown.call_args.args[0])
            == os.path.normcase(os.path.join(glb_dir, "glb_order_ok.glb")),
            f"{_shown.call_args}",
        )

    # ---- FBX+GLB: the sidecar must be the LAST step ------------------------------------
    # glb-only ordering is covered above; this is the mode that was actually wrong -- the
    # sidecar was written BEFORE the conversion, so nothing it recorded could describe the
    # GLB that shipped. Mirror of mayatk's TestSidecarWriteOrdering.
    order = []

    def _ordered_glb(fbx_path=None, announce=True):
        order.append("glb")
        p = os.path.splitext(fbx_path or "")[0] + ".glb" if fbx_path else None
        if p:
            with open(p, "wb") as fh:
                fh.write(b"GLBDATA")
        return p

    both_dir = os.path.join(tmp, "fbx_glb_order")
    os.makedirs(both_dir, exist_ok=True)
    exp10 = SceneExporter()
    exp10.task_manager.create_glb = _ordered_glb
    _real_sidecar = exp10.task_manager.write_scene_data_sidecar

    def _ordered_sidecar(**kwargs):
        order.append("sidecar")
        return _real_sidecar(**kwargs)

    exp10.task_manager.write_scene_data_sidecar = _ordered_sidecar
    result = exp10.perform_export(
        export_dir=both_dir,
        objects=[gcube],
        output_name="both_order",
        export_visible=True,
        tasks={"export_data_node": True, "output_format": "fbx_glb"},
    )
    check(
        "fbx+glb writes the sidecar AFTER the glb, so it can describe the deliverable",
        result is True and order == ["glb", "sidecar"],
        f"result={result} order={order}",
    )

    # A failed conversion must not cost the FBX its sidecar: the FBX still shipped, and
    # _create_glb never raises (every failure path inside it logs and returns None), which
    # is what makes writing the sidecar after it safe.
    fail_dir = os.path.join(tmp, "fbx_glb_fail")
    os.makedirs(fail_dir, exist_ok=True)
    exp11 = SceneExporter()
    exp11.task_manager.create_glb = lambda fbx_path=None, announce=True: None
    result = exp11.perform_export(
        export_dir=fail_dir,
        objects=[gcube],
        output_name="both_fail",
        export_visible=True,
        tasks={"export_data_node": True, "output_format": "fbx_glb"},
    )
    check(
        "a failed glb still leaves the fbx's sidecar written",
        result is True
        and SceneDataSidecar.read_manifest(os.path.join(fail_dir, "both_fail.fbx"))
        is not None,
        f"result={result}",
    )

    # A GLB the output folder takes in no form (neither placed nor parked beside it)
    # stays in the stage, which the run then keeps: the log names it as kept there, so
    # the stage's cleanup must not delete it. Added: 2026-10-10.
    from unittest import mock as _glb_mock

    kept_dir = os.path.join(tmp, "fbx_glb_kept")
    os.makedirs(kept_dir, exist_ok=True)
    exp12 = SceneExporter()
    _staged_glbs = []

    def _staged_glb(fbx_path=None, announce=True):
        path = os.path.splitext(fbx_path)[0] + ".glb"
        with open(path, "wb") as fh:
            fh.write(b"GLBDATA")
        _staged_glbs.append(path)
        return path

    exp12.task_manager.create_glb = _staged_glb
    _real_deliver = ptk.FileUtils.deliver_file

    def _refuse_glb(staged, destination):
        if destination.lower().endswith(".glb"):
            return staged, "held open (test)"
        return _real_deliver(staged, destination)

    with _glb_mock.patch.object(ptk.FileUtils, "deliver_file", side_effect=_refuse_glb):
        result = exp12.perform_export(
            export_dir=kept_dir,
            objects=[gcube],
            output_name="both_kept",
            export_visible=True,
            tasks={"export_data_node": True, "output_format": "fbx_glb"},
        )
    check(
        "a glb the output folder refuses whole stays in the stage it is named in",
        result is True
        and os.path.isfile(os.path.join(kept_dir, "both_kept.fbx"))
        and len(_staged_glbs) == 1
        and os.path.isfile(_staged_glbs[0]),
        f"result={result} staged={_staged_glbs}",
    )
    for _glb in _staged_glbs:
        shutil.rmtree(os.path.dirname(_glb), ignore_errors=True)

    # An fbx_glb run end to end: its FBX keeps the native lights and the
    # cameras; its GLB carries each light as its statement's punctual light
    # (candela, glTF's own), naming none as left out, and keeps the cameras
    # (the viewer's start view and highlight eye read them; scene_data_design
    # phase 3). Bug: the FBX dropped its lights for its GLB's sake. Fixed:
    # 2026-12-05. Changed: 2026-12-08 (the GLB carried no light).
    if ptk.MeshConvert.resolve_binary(required=False, auto_install=False):
        lit_dir = os.path.join(tmp, "fbx_glb_lit")
        os.makedirs(lit_dir, exist_ok=True)
        _lamp = bpy.data.objects.new("GLB_Lamp", bpy.data.lights.new("GLB_Lamp", "POINT"))
        _eye = bpy.data.objects.new("GLB_Eye", bpy.data.cameras.new("GLB_Eye"))
        for _o in (_lamp, _eye):
            bpy.context.collection.objects.link(_o)
        _lamp.location = (2.0, -2.0, 3.0)
        _eye.location = (0.0, -6.0, 1.5)
        exp13 = SceneExporter()
        _lit_text = _io.StringIO()
        _lit_panel = _std_logging.StreamHandler(_lit_text)
        exp13.logger.addHandler(_lit_panel)
        try:
            result = exp13.perform_export(
                export_dir=lit_dir,
                objects=[gcube, _lamp, _eye],
                preset_file="default",  # Blender's own: lights and cameras on
                output_name="both_lit",
                export_visible=True,
                tasks={"export_data_node": True, "output_format": "fbx_glb"},
            )
        finally:
            exp13.logger.removeHandler(_lit_panel)
        _lit_fbx = os.path.join(lit_dir, "both_lit.fbx")
        _lit_glb = os.path.join(lit_dir, "both_lit.glb")
        _kinds = {}
        if os.path.isfile(_lit_fbx):
            for _rec in ptk.FbxFile.load(_lit_fbx, raw_payloads=False).iter_objects():
                _props = _rec["props"]
                if _rec["name"] == "Model" and len(_props) > 2:
                    _kinds[ptk.FbxFile.display_name(_props[1])] = _props[2]
        check(
            "an fbx_glb run's FBX keeps its native light and camera",
            result is True
            and _kinds.get("GLB_Lamp") == b"Light"
            and _kinds.get("GLB_Eye") == b"Camera",
            f"result={result} models={_kinds}",
        )
        _lit_gltf = {}
        if os.path.isfile(_lit_glb):
            with ptk.MeshConvert.open_glb(_lit_glb) as _edit:
                _lit_gltf = json.loads(json.dumps(_edit.gltf))
        _carried = [
            n.get("name")
            for n in _lit_gltf.get("nodes") or []
            if "KHR_lights_punctual" in (n.get("extensions") or {})
        ]
        from blendertk.light_utils.light_statements import LightStatements as _LitStatements

        _lit_want = ptk.LightStatement.punctual(_LitStatements.read([_lamp])[0][0][1])
        _lit_lights = (
            (_lit_gltf.get("extensions") or {}).get("KHR_lights_punctual") or {}
        ).get("lights") or [{}]
        check(
            "...its GLB carries the light as its statement states it, in candela",
            _carried == ["GLB_Lamp_light"]
            and _lit_lights[0].get("type") == _lit_want["type"]
            and abs(_lit_lights[0].get("intensity", 0.0) / _lit_want["intensity"] - 1.0) < 1e-4,
            f"carried={_carried} light={_lit_lights[0]} want={_lit_want}",
        )
        _named = [line for line in _lit_text.getvalue().splitlines() if "GLB: no light for" in line]
        check("...and names no light as left out", not _named, f"{_named}")
        _cam_nodes = [
            n.get("name") for n in _lit_gltf.get("nodes") or [] if "camera" in n
        ]
        check(
            "...and keeps the camera the viewer starts from",
            bool(_lit_gltf.get("cameras")) and "GLB_Eye" in _cam_nodes,
            f"cameras={_lit_gltf.get('cameras')} nodes={_cam_nodes}",
        )
        # The same run with no preset: lights and cameras follow the preset's
        # object types, and the built-in defaults (as game_asset) leave both
        # out, so neither file carries either. Pinned: 2026-12-05.
        bare_dir = os.path.join(tmp, "fbx_glb_bare")
        os.makedirs(bare_dir, exist_ok=True)
        result = SceneExporter().perform_export(
            export_dir=bare_dir,
            objects=[gcube, _lamp, _eye],
            output_name="both_bare",
            export_visible=True,
            tasks={"export_data_node": True, "output_format": "fbx_glb"},
        )
        _bare_fbx = os.path.join(bare_dir, "both_bare.fbx")
        _bare_kinds = {}
        if os.path.isfile(_bare_fbx):
            for _rec in ptk.FbxFile.load(_bare_fbx, raw_payloads=False).iter_objects():
                _props = _rec["props"]
                if _rec["name"] == "Model" and len(_props) > 2:
                    _bare_kinds[ptk.FbxFile.display_name(_props[1])] = _props[2]
        _bare_gltf = {}
        if os.path.isfile(os.path.join(bare_dir, "both_bare.glb")):
            with ptk.MeshConvert.open_glb(os.path.join(bare_dir, "both_bare.glb")) as _edit:
                _bare_gltf = json.loads(json.dumps(_edit.gltf))
        check(
            "an fbx_glb run with no preset ships no light or camera: the defaults' object types leave both out",
            result is True
            and set(_bare_kinds) >= {gcube.name}
            and not {"GLB_Lamp", "GLB_Eye"} & set(_bare_kinds)
            and bool(_bare_gltf)
            and not _bare_gltf.get("cameras")
            and "KHR_lights_punctual" not in (_bare_gltf.get("extensionsUsed") or []),
            f"result={result} models={_bare_kinds} cameras={_bare_gltf.get('cameras')}",
        )
        for _o in (_lamp, _eye):
            _data = _o.data
            bpy.data.objects.remove(_o, do_unlink=True)
            if isinstance(_data, bpy.types.Light):
                bpy.data.lights.remove(_data)
            else:
                bpy.data.cameras.remove(_data)

    # ---- Check scheduling: CHECK_DEPENDENCIES hoists each check above the tasks it does
    # not read (pythontk TaskFactory._schedule), so a failing gate aborts BEFORE the
    # texture and animation phases run. blendertk declared no map until 2026-09-13, so
    # every check ran after the whole pipeline. Mirror of mayatk's TestCheckScheduling.
    from unittest import mock as _sched_mock
    from blendertk.env_utils.scene_exporter.task_manager import TaskManager as _TM

    _sched_tm = SceneExporter().task_manager
    _sched_checks = {
        n for n in dir(_TM) if n.startswith("check_") and n != "check_definitions"
    }
    check(
        "every check declares what it reads (an undeclared one runs after EVERY task)",
        not (_sched_checks - set(_TM.CHECK_DEPENDENCIES)),
        f"undeclared={sorted(_sched_checks - set(_TM.CHECK_DEPENDENCIES))}",
    )
    check(
        "no entry names a check that does not exist",
        all(hasattr(_TM, n) for n in _TM.CHECK_DEPENDENCIES),
        f"{[n for n in _TM.CHECK_DEPENDENCIES if not hasattr(_TM, n)]}",
    )
    _sched_bad = {
        c: [t for t in ts if t not in _TM.TASK_ORDER]
        for c, ts in _TM.CHECK_DEPENDENCIES.items()
    }
    check(
        "every dependency names a TASK_ORDER task (an unknown name hoists to the front)",
        not any(_sched_bad.values()),
        f"{ {k: v for k, v in _sched_bad.items() if v} }",
    )
    _sched_tasks = {n: True for n in _TM.TASK_ORDER}
    _sched_order = list(
        _sched_tm._schedule(
            _sched_tasks, {"check_referenced_objects": True, "check_valid_paths": True}
        )
    )
    check(
        "a scene-wide check is decided before the scene is touched",
        _sched_order[0] == "check_referenced_objects",
        f"{_sched_order[:3]}",
    )
    _sched_after = _sched_order[_sched_order.index("check_valid_paths") :]
    check(
        "a path check is decided before the animation phase",
        all(
            t in _sched_after
            for t in ("smart_bake", "optimize_keys", "tie_all_keyframes")
        ),
        f"{_sched_order}",
    )
    check(
        "TASK_ORDER is never reordered by scheduling",
        [
            n
            for n in _sched_tm._schedule(
                _sched_tasks, {n: True for n in _TM.CHECK_DEPENDENCIES}
            )
            if n in _sched_tasks
        ]
        == list(_TM.TASK_ORDER),
    )
    _sched_ran = []
    with (
        _sched_mock.patch.object(
            _TM,
            "reassign_duplicate_materials",
            lambda self_tm: _sched_ran.append("reassign"),
        ),
        _sched_mock.patch.object(
            _TM, "smart_bake", lambda self_tm: _sched_ran.append("bake")
        ),
        _sched_mock.patch.object(
            _TM,
            "check_referenced_objects",
            lambda self_tm: (_sched_ran.append("check"), (False, ["a library link"]))[
                1
            ],
        ),
    ):
        _sched_passed = _sched_tm.run_tasks(
            {
                "reassign_duplicate_materials": True,
                "smart_bake": True,
                "check_referenced_objects": True,
            }
        )
    check(
        "a failing early check never reaches the costly tasks",
        _sched_passed is False and _sched_ran == ["check"],
        f"ran={_sched_ran}",
    )

    # ---- Shared tables + declared parity gaps (2026-09-13) ----------------------------
    # TASK_ORDER / CHECK_DEPENDENCIES are ptk.ExportProfile's, scoped to this class by
    # its decorator; what is scoped away is PARITY_GAPS, pinned here so porting a name
    # means deleting its entry and a task mayatk adds shows up as an undeclared gap.
    _gaps = ptk.ExportProfile.unimplemented(_TM)
    check(
        "the scoped tables' gap is exactly the declared PARITY_GAPS",
        set(_gaps["tasks"] + _gaps["checks"]) == set(_TM.PARITY_GAPS),
        f"derived={_gaps} declared={sorted(_TM.PARITY_GAPS)}",
    )
    check(
        "TASK_ORDER is the shared order minus the gaps",
        _TM.TASK_ORDER
        == [t for t in ptk.ExportProfile.TASK_ORDER if t not in _TM.PARITY_GAPS],
        f"{_TM.TASK_ORDER}",
    )
    check(
        "check_output_writable is ported and decided before the first task",
        callable(getattr(_TM, "check_output_writable", None))
        and _TM.CHECK_DEPENDENCIES.get("check_output_writable") == ()
        and list(_sched_tm._schedule(_sched_tasks, {"check_output_writable": True}))[0]
        == "check_output_writable",
    )
    _ow_tm = SceneExporter().task_manager
    _ow_tm.begin_run(
        ptk.ExportRun(export_path=os.path.join(tmp, "ow.fbx"), output_format="fbx_glb")
    )
    check(
        "check_output_writable passes on destinations that do not exist yet",
        _ow_tm.check_output_writable() == (True, [])
        and _ow_tm._deliverable_paths()
        == [os.path.join(tmp, "ow.fbx"), os.path.join(tmp, "ow.glb")],
        f"{_ow_tm._deliverable_paths()}",
    )
    # REGRESSION (2026-10-19): only a held FILE failed the check, so an existing
    # folder this user cannot write to passed it and the run failed at the write.
    # A real ACL denial (a folder's read-only attribute stops no write on
    # Windows), lifted before the folder goes. Mirror of mayatk's
    # test_fails_when_the_destination_folder_is_not_writable.
    if os.name == "nt":
        import getpass as _getpass
        import subprocess as _subprocess

        _deny_dir = tempfile.mkdtemp(prefix="btk_scnexp_denied_")
        _deny_user = _getpass.getuser()
        _denied = (
            _subprocess.run(
                ["icacls", _deny_dir, "/deny", f"{_deny_user}:(W)"],
                capture_output=True,
            ).returncode
            == 0
        )
        try:
            _ow_tm.begin_run(
                ptk.ExportRun(
                    export_path=os.path.join(_deny_dir, "ow.fbx"),
                    output_format="fbx_glb",
                )
            )
            _dn_status, _dn_msgs = _ow_tm.check_output_writable()
        finally:
            _subprocess.run(
                ["icacls", _deny_dir, "/remove:d", _deny_user], capture_output=True
            )
            shutil.rmtree(_deny_dir, ignore_errors=True)
        check(
            "check_output_writable fails on a folder this user cannot write",
            _denied
            and not _dn_status
            and any("the folder is not writable" in m for m in _dn_msgs)
            and any("ow.glb" in m for m in _dn_msgs),
            f"denied={_denied} {_dn_msgs}",
        )

    # ---- _live_objects: a removed datablock never poisons a bulk read -----------------
    _lo_tm = SceneExporter().task_manager
    _lo_mesh = bpy.data.meshes.new("LiveMesh")
    _lo_obj = bpy.data.objects.new("LiveObj", _lo_mesh)
    _lo_keep = bpy.data.objects.new("KeepObj", bpy.data.meshes.new("KeepMesh"))
    _lo_tm.objects = [_lo_obj, _lo_keep]
    bpy.data.objects.remove(_lo_obj, do_unlink=True)
    check(
        "_live_objects drops a removed object and the material read survives",
        [o.name for o in _lo_tm._live_objects()] == ["KeepObj"]
        and _lo_tm._get_all_materials() == [],
    )
    bpy.data.objects.remove(_lo_keep, do_unlink=True)

    # ---- exclude_hdr: a real filter (was a documented no-op) --------------------------
    _hdr_tm = SceneExporter().task_manager
    _hdr_light_data = bpy.data.lights.new("HdrSun", type="SUN")
    MatUtils.get_node_tree(_hdr_light_data, create=True)
    _hdr_light_data.node_tree.nodes.new("ShaderNodeTexEnvironment")
    _hdr_light = bpy.data.objects.new("HdrSun", _hdr_light_data)
    _plain_light = bpy.data.objects.new(
        "PlainSun", bpy.data.lights.new("PlainSun", type="SUN")
    )
    _dome_mat = bpy.data.materials.new("HdrDome")
    MatUtils.get_node_tree(_dome_mat, create=True)
    _dome_mat.node_tree.nodes.new("ShaderNodeTexEnvironment")
    _dome = bpy.data.objects.new("HdrDome", bpy.data.meshes.new("HdrDomeMesh"))
    _dome.data.materials.append(_dome_mat)
    _prop = bpy.data.objects.new("Prop", bpy.data.meshes.new("PropMesh"))
    _prop.data.materials.append(bpy.data.materials.new("PlainMat"))
    _hdr_tm.objects = [_hdr_light, _plain_light, _dome, _prop]
    _hdr_tm.exclude_hdr()
    check(
        "exclude_hdr drops the environment-textured light and the HDR dome only",
        [o.name for o in _hdr_tm.objects] == ["PlainSun", "Prop"],
        f"{[o.name for o in _hdr_tm.objects]}",
    )
    # The exclude_hdr(enabled) form (deprecated 2026-09-15) was retired
    # 2026-09-21: the task takes nothing, like mayatk's, and the dispatcher
    # gates it on its checkbox (TaskFactory._task_is_disabled counts positional
    # parameters).
    _hdr_tm.objects = [_hdr_light, _plain_light, _dome, _prop]
    _refused = []
    for _args, _kwargs in (((False,), {}), ((), {"enabled": False})):
        try:
            _hdr_tm.exclude_hdr(*_args, **_kwargs)
        except TypeError:
            _refused.append(True)
    check(
        "the retired exclude_hdr(enabled) forms are refused and strip nothing",
        _refused == [True, True]
        and [o.name for o in _hdr_tm.objects]
        == ["HdrSun", "PlainSun", "HdrDome", "Prop"],
        f"refused={_refused} objects={[o.name for o in _hdr_tm.objects]}",
    )
    check(
        "the dispatcher still gates Exclude HDR on its checkbox",
        _hdr_tm._task_is_disabled(_hdr_tm.exclude_hdr, False)
        and not _hdr_tm._task_is_disabled(_hdr_tm.exclude_hdr, True),
    )
    # The Visible scope holds a visible mesh dome, which is why the panel keeps
    # Exclude HDR on screen there (mayatk hides it: its sky dome is a light).
    from blendertk.display_utils._display_utils import DisplayUtils

    bpy.context.scene.collection.objects.link(_dome)
    _visible = DisplayUtils.get_visible_geometry()
    _hdr_tm.objects = list(_visible)
    _hdr_tm.exclude_hdr()
    check(
        "the Visible scope can hold an HDR dome, and exclude_hdr strips it there",
        _dome in _visible and _dome not in _hdr_tm.objects,
        f"visible={[o.name for o in _visible]}",
    )
    for _o in (_hdr_light, _plain_light, _dome, _prop):
        bpy.data.objects.remove(_o, do_unlink=True)

    # ---- LODs: every export reads the LOD groups (mirror of mayatk's) ----------
    # A group is an object whose children are named <base>_LOD0..n (Blender has no
    # LOD node); As Authored ships each as one, Most Detailed Only leaves the
    # lower levels out of the written file and never the scene. Added: 2026-11-10
    import bmesh as _ld_bmesh

    def _ld_mesh(name, segments, parent=None):
        me = bpy.data.meshes.new(name + "Mesh")
        bm = _ld_bmesh.new()
        _ld_bmesh.ops.create_uvsphere(bm, u_segments=segments, v_segments=segments, radius=1.0)
        bm.to_mesh(me)
        bm.free()
        ob = bpy.data.objects.new(name, me)
        bpy.context.scene.collection.objects.link(ob)
        ob.parent = parent
        return ob

    _ld_group = bpy.data.objects.new("chair", None)
    bpy.context.scene.collection.objects.link(_ld_group)
    _ld_levels = [_ld_mesh(f"chair_LOD{i}", 24 >> i, _ld_group) for i in range(3)]
    _ld_lamp = _ld_mesh("lamp", 8)
    _ld_spec = SceneExporter().task_manager.task_definitions.get("lods", {})
    check(
        "the LODs row is a settings combo over ExportProfile.LOD_OPTIONS; the retired check is gone",
        _ld_spec.get("panel") == "settings"
        and _ld_spec.get("add") == ptk.ExportProfile.LOD_OPTIONS
        and "check_geometry_lod_suffix" not in SceneExporter().task_manager.check_definitions
        and "prepare_lods" in SceneExporter().task_manager.TASK_ORDER,
    )
    _ld_tm = SceneExporter().task_manager
    _ld_tm.objects = [_ld_group, *_ld_levels, _ld_lamp]
    _ld_tm.prepare_lods("lod0")
    check(
        "Most Detailed Only takes the lower levels out of the export set",
        sorted(o.name for o in _ld_tm.objects) == ["chair", "chair_LOD0", "lamp"]
        and _ld_tm._lod_plan["drop"] == ["|chair|chair_LOD1", "|chair|chair_LOD2"],
        f"{sorted(o.name for o in _ld_tm.objects)} plan={_ld_tm._lod_plan}",
    )
    _ld_plain = SceneExporter().task_manager
    _ld_plain.objects = [_ld_lamp]
    _ld_plain.prepare_lods("lod0")
    check(
        "a set with no level-named object plans nothing (the cheap gate)",
        _ld_plain._lod_plan is None,
    )
    _ld_dir = os.path.join(tmp, "lods")
    os.makedirs(_ld_dir, exist_ok=True)
    _ld_models = {}
    for _ld_label, _ld_tasks in (("authored", {}), ("lod0", {"lods": "lod0"})):
        _ld_exp = SceneExporter()
        _ld_ok = _ld_exp.perform_export(
            export_dir=_ld_dir,
            objects=[_ld_group, *_ld_levels, _ld_lamp],
            output_name=f"lods_{_ld_label}",
            tasks=_ld_tasks,
        )
        _ld_path = os.path.join(_ld_dir, f"lods_{_ld_label}.fbx")
        _ld_models[_ld_label] = (
            set(ptk.FbxFile.load(_ld_path, raw_payloads=False).object_names("Model"))
            if _ld_ok and os.path.exists(_ld_path)
            else None
        )
    _ld_authored_attrs = []
    _ld_authored_path = os.path.join(_ld_dir, "lods_authored.fbx")
    if os.path.exists(_ld_authored_path):
        _ld_authored_attrs = [
            r["props"][2]
            for r in ptk.FbxFile.load(_ld_authored_path, raw_payloads=False).iter_objects()
            if r["name"] == "NodeAttribute" and len(r["props"]) > 2
        ]
    check(
        "As Authored states the group as an FbxLODGroup (Unreal, Maya) and the scene keeps no fbx_type",
        any(a in (b"LodGroup", "LodGroup") for a in _ld_authored_attrs)
        and "fbx_type" not in _ld_group.keys(),
        f"attrs={_ld_authored_attrs} keys={list(_ld_group.keys())}",
    )
    check(
        "As Authored ships every level; Most Detailed Only ships LOD0 and leaves the scene",
        _ld_models["authored"] is not None
        and {"chair", "chair_LOD0", "chair_LOD1", "chair_LOD2", "lamp"} <= _ld_models["authored"]
        and _ld_models["lod0"] is not None
        and {"chair", "chair_LOD0", "lamp"} <= _ld_models["lod0"]
        and not ({"chair_LOD1", "chair_LOD2"} & _ld_models["lod0"])
        and sorted(c.name for c in _ld_group.children) == ["chair_LOD0", "chair_LOD1", "chair_LOD2"],
        f"{ {k: sorted(v) if v else v for k, v in _ld_models.items()} }",
    )
    _ld_usd_ok = SceneExporter().perform_export(
        export_dir=_ld_dir,
        objects=[_ld_group, *_ld_levels, _ld_lamp],
        output_name="lods_usd",
        tasks={"lods": "lod0", "output_format": "usd"},
    )
    _ld_usd = [
        os.path.join(_ld_dir, f) for f in os.listdir(_ld_dir) if f.startswith("lods_usd.usd")
    ]
    _ld_usd_names = set()
    if _ld_usd_ok and _ld_usd:
        from pxr import Usd as _LdUsd

        _ld_stage = _LdUsd.Stage.Open(_ld_usd[0])
        _ld_usd_names = {p.GetName() for p in _ld_stage.Traverse()}
    check(
        "Most Detailed Only holds in a USD write too",
        {"chair_LOD0", "lamp"} <= _ld_usd_names
        and not ({"chair_LOD1", "chair_LOD2"} & _ld_usd_names),
        f"ok={_ld_usd_ok} files={_ld_usd} names={sorted(_ld_usd_names)}",
    )
    # USD As Authored: a variant set LOD, one level per variant, LOD0 selected;
    # expand_lod_variants gives a host import every level back.
    from blendertk.env_utils.usd import UsdUtils as _LdUsdUtils

    _ld_v_ok = SceneExporter().perform_export(
        export_dir=_ld_dir,
        objects=[_ld_group, *_ld_levels, _ld_lamp],
        output_name="lods_variants",
        tasks={"output_format": "usd"},
    )
    _ld_v_files = [os.path.join(_ld_dir, f) for f in os.listdir(_ld_dir) if f.startswith("lods_variants.usd")]
    _ld_v = {}
    if _ld_v_ok and _ld_v_files:
        from pxr import Usd as _LdUsd2

        _ld_vstage = _LdUsd2.Stage.Open(_ld_v_files[0])
        _ld_chair = next((p for p in _ld_vstage.Traverse() if p.GetName() == "chair"), None)
        if _ld_chair is not None:
            _ld_vset = _ld_chair.GetVariantSets().GetVariantSet("LOD")
            _ld_v["names"] = list(_ld_vset.GetVariantNames())
            _ld_v["selected"] = _ld_vset.GetVariantSelection()
            _ld_v["children"] = [c.GetName() for c in _ld_chair.GetChildren()]
        _ld_flat_path = ptk.UsdLayers.expand_lod_variants(_ld_v_files[0], os.path.join(_ld_dir, "lods_flat.usda"))
        _ld_flat = _LdUsd2.Stage.Open(_ld_flat_path) if _ld_flat_path else None
        _ld_fchair = next((p for p in _ld_flat.Traverse() if p.GetName() == "chair"), None) if _ld_flat else None
        _ld_v["expanded"] = sorted(c.GetName() for c in _ld_fchair.GetChildren()) if _ld_fchair else None
        _ld_before = set(bpy.data.objects)
        _LdUsdUtils.import_scene(_ld_v_files[0])
        _ld_new = [o for o in bpy.data.objects if o not in _ld_before]
        _ld_v["imported"] = sorted(o.name.split(".")[0] for o in _ld_new if o.name.split(".")[0].startswith("chair_LOD"))
        for _o in _ld_new:
            bpy.data.objects.remove(_o, do_unlink=True)
    check(
        "USD As Authored states a LOD variant set (LOD0 selected) and expands back",
        _ld_v.get("names") == ["LOD0", "LOD1", "LOD2"]
        and _ld_v.get("selected") == "LOD0"
        and _ld_v.get("children") == ["chair_LOD0"]
        and _ld_v.get("expanded") == ["chair_LOD0", "chair_LOD1", "chair_LOD2"]
        and _ld_v.get("imported") == ["chair_LOD0", "chair_LOD1", "chair_LOD2"],
        f"ok={_ld_v_ok} files={_ld_v_files} found={_ld_v}",
    )

    # The lods record rides the FBX's carrier (Unity merges level-named meshes onto
    # the root and drops thresholds), its heights the group Empty's lod_heights.
    import json as _ld_json

    _ld_group["lod_heights"] = [0.6, 0.3, 0.0]
    _ld_rec_ok = SceneExporter().perform_export(
        export_dir=_ld_dir,
        objects=[_ld_group, *_ld_levels, _ld_lamp],
        output_name="lods_record",
        tasks={"export_data_node": True},
    )
    _ld_rec_path = os.path.join(_ld_dir, "lods_record.fbx")
    _ld_stored = []
    if _ld_rec_ok and os.path.exists(_ld_rec_path):
        _ld_stored = [v for v in ptk.FbxFile.load(_ld_rec_path, raw_payloads=False).user_properties("lods") if v]
    _ld_payload = _ld_json.loads(_ld_stored[0].decode() if isinstance(_ld_stored[0], bytes) else _ld_stored[0]) if _ld_stored else None
    check(
        "the FBX carries the lods record with the group's heights",
        _ld_payload is not None
        and ptk.SceneRecords.LODS.without_ids(_ld_payload).get("groups") == [
            {"name": "chair", "levels": ["chair_LOD0", "chair_LOD1", "chair_LOD2"], "heights": [0.6, 0.3, 0.0]}
        ],
        f"{_ld_payload}",
    )
    # Blender's writer types the Empty a LodGroup and states no thresholds, so
    # every reader of the attribute (Maya, Unreal, the FBX-to-GLB pass) used
    # its own defaults; the write now states the group's heights (end-to-end
    # run, 2026-11-10).
    check(
        "the FBX's LodGroup states the group's own switch heights",
        _ld_rec_ok and ptk.FbxMedia.lod_heights(_ld_rec_path) == {"chair": [0.6, 0.3, 0.0]},
        f"{ptk.FbxMedia.lod_heights(_ld_rec_path) if os.path.exists(_ld_rec_path) else None}",
    )
    # ...and an import reads them back: Blender's importer drops the LodGroup's
    # thresholds, so a group from another DCC's FBX (no lod_heights property:
    # dropped here) re-exported at the default ladder (2026-11-10 end-to-end run).
    from blendertk.env_utils.fbx_utils import FbxUtils as _LdFbxUtils

    _ld_foreign = os.path.join(_ld_dir, "lods_foreign.fbx")
    if _ld_rec_ok:
        shutil.copyfile(_ld_rec_path, _ld_foreign)
        ptk.FbxMedia.drop_redundant_properties(_ld_foreign, markers=["lod_heights"])
    _ld_back = _LdFbxUtils.import_fbx(_ld_foreign, stash=False) if _ld_rec_ok else []
    _ld_back_group = next((o for o in _ld_back if o.type == "EMPTY" and o.name.startswith("chair")), None)
    check(
        "an FBX import gives each LOD group its file's switch heights",
        _ld_back_group is not None
        and [round(h, 6) for h in _ld_back_group.get("lod_heights", [])] == [0.6, 0.3, 0.0],
        f"{[(o.name, dict(o.items())) for o in _ld_back if o.type == 'EMPTY']}",
    )
    for _o in _ld_back:
        bpy.data.objects.remove(_o, do_unlink=True)
    del _ld_group["lod_heights"]
    # The panel's Visible scope lists meshes alone (objects_to_export), and
    # Blender's writer parents a child whose parent it is not handed to the
    # root: the group Empty joins the export set, or the file holds no group
    # (2026-11-10 review).
    _ld_group["lod_heights"] = [0.6, 0.3, 0.0]
    _ld_vis_exp = SceneExporter()
    _ld_vis_ok = _ld_vis_exp.perform_export(
        export_dir=_ld_dir,
        objects=lambda: _ld_vis_exp.objects_to_export("visible"),
        output_name="lods_visible",
    )
    _ld_vis_path = os.path.join(_ld_dir, "lods_visible.fbx")
    _ld_vis_fbx = ptk.FbxFile.load(_ld_vis_path, raw_payloads=False) if _ld_vis_ok and os.path.exists(_ld_vis_path) else None
    _ld_vis_paths = sorted(_ld_vis_fbx.object_path(r) for r in _ld_vis_fbx.iter_objects() if r["name"] == "Model") if _ld_vis_fbx else []
    check(
        "the Visible scope ships the group node over its levels, its heights stated",
        "chair|chair_LOD0" in _ld_vis_paths
        and ptk.FbxMedia.lod_heights(_ld_vis_fbx) == {"chair": [0.6, 0.3, 0.0]},
        f"{_ld_vis_paths} {ptk.FbxMedia.lod_heights(_ld_vis_fbx) if _ld_vis_fbx else None}",
    )
    del _ld_group["lod_heights"]
    # Most Detailed Only in USD authors no variant set and warns of none: the
    # group's dropped levels are not in the layer (2026-11-10 end-to-end run).
    import logging as _ld_logmod

    _ld_warnings = []

    class _LdCatch(_ld_logmod.Handler):
        def emit(self, record):
            if record.levelno >= _ld_logmod.WARNING:
                _ld_warnings.append(record.getMessage())

    _ld_exp_usd = SceneExporter()
    _ld_exp_usd.logger.addHandler(_LdCatch())
    _ld_exp_usd.perform_export(
        export_dir=_ld_dir,
        objects=[_ld_group, *_ld_levels, _ld_lamp],
        output_name="lods_usd_quiet",
        tasks={"lods": "lod0", "output_format": "usd"},
    )
    check(
        "Most Detailed Only in USD warns of no missing LOD group",
        not any("LOD group" in w for w in _ld_warnings),
        f"{_ld_warnings}",
    )

    # Generate Missing: a static prop gets a group for the write; an animated one
    # is left alone, said; Export Copies puts the scene back, In Place keeps it.
    _ld_rock = _ld_mesh("rock", 40)
    _ld_spin = _ld_mesh("spinner", 40)
    _ld_spin.keyframe_insert(data_path="rotation_euler", frame=1)
    _ld_spin.rotation_euler[2] = 1.0
    _ld_spin.keyframe_insert(data_path="rotation_euler", frame=10)
    _ld_gen = {}
    for _ld_label, _ld_tasks in (
        ("copies", {"lods": "generate"}),
        ("in_place", {"lods": "generate", "lod_write_back": True}),
    ):
        _ld_ok = SceneExporter().perform_export(
            export_dir=_ld_dir,
            objects=[_ld_rock, _ld_spin],
            output_name=f"gen_{_ld_label}",
            tasks=_ld_tasks,
        )
        _ld_path = os.path.join(_ld_dir, f"gen_{_ld_label}.fbx")
        _ld_gen[_ld_label] = (
            set(ptk.FbxFile.load(_ld_path, raw_payloads=False).object_names("Model"))
            if _ld_ok and os.path.exists(_ld_path)
            else None
        )
        if _ld_label == "copies":
            check(
                "Generate Missing ships rock's group and leaves the scene as it was",
                _ld_gen["copies"] is not None
                and {"rock", "rock_LOD0", "rock_LOD1", "spinner"} <= _ld_gen["copies"]
                and "spinner_LOD0" not in _ld_gen["copies"]
                and _ld_rock.name == "rock" and _ld_rock.parent is None
                and "rock_LOD1" not in bpy.data.objects,
                f"{sorted(_ld_gen['copies'] or [])} rock={_ld_rock.name} parent={_ld_rock.parent}",
            )
    _ld_kept = bpy.data.objects.get("rock")
    check(
        "Generate Missing In Place keeps the group",
        _ld_kept is not None and _ld_kept.type == "EMPTY"
        and sorted(o.name for o in _ld_kept.children) == ["rock_LOD0", "rock_LOD1", "rock_LOD2"],
        f"{_ld_kept and _ld_kept.type} {sorted(o.name for o in (_ld_kept.children if _ld_kept else []))}",
    )
    for _o in list(bpy.data.objects):
        if _o.name.startswith(("rock", "spinner")):
            bpy.data.objects.remove(_o, do_unlink=True)

    # The Selected scope: Most Detailed Only drops the lower levels from the
    # selection too, and the lods record names none of them (2026-11-10 review).
    _ld_sel_ok = SceneExporter().perform_export(
        export_dir=_ld_dir,
        objects=[_ld_group, *_ld_levels, _ld_lamp],
        output_name="lods_selected",
        export_visible=False,
        tasks={"lods": "lod0", "export_data_node": True},
    )
    _ld_sel_path = os.path.join(_ld_dir, "lods_selected.fbx")
    _ld_sel = ptk.FbxFile.load(_ld_sel_path, raw_payloads=False) if _ld_sel_ok and os.path.exists(_ld_sel_path) else None
    _ld_sel_models = set(_ld_sel.object_names("Model")) if _ld_sel else set()
    _ld_sel_lods = []
    if _ld_sel:
        for _v in _ld_sel.user_properties(ptk.SceneRecords.LODS.key):
            if _v:
                _ld_sel_lods.extend(json.loads(_v.decode() if isinstance(_v, bytes) else _v).get("groups") or [])
    check(
        "Most Detailed Only holds in the Selected scope, and the record names no dropped level",
        {"chair_LOD0", "lamp"} <= _ld_sel_models
        and not ({"chair_LOD1", "chair_LOD2"} & _ld_sel_models)
        and _ld_sel_lods == [],
        f"{sorted(_ld_sel_models)} lods={_ld_sel_lods}",
    )

    # Generate Missing states the authored groups as groups too (2026-11-10 review)
    _ld_tm_gen = SceneExporter().task_manager
    _ld_tm_gen.objects = [_ld_group, *_ld_levels]
    _ld_marked = []
    _ld_tm_gen.stage_deferred_restore = lambda name, fn: _ld_marked.append((name, fn))
    _ld_tm_gen.prepare_lods("generate")
    check(
        "Generate Missing marks an authored group's Empty as a LodGroup for the write",
        _ld_group.get("fbx_type") == "LodGroup" and any(n.startswith("lod_group_type:") for n, _ in _ld_marked),
        dict(_ld_group.items()),
    )
    for _name, _fn in _ld_marked:
        _fn()

    # Export Copies puts a parented mesh back exactly: its parent, its parent
    # inverse and its own transform (2026-11-10 review: it read a stale world).
    from mathutils import Matrix as _LdMatrix

    _ld_holder = bpy.data.objects.new("holder", None)
    bpy.context.scene.collection.objects.link(_ld_holder)
    _ld_holder.location = (3, 0, 0)
    _ld_holder.rotation_euler = (0, 0, 0.5)
    _ld_prop = _ld_mesh("prop", 40, _ld_holder)
    _ld_prop.matrix_parent_inverse = _LdMatrix.Translation((0.25, 0, 0))
    _ld_prop.location = (1, 2, 0)
    _ld_follow = _ld_mesh("follower", 40)
    _ld_follow.constraints.new("COPY_LOCATION").target = _ld_holder
    bpy.ops.object.armature_add()
    _ld_rig = bpy.context.active_object
    _ld_worn = _ld_mesh("worn", 40, _ld_rig)
    _ld_worn.parent_type, _ld_worn.parent_bone = "BONE", _ld_rig.pose.bones[0].name
    _ld_worn.matrix_parent_inverse = _LdMatrix.Translation((0.25, 0, 0))
    _ld_worn.location = (1, 2, 0)
    bpy.context.view_layer.update()

    def _ld_link(o):
        return o.parent, o.parent_type, o.parent_bone, o.matrix_parent_inverse.copy(), o.matrix_basis.copy(), o.matrix_world.copy()

    _ld_worn_before = _ld_link(_ld_worn)
    _ld_before = (_ld_prop.parent, _ld_prop.matrix_parent_inverse.copy(), _ld_prop.matrix_basis.copy(), _ld_prop.matrix_world.copy())
    import logging as _ld_logging

    _ld_log = []
    _ld_exporter = SceneExporter()
    _ld_handler = _ld_logging.Handler()
    _ld_handler.emit = lambda record: _ld_log.append(record.getMessage())
    _ld_exporter.logger.addHandler(_ld_handler)
    _ld_level = _ld_exporter.logger.level
    _ld_exporter.logger.setLevel(_ld_logging.INFO)
    _ld_ok = _ld_exporter.perform_export(
        export_dir=_ld_dir,
        objects=[_ld_holder, _ld_prop, _ld_follow, _ld_rig, _ld_worn],
        output_name="gen_parented",
        tasks={"lods": "generate"},
    )
    _ld_exporter.logger.removeHandler(_ld_handler)
    _ld_exporter.logger.setLevel(_ld_level)
    bpy.context.view_layer.update()
    _ld_after = (_ld_prop.parent, _ld_prop.matrix_parent_inverse, _ld_prop.matrix_basis, _ld_prop.matrix_world)
    _ld_models_p = (
        set(ptk.FbxFile.load(os.path.join(_ld_dir, "gen_parented.fbx"), raw_payloads=False).object_names("Model"))
        if _ld_ok
        else set()
    )
    check(
        "Generate Missing groups a parented prop for the write and puts it back exactly",
        {"prop", "prop_LOD0", "prop_LOD1"} <= _ld_models_p
        and _ld_after[0] is _ld_before[0]
        and _ld_after[1] == _ld_before[1]
        and _ld_after[2] == _ld_before[2]
        and all(abs(a - b) < 1e-6 for ra, rb in zip(_ld_after[3], _ld_before[3]) for a, b in zip(ra, rb))
        and _ld_prop.name == "prop"
        and "prop_LOD1" not in bpy.data.objects,
        f"{sorted(_ld_models_p)} {_ld_prop.name} parent={_ld_prop.parent}",
    )
    check(
        "a constrained mesh is left alone as animated, said",
        "follower_LOD0" not in _ld_models_p and any("animated" in m and "follower" in m for m in _ld_log),
        [m for m in _ld_log if "Generate Missing" in m],
    )
    check(
        "Generate Missing groups a mesh on a bone for the write and puts it back on it",
        {"worn", "worn_LOD0", "worn_LOD1"} <= _ld_models_p and _ld_link(_ld_worn) == _ld_worn_before,
        f"{sorted(_ld_models_p)} {_ld_link(_ld_worn)} {_ld_worn_before}",
    )
    for _o in (_ld_prop, _ld_follow, _ld_holder, _ld_worn, _ld_rig):
        bpy.data.objects.remove(_o, do_unlink=True)
    for _o in (*_ld_levels, _ld_lamp, _ld_group):
        bpy.data.objects.remove(_o, do_unlink=True)

    # ---- Exclude Rig Helpers: only the deforming bones are written --------------
    # Mirror of mayatk's census-based drop. A Blender rig's apparatus is its
    # control and mechanism BONES, and the exporter's own deform-only mode leaves
    # them out -- keeping a non-deform bone that deform bones hang under, so the
    # hierarchy carrying them survives.
    from blendertk.rig_utils._rig_utils import RigUtils as _RhRig
    from blendertk.env_utils.webxr_preview import WebXrPreview as _RhPreview
    from blendertk.env_utils.handoff_export import BlenderExportMixin as _RhMixin

    _rh_dir = os.path.join(tmp, "rig_helpers")
    os.makedirs(_rh_dir, exist_ok=True)
    _rh_arm = _RhRig.create_armature("rh_skel")
    _rh_hold = _RhRig.add_bone_chain(_rh_arm, [(0, 0, 0), (0, 0, 1)], prefix="rh_hold")
    _rh_body = _RhRig.add_bone_chain(
        _rh_arm, [(0, 0, 1), (0, 0, 2), (0, 0, 3)], prefix="rh_body"
    )
    _rh_ctrl = _RhRig.add_bone_chain(_rh_arm, [(1, 0, 0), (1, 0, 1)], prefix="rh_ctrl")
    with _RhRig._active_mode(_rh_arm, "EDIT"):
        _rh_arm.data.edit_bones[_rh_body[0]].parent = _rh_arm.data.edit_bones[
            _rh_hold[0]
        ]
    for _name in _rh_hold + _rh_ctrl:
        _rh_arm.data.bones[_name].use_deform = False
    _rh_mesh = bpy.data.objects.new("rh_mesh", bpy.data.meshes.new("rh_mesh"))
    _rh_mesh.data.from_pydata([(0, 0, 1), (1, 0, 2), (0, 1, 3)], [], [(0, 1, 2)])
    bpy.context.scene.collection.objects.link(_rh_mesh)
    for _name in _rh_body:
        _rh_mesh.vertex_groups.new(name=_name).add([0, 1, 2], 1.0, "REPLACE")
    _rh_mesh.modifiers.new("Armature", "ARMATURE").object = _rh_arm

    def _rh_bones(path):
        return set(ptk.FbxFile.load(path, raw_payloads=False).object_names("Model"))

    _rh_names = {}
    for _label, _tasks in (
        ("kept", {}),
        ("dropped", {"drop_rig_apparatus": True}),
    ):
        _rh_result = SceneExporter().perform_export(
            export_dir=_rh_dir,
            objects=[_rh_mesh, _rh_arm],
            output_name=f"rig_helpers_{_label}",
            tasks=_tasks,
        )
        _rh_file = os.path.join(_rh_dir, f"rig_helpers_{_label}.fbx")
        _rh_names[_label] = _rh_bones(_rh_file) if _rh_result else set()
    check(
        "Exclude Rig Helpers: the control bones stay out, the deform chain and "
        "the non-deform bone holding it ship",
        set(_rh_ctrl) <= _rh_names["kept"]
        and not (set(_rh_ctrl) & _rh_names["dropped"])
        and set(_rh_body + _rh_hold) <= _rh_names["dropped"],
        f"{sorted(_rh_names['dropped'])}",
    )
    # A USD holds the bones the FBX does: the row was inert there. Added: 2026-12-06
    from pxr import Usd as _RhUsd, UsdSkel as _RhSkel

    _rh_joints = {}
    for _label, _tasks in (("kept", {}), ("dropped", {"drop_rig_apparatus": True})):
        SceneExporter().perform_export(
            export_dir=_rh_dir,
            objects=[_rh_mesh, _rh_arm],
            output_name=f"rig_helpers_usd_{_label}",
            tasks=dict(_tasks, output_format="usd"),
        )
        _rh_stage = _RhUsd.Stage.Open(os.path.join(_rh_dir, f"rig_helpers_usd_{_label}.usdz"))
        _rh_joints[_label] = {
            str(j).rsplit("/", 1)[-1]
            for p in _rh_stage.Traverse()
            if p.IsA(_RhSkel.Skeleton)
            for j in _RhSkel.Skeleton(p).GetJointsAttr().Get()
        }
    check(
        "Exclude Rig Helpers: a USD's skeleton drops the control bones too",
        set(_rh_ctrl) <= _rh_joints["kept"]
        and not (set(_rh_ctrl) & _rh_joints["dropped"])
        and set(_rh_body + _rh_hold) <= _rh_joints["dropped"],
        f"{sorted(_rh_joints['kept'])} -> {sorted(_rh_joints['dropped'])}",
    )
    check(
        "Exclude Rig Helpers is a default-on settings mode (a DCC hand-off opts out)",
        SceneExporter().task_manager.task_definitions["drop_rig_apparatus"][
            "setChecked"
        ]
        is True
        and "drop_rig_apparatus" in ptk.ExportRun.MODE_KEYS
        and _RhPreview.drop_rig_apparatus is True
        and _RhMixin.drop_rig_apparatus is False,
    )
    # The panel lays these out under one Exclude title, so each row names what
    # it leaves out alone (mirror of mayatk's). Added: 2026-11-25
    _xr_defs = SceneExporter().task_manager.task_definitions
    _xr_labels = {
        # A line edit's setText is its default text; its label is the row's.
        _n: _xr_defs[_n].get("set_row_label") or _xr_defs[_n].get("setText")
        for _n in ("ignore_groups", "exclude_hdr", "drop_rig_apparatus", "exclude_audio")
    }
    check(
        "the Exclude rows name only what they drop",
        _xr_labels
        == {
            "ignore_groups": "Groups",
            "exclude_hdr": "HDR Environment",
            "drop_rig_apparatus": "Rig Helpers",
            "exclude_audio": "Audio",
        }
        and "exclude_audio" in ptk.ExportRun.MODE_KEYS,
        _xr_labels,
    )
    _rh_preview_fbx = os.path.join(_rh_dir, "preview.fbx")
    _RhPreview()._export_fbx(
        [_rh_mesh, _rh_arm], _rh_preview_fbx, dict(_RhPreview().params_defaults())
    )
    check(
        "the WebXR preview payload leaves out the bones the row leaves out",
        os.path.isfile(_rh_preview_fbx)
        and not (set(_rh_ctrl) & _rh_bones(_rh_preview_fbx))
        and set(_rh_body) <= _rh_bones(_rh_preview_fbx),
        f"{sorted(_rh_bones(_rh_preview_fbx)) if os.path.isfile(_rh_preview_fbx) else 'no file'}",
    )
    for _o in (_rh_mesh, _rh_arm):
        bpy.data.objects.remove(_o, do_unlink=True)

    # ---- Animation Clips retired: one take per shot (2026-11-05, mirror of mayatk) ----
    _clips_tm = SceneExporter().task_manager
    _clips_defs = _clips_tm.task_definitions
    check(
        "the Animation Clips row is retired: no row, no stashed mode, and its "
        "saved key is a retired row the panel drops",
        "apply_declared_takes" not in _clips_defs
        and not hasattr(_clips_tm, "_clip_mode")
        and ptk.ExportProfile.RETIRED_CLIPS_ROW
        in ptk.ExportProfile.retired_row_keys(
            _clips_defs, _clips_tm.check_definitions
        ),
    )
    _clips_run, _clips_tasks, _clips_notes = ptk.ExportRun.from_tasks(
        {"apply_declared_takes": "full"}
    )
    check(
        "a headless or preset mode still loads: ignored, said, and the split runs",
        _clips_tasks.get("apply_declared_takes") is True
        and _clips_run.splits_takes
        and any("Animation Clips" in message for _level, message in _clips_notes),
        f"{_clips_tasks} {_clips_notes}",
    )
    _clips_saved = ptk.ExportProfile.retired_row_notes(
        {"animation_clips": "Shots Only"}, _clips_defs, _clips_tm.check_definitions
    )
    check(
        "a saved panel state carrying animation_clips loads, the key said and ignored",
        any("Animation Clips" in message for _level, message in _clips_saved),
        f"{_clips_saved}",
    )

    # ---- smart_bake stages its own restore (was a block in perform_export's finally) --
    from types import SimpleNamespace as _NS

    _sb_tm = SceneExporter().task_manager
    _sb_tm.begin_run(ptk.ExportRun())
    _sb_tm.objects = []
    with _sched_mock.patch(
        "blendertk.anim_utils.smart_bake._smart_bake.SmartBake"
    ) as _Baker:
        _Baker.return_value.analyze.return_value = {"x": _NS(requires_bake=True)}
        _Baker.return_value.bake.return_value = _NS(
            session_id="bake_s1", baked_count=1, time_range=(1, 10), declined={"Lid": "its bake keyed nothing"}
        )
        with _sched_mock.patch.object(_sb_tm.logger, "warning") as _sb_said:
            _sb_tm.smart_bake()
        _sb_staged = "smart_bake" in _sb_tm._deferred_restores
        _sb_tm.run_deferred_restores()
        _sb_restored = _Baker.restore.call_args_list == [_sched_mock.call("bake_s1")]
    check(
        "smart_bake stages its restore and run_deferred_restores restores the session",
        _sb_staged and _sb_restored and _sb_tm._bake_session_id is None,
        f"staged={_sb_staged} restore_calls={_Baker.restore.call_args_list}",
    )
    check(
        "smart_bake says what the bake declined, and why",
        any("Lid (its bake keyed nothing)" in str(call.args[0]) for call in _sb_said.call_args_list),
        f"{_sb_said.call_args_list}",
    )

    # Bug: a refused restore was said without its reason, and sent the person to one that is
    # refused again. Fixed: 2026-12-27
    _sb_tm.begin_run(ptk.ExportRun())
    _sb_tm._bake_session_id = "bake_s1"
    with _sched_mock.patch(
        "blendertk.anim_utils.smart_bake._smart_bake.SmartBake"
    ) as _Baker, _sched_mock.patch.object(_sb_tm.logger, "warning") as _sb_said:
        _Baker.restore.return_value = _NS(success=False, warnings=["'Lid' was baked again in 'bake_s2'."])
        _Baker.list_sessions.return_value = ["bake_s1", "bake_s2"]
        _sb_tm._restore_bake_session()
        _sb_tm._bake_session_id, _Baker.list_sessions.return_value = "bake_s1", []
        _sb_tm._restore_bake_session()
    *_sb_said, _sb_gone = [str(call.args[0]) for call in _sb_said.call_args_list]
    check(
        "a restore that is refused after the export says why, and names the session",
        len(_sb_said) == 1 and "'Lid' was baked again in 'bake_s2'. Then retry with SmartBake.restore('bake_s1')." in _sb_said[0],
        _sb_said,
    )
    check("...and one that found nothing left, its session gone, sends no one to retry", "'bake_s1'" in _sb_gone and "retry" not in _sb_gone, _sb_gone)

    # ---- Texture File Type: ONE container dial for every texture the export ships -------
    # Replaces the GLB-only carrier (glb_texture_format) and its redundant companion
    # "Optimize GLB Textures" flag (the general Optimize Textures covers resolution now).
    # Each destination clamps what it cannot carry: no scene image or FBX importer reads
    # KTX2, and a GLB can only embed what glTF accepts. Mirror of mayatk's
    # TestGeneralTextureFileType. BACKLOG 2026-08-12 is why the resize half exists at all:
    # the exporter converted to GLB and stopped, shipping authored 4096-square PNGs while
    # the pass that closes the gap was already wired into the WebXR preview.
    from unittest import mock

    # A stale-shot note links the Shots window, whose All Shots group deletes
    # them; the panel declares the link (NOTE_PANELS) and its link handler
    # opens it (tentacle's test_scene_exporter_panel).
    _note_panels = {ptk.SceneRecords.SHOTS.key: ("Open Shots", "shots")}
    _linked_tm = SceneExporter().task_manager
    _linked_tm.NOTE_PANELS = _note_panels
    check(
        "a shots note links the Shots window",
        "action://show?ui=shots" in _linked_tm._note_link(ptk.SceneRecords.SHOTS.key),
    )
    import logging as _plain_logging
    from blendertk.env_utils.scene_exporter.task_manager import (
        TaskManager as _PlainTM,
    )

    _plain_tm = _PlainTM(_plain_logging.getLogger("btk_plain_note"))
    _plain_tm.NOTE_PANELS = _note_panels
    _plain_note = _plain_tm._note_link(ptk.SceneRecords.SHOTS.key)
    check(
        "through a plain logger a note names its panel as text (mirror of mayatk's)",
        _plain_note == "Open Shots",
        repr(_plain_note),
    )

    # Export Scene Data Node OFF: the takes task publishes instead, and it must
    # name the stale shots as well -- the stale-shot note and its Open Shots
    # link reached the log only through the carrier task (mirror of mayatk's).
    import logging as _note_logging
    from blendertk.anim_utils.shots._shots import ShotStore as _NoteStore

    class _NoteLog(_note_logging.Handler):
        def __init__(self):
            super().__init__()
            self.messages = []

        def emit(self, record):
            self.messages.append(record.getMessage())

    reset_scene()
    _note_gone = bpy.data.objects.new("NoteGone", None)
    _note_kept = bpy.data.objects.new("NoteKept", None)
    for _note_obj in (_note_gone, _note_kept):
        bpy.context.scene.collection.objects.link(_note_obj)
    _note_store = _NoteStore()
    _NoteStore.set_active(_note_store)
    _note_store.define_shot("NoteGoneShot", 9000, 9020, objects=["NoteGone"])
    bpy.data.objects.remove(_note_gone, do_unlink=True)
    _note_tm = SceneExporter().task_manager
    _note_tm.NOTE_PANELS = _note_panels
    _note_tm.objects = [_note_kept]
    _note_log = _NoteLog()
    _note_tm.logger.addHandler(_note_log)
    try:
        _note_tm.apply_declared_takes()
    finally:
        _note_tm.logger.removeHandler(_note_log)
        _note_tm.run_deferred_restores()
        # The store persisted into the file's private record: clear it with
        # the active store, or the next check's store loads NoteGoneShot back
        # (and, now that stale shots ship, every later shot record names it).
        ptk.SceneRecords.SHOT_STORE.clear(DataNodes)
        _NoteStore.clear_active()
    _note_warned = [m for m in _note_log.messages if "1 stale shot(s)" in m]
    check(
        "with the carrier task off the takes publish still names the stale shots",
        bool(_note_warned) and "action://show?ui=shots" in _note_warned[0],
        f"{_note_log.messages}",
    )
    reset_scene()

    def _fake_convert(src, **kw):
        p = os.path.splitext(src)[0] + ".glb"
        with open(p, "wb") as fh:
            fh.write(b"GLBDATA")
        return p

    _tf_defs = SceneExporter().task_manager.task_definitions
    check(
        "texture_file_type is a Textures-group dial, never a dispatched task",
        _tf_defs.get("texture_file_type", {}).get("group") == "Textures"
        and _tf_defs["texture_file_type"]["widget_type"] == "ComboBox"
        and "texture_file_type" not in SceneExporter().task_manager.TASK_ORDER,
        f"{_tf_defs.get('texture_file_type')}",
    )
    check(
        "the redundant Optimize GLB Textures row is gone",
        "glb_optimize_textures" not in _tf_defs,
    )
    # The WebXR preview offers these rows by the label and table pythontk
    # declares (ExportProfile.GLB_ROWS / the combo tables); a row renamed or
    # re-tabled here without it would leave the two panels naming the same
    # setting differently. Baked Reflections retired 2026-10-19: the
    # deliverable publishes the lighting recipe's own level. Mirrors mayatk's
    # test. Added: 2026-09-21
    _glb_tables = {
        "texture_file_type": ptk.ExportProfile.texture_file_type_options(),
        "optimize_textures": ptk.ExportProfile.optimize_textures_options(),
        "secondary_max_size": ptk.ExportProfile.SECONDARY_MAX_SIZE_OPTIONS,
        "uastc_rdo": ptk.ExportProfile.UASTC_RDO_OPTIONS,
    }
    check(
        "the GLB rows are the ones the WebXR preview mirrors",
        set(_glb_tables) == set(ptk.ExportProfile.GLB_ROWS)
        and all(
            _tf_defs[row]["set_row_label"] == label
            and _tf_defs[row]["add"] == _glb_tables[row]
            for row, label in ptk.ExportProfile.GLB_ROWS.items()
        ),
        f"{[(row, _tf_defs[row].get('set_row_label')) for row in ptk.ExportProfile.GLB_ROWS]}",
    )
    check("no panel row offers Baked Reflections", "baked_reflections" not in _tf_defs)
    # A fix and its check were two rows for one concern: the panel offers the
    # fix alone, default on as the check was, and the export button arms the
    # check after it. Mirrors mayatk's test. Added: 2026-10-19
    _fix_tm = SceneExporter().task_manager
    _fixes = {
        fix: check_name
        for fix, check_name in ptk.ExportProfile.VERIFYING_CHECKS.items()
        if fix in _fix_tm.task_definitions
        and fix not in ("convert_textures", "optimize_textures")
    }
    _fix_tasks = ptk.ExportProfile.run_config(
        {
            ptk.ExportProfile.widget_key(fix, _fix_tm.task_definitions[fix]): True
            for fix in _fixes
        },
        _fix_tm.task_definitions,
        _fix_tm.check_definitions,
    )["tasks"]
    check(
        "each fix row stands in for the check that verifies it",
        set(_fixes)
        == {"reassign_duplicate_materials", "snap_keys_to_frame", "tie_all_keyframes"}
        and all(
            check_name not in _fix_tm.check_definitions
            and callable(getattr(_fix_tm, check_name, None))
            and _fix_tm.task_definitions[fix]["setChecked"] is True
            and _fix_tasks.get(check_name)
            for fix, check_name in _fixes.items()
        ),
        f"{_fixes} -> {sorted(k for k in _fix_tasks if k.startswith('check_'))}",
    )
    check(
        "every panel run makes the writability check, with no row, override or not",
        "check_output_writable" not in _fix_tm.check_definitions
        and all(
            ptk.ExportProfile.run_config(
                {},
                _fix_tm.task_definitions,
                _fix_tm.check_definitions,
                override_checks=_override,
            )["tasks"].get("check_output_writable")
            is True
            for _override in (False, True)
        ),
    )
    _tf_options = list(SceneExporter().task_manager._texture_file_type_options.items())
    check(
        "Original is index 0 and falsy (templates persist combos by index)",
        _tf_options[0][0] == "Original" and not _tf_options[0][1],
        f"{_tf_options[:2]}",
    )
    check(
        "KTX2 is offered (a GLB can carry it even though the scene cannot)",
        "ktx2" in dict(_tf_options).values(),
    )
    check(
        "KTX2 + PNG/JPEG is offered too (the importable twin-carrying GLB)",
        SceneExporter().task_manager.KTX2_WITH_FALLBACK in dict(_tf_options).values(),
    )
    check(
        "texture template moved to the Tasks combo as convert_textures (cmb005)",
        _tf_defs.get("convert_textures", {}).get("object_name") == "cmb005"
        and _tf_defs["convert_textures"].get("group") == "Textures"
        and _tf_defs["convert_textures"].get("panel") != "settings",
        f"{_tf_defs.get('convert_textures', {}).get('object_name')}",
    )
    check(
        "the whole texture block lives in the Tasks combo's Textures group, gate "
        "row first (the panel's Settings combo has none: tentacle's test)",
        [k for k in _tf_defs if _tf_defs[k].get("group") == "Textures"]
        == [
            "texture_write_back",
            "convert_textures",
            "optimize_textures",
            "texture_file_type",
            "secondary_max_size",
            "uastc_rdo",
        ],
        f"{[k for k in _tf_defs if _tf_defs[k].get('group') == 'Textures']}",
    )
    # The GLB key tolerance is the GLB half of Optimize Keys: directly under
    # it, defaulting to the measured 1e-4 (2026-09-14). Mirrors mayatk.
    _anim = [k for k in _tf_defs if _tf_defs[k].get("group") == "Animation"]
    check(
        "GLB Key Tolerance sits directly under Optimize Keys and defaults to 1e-4",
        _anim[_anim.index("optimize_keys") + 1] == "glb_key_tolerance"
        and _tf_defs["glb_key_tolerance"].get("setCurrentIndex") == 2
        and list(_tf_defs["glb_key_tolerance"]["add"].values())[2] == 1e-4,
        f"{_anim}",
    )

    # The panel's own saved state outlives the rows retired 2026-10-19 too: a
    # restore skips a key no widget takes, so Snap Keys To Frame saved off lost
    # the check its retired row had run, with nothing said. The panel says it
    # once when it opens (REGRESSION 2026-10-19; mirror of mayatk's
    # TestRetiredPanelState). A real uitk store only inside the settings
    # sandbox (it redirects QSettings off the registry); a Blender with no Qt
    # binding gets a dict with the same surface.
    class _DictStore:
        def __init__(self):
            self.data = {}

        def setValue(self, key, value):
            self.data[key] = value

        def keys(self):
            return list(self.data)

        def value(self, key, default=None):
            return self.data.get(key, default)

        def remove(self, key):
            for _k in [k for k in self.data if k == key or k.startswith(key + "/")]:
                del self.data[_k]

        def clear(self):
            self.data.clear()

    try:
        from uitk.testing import TestSandbox as _TestSandbox

        if not _TestSandbox.is_active():
            raise RuntimeError("the uitk settings sandbox is not active")
        from uitk.managers.settings_manager import SettingsManager as _SettingsManager

        _ps_store = _SettingsManager(namespace="switchboard/test_btk_retired_state")
        _ps_kind = "sandboxed QSettings"
    except Exception as _ps_error:  # no Qt binding / no sandbox: never the registry
        _ps_store, _ps_kind = _DictStore(), f"dict store ({_ps_error!r})"
    try:
        _ps_store.setValue("snap_keys_to_frame/toggled", False)
        _ps_store.setValue("check_floating_point_keys/toggled", True)
        _ps_store.setValue("baked_reflections/currentIndexChanged", "Quarter")
        _ps_store.setValue("cmb004/currentIndexChanged", 1)
        _ps_exp = SceneExporter()
        _ps_said = []

        class _PsLog(_std_logging.Handler):
            def emit(self, record):
                _ps_said.append(record.getMessage())

        _ps_handler = _PsLog(level=_std_logging.INFO)
        _ps_level = _ps_exp.logger.level
        _ps_exp.logger.setLevel(_std_logging.INFO)
        _ps_exp.logger.addHandler(_ps_handler)
        try:
            _ps_exp.note_retired_panel_state(_ps_store)
            _ps_first = list(_ps_said)
            _ps_exp.note_retired_panel_state(_ps_store)
            _ps_second = _ps_said[len(_ps_first) :]
        finally:
            _ps_exp.logger.removeHandler(_ps_handler)
            _ps_exp.logger.setLevel(_ps_level)
        _ps_keys = sorted(_ps_store.keys())
    finally:
        _ps_store.clear()
    check(
        "the panel's saved state says once what its retired rows no longer do",
        any("Floating Point Keys (Snap Keys To Frame)" in m for m in _ps_first)
        and any("Baked Reflections to Quarter" in m for m in _ps_first)
        and _ps_second == []
        and _ps_keys == ["cmb004/currentIndexChanged", "snap_keys_to_frame/toggled"],
        f"{_ps_kind}: {_ps_first} then {_ps_second}; kept {_ps_keys}",
    )

    # -- the GLB half: the rows resolve through ExportRun.glb_texture_params ----------
    _tm = SceneExporter().task_manager

    def _glb_params(file_type=None, optimize=False, max_size=None, template=None):
        _tm.run = _tm.run.replace(texture_file_type=file_type)
        _tm.run = _tm.run.replace(optimize_textures=optimize)
        _tm.run = _tm.run.replace(texture_max_size=max_size)
        _tm.run = _tm.run.replace(texture_template=template)
        return _tm.run.glb_texture_params()

    # CONTRACT CHANGE (2026-08-29): untouched dials used to mean no pass at all.
    # Measured on a production assembly through mayatk's twin of this path, the
    # byte-stable default shipped 280.13 MB where the WebXR preview published
    # 8.71 MB of the same scene. Both dials are now OVERRIDES of one shared
    # web-delivery policy rather than the only thing that turns the pass on.
    # CONTRACT CHANGE (2026-09-21): Optimize Textures OFF resizes nothing -- the
    # policy's container, every pixel kept. Mirrors mayatk's test.
    # CONTRACT CHANGE (2026-12-08): and Original names no container -- each
    # image keeps the one it has, a file any importer reads (a stock glTF
    # importer without WebP read no texture of the untouched export).
    _policy = ptk.MeshConvert.web_delivery_texture_params(
        image_format=ptk.MeshConvert.ORIGINAL_IMAGE_FORMAT
    )
    _full = {**_policy, "max_size": 0}
    check(
        "neither dial set = every image as it is, every pixel kept",
        _glb_params() == _full,
        f"{_glb_params()} vs {_full}",
    )
    _p = _glb_params(file_type="webp")
    check(
        "file type alone overrides the container and leaves OFF resizing nothing",
        _p == {**_full, "image_format": "WEBP"},
        f"{_p}",
    )
    _p = _glb_params(optimize=True, max_size=1024)
    check(
        "optimize alone overrides the ceiling and names no container",
        _p == {**_policy, "max_size": 1024},
        f"{_p}",
    )
    _p = _glb_params(file_type="webp", optimize=True, max_size=1024)
    check(
        "the GLB honors the general Max Texture Size dial (ONE size policy)",
        _p == {**_policy, "image_format": "WEBP", "max_size": 1024},
        f"{_p}",
    )
    _p = _glb_params(file_type="webp", optimize=True, max_size=None)
    check(
        "a dial naming no ceiling takes the policy's, never 'keep every pixel'",
        _p == {**_policy, "image_format": "WEBP"},
        f"{_p}",
    )
    _p = _glb_params(file_type="tga", optimize=False)
    check(
        "a container glTF cannot embed leaves each image its own",
        _p == _full,
        f"{_p}",
    )
    # The GLB-only dials (2026-09-13): the packed-data ceiling and the UASTC
    # RDO lambda ride the same policy call; the key-reduction bound reaches
    # the pipeline as key_tolerance. Mirrors mayatk's test.
    from unittest import mock as _mock

    _tm.run = _tm.run.replace(
        secondary_max_size=2048, uastc_rdo=1.0, glb_key_tolerance=1e-4
    )
    _p = _tm.run.glb_texture_params()
    check(
        "secondary map size and UASTC RDO ride the policy call",
        (_p.get("secondary_max_size"), _p.get("uastc_rdo")) == (2048, 1.0),
        f"{_p}",
    )
    with _mock.patch.object(
        ptk.GlbPipeline, "build", return_value={"glb": "x.glb"}
    ) as _build:
        try:
            _built = _tm.create_glb("x.fbx", announce=False)
        except Exception as _e:  # noqa: BLE001 -- reported by the check
            _built = _e
    check(
        "create_glb forwards the key-reduction bound as key_tolerance",
        _built == "x.glb"
        and _build.called
        and _build.call_args.kwargs.get("key_tolerance") == 1e-4,
        f"built={_built!r} kwargs={_build.call_args.kwargs if _build.called else None}",
    )
    # The GLB states what its FBX states: the exporter hands the build no
    # envelope and no lighting of its own, an export set to read or not -- the
    # build reads both off the FBX's ``handoff`` record, which the run's export
    # context stamped (the check below). Mirrors mayatk's tests. Added:
    # 2026-09-21; the envelope retired 2026-10-20.
    with (
        _mock.patch.object(
            ptk.GlbPipeline, "build", return_value={"glb": "x.glb"}
        ) as _build,
        _mock.patch.object(_tm, "_live_objects", return_value=["obj"]),
    ):
        _tm.create_glb("x.fbx", announce=False)
    check(
        "create_glb hands the build no envelope and no lighting of its own",
        _build.called
        and _build.call_args.kwargs.get("sidecar") is None
        and _build.call_args.kwargs.get("rendering") is None,
        f"{_build.call_args.kwargs if _build.called else None}",
    )
    # The GLB's lights are named once, by the build that strips them from the
    # FBX's (GlbPipeline.build, into the logger it is handed: this run's);
    # create_glb names none itself, or each would be said twice. Bug: it named
    # the export set's lights beside the build. Fixed: 2026-12-05.
    _key = bpy.data.objects.new("GLB_Key", bpy.data.lights.new("GLB_Key", "POINT"))
    _said = []
    _say = lambda msg, *a, **k: _said.append(str(msg))  # noqa: E731
    with (
        _mock.patch.object(
            ptk.GlbPipeline, "build", return_value={"glb": "lit.glb"}
        ) as _build,
        _mock.patch.object(_tm, "_live_objects", return_value=[_key]),
        _mock.patch.object(_tm.logger, "warning", side_effect=_say),
        _mock.patch.object(_tm.logger, "info", side_effect=_say),
    ):
        _tm.create_glb("x.fbx", announce=False)
    check(
        "create_glb leaves naming the GLB's lights to the build, in this run's log",
        _build.called
        and _build.call_args.kwargs.get("logger") is _tm.logger
        and not [line for line in _said if "GLB_Key" in line],
        f"{_said}",
    )
    _data = _key.data
    bpy.data.objects.remove(_key, do_unlink=True)
    bpy.data.lights.remove(_data)
    from blendertk.env_utils.fbx_utils import FbxUtils as _FbxUtils

    with (
        _mock.patch.object(_FbxUtils, "publish", return_value=None) as _publish,
        _mock.patch.object(_tm, "stage_deferred_restore"),
    ):
        _tm._publish_scene_records()
    check(
        "the FBX handoff record is given no lighting override",
        _publish.called and _publish.call_args[0][0].rendering == {},
        f"{_publish.call_args if _publish.called else None}",
    )
    _tm.run = _tm.run.replace(
        secondary_max_size=None, uastc_rdo=None, glb_key_tolerance=None
    )
    _p = _tm.run.glb_texture_params()
    check(
        "unset GLB dials take the policy (off)",
        (_p.get("secondary_max_size"), _p.get("uastc_rdo")) == (0, None),
        f"{_p}",
    )

    # REGRESSION: the dial's value is a file EXTENSION, but optimize_glb_textures
    # passes image_format straight to Pillow and builds the glTF mime as
    # image/<lowercased>. "JPG" raises KeyError in Pillow, and would be an invalid
    # glTF mime if it didn't.
    check(
        "jpg/jpeg reach the encoder as the JPEG format id",
        _glb_params(file_type="jpg")["image_format"] == "JPEG"
        and _glb_params(file_type="jpeg")["image_format"] == "JPEG",
        f"{_glb_params(file_type='jpg')}",
    )

    # -- the scene half: _resolved_output_type ------------------------------------------
    _tm.run = _tm.run.replace(texture_file_type="tga")
    check(
        "a chosen container outranks the template's per-map spec",
        _tm._resolved_output_type("C:/tex/rock_Base_color.png", "glTF 2.0") == "tga",
    )
    _tm.run = _tm.run.replace(texture_file_type="ktx2")
    check(
        "a delivery-only container never reaches a scene image (source kept)",
        _tm._resolved_output_type("C:/tex/rock_Base_color.png", None) == "png",
    )
    # WebP is clamped here even though Blender itself reads it: the constraint
    # is the FBX's consumers (a Maya file node reports a .webp as 0x0, measured
    # 2026-08-25, and a shipped webp-textured FBX bound nothing anywhere).
    _tm.run = _tm.run.replace(texture_file_type="webp")
    check(
        "webp never reaches a scene image or the FBX (source kept)",
        _tm._resolved_output_type("C:/tex/rock_Base_color.png", None) == "png"
        and _tm._resolved_output_type("C:/tex/rock_Base_color.tga", "glTF 2.0")
        == "tga",
        f"{_tm._resolved_output_type('C:/tex/rock_Base_color.png', None)}",
    )
    # (that the GLB still carries webp is pinned above, by the container-only check)
    _tm.run = _tm.run.replace(texture_file_type=None)
    check(
        "Original defers to the template",
        _tm._resolved_output_type("C:/tex/rock_Base_color.png", None) is None,
    )

    # -- parse + stamp -------------------------------------------------------------------
    exp_tf = SceneExporter(log_level="DEBUG")
    tf_dir = os.path.join(tmp, "texture_file_type")
    os.makedirs(tf_dir, exist_ok=True)
    reset_scene()
    bpy.ops.mesh.primitive_cube_add()

    result = exp_tf.perform_export(
        objects=[bpy.context.object],
        export_dir=tf_dir,
        tasks={"output_format": "glb", "texture_file_type": "pngg"},
    )
    check(
        "an unknown texture_file_type aborts loudly at parse (config error)",
        result is False and os.listdir(tf_dir) == [],
        f"result={result}, dir={os.listdir(tf_dir)}",
    )

    exp_ktx = SceneExporter(log_level="DEBUG")
    with mock.patch.object(
        ptk.ImgUtils,
        "resolve_ktx2_encoder",
        side_effect=AssertionError("gate must not run without a GLB"),
    ):
        exp_ktx.perform_export(
            objects=[bpy.context.object],
            export_dir=tf_dir,
            tasks={"output_format": "fbx", "texture_file_type": "ktx2"},
        )
    check(
        "KTX2 is inert (and ungated) for FBX-only output — it ships only in a GLB",
        exp_ktx.task_manager.run.texture_file_type is None,
        f"{exp_ktx.task_manager.run.texture_file_type!r}",
    )

    gate_dir = os.path.join(tmp, "ktx2_gate")
    os.makedirs(gate_dir, exist_ok=True)
    exp_gate = SceneExporter(log_level="DEBUG")
    with mock.patch.object(
        ptk.ImgUtils,
        "resolve_ktx2_encoder",
        side_effect=FileNotFoundError("toktx missing (test)"),
    ):
        gate_result = exp_gate.perform_export(
            objects=[bpy.context.object],
            export_dir=gate_dir,
            tasks={"output_format": "glb", "texture_file_type": "ktx2"},
        )
    check(
        "a missing toktx aborts before any file is written",
        gate_result is False and os.listdir(gate_dir) == [],
        f"result={gate_result}, dir={os.listdir(gate_dir)}",
    )

    # KTX2 + PNG/JPEG reaches every consumer as the ktx2 container, plus the one
    # flag the GLB pass forwards; stamped per run, so plain KTX2 and Original
    # never inherit the previous run's twins. Mirror of mayatk's.
    twin_dir = os.path.join(tmp, "ktx2_fallback")
    os.makedirs(twin_dir, exist_ok=True)
    exp_twin = SceneExporter(log_level="DEBUG")
    twin_seen = []
    for _file_type in (exp_twin.task_manager.KTX2_WITH_FALLBACK, "ktx2", ""):
        with (
            mock.patch.object(ptk.ImgUtils, "ktx2_available", return_value=True),
            mock.patch.object(ptk.ImgUtils, "ensure_ktx2_encoder", return_value=None),
            mock.patch.object(exp_twin, "_initialize_objects", return_value=[]),
        ):
            exp_twin.perform_export(
                objects=[bpy.context.object],
                export_dir=twin_dir,
                tasks={"output_format": "glb", "texture_file_type": _file_type},
            )
        twin_seen.append(
            (
                exp_twin.task_manager.run.texture_file_type,
                exp_twin.task_manager.run.ktx2_fallback,
                exp_twin.task_manager.run.glb_texture_params()["ktx2_fallback"],
            )
        )
    check(
        "KTX2 + PNG/JPEG = the ktx2 container plus the twin flag; plain KTX2 and "
        "Original never inherit it",
        twin_seen
        == [("ktx2", True, True), ("ktx2", False, False), (None, False, False)],
        f"{twin_seen}",
    )

    # Consent seam: a missing toktx is OFFERED through confirm() (the panel's
    # dialog), installed on a yes, and the run carries on past the gate.
    def _fake_resolve_toktx(required=False, auto_install=False, prompt=True):
        if auto_install and ptk.AppInstaller.consent(
            prompt, "KTX-Software (toktx) is not installed. Download it now?"
        ):
            return os.path.join(tmp, "toktx")
        if required:
            raise FileNotFoundError(
                "KTX2 encoding requires 'toktx' (KTX-Software). Install it from "
                "https://github.com/KhronosGroup/KTX-Software/releases"
            )
        return None

    consent_dir = os.path.join(tmp, "ktx2_consent")
    os.makedirs(consent_dir, exist_ok=True)
    exp_consent = SceneExporter(log_level="DEBUG")
    asked = []

    def _consent(question):
        asked.append(question)
        return True

    with (
        mock.patch.multiple(
            ptk.Ktx2Encoder, available=lambda: False, resolve_toktx=_fake_resolve_toktx
        ),
        mock.patch.object(exp_consent, "confirm", side_effect=_consent),
        mock.patch.object(
            exp_consent,
            "_initialize_objects",
            return_value=[],  # first seam past the gate
        ),
    ):
        consent_result = exp_consent.perform_export(
            objects=[bpy.context.object],
            export_dir=consent_dir,
            tasks={"output_format": "glb", "texture_file_type": "ktx2"},
        )
    check(
        "a missing toktx asks confirm() once (naming KTX-Software); a yes passes the gate",
        consent_result is False
        and len(asked) == 1
        and "KTX-Software" in asked[0]
        and exp_consent.task_manager.run.texture_file_type == "ktx2",
        f"result={consent_result}, asked={asked}, "
        f"type={exp_consent.task_manager.run.texture_file_type!r}",
    )

    declined_dir = os.path.join(tmp, "ktx2_declined")
    os.makedirs(declined_dir, exist_ok=True)
    exp_declined = SceneExporter(log_level="DEBUG")
    with (
        mock.patch.multiple(
            ptk.Ktx2Encoder, available=lambda: False, resolve_toktx=_fake_resolve_toktx
        ),
        mock.patch.object(exp_declined, "confirm", return_value=False) as _confirm,
        mock.patch.object(ptk.AppInstaller, "ensure") as _ensure,
    ):
        declined_result = exp_declined.perform_export(
            objects=[bpy.context.object],
            export_dir=declined_dir,
            tasks={"output_format": "glb", "texture_file_type": "ktx2"},
        )
    check(
        "a declined install aborts before any file is written and never downloads",
        declined_result is False
        and _confirm.call_count == 1
        and not _ensure.called
        and os.listdir(declined_dir) == [],
        f"result={declined_result}, confirm={_confirm.call_count}, "
        f"ensure={_ensure.called}, dir={os.listdir(declined_dir)}",
    )

    legacy_dir = os.path.join(tmp, "legacy_glb_format")
    os.makedirs(legacy_dir, exist_ok=True)
    exp_legacy = SceneExporter(log_level="DEBUG")
    delivered = {}

    def _fake_optimize(path, **kw):
        delivered.update(kw, path=path)
        return {"images": 1, "bytes_before": 2e6, "bytes_after": 1e6}

    with (
        mock.patch.object(ptk.MeshConvert, "fbx_to_glb", side_effect=_fake_convert),
        mock.patch.object(
            ptk.MeshConvert, "optimize_glb_textures", side_effect=_fake_optimize
        ),
    ):
        legacy_result = exp_legacy.perform_export(
            objects=[bpy.context.object],
            export_dir=legacy_dir,
            tasks={
                "output_format": "glb",
                "glb_texture_format": "WEBP",
                "glb_optimize_textures": True,
            },
        )
    check(
        "a template saved before the unification still loads (legacy key mapped)",
        legacy_result is True
        and exp_legacy.task_manager.run.texture_file_type == "webp"
        and delivered.get("image_format") == "WEBP",
        f"result={legacy_result}, stamp={exp_legacy.task_manager.run.texture_file_type!r}, "
        f"delivered={delivered}",
    )

    exp_both = SceneExporter(log_level="DEBUG")
    with mock.patch.object(ptk.MeshConvert, "fbx_to_glb", side_effect=_fake_convert):
        exp_both.perform_export(
            objects=[bpy.context.object],
            export_dir=legacy_dir,
            tasks={
                "output_format": "glb",
                "texture_file_type": "png",
                "glb_texture_format": "WEBP",
            },
        )
    check(
        "the new key wins over the legacy one",
        exp_both.task_manager.run.texture_file_type == "png",
        f"{exp_both.task_manager.run.texture_file_type!r}",
    )

    # REGRESSION: run_tasks returns early on an empty task dict, so a run with
    # nothing checked never reaches the dispatcher. Stamping the texture dials
    # there let the PREVIOUS run's Optimize Textures survive and re-encode the
    # next GLB behind the user; perform_export hands the manager a fresh
    # ExportRun (begin_run) now, which every run goes through.
    exp_stale = SceneExporter(log_level="DEBUG")
    stale_dir = os.path.join(tmp, "stale_state")
    os.makedirs(stale_dir, exist_ok=True)
    with mock.patch.object(ptk.MeshConvert, "fbx_to_glb", side_effect=_fake_convert):
        exp_stale.perform_export(
            objects=[bpy.context.object],
            export_dir=stale_dir,
            tasks={"output_format": "glb", "optimize_textures": True},
        )
    first = exp_stale.task_manager.run.optimize_textures
    with mock.patch.object(ptk.MeshConvert, "fbx_to_glb", side_effect=_fake_convert):
        exp_stale.perform_export(
            objects=[bpy.context.object],
            export_dir=stale_dir,
            tasks={"output_format": "glb"},
        )
    check(
        "a run with no tasks does not inherit the prior run's texture pass",
        first is True
        and exp_stale.task_manager.run.optimize_textures is False
        # The untouched rows: each image's own container, every pixel kept
        # (OFF resizes nothing since 2026-09-21) -- never the prior run's ceiling.
        and exp_stale.task_manager.run.glb_texture_params()
        == ptk.MeshConvert.web_delivery_texture_params(
            image_format=ptk.MeshConvert.ORIGINAL_IMAGE_FORMAT, max_size=0
        ),
        f"first={first}, second={exp_stale.task_manager.run.optimize_textures}",
    )

    fail_dir = os.path.join(tmp, "glb_delivery_fail")
    os.makedirs(fail_dir, exist_ok=True)
    exp_fail = SceneExporter(log_level="DEBUG")
    with (
        mock.patch.object(ptk.MeshConvert, "fbx_to_glb", side_effect=_fake_convert),
        mock.patch.object(
            ptk.MeshConvert,
            "optimize_glb_textures",
            side_effect=RuntimeError("encode failed (test)"),
        ),
    ):
        fail_result = exp_fail.perform_export(
            objects=[bpy.context.object],
            export_dir=fail_dir,
            tasks={"output_format": "glb", "texture_file_type": "webp"},
        )
    check(
        "a failed texture delivery fails the deliverable (no silent fallback)",
        fail_result is False,
        f"result={fail_result}",
    )

    # ---- Override Checks: offered at the failure point, never carried over --------------
    # A failed check used to abort outright, leaving "arm Override Checks and export
    # again" as the only way through -- a second full pipeline (re-bake, re-optimize
    # textures, re-rewrite paths) over a scene the first run had already mutated. The
    # override is now offered where the check fails, so accepting it continues the SAME
    # run. Mirror of mayatk's test_failed_checks_offer_the_override_in_the_same_run.
    reset_scene()
    bpy.ops.mesh.primitive_cube_add()
    _ovr_dir = os.path.join(tmp, "check_override")
    os.makedirs(_ovr_dir, exist_ok=True)

    # Changed 2026-10-04: decided where each check fails (decide_check_failure),
    # driven through the real runner -- a 5-character budget fails every real path.
    _asked = []

    def _deciding_exporter(*answers):
        exp = SceneExporter(log_level="DEBUG")
        replies = list(answers)

        def _decide(check, messages, remaining):
            _asked.append((check, remaining))
            return replies.pop(0)

        exp.decide_check_failure = _decide
        return exp

    _exp_ovr = _deciding_exporter(ptk.TaskFactory.CHECK_OVERRIDE)
    _ovr_result = _exp_ovr.perform_export(
        objects=[bpy.context.object],
        export_dir=_ovr_dir,
        output_name="OverrideAccepted",
        tasks={"check_path_length": 5},
    )
    check(
        "an accepted override writes the file in the same run",
        _ovr_result is True
        and os.path.exists(os.path.join(_ovr_dir, "OverrideAccepted.fbx")),
        f"result={_ovr_result}",
    )
    check(
        "the failure is asked about once, and the run records what it shipped past",
        [a[0] for a in _asked] == ["check_path_length"]
        and _exp_ovr._overridden_checks == ["check_path_length"],
        f"asked={_asked}, overridden={_exp_ovr._overridden_checks}",
    )

    _asked.clear()
    _exp_no = _deciding_exporter(ptk.TaskFactory.CHECK_ABORT)
    _no_result = _exp_no.perform_export(
        objects=[bpy.context.object],
        export_dir=_ovr_dir,
        output_name="OverrideDeclined",
        tasks={"check_path_length": 5},
    )
    check(
        "Cancel keeps the abort -- consent, never an automatic pass",
        _no_result is False
        and _exp_no._overridden_checks == []
        and not os.path.exists(os.path.join(_ovr_dir, "OverrideDeclined.fbx")),
        f"result={_no_result}",
    )

    # An override used to be asked once, after the run had dropped every check below the
    # failure -- so "OK" shipped a file whose remaining checks were never made. Asked
    # where the check fails, an override carries the same run on: the next check still
    # runs, and its own failure asks again. Mirror of mayatk's
    # test_an_override_keeps_evaluating_the_checks_after_it.
    _asked.clear()
    _made = []
    _exp_more = _deciding_exporter(
        ptk.TaskFactory.CHECK_OVERRIDE, ptk.TaskFactory.CHECK_OVERRIDE
    )

    def _check_after(*args):
        _made.append("check_zz_after")
        return False, ["the second failure"]

    _exp_more.task_manager.check_zz_after = _check_after
    _more_result = _exp_more.perform_export(
        objects=[bpy.context.object],
        export_dir=_ovr_dir,
        output_name="OverrideContinues",
        tasks={"check_path_length": 5, "check_zz_after": True},
    )
    check(
        "an override keeps evaluating the checks after it, each failure asking again",
        _more_result is True
        and _made == ["check_zz_after"]
        and _asked
        == [("check_path_length", ["check_zz_after"]), ("check_zz_after", [])]
        and _exp_more._overridden_checks == ["check_path_length", "check_zz_after"],
        f"result={_more_result}, made={_made}, asked={_asked}",
    )

    # ---- convert_to_relative_paths: scoped to the project; externals untouched ----------
    # An external reference is usually deliberate (a shared library, another project's
    # published maps), so the task must not relocate it. The copy pass that used to
    # consolidate externals into the project textures folder was dropped 2026-08-20;
    # MatUtils.to_project_relative already returns an out-of-project path unchanged.
    reset_scene()
    _rp_dir = os.path.join(tmp, "relpath_external")
    os.makedirs(_rp_dir, exist_ok=True)
    _ext_tex = os.path.join(_rp_dir, "wood_ext.png")
    with open(_ext_tex, "wb") as fh:
        fh.write(b"PNGDATA")

    bpy.ops.mesh.primitive_cube_add()
    _rp_obj = bpy.context.object
    _rp_mat = bpy.data.materials.new("RelPathMat")
    MatUtils.get_node_tree(_rp_mat, create=True)
    _rp_img = bpy.data.images.new("wood_ext", 4, 4)
    _rp_img.filepath = _ext_tex
    _rp_node = _rp_mat.node_tree.nodes.new("ShaderNodeTexImage")
    _rp_node.image = _rp_img
    _rp_obj.data.materials.append(_rp_mat)

    _rp_exp = SceneExporter(log_level="DEBUG")
    _rp_exp.task_manager.objects = [_rp_obj]
    _rp_exp.task_manager.convert_to_relative_paths()

    check(
        "an external texture keeps its absolute path (never relocated)",
        _rp_img.filepath == _ext_tex and os.path.isfile(_ext_tex),
        f"filepath={_rp_img.filepath!r}",
    )
    check(
        "and nothing was copied into the project textures folder",
        not os.path.isfile(
            os.path.join(
                os.path.dirname(bpy.data.filepath or tmp), "textures", "wood_ext.png"
            )
        ),
    )

    # ---- export funnel: unselectable objects are surfaced, never silently lost ------------
    # FbxUtils.export selects with use_selection=True: a HIDDEN object silently fails
    # select_set (dropped from the FBX with no trace), and one in a view-layer-EXCLUDED
    # collection made select_set RAISE and kill the whole export. The funnel now collects
    # both, logs a WARNING naming them (strict=True raises instead), and still ships the
    # selectable rest.
    import logging

    class _ListHandler(logging.Handler):
        def __init__(self):
            super().__init__()
            self.messages = []

        def emit(self, record):
            self.messages.append(record.getMessage())

    reset_scene()
    bpy.ops.mesh.primitive_cube_add()
    fun_vis = bpy.context.active_object
    fun_vis.name = "FunnelVisible"
    bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0))
    fun_hidden = bpy.context.active_object
    fun_hidden.name = "FunnelHidden"
    fun_hidden.hide_set(True)
    bpy.ops.mesh.primitive_cube_add(location=(6, 0, 0))
    fun_excl = bpy.context.active_object
    fun_excl.name = "FunnelExcluded"
    excl_coll = bpy.data.collections.new("FunnelExclColl")
    bpy.context.scene.collection.children.link(excl_coll)
    for c in list(fun_excl.users_collection):
        c.objects.unlink(fun_excl)
    excl_coll.objects.link(fun_excl)
    bpy.context.view_layer.layer_collection.children["FunnelExclColl"].exclude = True

    fbx_logger = logging.getLogger("blendertk.env_utils.fbx_utils")
    fh = _ListHandler()
    fbx_logger.addHandler(fh)
    funnel_file = os.path.join(tmp, "funnel_guard.fbx")
    try:
        written = FbxUtils.export(
            filepath=funnel_file, objects=[fun_vis, fun_hidden, fun_excl]
        )
        funnel_ok = os.path.isfile(written)
    except RuntimeError as e:
        funnel_ok = False
        written = repr(e)
    finally:
        fbx_logger.removeHandler(fh)
    drop_warns = [m for m in fh.messages if "DROPPED from the FBX" in m]
    check(
        "an excluded-collection member no longer kills the export (file written)",
        funnel_ok,
        f"{written}",
    )
    check(
        "the funnel WARNS with count + names of the dropped members",
        len(drop_warns) == 1
        and "2 requested object(s)" in drop_warns[0]
        and "FunnelHidden" in drop_warns[0]
        and "FunnelExcluded" in drop_warns[0],
        f"{drop_warns}",
    )

    reset_scene()
    funnel_imported = FbxUtils.import_fbx(funnel_file)
    check(
        "only the selectable member ships in the FBX",
        {o.name.split(".")[0] for o in funnel_imported} == {"FunnelVisible"},
        f"{[o.name for o in funnel_imported]}",
    )

    # strict=True: the same drop list raises instead of exporting without them.
    reset_scene()
    bpy.ops.mesh.primitive_cube_add()
    st_vis = bpy.context.active_object
    st_vis.name = "StrictVisible"
    bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0))
    st_hidden = bpy.context.active_object
    st_hidden.name = "StrictHidden"
    st_hidden.hide_set(True)
    try:
        FbxUtils.export(
            filepath=os.path.join(tmp, "funnel_strict.fbx"),
            objects=[st_vis, st_hidden],
            strict=True,
        )
        check("strict=True raises on dropped members", False)
    except RuntimeError as e:
        check(
            "strict=True raises on dropped members (naming them)",
            "StrictHidden" in str(e),
            f"{e}",
        )

    # ---- SceneExporter pre-filters the export set (primary signal, INFO log) --------------
    # With check_hidden_geometry off (no checks in this run) a hidden mesh used to reach
    # the funnel and vanish silently; the engine now drops it up front and says so.
    reset_scene()
    bpy.ops.mesh.primitive_cube_add()
    pf_vis = bpy.context.active_object
    pf_vis.name = "PrefilterVisible"
    bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0))
    pf_hidden = bpy.context.active_object
    pf_hidden.name = "PrefilterHidden"
    pf_hidden.hide_set(True)

    pf_handler = _ListHandler()
    exp_pf = SceneExporter()
    result = exp_pf.perform_export(
        export_dir=out_dir,
        objects=[pf_vis, pf_hidden],
        output_name="prefilter_test",
        export_visible=True,
        log_level="INFO",
        log_handler=pf_handler,
    )
    pf_msgs = [m for m in pf_handler.messages if "cannot ship" in m]
    check(
        "perform_export succeeds while pre-filtering the hidden member",
        result is True and os.path.isfile(os.path.join(out_dir, "prefilter_test.fbx")),
        f"result={result}",
    )
    check(
        "the pre-filter logs an INFO naming what was dropped",
        len(pf_msgs) == 1 and "PrefilterHidden" in pf_msgs[0],
        f"{pf_msgs}",
    )
    reset_scene()
    pf_imported = FbxUtils.import_fbx(os.path.join(out_dir, "prefilter_test.fbx"))
    check(
        "the hidden member is absent from the written FBX",
        {o.name.split(".")[0] for o in pf_imported} == {"PrefilterVisible"},
        f"{[o.name for o in pf_imported]}",
    )

    # Bug/Fixed 2026-12-29: one its keys hide at the export's frame alone was taken for
    # hidden geometry: the visible scope and the write left it out, handed in it failed the
    # check. mayatk's exporter ships it; its Visibility says when it is seen.
    reset_scene()
    kh_made = {}
    for kh_name, kh_x in (("KeyedParent", 0), ("KeyedChild", 3), ("KeyedAway", 6), ("KeyedNever", 9), ("Driven", 12)):
        bpy.ops.mesh.primitive_cube_add(location=(kh_x, 0, 0))
        kh_made[kh_name] = bpy.context.active_object
        bpy.context.active_object.name = kh_name
    kh_made["KeyedChild"].parent = kh_made["KeyedParent"]
    for kh_frame, kh_off in ((1, True), (10, False)):
        for kh_name in ("KeyedParent", "KeyedChild"):
            for kh_flag in ("hide_viewport", "hide_render"):
                setattr(kh_made[kh_name], kh_flag, kh_off)
                kh_made[kh_name].keyframe_insert(kh_flag, frame=kh_frame)
    kh_made["KeyedAway"].hide_viewport = True
    # One no key shows, and one a driver hides, stay left out: a stock importer would show them.
    for kh_flag in ("hide_viewport", "hide_render"):
        setattr(kh_made["KeyedNever"], kh_flag, True)
        kh_made["KeyedNever"].keyframe_insert(kh_flag, frame=1)
        kh_made["Driven"].driver_add(kh_flag).driver.expression = "1.0"
    bpy.context.scene.frame_set(1)
    check(
        "the visible scope takes what its keys hide at this frame alone",
        sorted(o.name for o in SceneExporter.objects_to_export("visible")) == ["KeyedChild", "KeyedParent"],
        f"{SceneExporter.objects_to_export('visible')}",
    )
    result = SceneExporter().perform_export(
        export_dir=out_dir,
        objects=[kh_made["KeyedParent"]],  # its child comes with it
        output_name="keyed_hidden",
        tasks={"check_hidden_geometry": True},
    )
    kh_file = os.path.join(out_dir, "keyed_hidden.fbx")
    kh_fbx = ptk.FbxFile.load(kh_file) if result and os.path.isfile(kh_file) else None
    kh_models = sorted(kh_fbx.object_name(r) for r in kh_fbx.iter_objects() if r["name"] == "Model") if kh_fbx else []
    check(
        "it passes the hidden-geometry check and ships, its child too",
        [n for n in kh_models if n.startswith("Keyed")] == ["KeyedChild", "KeyedParent"],
        f"result={result} {kh_models}",
    )
    # Its USD too: the keys put the flags back at the first frame the writer samples, so
    # the prim was not written, with a warning that it arrives visible.
    result = SceneExporter().perform_export(
        export_dir=out_dir,
        objects=[kh_made["KeyedParent"]],
        output_name="keyed_hidden_usd",
        tasks={"output_format": "usd", "export_data_node": True},
    )
    from pxr import Usd as _KhUsd, UsdGeom as _KhGeom

    kh_stage = _KhUsd.Stage.Open(os.path.join(out_dir, "keyed_hidden_usd.usdz")) if result else None
    kh_seen = {
        p.GetName(): [_KhGeom.Imageable(p).ComputeVisibility(t) for t in (1, 9, 10, 30)]
        for p in (kh_stage.Traverse() if kh_stage else ())
        if p.GetName().startswith("Keyed")
    }
    check(
        "...and in a USD each is seen from the frame its keys show it at",
        kh_seen == dict.fromkeys(("KeyedParent", "KeyedChild"), ["invisible"] * 2 + ["inherited"] * 2),
        f"result={result} {kh_seen}",
    )

    # ---- data_export carrier in a hidden/EXCLUDED collection still ships ------------------
    # hide_set/hide_select clears can't help when the carrier's COLLECTION is excluded
    # from the view layer (hide_set even raises there): export_data_node now links the
    # carrier to the scene root collection for the write and unlinks it right after
    # (deferred restore).
    reset_scene()
    bpy.ops.mesh.primitive_cube_add()
    cc_cube = bpy.context.active_object
    cc_cube.name = "CarrierCollCube"
    cc_carrier = DataNodes.ensure_export()
    DataNodes.write(ptk.Scope.DELIVERABLE, "hidden_coll_probe", json.dumps({"v": 42}))
    hid_coll = bpy.data.collections.new("CarrierHiddenColl")
    bpy.context.scene.collection.children.link(hid_coll)
    for c in list(cc_carrier.users_collection):
        c.objects.unlink(cc_carrier)
    hid_coll.objects.link(cc_carrier)
    bpy.context.view_layer.layer_collection.children["CarrierHiddenColl"].exclude = True

    exp_cc = SceneExporter()
    result = exp_cc.perform_export(
        export_dir=out_dir,
        objects=[cc_cube],
        output_name="carrier_coll_test",
        export_visible=True,
        tasks={"export_data_node": True},
    )
    cc_file = os.path.join(out_dir, "carrier_coll_test.fbx")
    check(
        "perform_export succeeds with the carrier in an excluded collection",
        result is True and os.path.isfile(cc_file),
        f"result={result}",
    )
    check(
        "the transient root-collection link is removed after run_deferred_restores",
        cc_carrier.name not in bpy.context.scene.collection.objects
        and cc_carrier.name in hid_coll.objects,
        f"root={list(bpy.context.scene.collection.objects.keys())}",
    )
    reset_scene()
    cc_imported = FbxUtils.import_fbx(cc_file, use_custom_props=True)
    cc_imp_carrier = next(
        (o for o in cc_imported if o.name.startswith(DataNodes.EXPORT)), None
    )
    check(
        "the carrier from the excluded collection ships in the FBX with its channel",
        cc_imp_carrier is not None
        and cc_imp_carrier.get("hidden_coll_probe") == json.dumps({"v": 42}),
        f"imported={[o.name for o in cc_imported]}",
    )

    # ---- optimize_textures / check_texture_optimization: the Optimize pair ----------------
    # Engine decisions (the per-map-type plan, template spec resolution) are pythontk's,
    # covered by test_map_optimizer; this exercises the Blender glue — image gathering,
    # repathing + deferred restore, temp-staging cleanup, and the paired gate reading
    # post-task state.
    try:
        # --factory-startup leaves the user-modules dir off sys.path; this is
        # the production provisioning call (idempotent, never raises) that the
        # material tools run, so the glue is tested the way it ships.
        from blendertk.core_utils._core_utils import CoreUtils as _BtkCore

        _BtkCore.ensure_image_deps()
        from PIL import Image as _PILImage
    except Exception:
        _PILImage = None

    if _PILImage is None:
        check(
            "texture optimization: SKIPPED — Pillow not provisioned in this "
            "Blender (CoreUtils.ensure_image_deps)",
            True,
        )
    else:
        reset_scene()
        bpy.ops.mesh.primitive_cube_add()
        tb_cube = bpy.context.active_object
        tb_cube.name = "OptimizeCube"
        tb_mat = bpy.data.materials.new("OptimizeMat")
        MatUtils.get_node_tree(tb_mat, create=True)
        tb_tex_node = tb_mat.node_tree.nodes.new("ShaderNodeTexImage")
        # A palette-mode normal map — the per-map-type pass must coerce
        # P->RGB (palette transparency reads as alpha downstream); its
        # dimensions must NEVER be resampled (no size dial by design).
        tb_src = os.path.join(tmp, "opt_src_Normal.png")
        _PILImage.new("RGB", (256, 256), (128, 128, 128)).convert("P").save(tb_src)
        tb_tex_node.image = bpy.data.images.load(tb_src)
        tb_bsdf = next(n for n in tb_mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
        tb_mat.node_tree.links.new(
            tb_tex_node.outputs["Color"], tb_bsdf.inputs["Base Color"]
        )
        tb_cube.data.materials.append(tb_mat)

        tb_tm = SceneExporter().task_manager
        tb_tm.objects = [tb_cube]
        tb_tm.run = tb_tm.run.replace(
            output_format="glb"
        )  # temp staging; the GLB embeds its own copies
        tb_tm.run = tb_tm.run.replace(texture_write_back=False)
        tb_orig_fp = tb_tex_node.image.filepath
        tb_src_size = os.path.getsize(tb_src)

        passed, msgs = tb_tm.check_texture_optimization(True)
        check(
            "texture optimization: gate fails on an unoptimized source",
            passed is False and any("opt_src_Normal.png" in m for m in msgs),
            f"{msgs}",
        )
        check(
            "texture optimization: OFF (None/False) skips cleanly",
            tb_tm.check_texture_optimization(None) == (True, [])
            and tb_tm.check_texture_optimization(False) == (True, []),
        )

        tb_tm.optimize_textures(True)
        tb_staged = tb_tex_node.image.filepath
        with _PILImage.open(tb_staged) as _img:
            staged_dims, staged_mode = _img.size, _img.mode
        with _PILImage.open(tb_src) as _img:
            src_mode = _img.mode
        check(
            "optimize_textures stages an RGB copy, never resampled, and "
            "repoints the image",
            os.path.normcase(tb_staged) != os.path.normcase(tb_orig_fp)
            and os.path.isfile(tb_staged)
            and staged_mode == "RGB"
            and staged_dims == (256, 256),
            f"staged={tb_staged} mode={staged_mode} dims={staged_dims}",
        )
        check(
            "the scene's source file is untouched",
            src_mode == "P" and os.path.getsize(tb_src) == tb_src_size,
        )
        passed, msgs = tb_tm.check_texture_optimization(True)
        check(
            "the gate passes on the staged post-task state",
            passed is True,
            f"{msgs}",
        )

        tb_tm.run_deferred_restores()
        check(
            "deferred restore repoints the image and deletes the temp staging",
            tb_tex_node.image.filepath == tb_orig_fp and not os.path.exists(tb_staged),
            f"filepath={tb_tex_node.image.filepath}",
        )

        # Optimize Textures combined combo (mirror of mayatk, 2026-08-20):
        # the pass switch and its ceiling are ONE ComboBox — OFF=0 first
        # (falsy), plain True second, pixel ceilings, the template-budget
        # sentinel LAST; the old texture_max_size row is gone (b000 decomposes
        # the choice back into the optimize_textures + texture_max_size
        # inputs). A fresh objectName (texture_optimize) so an old preset's
        # bool trips the uncovered-keys warning instead of silently dropping
        # its ceiling. Added: 2026-08-17 (as Max Texture Size); merged.
        tb_defs = tb_tm.task_definitions
        tb_sizes = list(tb_defs["optimize_textures"]["add"].values())
        check(
            "optimize_textures: ONE ComboBox (texture_optimize) — OFF=0 "
            "first, True second, template sentinel last; texture_max_size "
            "row gone",
            tb_defs["optimize_textures"]["widget_type"] == "ComboBox"
            and tb_defs["optimize_textures"]["object_name"] == "texture_optimize"
            and "texture_max_size" not in tb_defs
            and tb_sizes[0] == 0
            and tb_sizes[1] is True
            and tb_sizes[-1] == tb_tm.TEXTURE_MAX_SIZE_TEMPLATE
            and tb_sizes[2:-1] == [512, 1024, 2048, 4096, 8192]
            and "texture_max_size" not in tb_tm.TASK_ORDER,
            f"sizes={tb_sizes}",
        )
        tb_tm.run = tb_tm.run.replace(texture_max_size=tb_tm.TEXTURE_MAX_SIZE_TEMPLATE)
        check(
            "_texture_size_clamp: sentinel enforces the template budget "
            "(no POT), no-op without a template; ceiling = max_size; OFF = {}",
            tb_tm._texture_size_clamp("glTF 2.0")
            == {"enforce_budget": True, "force_pot": False}
            and tb_tm._texture_size_clamp(None) == {}
            and (
                setattr(tb_tm, "run", tb_tm.run.replace(texture_max_size="1024"))
                or tb_tm._texture_size_clamp(None) == {"max_size": 1024}
            )
            and (
                setattr(tb_tm, "run", tb_tm.run.replace(texture_max_size="OFF"))
                or tb_tm._texture_size_clamp("glTF 2.0") == {}
            ),
        )

        # A 512x256 source under a 128 ceiling: the staged copy is 128x64
        # (aspect kept), the source keeps its dimensions, and the paired
        # check judges through the same clamp (fails before, passes after).
        tb_big = os.path.join(tmp, "clamp_src_Normal.png")
        _PILImage.new("RGB", (512, 256), (128, 128, 128)).save(tb_big)
        tb_tex_node.image = bpy.data.images.load(tb_big)
        tb_big_fp = tb_tex_node.image.filepath
        tb_tm.run = tb_tm.run.replace(texture_max_size=128)
        passed, msgs = tb_tm.check_texture_optimization(True)
        check(
            "max size: over-size source fails the gate before the task",
            passed is False and any("clamp_src_Normal.png" in m for m in msgs),
            f"{msgs}",
        )
        tb_tm.optimize_textures(True)
        tb_clamped = tb_tex_node.image.filepath
        with _PILImage.open(tb_clamped) as _img:
            clamped_dims = _img.size
        with _PILImage.open(tb_big) as _img:
            big_dims = _img.size
        passed, msgs = tb_tm.check_texture_optimization(True)
        check(
            "max size: staged copy clamped to 128x64, source untouched, gate "
            "passes after",
            os.path.normcase(tb_clamped) != os.path.normcase(tb_big_fp)
            and clamped_dims == (128, 64)
            and big_dims == (512, 256)
            and passed is True,
            f"staged={clamped_dims} src={big_dims} msgs={msgs}",
        )
        tb_tm.run_deferred_restores()
        tb_tm.run = tb_tm.run.replace(texture_max_size=None)
        check(
            "max size: restore repoints the image",
            tb_tex_node.image.filepath == tb_big_fp,
            f"filepath={tb_tex_node.image.filepath}",
        )

        # An inefficiently encoded PNG with nothing to change is re-encoded when
        # the deliverable carries the scene's maps, and the copy ships only when
        # it saves RECOMPRESS_MIN_SAVING; GLB-only skips it (the GLB pass
        # re-encodes every map). Mirrors mayatk, 2026-09-13.
        tb_bloated = os.path.join(tmp, "bloated_src.png")
        _PILImage.new("RGB", (256, 256), (128, 128, 128)).save(
            tb_bloated, compress_level=0
        )
        tb_tex_node.image = bpy.data.images.load(tb_bloated)
        tb_bloated_fp = tb_tex_node.image.filepath
        tb_tm.run = tb_tm.run.replace(output_format="glb")
        tb_tm.optimize_textures(True)
        check(
            "recompress: GLB-only leaves a bloated PNG to the GLB pass",
            tb_tex_node.image.filepath == tb_bloated_fp,
            f"filepath={tb_tex_node.image.filepath}",
        )
        tb_tm.run = tb_tm.run.replace(output_format="fbx")
        tb_tm.optimize_textures(True)
        tb_recompressed = tb_tex_node.image.filepath
        check(
            "recompress: an FBX deliverable ships a smaller re-encode of the same pixels",
            os.path.normcase(tb_recompressed) != os.path.normcase(tb_bloated_fp)
            and os.path.isfile(tb_recompressed)
            and os.path.getsize(tb_recompressed) < os.path.getsize(tb_bloated) / 2,
            f"staged={tb_recompressed}",
        )
        tb_tm.run_deferred_restores()

        # An FBX run stages into a throwaway dir, so every export encoded every
        # map again (measured 2026-10-10); pythontk's encode cache serves the
        # second run: no encode, the same bytes staged. Mirrors mayatk,
        # 2026-10-11. The cache's temp dir is the suite's own.
        tb_cache_src = os.path.join(tmp, "cache_src_Normal.png")
        _PILImage.new("RGB", (256, 256), (128, 128, 128)).convert("P").save(
            tb_cache_src
        )
        tb_tex_node.image = bpy.data.images.load(tb_cache_src)
        tb_prev_export_path = tb_tm.run.export_path
        tb_tm.run = tb_tm.run.replace(
            output_format="fbx", export_path=os.path.join(tmp, "cache.fbx")
        )
        tb_cache_root = os.path.join(tmp, "cache_tmp")
        os.makedirs(tb_cache_root, exist_ok=True)
        tb_runs = []
        # TempArtifacts reads $PYTHONTK_TEMP_ROOT first (the runner sets it),
        # so the root is steered there, not through tempfile.tempdir.
        with _patch.dict(os.environ, {ptk.TempArtifacts.ROOT_ENV_VAR: tb_cache_root}):
            for _ in range(2):
                with _patch.object(
                    ptk.MapOptimizer,
                    "optimize_map",
                    wraps=ptk.MapOptimizer.optimize_map,
                ) as _encode:
                    tb_tm.optimize_textures(True)
                _staged = bpy.path.abspath(tb_tex_node.image.filepath)
                with open(_staged, "rb") as _fh:
                    tb_runs.append((_encode.call_count, _staged, _fh.read()))
                tb_tm.run_deferred_restores()
        check(
            "texture cache: the suite's own temp root holds the encode cache",
            any(n.startswith("map_optimizer") for n in os.listdir(tb_cache_root)),
            os.listdir(tb_cache_root),
        )
        check(
            "texture cache: a second FBX export encodes nothing and stages the "
            "same bytes",
            [run[0] for run in tb_runs] == [1, 0]
            and tb_runs[0][1] != tb_runs[1][1]
            and tb_runs[0][2] == tb_runs[1][2]
            and not os.path.exists(tb_runs[1][1]),
            f"encodes={[run[0] for run in tb_runs]} "
            f"staged={[run[1] for run in tb_runs]}",
        )
        tb_tm.run = tb_tm.run.replace(
            output_format="glb", export_path=tb_prev_export_path
        )

    # ---- tiled-token substitution: <uvtile>/<f> must not collapse onto "1001" -------------
    # Bug: the single-token substitution used "1001" for every token kind. <udim> -> "1001"
    # is right; <uvtile>'s own first-tile convention is "u1_v1" (a UDIM tile number is not a
    # UV-tile coordinate); <f> (frame sequences) has no fixed "first" value at all -- it must
    # glob for whatever frame is actually on disk.
    tb_tm2 = SceneExporter(log_level="INFO").task_manager
    udim_rep = tb_tm2._tiled_representative(os.path.join(tex_dir, "tex.<UDIM>.png"))
    check(
        "_tiled_representative: <udim> resolves to its own first tile (1001)",
        os.path.normcase(udim_rep or "")
        == os.path.normcase(os.path.join(tex_dir, "tex.1001.png")),
        f"{udim_rep}",
    )
    uvtile_rep = tb_tm2._tiled_representative(os.path.join(tex_dir, "tex.<uvtile>.png"))
    check(
        "_tiled_representative: <uvtile> resolves to ITS OWN first tile (u1_v1), not 1001",
        os.path.normcase(uvtile_rep or "")
        == os.path.normcase(os.path.join(tex_dir, "tex.u1_v1.png")),
        f"{uvtile_rep}",
    )

    for frame in ("0007", "0008"):
        with open(os.path.join(tex_dir, f"seq.{frame}.exr"), "wb") as fh:
            fh.write(b"EXRDATA")
    frame_rep = tb_tm2._tiled_representative(os.path.join(tex_dir, "seq.<f>.exr"))
    check(
        "_tiled_representative: <f> globs for the first frame actually on disk",
        os.path.normcase(frame_rep or "")
        == os.path.normcase(os.path.join(tex_dir, "seq.0007.exr")),
        f"{frame_rep}",
    )
    missing_rep = tb_tm2._tiled_representative(os.path.join(tex_dir, "nope.<f>.exr"))
    check(
        "_tiled_representative: <f> with no frame on disk reports None, not a fabricated path",
        missing_rep is None,
        f"{missing_rep}",
    )

    # Integration: a <f> image with frames on disk resolves; one with none is skipped and
    # logged (never silently dropped, never collapsed onto "1001" like a UDIM would be).
    reset_scene()
    bpy.ops.mesh.primitive_cube_add()
    seq_cube = bpy.context.active_object
    seq_mat = bpy.data.materials.new("SeqMat")
    MatUtils.get_node_tree(seq_mat, create=True)
    seq_cube.data.materials.append(seq_mat)

    found_img = bpy.data.images.new("found_seq", 4, 4)
    found_img.filepath = os.path.join(tex_dir, "found_seq.<f>.exr")
    seq_mat.node_tree.nodes.new("ShaderNodeTexImage").image = found_img

    missing_img = bpy.data.images.new("missing_seq", 4, 4)
    missing_img.filepath = os.path.join(tex_dir, "missing_seq.<f>.exr")
    seq_mat.node_tree.nodes.new("ShaderNodeTexImage").image = missing_img

    for frame in ("0010", "0011"):
        with open(os.path.join(tex_dir, f"found_seq.{frame}.exr"), "wb") as fh:
            fh.write(b"EXRDATA")

    tm_seq = SceneExporter(log_level="INFO").task_manager
    tm_seq.objects = [seq_cube]
    seq_handler = _ListHandler()
    tm_seq.logger.addHandler(seq_handler)
    try:
        seq_sources = tm_seq._export_texture_sources(include_tiled=True)
    finally:
        tm_seq.logger.removeHandler(seq_handler)

    seq_paths = {os.path.normcase(e["path"]) for e in seq_sources.values()}
    check(
        "_export_texture_sources: <f> image with frames on disk resolves to the first frame",
        os.path.normcase(os.path.join(tex_dir, "found_seq.0010.exr")) in seq_paths,
        f"{seq_paths}",
    )
    check(
        "_export_texture_sources: <f> image with no frame on disk is not silently included",
        all("missing_seq" not in p for p in seq_paths),
        f"{seq_paths}",
    )
    check(
        "_export_texture_sources: the skipped <f>-with-no-frame image is logged",
        any("missing_seq" in m for m in seq_handler.messages),
        f"{seq_handler.messages}",
    )

    # ---- the whole token vocabulary, not three of six (ptk.TiledPath) ----------------------
    # Bug: this exporter's private regex listed <udim>|<f>|<uvtile>, so a <frame> or a
    # <u>_<v> path skipped the representative collapse -- the stand-in kept its token, no
    # such file exists, and the texture silently left the budget scan. mayatk's exporter
    # fixed the same gap 2026-08-25; both now ask ptk.TiledPath.
    frame_word_rep = tb_tm2._tiled_representative(
        os.path.join(tex_dir, "seq.<frame>.exr")
    )
    check(
        "_tiled_representative: <frame> globs for the first frame on disk, like <f>",
        os.path.normcase(frame_word_rep or "")
        == os.path.normcase(os.path.join(tex_dir, "seq.0007.exr")),
        f"{frame_word_rep}",
    )
    uv_pair_rep = tb_tm2._tiled_representative(os.path.join(tex_dir, "tex.<u>_<v>.png"))
    check(
        "_tiled_representative: <u>_<v> resolves to its own first tile (u1_v1)",
        os.path.normcase(uv_pair_rep or "")
        == os.path.normcase(os.path.join(tex_dir, "tex.u1_v1.png")),
        f"{uv_pair_rep}",
    )
    frame_word_img = bpy.data.images.new("word_seq", 4, 4)
    frame_word_img.filepath = os.path.join(tex_dir, "word_seq.<frame>.exr")
    seq_mat.node_tree.nodes.new("ShaderNodeTexImage").image = frame_word_img
    for frame in ("0020", "0021"):
        with open(os.path.join(tex_dir, f"word_seq.{frame}.exr"), "wb") as fh:
            fh.write(b"EXRDATA")
    tm_word = SceneExporter(log_level="INFO").task_manager
    tm_word.objects = [seq_cube]
    word_paths = {
        os.path.normcase(e["path"])
        for e in tm_word._export_texture_sources(include_tiled=True).values()
    }
    check(
        "_export_texture_sources: a <frame> image resolves to its first frame on disk",
        os.path.normcase(os.path.join(tex_dir, "word_seq.0020.exr")) in word_paths,
        f"{word_paths}",
    )
    word_default = tm_word._export_texture_sources()
    check(
        "_export_texture_sources: a <frame> image is a set, skipped by the single-file default",
        all("word_seq" not in e["path"] for e in word_default.values()),
        f"{[e['path'] for e in word_default.values()]}",
    )

    # One form: every FBX write splits its shots, with no row to turn it off
    # (mirror of mayatk's); a USD layer carries no take.
    _armed_tasks = ptk.ExportRun.from_tasks({})[1]
    _usd_tasks = ptk.ExportRun.from_tasks({"output_format": "usd"})[1]
    check(
        "every FBX export arms the take split; a USD export does not",
        _armed_tasks.get("apply_declared_takes") is True
        and "apply_declared_takes" not in _usd_tasks,
        f"{_armed_tasks} {_usd_tasks}",
    )

    # ---- apply_declared_takes: shots -> named engine clips, end to end -------
    # The Maya-parity pipeline (shot_export_unity.md): the takes task arms the
    # shot store's shots (ShotStore.declared_takes), folds the carrier in, and
    # the write ships one AnimStack per shot, named after it and spanning its
    # range, and no whole-timeline take, with the shot record (per shot its
    # clip, description and metadata) as user properties -- with every staged
    # mutation (armed takes, widened frame range) undone after the write.
    from blendertk.anim_utils.shots._shots import ShotStore

    reset_scene()
    for a in list(bpy.data.actions):
        bpy.data.actions.remove(a)
    ShotStore._prefs_dir_override = tempfile.mkdtemp(prefix="btk_takes_prefs_")
    ShotStore.clear_active()
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, 25  # takes will widen to 30

    bpy.ops.mesh.primitive_cube_add()
    shot_cube = bpy.context.active_object
    shot_cube.name = "ShotCube"
    for frame, x in ((1, 0.0), (10, 4.0), (20, 4.0), (30, 0.0)):
        shot_cube.location.x = x
        shot_cube.keyframe_insert("location", frame=frame)

    takes_store = ShotStore.active()
    takes_store.define_shot("open", 1, 10, objects=["ShotCube"])
    takes_store.define_shot(
        "close", 20, 30, objects=["ShotCube"], description="The door shuts."
    )
    # Saving publishes at authoring time; the export refreshes again through
    # the producer registry, so a stale channel could never ship anyway.
    takes_store.publish_export_view()

    exp_takes = SceneExporter()
    result = exp_takes.perform_export(
        export_dir=out_dir,
        objects=[shot_cube],
        output_name="takes_task_test",
        export_visible=True,
        tasks={"apply_declared_takes": True},  # deliberately WITHOUT export_data_node
    )
    takes_file = os.path.join(out_dir, "takes_task_test.fbx")
    check(
        "perform_export with apply_declared_takes writes the FBX",
        result is True and os.path.isfile(takes_file),
        f"result={result}",
    )
    check(
        "the armed takes are reset after the write (deferred restore ran)",
        FbxUtils._pending_takes is None,
        f"{FbxUtils._pending_takes}",
    )
    check(
        "the widened frame range is restored after the write",
        (scene.frame_start, scene.frame_end) == (1, 25),
        f"actual=({scene.frame_start},{scene.frame_end})",
    )

    # A USD holds one timeline and no takes (OpenUSD has none yet: the
    # stand-in OPENUSD_TAKES), so its animation record states each shot's
    # range, in seconds, as the takes the FBX above split (mirror of mayatk's;
    # the user's call, 2026-12-05).
    exp_usd_takes = SceneExporter()
    usd_takes_ok = exp_usd_takes.perform_export(
        export_dir=out_dir,
        objects=[shot_cube],
        output_name="takes_usd_test",
        export_visible=True,
        tasks={"output_format": "usd", "export_data_node": True},
    )
    usd_shots = (
        ptk.UsdDelivery.records(exp_usd_takes.export_path, keys=["animation"]).get("animation")
        if usd_takes_ok
        else None
    ) or {}
    usd_fps = usd_shots.get("fps") or 0
    check(
        "a USD's animation record states each shot's range, in seconds, as the FBX's takes",
        usd_takes_ok is True
        and [
            (s["clip"], round(s.get("start", -1) * usd_fps, 6), round(s.get("end", -1) * usd_fps, 6))
            for s in usd_shots.get("shots") or []
        ]
        == [(t["name"], t["start"], t["end"]) for t in FbxUtils.declared_takes()],
        f"result={usd_takes_ok} record={usd_shots} takes={FbxUtils.declared_takes()}",
    )
    # Each range lands on the stage's own samples, inside its range: a reader
    # cuts at seconds times the stage's timeCodesPerSecond.
    usd_codes, usd_samples, usd_span = [], set(), (0.0, 0.0)
    if usd_takes_ok:
        from pxr import Usd

        usd_stage = Usd.Stage.Open(exp_usd_takes.export_path)
        usd_rate = usd_stage.GetTimeCodesPerSecond()
        for prim in usd_stage.Traverse():
            for attr in prim.GetAttributes():
                if attr.GetName().startswith("xformOp:"):
                    usd_samples.update(attr.GetTimeSamples())
        usd_span = (usd_stage.GetStartTimeCode(), usd_stage.GetEndTimeCode())
        usd_codes = [
            round(s.get(edge, -1) * usd_rate, 6)
            for s in usd_shots.get("shots") or []
            for edge in ("start", "end")
        ]
    check(
        "each shot's range lands on the USD stage's own samples, inside its range",
        bool(usd_codes)
        and all(c in usd_samples and usd_span[0] <= c <= usd_span[1] for c in usd_codes),
        f"codes={usd_codes} span={usd_span} samples={sorted(usd_samples)[:8]}..",
    )
    # A shot store that cannot be read stops no USD export: its sampling probe
    # says the error and states no shot's range. FbxUtils.declared_takes
    # raises it, so an FBX that splits takes never ships one whole-timeline
    # take in their place (mirror of mayatk's).
    from unittest import mock as _st_mock

    def _st_unreadable(*_args, **_kwargs):
        raise RuntimeError("an unreadable shot store")

    _st_raised = False
    with _st_mock.patch.object(ptk.ShotStore, "declared_takes", _st_unreadable):
        try:
            FbxUtils.declared_takes()
        except RuntimeError:
            _st_raised = True
        _st_ok = SceneExporter().perform_export(
            export_dir=out_dir,
            objects=[shot_cube],
            output_name="takes_usd_unreadable",
            export_visible=True,
            tasks={"output_format": "usd", "export_data_node": True},
        )
    check("FbxUtils.declared_takes raises a shot store that cannot be read", _st_raised)
    check("a shot store that cannot be read stops no USD export", _st_ok is True, f"result={_st_ok}")

    reset_scene()
    for a in list(bpy.data.actions):
        bpy.data.actions.remove(a)
    imported = FbxUtils.import_fbx(takes_file, use_custom_props=True)
    take_actions = sorted(a.name for a in bpy.data.actions)
    # Read from the file: one take per shot, in timeline order, each
    # declaring its shot's range, and no whole-timeline take (2026-11-05).
    # import_fbx merges the per-shot takes into one action.
    shipped_file = ptk.FbxFile.load(takes_file)
    shipped = shipped_file.take_names()
    shipped_windows = {
        name: tuple(round(t * scene.render.fps) for t in span)
        for name, span in shipped_file.take_windows().items()
    }
    check(
        "a scene with shots ships exactly one take per shot, named after it, "
        "spanning its range, and no whole-timeline take",
        shipped == ["open", "close"]
        and shipped_windows == {"open": (1, 10), "close": (20, 30)},
        f"{shipped} {shipped_windows} {take_actions}",
    )
    icarrier2 = next((o for o in imported if o.name.startswith(DataNodes.EXPORT)), None)
    meta_raw = icarrier2.get("animation") if icarrier2 else None
    check(
        "the takes task alone ships the carrier with the joinable shot record",
        bool(meta_raw)
        and [s["clip"] for s in json.loads(meta_raw)["shots"]] == ["open", "close"],
        f"{meta_raw!r}",
    )
    check(
        "the record (v3) carries per shot its clip and description and nothing "
        "else, the scene's rate (for a GLB), and no retired fbx_takes ships",
        bool(meta_raw)
        and json.loads(meta_raw)
        == {
            "version": ptk.SceneRecords.SHOTS.version,
            "shots": [
                {"clip": "open"},
                {"clip": "close", "description": "The door shuts."},
            ],
            "fps": bpy.context.scene.render.fps / bpy.context.scene.render.fps_base,
        }
        and "fbx_takes" not in icarrier2.keys(),
        f"{meta_raw!r} {sorted(icarrier2.keys()) if icarrier2 else None}",
    )

    # A retired Animation Clips mode (a preset's "full") is ignored: the export
    # still ships one take per shot, and the record states no mode. Added:
    # 2026-11-05 (was: a Full Sequence Only export declared its mode).
    reset_scene()
    for a in list(bpy.data.actions):
        bpy.data.actions.remove(a)
    bpy.ops.mesh.primitive_cube_add()
    full_cube = bpy.context.active_object
    full_cube.name = "FullSequenceCube"
    for frame, x in ((1, 0.0), (30, 4.0)):
        full_cube.location.x = x
        full_cube.keyframe_insert("location", frame=frame)
    takes_store.publish_export_view()
    full_result = SceneExporter().perform_export(
        export_dir=out_dir,
        objects=[full_cube],
        output_name="takes_full_test",
        export_visible=True,
        tasks={"export_data_node": True, "apply_declared_takes": "full"},
    )
    full_data = SceneDataSidecar.read_data(os.path.join(out_dir, "takes_full_test.fbx"))
    full_meta = (full_data or {}).get("animation") or {}
    full_takes = ptk.FbxFile.load(
        os.path.join(out_dir, "takes_full_test.fbx"), raw_payloads=False
    ).take_names()
    check(
        "a retired 'full' mode still ships one take per shot, and no mode is declared",
        full_result is True
        and full_takes == ["open", "close"]
        and "clip_mode" not in full_meta,
        f"result={full_result} takes={full_takes} meta={full_meta!r}",
    )

    # An empty store publishes a CLEAR; the takes task then finds no channel
    # and the export ships a plain single-take file.
    for sid in [s.shot_id for s in list(takes_store.shots)]:
        takes_store.remove_shot(sid)
    takes_store.publish_export_view()
    reset_scene()
    for a in list(bpy.data.actions):
        bpy.data.actions.remove(a)
    bpy.ops.mesh.primitive_cube_add()
    plain_cube = bpy.context.active_object
    plain_cube.name = "PlainCube"
    for frame, x in ((1, 0.0), (10, 2.0)):
        plain_cube.location.x = x
        plain_cube.keyframe_insert("location", frame=frame)
    exp_plain = SceneExporter()
    result = exp_plain.perform_export(
        export_dir=out_dir,
        objects=[plain_cube],
        output_name="takes_none_test",
        export_visible=True,
        tasks={"apply_declared_takes": True, "export_data_node": True},
    )
    none_file = os.path.join(out_dir, "takes_none_test.fbx")
    none_takes = (
        ptk.FbxFile.load(none_file, raw_payloads=False).take_names()
        if os.path.isfile(none_file)
        else None
    )
    check(
        "a scene with no shots ships one whole-timeline take (the task no-ops)",
        result is True and FbxUtils._pending_takes is None and len(none_takes) == 1,
        f"result={result} takes={none_takes}",
    )

    # The rate is the scene's animation's, not its shots': an animated scene
    # with no shots ships the record, no shots and its rate -- the FBX's time
    # mode -- and its GLB carries it as it stands; a scene that animates
    # nothing ships none. Added: 2026-11-05.
    def _carried_record(path):
        values = [
            v
            for v in ptk.FbxFile.load(path, raw_payloads=False).user_properties(
                ptk.SceneRecords.SHOTS.key
            )
            if isinstance(v, (bytes, bytearray)) and v.strip()
        ]
        return json.loads(bytes(values[0]).decode("utf-8")) if values else None

    _none_rate = bpy.context.scene.render.fps / bpy.context.scene.render.fps_base
    _none_record = _carried_record(none_file) if os.path.isfile(none_file) else None
    check(
        "an animated scene with no shots ships the record: no shots, the scene's "
        "rate, the FBX's own time mode",
        _none_record
        == {"version": ptk.SceneRecords.SHOTS.version, "shots": [], "fps": _none_rate}
        and abs(
            (ptk.FbxFile.load(none_file, raw_payloads=False)._fps() or 0) - _none_rate
        )
        < 1e-3,
        f"{_none_record}",
    )
    if ptk.MeshConvert.resolve_binary(required=False, auto_install=False):
        SceneExporter().perform_export(
            export_dir=out_dir,
            objects=[plain_cube],
            output_name="takes_none_glb",
            export_visible=True,
            tasks={"apply_declared_takes": True, "export_data_node": True, "output_format": "fbx_glb"},
        )
        _none_glb = os.path.join(out_dir, "takes_none_glb.glb")
        _none_carried = None
        if os.path.isfile(_none_glb):
            with ptk.MeshConvert.open_glb(_none_glb) as _edit:
                _none_carried = ptk.SceneRecords.glb_block(
                    _edit.gltf, ptk.SceneRecords.SHOTS
                )
        check(
            "its GLB carries that record as it stands: the rate, no shots",
            _none_carried
            == {"version": ptk.SceneRecords.SHOTS.version, "shots": [], "fps": _none_rate},
            f"{_none_carried}",
        )
    bpy.ops.mesh.primitive_cube_add()
    static_cube = bpy.context.active_object
    static_cube.name = "StaticCube"
    plain_cube.animation_data_clear()
    SceneExporter().perform_export(
        export_dir=out_dir,
        objects=[static_cube],
        output_name="takes_static",
        export_visible=True,
        tasks={"apply_declared_takes": True, "export_data_node": True},
    )
    # What the write carries decides, not the scene: the same animated,
    # shotless cube exported through a preset with animation off
    # (bake_anim=False) ships no record. Added: 2026-11-05.
    for _o in list(bpy.context.selected_objects):
        _o.select_set(False)
    plain_cube.location.x = 0.0
    plain_cube.keyframe_insert("location", frame=1)
    plain_cube.location.x = 2.0
    plain_cube.keyframe_insert("location", frame=10)
    SceneExporter.save_fbx_preset("no_anim_record", {"bake_anim": False})
    SceneExporter().perform_export(
        export_dir=out_dir,
        objects=[plain_cube],
        output_name="takes_anim_off",
        export_visible=True,
        preset_file="no_anim_record",
        tasks={"apply_declared_takes": True, "export_data_node": True},
    )
    _off_file = os.path.join(out_dir, "takes_anim_off.fbx")
    check(
        "an animated scene exported with animation off ships no animation record",
        os.path.isfile(_off_file) and _carried_record(_off_file) is None,
        f"{_carried_record(_off_file) if os.path.isfile(_off_file) else 'no file'}",
    )
    plain_cube.animation_data_clear()
    _static_file = os.path.join(out_dir, "takes_static.fbx")
    check(
        "a scene that animates nothing ships no animation record",
        os.path.isfile(_static_file) and _carried_record(_static_file) is None,
        f"{_carried_record(_static_file) if os.path.isfile(_static_file) else 'no file'}",
    )
    ShotStore.clear_active()
    ShotStore._prefs_dir_override = None

    # ---- ignore_groups match mode: the Groups row's option-box "Aa" toggle -----------
    # Insensitive is the default and the behavior the task shipped with, so the
    # first check pins the contract every existing caller relies on. The dict form
    # is how the panel arms the toggle: TaskFactory unpacks a dict value into the
    # method's kwargs, so the payload key must stay ``names`` -- this parameter was
    # renamed from ``value`` to match mayatk for exactly that reason.
    reset_scene()
    _temp_root = bpy.data.objects.new("TEMP", None)
    bpy.context.collection.objects.link(_temp_root)
    bpy.ops.mesh.primitive_cube_add()
    _scratch = bpy.context.active_object
    _scratch.name = "SCRATCH"
    _scratch.parent = _temp_root
    bpy.ops.mesh.primitive_cube_add()
    _hero = bpy.context.active_object
    _hero.name = "HERO"

    _tm = SceneExporter(log_level="DEBUG").task_manager

    _tm.objects = [_scratch, _hero]
    _tm.ignore_groups("temp")
    check(
        "ignore_groups defaults to case-insensitive ('temp' drops TEMP)",
        _tm.objects == [_hero],
        f"{[o.name for o in _tm.objects]}",
    )

    _tm.objects = [_scratch, _hero]
    _tm.ignore_groups("temp", case_sensitive=True)
    check(
        "case_sensitive=True requires an exact match ('temp' keeps TEMP)",
        _tm.objects == [_scratch, _hero],
        f"{[o.name for o in _tm.objects]}",
    )
    _tm.ignore_groups("TEMP", case_sensitive=True)
    check(
        "case_sensitive=True matches on the exact name",
        _tm.objects == [_hero],
        f"{[o.name for o in _tm.objects]}",
    )

    # The exact payload b000 builds -- guards the ``names`` kwarg key.
    _tm.objects = [_scratch, _hero]
    _tm.run_tasks({"ignore_groups": {"names": "temp", "case_sensitive": True}})
    check(
        "dict payload carries the mode through TaskFactory (no match)",
        _tm.objects == [_scratch, _hero],
        f"{[o.name for o in _tm.objects]}",
    )
    _tm.run_tasks({"ignore_groups": {"names": "TEMP", "case_sensitive": True}})
    check(
        "dict payload carries the mode through TaskFactory (match)",
        _tm.objects == [_hero],
        f"{[o.name for o in _tm.objects]}",
    )

    # The branch every pre-existing caller takes. TaskFactory picks
    # method(value) vs method(**value) off the POSITIONAL parameter COUNT, so
    # adding case_sensitive is precisely what could push a plain string onto the
    # kwargs branch and raise instead of run.
    _tm.objects = [_scratch, _hero]
    _tm.run_tasks({"ignore_groups": "temp"})
    check(
        "a bare string still dispatches at the insensitive default",
        _tm.objects == [_hero],
        f"{[o.name for o in _tm.objects]}",
    )

    _spec = _tm.task_definitions["ignore_groups"]
    check(
        "the Groups row stays a QLineEdit -- the option box hangs off it",
        _spec["widget_type"] == "QLineEdit"
        and _spec["value_method"] == "text"
        and _spec["panel"] == "settings",
        f"{ {k: _spec.get(k) for k in ('widget_type', 'value_method', 'panel')} }",
    )
    reset_scene()

    # ---- ignore_groups patterns are shell-style globs (mirror of mayatk) ------------
    # The field shipped as exact set-membership, so "temp*" matched nothing and
    # every temp_01/temp_02 group had to be listed by hand. Matching now runs
    # through ptk.filter_list, which owns the glob, the comma split and the case
    # fold for every filter field in the ecosystem.
    _roots, _geo = {}, {}
    for _n in ("temp_01", "temp_02", "hull_proxy", "HERO"):
        _root = bpy.data.objects.new(_n, None)
        bpy.context.collection.objects.link(_root)
        bpy.ops.mesh.primitive_cube_add()
        _child = bpy.context.active_object
        _child.name = f"{_n}_geo"
        _child.parent = _root
        _roots[_n], _geo[_n] = _root, _child
    _all = [_geo[n] for n in ("temp_01", "temp_02", "hull_proxy", "HERO")]

    _tm = SceneExporter(log_level="DEBUG").task_manager

    _no_temps = [_geo["hull_proxy"], _geo["HERO"]]
    _no_proxy = [_geo["temp_01"], _geo["temp_02"], _geo["HERO"]]
    _hero = [_geo["HERO"]]
    # (label, pattern, case_sensitive, expected survivors). The last case is the
    # footgun the early return guards: filter_list with no patterns is a no-op
    # returning the list unfiltered, which here would read as every root
    # matching and drop the whole scene out of the export.
    _cases = [
        ("a trailing star matches a name prefix", "temp*", False, _no_temps),
        ("a leading star matches a name suffix", "*_proxy", False, _no_proxy),
        ("'?' matches exactly one character", "temp_0?", False, _no_temps),
        ("wildcards compose with the comma split", "temp*, *_proxy", False, _hero),
        ("no wildcard still matches only that exact name", "temp", False, _all),
        ("case_sensitive=True applies to wildcards", "TEMP*", True, _all),
        ("the insensitive default applies to wildcards", "TEMP*", False, _no_temps),
        ("an all-separator field excludes nothing", " , ,  ", False, _all),
    ]
    for _label, _pattern, _case_sensitive, _expect in _cases:
        _tm.objects = list(_all)
        _tm.ignore_groups(_pattern, case_sensitive=_case_sensitive)
        check(
            f"ignore_groups: {_label}",
            _tm.objects == _expect,
            f"pattern={_pattern!r} -> {[o.name for o in _tm.objects]}",
        )
    reset_scene()

    # ---- check_valid_paths covers the lightmaps the bake markers name (mirror of mayatk) --
    # They have no Image datablock, so the image gate never saw them: a scene
    # migrated with all its textures passed the check and shipped its GLB unlit.
    from blendertk.light_utils.lightmap_baker.lightmap_baker import (
        LightmapBaker as _LmBaker,
    )

    bpy.ops.mesh.primitive_cube_add()
    lm_cube = bpy.context.active_object
    lm_cube.name = "LitCube"
    lm_dir = os.path.join(tmp, "lm")
    os.makedirs(lm_dir, exist_ok=True)
    lm_map = os.path.join(lm_dir, "LitCube_LightMap.exr")
    open(lm_map, "wb").close()
    _LmBaker().commit_lightmap({lm_cube.name: lm_map})
    tm_lm = SceneExporter().task_manager
    tm_lm.objects = [lm_cube]
    passed, msgs = tm_lm.check_valid_paths(True)
    check(
        "check_valid_paths passes a lightmap in its recorded folder",
        passed is True and not any("Lightmap" in m for m in msgs),
        f"msgs={msgs}",
    )
    bpy.ops.mesh.primitive_cube_add()
    other_cube = bpy.context.active_object
    other_cube.name = "NotShipping"
    _LmBaker().commit_lightmap(
        {other_cube.name: os.path.join(tmp, "gone", "NotShipping_LightMap.exr")}
    )
    passed, msgs = tm_lm.check_valid_paths(True)
    check(
        "a lightmap outside the export set is not reported",
        passed is True,
        f"msgs={msgs}",
    )
    os.remove(lm_map)
    passed, msgs = tm_lm.check_valid_paths(True)
    check(
        "check_valid_paths fails a lightmap found nowhere and names the object",
        passed is False
        and any("Missing Lightmap" in m and "LitCube" in m for m in msgs),
        f"msgs={msgs}",
    )
    _LmBaker().revert()
    reset_scene()

    # ---- Bake Range: the one dial that owns the range the export bakes over -------------
    # It used to share the range with apply_declared_takes, which widened to the shot
    # union as an undeclared side effect of SPLITTING -- so clamping an export to its
    # shots meant arming a split you might not want, and which won was decided by
    # TASK_ORDER rather than by anything visible in the panel.  Mirrors mayatk's
    # TestBakeRangeModes.
    from blendertk.anim_utils.shots._shots import ShotStore

    def _br_manager():
        reset_scene()
        ShotStore.clear_active()
        obj = bpy.data.objects.new("br_probe", None)
        bpy.context.collection.objects.link(obj)
        obj.location.x = 0.0
        obj.keyframe_insert(data_path="location", frame=10, index=0)
        obj.location.x = 5.0
        obj.keyframe_insert(data_path="location", frame=200, index=0)
        scene = bpy.context.scene
        scene.frame_start, scene.frame_end = 1, 48
        tm = SceneExporter().task_manager
        tm.objects = [obj]
        return tm, scene

    def _br_shots(*spans):
        store = ShotStore()
        ShotStore.set_active(store)
        for i, (start, end) in enumerate(spans):
            store.define_shot(f"Shot_{i}", start, end)
        return store

    _tm_br, _scene_br = _br_manager()
    _br_shots((20, 60), (80, 120))
    _tm_br.set_bake_animation_range("auto")
    check(
        "Auto clamps the export to the shot union, not the keyed extent",
        (_scene_br.frame_start, _scene_br.frame_end) == (20, 120),
        f"({_scene_br.frame_start},{_scene_br.frame_end})",
    )

    _tm_br, _scene_br = _br_manager()
    _tm_br.set_bake_animation_range("auto")
    check(
        "Auto falls back to the animated extent when the scene declares no shots",
        (_scene_br.frame_start, _scene_br.frame_end) == (10, 200),
        f"({_scene_br.frame_start},{_scene_br.frame_end})",
    )

    _tm_br, _scene_br = _br_manager()
    _br_shots((20, 60))
    _tm_br.set_bake_animation_range("keys")
    check(
        "Keyframe Extent ignores the shots and measures the curves",
        (_scene_br.frame_start, _scene_br.frame_end) == (10, 200),
        f"({_scene_br.frame_start},{_scene_br.frame_end})",
    )

    _tm_br, _scene_br = _br_manager()
    _tm_br.set_bake_animation_range(None)
    check(
        "OFF leaves the scene range alone",
        (_scene_br.frame_start, _scene_br.frame_end) == (1, 48),
        f"({_scene_br.frame_start},{_scene_br.frame_end})",
    )

    _tm_br, _scene_br = _br_manager()
    _br_shots((20, 60))
    _tm_br.set_bake_animation_range(True)
    check(
        "a headless caller's legacy True still reads as the keyframe extent",
        (_scene_br.frame_start, _scene_br.frame_end) == (10, 200),
        f"({_scene_br.frame_start},{_scene_br.frame_end})",
    )

    # A shot can outrun the last keyframe (a hold authored on the sequencer), so a raw
    # override would write a range CLIPPING a clip the same export declared -- metadata
    # describing animation the file does not contain.  Every mode widens instead.
    _tm_br, _scene_br = _br_manager()
    _tm_br._required_range_coverage = (5, 260)
    _tm_br.set_bake_animation_range("keys")
    check(
        "every mode widens to cover a realized take",
        (_scene_br.frame_start, _scene_br.frame_end) == (5, 260),
        f"({_scene_br.frame_start},{_scene_br.frame_end})",
    )

    _tm_br, _scene_br = _br_manager()
    _tm_br._required_range_coverage = (50, 60)
    _tm_br.set_bake_animation_range("keys")
    check(
        "...and never narrows a source that is already wider",
        (_scene_br.frame_start, _scene_br.frame_end) == (10, 200),
        f"({_scene_br.frame_start},{_scene_br.frame_end})",
    )

    _tm_br, _scene_br = _br_manager()
    _tm_br._required_range_coverage = (5, 260)
    _tm_br.objects = list(_tm_br.objects)  # tasks assign this mid-run: no reset
    _kept_mid_run = _tm_br._required_range_coverage == (5, 260)
    _tm_br.begin_run(_tm_br.run)  # the per-run reset
    check(
        "the realized-take range is cleared per run (never leaks to the next export)",
        _kept_mid_run and _tm_br._required_range_coverage is None,
        f"kept mid-run={_kept_mid_run} after={_tm_br._required_range_coverage}",
    )

    # REGRESSION (found while reordering): export_data_node widens the scene range
    # for the render effects of what ships, whose keys can sit OUTSIDE the exported
    # objects' extent (an emissive copy's weight is keyed in its material). Moving
    # the range task last made it overwrite that widen: a 300-400 span was clipped
    # back to the objects' 10-200, so the weight would have shipped as one value.
    # _cover_effect_frames CLAIMS its span through _require_range_coverage as well
    # as widening.
    def _br_glow(manager, name):
        """An emissive weight keyed 300-400 on an object of *manager*'s export set."""
        bpy.ops.mesh.primitive_cube_add()
        obj = bpy.context.active_object
        obj.name = name
        _glowing(obj, f"{name}Mat")
        EmissiveGroups.add_group(f"{name}_on", {obj.name: [0]})
        EmissiveGroups.key_weight(f"{name}_on", value=0.0, frame=300)
        EmissiveGroups.key_weight(f"{name}_on", value=1.0, frame=400)
        manager.objects = list(manager.objects) + [obj]

    _tm_br, _scene_br = _br_manager()
    _br_glow(_tm_br, "BrGlow")
    _tm_br._cover_effect_frames()
    _covered = (_scene_br.frame_start, _scene_br.frame_end)
    _tm_br.set_bake_animation_range("keys")
    check(
        "a render effect's claimed span survives the range task running last",
        _covered == (1, 400) and _scene_br.frame_end >= 400,
        f"covered={_covered} after={(_scene_br.frame_start, _scene_br.frame_end)}",
    )

    # ...including when the scene range ALREADY covers the effects, so
    # _cover_effect_frames takes its no-widen-needed early return: the range task
    # measures the EXPORTED OBJECTS (10-200 here), a different and narrower
    # span, so the claim has to be registered before that return, not after it.
    _tm_br, _scene_br = _br_manager()
    _scene_br.frame_start, _scene_br.frame_end = 1, 500
    _br_glow(_tm_br, "BrGlowInside")
    _tm_br._cover_effect_frames()
    _tm_br.set_bake_animation_range("keys")
    check(
        "an effect span the scene range already covered is still claimed",
        _scene_br.frame_end >= 400,
        f"after={(_scene_br.frame_start, _scene_br.frame_end)}",
    )

    _tm_br, _scene_br = _br_manager()
    _tm_br._require_range_coverage(100, 150)
    _tm_br._require_range_coverage(40, 120)
    check(
        "coverage claims union rather than overwrite each other",
        _tm_br._required_range_coverage == (40, 150),
        f"{_tm_br._required_range_coverage}",
    )

    _tm_br, _scene_br = _br_manager()
    try:
        _tm_br.set_bake_animation_range("widest")
        _br_raised = False
    except ValueError:
        _br_raised = True
    check("an unknown bake range mode raises rather than guessing", _br_raised)

    _br_order = _tm_br.TASK_ORDER
    check(
        "the range task runs AFTER the split, so it can cover the takes it declared",
        _br_order.index("apply_declared_takes")
        < _br_order.index("set_bake_animation_range"),
    )

    _tm_br.set_bake_animation_range("keys")
    _tm_br.run_deferred_restores()
    check(
        "the original frame range is restored once the post-write cleanups run",
        (_scene_br.frame_start, _scene_br.frame_end) == (1, 48),
        f"({_scene_br.frame_start},{_scene_br.frame_end})",
    )

    # Templates persist combos by INDEX, so row 0 and the default index are contracts,
    # and the retired checkbox's objectName must not resolve to the combo (a restored
    # `true` would select index 1 -- a mode nobody chose).
    _br_defs = SceneExporter().task_manager
    _br_spec = _br_defs.task_definitions["set_bake_animation_range"]
    _br_rows = list(ptk.ExportProfile.BAKE_RANGE_OPTIONS.items())
    check(
        "Bake Range is a combo with OFF at index 0, defaulting to Auto",
        _br_spec["widget_type"] == "ComboBox"
        and _br_spec["object_name"] == "bake_range"
        and _br_rows[0] == ("OFF", None)
        and _br_rows[_br_spec["setCurrentIndex"]][1] == "auto",
        f"{_br_spec.get('widget_type')} {_br_spec.get('object_name')} {_br_rows[:2]}",
    )
    check(
        "every Bake Range row is a mode the task accepts",
        sorted(v for v in ptk.ExportProfile.BAKE_RANGE_OPTIONS.values() if v)
        == sorted(_br_defs.BAKE_RANGE_MODES),
    )

    # ---- Optimize Keys levels ------------------------------------------------------------
    from blendertk.anim_utils._anim_utils import AnimUtils as _BrAnimUtils

    _ok_spec = _br_defs.task_definitions["optimize_keys"]
    _ok_rows = list(ptk.ExportProfile.OPTIMIZE_KEYS_OPTIONS.items())
    check(
        "Optimize Keys is a combo defaulting to the old checkbox's level",
        _ok_spec["widget_type"] == "ComboBox"
        and _ok_spec["object_name"] == "optimize_level"
        and _ok_rows[0] == ("OFF", None)
        and _ok_rows[_ok_spec["setCurrentIndex"]][1] == "flat",
        f"{_ok_spec.get('widget_type')} {_ok_spec.get('object_name')} {_ok_rows[:2]}",
    )
    check(
        "every Optimize Keys row is a level AnimUtils knows",
        sorted(v for v in ptk.ExportProfile.OPTIMIZE_KEYS_OPTIONS.values() if v)
        == sorted(_BrAnimUtils.OPTIMIZE_LEVELS),
    )
    check(
        "the level tokens mirror mayatk's exactly (one template, both DCCs)",
        sorted(_BrAnimUtils.OPTIMIZE_LEVELS)
        == ["extremes", "flat", "simplify", "static"],
    )
    check(
        "a bare True still resolves to the pre-levels behavior",
        _BrAnimUtils.resolve_optimize_level(True)
        == dict(_BrAnimUtils.OPTIMIZE_LEVELS[_BrAnimUtils.DEFAULT_OPTIMIZE_LEVEL]),
    )
    check(
        "every falsy value is OFF (None, so a caller SKIPS rather than runs a no-op pass)",
        all(
            _BrAnimUtils.resolve_optimize_level(v) is None for v in (None, False, "", 0)
        ),
    )
    try:
        _BrAnimUtils.resolve_optimize_level("aggressive")
        _ok_raised = False
    except ValueError:
        _ok_raised = True
    check(
        "an unknown optimize level raises rather than silently defaulting", _ok_raised
    )

    # Static Curves Only must keep every flat key of a curve that carries motion.
    reset_scene()
    ShotStore.clear_active()
    _ok_obj = bpy.data.objects.new("ok_probe", None)
    bpy.context.collection.objects.link(_ok_obj)
    for _f, _v in ((1, 0.0), (10, 5.0), (20, 5.0), (30, 5.0), (40, 9.0)):
        _ok_obj.location.x = _v
        _ok_obj.keyframe_insert(data_path="location", frame=_f, index=0)
    for _f in (1, 20, 40):
        _ok_obj.location.y = 0.0
        _ok_obj.keyframe_insert(data_path="location", frame=_f, index=1)

    def _ok_counts():
        counts = {}
        for fc in _BrAnimUtils.get_fcurves([_ok_obj]):
            counts[fc.array_index] = len(fc.keyframe_points)
        return counts

    _before = _ok_counts()
    _tm_ok = SceneExporter().task_manager
    _tm_ok.objects = [_ok_obj]
    _tm_ok.optimize_keys(None)
    check(
        "OFF touches nothing",
        _ok_counts() == _before,
        f"{_ok_counts()} != {_before}",
    )
    _tm_ok.optimize_keys("static")
    _after_static = _ok_counts()
    check(
        "Static Curves Only drops the static curve and keeps every flat key",
        1 not in _after_static and _after_static.get(0) == 5,
        f"{_after_static}",
    )
    _tm_ok.optimize_keys("flat")
    check(
        "...and Static + Flat Keys then drops the redundant interior key of the hold",
        _ok_counts().get(0) == 4,
        f"{_ok_counts()}",
    )
    reset_scene()
    ShotStore.clear_active()

    # ---- progress stream (mirror of mayatk, 2026-09-04): ONE (current, total, message)
    # feed drives the panel footer's bar; a False from it cancels before the write and is
    # only reported after it. -----------------------------------------------------------
    bpy.ops.mesh.primitive_cube_add()
    _pcube = bpy.context.active_object
    _pcube.name = "ProgressCube"
    _pdir = os.path.join(tmp, "progress")
    os.makedirs(_pdir, exist_ok=True)
    _events = []
    _presult = SceneExporter().perform_export(
        export_dir=_pdir,
        objects=[_pcube],
        output_name="progress_test",
        progress_callback=lambda c, t, m: _events.append((c, t, m)),
    )
    _currents = [c for c, _, _ in _events]
    _pmsgs = [m for _, _, m in _events if m]
    check(
        "perform_export reports one monotonic (current, total, message) stream ending at total/total",
        _presult is True
        and bool(_events)
        and _currents == sorted(_currents)
        # Two phases and the three tasks every FBX write runs, armed by
        # ExportRun.from_tasks: the take split (since 2026-11-05), the LOD
        # read (since 2026-11-10) and the maps' own names (since 2026-12-07).
        and {t for _, t, _ in _events} == {5}
        and _events[-1][:2] == (5, 5)
        and any(m.startswith("Writing FBX") for m in _pmsgs)
        and any(m.startswith("Writing scene sidecar") for m in _pmsgs),
        f"result={_presult} events={_events}",
    )
    _cresult = SceneExporter().perform_export(
        export_dir=_pdir,
        objects=[_pcube],
        output_name="progress_cancelled",
        progress_callback=lambda c, t, m: not (m or "").startswith("Writing"),
    )
    check(
        "a False from progress_callback before the write cancels: False, nothing written",
        _cresult is False
        and not os.path.isfile(os.path.join(_pdir, "progress_cancelled.fbx")),
        f"result={_cresult}",
    )
    _lresult = SceneExporter().perform_export(
        export_dir=_pdir,
        objects=[_pcube],
        output_name="progress_late",
        progress_callback=lambda c, t, m: (
            not (m or "").startswith("Writing scene sidecar")
        ),
    )
    check(
        "a False after the write began is reported, not honoured: the deliverable is finished",
        _lresult is True and os.path.isfile(os.path.join(_pdir, "progress_late.fbx")),
        f"result={_lresult}",
    )

    # ---- the export bracket: every stager a publish prepares is finished -----------------
    # REGRESSION (2026-09-18): the run never opened FbxUtils' bracket, so the session
    # stagers export_data_node's publish prepared (the shadow preview stands down for
    # the write) were never finished -- on a completed run or on one stopped before
    # its write. Pinned with a probe stager: the shadow preview's own pair is
    # test_shadow_preview's, and headless it cannot draw.
    _stages = []
    _bracket_file = os.path.join(_pdir, "bracket_probe.fbx")
    FbxUtils.register_export_stager(
        "probe_stager",
        prepare=lambda: _stages.append(("prepare", os.path.isfile(_bracket_file))),
        finish=lambda: _stages.append(("finish", os.path.isfile(_bracket_file))),
    )
    try:
        _bresult = SceneExporter().perform_export(
            export_dir=_pdir,
            objects=[_pcube],
            output_name="bracket_probe",
            tasks={"export_data_node": True},
        )
        check(
            "a completed run finishes its stagers AFTER the file is written",
            _bresult is True
            and ("prepare", False) in _stages
            and bool(_stages)
            and _stages[-1] == ("finish", True)
            and FbxUtils._export_depth == 0,
            f"result={_bresult} stages={_stages} depth={FbxUtils._export_depth}",
        )
        # Export Scene Data Node off: the takes task publishes instead, before
        # the checks, and what it staged stays staged through the write.
        os.remove(_bracket_file)
        _stages.clear()
        _tresult = SceneExporter().perform_export(
            export_dir=_pdir,
            objects=[_pcube],
            output_name="bracket_probe",
            tasks={"export_data_node": False},
        )
        check(
            "a run without the carrier task keeps its stagers down until the file is written",
            _tresult is True
            and _stages.count(("prepare", False)) > 1
            and ("finish", False) not in _stages
            and _stages[-1] == ("finish", True),
            f"result={_tresult} stages={_stages}",
        )
        _stages.clear()
        _sresult = SceneExporter().perform_export(
            export_dir=_pdir,
            objects=[_pcube],
            output_name="bracket_stopped",
            tasks={"export_data_node": True},
            # Stop at the first tick after the publish staged: before the write.
            progress_callback=lambda c, t, m: not _stages,
        )
        check(
            "a run stopped before its write still finishes what its publish prepared",
            _sresult is False
            and bool(_stages)
            and _stages[0][0] == "prepare"
            and _stages[-1][0] == "finish"
            and FbxUtils._export_depth == 0,
            f"result={_sresult} stages={_stages} depth={FbxUtils._export_depth}",
        )
    finally:
        FbxUtils.unregister_export_stager("probe_stager")
    reset_scene()

    # ---- Output Filename: one wildcard for the default, {tokens} for the rest -------------
    # The field composes LAST — after the RegEx, which shapes the default name the
    # wildcard stands for. Mirrors mayatk's test_scene_exporter.py.
    _ndir = os.path.join(tmp, "names")
    os.makedirs(_ndir, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=os.path.join(_ndir, "test_scene.blend"))

    def _stem_for(output_name):
        """The stem the panel would write for *output_name*."""
        _e = SceneExporter()
        _e.export_dir = _ndir
        _e.output_name = output_name
        return os.path.splitext(os.path.basename(_e.generate_export_path()))[0]

    def _regex_folded(pattern):
        """*pattern* with a saved RegEx field folded in, as the panel migrates it."""
        return ptk.ExportProfile.fold_legacy_naming(pattern, name_regex="test_->prod_")

    for _pattern, _expected in (
        (None, "test_scene"),
        ("", "test_scene"),
        ("*", "test_scene"),
        ("*_export", "test_scene_export"),
        ("WIP_*", "WIP_test_scene"),
        ("WIP_*_export", "WIP_test_scene_export"),
        ("asset", "asset"),  # no wildcard — a literal name
    ):
        _got = _stem_for(_pattern)
        check(
            f"output name {_pattern!r} resolves to {_expected!r}",
            _got == _expected,
            f"got={_got!r}",
        )

    _got = _stem_for("{folder}_{scene}")
    check(
        "{tokens} fill from the .blend",
        _got == f"{os.path.basename(_ndir)}_test_scene",
        f"got={_got!r}",
    )
    _got = _stem_for("{nope}_x")
    check(
        "an unsupported token is left in the name as typed",
        _got == "{nope}_x",
        f"got={_got!r}",
    )
    _got = _stem_for(_regex_folded("WIP_*"))
    check(
        "the wildcard resolves AFTER the regex, which shapes the default name",
        _got == "WIP_prod_scene",
        f"got={_got!r}",
    )
    _got = _stem_for(_regex_folded("test_asset"))
    check(
        "a literal name is the user's explicit choice — the regex leaves it be",
        _got == "test_asset",
        f"got={_got!r}",
    )
    _got = _stem_for(_regex_folded("{scene}_my text"))
    check(
        "the regex shapes {scene} too — every token spelling the file name carries it",
        _got == "prod_scene_my text",
        f"got={_got!r}",
    )
    _got = _stem_for("*_v{n:03d}")
    check(
        "a {n} counter versions the export", _got == "test_scene_v001", f"got={_got!r}"
    )
    open(os.path.join(_ndir, "test_scene_v003.fbx"), "w").close()
    _got = _stem_for("*_v{n:03d}")
    check(
        "the counter takes the next free version",
        _got == "test_scene_v004",
        f"got={_got!r}",
    )
    open(os.path.join(_ndir, "test_scene_v006.glb"), "w").close()
    _e = SceneExporter()
    _glb = _e.resolve_export_path("*_v{n:03d}", _ndir, output_format="glb")
    _pair = _e.resolve_export_path("*_v{n:03d}", _ndir, output_format="fbx_glb")
    check(
        "a GLB-only export counts .glb siblings; FBX + GLB versions as one pair",
        [os.path.basename(p) for p in _glb["paths"]] == ["test_scene_v007.glb"]
        and [os.path.basename(p) for p in _pair["paths"]]
        == ["test_scene_v007.fbx", "test_scene_v007.glb"],
        f"glb={_glb['paths']} pair={_pair['paths']}",
    )
    # perform_export refuses a caller's removed tasks["version"] (it folded into
    # the name with a notice until pythontk 0.19.0): the run stops before a path
    # resolves, and the log names the key and the counter replacing it -- never
    # an unversioned write under a name the caller did not ask for (mirror of
    # mayatk).
    import logging as _version_logging

    class _VersionLog(_version_logging.Handler):
        def __init__(self):
            super().__init__(level=_version_logging.ERROR)
            self.messages = []

        def emit(self, record):
            self.messages.append(record.getMessage())

    _e = SceneExporter()
    _vlog = _VersionLog()
    _e.logger.addHandler(_vlog)
    try:
        _refused = _e.perform_export(
            export_dir=_ndir,
            objects=[],
            output_name="WIP_*",
            tasks={"version": "{stem}_v{n:03d}"},
        )
    finally:
        _e.logger.removeHandler(_vlog)
    check(
        "perform_export refuses the removed tasks['version'] by name, before a path",
        _refused is False
        and not getattr(_e, "export_path", None)
        and any(
            "tasks['version']" in m and "*_v{n:03d}" in m for m in _vlog.messages
        ),
        f"result={_refused!r} messages={_vlog.messages}",
    )
    check(
        "the naming state perform_export used to stamp is gone",
        not hasattr(SceneExporter, "timestamp")
        and not hasattr(SceneExporter, "name_regex"),
    )
    import logging as _layout_logging

    from blendertk.env_utils.scene_exporter.task_manager import (
        TaskManager as _LayoutTasks,
    )

    check(
        "the Version row and the Timestamp checkbox are folded into the filename",
        "version"
        not in _LayoutTasks(_layout_logging.getLogger("layout")).task_definitions
        and "n" in SceneExporter.NAME_TOKENS,
    )
    for _stale in ("test_scene_v003.fbx", "test_scene_v006.glb"):
        os.remove(os.path.join(_ndir, _stale))
    _got = _stem_for("*_a?b")
    check(
        "a character illegal in a filename cannot reach the write",
        _got == "test_scene_ab",
        f"got={_got!r}",
    )
    bpy.ops.wm.read_factory_settings(use_empty=True)
    reset_scene()

    # --- hierarchy baseline across a Save As (mirror of mayatk, 2026-09-24) -------
    # A module saved as a new module carried its source's record, and the copy's
    # first export was diffed against what the SOURCE exported. The record names
    # the file that recorded it; one whose writer is another .blend still on disk
    # is set aside, and the copy's first export replaces it rather than merging.
    # Last in the suite: a saved .blend would leak into every block after it.
    from blendertk.env_utils.hierarchy_sync.hierarchy_baseline import (
        HierarchyBaseline as _HB,
    )

    _fk_dir = os.path.join(tmp, "fork")
    os.makedirs(_fk_dir, exist_ok=True)
    _fk_tm = SceneExporter().task_manager
    _fk_src = bpy.data.objects.new("SourceModule", None)
    bpy.context.scene.collection.objects.link(_fk_src)
    bpy.ops.wm.save_as_mainfile(filepath=os.path.join(_fk_dir, "source_module.blend"))
    _fk_tm.objects = [_fk_src]
    _fk_tm.run = _fk_tm.run.replace(export_path=os.path.join(_fk_dir, "source.fbx"))
    _fk_tm.write_scene_data_sidecar()
    _fk_source = _HB.read()
    check(
        "a saved file's baseline is its own",
        bool(_fk_source) and _HB.inherited_from() is None,
        f"read={sorted(_fk_source)} from={_HB.inherited_from()!r}",
    )

    bpy.ops.wm.save_as_mainfile(filepath=os.path.join(_fk_dir, "copy_module.blend"))
    _fk_from = _HB.inherited_from()
    check(
        "a Save As copy sets its source's baseline aside, naming the source",
        _HB.read() == set() and (_fk_from or "").endswith("source_module.blend"),
        f"read={sorted(_HB.read())} from={_fk_from!r}",
    )

    _fk_copy_obj = bpy.data.objects.new("CopyModule", None)
    bpy.context.scene.collection.objects.link(_fk_copy_obj)
    _fk_tm.objects = [_fk_copy_obj]
    _fk_tm.run = _fk_tm.run.replace(export_path=os.path.join(_fk_dir, "copy.fbx"))
    _fk_tm.write_scene_data_sidecar()
    _fk_copy = _HB.read()
    check(
        "the copy's first export records its own baseline, not a merge",
        bool(_fk_copy) and not (_fk_copy & _fk_source) and _HB.inherited_from() is None,
        f"copy={sorted(_fk_copy)} source={sorted(_fk_source)}",
    )

    # Only THIS deliverable's sidecar is adopted: every module can export into
    # one folder, and a neighbor's sidecar there is the neighbor's history.
    _DN.write(ptk.Scope.PRIVATE, _HB.ATTR_NAME, "")
    with open(os.path.join(_fk_dir, ".neighbour.scene_data.json"), "w") as _fk_f:
        json.dump({"format": 3, "hierarchy": {"paths": ["NeighbourPart"]}}, _fk_f)
    _fk_tm.write_scene_data_sidecar()
    check(
        "a neighbouring deliverable's sidecar is never adopted",
        bool(_HB.read()) and "NeighbourPart" not in _HB.read(),
        str(sorted(_HB.read())),
    )

    # A legacy (unstamped) record covering two deliverables is set aside; the
    # first export adopts ITS sidecar and records its scope alone, and the
    # second deliverable's history must still come from its own sidecar -- an
    # all-or-nothing adoption refused it once the record held the first, and
    # its next export had nothing to diff (mayatk mirror).
    _lg = {}
    for _lg_name, _lg_parent in (
        ("LegacyA", None),
        ("LegacyA_part", "LegacyA"),
        ("LegacyB", None),
        ("LegacyB_blade", "LegacyB"),
        ("LegacyB_hilt", "LegacyB"),
    ):
        _lg[_lg_name] = bpy.data.objects.new(_lg_name, None)
        bpy.context.scene.collection.objects.link(_lg[_lg_name])
        if _lg_parent:
            _lg[_lg_name].parent = _lg[_lg_parent]
    _lg_a = [_lg["LegacyA"], _lg["LegacyA_part"]]
    _lg_b = [_lg["LegacyB"], _lg["LegacyB_blade"], _lg["LegacyB_hilt"]]
    _lg_paths_a = SceneDataSidecar.build_full_path_set(_lg_a)
    _lg_paths_b = SceneDataSidecar.build_full_path_set(_lg_b)
    ptk.SceneRecords.HIERARCHY_BASELINE.save(
        _DN, ptk.HierarchyBaseline.encode(_lg_paths_a | _lg_paths_b)
    )
    for _lg_stem, _lg_paths in (("legacy_a", _lg_paths_a), ("legacy_b", _lg_paths_b)):
        with open(os.path.join(_fk_dir, f".{_lg_stem}.scene_data.json"), "w") as _lg_f:
            json.dump({"format": 3, "hierarchy": {"paths": sorted(_lg_paths)}}, _lg_f)
    _fk_tm.objects = _lg_a
    _fk_tm.run = _fk_tm.run.replace(export_path=os.path.join(_fk_dir, "legacy_a.fbx"))
    _fk_tm.write_scene_data_sidecar()
    _lg_adopted = _HB.adopt_sidecar(os.path.join(_fk_dir, "legacy_b.fbx"))
    bpy.data.objects.remove(_lg["LegacyB_blade"], do_unlink=True)
    _lg_diff = _HB.compare(
        SceneDataSidecar.build_full_path_set([_lg["LegacyB"], _lg["LegacyB_hilt"]])
    )
    check(
        "a legacy baseline's second deliverable is still diffed after the first's export",
        _lg_adopted
        and not _lg_diff[3]
        and any(p.endswith("LegacyB_blade") for p in _lg_diff[1]),
        f"adopted={_lg_adopted} diff={_lg_diff}",
    )

    # ---- a shot's visibility gate opens on its take's window (2026-10-04) --------------
    # Blender's split bakes every frame of a take's window, so the converter opens
    # each clip at the window's start; the gate was placed against the take's first
    # AUTHORED key and lost ShotB's visible run (hidden from 21, not from 30). The
    # conversion notes each clip with its take, measured off the FBX it reads.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    reset_scene()
    from blendertk import ShotStore
    from blendertk.mat_utils.render_opacity.render_effects import (
        RenderEffects as _GateRE,
    )

    _gs = bpy.context.scene
    _gs.render.fps, _gs.render.fps_base = 24, 1.0
    bpy.ops.mesh.primitive_cube_add()
    _g_mover = bpy.context.active_object
    _g_mover.name = "gate_mover"
    for _f, _x in ((1, 0.0), (40, 5.0)):
        _g_mover.location.x = _x
        _g_mover.keyframe_insert("location", index=0, frame=_f)
    bpy.ops.mesh.primitive_cube_add(location=(0, 4, 0))
    _g_blink = bpy.context.active_object
    _g_blink.name = "gate_blink"
    for _f, _hidden in ((1, False), (30, True)):
        _g_blink.hide_render = _hidden
        _g_blink.keyframe_insert("hide_render", frame=_f)
    for _kp in _GateRE._fcurve(_g_blink, _GateRE.VIS_PATH).keyframe_points:
        _kp.interpolation = "CONSTANT"
    _g_blink.hide_render = False
    ShotStore._prefs_dir_override = os.path.join(tmp, "gate_prefs")
    ShotStore.clear_active()
    _g_store = ShotStore.active()
    for _name, _start, _end in (("ShotA", 1, 20), ("ShotB", 21, 40)):
        _g_store.define_shot(_name, _start, _end, objects=["gate_mover", "gate_blink"])
    _g_store.publish_export_view()
    _g_dir = os.path.join(tmp, "gate_export")
    os.makedirs(_g_dir, exist_ok=True)
    SceneExporter().perform_export(
        export_dir=_g_dir,
        objects=[_g_mover, _g_blink],
        output_name="gate",
        export_visible=True,
        tasks={
            "export_data_node": True,
            "output_format": "fbx_glb",
        },
    )
    _g_switch = None
    with ptk.MeshConvert.open_glb(os.path.join(_g_dir, "gate.glb")) as _g_edit:
        _g_reader = ptk.GlbReader(_g_edit)
        _g_anim = _g_reader.animation("ShotB") or {}
        _g_blink_index = _g_reader.node_index("gate_blink")
        for _ch in _g_anim.get("channels") or []:
            _target = _ch.get("target") or {}
            if _target.get("node") != _g_blink_index or _target.get("path") != "scale":
                continue
            _sampler = _g_anim["samplers"][_ch.get("sampler", 0)]
            for _t, _v in zip(
                _g_reader.accessor(_sampler["input"]),
                _g_reader.accessor(_sampler["output"]),
            ):
                if not any(_v):
                    _g_switch = 21 + _t[0] * 24
                    break
    check(
        "a shot's visibility gate opens on its take's window: hidden from frame 30",
        _g_switch is not None and abs(_g_switch - 30) < 0.5,
        f"ShotB hides at frame {_g_switch}",
    )

    # ---- one take per shot, in both files (2026-11-05) ---------------------------
    # The FBX ships one take per shot and no whole-timeline take, and the GLB
    # built from it converts each take as one animation, named after its shot:
    # no clip is cut from a whole-timeline stack. Mirror of mayatk's.
    def _clip_lists(stem):
        _fbx = ptk.FbxFile.load(os.path.join(_g_dir, f"{stem}.fbx"), raw_payloads=False)
        takes = _fbx.take_names()
        with ptk.MeshConvert.open_glb(os.path.join(_g_dir, f"{stem}.glb")) as edit:
            clips = [a.get("name") for a in edit.gltf.get("animations") or []]
            block = ptk.SceneRecords.glb_block(edit.gltf, ptk.SceneRecords.SHOTS)
        return takes, clips, block, _fbx._fps()

    _g_takes, _g_clips, _g_block, _g_fbx_rate = _clip_lists("gate")
    check(
        "the FBX ships one take per shot and no whole-timeline take",
        _g_takes == ["ShotA", "ShotB"],
        f"{_g_takes}",
    )
    _g_scene_rate = _gs.render.fps / _gs.render.fps_base
    check(
        "the GLB built from the per-shot FBX has one animation per shot, named "
        "after it, and carries the animation record itself (v2): its shots by "
        "clip name and the scene's rate, the FBX's time mode",
        _g_clips == ["ShotA", "ShotB"]
        and (_g_block or {}).get("version") == ptk.SceneRecords.SHOTS.version
        and set(_g_block or {}) == {"version", "shots", "fps"}
        and [s["clip"] for s in (_g_block or {}).get("shots") or []]
        == ["ShotA", "ShotB"]
        and abs((_g_block or {}).get("fps", 0) - _g_scene_rate) < 1e-3
        and abs((_g_fbx_rate or 0) - _g_scene_rate) < 1e-3,
        f"glb={_g_clips} record={_g_block} fbx rate={_g_fbx_rate}",
    )
    _g_verdict = ptk.ExportVerifier(
        glb=os.path.join(_g_dir, "gate.glb"), fbx=os.path.join(_g_dir, "gate.fbx")
    ).run(
        [
            "check_fbx_takes",
            "check_clips_vs_takes",
            "check_fbx_take_channels",
            "check_glb_shot_clips",
            "check_animation_rate",
        ]
    )
    check(
        "the deliverable gates pass the per-shot files (takes, clips, channels, "
        "the record's clips and rate)",
        [row.status for row in _g_verdict.rows] == ["PASS"] * 5,
        _g_verdict.summary(),
    )

    # ---- Bake Range Auto over a wider scene range: each take keeps its shot ------------
    _gs.frame_start, _gs.frame_end = 1, 250
    SceneExporter().perform_export(
        export_dir=_g_dir,
        objects=[_g_mover, _g_blink],
        output_name="gate_auto",
        export_visible=True,
        tasks={
            "export_data_node": True,
            "set_bake_animation_range": "auto",
            "output_format": "fbx_glb",
        },
    )
    _g_auto = ptk.FbxFile.load(os.path.join(_g_dir, "gate_auto.fbx"), raw_payloads=False)
    _g_auto_windows = {
        name: tuple(round(t * 24) for t in span)
        for name, span in _g_auto.take_windows().items()
    }
    check(
        "Bake Range Auto over a wider scene range: each take spans its shot alone",
        _g_auto_windows == {"ShotA": (1, 20), "ShotB": (21, 40)},
        f"{_g_auto_windows}",
    )
    ShotStore.clear_active()
    ShotStore._prefs_dir_override = None

    bpy.ops.wm.read_factory_settings(use_empty=True)
    reset_scene()

    # ---- an export ships the curves of its own objects only (2026-10-05) ---------------
    # The export of one object once shipped another's opacity curve -- which an engine
    # plays on whatever carries the name -- and widened the bake range to that object's
    # keys. The record is scoped to what ships.
    for _o in (bpy.data.objects, bpy.data.actions):
        for _block in list(_o):
            _o.remove(_block)
    bpy.ops.mesh.primitive_cube_add()
    _px_ship = bpy.context.active_object
    _px_ship.name = "EffectShipped"
    bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0))
    _px_other = bpy.context.active_object
    _px_other.name = "EffectOther"
    for _o in (_px_ship, _px_other):
        for _f, _a in ((1, 1.0), (10, 0.0)):
            _o["opacity"] = _a
            _o.keyframe_insert('["opacity"]', frame=_f)
    _px_dir = os.path.join(tmp, "effect_scope")
    os.makedirs(_px_dir, exist_ok=True)
    SceneExporter().perform_export(
        export_dir=_px_dir,
        objects=[_px_ship],
        output_name="effect_scope",
        export_visible=True,
        tasks={"export_data_node": True},
    )
    _px_curves = ptk.MeshConvert.record_curves(
        ptk.SceneRecords.VISIBILITY.without_ids(ptk.FbxMedia.record(
            os.path.join(_px_dir, "effect_scope.fbx"), ptk.SceneRecords.VISIBILITY.key
        ))
    )
    check(
        "an export's record states its own objects' curves, never another's",
        set(_px_curves.get("", {})) == {("EffectShipped", "opacity")},
        f"{_px_curves}",
    )

    # A shotless USD plays them on the frames the scene does (2026-12-06, mirror of
    # mayatk's): the layer samples only what moves, the records count from the range.
    _uw_scene = bpy.context.scene
    _uw_range = (_uw_scene.frame_start, _uw_scene.frame_end)
    _uw_scene.frame_start, _uw_scene.frame_end = 1, 30
    for _f, _x in ((10, 0.0), (20, 5.0)):
        _px_other.location.x = _x
        _px_other.keyframe_insert("location", index=0, frame=_f)
    for _f, _a in ((1, 1.0), (10, 1.0), (12, 1.0), (18, 0.0)):
        _px_other["opacity"] = _a
        _px_other.keyframe_insert('["opacity"]', frame=_f)
    _uw_exporter = SceneExporter()
    _uw_ok = _uw_exporter.perform_export(
        export_dir=_px_dir,
        objects=[_px_other],
        output_name="usd_window",
        export_visible=True,
        tasks={"output_format": "usd", "export_data_node": True},
    )
    _uw_seen = None
    if _uw_ok:
        from pxr import Usd

        _uw_stage = Usd.Stage.Open(_uw_exporter.export_path)
        _uw_prims = [p for p in _uw_stage.Traverse() if p.GetName() == "EffectOther" and p.HasAttribute("visibility")]
        _uw_seen = (
            _uw_stage.GetStartTimeCode(),
            _uw_stage.GetEndTimeCode(),
            [_uw_prims[0].GetAttribute("visibility").Get(f) for f in (1, 12, 17, 18, 30)] if _uw_prims else None,
        )
    check(
        "a shotless USD plays its effects on the frames the scene does",
        _uw_seen == (1, 30, ["inherited"] * 3 + ["invisible"] * 2),
        f"result={_uw_ok} seen={_uw_seen}",
    )
    _uw_scene.frame_start, _uw_scene.frame_end = _uw_range

    # ---- a module's carrier in the export set stays the scene's, out of the file -----
    # A plain append's ``data_export.001``: every file held it, then the export
    # deleted it. Mirror of mayatk's
    # ``test_a_modules_carrier_in_the_export_set_is_left_out_of_the_file``.
    # Added: 2026-11-03; Changed: 2026-12-26
    for _o in (bpy.data.objects, bpy.data.actions):
        for _block in list(_o):
            _o.remove(_block)
    bpy.ops.mesh.primitive_cube_add()
    _lc_cube = bpy.context.active_object
    _lc_cube.name = "LeftoverCarrierCube"
    DataNodes.write(ptk.Scope.DELIVERABLE, "test_channel", json.dumps({"v": 1}))
    _lc_stale = bpy.data.objects.new("data_export.001", None)
    bpy.context.scene.collection.objects.link(_lc_stale)
    _lc_stale["handoff"] = '{"version": 1}'
    _lc_dir = os.path.join(tmp, "leftover_carrier")
    os.makedirs(_lc_dir, exist_ok=True)
    _lc_exp = SceneExporter()
    try:
        _lc_result = _lc_exp.perform_export(
            export_dir=_lc_dir,
            objects=[_lc_cube, _lc_stale],
            output_name="leftover_carrier",
            export_visible=True,
            tasks={"export_data_node": True},
        )
        _lc_error = None
    except Exception as _e:  # the regression raised here
        _lc_result, _lc_error = None, _e
    _lc_file = ptk.FbxFile.load(os.path.join(_lc_dir, "leftover_carrier.fbx"))
    check(
        "a module's carrier in the export set is left out of the file, and in the scene",
        _lc_error is None
        and _lc_result is True
        and bpy.data.objects.get("data_export.001") is _lc_stale
        and sorted(_lc_file.object_names("Model")) == ["LeftoverCarrierCube", DataNodes.EXPORT],
        f"result={_lc_result} error={_lc_error!r} models={sorted(_lc_file.object_names('Model'))}",
    )

    # ---- the write ships each object's hierarchy (mirror of mayatk's, whose
    # FBX writer takes a node's descendants along). Measured 2026-11-08: a
    # shadow rig's group handed in shipped without its plane and contact. A
    # child handed in without its parent ships with its own children and the
    # parent stays out; a collection ships its objects and theirs; an object
    # handed in twice ships once. ----------------------------------------------
    reset_scene()

    def _h_obj(name, parent=None, mesh=True, collection=None):
        data = None
        if mesh:
            data = bpy.data.meshes.new(name)
            data.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
        obj = bpy.data.objects.new(name, data)
        (collection or bpy.context.scene.collection).objects.link(obj)
        obj.parent = parent
        return obj

    _h_grp = _h_obj("Hier_grp", mesh=False)
    _h_plane = _h_obj("Hier_plane", _h_grp)
    _h_obj("Hier_contact", _h_plane, mesh=False)
    _h_parent = _h_obj("Hier_parent")
    _h_child = _h_obj("Hier_child", _h_parent)
    _h_obj("Hier_leaf", _h_child, mesh=False)
    _h_coll = bpy.data.collections.new("Hier_props")
    bpy.context.scene.collection.children.link(_h_coll)
    _h_prop = _h_obj("Hier_prop", collection=_h_coll)
    _h_obj("Hier_prop_kid", _h_prop)
    # Children the write cannot ship stay out, as before: one in an excluded
    # collection, one in no scene.
    _h_off = bpy.data.collections.new("Hier_off")
    bpy.context.scene.collection.children.link(_h_off)
    _h_obj("Hier_off_kid", _h_plane, collection=_h_off)
    bpy.context.view_layer.layer_collection.children["Hier_off"].exclude = True
    _h_lost = bpy.data.objects.new("Hier_lost_kid", None)
    _h_lost.parent = _h_plane
    _h_dir = os.path.join(tmp, "hierarchy")
    os.makedirs(_h_dir, exist_ok=True)
    _h_exp = SceneExporter()
    _h_ok = _h_exp.perform_export(
        export_dir=_h_dir,
        objects=[_h_grp, _h_child, _h_child, _h_coll],
        output_name="hierarchy",
        export_visible=True,
    )
    _h_path = os.path.join(_h_dir, "hierarchy.fbx")
    _h_names = (
        sorted(ptk.FbxFile.load(_h_path).object_names("Model"))
        if os.path.isfile(_h_path)
        else []
    )
    _h_want = [
        "Hier_child",
        "Hier_contact",
        "Hier_grp",
        "Hier_leaf",
        "Hier_plane",
        "Hier_prop",
        "Hier_prop_kid",
    ]
    check(
        "the write ships each object's hierarchy, a child without its parent, "
        "and a collection's objects (mirror of mayatk's), and no child outside "
        "the view layer",
        _h_ok is True and _h_names == _h_want,
        f"ok={_h_ok} shipped={_h_names}",
    )
    _h_init = sorted(o.name for o in SceneExporter()._initialize_objects([_h_grp]))
    check(
        "the export set the checks see holds no child outside the view layer",
        _h_init == ["Hier_contact", "Hier_grp", "Hier_plane"],
        f"{_h_init}",
    )
    _h_set = [o.name for o in _h_exp.task_manager.objects or []]
    check(
        "an object handed in twice is in the export set once",
        len(_h_set) == len(set(_h_set)) and sorted(_h_set) == _h_want,
        f"{_h_set}",
    )

    # ---- an added child or collection member enters the export set only when
    # the write can ship it (``_filter_exportable``'s rule), so the default-on
    # hidden-geometry check never fails over one the caller never handed in:
    # a visible mesh's hidden collision proxy (hide_set, hide_viewport), a
    # selection-locked child, and a collection's member in an excluded
    # sub-collection (whose ``visible_get`` raises). Measured 2026-11-08: the
    # check failed the export over the hidden proxy. --------------------------
    reset_scene()
    _v_body = _h_obj("Vis_body")
    _h_obj("Vis_proxy", _v_body).hide_set(True)
    _h_obj("Vis_proxy_vp", _v_body).hide_viewport = True
    _h_obj("Vis_locked", _v_body).hide_select = True
    _h_obj("Vis_kid", _v_body)
    _v_coll = bpy.data.collections.new("Vis_props")
    bpy.context.scene.collection.children.link(_v_coll)
    _h_obj("Vis_prop", collection=_v_coll)
    _v_sub = bpy.data.collections.new("Vis_props_off")
    _v_coll.children.link(_v_sub)
    _h_obj("Vis_prop_off", collection=_v_sub)
    bpy.context.view_layer.layer_collection.children["Vis_props"].children[
        "Vis_props_off"
    ].exclude = True
    _v_dir = os.path.join(tmp, "hidden_children")
    os.makedirs(_v_dir, exist_ok=True)
    _v_exp = SceneExporter()
    _v_error = None
    try:
        _v_ok = _v_exp.perform_export(
            export_dir=_v_dir,
            objects=[_v_body, _v_coll],
            output_name="hidden_children",
            export_visible=True,
            tasks={"check_hidden_geometry": True},
        )
    except Exception as e:  # the check reading an excluded member raised
        _v_ok, _v_error = None, e
    _v_path = os.path.join(_v_dir, "hidden_children.fbx")
    _v_names = (
        sorted(ptk.FbxFile.load(_v_path).object_names("Model"))
        if os.path.isfile(_v_path)
        else []
    )
    check(
        "with the hidden-geometry check on, a hidden child, a locked child and "
        "an excluded sub-collection's member stay out and the export ships",
        _v_ok is True and _v_names == ["Vis_body", "Vis_kid", "Vis_prop"],
        f"ok={_v_ok} error={_v_error!r} shipped={_v_names}",
    )
    _v_set = sorted(o.name for o in _v_exp.task_manager.objects or [])
    check(
        "the export set the checks see holds only the children and members "
        "the write can ship",
        _v_set == ["Vis_body", "Vis_kid", "Vis_prop"],
        f"{_v_set}",
    )
    # A hidden mesh the caller hands in itself still fails the check.
    _v_proxy = bpy.data.objects["Vis_proxy"]
    _v_tm = SceneExporter().task_manager
    _v_tm.objects = [_v_proxy, bpy.data.objects["Vis_prop_off"]]
    _v_result = None
    try:
        _v_result = _v_tm.check_hidden_geometry(True)
    except Exception as e:
        _v_result = e
    check(
        "a hidden mesh handed in fails the check, and one outside the view "
        "layer is named with it, never raising",
        isinstance(_v_result, tuple)
        and _v_result[0] is False
        and "Vis_proxy" in _v_result[1][0]
        and "Vis_prop_off" in _v_result[1][0],
        f"{_v_result!r}",
    )

    # ---- the records' context reads the options the write will use, its
    # repairs included (``_resolved_fbx_options``), never a re-merge of the
    # preset that misses them. ------------------------------------------------
    _wo_exp = SceneExporter()

    def _wo_load(name, verify=False):
        _wo_exp._fbx_preset_options = {
            "bake_anim_use_all_actions": True,
            "path_mode": "AUTO",
        }

    _wo_exp.load_fbx_export_preset = _wo_load
    _wo_exp.perform_export(
        export_dir=_v_dir,
        objects=[_v_body],
        output_name="write_options",
        export_visible=True,
    )
    _wo_seen = _wo_exp.task_manager.write_options or {}
    check(
        "the records' write options are the resolved ones the write uses",
        _wo_seen == _wo_exp._resolved_fbx_options()
        and _wo_seen.get("bake_anim_use_all_actions") is False
        and _wo_seen.get("path_mode") == "COPY",
        f"{_wo_seen}",
    )

    # ---- a run whose records cannot be published writes nothing --------------
    # Bug: it only warned, and delivered a file with the records of an earlier
    # publish, though a hand-off stops there. It stops in the same words now,
    # whichever publish fails: the data node task's, or the write's own where no
    # task named it. Added: 2026-12-24
    from blendertk.env_utils.fbx_utils import FbxUtils as _UpFbx
    from blendertk.node_utils.data_nodes import DataNodes as _UpNodes

    reset_scene()
    _up_out = tempfile.mkdtemp(prefix="btk_unpublished_", dir=tmp)
    bpy.ops.mesh.primitive_cube_add()
    _up_other = bpy.context.active_object
    bpy.ops.mesh.primitive_cube_add()
    _up_cube = bpy.context.active_object
    _up_cube.name = "KeyedBox"
    for _up_time, _up_value in ((1.5, 0.0), (8.0, 5.0)):
        _up_cube.location.x = _up_value
        _up_cube.keyframe_insert("location", index=0, frame=_up_time)

    def _up_scene():
        curves = _up_curves(_up_cube)
        return (
            sorted(point.co.x for curve in curves for point in curve.keyframe_points),
            sorted(o.name for o in bpy.context.selected_objects),
            dict(_UpNodes.values(ptk.Scope.DELIVERABLE)),
            _UpFbx._export_depth,
            set(_UpFbx._standing),
        )

    def _up_curves(obj):
        from blendertk.anim_utils._anim_utils import AnimUtils

        return AnimUtils.get_fcurves(obj)

    def _up_export(**tasks):
        return SceneExporter().perform_export(
            export_dir=_up_out,
            objects=[_up_cube],
            output_name="asset",
            tasks={"snap_keys_to_frame": True, **tasks},
        )

    _up_bare = bool(_UpNodes.values(ptk.Scope.DELIVERABLE))
    _up_ok = _up_export(export_data_node=True)
    check(
        "a scene with no records exports",
        _up_ok and not _up_bare and os.path.isfile(os.path.join(_up_out, "asset.fbx")),
        f"result={_up_ok} records before={_up_bare}",
    )
    _UpNodes.write(ptk.Scope.DELIVERABLE, "probe", '"held"')
    bpy.ops.object.select_all(action="DESELECT")
    _up_other.select_set(True)
    _up_before = _up_scene()
    for _up_format, _up_named in (("fbx", True), ("fbx", None), ("usd", True), ("fbx_glb", True)):
        _up_tasks = {"output_format": _up_format}
        if _up_named is not None:
            _up_tasks["export_data_node"] = _up_named
        _up_last = os.path.join(_up_out, f"asset.{'usdz' if _up_format == 'usd' else 'fbx'}")
        with open(_up_last, "w") as fh:
            fh.write("the last delivery")
        _up_held, _up_said = sorted(os.listdir(_up_out)), None
        with mock.patch.object(
            ptk.ExportSnapshot, "compose", side_effect=ValueError("the store refused")
        ):
            try:
                _up_export(**_up_tasks)
            except RuntimeError as error:
                _up_said = str(error)
        with open(_up_last, errors="replace") as fh:
            _up_kept = fh.read() == "the last delivery"
        check(
            f"a {_up_format} run whose records cannot be published stops and says why, file and "
            f"scene as they were (data node {'on' if _up_named else 'not named'})",
            "The scene's records could not be published, so nothing was written: "
            "ValueError: the store refused" in (_up_said or "")
            and _up_kept
            and sorted(os.listdir(_up_out)) == _up_held
            and bool(_up_before[2])
            and _up_scene() == _up_before,
            f"said={_up_said} kept={_up_kept} files={sorted(os.listdir(_up_out))} "
            f"scene={_up_scene()} before={_up_before}",
        )
    os.remove(os.path.join(_up_out, "asset.fbx"))
    with mock.patch.object(
        ptk.ExportSnapshot, "compose", side_effect=ValueError("the store refused")
    ):
        _up_off = _up_export(export_data_node=False)
    check(
        "...and one with the data node off goes on: its file holds no record",
        _up_off and os.path.isfile(os.path.join(_up_out, "asset.fbx")),
        f"result={_up_off} files={os.listdir(_up_out)}",
    )
    os.remove(os.path.join(_up_out, "asset.fbx"))

    # --- a record the run cannot state is named in its result (2026-12-25) ---
    # Bug: "EXPORT SUCCESSFUL" over a file that held the copy an earlier
    # publish stored.
    def _lr_broken(ctx):
        raise ValueError("producer broke")

    _lr_real = _StageFbxUtils.producers
    _lr_key = ptk.SceneRecords.SHOTS.key
    _lr_said = []

    class _LrHandler(_std_logging.Handler):
        def emit(self, record):
            _lr_said.append(record.getMessage())

    _lr_exporter = SceneExporter(log_level="INFO")
    _lr_exporter.logger.addHandler(_LrHandler())
    with mock.patch.object(
        _StageFbxUtils,
        "producers",
        lambda only=None: {**_lr_real(only), ptk.SceneRecords.SHOTS: _lr_broken},
    ):
        _lr_ran = _lr_exporter.perform_export(
            export_dir=_up_out,
            objects=[o for o in bpy.context.scene.objects if o.type == "MESH"],
            output_name="asset",
            tasks={"export_data_node": True},
        )
    _lr_ships = ptk.FbxMedia.records(os.path.join(_up_out, "asset.fbx"), [_lr_key])
    _lr_text = "\n".join(_lr_said)
    check(
        "a run that lost a record names it in the result, never a plain success",
        _lr_ran
        and _lr_exporter.lost_records == [_lr_key]
        and f"Records Left Out: {_lr_key}" in _lr_text
        and "producer broke" in _lr_text
        and "EXPORT SUCCESSFUL" not in _lr_text
        and _lr_key not in _lr_ships,
        f"ran={_lr_ran} ships={_lr_ships} said={_lr_text[-1500:]}",
    )

    shutil.rmtree(tmp, ignore_errors=True)
    shutil.rmtree(_PRESETS_ROOT, ignore_errors=True)
    if _CACHE_ROOT:
        shutil.rmtree(_CACHE_ROOT, ignore_errors=True)

except Exception as e:
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())

ok = all(line.startswith("OK") for line in lines)
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
