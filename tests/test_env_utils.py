"""blendertk EnvUtils scene-export feature test (headless Blender — bpy present, NO Qt).

Run: blender --background --factory-startup --python blendertk/tests/test_env_utils.py

Mirror of the ``TestExportSceneAsObj`` block in mayatk's ``test_env_utils.py``: the two
``export_scene_as_obj`` twins share parameter names and meanings so the Scene panel's
Export Scene format combo dispatches to either without a per-DCC branch — which only
holds if both are actually exercised the same way. The workspace half of ``EnvUtils``
is covered by ``test_workspace.py``.
"""

import sys
import os
import shutil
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


def _count(path, prefix):
    with open(path, encoding="utf-8", errors="replace") as fh:
        return sum(1 for line in fh if line.startswith(prefix))


try:
    import bpy
    import blendertk as btk
    import pythontk as ptk

    tmp = tempfile.mkdtemp(prefix="btk_env_obj_")

    # ---- scene: a shaded cube + a sphere -------------------------------------
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.mesh.primitive_cube_add()
    cube = bpy.context.active_object
    cube.name = "ObjCube"
    cube.data.materials.append(bpy.data.materials.new("ObjMat"))
    bpy.ops.mesh.primitive_uv_sphere_add()
    bpy.context.active_object.name = "ObjSphere"

    # ---- whole scene ---------------------------------------------------------
    out = os.path.join(tmp, "scene.obj")
    returned = btk.export_scene_as_obj(file_path=out)
    check("export_scene_as_obj returns the written path", returned == out, f"{returned}")
    check(
        "whole-scene OBJ is written",
        os.path.isfile(out) and os.path.getsize(out) > 0,
    )
    body = open(out, encoding="utf-8", errors="replace").read()
    check(
        "both objects carry group records",
        "ObjCube" in body and "ObjSphere" in body,
    )
    check("normals + UVs are written", "\nvn " in body and "\nvt " in body)
    check("the .mtl sidecar rides along", os.path.isfile(out[:-4] + ".mtl"))

    # ---- selection scope -----------------------------------------------------
    bpy.ops.object.select_all(action="DESELECT")
    bpy.data.objects["ObjCube"].select_set(True)
    sel_out = os.path.join(tmp, "sel.obj")
    btk.export_scene_as_obj(file_path=sel_out, selection_only=True, materials=False)
    check(
        "selection_only exports just the selection",
        _count(sel_out, "v ") == 8,
        f"{_count(sel_out, 'v ')} verts (cube alone is 8)",
    )
    check(
        "materials=False writes no .mtl",
        not os.path.isfile(sel_out[:-4] + ".mtl"),
    )

    # ---- unsaved scene, no path ---------------------------------------------
    # bpy.data.filepath is reliably "" for a never-saved .blend (unlike Maya's
    # phantom "<project>/untitled" -- see mayatk's saved_scene_path).
    try:
        btk.export_scene_as_obj()
        check("unsaved scene with no path -> ValueError", False)
    except ValueError:
        check("unsaved scene with no path -> ValueError", True)

    shutil.rmtree(tmp, ignore_errors=True)

    # ---- scene settings: the bridges' ``scene`` record ------------------------
    # Twin of mayatk's TestSceneSettings: same keys, same playback/anim mapping.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.fps, scene.render.fps_base = 24, 1.0
    applied = btk.apply_scene_settings(
        {
            "fps": 29.97,
            "frame_start": 10,
            "frame_end": 90,
            "anim_start": 5,
            "anim_end": 100,
            "frame_current": 42,
            "linear_unit": "in",
            "angular_unit": "rad",
            "image_size": "720x480x0.9",
            "color_management": {"cmEnabled": False, "viewName": "Raw"},
        }
    )
    check(
        "apply_scene_settings: the size of the image, a pixel of it one at least on either side",
        (scene.render.resolution_x, scene.render.resolution_y, scene.render.pixel_aspect_x, round(scene.render.pixel_aspect_y, 4)) == (720, 480, 1.0, 1.1111),
    )
    check(
        "apply_scene_settings: fractional fps -> integer fps + fps_base",
        scene.render.fps == 30 and abs(scene.render.fps_base - 30 / 29.97) < 1e-9,
        f"{scene.render.fps}/{scene.render.fps_base}",
    )
    check(
        "apply_scene_settings: anim range is the scene range, playback the preview range",
        (scene.frame_start, scene.frame_end) == (5, 100)
        and scene.use_preview_range
        and (scene.frame_preview_start, scene.frame_preview_end) == (10, 90),
    )
    check("apply_scene_settings: current frame", scene.frame_current == 42)
    check(
        "apply_scene_settings reports every key it applied",
        set(applied) == set(btk.EnvUtils.SCENE_SETTINGS_KEYS),
        f"{applied}",
    )
    rec = btk.scene_settings()
    check(
        "scene_settings reads back the record it applied",
        abs(rec["fps"] - 29.97) < 1e-6
        and (rec["frame_start"], rec["frame_end"]) == (10, 90)
        and (rec["anim_start"], rec["anim_end"]) == (5, 100)
        and rec["frame_current"] == 42
        and (rec["linear_unit"], rec["angular_unit"]) == ("in", "rad")
        and rec["image_size"] == "720x480x0.9"
        and rec["color_management"] == {"cmEnabled": False, "viewName": "Raw"},
        f"{rec}",
    )
    check(
        "apply_scene_settings: the units are how the scene is shown, its scale as it was",
        (scene.unit_settings.system, scene.unit_settings.length_unit, scene.unit_settings.system_rotation, scene.unit_settings.scale_length) == ("IMPERIAL", "INCHES", "RADIANS", 1.0),
    )
    # A unit crosses to a scene of Maya's and comes back as it was, a new scene's as a new
    # scene's; one Maya has not, or could not say back, by the name that rides (ptk.SceneUnit).
    # Added: 2026-12-23
    _units, _maya = btk.Units, ptk.MaTextScene.LINEAR
    _back = {}
    for _name, _pair in _units.SCENE_UNITS.items():
        scene.unit_settings.system, scene.unit_settings.length_unit = _pair
        _said = btk.scene_settings()["linear_unit"]
        _there, _kept = _maya.given(_said), _maya.rides(_said)
        btk.apply_scene_settings({"linear_unit": None})
        _new = (scene.unit_settings.system, scene.unit_settings.length_unit)
        btk.apply_scene_settings({"linear_unit": _maya.says(_there, _kept)})
        _back[_name] = (_new == ("METRIC", "METERS"), (scene.unit_settings.system, scene.unit_settings.length_unit) == _pair)
    check("each unit of a scene is itself again after a scene of Maya's", all(map(all, _back.values())), f"{_back}")
    _back = {}
    for _name in sorted(_maya.has):
        btk.apply_scene_settings({"linear_unit": _maya.says(_name)})
        _back[_name] = _maya.given(btk.scene_settings()["linear_unit"])
    check("and each unit of Maya's after a scene of Blender's", all(a == b for a, b in _back.items()), f"{_back}")
    btk.apply_scene_settings({"linear_unit": "yd"})
    scene.unit_settings.system, scene.unit_settings.length_unit = "IMPERIAL", "FEET"
    check("a unit a person picks since is the one it has", btk.scene_settings()["linear_unit"] == "ft")
    # A unit system of None makes a Blender unit a meter whatever the Unit Scale beside it says.
    _sizes = {}
    for _system, _scale, _name in (("METRIC", 0.01, "none"), ("NONE", 0.01, "in"), ("NONE", 1.0, "none"), ("IMPERIAL", 0.0254, "cm")):
        scene.unit_settings.system, scene.unit_settings.scale_length = _system, _scale
        _held = _units.metres_per()
        btk.apply_scene_settings({"linear_unit": _name})
        _sizes[_system, _scale, _name] = (_held, _units.metres_per())
    check("no unit it is given changes what one of a scene is", all(a == b for a, b in _sizes.values()), f"{_sizes}")
    scene.unit_settings.scale_length = 1.0
    btk.apply_scene_settings({"linear_unit": None, "angular_unit": None})
    check("a record that says of no unit leaves the scene's", not {"linear_unit", "angular_unit"} & set(btk.apply_scene_settings({"fps": 24.0})) and "linearUnit" not in scene)
    # Identical ranges -> no preview range (a single-range scene stays single).
    btk.apply_scene_settings({"frame_start": 1, "frame_end": 48})
    check(
        "apply_scene_settings: equal ranges leave the preview range off",
        not scene.use_preview_range and (scene.frame_start, scene.frame_end) == (1, 48),
    )
    rec = btk.scene_settings()
    check(
        "scene_settings: no preview range -> playback == anim",
        (rec["frame_start"], rec["frame_end"]) == (rec["anim_start"], rec["anim_end"]) == (1, 48),
    )
    # A record naming only the animation range (a USD stage's time-code range)
    # sets the scene range and turns a stale preview range off, as Maya's twin
    # sets its playback range to it.
    scene.use_preview_range = True
    scene.frame_preview_start, scene.frame_preview_end = 20, 30
    btk.apply_scene_settings({"anim_start": 1, "anim_end": 60})
    check(
        "apply_scene_settings: an animation range alone turns a stale preview range off",
        not scene.use_preview_range and (scene.frame_start, scene.frame_end) == (1, 60),
        f"preview={scene.use_preview_range} range={(scene.frame_start, scene.frame_end)}",
    )
    check(
        "apply_scene_settings: a partial / empty record applies nothing and never raises",
        btk.apply_scene_settings({}) == [] and btk.apply_scene_settings({"fps": 0}) == [],
    )

    # ---- scene_artifact_path (mirror of mayatk's) ----------------------------
    bpy.ops.wm.read_factory_settings(use_empty=True)
    _unsaved = btk.EnvUtils.scene_artifact_path("_meta.json")
    check(
        "scene_artifact_path: an unsaved file is 'untitled' in the workspace",
        os.path.basename(_unsaved) == "untitled_meta.json"
        and os.path.dirname(_unsaved) == btk.EnvUtils.workspace_root(),
        _unsaved,
    )
    _art_dir = tempfile.mkdtemp(prefix="btk_env_artifact_")
    try:
        bpy.ops.wm.save_as_mainfile(filepath=os.path.join(_art_dir, "named.blend"))
        check(
            "scene_artifact_path: beside the saved .blend, named for it",
            os.path.normpath(btk.EnvUtils.scene_artifact_path("_meta.json"))
            == os.path.normpath(os.path.join(_art_dir, "named_meta.json")),
            btk.EnvUtils.scene_artifact_path("_meta.json"),
        )
    finally:
        bpy.ops.wm.read_factory_settings(use_empty=True)
        shutil.rmtree(_art_dir, ignore_errors=True)

    # ---- save_open_scene (mirror of mayatk's): the panels' one unsaved-changes
    # guard saves through it (Slots.confirm_discard_unsaved). Added: 2026-11-27
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.mesh.primitive_cube_add()
    check("save_open_scene: a never-saved file is None", btk.EnvUtils.save_open_scene() is None)
    _save_dir = tempfile.mkdtemp(prefix="btk_env_save_")
    try:
        _kept = os.path.join(_save_dir, "kept.blend")
        bpy.ops.wm.save_as_mainfile(filepath=_kept)
        check("save_open_scene: a clean file is up to date", btk.EnvUtils.save_open_scene() is True)
        bpy.ops.mesh.primitive_uv_sphere_add()
        bpy.context.active_object.name = "unsavedWork"
        # background Blender never sets is_dirty (an undo push needs a context),
        # so the unsaved answer is forced and the save itself is real
        from unittest import mock as _mock
        with _mock.patch.object(btk.EnvUtils, "scene_has_unsaved_changes", return_value=True):
            _dirty = btk.EnvUtils.scene_has_unsaved_changes()
            _saved = btk.EnvUtils.save_open_scene()
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.ops.wm.open_mainfile(filepath=_kept)
        check(
            "save_open_scene: a modified file is saved to its own path",
            _saved is True and "unsavedWork" in bpy.data.objects,
            f"dirty={_dirty} saved={_saved} objects={list(bpy.data.objects.keys())}",
        )
    finally:
        bpy.ops.wm.read_factory_settings(use_empty=True)
        shutil.rmtree(_save_dir, ignore_errors=True)

    # scene_workspace / scene_source_images_dir: the file project's folders
    # (mayatk's twin) -- sourceimages by default in both DCCs, none (never
    # temp) for an unsaved file with no workspace. Added: 2026-10-13
    _prev_pin = btk.EnvUtils.workspace_root() or None
    btk.EnvUtils.set_current_workspace(None)
    check(
        "an unsaved file with no workspace has no project folders",
        btk.DataNodes.scene_workspace() is None
        and btk.DataNodes.scene_source_images_dir() == "",
    )
    _ws_dir = tempfile.mkdtemp(prefix="btk_scene_ws_")
    try:
        bpy.ops.wm.save_as_mainfile(filepath=os.path.join(_ws_dir, "shot.blend"))
        _folder = btk.DataNodes.scene_source_images_dir("baked", create=True)
        check(
            "scene_source_images_dir: <file project>/sourceimages/<kind>, created",
            os.path.normcase(_folder)
            == os.path.normcase(os.path.join(_ws_dir, "sourceimages", "baked"))
            and os.path.isdir(_folder),
            _folder,
        )
        # texture_search_dirs: the project's texture folder, then the file's own, each
        # that exists, once (mirror of mayatk's; added 2026-12-23)
        _maps = os.path.join(_ws_dir, "sourceimages")
        _told = [btk.EnvUtils.texture_search_dirs(p) for p in (None, _ws_dir, _maps)]
        check(
            "texture_search_dirs: the folders that exist, each once, most specific first",
            [[os.path.normcase(f) for f in found] for found in _told]
            == [[os.path.normcase(f) for f in found] for found in ([_maps, _ws_dir], [_maps, _ws_dir], [_maps])],
            str(_told),
        )
        shutil.rmtree(_maps)
        _told = btk.EnvUtils.texture_search_dirs()
        check(
            "texture_search_dirs: a texture folder that is not there is not told",
            [os.path.normcase(f) for f in _told] == [os.path.normcase(_ws_dir)],
            str(_told),
        )
    finally:
        bpy.ops.wm.read_factory_settings(use_empty=True)
        btk.EnvUtils.set_current_workspace(_prev_pin)
        shutil.rmtree(_ws_dir, ignore_errors=True)

    # ---- scene_status: the facts tentacle's HUD shows and warns on ----------------
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.mesh.primitive_cube_add()
    st_cube = bpy.context.view_layer.objects.active
    st_cube.data.use_mirror_x = True
    status = btk.EnvUtils.scene_status()
    check(
        "scene_status: mayatk's keys",
        set(status)
        == {"symmetry", "xform_constraint", "workspace", "units", "fps",
            "time_unit", "default_fps", "autosave", "autosave_scene", "saved"},
        str(sorted(status)),
    )
    check("scene_status: the active mesh's mirror axis", status["symmetry"] == "X",
          str(status["symmetry"]))
    check(
        "scene_status: an untitled scene is unsaved, not an autosave",
        status["saved"] is False and status["autosave_scene"] is False,
    )
    bpy.context.scene.render.fps, bpy.context.scene.render.fps_base = 24, 1.0
    check("scene_status: 24 fps is the default", btk.EnvUtils.scene_status()["default_fps"])
    bpy.context.scene.render.fps_base = 1.001  # 23.98: not the default
    check("scene_status: 23.98 fps is not", not btk.EnvUtils.scene_status()["default_fps"])
    bpy.context.scene.render.fps_base = 1.0
    check(
        "scene_status: autosave mirrors the preference",
        status["autosave"]
        == bpy.context.preferences.filepaths.use_auto_save_temporary_files,
    )
    bpy.ops.wm.read_factory_settings(use_empty=True)

    # ---- is_workspace / saved_scene_path / get_recent_projects / find_workspace_using_path
    # (mayatk's names: what tentacle's shared Workspace tab calls through ``self.tk``)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    check("saved_scene_path: an unsaved file is ''", btk.EnvUtils.saved_scene_path() == "")
    _ws_root = tempfile.mkdtemp(prefix="btk_is_ws_")
    try:
        _plain = os.path.join(_ws_root, "plain")
        _blends = os.path.join(_ws_root, "blends")
        _marked = os.path.join(_ws_root, "marked")
        for _d in (_plain, _blends, os.path.join(_marked, "scenes")):
            os.makedirs(_d)
        with open(os.path.join(_marked, "workspace.mel"), "w") as _f:
            _f.write('//Maya Project Definition\n\nworkspace -fr "scene" "scenes";\n')
        check("is_workspace: a plain folder is not one", not btk.EnvUtils.is_workspace(_plain))
        check("is_workspace: '' is not one", not btk.EnvUtils.is_workspace(""))
        check("is_workspace: a marked folder is one", btk.EnvUtils.is_workspace(_marked))
        _shot = os.path.join(_blends, "shot.blend")
        bpy.ops.wm.save_as_mainfile(filepath=_shot)
        check("is_workspace: a folder of .blend files is one", btk.EnvUtils.is_workspace(_blends))
        check(
            "saved_scene_path: the saved file",
            os.path.normcase(btk.EnvUtils.saved_scene_path()) == os.path.normcase(_shot),
            btk.EnvUtils.saved_scene_path(),
        )
        check(
            "find_workspace_using_path: the open file's folder of .blend files",
            os.path.normcase(btk.EnvUtils.find_workspace_using_path() or "")
            == os.path.normcase(_blends),
            f"{btk.EnvUtils.find_workspace_using_path()}",
        )
        _inner = os.path.join(_marked, "scenes", "shot.blend")
        check(
            "find_workspace_using_path: a path in a marked project is that project",
            os.path.normcase(btk.EnvUtils.find_workspace_using_path(_inner) or "")
            == os.path.normcase(_marked),
            f"{btk.EnvUtils.find_workspace_using_path(_inner)}",
        )
        check(
            "find_workspace_using_path: a relative path is None",
            btk.EnvUtils.find_workspace_using_path("shot.blend") is None,
        )
        _Env = btk.EnvUtils
        _prior_recent = _Env.__dict__["get_recent_files"]  # the staticmethod itself
        _Env.get_recent_files = staticmethod(
            lambda index=None: [_shot, os.path.join(_plain, "x.blend"), _shot]
        )
        try:
            _recent = btk.EnvUtils.get_recent_projects()
            _first = btk.EnvUtils.get_recent_projects(0)
        finally:
            _Env.get_recent_files = _prior_recent
        check(
            "get_recent_projects: workspace folders of the recent files, once each",
            [os.path.normcase(p) for p in _recent] == [os.path.normcase(_blends)],
            f"{_recent}",
        )
        check(
            "get_recent_projects(0): the most recent one",
            os.path.normcase(_first) == os.path.normcase(_blends),
            f"{_first}",
        )
    finally:
        bpy.ops.wm.read_factory_settings(use_empty=True)
        shutil.rmtree(_ws_root, ignore_errors=True)

    # ---- working units + autosave by mayatk's names (the shared Preferences panel's calls)
    check("APP_NAME names Blender", btk.EnvUtils.APP_NAME == "Blender")
    _units = bpy.context.scene.unit_settings
    _prior_units = (_units.system, _units.length_unit)
    try:
        check(
            "set_linear_unit('Centimeter') -> metric centimeters",
            btk.EnvUtils.set_linear_unit("Centimeter") == "centimeter"
            and (_units.system, _units.length_unit) == ("METRIC", "CENTIMETERS"),
        )
        check("get_linear_unit reads it back", btk.EnvUtils.get_linear_unit() == "centimeter")
        btk.EnvUtils.set_linear_unit("foot")
        check(
            "set_linear_unit('foot') -> imperial feet",
            (_units.system, _units.length_unit) == ("IMPERIAL", "FEET")
            and btk.EnvUtils.get_linear_unit() == "foot",
        )
        try:
            btk.EnvUtils.set_linear_unit("yard")
            check("set_linear_unit('yard') raises (no Blender unit)", False)
        except ValueError:
            check("set_linear_unit('yard') raises (no Blender unit)", True)
        _units.system, _units.length_unit = "METRIC", "ADAPTIVE"
        check("get_linear_unit: Adaptive is None", btk.EnvUtils.get_linear_unit() is None)
        check(
            "SCENE_UNIT_VALUES are the units set_linear_unit takes",
            set(btk.EnvUtils.SCENE_UNIT_VALUES) == set(btk.EnvUtils._LENGTH_UNITS),
        )
    finally:
        _units.system, _units.length_unit = _prior_units
    _rates = btk.EnvUtils.frame_rates()
    check(
        "frame_rates: the video rates by mayatk's names, no audio units",
        _rates.get("film") == 24.0 and "44100fps" not in _rates and "48000fps" not in _rates,
        f"{_rates}",
    )
    _paths = bpy.context.preferences.filepaths
    _prior_save = (_paths.save_version, _paths.use_auto_save_temporary_files, _paths.auto_save_time)
    try:
        btk.EnvUtils.set_autosave_settings(max_backups=3, interval=0)
        check(
            "set_autosave_settings: versions kept, interval 0 turns Auto Save off",
            _paths.save_version == 3
            and not _paths.use_auto_save_temporary_files
            and btk.EnvUtils.autosave_settings() == {"max_backups": 3, "interval": 0},
        )
        btk.EnvUtils.set_autosave_settings(interval=4)
        check(
            "set_autosave_settings: an interval turns Auto Save on",
            _paths.use_auto_save_temporary_files
            and btk.EnvUtils.autosave_settings()["interval"] == 4,
        )
    finally:
        _paths.save_version, _paths.use_auto_save_temporary_files, _paths.auto_save_time = _prior_save

    # ---- python_executable: the interpreter the shared updater drives pip with
    _py = btk.EnvUtils.python_executable()
    check("python_executable is an existing interpreter", bool(_py) and os.path.isfile(_py), f"{_py}")

    # ---- the Scene panel's host half: recent files, the foreign scene, file commands,
    # the dense-export count and Export Scene's writer
    check(
        "get_recent_files / get_recent_autosave live on EnvUtils (mayatk's home)",
        isinstance(btk.EnvUtils.get_recent_files(), list)
        and isinstance(btk.EnvUtils.get_recent_autosave(filter_time=24), list)
        and not hasattr(btk.CoreUtils, "get_recent_files")
        and not hasattr(btk.CoreUtils, "get_recent_autosave"),
    )
    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport

    check(
        "ForeignSceneBridge and its importer(): the Maya bridge and its pull engine; EnvUtils names neither",
        btk.ForeignSceneBridge is MayaBridge
        and MayaBridge.spec.app.name == "Maya"
        and MayaBridge.importer() is MayaSceneImport
        and not hasattr(btk.EnvUtils, "foreign_scene_bridge")
        and MayaSceneImport.SCENE_EXTENSIONS == (".ma", ".mb"),
    )
    check(
        "scene_import: the reader of the files Blender reads itself",
        btk.EnvUtils.scene_import() is btk.SceneImport,
    )
    _imports = btk.EnvUtils.get_file_commands("import")
    _exports = btk.EnvUtils.get_file_commands("export")
    check(
        "get_file_commands: Blender's registered import / export operators, by name",
        "Import OBJ" in _imports
        and not any(".blend" in name for name in _imports)  # import_scene_file's
        and {"Export Selection", "Export FBX", "Export OBJ", "Export glTF"}
        <= set(_exports),
        f"{_imports} | {_exports}",
    )
    try:
        btk.EnvUtils.run_file_command("Import Nothing")
        _unknown = False
    except ValueError:
        _unknown = True
    check("run_file_command: an unknown name is a ValueError", _unknown)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    try:
        btk.EnvUtils.run_file_command("Export Selection")
        _refused = ""
    except ValueError as _error:
        _refused = str(_error)
    check(
        "run_file_command: Export Selection with nothing selected says so",
        "requires a selection" in _refused,
        _refused,
    )

    bpy.ops.mesh.primitive_cube_add()
    _tri_cube = bpy.context.active_object
    bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0))
    btk.CoreUtils.select([_tri_cube])
    _all_tris = btk.EnvUtils.scene_triangle_count()
    _sel_tris = btk.EnvUtils.scene_triangle_count(selection_only=True)
    check(
        "scene_triangle_count: the scene, and the selection",
        (_all_tris, _sel_tris) == (24, 12),
        f"{_all_tris} / {_sel_tris}",
    )
    _export_dir = tempfile.mkdtemp(prefix="btk_export_scene_")
    try:
        _written = {
            fmt: btk.EnvUtils.export_scene(
                os.path.join(_export_dir, f"scene.{fmt}"), fmt, embed_textures=False
            )
            for fmt in ("fbx", "obj")
        }
        check(
            "export_scene writes FBX and OBJ through the host's writers",
            all(os.path.isfile(path) for path in _written.values()),
            f"{_written}",
        )
        try:
            btk.EnvUtils.export_scene(os.path.join(_export_dir, "x.abc"), "abc")
            _bad = False
        except ValueError:
            _bad = True
        check("export_scene: an unknown format is a ValueError", _bad)
        # A GLB asked for lights states each as its statement says, where the
        # FBX-built GLB puts it (ptk.MeshConvert.state_written_glb_lights), and
        # names each it cannot state; one not asked for carries none.
        import logging as _logging

        from mathutils import Quaternion as _Quat, Vector as _Vec

        import pythontk as ptk
        from blendertk.light_utils.light_statements import LightStatements as _Statements

        _lamp = bpy.data.objects.new("GLB_Lamp", bpy.data.lights.new("GLB_Lamp", "SPOT"))
        _lamp.data.energy = 250.0
        _lamp.location = (1.0, 2.0, 3.0)
        _lamp.rotation_euler = (0.4, 0.3, 0.2)
        _panel = bpy.data.objects.new("GLB_Panel", bpy.data.lights.new("GLB_Panel", "AREA"))
        for _light in (_lamp, _panel):
            bpy.context.scene.collection.objects.link(_light)
        _lamp.data.keyframe_insert("energy", frame=1)  # the writer keys no light value
        _lamp.data.energy = 500.0
        _lamp.data.keyframe_insert("energy", frame=20)
        bpy.context.scene.frame_set(1)
        bpy.context.view_layer.update()
        _said = []

        class _Said(_logging.Handler):
            def emit(self, record):
                _said.append(record.getMessage())

        from blendertk.env_utils.web_export import LightmapWebExport as _Web

        _web_log = _Web().logger
        _handler = _Said()
        _web_log.addHandler(_handler)
        try:
            _glb = btk.EnvUtils.export_scene(
                os.path.join(_export_dir, "scene.glb"), "glb", include_lights=True
            )
            _dark = btk.EnvUtils.export_scene(
                os.path.join(_export_dir, "dark.glb"), "glb", include_lights=False
            )
        finally:
            _web_log.removeHandler(_handler)
        with ptk.MeshConvert.open_glb(_glb) as _edit:
            _gltf = _edit.gltf
        _nodes = _gltf.get("nodes") or []
        _by_name = {n.get("name"): n for n in _nodes}
        _held = {
            n.get("name"): n["extensions"]["KHR_lights_punctual"]["light"]
            for n in _nodes
            if "KHR_lights_punctual" in (n.get("extensions") or {})
        }
        _lights = ((_gltf.get("extensions") or {}).get("KHR_lights_punctual") or {}).get(
            "lights"
        ) or []
        _stated = ptk.LightStatement.punctual(_Statements.read([_lamp])[0][0][1])
        _shone = _lights[_held["GLB_Lamp_light"]] if "GLB_Lamp_light" in _held else {}
        _child = _by_name.get("GLB_Lamp_light") or {}
        _parent = _by_name.get("GLB_Lamp") or {}

        def _quat(node):
            x, y, z, w = node.get("rotation") or (0.0, 0.0, 0.0, 1.0)
            return _Quat((w, x, y, z))

        _aim = (_quat(_parent) @ _quat(_child)) @ _Vec((0.0, 0.0, -1.0))
        _blender_aim = _lamp.matrix_world.to_3x3() @ _Vec((0.0, 0.0, -1.0))
        _want_aim = _Vec((_blender_aim.x, _blender_aim.z, -_blender_aim.y))
        check(
            "export_scene: a GLB asked for lights states each as its statement, on <node>_light",
            set(_held) == {"GLB_Lamp_light"}
            and _nodes.index(_child) in (_parent.get("children") or [])
            and _shone.get("type") == "spot"
            and abs(_shone.get("intensity", 0.0) - _stated["intensity"]) < 1e-6 * _stated["intensity"]
            and abs(_shone["spot"]["outerConeAngle"] - _stated["spot"]["outerConeAngle"]) < 1e-6
            and (_aim - _want_aim).length < 1e-5,
            f"{_held} | {_shone} | {_stated} | {tuple(_aim)} vs {tuple(_want_aim)}",
        )
        check(
            "export_scene: a GLB names each light it cannot state, once",
            sum("GLB_Panel" in line and "no light" in line for line in _said) == 1
            and not any("GLB_Lamp" in line and "no light" in line for line in _said),
            _said,
        )
        check(
            "export_scene: a GLB names a light whose values the scene animates, once",
            sum(line.startswith("GLB: ") and "GLB_Lamp" in line and "animated" in line for line in _said) == 1,
            _said,
        )
        with ptk.MeshConvert.open_glb(_dark) as _edit:
            _dark_gltf = _edit.gltf
        check(
            "export_scene: a GLB not asked for lights carries none",
            "KHR_lights_punctual" not in (_dark_gltf.get("extensionsUsed") or []),
            str(_dark_gltf.get("extensionsUsed")),
        )
        # Its FBX states them by the one rule too (FbxUtils.state_lights): a
        # point's and a spot's rows by the FBX convention, not Blender's watts
        # times 100.
        _bulb = bpy.data.objects.new("FBX_Bulb", bpy.data.lights.new("FBX_Bulb", "POINT"))
        _bulb.data.energy = 100.0
        bpy.context.scene.collection.objects.link(_bulb)
        _lit_fbx = btk.EnvUtils.export_scene(
            os.path.join(_export_dir, "lit.fbx"), "fbx", include_lights=True, embed_textures=False
        )
        _fbx_file = ptk.FbxFile.load(_lit_fbx, raw_payloads=False)
        _fbx_rows = {light["name"]: light["rows"] for light in _fbx_file.lights()}
        _fbx_off = []
        for _obj, _statement in _Statements.read([_lamp, _bulb])[0]:
            _want = ptk.MeshConvert.fbx_light_values(
                ptk.LightStatement.punctual(_statement), _fbx_file.meters_per_unit()
            )
            _got = _fbx_rows.get(_obj.name, {}).get("Intensity", 0.0)
            if abs(_got - _want["Intensity"]) > 1e-6 * _want["Intensity"]:
                _fbx_off.append((_obj.name, _got, _want["Intensity"]))
        check(
            "export_scene: an FBX with lights states each by the FBX convention",
            {"GLB_Lamp", "FBX_Bulb"} <= set(_fbx_rows) and not _fbx_off,
            (_fbx_off, sorted(_fbx_rows)),
        )
        for _light in (_lamp, _panel, _bulb):
            bpy.data.objects.remove(_light)
        # A stage referencing the file receives its default prim alone, so the
        # scene's objects are written under one root prim named after the file.
        from pxr import Sdf as _Sdf

        _usd_out = btk.EnvUtils.export_scene(
            os.path.join(_export_dir, "scene_kit.usda"), "usd"
        )
        _usd_layer = _Sdf.Layer.FindOrOpen(_usd_out)
        check(
            "export_scene: a USD stands under one root prim named after the file",
            [spec.name for spec in _usd_layer.rootPrims] == ["scene_kit"]
            and _usd_layer.defaultPrim == "scene_kit",
            f"{[spec.name for spec in _usd_layer.rootPrims]} "
            f"default={_usd_layer.defaultPrim!r}",
        )

        # ---- what the toggles carry. Added: 2026-12-17
        def _rigged_scene():
            """A keyed box, a tube its armature bends, a widget in a hidden collection
            the armature's bone draws, and a prop in a collection of its own."""
            bpy.ops.wm.read_factory_settings(use_empty=True)
            scene = bpy.context.scene
            scene.render.fps, scene.frame_start, scene.frame_end = 30, 1, 20
            made = {}

            def add(name, data=None, home=None):
                made[name] = bpy.data.objects.new(name, data)
                (home or scene.collection).objects.link(made[name])
                return made[name]

            bpy.ops.mesh.primitive_cube_add()
            made["box"] = bpy.context.active_object
            made["box"].name = "box"
            made["box"].keyframe_insert("location", frame=1)
            made["box"].location.x = 5.0
            made["box"].keyframe_insert("location", frame=20)
            rig = add("rig", bpy.data.armatures.new("rig"))
            bpy.context.view_layer.objects.active = rig
            bpy.ops.object.mode_set(mode="EDIT")
            bone = rig.data.edit_bones.new("root")
            bone.tail = (0.0, 0.0, 1.0)
            bpy.ops.object.mode_set(mode="OBJECT")
            tube = add("tube", made["box"].data.copy())
            tube.vertex_groups.new(name="root").add(range(8), 1.0, "REPLACE")
            tube.modifiers.new("Armature", "ARMATURE").object = rig
            props = bpy.data.collections.new("Props")
            inner = bpy.data.collections.new("Inner")
            widgets = bpy.data.collections.new("Widgets")
            scene.collection.children.link(props)
            props.children.link(inner)
            scene.collection.children.link(widgets)
            add("prop", made["box"].data.copy(), inner)
            add("widget", made["box"].data.copy(), widgets)
            rig.pose.bones["root"].custom_shape = made["widget"]
            add("tucked", made["box"].data.copy())
            bpy.context.view_layer.update()
            made["tucked"].hide_set(True)
            bpy.context.view_layer.layer_collection.children["Widgets"].exclude = True
            return made

        def _gltf(path):
            with ptk.MeshConvert.open_glb(path) as edit:
                return edit.gltf

        _rigged_scene()
        _still, _moving = (
            btk.EnvUtils.export_scene(
                os.path.join(_export_dir, f"moves_{on}.fbx"), "fbx", include_animation=on, embed_textures=False
            )
            for on in (False, True)
        )
        _curves = [
            {k[:2] for take in ptk.FbxFile.load(path, raw_payloads=False).take_curves().values() for k in take}
            for path in (_still, _moving)
        ]
        check(
            "export_scene: an FBX plays what moves, and nothing when not asked to",
            not _curves[0] and ("box", "Lcl Translation") in _curves[1],
            f"{_curves}",
        )
        _bare, _full = (
            _gltf(
                btk.EnvUtils.export_scene(
                    os.path.join(_export_dir, f"all_{on}.glb"),
                    "glb",
                    include_skins=on,
                    include_animation=on,
                    include_tangents=on,
                )
            )
            for on in (False, True)
        )
        _attributes = [
            {name for mesh in gltf["meshes"] for prim in mesh["primitives"] for name in prim["attributes"]}
            for gltf in (_bare, _full)
        ]
        check(
            "export_scene: a GLB takes the skin, animation and tangent toggles",
            not (_bare.get("skins") or _bare.get("animations"))
            and bool(_full.get("skins") and _full.get("animations"))
            and "TANGENT" not in _attributes[0]
            and {"TANGENT", "JOINTS_0"} <= _attributes[1],
            f"{_attributes} {_bare.get('animations')}",
        )
        _ranges = []
        for _on in (False, True):
            _layer = _Sdf.Layer.FindOrOpen(
                btk.EnvUtils.export_scene(
                    os.path.join(_export_dir, f"moves_{_on}.usda"), "usd", include_animation=_on
                )
            )
            _ranges.append(_layer.HasEndTimeCode() and _layer.endTimeCode > _layer.startTimeCode)
        check("export_scene: a USD samples what moves, and nothing when not asked to", _ranges == [False, True], f"{_ranges}")

        # ---- Blender's own file, written and read. Added: 2026-12-17
        _made = _rigged_scene()
        _open = os.path.join(_export_dir, "open.blend")
        bpy.ops.wm.save_as_mainfile(filepath=_open)
        btk.CoreUtils.select([_made["tube"]])
        _scenes = [s.name for s in bpy.data.scenes]
        _whole = btk.EnvUtils.export_scene(os.path.join(_export_dir, "whole.blend"), "blend")
        _part = btk.EnvUtils.export_scene(
            os.path.join(_export_dir, "part.blend"), "blend", selection_only=True
        )
        check(
            "export_scene: a .blend is written beside the open one, which stays as it was",
            os.path.isfile(_whole)
            and os.path.isfile(_part)
            and os.path.normcase(bpy.data.filepath) == os.path.normcase(_open)
            and [s.name for s in bpy.data.scenes] == _scenes
            and btk.CoreUtils.selected_objects() == [_made["tube"]],
            f"{bpy.data.filepath} {[s.name for s in bpy.data.scenes]} {btk.CoreUtils.selected_objects()}",
        )
        _size = os.path.getsize(_open)
        try:
            btk.EnvUtils.export_scene(_open, "blend", selection_only=True)
            _over = ""
        except ValueError as _error:
            _over = str(_error)
        check(
            "export_scene: a .blend is never written over the open one",
            "open scene" in _over and os.path.getsize(_open) == _size,
            _over,
        )
        try:
            btk.EnvUtils.export_scene(os.path.join(_export_dir, "open"), "blend")
            _bare = ""
        except ValueError as _error:
            _bare = str(_error)
        check("export_scene: a .blend is written under its own extension", ".blend" in _bare, _bare)
        btk.CoreUtils.select([])
        try:
            btk.EnvUtils.export_scene(_part, "blend", selection_only=True)
            _none = ""
        except RuntimeError as _error:
            _none = str(_error)
        check("export_scene: a .blend of nothing selected says so", "othing selected" in _none, _none)

        bpy.ops.wm.open_mainfile(filepath=_part)
        check(
            "export_scene: a selection's .blend opens on it and what moves it, on the scene's clock",
            {o.name for o in bpy.context.scene.objects} == {"tube", "rig"}
            and "widget" in bpy.data.objects  # the bone still draws it
            and [s.name for s in bpy.data.scenes] == _scenes
            and (bpy.context.scene.render.fps, bpy.context.scene.frame_end) == (30, 20),
            f"{[o.name for o in bpy.context.scene.objects]} {[s.name for s in bpy.data.scenes]}",
        )

        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.ops.mesh.primitive_cube_add()
        bpy.context.active_object.name = "box"
        _fps = bpy.context.scene.render.fps
        _came = btk.EnvUtils.import_scene_file(_whole)
        _layer = bpy.context.view_layer
        check(
            "import_scene_file: a .blend comes in whole, in its collections, beside what is here",
            {o.name for o in _came} == {"box.001", "rig", "tube", "prop", "widget", "tucked"}
            and set(bpy.context.scene.objects) == set(bpy.data.objects)
            and {c.name for c in bpy.context.scene.collection.children} == {"Props", "Widgets"}
            and [c.name for c in bpy.data.collections["Props"].children] == ["Inner"]
            and len(bpy.data.scenes) == 1
            and bpy.context.scene.render.fps == _fps,
            f"{[o.name for o in _came]} {[c.name for c in bpy.context.scene.collection.children]} {[s.name for s in bpy.data.scenes]}",
        )
        check(
            "import_scene_file: what the file hides comes in hidden, the rest selected",
            _layer.layer_collection.children["Widgets"].exclude
            and bpy.data.objects["tucked"].hide_get()
            and {o.name for o in btk.CoreUtils.selected_objects()} == {"box.001", "rig", "tube", "prop"},
            f"{[o.name for o in btk.CoreUtils.selected_objects()]}",
        )
        _refused = []
        for _path in (os.path.join(_export_dir, "x.ma"), os.path.join(_export_dir, "gone.blend")):
            try:
                btk.EnvUtils.import_scene_file(_path)
            except (ValueError, FileNotFoundError) as _error:
                _refused.append(type(_error).__name__)
        check("import_scene_file: refuses another kind, and no file", _refused == ["ValueError", "FileNotFoundError"], f"{_refused}")
    finally:
        bpy.ops.wm.read_factory_settings(use_empty=True)  # lets go of the files
        shutil.rmtree(_export_dir, ignore_errors=True)

    # ---- get_env_info: mayatk's call by behavior -- its key names, a KeyError for
    # an unknown key, '|'-joined keys answered as a list. Added: 2026-10-29
    _env = btk.EnvUtils
    _info = _env.get_env_info()
    _mayatk_names = {
        "version", "renderer", "workspace", "workspace_dir", "workspace_path",
        "sourceimages", "scene", "scene_name", "scene_path", "scene_modified",
        "linear_units", "time_units", "batch_mode", "application",
        "current_frame", "frame_range", "available_cameras", "up_axis",
        "total_polys", "total_nodes",
    }
    check(
        "get_env_info(): mayatk's key names, nothing else",
        _mayatk_names <= set(_info)
        and not any(any(c.isupper() for c in k) for k in _info),
        sorted(_info),
    )
    check(
        "get_env_info('version') / ('scene'): Blender's version, the .blend's path",
        _env.get_env_info("version") == bpy.app.version_string
        and _env.get_env_info("scene") == (bpy.data.filepath or ""),
    )
    _settings = _env.scene_settings()
    check(
        "get_env_info('current_frame|frame_range'): a '|'-joined key is a list",
        _env.get_env_info("current_frame|frame_range")
        == [bpy.context.scene.frame_current,
            (_settings["frame_start"], _settings["frame_end"])],
        _env.get_env_info("current_frame|frame_range"),
    )
    check(
        "get_env_info('batch_mode') under --background; up_axis z",
        _env.get_env_info("batch_mode") is True and _env.get_env_info("up_axis") == "z",
    )
    try:
        _env.get_env_info("blenderVersion")
        _raised = False
    except KeyError:
        _raised = True
    check("get_env_info: an unknown key is a KeyError, as mayatk's", _raised)

    # ---- a scene sent to this machine, its files elsewhere than it names them ------------
    from pathlib import Path

    _home, _away = Path(tmp, "home"), Path(tmp, "away")  # where it was made, and this machine's places

    def _picture(rel):
        path = _home / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        picture = bpy.data.images.new("made", 4, 4)
        picture.filepath_raw, picture.file_format = str(path), "PNG"
        picture.save()
        return bpy.data.images.load(str(path))

    def _scene(name, link=""):
        """``<name>/<name>.blend``: a cube, an empty that shows ``<name>tex/<name>.png``, and all of *link*'s."""
        bpy.ops.wm.read_factory_settings(use_empty=True)
        path = _home / name / f"{name}.blend"
        path.parent.mkdir(parents=True, exist_ok=True)
        bpy.ops.mesh.primitive_cube_add()
        bpy.context.object.name = name
        held = bpy.data.collections.new(name + "_held")
        bpy.context.scene.collection.children.link(held)
        held.objects.link(bpy.context.object)
        shows = bpy.data.objects.new(name + "_shows", None)
        shows.empty_display_type, shows.data = "IMAGE", _picture(f"{name}tex/{name}.png")
        held.objects.link(shows)
        if link:
            btk.link_blend_file(str(_home / link / f"{link}.blend"), target_collection=held)
        if name == "top":
            (_home / "said.wav").write_bytes(b"RIFF")
            bpy.data.sounds.load(str(_home / "said.wav")).use_fake_user = True
            _picture("gone.png").use_fake_user = True
            bpy.context.scene.collection.objects.link(bpy.data.objects.new("words", bpy.data.curves.new("words", "FONT")))  # in Blender's own font
            lamp = bpy.data.materials.new("lamp")
            lamp.use_fake_user = True
            profile = btk.MatUtils.get_node_tree(lamp, create=True).nodes.new("ShaderNodeTexIES")
            profile.mode, profile.filepath = "EXTERNAL", str(_home / "toptex" / "lamp.ies")
            (_home / "toptex" / "lamp.ies").write_text("IESNA:LM-63-1995")
            cache = bpy.context.object.modifiers.new("Cache", "MESH_CACHE")
            cache.filepath = str(_home / "toptex" / "moves.pc2")
            (_home / "toptex" / "moves.pc2").write_bytes(b"POINTCACHE2")
        bpy.ops.wm.save_as_mainfile(filepath=str(path))
        bpy.ops.file.make_paths_relative()
        if name == "top":
            bpy.data.sounds[0].filepath = str(_home / "said.wav")  # from its root
        bpy.ops.wm.save_mainfile()

    _scene("deep")
    _scene("mid", link="deep")
    _scene("top", link="mid")
    (_home / "gone.png").unlink()
    _places = {"top": "in0", "toptex": "media/a", "mid": "media/b/c", "midtex": "media/d", "deep": "media/e", "deeptex": "f/g/h"}
    for _here, _there in _places.items():
        shutil.copytree(_home / _here, _away / _there)
    shutil.copy(_home / "said.wav", _away / "said.wav")
    _sent = ptk.RemotePaths(
        [(str(_home / a), (_away / b).as_posix()) for a, b in (*_places.items(), ("said.wav", "said.wav"))]
    )
    shutil.move(str(_home), str(_home) + "_kept")

    _opened = str(_away / "in0" / "top.blend")
    bpy.ops.wm.open_mainfile(filepath=_opened)
    check("a scene opened where its libraries are not lacks what they hold", "deep" not in bpy.data.objects)
    check("DataNodes.all_loaded: a library that is not there", not btk.DataNodes.all_loaded())
    _env.open_sent_files(_sent)
    check(
        "open_sent_files: each scene it links, and the one that one links, is read from its place here",
        {"top", "mid", "deep"} <= set(bpy.data.objects.keys()) and not any(lib.is_missing for lib in bpy.data.libraries),
        [(lib.filepath, lib.is_missing) for lib in bpy.data.libraries],
    )
    _named = {
        os.path.basename(p): Path(p)
        for p in (bpy.path.abspath(i.filepath_raw, library=i.library) for i in bpy.data.images if i.filepath_raw)
    }
    check(
        "open_sent_files: so is each texture, a linked scene's too",
        all(_named[f"{n}.png"] == _away / _places[n + "tex"] / f"{n}.png" for n in ("top", "mid", "deep"))
        and all(tuple(i.size) == (4, 4) for i in bpy.data.images if i.filepath_raw and "gone" not in i.filepath_raw),
        _named,
    )
    check("open_sent_files: a file that was not sent is named where it was", _named["gone.png"] == _home / "gone.png", _named["gone.png"])
    check("open_sent_files: a sound named from its root", Path(bpy.data.sounds[0].filepath) == _away / "said.wav", bpy.data.sounds[0].filepath)
    check(
        "open_sent_files: what a modifier reads",
        Path(bpy.data.objects["top"].modifiers["Cache"].filepath) == _away / "media" / "a" / "moves.pc2",
    )
    _said = [n.filepath for n in bpy.data.materials["lamp"].node_tree.nodes if hasattr(n, "filepath")]
    check("open_sent_files: a lamp's profile, which a node reads", list(map(Path, _said)) == [_away / "media" / "a" / "lamp.ies"], _said)
    check("DataNodes.all_loaded: every library there, one a library links too", btk.DataNodes.all_loaded())

    # A scene made on this machine for another, whose files it names where they are there: on a share, too.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    for name, said in (("share", "M:/job/a/wood.png"), ("disk", "M:/job/b/wood.png"), ("beside", "//wood.png")):
        picture = bpy.data.images.new(name, 4, 4)
        picture.source, picture.filepath_raw = "FILE", said
        picture["spec"], picture["note"] = said, "from " + said
    _env.name_files_home(ptk.RemotePaths([("\\\\nas\\proj\\tex", "M:/job/a"), ("C:/proj/tex", "M:/job/b")]))
    _said = {i.name: (i.filepath_raw, i["spec"]) for i in bpy.data.images}
    check(
        "name_files_home: a file on a share, which Blender reads as one beside the scene if told by slashes",
        _said["share"] == ("\\\\nas\\proj\\tex\\wood.png",) * 2 and "nas/proj/tex/wood.png" in bpy.data.images["share"]["note"],
        (_said, bpy.data.images["share"]["note"]),
    )
    check("name_files_home: any other", _said["disk"] == ("C:/proj/tex/wood.png",) * 2 and _said["beside"] == ("//wood.png",) * 2, _said)

    # A scene linked twice, by the open one and by one of its libraries, each by its path from the root; and names that go
    # up more folders than there are above their scene's place here.
    _home, _away = Path(tmp, "h"), Path(tmp, "a")
    _low = _home.joinpath(*"n" * 14)
    _up = "//" + "../" * 15 + "far/"  # from a scene in a folder of _low
    _places = {"deep": _home / "deep", "far": _home / "far", "mid": _low / "mid", "top": _low / "top"}

    def _linking(name, links=(), says=()):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        _places[name].mkdir(parents=True)
        bpy.ops.mesh.primitive_cube_add()
        bpy.context.object.name = name
        held = bpy.data.collections.new(name + "_held")
        bpy.context.scene.collection.children.link(held)
        held.objects.link(bpy.context.object)
        for each in links:
            btk.link_blend_file(str(_places[each] / f"{each}.blend"), target_collection=held)
        for library in bpy.data.libraries:
            if library.name.startswith("far"):
                library.filepath = _up + "far.blend"
        for each in says:
            picture = bpy.data.images.new(each, 4, 4)
            picture.source, picture.filepath_raw = "FILE", _up + each
            held.objects.link(bpy.data.objects.new(each, None))
            bpy.data.objects[each].empty_display_type, bpy.data.objects[each].data = "IMAGE", picture
        bpy.ops.wm.save_as_mainfile(filepath=str(_places[name] / f"{name}.blend"), relative_remap=False)

    _linking("deep")
    _linking("far")
    _linking("mid", ("deep", "far"), ("m.png",))
    _linking("top", ("deep", "mid"), ("t.png",))
    _there = {name: _away / str(at) for at, name in enumerate(_places)}
    for name, folder in _there.items():
        shutil.copytree(_places[name], folder)
    _sent = ptk.RemotePaths([(str(_places[name]), folder.as_posix()) for name, folder in _there.items()])
    shutil.move(str(_home), str(_home) + "_kept")
    bpy.ops.wm.open_mainfile(filepath=str(_there["top"] / "top.blend"))
    _env.open_sent_files(_sent)
    check(
        "open_sent_files: a scene linked from two, by its path from the root, is there for both",
        not any(lib.is_missing for lib in bpy.data.libraries)
        and all(any(o.name == name and not o.is_missing for o in bpy.data.objects) for name in _places)
        and all(len(o.instance_collection.objects) for o in bpy.data.objects if o.instance_type == "COLLECTION"),
        [(lib.name, lib.filepath, lib.is_missing) for lib in bpy.data.libraries],
    )
    _said = {i.name: Path(bpy.path.abspath(i.filepath_raw, library=i.library)) for i in bpy.data.images}
    check(
        "open_sent_files: a name that goes up past this machine's root is the file it was",
        all(_said.get(name) == _there["far"] / name for name in ("m.png", "t.png")),
        _said,
    )

except Exception as e:
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())

ok = all(line.startswith("OK") for line in lines)
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
