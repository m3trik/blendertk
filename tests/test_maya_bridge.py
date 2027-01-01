"""blendertk MayaBridge feature test (headless Blender — bpy present, NO Qt).

Run: blender --background --factory-startup --python blendertk/tests/test_maya_bridge.py

Covers the Qt-free engine surface (exe discovery, template discovery, MEL builder, raw template
text) and the bpy-dependent FBX export (full + strip-materials), with ``btk.FbxUtils.export_selection_fbx``
stubbed. ``render_template`` / ``send`` are NOT exercised here: they import ``parameters`` ->
``uitk.bridge`` (Qt), which headless ``--factory-startup`` Blender lacks. Those (and the live panel
that builds the param widgets) are covered under the workspace ``.venv`` by
``test_blender_ui_handler.py``.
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


try:
    import bpy
    import blendertk as btk
    from blendertk.env_utils.ma_file._said import SceneSaid
    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge, _TEMPLATE_DIR

    def reset():
        bpy.ops.object.select_all(action="DESELECT")
        for o in list(bpy.data.objects):
            bpy.data.objects.remove(o, do_unlink=True)
        for m in list(bpy.data.materials):
            bpy.data.materials.remove(m)

    # ---- discovery (Qt-free) -------------------------------------------------
    resolved = MayaBridge().maya_path
    check(
        "maya_path returns None or a str (no raise)",
        resolved is None or isinstance(resolved, str),
        f"{resolved}",
    )
    check(
        "explicit maya_path wins", MayaBridge("X:/maya.exe").maya_path == "X:/maya.exe"
    )

    # ---- template discovery (Qt-free) ---------------------------------------
    pairs = MayaBridge.list_template_modes()
    # The three near-identical recipes collapsed into one options-driven template.
    check(
        "templates discovered",
        pairs == [("import", "send_to")],
        f"{pairs}",
    )
    check(
        "template_modes reads the header's Mode line",
        MayaBridge.template_modes(_TEMPLATE_DIR / "import.py") == ("send_to",),
    )
    # tentacle's Maya Bridge lists, reads and opens the engine's folder.
    check(
        "TEMPLATE_DIR is the engine's template folder",
        MayaBridge.TEMPLATE_DIR == _TEMPLATE_DIR,
    )
    # The allowed-list must cover every mode a spec actually serves: the helpers filter
    # declarations against it and silently fall back to entry [0], so a `save_as`
    # template left out of it reads as an interactive send -- which then routes through
    # send(), never populates __OUT_FILE__, and fails minutes into a launched Maya.
    # Derived from the specs so it cannot fall out of step; [0] stays the fallback.
    check(
        "allowed modes cover every registered spec mode",
        set(MayaBridge.template_modes_allowed)
        == {*MayaBridge.spec.modes, *MayaBridge.run_spec.modes},
        f"{MayaBridge.template_modes_allowed}",
    )
    check(
        "send_to is still the lenient fallback",
        MayaBridge.template_modes_allowed[0] == "send_to",
    )
    check(
        "the blocking template's own mode survives the strict read",
        MayaBridge.template_modes(_TEMPLATE_DIR / "_save_scene.py") == ("save_as",),
    )

    # ---- raw template text (Qt-free; render_template itself needs Qt) -------
    import_txt = (_TEMPLATE_DIR / "import.py").read_text()
    check(
        "import template: the payload placeholder",
        "__PAYLOAD_PATH__" in import_txt,
    )
    check(
        "import template: export-options placeholders present (panel visibility)",
        "__INCLUDE_MATERIALS__" in import_txt and "__EMBED_TEXTURES__" not in import_txt,
    )
    check(
        "unified template exposes both scene-behavior options",
        "__FRAME_VIEW__" in import_txt and "__CLEAR_SCENE__" in import_txt,
    )
    check(
        "a send starts from an empty scene, as the other bridge's does",
        MayaBridge(maya_path="C:/fake/maya.exe").params_defaults()["CLEAR_SCENE"] is True,
    )
    # The Maya-side execution is pinned by mayatk's suite; here we pin the template's wiring.
    landing_txt = (_TEMPLATE_DIR / "_landing.py").read_text()
    check(
        "landing: the payload lands through mayatk's one consumer",
        'engine(log_level="WARNING").import_payload(' in landing_txt
        and "import BlenderSceneImport" in landing_txt
        and "path, shader_type=shader_type" in landing_txt,
    )
    check(
        "landing: with no mayatk there, Maya imports its own text, no plugin's options in it",
        'type="mayaAscii"' in landing_txt and "returnNewNodes=True" in landing_txt and "FBX" not in landing_txt,
    )
    # One import path, one text: the bare import was two token-identical copies.
    check(
        "both scripts name the landing and import nothing themselves",
        all(
            txt.count("\n__LANDING__\n") == 1 and "i=True" not in txt and "import_payload(PAYLOAD" in txt
            for txt in (import_txt, (_TEMPLATE_DIR / "_save_scene.py").read_text())
        ),
    )

    # ---- MEL command builder (Qt-free) --------------------------------------
    # maya.exe decodes its command line in the ANSI code page (measured on Maya 2025:
    # Cyrillic arrived as "???"), and the script sits under %TEMP%, which holds the
    # user's name -- so the MEL names no path: it reads the script from the env var
    # the deliverer always sets. And Maya's open() decodes with the locale (cp1252),
    # which turned a UTF-8 payload path INSIDE the script into another path.
    import json
    import subprocess
    import glob
    import pythontk as ptk

    mel = MayaBridge._build_mel_command()
    check(
        "mel command names no path and is plain ASCII MEL",
        mel.startswith('python("')
        and mel.endswith('")')
        and mel.isascii()
        and ptk.AppLauncher.PYTHON_ARGV_VAR in mel
        and '"' not in mel[len('python("') : -len('")')]
        and "\\" not in mel,
        mel,
    )
    mel_dir = os.path.join(HERE, "temp_tests", f"mel Zo\u00eb \u2605 {os.getpid()}")
    os.makedirs(mel_dir, exist_ok=True)
    mel_script = os.path.join(mel_dir, "btk_to_maya.py")
    mel_out = os.path.join(mel_dir, "out.json")
    with open(mel_script, "w", encoding="utf-8") as fh:
        fh.write(
            "import json\n"
            "WORD = 'Zo\u00eb \u2605'\n"
            "def _word():\n"
            "    return WORD\n"
            f"json.dump([_word(), __name__], open({mel_out!r}, 'w', encoding='utf-8'))\n"
        )
    mayapys = sorted(glob.glob(r"C:\Program Files\Autodesk\Maya20*\bin\mayapy.exe"))
    if mayapys:
        # Maya's python() runs code in __main__; ``mayapy -c`` is that same frame.
        _, mel_env = ptk.AppLauncher.python_args_via_env([mel_script])
        mel_run = subprocess.run(
            [mayapys[-1], "-c", mel[len('python("') : -len('")')]],
            env=mel_env,
            capture_output=True,
            text=True,
            timeout=300,
        )
        mel_seen = None
        if os.path.isfile(mel_out):
            with open(mel_out, encoding="utf-8") as fh:
                mel_seen = json.load(fh)
        check(
            "mel body runs a non-ASCII script, decoded as UTF-8, in __main__ (mayapy)",
            mel_seen == ["Zo\u00eb \u2605", "__main__"],
            ascii((mel_seen, mel_run.returncode, mel_run.stderr[-400:])),
        )
    shutil.rmtree(mel_dir, ignore_errors=True)

    # ---- save_as: the blocking route to a native .ma (Qt-FREE by design) -----
    # This is the whole point of the mode: a headless Blender must be able to write a
    # Maya scene, and headless Blender has no Qt -- so params/rendering may not touch
    # uitk here. The mayapy run itself is stubbed (it costs ~6s and needs Maya).
    from pythontk import ScriptTemplate
    from pythontk import ScriptRunDeliverer
    from blendertk.env_utils.maya_bridge._maya_bridge import DEFAULTS

    save_txt = (_TEMPLATE_DIR / "_save_scene.py").read_text()
    check(
        "save template hidden from the panel list (not a user-pickable recipe)",
        "_save_scene" not in {p.stem for p in MayaBridge.list_templates()},
    )
    check(
        "save template declares only save_as",
        ScriptTemplate.declared_modes(_TEMPLATE_DIR / "_save_scene.py") == ("save_as",),
    )
    check(
        "save template: renames + saves, and exits hard (artifact is the verdict)",
        # Saved beside OUT_FILE and renamed to it last: a mayapy that dies part way
        # through its save leaves no artifact to count as finished (2026-12-09).
        "cmds.file(rename=OUT_PART)" in save_txt
        and "replace_file(OUT_PART, OUT_FILE)" in save_txt
        and save_txt.index("save=True") < save_txt.index("replace_file(OUT_PART, OUT_FILE)")
        and "save=True" in save_txt
        # ProcessExit, never a bare os._exit: on Windows that still runs every DLL's
        # detach, where Maya's destructors fault -- a crash dump plus a [Recovered]
        # copy of the saved scene in the temp dir per save_as (the pulls' shape).
        and save_txt.rstrip().endswith("pythontk.ProcessExit.run(main)")
        and "os._exit(" not in save_txt,
    )
    import ast as _take_ast

    # 2026-12-03: a save whose sidecar materials did not land named the payload's
    # .fbm in temp (measured: the FBX's own materials read it, and the temp sweep
    # reclaims it). The save hands the import its scene's media home, and the
    # interactive send its open project's (2026-12-06: the payload goes once the
    # scene has it, so what the scene reads of it must not).
    def _returned(text, name):
        fn = next(
            (
                n
                for n in _take_ast.parse(text).body
                if isinstance(n, _take_ast.FunctionDef) and n.name == name
            ),
            None,
        )
        if fn is None:
            return []
        return [
            _take_ast.unparse(n.value)
            for n in _take_ast.walk(fn)
            if isinstance(n, _take_ast.Return) and n.value is not None
        ]

    check(
        "both templates: a texture read from temp is copied to the scene's media home",
        "media_home=media_home()" in landing_txt
        and _returned(save_txt, "media_home")
        == ["MEDIA_DIR"]
        and _returned(import_txt, "media_home")
        == ["FbxUtils._source_media_dir(SOURCE_SCENE)", "None"],
        f"save={_returned(save_txt, 'media_home')} send={_returned(import_txt, 'media_home')}",
    )
    check(
        "save template: .mb only when asked for, else mayaAscii",
        'mayaBinary" if OUT_FILE.lower().endswith(".mb")' in save_txt,
    )

    sa_hp = MayaBridge(maya_path="C:/fake/maya.exe").headless_app_path
    check(
        "headless route resolves a mayapy (or None where Maya is absent)",
        sa_hp is None or os.path.basename(sa_hp).lower().startswith("mayapy"),
        f"{sa_hp}",
    )

    # Qt-free params: the engine still knows its own defaults with no uitk import.
    sa_bridge = MayaBridge(maya_path="C:/fake/bin/maya.exe")
    check(
        "params_defaults answers without Qt",
        sa_bridge.params_defaults() == DEFAULTS,
        f"{sa_bridge.params_defaults()}",
    )
    # Each material keeps its own images: the game shader where its slots take them
    # as they are, else Standard Surface, which reads a packed map. Paired with the
    # Maya-side pull default (mayatk: BlenderSceneImport.import_scene) -- same
    # rebuild, so the two must not disagree; each side pins its own.
    check(
        "default rebuild shader is each material's own",
        DEFAULTS["SHADER_TYPE"] == "auto",
        DEFAULTS["SHADER_TYPE"],
    )

    sa_runs = []

    def sa_fake_run(app_exe, script_text, *, artifact, launch_args, timeout, env=None):
        import pythontk as ptk

        sa_runs.append(
            {
                "app": app_exe,
                "script": script_text,
                "artifact": artifact,
                "args": list(launch_args("S.py")) if launch_args else None,
                "env": env,
            }
        )
        with open(artifact, "w", encoding="utf-8") as fh:
            fh.write("//Maya ASCII\n")
        return ptk.ScriptRunResult(
            artifact=artifact, returncode=0, output="", duration=0.1, script_path="S.py"
        )

    sa_dir = tempfile.mkdtemp(prefix="btk_save_as_")
    # The run is faked, but the bridge resolves a mayapy before it: pin a stand-in so
    # this never depends on a real Maya install (Linux and clean Windows boxes have none).
    sa_mayapy = os.path.join(sa_dir, "mayapy.exe" if os.name == "nt" else "mayapy")
    open(sa_mayapy, "w").close()
    sa_orig_mayapy_env = os.environ.get("MAYAPY_EXE")
    os.environ["MAYAPY_EXE"] = sa_mayapy
    sa_orig_run = ScriptRunDeliverer.run
    ScriptRunDeliverer.run = staticmethod(sa_fake_run)
    try:
        reset()
        bpy.ops.mesh.primitive_cube_add()
        bpy.context.active_object.name = "SaveAsCube"
        bpy.ops.object.select_all(action="DESELECT")  # nothing selected on purpose

        sa_out = os.path.join(sa_dir, "asset.mb")  # what only Maya writes
        sa_result = sa_bridge.save_as(sa_out)
        check("save_as returns the written artifact", bool(sa_result), f"{sa_result}")
        # NOTE: never echo the run record itself -- it carries the child env.
        # No launch_args: the runner's interpreter default, which carries the script
        # path in the env -- mayapy decodes its command line in the ANSI code page.
        check(
            "save_as ran ONE headless mayapy, interpreter default (path off argv)",
            len(sa_runs) == 1 and sa_runs[0]["args"] is None,
            f"{len(sa_runs)} run(s), argv={sa_runs[0]['args'] if sa_runs else None}",
        )
        check(
            "save_as env carries the fast-start vars",
            (sa_runs[0]["env"] or {}).get("MAYA_SKIP_USERSETUP_PY") == "1",
        )
        import re

        sa_script = sa_runs[0]["script"]
        # mayapy writes a staging sibling; the caller's path is the promotion target,
        # so a failed run can never destroy an existing scene file.
        sa_staged = ScriptRunDeliverer._staging_path(sa_out)
        check(
            "rendered save script points at the staging sibling + the payload",
            f'OUT_FILE = r"{sa_staged.replace(os.sep, "/")}"' in sa_script
            and f'OUT_PART = r"{ScriptRunDeliverer._partial_path(sa_staged).replace(os.sep, "/")}"'
            in sa_script
            and not re.findall(r"__[A-Z][A-Z0-9_]*__", sa_script),
        )
        check(
            "the staged file is promoted to the caller's path",
            os.path.isfile(sa_out) and not os.path.exists(sa_staged),
        )
        import ast

        ast.parse(sa_script)  # raises -> caught by the outer handler
        check("rendered save script is valid Python", True)

        # "Save the scene as ..." means the SCENE -- nothing was selected above.
        sa_runs.clear()
        check(
            "save_as defaults to the whole scene, not the selection",
            [o.name for o in sa_bridge._scene_objects()] == ["SaveAsCube"],
            f"{[o.name for o in sa_bridge._scene_objects()]}",
        )

        sa_bare = sa_bridge.save_as(os.path.join(sa_dir, "bare"))
        check(
            "a bare path gets .ma, written here though a Maya is there to ask",
            sa_bare == {"output": os.path.join(sa_dir, "bare.ma")}
            and not sa_runs
            and "SaveAsCube" in {n.name for n in ptk.MaText.load(sa_bare["output"]).nodes.values()},
            f"{sa_bare} {len(sa_runs)} run(s)",
        )
        sa_apps = [bool(sa_bridge.save_app(os.path.join(sa_dir, name))) for name in ("a", "a.ma", "a.mb")]
        sa_bridge.save_as(os.path.join(sa_dir, "shaded.ma"), params={"SHADER_TYPE": "stingray"})
        check("Maya runs for a .mb, and for a .ma whose materials it is to make anew", sa_apps == [False, False, True] and len(sa_runs) == 1, f"{sa_apps} {len(sa_runs)} run(s)")

        sa_runs.clear()
        sa_bad = sa_bridge.save_as(sa_out, template="import")
        check(
            "the interactive import template is rejected for save_as (preflight)",
            sa_bad is None and not sa_runs,
        )

        class NoMaya(MayaBridge):
            headless_app_path = None

        sa_alone = os.path.join(sa_dir, "alone.ma")
        sa_said = []
        sa_none = NoMaya()
        sa_none.logger = type("L", (), {n: (lambda _self, *a, **k: sa_said.append(str(a[0]))) for n in ("debug", "info", "warning", "error", "success")})()
        sa_result = sa_none.save_as(sa_alone)
        check(
            "with no Maya on the machine a .ma is the same file, and the log has nothing to add",
            sa_result == {"output": sa_alone}
            and "SaveAsCube" in {n.name for n in ptk.MaText.load(sa_alone).nodes.values()}
            and not sa_runs
            and not any("Maya" in line for line in sa_said),
            f"{sa_result} {sa_said}",
        )
        sa_none.save_as(sa_alone, params={"SHADER_TYPE": "stingray"})
        check("but for what only Maya makes, which it names", any("another shader" in line for line in sa_said), f"{sa_said}")
        sa_there, sa_save = [], ptk.ScriptLaunchBridge.save_as
        ptk.ScriptLaunchBridge.save_as = lambda self, out, objects=None, **asked: sa_there.append((self.run_on, os.path.basename(out)))
        try:
            sa_none.run_on = "desk"
            sa_none.save_as(sa_alone)
            sa_none.save_as(sa_alone, params={"SHADER_TYPE": "stingray"})
        finally:
            ptk.ScriptLaunchBridge.save_as, sa_none.run_on = sa_save, ""
        check("the Maya of the machine it runs on makes that, though there is none here", sa_there == [("desk", "alone.ma")], f"{sa_there}")
        sa_handed, sa_write = [], NoMaya.write_transfer
        NoMaya.write_transfer = lambda _self, out, objects=None, **kept: sa_handed.append(kept) or out
        try:
            sa_none.save_as(sa_alone, params={"a": 1}, media_dir="X:/kept", template="_save_scene", timeout=5)
        finally:
            NoMaya.write_transfer = sa_write
        check(
            "what was asked of the file holds there too (a media folder), and what was of Maya's run goes",
            sa_handed == [{"params": {"a": 1}, "media_dir": "X:/kept"}],
            f"{sa_handed}",
        )
        check(
            "only Maya writes a .mb: refused where there is none",
            sa_none.save_as(os.path.join(sa_dir, "alone.mb")) is None
            and not os.path.exists(os.path.join(sa_dir, "alone.mb")),
        )
    finally:
        ScriptRunDeliverer.run = staticmethod(sa_orig_run)
        if sa_orig_mayapy_env is None:
            os.environ.pop("MAYAPY_EXE", None)
        else:
            os.environ["MAYAPY_EXE"] = sa_orig_mayapy_env
        shutil.rmtree(sa_dir, ignore_errors=True)

    # ---- the shared export mixin's FBX half (bpy; plain params dict, no Qt) ------
    # This bridge writes a ``.ma`` alone (2026-12-16); the mixin's FBX writer serves the
    # asset bridges, and any bridge that offers it.
    class FbxHandoff(MayaBridge):
        """A bridge that offers an FBX."""

        carriers = ("fbx",)

    captured = {}

    def fake_export(filepath=None, objects=None, **opts):
        captured["names"] = [o.name for o in (objects or [])]
        captured["mat_counts"] = [
            len(o.data.materials)
            if getattr(o, "data", None) is not None and hasattr(o.data, "materials")
            else -1
            for o in (objects or [])
        ]
        captured["opts"] = dict(opts)
        return filepath

    orig_export = btk.FbxUtils.export_selection_fbx
    btk.FbxUtils.export_selection_fbx = fake_export
    try:
        bridge = FbxHandoff(maya_path="C:/fake/maya.exe")
        tmp_fbx = os.path.join(tempfile.gettempdir(), "btk_maya_bridge_test.fbx")

        # full materials
        reset()
        bpy.ops.mesh.primitive_cube_add()
        cube = bpy.context.active_object
        btk.assign_mat([cube], btk.create_mat("standard", name="MB"))
        captured.clear()
        bridge._export_fbx(
            [cube],
            tmp_fbx,
            {
                "INCLUDE_MATERIALS": True,
                "EMBED_TEXTURES": False,
                "TRIANGULATE": True,
                "APPLY_UNIT_SCALE": True,
            },
        )
        check(
            "export(full): the original object is exported (materials kept)",
            captured["names"] == [cube.name],
        )
        check(
            "export(full): opts map params, the textures named where they are",
            captured["opts"].get("use_triangles") is True
            and not captured["opts"].get("embed_textures")
            and captured["opts"].get("path_mode") == "ABSOLUTE"
            and captured["opts"].get("apply_unit_scale") is True,
        )

    finally:
        btk.FbxUtils.export_selection_fbx = orig_export

    # ---- A send without materials: the objects themselves, none shaded --------
    # It copied the objects and exported the stripped copies, whose ``.001``
    # names no record of the scene joins (2026-12-06).
    reset()
    um_dir = tempfile.mkdtemp(prefix="btk_unshaded_")
    try:
        um_image = bpy.data.images.new("um_wall", 4, 4)
        um_image.filepath_raw = os.path.join(um_dir, "um_wall.png")
        um_image.file_format = "PNG"
        um_image.save()
        um_mat = btk.create_mat("standard", name="UM")
        um_tex = um_mat.node_tree.nodes.new("ShaderNodeTexImage")
        um_tex.image = um_image
        um_bsdf = next(n for n in um_mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
        um_mat.node_tree.links.new(um_tex.outputs["Color"], um_bsdf.inputs["Base Color"])
        um_root = bpy.data.objects.new("um_group", None)
        bpy.context.scene.collection.objects.link(um_root)
        bpy.ops.mesh.primitive_cube_add()
        um_cube = bpy.context.active_object
        um_cube.name = "um_kid"
        um_cube.parent = um_root
        btk.assign_mat([um_cube], um_mat)
        um_before = {o.name for o in bpy.data.objects}, {m.name for m in bpy.data.meshes}
        um_fbx = os.path.join(um_dir, "out", "unshaded.fbx")
        os.makedirs(os.path.dirname(um_fbx))
        FbxHandoff(maya_path="C:/fake/maya.exe")._export_fbx(
            [um_root, um_cube], um_fbx, {"INCLUDE_MATERIALS": False}
        )
        um_file = ptk.FbxFile.load(um_fbx)
        # A texture the send drops is copied nowhere (copying one in the cloud
        # downloads it): the exporter's COPY wrote it beside the file. Fixed: 2026-12-09
        check(
            "no materials: no texture is copied beside the file",
            os.listdir(os.path.dirname(um_fbx)) == ["unshaded.fbx"],
            os.listdir(os.path.dirname(um_fbx)),
        )
        check(
            "no materials: the objects ship under their own names",
            sorted(um_file.object_names("Model")) == ["um_group", "um_kid"],
            str(um_file.object_names("Model")),
        )
        check(
            "no materials: the file holds no material, texture or image",
            not any(um_file.object_names(k) for k in ("Material", "Texture", "Video")),
        )
        check(
            "no materials: the scene is as it was, materials included",
            um_before
            == ({o.name for o in bpy.data.objects}, {m.name for m in bpy.data.meshes})
            and [m.name for m in um_cube.data.materials] == [um_mat.name],
        )
    finally:
        shutil.rmtree(um_dir, ignore_errors=True)

    # ---- a module's own data node goes with the scene it is in ----------------------
    # A plain append's ``data_export.001``: it was deleted before the send, the
    # entries of the module's nodes with it. Added: 2026-12-15; Changed: 2026-12-26
    class ShipsTheRecords(MayaBridge):
        """A bridge whose send ships the scene's records (the web preview's way)."""

        include_data_export = True

    for _settle_class in (MayaBridge, ShipsTheRecords):
        reset()
        bpy.ops.mesh.primitive_cube_add()
        bpy.context.active_object.name = "settled_cube"
        ptk.SceneRecords.LIGHTMAPS.save(btk.DataNodes, {"objects": []})
        _left = bpy.data.objects.new("data_export.001", None)
        bpy.context.scene.collection.objects.link(_left)
        _left["lightmap_metadata"] = '{"version": 1, "objects": []}'
        _settle_bridge = _settle_class(maya_path="C:/fake/maya.exe")
        _settle_request = ptk.HandoffRequest(
            template="import", mode="send_to", params=_settle_bridge.merge_params(None)
        )
        try:
            _sent = _settle_bridge._produce(
                _settle_bridge._scene_objects(), _settle_request
            )
            _names = {n.name for n in ptk.MaText.load(_sent.primary).nodes.values()}
        except (ReferenceError, RuntimeError) as _error:
            _names = {repr(_error)}
        check(
            f"a module's data node goes with {_settle_class.__name__}'s send, and the scene keeps it",
            {"settled_cube", "data_export_001"} <= _names
            and bpy.data.objects.get("data_export.001") is _left,
            str(_names),
        )

    # ---- a send without lights leaves them out, whole ---------------------------
    # One became an empty group of its name. A light that holds something stays as that.
    reset()
    bpy.ops.mesh.primitive_cube_add()
    _lit = bpy.context.active_object
    _lit.name = "lit_cube"
    for _name in ("lone_light", "holding_light"):
        _light = bpy.data.objects.new(_name, bpy.data.lights.new(_name, "POINT"))
        bpy.context.scene.collection.objects.link(_light)
    _lit.parent = bpy.data.objects["holding_light"]
    for _wanted in (True, False):
        _bridge = MayaBridge(maya_path="C:/fake/maya.exe")
        _sent = _bridge._produce(
            _bridge._scene_objects(),
            ptk.HandoffRequest(
                template="import", mode="send_to", params=_bridge.merge_params({"INCLUDE_LIGHTS": _wanted})
            ),
        )
        _text = ptk.MaText.load(_sent.primary)
        _kinds = {n.name: n.type for n in _text.nodes.values() if not n.default}
        check(
            f"a send with lights {'on' if _wanted else 'off'} holds {'both' if _wanted else 'none'}",
            ("lone_light" in _kinds) is _wanted
            and "holding_light" in _kinds
            and list(_kinds.values()).count("pointLight") == (2 if _wanted else 0),
            str(_kinds),
        )

    # ---- what a person turns off, or on, shapes the file ---------------------------------
    reset()
    bpy.context.scene.unit_settings.scale_length = 0.01
    bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0))
    _asked = bpy.context.active_object
    _asked.name = "asked_cube"
    _asked.data.materials.append(bpy.data.materials.new("paint"))
    for _params, _place, _corners, _wears in (
        ({}, 3.0, 4, "paint"),
        ({"APPLY_UNIT_SCALE": False, "TRIANGULATE": True, "INCLUDE_MATERIALS": False}, 300.0, 3, "initialShadingGroup"),
    ):
        _bridge = MayaBridge(maya_path="C:/fake/maya.exe")
        _sent = _bridge._produce(
            [_asked], ptk.HandoffRequest(template="import", mode="send_to", params=_bridge.merge_params(_params))
        )
        _read = ptk.MaReading(_sent.primary)
        ((_uid, _node),) = [(uid, n) for uid, n in _read.nodes.nodes.items() if n.name == "asked_cube"]
        _faces = {len(face) for face in _read.nodes.mesh(_uid).faces}
        _groups = [n.name for n in _read.text.nodes.values() if n.type == "shadingEngine" and n.sources.get("dagSetMembers[0]")]
        check(
            f"a send with {sorted(_params) or 'nothing'} set apart from the defaults is written so",
            abs(_read.nodes.world(_uid)[0][3] - _place) < 1e-3
            and _faces == {_corners}
            and [name.startswith(_wears) for name in _groups] == [True],
            (_read.nodes.world(_uid)[0][3], _faces, _groups),
        )

    # ---- the shared export mixin's USD half (bpy; ``UsdUtils.export`` stubbed) -
    # The mixin's USD writer
    # serves the texturing bridges, and any bridge that offers it: native
    # materials-off, animation sampled only where it moves, and LOUD where USD
    # flattens what FBX carries (linked duplicates).
    check("the Maya bridge writes a Maya scene", MayaBridge.carriers == ("ma",))
    check("no option of the send picks another", "CARRIER" not in DEFAULTS)

    class UsdHandoff(MayaBridge):
        """A bridge that offers USD beside FBX, flat copies refused (the default)."""

        carriers = ("fbx", "usd")

    usd_captured = {}

    def fake_usd_export(
        filepath=None, objects=None, selection_only=True, frame_range=None, **opts
    ):
        usd_captured["names"] = [o.name for o in (objects or [])]
        usd_captured["opts"] = dict(opts)
        usd_captured["frame_range"] = frame_range
        usd_captured["selection_only"] = selection_only
        usd_captured["bracket_depth"] = btk.FbxUtils._export_depth
        return filepath

    orig_usd_export = btk.UsdUtils.export
    btk.UsdUtils.export = staticmethod(fake_usd_export)
    try:
        bridge = UsdHandoff(maya_path="C:/fake/maya.exe")
        reset()
        bpy.ops.mesh.primitive_cube_add()
        cube = bpy.context.active_object
        btk.assign_mat([cube], btk.create_mat("standard", name="MBU"))
        tmp_usd = os.path.join(tempfile.gettempdir(), "btk_maya_bridge_test.usd")

        # dispatch on the extension: .usd -> the USD writer, .fbx -> the FBX one
        usd_captured.clear()
        captured.clear()
        btk.FbxUtils.export_selection_fbx = fake_export
        try:
            bridge._export_payload([cube], tmp_usd, {"INCLUDE_MATERIALS": True})
            check(
                "usd: a .usd payload path selects the USD writer",
                usd_captured.get("names") == [cube.name] and not captured,
            )
            usd_captured.clear()
            bridge._export_payload([cube], tmp_fbx, {"INCLUDE_MATERIALS": True})
            check(
                "usd: a .fbx payload path still selects the FBX writer",
                captured.get("names") == [cube.name] and not usd_captured,
            )
        finally:
            btk.FbxUtils.export_selection_fbx = orig_export

        # the live-verified interchange option set, params mapped natively
        usd_captured.clear()
        bridge._export_usd(
            [cube], tmp_usd, {"INCLUDE_MATERIALS": True, "TRIANGULATE": True}
        )
        o = usd_captured["opts"]
        check(
            "usd: interchange options (preview surface, KEEP textures, flat, one prim per object)",
            o.get("export_materials") is True
            and o.get("generate_preview_surface") is True
            and o.get("export_textures_mode") == "KEEP"
            and o.get("relative_paths") is False
            and o.get("use_instancing") is False
            and o.get("merge_parent_xform") is True
            and o.get("root_prim_path") == ""
            and o.get("triangulate_meshes") is True
            and o.get("export_animation") is False,
            str(o),
        )
        check(
            "usd: selection-only, static send samples no frames",
            usd_captured["selection_only"] is True
            and usd_captured["frame_range"] is None,
        )

        # materials off is a native flag -- no strip copies, the scene is untouched
        usd_captured.clear()
        before_objects = set(bpy.data.objects)
        bridge._export_usd([cube], tmp_usd, {"INCLUDE_MATERIALS": False})
        check(
            "usd: materials off exports the ORIGINAL with export_materials=False",
            usd_captured["names"] == [cube.name]
            and usd_captured["opts"].get("export_materials") is False
            and set(bpy.data.objects) == before_objects,
        )

        # animation: only the frames that carry motion, clamped to the scene
        scene = bpy.context.scene
        scene.frame_start, scene.frame_end = 1, 250
        cube.keyframe_insert("location", frame=10)
        cube.location.x += 2
        cube.keyframe_insert("location", frame=40)
        usd_captured.clear()
        bridge._export_usd([cube], tmp_usd, {"INCLUDE_ANIMATION": True})
        check(
            "usd: an animated send samples the keys' own span",
            usd_captured["opts"].get("export_animation") is True
            and tuple(usd_captured["frame_range"] or ()) == (10, 40),
            str(usd_captured["frame_range"]),
        )
        check(
            "usd: sampling_frame_range is None for a static object",
            btk.UsdUtils.sampling_frame_range([]) is None,
        )
        cube.animation_data_clear()

        # linked duplicates: refused by default, flattened-with-warning on opt-in
        twin = cube.copy()  # shares cube.data -> a linked duplicate
        bpy.context.scene.collection.objects.link(twin)
        check(
            "usd: linked duplicates are found within the export set",
            bridge._linked_duplicates([cube, twin])
            == {cube.data.name: [cube.name, twin.name]}
            and bridge._linked_duplicates([cube]) == {},
        )
        usd_captured.clear()
        refused = None
        try:
            bridge._export_usd([cube, twin], tmp_usd, {})
        except RuntimeError as error:
            refused = str(error)
        check(
            "usd: a linked-duplicate send is REFUSED, naming FBX as the route",
            refused is not None
            and "FBX" in refused
            and cube.data.name in refused
            and not usd_captured,
            str(refused),
        )
        bridge.usd_flattens_instances = True
        try:
            usd_captured.clear()
            bridge._export_usd([cube, twin], tmp_usd, {})
            check(
                "usd: a texturing bridge may flatten instead (opt-in flag)",
                sorted(usd_captured.get("names", [])) == sorted([cube.name, twin.name]),
            )
        finally:
            bridge.usd_flattens_instances = False

        check(
            "usd: sanitize_prim_name mirrors the exporter's rewrite",
            btk.UsdUtils.sanitize_prim_name("Chair.001") == "Chair_001"
            and btk.UsdUtils.sanitize_prim_name("1digit") == "_1digit"
            and btk.UsdUtils.sanitize_prim_name("") == "_",
        )

        # REGRESSION (2026-09-18): the USD send ran no export bracket, so a
        # session stager (the shadow preview stands down for a write) was
        # never prepared for it -- or, when the carrier's publish prepared
        # it, never finished. Same bracket as the FBX send.
        _usd_stages = []
        btk.FbxUtils.register_export_stager(
            "probe_stager",
            prepare=lambda: _usd_stages.append("prepare"),
            finish=lambda: _usd_stages.append("finish"),
        )
        try:
            usd_captured.clear()
            bridge._export_usd([cube], tmp_usd, {})
        finally:
            btk.FbxUtils.unregister_export_stager("probe_stager")
        check(
            "usd: the write runs inside the export bracket, stagers finished after",
            usd_captured.get("bracket_depth") == 1
            and _usd_stages == ["prepare", "finish"]
            and btk.FbxUtils._export_depth == 0,
            f"depth={usd_captured.get('bracket_depth')} stages={_usd_stages}",
        )
    finally:
        btk.UsdUtils.export = orig_usd_export

    # ---- texture-manifest sidecar (bpy; the send half of the materials fix) --
    reset()
    tex_path = os.path.join(tempfile.gettempdir(), "btk_mb_BaseColor.png")
    img = bpy.data.images.new("btk_mb_BaseColor", 8, 8)
    img.filepath_raw = tex_path
    img.file_format = "PNG"
    img.save()

    # Textured mat: image routed through a Mix node — the case Blender's FBX
    # exporter carries NOTHING for (only near-direct socket wiring rides).
    mat = bpy.data.materials.new("MB_textured")
    btk.MatUtils.get_node_tree(mat, create=True)
    bsdf = next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    tex_node = mat.node_tree.nodes.new("ShaderNodeTexImage")
    tex_node.image = bpy.data.images.load(tex_path)
    mix = mat.node_tree.nodes.new("ShaderNodeMix")
    mix.data_type = "RGBA"
    mat.node_tree.links.new(tex_node.outputs["Color"], mix.inputs["A"])
    mat.node_tree.links.new(mix.outputs["Result"], bsdf.inputs["Base Color"])
    # A generated image (no file, no stored bytes) -> an entry with no file,
    # which says so (``unread``): a named warning Maya-side.
    packed = bpy.data.materials.new("MB_packed")
    btk.MatUtils.get_node_tree(packed, create=True)
    packed_tex = packed.node_tree.nodes.new("ShaderNodeTexImage")
    packed_tex.image = bpy.data.images.new("MB_generated", 4, 4)
    # Images stored in the .blend alone, one in a format Maya cannot open. Each
    # was an entry with no file, so it never reached Maya (2026-12-06).
    stored = bpy.data.materials.new("MB_stored")
    btk.MatUtils.get_node_tree(stored, create=True)
    stored_bsdf = next(n for n in stored.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    stored_dir = tempfile.mkdtemp(prefix="btk_stored_")
    stored_images = []
    for stored_name, stored_format, stored_socket in (
        ("MB_sign_Base_Color", "PNG", "Base Color"),
        ("MB_sign_Roughness", "WEBP", "Roughness"),
    ):
        made = bpy.data.images.new(stored_name, 4, 4)
        made.file_format = stored_format
        made.filepath_raw = os.path.join(stored_dir, f"{stored_name}.{stored_format.lower()}")
        made.save()
        kept = bpy.data.images.load(made.filepath_raw)
        kept.pack()
        bpy.data.images.remove(made)
        stored_images.append(kept)
        stored_tex = stored.node_tree.nodes.new("ShaderNodeTexImage")
        stored_tex.image = kept
        stored.node_tree.links.new(stored_tex.outputs["Color"], stored_bsdf.inputs[stored_socket])
    shutil.rmtree(stored_dir)
    # A material of values alone: its entry states them (2026-12-03; it was
    # skipped as "flat colors ride the FBX fine", and FBX's material model
    # holds no metal or roughness).
    flat = bpy.data.materials.new("MB_flat")
    btk.MatUtils.get_node_tree(flat, create=True)
    next(n for n in flat.node_tree.nodes if n.type == "BSDF_PRINCIPLED").inputs["Metallic"].default_value = 0.35
    # A material with no shader at all: what a solid viewport draws it as (2026-12-23; it had
    # no entry, and arrived gray).
    bare = bpy.data.materials.new("MB_bare")
    btk.MatUtils.get_node_tree(bare, create=True)
    for _node in [n for n in bare.node_tree.nodes if n.type == "BSDF_PRINCIPLED"]:
        bare.node_tree.nodes.remove(_node)

    bpy.ops.mesh.primitive_cube_add()
    cube_a = bpy.context.active_object
    cube_a.data.materials.append(mat)
    bpy.ops.mesh.primitive_cube_add()
    cube_b = bpy.context.active_object
    cube_b.data.materials.append(mat)  # shared datablock -> ONE entry, two objects
    cube_b.data.materials.append(packed)
    cube_b.data.materials.append(flat)
    cube_b.data.materials.append(bare)
    cube_b.data.materials.append(stored)

    manifest_ma = os.path.join(tempfile.gettempdir(), "btk_mb_manifest.ma")
    manifest_media = os.path.splitext(manifest_ma)[0] + ".media"
    shutil.rmtree(manifest_media, ignore_errors=True)

    def said_of(objects, **params):
        """What a send says of *objects* beside their geometry."""
        return SceneSaid(objects, media=manifest_media).read(rig=[1.0], keys=False, **params)

    def looks_of(*objects):
        """What a send says of each material *objects* wear, each asked for by its wearer."""
        said = SceneSaid(objects, media=manifest_media)
        worn = dict.fromkeys(slot.material for obj in objects for slot in obj.material_slots)
        return {material.name: said.worn(material) for material in worn}

    entries = looks_of(cube_a, cube_b)
    check(
        "manifest: one entry per material",
        set(entries) == {"MB_textured", "MB_packed", "MB_flat", "MB_stored", "MB_bare"},
        f"{sorted(entries)}",
    )
    check(
        "manifest: one with no shader is what a solid viewport draws",
        [round(part, 4) for part in entries["MB_bare"]["props"]["base_color"]] == [0.8, 0.8, 0.8],
        entries["MB_bare"],
    )
    check(
        "manifest: a material of values alone is an entry of them",
        entries["MB_flat"]["maps"] == []
        and "files" not in entries["MB_flat"]
        and abs(entries["MB_flat"]["props"]["metallic"] - 0.35) < 1e-6
        and ptk.MaterialReading.check(entries["MB_flat"]) == [],
        f"{entries.get('MB_flat')}",
    )
    manifest = said_of([cube_a, cube_b])
    check(
        "manifest: each section holds what it declares",
        ptk.TransferSections.problems(manifest) == [],
        f"{ptk.TransferSections.problems(manifest)}",
    )
    check(
        "manifest: a value stands beside a map, never in its place",
        "base_color" not in entries["MB_textured"]["props"]
        and "roughness" in entries["MB_textured"]["props"],
        f"{entries['MB_textured'].get('props')}",
    )
    # A reading entry (``ptk.MaterialReading.entry``): the image crosses once, as
    # the map the graph makes of it (behind a Mix it is still the base color's).
    check(
        "manifest: an entry is the material's reading, its image stated once",
        entries["MB_textured"]["maps"]
        == [{"channel": "baseColor", "file": os.path.abspath(tex_path)}]
        and "files" not in entries["MB_textured"]
        and "slots" not in entries["MB_textured"]
        and entries["MB_textured"]["shader_type"] == "principled_bsdf",
        str(entries["MB_textured"]),
    )
    # 2026-12-03: the entry with no file was what the Maya side warned of by
    # name; its values now build the material, so the entry says the image.
    check(
        "manifest: a generated image -> file-less entry that says so (named warning, not silence)",
        entries["MB_packed"]["maps"] == []
        and not entries["MB_packed"].get("files")
        and len(entries["MB_packed"].get("unread") or ()) == 1
        and "not there to open" in entries["MB_packed"]["unread"][0]
        and ptk.MaterialReading.check(entries["MB_packed"]) == [],
        f"{entries['MB_packed']}",
    )
    sent_files = {m["channel"]: m["file"] for m in entries["MB_stored"]["maps"]}
    check(
        "manifest: an image stored in the .blend alone is sent as a file beside the payload",
        {c: os.path.basename(f) for c, f in sent_files.items()}
        == {"baseColor": "MB_sign_Base_Color.png", "roughness": "MB_sign_Roughness.png"}
        and all(
            os.path.isfile(f)
            and os.path.normcase(f).startswith(os.path.normcase(manifest_media) + os.sep)
            and open(f, "rb").read(4) == bytes((0x89, 0x50, 0x4E, 0x47))
            for f in sent_files.values()
        )
        and not entries["MB_stored"].get("unread"),
        f"{entries['MB_stored']}",
    )
    check(
        "manifest: the scene's own images are left as they are",
        [i.file_format for i in stored_images] == ["PNG", "WEBP"]
        and all(i.packed_file is not None for i in stored_images)
        and stored_images[1].filepath.endswith(".webp")
        and not [i for i in bpy.data.images if i.name.startswith("MB_sign") and i not in stored_images],
        f"{[(i.name, i.file_format, i.filepath) for i in bpy.data.images]}",
    )
    shutil.rmtree(manifest_media, ignore_errors=True)

    # An image on disk in a format Maya cannot open is sent as a PNG too: the
    # refusal read only images stored in the .blend. Fixed: 2026-12-09
    disk_dir = tempfile.mkdtemp(prefix="btk_disk_webp_")
    disk_made = bpy.data.images.new("MB_disk_Roughness", 4, 4)
    disk_made.file_format = "WEBP"
    disk_made.filepath_raw = os.path.join(disk_dir, "MB_disk_Roughness.webp")
    disk_made.save()
    disk_image = bpy.data.images.load(disk_made.filepath_raw)
    bpy.data.images.remove(disk_made)
    disk_mat = bpy.data.materials.new("MB_disk")
    btk.MatUtils.get_node_tree(disk_mat, create=True)
    disk_tex = disk_mat.node_tree.nodes.new("ShaderNodeTexImage")
    disk_tex.image = disk_image
    disk_mat.node_tree.links.new(
        disk_tex.outputs["Color"],
        next(n for n in disk_mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED").inputs["Roughness"],
    )
    bpy.ops.mesh.primitive_cube_add()
    disk_cube = bpy.context.active_object
    disk_cube.data.materials.append(disk_mat)
    disk_entry = looks_of(disk_cube)["MB_disk"]
    disk_sent = [m["file"] for m in disk_entry["maps"]]
    check(
        "manifest: an image on disk in a format Maya cannot open is sent as a PNG beside the payload, its own file kept",
        len(disk_sent) == 1
        and os.path.basename(disk_sent[0]) == "MB_disk_Roughness.png"
        and os.path.normcase(disk_sent[0]).startswith(os.path.normcase(manifest_media) + os.sep)
        and open(disk_sent[0], "rb").read(4) == bytes((0x89, 0x50, 0x4E, 0x47))
        and disk_image.file_format == "WEBP"
        and disk_image.filepath.endswith(".webp")
        and os.path.isfile(os.path.join(disk_dir, "MB_disk_Roughness.webp")),
        f"{disk_entry}",
    )
    shutil.rmtree(manifest_media, ignore_errors=True)
    shutil.rmtree(disk_dir, ignore_errors=True)

    # Maya opens files through the SYSTEM ANSI code page: an image in a project
    # folder it cannot hold (Cyrillic on cp1252) came back from the send as a file
    # node reading "proj ???/..." with outSize 0 (measured, real mayapy). The
    # manifest hands Maya its 8.3 form; names the code page holds are kept.
    if os.name == "nt":
        star_root = os.path.join(HERE, "temp_tests", f"mbtex {os.getpid()}")
        star_dir = os.path.join(star_root, "proj \u2605")
        os.makedirs(star_dir, exist_ok=True)
        if (ptk.AppLauncher._short_name(star_dir) or "").isascii():
            star_tex = os.path.join(star_dir, "crate_BaseColor.png")
            shutil.copyfile(tex_path, star_tex)
            star_mat = bpy.data.materials.new("MB_star")
            btk.MatUtils.get_node_tree(star_mat, create=True)
            star_bsdf = next(
                n for n in star_mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"
            )
            star_node = star_mat.node_tree.nodes.new("ShaderNodeTexImage")
            star_node.image = bpy.data.images.load(star_tex)
            star_mat.node_tree.links.new(
                star_node.outputs["Color"], star_bsdf.inputs["Base Color"]
            )
            bpy.ops.mesh.primitive_cube_add()
            cube_c = bpy.context.active_object
            cube_c.data.materials.append(star_mat)
            (star_entry,) = looks_of(cube_c).values()
            star_paths = [stated["file"] for stated in star_entry["maps"]] + list(
                star_entry.get("files") or ()
            )
            check(
                "manifest: texture paths reach Maya in a form it can open",
                len(star_paths) == 1
                and all(
                    p.isascii() and os.path.samefile(p, star_tex) for p in star_paths
                )
                and all(
                    os.path.basename(p) == "crate_BaseColor.png" for p in star_paths
                ),
                ascii(star_paths),
            )
            bpy.data.objects.remove(cube_c)
        shutil.rmtree(star_root, ignore_errors=True)

    # ---- shots sidecar (the send half of the shot transfer) -------------------
    from blendertk.anim_utils.shots._shots import ShotStore

    ShotStore._prefs_dir_override = tempfile.mkdtemp(prefix="btk_mb_prefs_")
    ShotStore.clear_active()
    bpy.context.scene.pop("shot_store", None)
    for f in (1, 24):
        cube_a.location.x = float(f)
        cube_a.keyframe_insert(data_path="location", index=0, frame=f)
    _shot_store = ShotStore.active()
    _shot = _shot_store.define_shot("Intro", 1, 24, objects=[cube_a.name, "stayed"])
    _shot_store.edit_ledger.record_key(
        f"{cube_a.name}|location|0", 24.0, _shot.shot_id, "end"
    )
    manifest = said_of([cube_a, cube_b])
    _shots = manifest.get("shots") or {}
    check(
        "manifest: the shots section rides along, scoped to the sent objects",
        _shots.get("store", {}).get("shots", [{}])[0].get("objects") == [cube_a.name]
        and _shots.get("ledger", {}).get("keys")
        == {cube_a.name: {"translateX": [[24.0, _shot.shot_id, "end"]]}},
        str(_shots),
    )
    manifest = said_of([cube_a, cube_b], records=False)
    check(
        "manifest: include_scene_data=False leaves the section out",
        "shots" not in manifest,
    )
    # INCLUDE_SHOTS warned until blendertk 0.10.0, where it goes (drift guard).
    _merged = MayaBridge(maya_path="C:/fake/maya.exe").merge_params(
        {"INCLUDE_SHOTS": False}
    )
    check(
        "params: the retired INCLUDE_SHOTS spelling no longer resolves",
        MayaBridge.param_aliases is None
        and _merged.get("INCLUDE_SCENE_DATA") is not False,
        str(_merged.get("INCLUDE_SCENE_DATA")),
    )
    ShotStore.clear_active()
    ShotStore._prefs_dir_override = None
    bpy.context.scene.pop("shot_store", None)

    os.remove(tex_path)

    # ---- launch env: Blender-private OCIO stripped, foreign inherited --------
    blender_root = os.path.dirname(bpy.app.binary_path)
    bundled = os.path.join(blender_root, "dummy", "config.ocio")
    prior = os.environ.pop("OCIO", None)
    try:
        os.environ["OCIO"] = bundled
        env = MayaBridge._launch_env()
        check(
            "launch env: OCIO inside Blender's install is stripped",
            env is not None and "OCIO" not in env,
        )
        os.environ["OCIO"] = os.path.join(tempfile.gettempdir(), "studio.ocio")
        check(
            "launch env: foreign OCIO -> inherit unchanged (None)",
            MayaBridge._launch_env() is None,
        )
        del os.environ["OCIO"]
        check(
            "launch env: no OCIO -> inherit unchanged (None)",
            MayaBridge._launch_env() is None,
        )
    finally:
        os.environ.pop("OCIO", None)
        if prior is not None:
            os.environ["OCIO"] = prior

    # ------------------------------------------------- the entry's maps (one walk)
    # The Maya side classifies FILENAMES, which cannot place a texture named
    # after a product. Maya's own shaders declare their inputs; a Blender
    # material is read back from each Principled socket to the image that
    # drives it. An entry states each map by its channel and how it is read (a
    # packed map's component, an inversion); a channel several images are
    # mixed into states nothing, and those images cross in ``files``.
    import bpy as _bpy

    _slot_dir = tempfile.mkdtemp(prefix="btk_slots_")

    def _img(nt, name):
        # A real file: _resolved_image_file skips generated/packed images.
        path = os.path.join(_slot_dir, name + ".png")
        with open(path, "wb") as fh:
            fh.write(ptk.ImgUtils.encode_png(bytes(3), 1, 1, channels=3))
        node = nt.nodes.new("ShaderNodeTexImage")
        node.image = _bpy.data.images.load(path, check_existing=True)
        return node

    def _mat(name):
        m = _bpy.data.materials.new(name)
        btk.MatUtils.get_node_tree(m, create=True)
        nt = m.node_tree
        return m, nt, next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")

    def _maps(m):
        """``{channel: how it is read}`` of *m*'s manifest entry."""
        return {
            stated["channel"]: {k: v for k, v in stated.items() if k not in ("channel", "file")}
            for stated in SceneSaid.material(m)["maps"]
        }

    # 1. straight into Base Color -> baseColor
    m, nt, bsdf = _mat("slotDirect")
    nt.links.new(_img(nt, "prod_number").outputs["Color"], bsdf.inputs["Base Color"])
    slots = _maps(m)
    check(
        "entry: direct link states baseColor, read whole",
        slots == {"baseColor": {}},
        str(slots),
    )

    # 2. through a Normal Map node -> normal (NOT bump)
    m, nt, bsdf = _mat("slotNormal")
    nmap = nt.nodes.new("ShaderNodeNormalMap")
    nt.links.new(_img(nt, "nrm").outputs["Color"], nmap.inputs["Color"])
    nt.links.new(nmap.outputs["Normal"], bsdf.inputs["Normal"])
    slots = _maps(m)
    check(
        "entry: Normal Map chain states normal",
        slots == {"normal": {}},
        str(slots),
    )

    # 3. through a Bump node -> bump, distinguishable from a normal map
    m, nt, bsdf = _mat("slotBump")
    bump = nt.nodes.new("ShaderNodeBump")
    nt.links.new(_img(nt, "hgt").outputs["Color"], bump.inputs["Height"])
    nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    slots = _maps(m)
    check(
        "entry: Bump chain states bump, not normal",
        slots == {"bump": {}},
        str(slots),
    )

    # 3b. OpenPBR lobe sockets resolve to the shared lobe channels, and the
    #     specular LEVEL is specularWeight -- it was filed under `specular`,
    #     which the Maya side reads as the specular COLOR (tint).
    for socket, expected in (
        ("Coat Roughness", "coatRoughness"),
        ("Sheen Tint", "sheenColor"),
        ("Transmission Weight", "transmission"),
        ("Specular IOR Level", "specularWeight"),
        ("Specular Tint", "specular"),
    ):
        m, nt, bsdf = _mat("slotLobe_" + socket.replace(" ", ""))
        nt.links.new(_img(nt, "lobe_" + expected).outputs["Color"], bsdf.inputs[socket])
        slots = _maps(m)
        check(
            f"entry: {socket} states {expected}",
            list(slots) == [expected],
            str(slots),
        )

    # 3c. the maps are the material's reading (one walk, shared with the
    #     delivery), whose shader inputs are the manifest's socket table: pin
    #     that to the Game Shader's Principled lobe table, so a lobe it wires
    #     is a channel the hand-off states.
    from blendertk.mat_utils._mat_utils import _PRINCIPLED_LOBES
    from blendertk.mat_utils.mat_manifest import MatManifest

    shader_inputs = MatManifest.NODE_TABLE["ShaderNodeBsdfPrincipled"]["inputs"]
    drift = {
        socket: channel
        for channel, socket in _PRINCIPLED_LOBES.items()
        if shader_inputs.get(socket) != channel
    }
    check(
        "entry: the reader's shader inputs mirror the Principled lobe table",
        not drift,
        str(drift),
    )

    # 4. a packed map: each channel states the component it reads.
    m, nt, bsdf = _mat("slotPacked")
    packed = _img(nt, "orm")
    sep = nt.nodes.new("ShaderNodeSeparateColor")
    nt.links.new(packed.outputs["Color"], sep.inputs["Color"])
    nt.links.new(sep.outputs[0], bsdf.inputs["Metallic"])
    nt.links.new(sep.outputs[1], bsdf.inputs["Roughness"])
    slots = _maps(m)
    check(
        "entry: a packed map states each channel by the component it reads",
        slots == {"metallic": {"output": "r"}, "roughness": {"output": "g"}},
        str(slots),
    )

    # 5. a raw image straight into the Principled Normal input is the normal's
    #    map, as the delivery has always read it: one walk, one answer.
    m, nt, bsdf = _mat("slotRawNormal")
    nt.links.new(_img(nt, "raw").outputs["Color"], bsdf.inputs["Normal"])
    slots = _maps(m)
    check(
        "entry: a raw image into Normal is the normal's map",
        slots == {"normal": {}},
        str(slots),
    )

    # 5b. what the forward trace could not follow: a reroute, a tint, a node group
    m, nt, bsdf = _mat("slotRerouted")
    dot = nt.nodes.new("NodeReroute")
    nt.links.new(_img(nt, "rerouted").outputs["Color"], dot.inputs[0])
    nt.links.new(dot.outputs[0], bsdf.inputs["Base Color"])
    slots = _maps(m)
    check("entry: a map behind a reroute is stated", slots == {"baseColor": {}}, str(slots))

    m, nt, bsdf = _mat("slotGrouped")
    grp = _bpy.data.node_groups.new("slotGroup", "ShaderNodeTree")
    inner = _img(grp, "grouped")
    grp_out = grp.nodes.new("NodeGroupOutput")
    grp.interface.new_socket(name="Color", in_out="OUTPUT", socket_type="NodeSocketColor")
    grp.links.new(inner.outputs["Color"], grp_out.inputs[0])
    holder = nt.nodes.new("ShaderNodeGroup")
    holder.node_tree = grp
    nt.links.new(holder.outputs[0], bsdf.inputs["Roughness"])
    slots = SceneSaid.material(m)["maps"]
    check(
        "entry: an image inside a node group is stated, by its file",
        [stated["channel"] for stated in slots] == ["roughness"]
        and slots[0]["file"] in SceneSaid.material_files(m)[0],
        str(slots),
    )

    # 5c. an inverted map states its inversion
    m, nt, bsdf = _mat("slotInverted")
    inv = nt.nodes.new("ShaderNodeInvert")
    nt.links.new(_img(nt, "gloss").outputs["Color"], inv.inputs["Color"])
    nt.links.new(inv.outputs["Color"], bsdf.inputs["Roughness"])
    slots = _maps(m)
    check(
        "entry: an inverted map states its inversion",
        slots == {"roughness": {"scale": -1.0, "bias": 1.0}},
        str(slots),
    )

    # 6. an unconnected image states no map; its file still crosses, by name
    m, nt, bsdf = _mat("slotOrphan")
    _img(nt, "orphan")
    slots = SceneSaid.material(m)
    check(
        "entry: an unconnected image states no map and is listed in files",
        slots["maps"] == []
        and [os.path.basename(f) for f in slots.get("files") or ()] == ["orphan.png"],
        str(slots),
    )

    # 7. SEVERAL images reaching ONE channel is just as unresolvable as one image
    #    reaching several. An AO multiply feeds the AO map and the color map into
    #    the same Base Color input; picking by node order would hand Maya the AO
    #    map as the base color.
    m, nt, bsdf = _mat("slotAoMultiply")
    mix = nt.nodes.new("ShaderNodeMix")
    mix.data_type = "RGBA"
    mix.blend_type = "MULTIPLY"
    nt.links.new(_img(nt, "colr").outputs["Color"], mix.inputs[6])
    nt.links.new(_img(nt, "occl").outputs["Color"], mix.inputs[7])
    nt.links.new(mix.outputs[2], bsdf.inputs["Base Color"])
    slots = SceneSaid.material(m)
    check(
        "entry: two images into one channel state NOTHING, and both cross in files",
        slots["maps"] == []
        and sorted(os.path.basename(f) for f in slots.get("files") or ())
        == ["colr.png", "occl.png"]
        and any(line.startswith("baseColor") for line in slots.get("unread") or ()),
        str(slots),
    )

    # 7b. The canonical cutout material: ONE image whose Color feeds Base Color
    #     and whose Alpha feeds Alpha. Read node-wide that is two channels --
    #     indistinguishable from a packed map -- so both were dropped and the
    #     material arrived with neither its color nor its cutout. The two
    #     outputs are different DATA, so each is stated by the output it reads.
    m, nt, bsdf = _mat("slotCutout")
    cutout = _img(nt, "cutout_leaf")
    nt.links.new(cutout.outputs["Color"], bsdf.inputs["Base Color"])
    nt.links.new(cutout.outputs["Alpha"], bsdf.inputs["Alpha"])
    slots = SceneSaid.material(m)
    check(
        "entry: Color+Alpha off ONE image states BOTH channels, the file once",
        [(s["channel"], s.get("output")) for s in slots["maps"]]
        == [("baseColor", None), ("opacity", "a")]
        and len({s["file"] for s in slots["maps"]}) == 1
        and "files" not in slots,
        str(slots),
    )

    # 7c. A packed map through a Separate Color: each channel states its
    #     component, whichever outputs are used.
    m, nt, bsdf = _mat("slotPackedSocket")
    sep = nt.nodes.new("ShaderNodeSeparateColor")
    nt.links.new(_img(nt, "orm").outputs["Color"], sep.inputs["Color"])
    nt.links.new(sep.outputs[1], bsdf.inputs["Roughness"])
    nt.links.new(sep.outputs[2], bsdf.inputs["Metallic"])
    slots = _maps(m)
    check(
        "entry: a packed map's green and blue are stated as read",
        slots == {"roughness": {"output": "g"}, "metallic": {"output": "b"}},
        str(slots),
    )

    # 8. every derived channel must be resolvable by the SHARED registry
    import pythontk as ptk

    m, nt, bsdf = _mat("slotVocab")
    nt.links.new(_img(nt, "c").outputs["Color"], bsdf.inputs["Base Color"])
    nt.links.new(_img(nt, "r").outputs["Color"], bsdf.inputs["Roughness"])
    nt.links.new(_img(nt, "a").outputs["Color"], bsdf.inputs["Alpha"])
    derived = _maps(m)
    check(
        "entry: stated channels are all in the shared vocabulary",
        derived
        and all(
            ptk.MapRegistry.resolve_type_from_channel(c) is not None for c in derived
        ),
        str({c: ptk.MapRegistry.resolve_type_from_channel(c) for c in derived}),
    )

    shutil.rmtree(_slot_dir, ignore_errors=True)  # artifacts are teardown's job

    # ---- empties manifest: a locator rig goes to Maya as mayatk's GRP > LOC ---------------
    # The locator parents its object, so the children heuristic alone sends it as a Maya
    # GROUP; the rig's node-type stamps say what each Empty stands for, and Maya's
    # ``_manifest_empty_rules`` lets a stamp win outright.
    from blendertk.rig_utils._rig_utils import RigUtils

    # A ring-drawn group is a CIRCLE Empty with children -- unstamped, the display rule
    # would send it as a deliberate locator.
    for _look in ("none", "ring"):
        _prop = bpy.data.objects.new("Prop", bpy.data.meshes.new("Prop"))
        bpy.context.scene.collection.objects.link(_prop)
        _rig_loc = RigUtils.create_locator_at_object(
            _prop,
            grp_suffix="_GRP",
            loc_suffix="_LOC",
            obj_suffix="_GEO",
            group_display=_look,
        )[0]
        _rig_grp = _rig_loc.parent
        _sent = {
            e["name"]: e.get("maya_node_type")
            for e in SceneSaid([_rig_grp, _rig_loc, _prop]).empties()
        }
        check(
            f"empties manifest: a locator rig's group and locator go to Maya typed "
            f"(group_display={_look!r})",
            _sent == {_rig_grp.name: "group", _rig_loc.name: "locator"},
            f"{_sent}",
        )
        for _o in (_prop, _rig_loc, _rig_grp):
            bpy.data.objects.remove(_o, do_unlink=True)

    # ---- the shots' motion: split into takes for an engine, whole for Maya ---------------
    # A bridge whose far side plays takes ships one per shot; a ``.ma`` has one clock, and
    # the shots cross as data.
    import pythontk as ptk
    from blendertk.node_utils.data_nodes import DataNodes

    reset()
    ShotStore.clear_active()
    ptk.SceneRecords.SHOT_STORE.clear(DataNodes)
    _scene = bpy.context.scene
    _range = (_scene.frame_start, _scene.frame_end)
    _scene.frame_start, _scene.frame_end = 1, 100
    bpy.ops.mesh.primitive_cube_add()
    _whole = bpy.context.active_object
    _whole.name = "WholeTakeCube"
    for _frame, _x in ((1, 0.0), (40, 4.0), (100, 10.0)):
        _whole.location.x = _x
        _whole.keyframe_insert("location", frame=_frame)
    for _shot in (("Shot_A", 10, 30), ("Shot_B", 50, 70)):
        ShotStore.active().define_shot(*_shot)
    _tmp = ptk.TempArtifacts("btk_maya_bridge_whole_take", policy="scoped")
    try:
        _out = _tmp.path(extension=".fbx")
        FbxHandoff(maya_path="C:/fake/maya.exe")._export_fbx(
            [_whole], _out, {"INCLUDE_ANIMATION": True}
        )
        _fbx = ptk.FbxFile.load(_out, raw_payloads=False, span_arrays=("KeyTime",))
        _takes = _fbx.take_names()
        _spans = {
            name: tuple(round(t * _scene.render.fps, 3) for t in span)
            for name, span in _fbx.take_spans().items()
        }
        check(
            "hand-off: an FBX ships a take per shot",
            {"Shot_A": (10.0, 30.0), "Shot_B": (50.0, 70.0)}.items() <= _spans.items(),
            f"takes={_takes} spans={_spans}",
        )
        _wr_whole = os.path.join(_tmp.dir_path(), "whole.ma")
        MayaBridge(maya_path="C:/fake/maya.exe").write_transfer(_wr_whole, [_whole])
        _read = ptk.MaReading(_wr_whole)
        _curves = [c for c in _read.text.nodes.values() if c.type == "animCurveTL"]
        _xs = [x for c in _curves for x in _read.values.curve(c).xs]
        check(
            "hand-off: Maya gets the whole animation as it is keyed",
            len(_curves) == 3 and [round(v * _scene.render.fps) for v in (min(_xs), max(_xs))] == [1, 100],
            f"{len(_curves)} {sorted(_xs)}",
        )
        check(
            "hand-off: no take stays armed after the write",
            btk.FbxUtils._pending_takes is None,
        )
        # The twin of mayatk's TestStaticHandoffShipsNoAnimation: a send with
        # INCLUDE_ANIMATION off carries no animation -- no take, no curve.
        _static = _tmp.path(extension=".fbx")
        FbxHandoff(maya_path="C:/fake/maya.exe")._export_fbx(
            [_whole], _static, {"INCLUDE_ANIMATION": False}
        )
        _sfbx = ptk.FbxFile.load(_static, raw_payloads=False)
        _anim_objects = {
            kind: _sfbx.object_names(kind)
            for kind in (
                "AnimationStack",
                "AnimationLayer",
                "AnimationCurveNode",
                "AnimationCurve",
            )
        }
        check(
            "hand-off: a static send of a keyed object ships no take and no curve",
            _sfbx.take_names() == [] and not any(_anim_objects.values()),
            f"takes={_sfbx.take_names()} objects={_anim_objects}",
        )
    finally:
        _tmp.cleanup()
        ShotStore.clear_active()
        for _spec in (ptk.SceneRecords.SHOTS, ptk.SceneRecords.SHOT_STORE):
            _spec.clear(DataNodes)
        _scene.frame_start, _scene.frame_end = _range

    # ---- the one writer: a send, a saved scene, a transfer file and a pull ------
    # The scene is a person's, open in front of them: whatever a write needs changed
    # (names Maya cannot hold, what is hidden) is put back.
    import logging as _wr_logging

    _wr_tmp = ptk.TempArtifacts("btk_one_writer", policy="scoped")
    _wr_home = _wr_tmp.dir_path()
    _wr_bridge = MayaBridge(maya_path="C:/fake/maya.exe")
    _M = ptk.HandoffManifest

    class _Said(_wr_logging.Handler):
        """What the bridge logs, kept."""

        def __init__(self):
            super().__init__()
            self.lines = []

        def emit(self, record):
            self.lines.append((record.levelname, record.getMessage()))

    def _wr_scene():
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.context.scene.frame_start, bpy.context.scene.frame_end = 1, 10
        bpy.context.scene.frame_set(4)
        return bpy.context.scene.collection

    def _wr_obj(name, data=None, parent=None, where=None):
        obj = bpy.data.objects.new(name, data)
        (where or bpy.context.scene.collection).objects.link(obj)
        obj.parent = parent
        return obj

    def _wr_mesh(name):
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
        return mesh

    def _wr_key(obj, path, *values, index=-1):
        for frame, value in zip((1, 10), values):
            setattr(obj, path, value)
            obj.keyframe_insert(path, frame=frame, index=index)

    def _wr_world(names=None):
        """Each object's place at every frame sampled, and all a write could have left."""
        scene, here, out = bpy.context.scene, bpy.context.scene.frame_current, {}
        for frame in (1, 5, 10):
            scene.frame_set(frame)
            for obj in scene.objects:
                if not obj.visible_get():  # not evaluated: its matrix is of the last frame it was
                    continue
                out[frame, obj.name] = [round(v, 5) for row in obj.matrix_world for v in row]
        scene.frame_set(here)
        for obj in scene.objects:
            out[obj.name] = (
                obj.parent.name if obj.parent else None,
                obj.hide_viewport, obj.hide_render, obj.hide_get(), obj.select_get(),
                sorted(obj.keys()), [c.type for c in obj.constraints],
                [s.material.name for s in obj.material_slots if s.material],
                [(fc.data_path, fc.mute, len(fc.keyframe_points)) for fc in btk.AnimUtils.get_fcurves([obj])],
            )
        out["scene"] = (here, sorted(bpy.data.objects.keys()), sorted(bpy.data.materials.keys()))
        return out

    class _WrFile:
        """The ``.ma`` a write made, read back."""

        def __init__(self, path):
            self.reading = ptk.MaReading(path)
            self.nodes = {node.node.name: uid for uid, node in self.reading.nodes.nodes.items()}  # as the file holds them
            self.told = _M.read(path)  # what a note says beside its nodes
            self.left = self.reading.manifest()  # what the file itself says of its scene

        def at(self, name):
            return [row[3] for row in self.reading.nodes.world(self.nodes[name])[:3]]

        def parent(self, name):
            uid = self.reading.nodes.nodes[self.nodes[name]].parent
            return next((other for other, at in self.nodes.items() if at == uid), None)

        def shape(self, name):
            """The mesh shapes *name* draws, by node: an instance is one node under two."""
            return [kid for kid in self._node(name).children if self.reading.text.nodes[kid].type == "mesh"]

        def _node(self, name):
            return self.reading.text.find(name)[0]

    try:
        # -- names Maya cannot hold -----------------------------------------------
        _home = _wr_scene()
        _shared = _wr_mesh("crate")
        _mat = bpy.data.materials.new("Paint.001")
        _shared.materials.append(_mat)
        _twin_mat = bpy.data.materials.new("crate.001")  # an object's name too
        _taken = _wr_obj("crate_001", _wr_mesh("other"))
        _taken.data.materials.append(_twin_mat)
        _first, _second = _wr_obj("crate", _shared), _wr_obj("crate.001", _shared)
        _wr_key(_second, "location", (0, 0, 0), (3, 0, 0))
        _second.select_set(True)
        ShotStore.clear_active()
        ShotStore.active().define_shot("Intro", 1, 10, objects=["crate.001", "gone.001"])
        _before = _wr_world()
        _out = os.path.join(_wr_home, "names.ma")
        check("write_transfer: writes the whole scene to the path asked for", _wr_bridge.write_transfer(_out) == _out)
        _file = _WrFile(_out)
        check(
            "writer: a name Maya cannot hold is spelled so it can, a taken one by a number",
            set(_file.nodes) == {"crate", "crate_001", "crate_001_1"},
            sorted(_file.nodes),
        )
        check(
            "writer: two objects of one mesh are two instances of its shape",
            _file.shape("crate") == _file.shape("crate_001_1") != _file.shape("crate_001"),
            [_file.shape(n) for n in sorted(_file.nodes)],
        )
        with SceneSaid.maya_names(list(bpy.context.scene.objects)) as _names:
            check(
                "writer: what each was called is known while it is renamed, for the records that name it",
                _names == {"crate": "crate", "crate_001": "crate_001", "crate.001": "crate_001_1"},
                _names,
            )
        _members = [shot["objects"] for shot in ((_file.left.get(_M.SHOTS) or {}).get("store") or {}).get("shots") or ()]
        check(
            "writer: a shot names its objects as the file does",
            _members == [["crate_001_1"]],
            _file.left.get(_M.SHOTS),
        )
        ShotStore.clear_active()
        _shader = lambda name: ptk.MaText.given(_file.reading.text.find(name)[0])  # noqa: E731 - what it was called
        _worn = {_shader(e["name"]): e["objects"] for e in _file.reading.materials().get(_M.MATERIALS) or ()}
        check(
            "writer: an object and a material of one name keep their own spellings; a material reads back as named",
            sorted(map(sorted, _worn.values())) == [["crate", "crate_001_1"], ["crate_001"]]
            and set(_worn) == {"Paint.001", "crate.001"},
            _worn,
        )
        _after = _wr_world()
        check(
            "writer: the scene is as it was, names and selection too",
            _after == _before,
            {k: (_before.get(k), _after.get(k)) for k in {*_before, *_after} if _before.get(k) != _after.get(k)},
        )
        _lib = os.path.join(_wr_home, "lib.blend")
        bpy.data.libraries.write(_lib, {_second})
        _home = _wr_scene()
        with bpy.data.libraries.load(_lib, link=True) as (_src, _dst):
            _dst.objects = ["crate.001"]
        _home.objects.link(_dst.objects[0])
        with SceneSaid.maya_names(list(bpy.context.scene.objects)) as _names:
            check(
                "writer: a linked library's name is not this file's to change, and what tells it apart is its library",
                _names == {"crate.001": "crate_001__lib_blend_"} and _dst.objects[0].name == "crate.001",
                _names,
            )

        # -- two of one name --------------------------------------------------------
        # Blender numbers the second of two Maya keeps under two parents: the file holds
        # the bare name again, and what goes with it names each by its path there.
        _home = _wr_scene()
        _one = _wr_obj("twin", _wr_mesh("one"), _wr_obj("first"))
        _two = _wr_obj("twin.001", _wr_mesh("two"), _wr_obj("second"))
        _two.data.materials.append(bpy.data.materials.new("Paint"))
        _lamp = _wr_obj("lamp", bpy.data.lights.new("lamp", "POINT"), _two)
        ShotStore.clear_active()
        ShotStore.active().define_shot("Intro", 1, 10, objects=["twin.001", "twin"])
        _before = _wr_world()
        _out = os.path.join(_wr_home, "twins.ma")
        _wr_bridge.write_transfer(_out)
        _file = _WrFile(_out)
        _paths = sorted(_file.reading.scene.path(n) for n in _file.reading.scene.every("transform"))
        check(
            "writer: a name Blender numbered is the bare name under its own parent",
            [p for p in _paths if "twin" in p and not p.endswith("lamp")] == ["|first|twin", "|second|twin"],
            _paths,
        )
        _members = [shot["objects"] for shot in ((_file.left.get(_M.SHOTS) or {}).get("store") or {}).get("shots") or ()]
        check(
            "writer: a shot names each of two that share a name by its path in the file",
            [sorted(names) for names in _members] == [["first|twin", "second|twin"]],
            _file.left.get(_M.SHOTS),
        )
        _lit = [entry["path"] for entry in _file.reading.lights()]
        check("writer: a light is the file's alone, on its own node", _lit == [["second", "twin", "lamp"]], _lit)
        check("writer: no note beside the nodes says what they do", not [name for name in _file.told if name != _M.VERSION_KEY], dict(_file.told))
        _worn = [e["objects"] for e in _file.left.get(_M.MATERIALS) or ()]
        check("writer: a material's wearer by its path in the file", _worn == [["second|twin"]], _worn)
        check("writer: no problem with what it says", not ptk.TransferSections.problems(_file.left), ptk.TransferSections.problems(_file.left))
        ShotStore.clear_active()
        _after = _wr_world()
        check("writer: the scene is as it was, both of them named as before", _after == _before and {"twin", "twin.001"} <= set(bpy.data.objects.keys()))

        # Bug/Fixed 2026-12-19: the second of two meshes whose data Blender named as its object
        # (as a landing names it) wore its data's name as its shape, ``hose``: the write renamed
        # the object for Maya (``hose_001``) and left its data as it was.
        _home = _wr_scene()
        for _at, _group in enumerate(("bay_a", "bay_b")):
            _hoses = _wr_obj("hoses", None, _wr_obj(_group))
            _mesh = _wr_mesh("hose")
            _wr_obj("hose", _mesh, _hoses)
        _out = os.path.join(_wr_home, "hoses.ma")
        _wr_bridge.write_transfer(_out)
        _read = ptk.MaReading(_out)
        _shapes = sorted(_read.scene.path(n) for n in _read.text.nodes.values() if n.type == "mesh")
        check("writer: twin meshes each wear their own Maya shape name", _shapes == ["|bay_a|hoses|hose|hoseShape", "|bay_b|hoses|hose|hoseShape"], _shapes)
        check("writer: and their data is named as before", sorted(o.data.name for o in bpy.data.objects if o.type == "MESH") == ["hose", "hose.001"])

        # Two armatures, each with a bone of one name keyed by hand: each joint keeps its own
        # keys. The keys name a bone by its path in the file, as the records name a node.
        _home = _wr_scene()
        for _arm_name, _keyed in (("rig_a", ((1, 0.0), (10, 0.8))), ("rig_b", ((1, 0.0), (4, 0.9), (10, 0.2)))):
            _arm = _wr_obj(_arm_name, bpy.data.armatures.new(_arm_name))
            bpy.context.view_layer.objects.active = _arm
            bpy.ops.object.mode_set(mode="EDIT")
            _bone = _arm.data.edit_bones.new("spine")
            _bone.head, _bone.tail = (0, 0, 0), (0, 0, 1)
            bpy.ops.object.mode_set(mode="OBJECT")
            _pose = _arm.pose.bones["spine"]
            _pose.rotation_mode = "XYZ"
            for _frame, _turn in _keyed:
                _pose.rotation_euler.z = _turn
                _pose.keyframe_insert("rotation_euler", index=2, frame=_frame)
        _out = os.path.join(_wr_home, "spines.ma")
        _wr_bridge.write_transfer(_out)
        _text = ptk.MaText.load(_out)
        _clock = ptk.MaEval(_text)
        _times = {}
        for _path in ("rig_a|spine", "rig_b|spine"):
            _joint = _text.find(_path)[0]
            _curves = [_text.nodes[uid] for plug, (uid, _o) in _joint.sources.items() if plug.startswith("rotate")]
            _times[_path] = sorted({round(x * _clock.fps, 3) for c in _curves for x in _clock.curve(c).xs})
        check(
            "writer: two bones of one name in two armatures each keep their own keys",
            _times == {"rig_a|spine": [1, 10], "rig_b|spine": [1, 4, 10]},
            _times,
        )

        # -- what the screen hides --------------------------------------------------
        _home = _wr_scene()
        _cart = _wr_obj("cart", _wr_mesh("cart"))
        _wr_key(_cart, "location", (0, 0, 0), (6, 0, 0))
        _parts = {n: bpy.data.collections.new(n) for n in ("eye_off", "monitor_off", "excluded")}
        for _part in _parts.values():
            _home.children.link(_part)
        _wr_obj("shown", _wr_mesh("shown"), _cart)
        _wr_obj("toggled", _wr_mesh("toggled"), _cart).hide_viewport = True
        _wr_obj("eyed", _wr_mesh("eyed"), _cart).hide_set(True)
        for _name, _part in _parts.items():
            _wr_obj("in_" + _name, _wr_mesh(_name), _cart, _part)
        # Blender hides an object alone: one shown while the object it hangs under is hidden
        # makes that one's keys its shape's, and one that hides with it says nothing.
        _blink = _wr_obj("blink", _wr_mesh("blink"), _cart)
        _wr_key(_blink, "hide_viewport", False, True)
        _under = _wr_obj("under", _wr_mesh("under"), _wr_obj("gap", None, _blink))
        _wr_key(_under, "hide_viewport", False, True)
        _own = _wr_obj("own", _wr_mesh("own"), _blink)
        _wr_key(_own, "hide_viewport", True, False)
        _whole = _wr_obj("whole", _wr_mesh("whole"), _cart)
        _wr_key(_whole, "hide_viewport", False, True)
        _wr_key(_wr_obj("copied", _wr_mesh("copied"), _whole), "hide_viewport", False, True)  # its ancestor's, as an older release keyed it
        # A switch hides a node, and what hangs under it reads the node above (as a rig
        # from Maya is built here): hidden with it, and saying nothing of its own.
        _switched = _wr_obj("switched", _wr_mesh("switched"), _cart)
        _held = _wr_obj("held", _wr_mesh("held"), _switched)
        _cart["off"] = 1.0
        for _flag in ("hide_viewport", "hide_render"):
            for _obj, _reads, _path, _says in ((_switched, _cart, '["off"]', "a > 0.5"), (_held, _switched, "hide_viewport", "a")):
                _driven = _obj.driver_add(_flag)
                _driven.driver.type = "SCRIPTED"
                _var = _driven.driver.variables.new()
                _var.name, _var.type = "a", "SINGLE_PROP"
                _var.targets[0].id, _var.targets[0].data_path = _reads, _path
                _driven.driver.expression = _says
        _parts["monitor_off"].hide_viewport = True
        _layers = bpy.context.view_layer.layer_collection.children
        _layers["eye_off"].hide_viewport = True
        _layers["excluded"].exclude = True
        bpy.context.view_layer.update()
        _before = _wr_world()
        _out = os.path.join(_wr_home, "hidden.ma")
        _wr_bridge.write_transfer(_out)
        _file = _WrFile(_out)
        _shown_as, _live = {}, {}
        for _name in [*_file.nodes, "blinkShape"]:
            _node = _file._node(_name)
            _curve = _file.reading.values.source(_node, "visibility")
            if _curve and not _curve[0].type.startswith("animCurve"):
                _live[_name] = _curve[0].type
                _curve = None
            if _curve:
                _curve = _file.reading.values.curve(_curve[0])
                _shown_as[_name] = [[round(x * 24.0, 3), y] for x, y in zip(_curve.xs, _curve.ys)]
            elif not _file.reading.values.get(_node, "visibility"):
                _shown_as[_name] = 0
        check(
            "writer: show/hide crosses in Maya's sense, an ancestor's said once, and what the screen hides",
            _shown_as
            == {
                "toggled": 0, "eyed": 0, "in_eye_off": 0, "in_monitor_off": 0, "in_excluded": 0,
                "blinkShape": [[1.0, 1.0], [10.0, 0.0]], "under": [[1.0, 1.0], [10.0, 0.0]], "own": [[1.0, 0.0], [10.0, 1.0]],
                "whole": [[1.0, 1.0], [10.0, 0.0]], "switched": 0,
            },
            _shown_as,
        )
        check("writer: a driven switch crosses live, never as keys", list(_live) == ["switched"], _live)
        _apart = {n: [round(abs(a - b), 4) for a, b in zip(_file.at(n), _file.at("cart"))] for n in _file.nodes if n != "cart"}
        check(
            "writer: a hidden object is written where it stands, not at the world's origin",
            set(_shown_as) - {"blinkShape"} < set(_apart) and not any(any(v) for v in _apart.values()),
            {k: v for k, v in _apart.items() if any(v)} or sorted(_apart),
        )
        _after = _wr_world()
        check(
            "writer: and is hidden again after, by what hid it",
            _after == _before
            and _parts["monitor_off"].hide_viewport
            and _layers["eye_off"].hide_viewport
            and _layers["excluded"].exclude,
            {k: (_before.get(k), _after.get(k)) for k in {*_before, *_after} if _before.get(k) != _after.get(k)},
        )

        # -- an object of a kind Maya has none of --------------------------------------
        _home = _wr_scene()
        _root = _wr_obj("root")
        _hair_data = bpy.data.hair_curves.new("ctrl")
        _hair_data.add_curves([2])
        _hair = _wr_obj("ctrl", _hair_data, _root)
        _hair["note"] = "authored"
        _wr_key(_hair, "location", (0, 0, 0), (0, 3, 0))
        _child = _wr_obj("child", _wr_mesh("child"), _hair)
        _child.location = (1, 0, 0)
        _follow = _wr_obj("follower", _wr_mesh("follower"))
        _follow.constraints.new("COPY_LOCATION").target = _hair
        _before = _wr_world()
        _out = os.path.join(_wr_home, "stand_in.ma")
        _wr_bridge.write_transfer(_out)
        _file = _WrFile(_out)
        check(
            "writer: a hair-type Curves object crosses under its name, its children under it",
            {n: _file.parent(n) for n in _file.nodes} == {"root": None, "ctrl": "root", "child": "ctrl", "follower": None}
            and "note" in _file._node("ctrl").added,
            {n: _file.parent(n) for n in _file.nodes},
        )
        check("writer: with its motion", "ty" in str(sorted(_file._node("ctrl").sources)) or "translate" in str(sorted(_file._node("ctrl").sources)), sorted(_file._node("ctrl").sources))
        _after = _wr_world()
        check("writer: and the object is back in its place", _after == _before and _hair.name == "ctrl",
              {k: (_before.get(k), _after.get(k)) for k in {*_before, *_after} if _before.get(k) != _after.get(k)})

        # -- what hides an object, by the switch that hides it ----------------------------
        # 2026-12-21: the bridge revealed what it wrote, so each switch was off when it was read:
        # what the eye, the monitor or the camera hid came back shown.
        _home = _wr_scene()
        _hidden = {name: _wr_obj(name, _wr_mesh(name)) for name in ("by_eye", "by_monitor", "by_render", "seen")}
        for _obj in _hidden.values():
            _wr_key(_obj, "location", (0, 0, 0), (9, 0, 0))
        _hidden["by_eye"].hide_set(True)
        _hidden["by_monitor"].hide_viewport = _hidden["by_render"].hide_render = True
        _out = os.path.join(_wr_home, "hidden.ma")
        _before = _wr_world()
        bpy.context.scene.frame_set(4)
        _wr_bridge.write_transfer(_out)
        _file = _WrFile(_out)
        _given = {n: [s for s in ptk.MaNodes.SWITCHES if s in _file._node(n).added] for n in _hidden}
        check(
            "writer: an object hidden by one switch says which",
            _given == {"by_eye": ["hideInViewport"], "by_monitor": ["disableInViewports"], "by_render": ["disableInRenders"], "seen": []},
            _given,
        )
        _played = ptk.MaEval(_file.reading.text)  # at the frame the file opens at, the one it was written at
        _at = {n: round(_played.world(_file._node(n))[12], 3) for n in _hidden}
        check("writer: and is where it is at the frame it is written at", len(set(_at.values())) == 1 and _at["seen"] != 0.0, _at)
        check("writer: and is hidden as it was", _wr_world() == _before)

        # -- a still, linked duplicates, a legacy lightmap marker --------------------------
        _home = _wr_scene()
        _box = _wr_mesh("box")
        for _name in ("a", "b", "shaped", "off"):
            _wr_obj(_name, _box)
        bpy.data.objects["shaped"].modifiers.new("Array", "ARRAY")
        _idle = bpy.data.objects["off"].modifiers.new("Array", "ARRAY")
        _idle.show_viewport = _idle.show_render = False
        _out = os.path.join(_wr_home, "still.ma")
        _wr_bridge.write_transfer(_out)
        _file = _WrFile(_out)
        check(
            "writer: a duplicate an active modifier shapes is no instance; an idle one's is",
            _file.shape("a") == _file.shape("b") == _file.shape("off1") != _file.shape("shaped"),  # "off" is a word of Maya's own
            [_file.shape(n) for n in sorted(_file.nodes)],
        )
        check(
            "writer: a scene nothing reads time in crosses as a still",
            not [n.name for n in _file.reading.text.nodes.values() if n.type.startswith("animCurve")],
        )
        # -- a file converted by the same write, and the rig ------------------------------
        _home = _wr_scene()
        _lead, _led = _wr_obj("lead"), _wr_obj("led", _wr_mesh("led"))
        _wr_key(_lead, "location", (0, 0, 0), (0, 0, 5))
        check("has_rig_logic: keys alone are none", not _wr_bridge.has_rig_logic([_lead, _led]))
        _led.constraints.new("COPY_LOCATION").target = _lead
        check("has_rig_logic: a constraint is", _wr_bridge.has_rig_logic([_led]))
        _kept = os.path.join(_wr_home, "kept.ma")
        _wr_bridge.write_transfer(_kept, params={"RIG_MODE": "rig"})
        _room = os.path.join(_wr_home, "room.blend")
        bpy.ops.wm.save_as_mainfile(filepath=_room, copy=True)
        _wr_scene()
        _pulled = os.path.join(_wr_home, "pulled.ma")
        check(
            "convert_scene: opens the file and writes its transfer file",
            _wr_bridge.convert_scene(_room, _pulled, params={"RIG_MODE": "rig"}) == _pulled
            and bpy.data.filepath and os.path.samefile(bpy.data.filepath, _room),
            bpy.data.filepath,
        )

        def _lines(path):
            """The file but its header and the ids of its nodes."""
            with open(path, encoding="utf-8") as fh:
                return [l for l in fh if not l.startswith(("//", "fileInfo")) and "rename -uid" not in l]

        check("convert_scene: which is what the open scene's own write makes", _lines(_kept) == _lines(_pulled))
        _told = ptk.RemotePaths([(_wr_home, "/sent")])
        _opened = []
        from unittest.mock import patch as _patch

        with _patch.object(ptk.RemotePaths, "of_run", return_value=_told), _patch.object(btk.EnvUtils, "open_sent_files", _opened.append):
            _wr_bridge.convert_scene(_room, _pulled, params={"RIG_MODE": "rig"})
        check("convert_scene: on another machine the scene's files are looked for where they were sent", _opened == [_told], _opened)
        _rigs = [[n.type for n in ptk.MaText.load(os.path.join(_wr_home, f"{f}.ma")).nodes.values() if n.type == "pointConstraint"] for f in ("kept", "still")]
        check("write_transfer: a rig is stated only when asked for", _rigs == [["pointConstraint"], []], _rigs)
        _bad = os.path.join(_wr_home, "sideways.ma")
        check(
            "write_transfer: a rig mode of no meaning is refused",
            _wr_bridge.write_transfer(_bad, params={"RIG_MODE": "sideways"}) is None and not os.path.exists(_bad),
        )

        # -- a write that goes wrong --------------------------------------------------------
        _wr_scene()
        _wr_obj("part.001", _wr_mesh("part"))
        _wr_obj("marker")
        _heard = _Said()
        _wr_bridge.logger.addHandler(_heard)

        def _raises(*_args, **_kwargs):
            raise OSError("no space")

        from blendertk.env_utils.ma_file.ma_stating import MaStating as _Stating

        _real = SceneSaid.shown, _Stating.write, ptk.Containment.strict
        try:
            ptk.Containment.strict = False  # as outside a run of tests
            SceneSaid.shown = _raises
            _out = os.path.join(_wr_home, "half.ma")
            check(
                "writer: a section that cannot be read is left out and said, and the rest crosses",
                _wr_bridge.write_transfer(_out) == _out
                and set(_WrFile(_out).nodes) == {"part", "marker"}  # the number Blender gave it is not Maya's
                and any("What the screen hides" in text for level, text in _heard.lines if level == "WARNING"),
                _heard.lines,
            )
            SceneSaid.shown = _real[0]
            _Stating.write = _raises
            _out = os.path.join(_wr_home, "refused.ma")
            check(
                "write_transfer: a file that cannot be finished is refused, and none is left",
                _wr_bridge.write_transfer(_out) is None
                and not [n for n in os.listdir(_wr_home) if n.startswith("refused")]
                and any("no space" in text for level, text in _heard.lines if level == "ERROR"),
                _heard.lines[-3:],
            )
        finally:
            SceneSaid.shown, _Stating.write, ptk.Containment.strict = _real
            _wr_bridge.logger.removeHandler(_heard)
        check("writer: a failed write puts every name back too", "part.001" in bpy.data.objects, sorted(bpy.data.objects.keys()))
    finally:
        _wr_tmp.cleanup()
        bpy.ops.wm.read_factory_settings(use_empty=True)

except Exception as e:
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())

ok = all(line.startswith("OK") for line in lines)
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
