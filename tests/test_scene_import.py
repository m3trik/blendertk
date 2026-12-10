"""blendertk MayaSceneImport feature test (Qt-free; bpy optional).

Run: blender --background --factory-startup --python blendertk/tests/test_scene_import.py
Blender only: the render checks ask ``RigGraphBuilder.capability()``, which reads
``bpy`` -- under a plain interpreter the run stops at the first of them.

Covers the pull-direction engine: template hygiene (underscore-hidden, renders to
valid Python, judged-by-artifact contract), mayapy derivation from the discovered
maya.exe, input validation, and the convert -> import -> cleanup orchestration with
the mayapy run and the FBX import stubbed. The live conversion is exercised by the
gated end-to-end check (requires Maya + a license), not here.
"""

import os
import sys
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


def _template_text(path):
    """A conversion template's text with the texts both templates share placed in it
    (``MayaSceneImport._shared_texts``): the script's source, its per-run values
    aside. A template that shares none reads as it is."""
    with open(path, encoding="utf-8") as fh:
        return ptk.StrUtils.replace_delimited(fh.read(), MayaSceneImport._shared_texts())


def _function_text(text, name):
    """The text of *name*, a top-level function of *text*, a template's."""
    import ast

    node = next(n for n in ast.parse(text).body if getattr(n, "name", None) == name)
    return ast.get_source_segment(text, node)


try:
    import pythontk as ptk
    from blendertk.env_utils.maya_bridge import _maya_bridge as mb
    from blendertk.env_utils.maya_bridge._scene_import import (
        MayaSceneImport,
        _IMPORT_TEMPLATE,
    )

    # ---- template hygiene ----------------------------------------------------
    check("template file exists", _IMPORT_TEMPLATE.is_file(), str(_IMPORT_TEMPLATE))
    check(
        "underscore template hidden from the bridge panel",
        "_import_scene" not in {p.stem for p in mb.MayaBridge.list_templates()},
    )
    txt = _template_text(_IMPORT_TEMPLATE)

    # ---- the template weighs a surface as its shader does -------------------
    # openPBR's emissionLuminance is in nits, which Arnold renders 1000 of as a
    # weight of 1 (mayatk's ShaderAttributeMap.VALUE_SCALES), and its opacity
    # is the scalar geometryOpacity: read as a clamped multiplier and through
    # "opacity", a dim openPBR glowed at full and its fade shipped opaque; read
    # as a gate (on at any luminance), one dimmed to 200 nits still did
    # (fixed 2026-12-09). Run on the template's own functions against a
    # stand-in cmds (the live conversion needs Maya). Added: 2026-10-31
    import ast as _ast

    _tree = _ast.parse(txt)
    _wanted = {
        "_get_first",
        "_emission_weight",
        "_opacity",
        "EMISSION_WEIGHT_ATTRS",
        "EMISSION_WEIGHT_SCALES",
        "OPACITY_ATTRS",
    }
    _nodes = [
        n
        for n in _tree.body
        if (isinstance(n, _ast.FunctionDef) and n.name in _wanted)
        or (
            isinstance(n, _ast.Assign)
            and any(getattr(t, "id", None) in _wanted for t in n.targets)
        )
    ]
    _ns = {}
    exec(compile(_ast.Module(body=_nodes, type_ignores=[]), "_tmpl", "exec"), _ns)

    class _Cmds:
        def __init__(self, node_type, **attrs):
            self.node_type, self.attrs = node_type, attrs

        def nodeType(self, node):
            return self.node_type

        def getAttr(self, plug):
            return self.attrs[plug.split(".", 1)[1]]

    _weight = _ns.get("_emission_weight")
    _opacity = _ns.get("_opacity")
    check(
        "template: openPBR emission is its luminance as a weight (nits x 0.001)",
        _weight is not None
        and abs(_weight(_Cmds("openPBRSurface", emissionLuminance=200.0), "m") - 0.2) < 1e-9
        and abs(_weight(_Cmds("openPBRSurface", emissionLuminance=2000.0), "m") - 2.0) < 1e-9
        and _weight(_Cmds("openPBRSurface", emissionLuminance=0.0), "m") == 0.0,
    )
    check(
        "template: a standardSurface emission weight multiplies as it is",
        _weight is not None
        and _weight(_Cmds("standardSurface", emission=0.25), "m") == 0.25
        and _weight(_Cmds("standardSurface", emission=2.0), "m") == 2.0,
    )
    check(
        "template: openPBR opacity is its geometryOpacity",
        _opacity is not None
        and _opacity(_Cmds("openPBRSurface", geometryOpacity=0.4), "m")
        == (0.4, 0.4, 0.4)
        and _opacity(_Cmds("standardSurface", opacity=[(0.5, 1.0, 1.0)]), "m")
        == (0.5, 1.0, 1.0),
    )

    check(
        "template: standalone.initialize before cmds",
        txt.index("maya.standalone") < txt.index("import maya.cmds"),
    )
    check(
        "template: judged-by-artifact contract (hard exit, no teardown)",
        "ProcessExit.hard_exit(code)" in txt
        and "_exit(0)" in txt
        and "FBXExport -f" in txt,
    )
    check(
        "template: HardEdges explicitly off (dense-mesh hang)",
        "FBXExportHardEdges -v false" in txt,
    )
    # Texture fidelity (live user report): FBX carries only the classic
    # Lambert/Phong material model — modern surface shaders must be translated
    # before export or their textures silently drop.
    check(
        "template: modern shaders translated to FBX-safe phong",
        "fbx_safe_materials" in txt
        and all(
            t in txt for t in ("standardSurface", "aiStandardSurface", "openPBRSurface")
        ),
    )
    # Live user report #2: StingrayPBS (ShaderFX) exports as a Maya|TEX_* property
    # set Blender ignores — needs its own translation branch (different attrs).
    check(
        "template: StingrayPBS translated (color/normal/emissive maps)",
        "StingrayPBS" in txt
        and "TEX_color_map" in txt
        and "use_color_map" in txt
        and "TEX_normal_map" in txt,
    )
    check(
        "template: full-fidelity flag battery (whole-scene semantics)",
        all(
            f in txt
            for f in (
                "FBXExportInstances -v true",
                "FBXExportSkins -v true",
                "FBXExportShapes -v true",
                "FBXExportCameras -v true",
                "FBXExportLights -v false",
                "FBXExportEmbeddedTextures",
            )
        ),
    )
    check(
        "template: per-flag tolerance (a missing FBX command must not abort)",
        "FBX flag skipped" in txt,
    )
    # Production pull (2026-09-15): four area lights in the FBX aborted Blender 5.1's
    # importer outright ('CyclesLightSettings' has no 'cast_shadow') -- nothing
    # imported. Lights travel as manifest data through mayatk's own reader.
    check(
        "template: lights ride the manifest, never the FBX",
        "def scene_lights" in txt
        and "BlenderBridge()._manifest_lights(" in txt
        and '"lights": list(lights)' in txt
        and "lights=lights" in txt,
    )
    check(
        "template: progress markers are flushed ProgressRelay lines",
        '"::progress:: {}/{} {}".format(done, total, text), flush=True' in txt
        and '_progress(1, 6, "Preparing skins")' in txt
        and '_progress(4, 6, "Writing the FBX")' in txt,
    )
    import ast as _ast_tpl

    _whole_scene = [
        c
        for c in _ast_tpl.walk(_ast_tpl.parse(txt))
        if isinstance(c, _ast_tpl.Call)
        and getattr(c.func, "id", None) == "SmartBake"
        and any(
            k.arg == "bake_blend_shapes" and getattr(k.value, "value", None) is True
            for k in c.keywords
        )
    ]
    check(
        "template: every whole-scene-shaped bake skips its inner key optimization (the FBX write re-samples it)",
        # The rig mode adds a SCOPED pass of the same shape (bake_blend_shapes=True);
        # the property must hold for ALL of them, not for exactly one.
        bool(_whole_scene)
        and all(
            any(
                k.arg == "optimize_keys" and getattr(k.value, "value", None) is False
                for k in c.keywords
            )
            for c in _whole_scene
        ),
    )
    check(
        "template: texture manifest written beside the FBX",
        "write_manifest" in txt
        and ".manifest.json" in txt
        and "STINGRAY_TEX_SLOTS" in txt,
    )
    # Production fixes (live report: pink materials + _fbxsafeN duplicates):
    check(
        "template: scene's Maya project opened before converting",
        "_resolve_workspace" in txt
        and "workspace.mel" in txt
        and "openWorkspace" in txt,
    )
    check(
        "template: one phong per source material (SG-sharing memoized)",
        "translated = {}" in txt and "mat in translated" in txt,
    )
    # Live report: the "_fbxsafe" marker became the Blender material's NAME, was
    # saved into the .blend, and rode back to Maya on the next send
    # ("REF_x_fbxsafe1"). The phong takes over the source material's name
    # instead (source renamed aside), so the FBX itself carries true names --
    # no dependence on a successful manifest rebuild to undo a marker.
    check(
        "template: translated phong claims the source material's name",
        'name=f"{_ns_safe(mat)}_fbxsafe"' not in txt
        and 'cmds.rename(mat, "{}_src".format(leaf))' in txt,
    )
    check(
        "template: SG-sharing memo keyed by the post-rename node name",
        "translated[source] = (phong, entry)" in txt,
    )

    # ---- rendering -----------------------------------------------------------
    eng = MayaSceneImport(maya_path="X:/fake/bin/maya.exe")
    script = eng.render_script(
        r"C:\scenes\test scene.ma",
        r"C:\tmp\out.fbx",
        via="fbx",
        embed_textures=False,
        include_animation=True,
    )
    check("render: no placeholders left", "__" + "SRC_PATH" + "__" not in script)
    check(
        "render: forward-slashed paths substituted",
        'r"C:/scenes/test scene.ma"' in script and "C:/tmp/out.fbx" in script,
    )
    check(
        "render: bools are Python literals",
        "EMBED_TEXTURES = False" in script and "INCLUDE_ANIMATION = True" in script,
    )
    try:
        compile(script, "_import_scene_rendered.py", "exec")
        check("render: compiles as valid Python", True)
    except SyntaxError as e:
        check("render: compiles as valid Python", False, repr(e))

    # Maya opens and saves through the ANSI code page: under a folder that page
    # cannot hold (Cyrillic on cp1252) cmds.file said "File not found". The source
    # scene and the payload reach the mayapy template in their 8.3 form.
    if os.name == "nt":
        import re
        import shutil

        ansi_root = os.path.join(HERE, "temp_tests", f"ansi {os.getpid()}")
        ansi_dir = os.path.join(ansi_root, "Zoë ★")
        os.makedirs(ansi_dir, exist_ok=True)
        ansi_src = os.path.join(ansi_dir, "scene.ma")
        with open(ansi_src, "w") as fh:
            fh.write("//Maya ASCII\n")
        if (ptk.AppLauncher._short_name(ansi_dir) or "").isascii():
            for via, token in (("fbx", "OUT_FBX"), ("usd", "OUT_USD")):
                ansi_out = os.path.join(ansi_dir, f"out.{via}")
                s = eng.render_script(ansi_src, ansi_out, via=via)
                got_src = re.search(r'SRC_PATH = r"(.*)"', s).group(1)
                got_out = re.search(token + r' = r"(.*)"', s).group(1)
                # "Zoë ★" is one component, so its 8.3 name makes the path ASCII.
                # (Not an mbcs check: Blender's code page is UTF-8, Maya's is not.)
                ok = got_src.isascii() and got_out.isascii()
                check(
                    f"render ({via}): paths reach mayapy in a form Maya can open",
                    ok
                    and os.path.samefile(got_src, ansi_src)
                    and os.path.samefile(os.path.dirname(got_out), ansi_dir)
                    and os.path.basename(got_out) == f"out.{via}",
                    ascii((got_src, got_out)),
                )
        shutil.rmtree(ansi_root, ignore_errors=True)

    # ---- smart_bake: optional SmartBake pre-pass (template + wiring) ----------
    from blendertk.env_utils.maya_bridge._scene_import import _mayatk_syspath

    check(
        "template: smart-bake placeholder + guarded mayatk import + probe/bake fns",
        "SMART_BAKE = __" + "SMART_BAKE" + "__" in txt
        and "from mayatk.anim_utils.smart_bake._smart_bake import SmartBake" in txt
        and "def _detect_complex_anim" in txt
        and "def _run_smart_bake" in txt,
    )
    check(
        "template: smart-bake degrades to the plain bake without mayatk",
        "mayatk unavailable" in txt and "plain FBX bake" in txt,
    )
    # Whitespace-normalized on purpose: this asserts the template's GATING LOGIC,
    # and a formatter is free to wrap a long condition across lines -- ruff did
    # exactly that (2026-09-17), which made a pure layout change read as a missing
    # gate. The tokens are what matter; where the line breaks fall is not.
    flat = " ".join(txt.split())
    check(
        "template: smart-bake gated by INCLUDE_ANIMATION + cheap probe (or True force)",
        "SMART_BAKE and INCLUDE_ANIMATION" in flat
        and "SMART_BAKE is True or _detect_complex_anim(cmds)" in flat,
    )
    check(
        "template: bake reuses mayatk SmartBake (not a reimplementation)",
        "SmartBake(" in txt
        and "bake_inherited_visibility=True" in txt
        and "restorable=False" in txt,  # throwaway conversion scene
    )
    # BACKLOG 2026-08-02: the pre-pass used to enable bake_inherited_visibility
    # over objects=None (EVERY transform), so a scene carrying RenderOpacity
    # fades (a fade = the GAP between two opposite .visibility keys) came back
    # with keys inserted inside the gap. The whole-scene pass must leave
    # visibility alone; the inherited-vis bake is a SECOND, scoped pass.
    check(
        "template: whole-scene pass never enables the inherited-vis bake",
        "bake_inherited_visibility=False" in txt
        and "def _inherited_visibility_targets" in txt
        and "objects=vis_targets" in txt,
    )
    import ast as _ast

    # The scoped bake is the ONLY consumer of `vis_targets`, but
    # `_collect_baked_visibility` also folds in the AUTHORED curves the bake
    # deliberately refuses to touch -- and those are carried by nothing else,
    # since the FBX route cannot express visibility at all. So the collection
    # must NOT sit inside the `if vis_targets:` / `if vis_only:` branch: gated
    # there, a scene with authored fades but no unkeyed child under a keyed
    # ancestor (the common case) shipped no visibility whatsoever. Checked
    # structurally rather than by string, because the defect IS the nesting.
    _bake_fn = next(
        (
            n
            for n in _ast.parse(txt).body
            if isinstance(n, _ast.FunctionDef) and n.name == "_run_smart_bake"
        ),
        None,
    )
    if _bake_fn is None:
        check(
            "template: visibility collected regardless of what the bake found",
            False,
            "_run_smart_bake missing from the template",
        )
    else:

        def _calls(node):
            return [
                c
                for c in _ast.walk(node)
                if isinstance(c, _ast.Call)
                and isinstance(c.func, _ast.Name)
                and c.func.id == "_collect_baked_visibility"
            ]

        _all = _calls(_bake_fn)
        # A call is GATED when it lives inside some `if`. Walking the whole
        # function and asking 'is it in the body?' does not work -- `ast.walk`
        # descends through the If, so the buggy nesting reads as ungated too.
        # Subtracting the conditional calls is what actually separates them.
        _conditional = {
            id(c)
            for n in _ast.walk(_bake_fn)
            if isinstance(n, _ast.If)
            for c in _calls(n)
        }
        _ungated = [c for c in _all if id(c) not in _conditional]
        check(
            "template: visibility collected regardless of what the bake found",
            bool(_all) and bool(_ungated),
            "calls={} ungated={}".format(len(_all), len(_ungated)),
        )

        # The scoped visibility pre-pass was inserted AHEAD of the whole-scene
        # `SmartBake(...).execute()` inside the SAME `try`, so a raise anywhere
        # in the narrow new pass skipped the bake that carries constraints, IK,
        # SDKs, motion paths and driven blend shapes -- the FBX shipped those
        # unbaked while the log blamed the pre-pass. One guard per pass;
        # structural, because the defect IS the shared `try`.
        def _calls_named(node, name):
            return [
                c
                for c in _ast.walk(node)
                if isinstance(c, _ast.Call)
                and isinstance(c.func, _ast.Name)
                and c.func.id == name
            ]

        _execute_tries = [
            t
            for t in _ast.walk(_bake_fn)
            if isinstance(t, _ast.Try)
            and any(
                isinstance(c.func, _ast.Attribute) and c.func.attr == "execute"
                for c in _ast.walk(t)
                if isinstance(c, _ast.Call)
            )
        ]
        _shared = [
            t
            for t in _execute_tries
            if _calls_named(t, "_inherited_visibility_targets")
        ]
        check(
            "template: the whole-scene bake is guarded apart from the vis pre-pass",
            bool(_execute_tries) and not _shared,
            "execute-tries={} shared={}".format(len(_execute_tries), len(_shared)),
        )

        # The authored-curve snapshot has to be taken BEFORE the scoped pass
        # writes any: `SmartBake` keys `.visibility` directly on its targets, so
        # a scan run afterwards reports the bake's own keys as authored ones
        # (and repeats the whole-scene transform walk the scoping helper just
        # did). So `_run_smart_bake` snapshots it up front and hands it to the
        # collector; the collector must not re-scan.
        _collect_fn = next(
            (
                n
                for n in _ast.parse(txt).body
                if isinstance(n, _ast.FunctionDef)
                and n.name == "_collect_baked_visibility"
            ),
            None,
        )
        _snapshot = _calls_named(_bake_fn, "_authored_visibility_curves")
        _bakes = [
            c
            for c in _ast.walk(_bake_fn)
            if isinstance(c, _ast.Call)
            and isinstance(c.func, _ast.Attribute)
            and c.func.attr in ("bake", "execute")
        ]
        check(
            "template: authored visibility snapshotted BEFORE the bake writes curves",
            len(_snapshot) == 1
            and bool(_bakes)
            and _snapshot[0].lineno < min(c.lineno for c in _bakes)
            and _collect_fn is not None
            and not _calls_named(_collect_fn, "_authored_visibility_curves"),
            "snapshots={} bakes={}".format(len(_snapshot), len(_bakes)),
        )

    # Behavioural: run the template's scoping helper against a stub ``cmds``
    # (no Maya needed) -- only children whose OWN visibility is unkeyed but
    # that sit under an animated-visibility ancestor may be baked.

    _scope_fn = next(
        (
            n
            for n in _ast.parse(txt).body
            if isinstance(n, _ast.FunctionDef)
            and n.name == "_inherited_visibility_targets"
        ),
        None,
    )
    if _scope_fn is None:
        check(
            "scoping helper: unkeyed children under a keyed ancestor only",
            False,
            "_inherited_visibility_targets missing from the template",
        )
    else:
        _scope_ns = {}
        exec(
            compile(
                _ast.Module(body=[_scope_fn], type_ignores=[]), "<template>", "exec"
            ),
            _scope_ns,
        )
        _scope = _scope_ns["_inherited_visibility_targets"]

        class _StubCmds:
            """Minimal ``cmds`` stand-in: a flat transform list + an animated set."""

            def __init__(self, transforms, animated):
                self._transforms, self._animated = transforms, set(animated)

            def ls(self, *args, **kwargs):
                return list(self._transforms)

            def listConnections(self, plug, **kwargs):
                return ["curve1"] if plug.rsplit(".", 1)[0] in self._animated else []

        _targets = _scope(
            _StubCmds(
                [
                    "|keyed_grp",
                    "|keyed_grp|child_geo",
                    "|keyed_grp|own_keyed_geo",
                    "|keyed_grp|child_geo|grandchild_geo",
                    "|free_geo",
                ],
                {"|keyed_grp", "|keyed_grp|own_keyed_geo"},
            )
        )
        check(
            "scoping helper: unkeyed children under a keyed ancestor only",
            sorted(_targets)
            == ["|keyed_grp|child_geo", "|keyed_grp|child_geo|grandchild_geo"],
            str(sorted(_targets)),
        )
        _none = _scope(_StubCmds(["|a", "|a|b"], set()))
        check(
            "scoping helper: no animated ancestor anywhere -> nothing to bake",
            _none == [],
            str(_none),
        )
    # Blender's FBX importer drops visibility animation outright (verified live:
    # even directly-keyed vis arrives as nothing) — baked visibility must travel
    # in the ONE conversion manifest's ``visibility`` section (not a second
    # sidecar) and be replayed Blender-side.
    check(
        "template: baked visibility rides the single manifest (Blender drops FBX vis)",
        "def _collect_baked_visibility" in txt
        and "def write_manifest" in txt
        and '"visibility": visibility' in txt
        and "visibility_curves" in txt
        and ".vis.json" not in txt,  # merged — no second sidecar
    )
    import inspect as _inspect

    # import_scene hands the payload to import_payload -- the ONE consumer the bake
    # template and mayatk's receiving templates run too -- so the replays live there.
    check(
        "import_scene routes through import_payload (one consumer for every door)",
        "self.import_payload(" in _inspect.getsource(MayaSceneImport.import_scene),
    )
    import_src = _inspect.getsource(MayaSceneImport.import_payload)
    check(
        "import_payload replays the manifest's visibility section (non-fatal contract)",
        "_apply_visibility_manifest" in import_src
        and "manifest.VISIBILITY" in import_src
        and ".vis.json" not in import_src,
    )
    from blendertk.env_utils.maya_bridge._scene_import import _BAKE_TEMPLATE

    bake_txt = _template_text(_BAKE_TEMPLATE)
    check(
        "bake template replays the manifest through the SHARED engine consumer",
        'MayaSceneImport(log_level="INFO").import_payload(' in bake_txt
        and "scene_settings=True" in bake_txt
        and "reduce_keys=REDUCE_KEYS" in bake_txt
        and ".vis.json" not in bake_txt,
    )
    # venv (no bpy): the replay must degrade silently, never raise. Uses the merged
    # schema — visibility beside materials in one file.
    import json as _json

    merged = os.path.join(tempfile.gettempdir(), "btk_vis_test.manifest.json")
    with open(merged, "w") as f:
        _json.dump(
            {
                "version": ptk.HandoffManifest.VERSION,
                "materials": [],
                "visibility": {"CUBE": [[1, 1], [10, 0]]},
            },
            f,
        )
    try:
        MayaSceneImport()._apply_visibility_manifest(merged, [])
        check("visibility replay degrades gracefully without bpy", True)
    except Exception as e:
        check("visibility replay degrades gracefully without bpy", False, repr(e))
    finally:
        os.remove(merged)
    try:
        MayaSceneImport()._apply_visibility_manifest("X:/no/such.manifest.json", [])
        check("visibility replay tolerates a missing/unreadable manifest", True)
    except Exception as e:
        check(
            "visibility replay tolerates a missing/unreadable manifest", False, repr(e)
        )
    # A show/hide the replay drops is one the scene never plays, so a name no
    # imported object answers to is named in one warning (CODE_STANDARD 8), where
    # it was skipped without a word; and the replay's own frame offset defaults to
    # the importers' (0.0), where a direct call shifted every key a frame.
    # Added: 2026-12-03
    try:
        import bpy as _vis_bpy
    except ImportError:
        _vis_bpy = None
    if _vis_bpy is not None:
        import logging as _vis_logging

        from blendertk.anim_utils._anim_utils import AnimUtils as _VisAnim

        def _vis_new(name):
            obj = _vis_bpy.data.objects.new(name, _vis_bpy.data.meshes.new(name))
            _vis_bpy.context.scene.collection.objects.link(obj)
            return obj

        # A number is an object the sender's screen does not show: hidden, by itself,
        # with no key. Added: 2026-12-07
        _vis_still = [_vis_new(name) for name in ("VIS_OFF", "VIS_OFF_CHILD", "VIS_ON")]
        _vis_still[1].parent = _vis_still[0]
        MayaSceneImport()._apply_visibility_manifest({"visibility": {"VIS_OFF": 0, "VIS_ON": 1}}, _vis_still)
        check(
            "visibility replay hides what the sender's screen does not show, by itself",
            [(o.hide_viewport, o.hide_render) for o in _vis_still] == [(True, True), (False, False), (False, False)]
            and not any(o.animation_data for o in _vis_still),
            str([(o.name, o.hide_viewport, o.hide_render) for o in _vis_still]),
        )
        for _vis_obj in _vis_still:
            _vis_bpy.data.objects.remove(_vis_obj)
        _vis_obj = _vis_new("VIS_FOUND")
        _vis_path = os.path.join(tempfile.gettempdir(), "btk_vis_named.manifest.json")
        with open(_vis_path, "w") as f:
            _json.dump(
                {"version": ptk.HandoffManifest.VERSION, "visibility": {"VIS_FOUND": [[1, 0]], "VIS_GONE": [[1, 0]]}},
                f,
            )

        class _VisWarnings(_vis_logging.Handler):
            def __init__(self):
                super().__init__(_vis_logging.WARNING)
                self.lines = []

            def emit(self, record):
                self.lines.append(record.getMessage())

        _vis_engine = MayaSceneImport()
        _vis_seen = _VisWarnings()
        _vis_engine.logger.addHandler(_vis_seen)
        try:
            _vis_engine._apply_visibility_manifest(_vis_path, [_vis_obj])
        finally:
            _vis_engine.logger.removeHandler(_vis_seen)
            os.remove(_vis_path)
        check(
            "visibility replay names what it cannot find, in one warning",
            len(_vis_seen.lines) == 1
            and "VIS_GONE (no imported object matches)" in _vis_seen.lines[0]
            and "VIS_FOUND" not in _vis_seen.lines[0],
            _vis_seen.lines,
        )
        _vis_frames = sorted(
            k.co.x
            for fc in _VisAnim.get_fcurves([_vis_obj])
            if fc.data_path == "hide_viewport"
            for k in fc.keyframe_points
        )
        check(
            "visibility replay's own frame offset is the importers' (0.0)",
            _vis_frames == [1.0],
            _vis_frames,
        )
        _vis_bpy.data.objects.remove(_vis_obj)
    # Frame alignment (live-verified bug): Blender's FBX importer shifts every
    # imported curve by anim_offset, so raw-Maya-frame visibility must be shifted by
    # the SAME amount or it desyncs a frame from the transforms. The check is that
    # the replay READS the option rather than assuming a value -- the value itself
    # is pinned below, and pinning the literal here would just restate it.
    check(
        "visibility replay shifts by the FBX importer's anim_offset (frame alignment)",
        "frame_offset=frame_offset"
        in _inspect.getsource(MayaSceneImport._apply_visibility_manifest)
        and 'get("anim_offset"' in import_src,
    )
    # ...and the pull PINS that offset to zero, so the alignment above resolves to a
    # no-op and frames arrive exactly as Maya authored them. Measured before this:
    # .ma -> .blend -> .ma moved the whole clock +1 frame per round trip on the
    # production module (3845/4738/0/4741 -> 3846/4739/1/4742 -> 3847/4740/2/4743).
    from blendertk.env_utils.maya_bridge._scene_import import FBX_IMPORT_OPTIONS

    check(
        "pull imports FBX at anim_offset 0.0 (frames as authored, no per-hop drift)",
        FBX_IMPORT_OPTIONS.get("anim_offset") == 0.0,
        repr(FBX_IMPORT_OPTIONS.get("anim_offset")),
    )
    check(
        "import_payload resolves the appliers' frame offset from that pinned option",
        'fbx_opts.get("anim_offset"' in import_src
        and float(FBX_IMPORT_OPTIONS.get("anim_offset", 1.0)) == 0.0,
    )
    # Drift guard on the coupling: a caller that passes options WITHOUT the key must
    # get the shift the importer really applied, so the applier's FALLBACK has to
    # equal the wrapper's own default. They live in different modules and nothing
    # else ties them together.
    from blendertk.env_utils.fbx_utils import FbxUtils as _FbxForOffset

    _wrapper_src = _inspect.getsource(_FbxForOffset.import_fbx)
    check(
        "the applier's anim_offset fallback matches the import wrapper's default",
        'setdefault("anim_offset", 0.0)' in _wrapper_src
        and 'fbx_opts.get("anim_offset", 0.0)' in import_src,
        "wrapper pins 0.0; applier must fall back to the same",
    )

    # scene_has_complex_animation — the cheap .ma text probe that lets the Reference
    # Manager prompt bake-vs-raw without launching Maya. Mirrors the Maya-side
    # _detect_complex_anim node-type signals (constraints / SDK / expr / IK / motion
    # path) plus keyed visibility (Maya's <node>_visibility curve).
    def _write(name, body):
        p = os.path.join(tempfile.gettempdir(), name)
        with open(p, "w") as f:
            f.write("//Maya ASCII 2025 scene\n" + body)
        return p

    ma_constraint = _write(
        "btk_cx_con.ma", 'createNode pointConstraint -n "c1_pointConstraint1";\n'
    )
    ma_sdk = _write("btk_cx_sdk.ma", 'createNode animCurveUL -n "drivenKey1";\n')
    ma_vis = _write(
        "btk_cx_vis.ma", 'createNode animCurveTU -n "LOC_parent_visibility";\n'
    )
    ma_static = _write(
        "btk_cx_static.ma",
        'createNode transform -n "cube";\ncreateNode mesh -n "cubeShape" -p "cube";\n',
    )
    ma_plainkey = _write(
        "btk_cx_plain.ma", 'createNode animCurveTL -n "cube_translateX";\n'
    )
    try:
        scan = MayaSceneImport.scene_has_complex_animation
        check("scan: constraint -> complex", scan(ma_constraint) is True)
        check("scan: set-driven key (animCurveU*) -> complex", scan(ma_sdk) is True)
        check(
            "scan: keyed visibility (_visibility curve) -> complex",
            scan(ma_vis) is True,
        )
        check("scan: plain keyframes only -> not complex", scan(ma_plainkey) is False)
        check("scan: static scene -> not complex", scan(ma_static) is False)
        check(
            "scan: .fbx (already baked) -> not complex",
            scan(ma_constraint[:-3] + ".fbx") is False,  # nonexistent .fbx path
        )
        check("scan: missing file -> not complex", scan("X:/nope.ma") is False)
    finally:
        for p in (ma_constraint, ma_sdk, ma_vis, ma_static, ma_plainkey):
            os.remove(p)

    # .mb probe: node type names are stored as plain byte strings in the binary,
    # so a chunked token scan gives .mb the same bake-vs-raw signal .ma gets
    # (previously a blind False). Heuristic by contract: a false positive only
    # costs an unnecessary bake attempt (the Maya-side probe re-decides).
    def _write_mb(name, payload):
        p = os.path.join(tempfile.gettempdir(), name)
        with open(p, "wb") as f:
            f.write(payload)
        return p

    mb_con = _write_mb("btk_cx_con.mb", b"\x00\x01FOR4junk parentConstraint junk\x02")
    mb_vis = _write_mb("btk_cx_vis.mb", b"FOR4 animCurveTU LOC_parent_visibility")
    mb_plain = _write_mb(
        "btk_cx_plain.mb", b"FOR4 transform mesh animCurveTL cube_translateX"
    )
    try:
        check("mb scan: constraint token -> complex", scan(mb_con) is True)
        check("mb scan: visibility-curve token -> complex", scan(mb_vis) is True)
        check(
            "mb scan: plain keys/static tokens -> not complex", scan(mb_plain) is False
        )
        # A token straddling a chunk boundary must still match (overlap reads).
        straddle = _write_mb("btk_cx_straddle.mb", b"AAAAA" + b"parentConstraint")
        try:
            check(
                "mb scan: token straddling a chunk boundary matches",
                MayaSceneImport._mb_declares_drivers(straddle, chunk_size=8) is True,
            )
        finally:
            os.remove(straddle)
    finally:
        for p in (mb_con, mb_vis, mb_plain):
            os.remove(p)

    # ---- robustness: tolerant open + namespace-safe created nodes --------------
    from types import SimpleNamespace

    from blendertk.env_utils.maya_bridge._scene_import import _IMPORT_TEMPLATE_USD

    usd_txt = _template_text(_IMPORT_TEMPLATE_USD)
    check(
        "template: tolerant scene open (a LOADED scene with plugin/node errors never aborts)",
        "def _open_scene" in txt
        and "sceneName" in txt
        and "_open_scene(cmds, SRC_PATH)" in txt,
    )
    check(
        "usd template: tolerant scene open",
        "def _open_scene" in usd_txt and "_open_scene(cmds, SRC_PATH)" in usd_txt,
    )
    # The skeleton half of the USD accretion (BACKLOG 2026-09-21, S1): a Blender
    # armature object lands in Maya as a transform holding its same-named root
    # joint (kept there -- the rig ids resolve through it), and pulled as it is,
    # Blender makes the pair an Empty holding an armature renamed .001, one level
    # deeper every round trip. The pull folds it on its scratch scene, BEFORE
    # anything reads the scene, so every pull sees the first pull's shape.
    _fold_at = usd_txt.find("    _fold_armature_transforms(cmds)")
    check(
        "usd template: armature transforms fold right after the open, before any reader",
        "def _fold_armature_transforms(cmds)" in usd_txt
        and "mtk.BlenderSceneImport.collapse_nested_levels" in usd_txt
        and usd_txt.find("_open_scene(cmds, SRC_PATH)")
        < _fold_at
        < usd_txt.find("scene_data = scene_data_sections("),
        str(_fold_at),
    )
    check(
        "template: created shader nodes are namespace-safe (colon-free, root-namespace)",
        "def _ns_safe" in txt and "_ns_safe(mat)" in txt,
    )
    check(
        "usd template: created shader nodes are namespace-safe",
        "def _ns_safe" in usd_txt and "_ns_safe(mat)" in usd_txt,
    )

    # Visibility collection: short names are the manifest keys (the Blender-side
    # match convention), so duplicate short names with DIFFERING curves are
    # ambiguous -- the replay would land one object's curve on both -- and must
    # be dropped loudly; identical curves merge fine. Behavioral: the function
    # is extracted from the template text and run against a stub cmds.
    fn_src = txt[
        txt.index("def _collect_baked_visibility") : txt.index("def _run_smart_bake")
    ]
    ns_exec = {}
    exec(compile(fn_src, "_collect_baked_visibility.py", "exec"), ns_exec)
    _collect = ns_exec["_collect_baked_visibility"]

    class _FakeCmds:
        def __init__(self, curves):
            self._curves = curves

        def objExists(self, name):
            return name in self._curves

        def keyframe(self, name, query=True, timeChange=False, valueChange=False):
            key = getattr(self, "authored", {}).get(name.rsplit(".", 1)[0], name)
            times, values = self._curves[key]
            return list(times) if timeChange else list(values)

        # _authored_visibility_curves sweeps the scene for transforms that
        # already own a .visibility curve. `authored` maps such a transform to
        # the curve key this double serves keyframe() from.
        def ls(self, *a, **k):
            return list(getattr(self, "authored", {}))

        def listConnections(self, plug, **k):
            transform = plug.rsplit(".", 1)[0]
            return ["curve"] if transform in getattr(self, "authored", {}) else []

    _fake_cmds = _FakeCmds(
        {
            "cA": ([1.0, 10.0], [1.0, 0.0]),
            "cB": ([1.0, 10.0], [0.0, 1.0]),  # differs from cA
            "cC": ([1.0, 10.0], [1.0, 0.0]),  # identical to cA
            "cS": ([5.0], [0.0]),
        }
    )
    _fake_result = SimpleNamespace(
        visibility_curves={
            "|grpA|wheel": "cA",
            "|grpB|wheel": "cB",  # same short name, different keys -> ambiguous
            "|solo": "cS",
            "|grpA|hub": "cA",
            "|grpB|hub": "cC",  # same short name, identical keys -> kept
        }
    )
    _vis = _collect(_fake_cmds, _fake_result, {})
    check(
        "visibility collect: ambiguous duplicate short name dropped (never one curve on both)",
        "wheel" not in _vis,
        str(_vis),
    )
    # The bake deliberately skips objects that already own a visibility curve
    # (re-keying them splits RenderOpacity fade ramps). They must still reach
    # the manifest: Blender's FBX importer drops visibility outright, so the
    # sidecar is the ONLY route, and excluding them from both dropped their
    # animation silently.
    _authored_cmds = _FakeCmds({"cFade": ([1.0, 11.0], [0.0, 1.0])})
    _authored_cmds.authored = {"|fx|glow": "cFade"}
    _vis_authored = _collect(
        _authored_cmds,
        SimpleNamespace(visibility_curves={}),
        ns_exec["_authored_visibility_curves"](_authored_cmds),
    )
    check(
        "visibility collect: an un-baked authored curve still reaches the manifest",
        _vis_authored.get("glow") == [[1.0, 0.0], [11.0, 1.0]],
        str(_vis_authored),
    )
    # A referenced scene's nodes are namespaced, and the FBX-imported object
    # keeps the colon: a key without the namespace matches nothing.
    _vis_ns = _collect(
        _FakeCmds({"cN": ([1.0, 4.0], [1.0, 0.0])}),
        SimpleNamespace(visibility_curves={"|ns:grp|ns:door": "cN"}),
        {},
    )
    check(
        "visibility collect: a namespaced node's key keeps its namespace",
        list(_vis_ns) == ["ns:door"],
        str(_vis_ns),
    )
    # The material entries' members: the same names, for the slot-less fallback.
    _members_ns = {}
    exec(
        compile(
            _function_text(txt, "_sg_member_names"),
            "_sg_member_names.py",
            "exec",
        ),
        _members_ns,
    )

    class _SetCmds:
        def sets(self, sg, query=True):
            return ["|ns:grp|ns:doorShape", "|ns:grp|ns:hinge.f[0:3]"]

        def nodeType(self, node):
            return "mesh" if node.endswith("Shape") else "transform"

        def listRelatives(self, node, parent=True):
            return ["|ns:grp|ns:door"]

    _members = _members_ns["_sg_member_names"](_SetCmds(), "sg")
    check(
        "materials collect: a namespaced member keeps its namespace",
        _members == ["ns:door", "ns:hinge"],
        str(_members),
    )

    check(
        "visibility collect: unambiguous + identical-duplicate names kept",
        _vis.get("solo") == [[5.0, 0.0]]
        and _vis.get("hub") == [[1.0, 1.0], [10.0, 0.0]],
        str(_vis),
    )

    for mode in ("auto", "bake", "raw"):
        s = eng.render_script(r"C:\s.ma", r"C:\o.fbx", via="fbx", rig_mode=mode)
        ok_compile = True
        try:
            compile(s, "r.py", "exec")
        except SyntaxError:
            ok_compile = False
        check(f"render: rig_mode={mode!r} (FBX) compiles", ok_compile)
    usd = eng.render_script(r"C:\s.ma", r"C:\o.usd", via="usd", rig_mode="bake")
    check(
        "render: USD route omits SMART_BAKE (FBX-only feature)", "SMART_BAKE" not in usd
    )

    # ---- rig_mode: ONE parameter for how rig logic travels (schema 15.1) ------
    import ast as _ast
    import json as _json

    for mode, smart in (
        ("auto", "'auto'"),
        ("bake", "True"),
        ("raw", "False"),
        ("rig", "False"),
    ):
        s = eng.render_script(r"C:\s.ma", r"C:\o.fbx", via="fbx", rig_mode=mode)
        check(
            f"render: rig_mode={mode!r} -> RIG_MODE = {mode!r} and SMART_BAKE = {smart} (FBX)",
            f"RIG_MODE = {mode!r}" in s and f"SMART_BAKE = {smart}" in s,
        )
    s = eng.render_script(r"C:\s.ma", r"C:\o.fbx", via="fbx", rig_mode="rig")
    cap_line = next(
        (ln for ln in s.splitlines() if ln.startswith("RIG_CAPABILITY = ")), ""
    )
    check(
        "render: rig mode ships the CONSUMER's capability manifest (FBX)",
        bool(cap_line)
        and _json.loads(_ast.literal_eval(cap_line.split("=", 1)[1].strip()))["target"]
        == "blender",
    )
    u = eng.render_script(r"C:\s.ma", r"C:\o.usd", via="usd", rig_mode="rig")
    check(
        "render: rig mode applies to the USD route too (RIG_MODE + RIG_CAPABILITY)",
        "RIG_MODE = 'rig'" in u and "RIG_CAPABILITY = " in u and "SMART_BAKE" not in u,
    )
    r = eng.render_script(r"C:\s.ma", r"C:\o.fbx", via="fbx", rig_mode="auto")
    check("render: a non-rig mode ships NO capability", "RIG_CAPABILITY = ''" in r)
    try:
        eng.render_script(r"C:\s.ma", r"C:\o.fbx", via="fbx", smart_bake=True)
        _alias_gone = False
    except TypeError:
        _alias_gone = True
    check(
        "render: the smart_bake= alias is gone (its remove_in was 0.7.0)",
        _alias_gone,
    )
    check(
        "cache key: rig_mode is part of the conversion identity on BOTH routes",
        MayaSceneImport._cache_key(__file__, {"rig_mode": "rig"}, "usd")
        != MayaSceneImport._cache_key(__file__, {"rig_mode": "auto"}, "usd"),
    )
    check("manifest section name is data", MayaSceneImport.RIG_SECTION == "rig")
    # Found by the production run, not the unit tests: convert() forwards EVERY
    # script option into render_script, and the capability hash that belongs in
    # the cache key alone must be stripped on that trip -- so the test goes
    # through convert(), where the forwarding happens, with the run stubbed.
    _opts = {}
    eng._rig_mode_opts(_opts, "rig")
    _rendered = {}
    _orig_run, _orig_req = eng._run_script, eng.require_mayapy
    eng.require_mayapy = lambda: "mayapy"
    eng._run_script = lambda mayapy, script, **kw: (
        _rendered.setdefault("script", script),
        None,
    )[1]
    # A REAL source: convert() refuses a missing file before it renders, and a
    # check that never reaches the seam would pass vacuously.
    _rt_dir = os.path.join(HERE, "temp_tests")
    os.makedirs(_rt_dir, exist_ok=True)
    _rt_src = os.path.join(_rt_dir, "_rig_roundtrip.ma")
    with open(_rt_src, "w") as _fh:
        _fh.write(
            "//Maya ASCII 2025 scene"
            + chr(10)
            + 'createNode transform -n "cube";'
            + chr(10)
        )
    try:
        try:
            eng.convert(
                _rt_src, os.path.join(_rt_dir, "_rig_roundtrip.usd"), via="usd", **_opts
            )
        except (
            Exception
        ) as _e:  # the stubbed run returns None; anything else is the failure
            _rendered["error"] = repr(_e)
    finally:
        eng._run_script, eng.require_mayapy = _orig_run, _orig_req
        for _p in (_rt_src, os.path.join(_rt_dir, "_rig_roundtrip.usd")):
            if os.path.exists(_p):
                os.remove(_p)
    check(
        "rig mode's cache-key-only options are stripped on the trip into render_script",
        "rig_capability" in _opts
        and "script" in _rendered
        and "RIG_MODE = 'rig'" in _rendered["script"]
        and "unexpected keyword" not in _rendered.get("error", ""),
        _rendered.get("error", "")
        or ("rendered" if "script" in _rendered else "never rendered"),
    )

    from blendertk.env_utils.maya_bridge._scene_import import (
        _IMPORT_TEMPLATE_USD as _T_USD,
    )

    fbx_t, usd_t = (
        _template_text(_IMPORT_TEMPLATE),
        _template_text(_T_USD),
    )
    for label, txt_ in (("FBX", fbx_t), ("USD", usd_t)):
        check(
            f"template ({label}): RIG_MODE/RIG_CAPABILITY placeholders + _transfer_rig",
            "RIG_MODE = __RIG_MODE__" in txt_
            and "RIG_CAPABILITY = __RIG_CAPABILITY__" in txt_
            and "def _transfer_rig" in txt_,
        )

    def _fn(src_text, name):
        for node in _ast.parse(src_text).body:
            if isinstance(node, _ast.FunctionDef) and node.name == name:
                return _ast.dump(node)
        return None

    check(
        "template: the two _transfer_rig copies are AST-identical (drift guard)",
        _fn(fbx_t, "_transfer_rig") is not None
        and _fn(fbx_t, "_transfer_rig") == _fn(usd_t, "_transfer_rig"),
    )

    # ---- the baked rig's apparatus -------------------------------------------
    # A carrier ships every DAG node as an object, so a rig that could not travel
    # arrives TWICE: its motion, as keys on what renders, AND the apparatus that
    # used to produce it -- which in the target selects, draws and drives nothing
    # (943 of 2727 transforms on the production module, ~1100 objects delivered).
    # The producer NAMES it and the consumer drops it: deleting at the source
    # would delete the motion the USD route is about to sample.
    for label, txt_ in (("FBX", fbx_t), ("USD", usd_t)):
        check(
            f"template ({label}): names the baked rig's apparatus into the manifest",
            "def _classify_rig_machinery" in txt_
            and "_classify_rig_machinery(rig)" in txt_
            and '"machinery": machinery' in txt_
            and 'RIG_MODE == "raw"' in txt_,
        )
        # The census is mayatk's, shared with the Scene Exporter and the WebXR
        # preview: the template only delegates.
        check(
            f"template ({label}): the census is mayatk's RigGraphExtractor.machinery",
            "RigGraphExtractor().machinery(rig=rig)" in txt_,
        )
    check(
        "template: the two _classify_rig_machinery copies are AST-identical (drift guard)",
        _fn(fbx_t, "_classify_rig_machinery") is not None
        and _fn(fbx_t, "_classify_rig_machinery")
        == _fn(usd_t, "_classify_rig_machinery"),
    )

    # Behavioural: the wrapper, extracted from the template and run against a
    # stand-in mayatk. The census itself (content, influences and a scene's own
    # nulls kept; a shared short name kept; a BUILT record's nodes kept) is
    # tested against a real scene in mayatk's test_rig_graph_extract.
    _m_src = fbx_t[
        fbx_t.index("def _classify_rig_machinery") : fbx_t.index(
            "def _inherited_visibility_targets"
        )
    ]
    _m_ns = {"traceback": traceback}
    exec(compile(_m_src, "_classify_rig_machinery.py", "exec"), _m_ns)
    import types as _types

    _extract_mod = "mayatk.rig_utils.rig_graph_extract"
    _saved = {
        k: sys.modules.get(k) for k in ("mayatk", "mayatk.rig_utils", _extract_mod)
    }

    def _stand_in(machinery):
        """Install a mayatk whose extractor answers *machinery(rig)*."""
        extract = _types.ModuleType(_extract_mod)
        extract.RigGraphExtractor = type(
            "RigGraphExtractor",
            (),
            {"machinery": lambda self, rig=None: machinery(rig)},
        )
        sys.modules["mayatk"] = _types.ModuleType("mayatk")
        sys.modules["mayatk.rig_utils"] = _types.ModuleType("mayatk.rig_utils")
        sys.modules[_extract_mod] = extract

    _seen = {}

    def _answer(rig):
        _seen["rig"] = rig
        return {"|rig|ctrl": "control"}, ("|rig|up_loc",)

    def _fails(rig):
        raise RuntimeError("census exploded")

    try:
        _stand_in(_answer)
        _named = _m_ns["_classify_rig_machinery"]({"graph": {"nodes": []}})
        check(
            "machinery census: the template returns mayatk's answer for the rig it had",
            _named == {"|rig|ctrl": "control"}
            and _seen.get("rig") == {"graph": {"nodes": []}},
            str(_named),
        )
        _stand_in(_fails)
        check(
            "machinery census: a failing census names nothing -- never the conversion",
            _m_ns["_classify_rig_machinery"](None) == {},
        )
        sys.modules[_extract_mod] = None  # an import that fails
        check(
            "machinery census: no mayatk names nothing -- the apparatus travels",
            _m_ns["_classify_rig_machinery"](None) == {},
        )
    finally:
        for _k, _v in _saved.items():
            if _v is None:
                sys.modules.pop(_k, None)
            else:
                sys.modules[_k] = _v

    # The consumer half: drop what was named, and refuse anything still load-bearing.
    import bpy

    bpy.ops.wm.read_factory_settings(use_empty=True)
    _coll = bpy.context.scene.collection
    _mesh = bpy.data.meshes.new("body")
    _mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
    _body = bpy.data.objects.new("body", _mesh)
    _arm = bpy.data.objects.new("skel", bpy.data.armatures.new("skel"))
    _ctrl = bpy.data.objects.new("ctrl", None)
    _ctrl_shape = bpy.data.objects.new("ctrlShape", None)
    _up = bpy.data.objects.new("up_loc", None)
    _marker = bpy.data.objects.new("data_export", None)
    _driven = bpy.data.objects.new("driven_ctrl", None)
    for _o in (_body, _arm, _ctrl, _ctrl_shape, _up, _marker, _driven):
        _coll.objects.link(_o)
    _ctrl_shape.parent = _ctrl
    _body.modifiers.new("Armature", "ARMATURE").object = _arm
    _driven.constraints.new("COPY_LOCATION")
    # A rig builds onto a BONE, but what the manifest names -- and this deletes --
    # is the armature OBJECT around it.
    from blendertk.rig_utils._rig_utils import RigUtils as _RigUtils

    _bone_rig = _RigUtils.create_armature("bone_rig")
    _bone_names = _RigUtils.add_bone_chain(
        _bone_rig, [(0, 0, 0), (0, 1, 0)], prefix="b"
    )
    _bone_rig.pose.bones[_bone_names[0]].constraints.new("COPY_LOCATION")
    _section = {
        "|rig|ctrl": "control",
        "|rig|up_loc": "locator",
        "|skel": "joint",  # a lie: something is skinned to it
        "|rig|driven_ctrl": "control",  # a lie: a rebuilt rig drives it
        "|rig|bone_rig": "joint",  # a lie: a rebuilt rig drives one of its BONES
    }
    _kept = MayaSceneImport()._strip_rig_machinery(
        ptk.HandoffManifest({"machinery": _section}),
        [_body, _arm, _ctrl, _ctrl_shape, _up, _marker, _driven, _bone_rig],
    )
    _live = {o.name for o in bpy.data.objects}
    check(
        "machinery strip: the named apparatus goes, with the shape objects under it",
        not ({"ctrl", "ctrlShape", "up_loc"} & _live),
        str(sorted(_live)),
    )
    check(
        "machinery strip: a deforming armature, a rig-driven object and the "
        "scene's own marker are refused",
        {"body", "skel", "data_export", "driven_ctrl"} <= _live,
        str(sorted(_live)),
    )
    check(
        "machinery strip: an armature a rebuilt rig drives through a BONE is refused",
        "bone_rig" in _live,
        str(sorted(_live)),
    )
    check(
        "machinery strip: the returned list is the survivors only",
        {o.name for o in _kept} == _live,
        str(sorted(o.name for o in _kept)),
    )

    # ---- stepped keys: a Maya hold arrives CONSTANT (2026-10-12) --------------
    # Bug: Blender's FBX importer makes every key LINEAR, so a Maya stepped key
    # (a production scene's SCREWDRIVER: steps at 12, holds to 731) arrived as
    # a ramp to the next key, and the reduction refit it as a bezier.  The
    # conversion now carries the steps (``stepped_keys``) and the import makes
    # those keys CONSTANT before the reduction -- a baked curve, which holds
    # frame by frame already, left as it is.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    _held = bpy.data.objects.new("stepper", None)
    _baked = bpy.data.objects.new("baker", None)
    for _o in (_held, _baked):
        bpy.context.scene.collection.objects.link(_o)
    for _f, _v in ((1, 0.0), (12, 0.0), (731, -65.0)):
        _held.location.z = _v
        _held.keyframe_insert("location", index=2, frame=_f)
    for _f in range(10, 15):
        _baked.location.x = 0.0 if _f < 14 else 5.0
        _baked.keyframe_insert("location", index=0, frame=_f)
    from blendertk.anim_utils._anim_utils import AnimUtils as _AU

    for _o in (_held, _baked):
        for _fc in _AU.get_fcurves([_o]):
            for _k in _fc.keyframe_points:
                _k.interpolation = "LINEAR"  # as Blender's FBX importer leaves them
    _section = {"stepper": {"translate": [12.0]}, "baker": {"translate": [12.0]}}
    _n = MayaSceneImport()._apply_stepped_keys(
        ptk.HandoffManifest({"stepped_keys": _section}), [_held, _baked]
    )
    _fc_held = next(iter(_AU.get_fcurves([_held])))
    _fc_baked = next(iter(_AU.get_fcurves([_baked])))
    check(
        "stepped keys: a stepped key is CONSTANT again and the hold plays",
        _n == 1
        and _fc_held.keyframe_points[1].interpolation == "CONSTANT"
        and abs(_fc_held.evaluate(400)) < 1e-6,
        f"stepped={_n} @400={_fc_held.evaluate(400):.3f}",
    )
    check(
        "stepped keys: a baked curve (a key every frame) is left as it is",
        all(_k.interpolation == "LINEAR" for _k in _fc_baked.keyframe_points),
        [_k.interpolation for _k in _fc_baked.keyframe_points],
    )
    _payload_src = _inspect.getsource(MayaSceneImport.import_payload)
    check(
        "stepped keys: restored before the key reduction",
        0
        < _payload_src.find("_apply_stepped_keys")
        < _payload_src.find('"Reducing baked keys"'),
    )
    _tpl_src = _template_text(_IMPORT_TEMPLATE)
    check(
        "stepped keys: the conversion reads them off the original scene and ships them",
        "MayaExportMixin.stepped_keys(spell=spell)" in _tpl_src
        and 0
        < _tpl_src.find("stepped_keys(lambda name")
        < _tpl_src.find("_run_smart_bake(cmds)")
        and '"stepped_keys": stepped' in _tpl_src,
    )

    # Rig mode must still carry VISIBILITY. The FBX writes the curve and
    # Blender's importer drops it, so a scene's authored opacity fades reach
    # Blender only through the manifest's `visibility` section -- which only
    # `_run_smart_bake` fills. Rig mode replaces smart-bake's WHOLE-SCENE bake
    # (its plan bakes exactly what it could not build), never the visibility
    # half; the first cut used `if rig / elif smart_bake`, and every fade was
    # silently lost the moment rig mode was on.
    def _rig_branch_calls(src_text, callee):
        """Does main()'s `RIG_MODE == "rig"` branch call *callee*?"""
        for node in _ast.walk(_ast.parse(src_text)):
            if not (isinstance(node, _ast.FunctionDef) and node.name == "main"):
                continue
            for sub in _ast.walk(node):
                if not isinstance(sub, _ast.If):
                    continue
                test = _ast.dump(sub.test)
                if "'rig'" not in test and '"rig"' not in test:
                    continue
                for call in _ast.walk(_ast.Module(body=sub.body, type_ignores=[])):
                    if (
                        isinstance(call, _ast.Call)
                        and getattr(call.func, "id", "") == callee
                    ):
                        return True
        return False

    check(
        "template (FBX): rig mode still collects visibility (authored fades cannot travel otherwise)",
        _rig_branch_calls(fbx_t, "_run_smart_bake"),
    )
    check(
        "template (FBX): _run_smart_bake can skip ONLY the whole-scene pass (whole_scene seam)",
        "def _run_smart_bake(cmds, whole_scene=True):" in fbx_t
        and "_run_smart_bake(cmds, whole_scene=False)" in fbx_t,
    )
    # The consumer step: a manifest `rig` section is BUILT through the builder.
    import bpy

    bpy.ops.wm.read_factory_settings(use_empty=True)
    _a = bpy.data.objects.new("ctrl_a", None)
    _b = bpy.data.objects.new("driven", None)
    for _o in (_a, _b):
        bpy.context.scene.collection.objects.link(_o)
    _a["stretch"] = 0.0
    _graph = {
        "version": 1,
        "source": {"app": "maya", "census": {}},
        "policy": {"fallback": "bake"},
        "nodes": [{"id": "/rig/ctrl_a"}, {"id": "/rig/driven"}],
        "records": [
            {
                "id": "r1",
                "shape": "channel",
                "op": "linear",
                "target": "/rig/driven.scale.y",
                "sources": [{"plug": "/rig/ctrl_a.stretch", "role": "a"}],
                "params": {"scale": 2.0, "offset": 0.0},
            }
        ],
    }
    _res = MayaSceneImport()._apply_rig_section(
        {"rig": {"graph": _graph}}, [_a, _b], is_usd=False
    )
    check(
        "import_payload step: a manifest rig section is built (driver lands on the target)",
        _res is not None
        and _res.get("built") == ["r1"]
        and _b.animation_data is not None
        and any(
            fc.data_path == "scale" and fc.array_index == 1
            for fc in _b.animation_data.drivers
        ),
    )
    # A failed build takes its whole rig component back, samples or not: r2
    # targets a node the payload never made, and r1 (sharing the control)
    # is `cascaded` with it -- a rig component is all-or-nothing.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    _a = bpy.data.objects.new("ctrl_a", None)
    _b = bpy.data.objects.new("driven", None)
    for _o in (_a, _b):
        bpy.context.scene.collection.objects.link(_o)
    _a["stretch"] = 0.0

    def _linear(rid, target):
        return {
            "id": rid,
            "shape": "channel",
            "op": "linear",
            "target": target,
            "sources": [{"plug": "/rig/ctrl_a.stretch", "role": "a"}],
            "params": {"scale": 2.0, "offset": 0.0},
        }

    _graph2 = {
        "version": 1,
        "source": {"app": "maya", "census": {}},
        "policy": {"fallback": "bake"},
        "nodes": [{"id": "/rig/ctrl_a"}, {"id": "/rig/driven"}, {"id": "/rig/missing"}],
        "records": [
            _linear("r1", "/rig/driven.scale.y"),
            _linear("r2", "/rig/missing.scale.x"),
        ],
    }
    _res2 = MayaSceneImport()._apply_rig_section(
        {"rig": {"graph": _graph2}}, [_a, _b], is_usd=False
    )
    _kinds = {
        e["record"]: e["kind"]
        for e in (_res2 or {}).get("report", [])
        if e["kind"] in ("failed", "cascaded")
    }
    _drivers = (
        [fc.data_path for fc in _b.animation_data.drivers] if _b.animation_data else []
    )
    check(
        "import_payload step: a failed build takes its rig component back (cascaded), samples or not",
        _res2 is not None
        and _res2.get("built") == []
        and _kinds == {"r2": "failed", "r1": "cascaded"}
        and "scale" not in _drivers,
        str((_kinds, _drivers)),
    )

    dirs = _mayatk_syspath()

    def _holds(d, pkg):
        return os.path.isfile(os.path.join(d, pkg, "__init__.py"))

    check(
        "syspath: resolves parents that actually HOLD pythontk + mayatk (not namespace dirs)",
        any(_holds(d, "pythontk") for d in dirs)
        and any(_holds(d, "mayatk") for d in dirs),
        str(dirs),
    )
    check(
        "syspath: a bogus explicit mayatk_path falls back to a real package parent",
        all(
            _holds(d, "mayatk") or _holds(d, "pythontk")
            for d in _mayatk_syspath(mayatk_path="X:/definitely/not/mayatk")
        ),
    )

    # convert: PYTHONPATH injection gated on smart_bake (FBX route). Reuses the
    # env-capturing _run_script seam.
    src2 = os.path.join(tempfile.gettempdir(), "btk_smartbake_src.ma")
    with open(src2, "w") as f:
        f.write("//Maya ASCII scene\n")
    out2 = os.path.join(tempfile.gettempdir(), "btk_smartbake_out.fbx")
    envs = {}

    class EnvCaptureImport(MayaSceneImport):
        @staticmethod
        def _run_script(
            app_exe, script_text, *, artifact, timeout, env=None, on_output=None
        ):
            envs["last"] = env
            with open(artifact, "wb") as fh:
                fh.write(b"fbx")
            return ptk.ScriptRunResult(artifact, 0, "stub", 0.1, "stub.py")

        def require_mayapy(self):
            return "stub_mayapy"

    mayatk_parent = next((d for d in dirs if _holds(d, "mayatk")), None)
    baseline_pp = os.environ.get("PYTHONPATH", "")
    try:
        EnvCaptureImport().convert(src2, out2, via="fbx", rig_mode="bake")
        pp_on = (envs["last"] or {}).get("PYTHONPATH", "")
        check(
            "convert: rig_mode='bake' injects the mayatk parent on the child PYTHONPATH",
            bool(mayatk_parent) and mayatk_parent in pp_on and pp_on != baseline_pp,
            pp_on,
        )
        EnvCaptureImport().convert(src2, out2, via="fbx", rig_mode="raw")
        pp_off = (envs["last"] or {}).get("PYTHONPATH", "")
        check(
            "convert: rig_mode='raw' still injects mayatk (the skin pre-pass "
            "runs on both routes)",
            bool(mayatk_parent) and mayatk_parent in pp_off,
            pp_off,
        )
        EnvCaptureImport().convert(src2, out2, via="usd")
        pp_usd = (envs["last"] or {}).get("PYTHONPATH", "")
        check(
            "convert: the USD route injects the mayatk parent too",
            bool(mayatk_parent) and mayatk_parent in pp_usd,
            pp_usd,
        )
        check(
            "convert: fast-startup env still applied with smart_bake off",
            (envs["last"] or {}).get("MAYA_SKIP_USERSETUP_PY") == "1",
        )
        # The conversion mayapy is launched FROM Blender and inherits its OCIO --
        # a 2.5-profile config Maya 2025's OCIO 2.3 cannot load (color-management
        # init fails on every conversion). The send path already strips it; the
        # pull path must go through the SAME helper, not a second copy.
        check(
            "convert: OCIO hand-off scrub reuses MayaBridge._launch_env",
            "MayaBridge._launch_env()" in _inspect.getsource(MayaSceneImport.convert),
        )
    finally:
        for p in (src2, out2):
            if os.path.exists(p):
                os.remove(p)

    check(
        "cache key: smart_bake is part of the conversion identity (toggle invalidates)",
        MayaSceneImport._cache_key(__file__, {"smart_bake": True}, "fbx")
        != MayaSceneImport._cache_key(__file__, {"smart_bake": False}, "fbx"),
    )

    # ---- FBX default route + USD-capable bake --------------------------------
    # The pull route defaults to FBX: its instancing is carried by the format
    # itself on both sides, so a Maya instance set reaches Blender as linked
    # duplicates with no sidecar replay in the path. The USD route matches that
    # only by replaying a recorded grouping, and that replay degrades SILENTLY
    # into a flattened scene (see .claude/BACKLOG.md), so USD is opt-in
    # (via="usd") rather than the default.
    for _fn in (
        MayaSceneImport.import_scene,
        MayaSceneImport.bake_scene,
        MayaSceneImport.render_script,
        MayaSceneImport.convert,
    ):
        _p = _inspect.signature(_fn).parameters.get("via")
        check(
            f"default route is FBX: {_fn.__name__}(via='fbx')",
            _p is not None and _p.default == "fbx",
        )
    s_default = eng.render_script(r"C:\s.ma", r"C:\o.fbx")
    check(
        "render: default route renders the FBX template (FBXExport, no mayaUSDExport)",
        "FBXExport" in s_default and "mayaUSDExport" not in s_default,
    )
    s_usd = eng.render_script(r"C:\s.ma", r"C:\o.usd", via="usd")
    check(
        "render: via='usd' still renders the USD template (mayaUSDExport, no FBXExport)",
        "mayaUSDExport" in s_usd and "FBXExport" not in s_usd,
    )
    check(
        "cache key: routes are separate cache identities",
        MayaSceneImport._cache_key(__file__, {}, "usd")
        != MayaSceneImport._cache_key(__file__, {}, "fbx"),
    )
    # The walk, the readers and every other pythontk call a script makes are
    # outside its file: an upgrade that changes what they write can keep the
    # manifest's shape, and must miss a payload cached before it.
    from unittest import mock as _mock_key

    _key_before = MayaSceneImport._cache_key(__file__, {}, "fbx")
    with _mock_key.patch.object(ptk, "__version__", "999.0.0"):
        _key_after = MayaSceneImport._cache_key(__file__, {}, "fbx")
    check("cache key: pythontk's version is part of it", _key_after != _key_before)
    # Each template has the version it writes from the renderer, never as a
    # number of its own (mirror of mayatk's).
    for _via, _out in (("fbx", r"C:\o.fbx"), ("usd", r"C:\o.usd")):
        _raw = open(MayaSceneImport._template(_via), encoding="utf-8").read()
        _script = eng.render_script(r"C:\s.ma", _out, via=_via)
        check(
            f"render ({_via}): the manifest version is pythontk's, from the renderer",
            '"version": 4' not in _raw
            and '"version": __MANIFEST_VERSION__' in _raw
            and f'"version": {ptk.HandoffManifest.VERSION},' in _script,
        )
    # Live regression (user report, 2026-08-02): a production scene pulled via USD
    # arrived with a `prototypes` collection of uneditable collection-instance
    # Empties AND lost materials. Measured cause: with exportInstances=True a
    # scene holding instances collapses material export (def Material 3 -> 0,
    # material:binding 4 -> 0 on the probe scene). Behavior pinned live by the
    # e2e's e2e_inst_* trap; this just guards the flag itself.
    check(
        "USD template: exportInstances OFF (instancing collapses material export)",
        '"exportInstances": False' in usd_txt,
    )
    check(
        "USD template: the measured reason is recorded next to the flag",
        "material:binding" in usd_txt and "prototypes" in usd_txt,
    )
    # Flattening must NOT mean losing instances: the relationship is recorded
    # Maya-side and rebuilt as Blender linked duplicates on import. USD's own
    # instancing can't express that (measured: collection-instance Empties one
    # way, zero data sharing the other).
    check(
        "USD template: instance groups recorded for the Blender-side rebuild",
        "def collect_instance_groups" in usd_txt
        and "allParents=True" in usd_txt
        and '"instances": groups' in usd_txt,
    )
    check(
        "USD route: engine rebuilds shared mesh data from the sidecar",
        "_apply_instance_manifest" in import_src
        and hasattr(MayaSceneImport, "_apply_instance_manifest"),
    )
    _inst_src = _inspect.getsource(MayaSceneImport._apply_instance_manifest)
    check(
        "instance rebuild: per-instance shaders survive via OBJECT-linked slots",
        "_share_face_materials" in _inst_src
        and 'slot.link = "OBJECT"'
        in _inspect.getsource(MayaSceneImport._share_face_materials),
    )
    check(
        "instance rebuild: displaced meshes are freed (memory is the point)",
        "bpy.data.meshes.remove" in _inst_src and "users == 0" in _inst_src,
    )
    check(
        "bake template rebuilds instances too (the Reference Manager's Open path)",
        "import_payload(" in bake_txt
        and "replay_instances" in import_src
        and "_rollback_import" in import_src,
    )
    # The frame range is a direct multiplier on USD export cost (no curves --
    # one time sample per frame per prim). Measured on a 755-mesh static module
    # with a 1-200 playback range: 234s -> 1.8s. Sample only what moves.
    check(
        "USD template: frame range gated on real animation, not playback range",
        "def _animation_frame_range" in usd_txt
        and "_animation_frame_range(cmds) if INCLUDE_ANIMATION" in usd_txt,
    )
    check(
        "USD template: unkeyed drivers still force the full range",
        "_UNKEYED_DRIVERS" in usd_txt and "motionPath" in usd_txt,
    )
    # A driver moves nothing by itself. A real rig with no animation and an
    # 11,250-frame range was sampled on every frame (measured: 160 MB of constant
    # keys in a 166 MB FBX), so both routes ask first whether anything reads time.
    def _function_text(text, name):
        start = text.index("def " + name + "(")
        return text[start : text.index("\n\n\n", start)]

    _still_gate = "if INCLUDE_ANIMATION and not _reads_time(cmds):"
    check(
        "templates: a scene nothing reads time in crosses as a still, on both routes",
        all(
            _still_gate in text
            and text.index("_open_scene(cmds, SRC_PATH)\n") < text.index(_still_gate)
            for text in (txt, usd_txt)
        ),
    )
    check(
        "templates: the time probe is one text in both, and counts a node wired to time",
        _function_text(txt, "_reads_time") == _function_text(usd_txt, "_reads_time")
        and 'cmds.ls(type="time")' in _function_text(txt, "_reads_time"),
    )
    check(
        "USD template: only TIME curves counted (animCurveU* are driver VALUES)",
        all(
            t in usd_txt
            for t in ("animCurveTA", "animCurveTL", "animCurveTU", "animCurveTT")
        )
        and "set-driven" in usd_txt,
    )
    # ---- !resetXformStack!: Blender's importer ignores a prim's own opinion ------
    # The token means "my local transform IS my world transform -- ignore every
    # ancestor"; Maya writes it for an offsetParentMatrix-driven node. Blender parents
    # such an object normally, so an ANIMATED ancestor drags it away. Measured on a
    # production pull: 7 dual-quaternion wire looms 1.0-1.4 m out of
    # position, matching Maya to 0.001 m once re-rooted.
    try:
        from pxr import Gf, Usd, UsdGeom, UsdSkel

        _rx_ok = True
    except ImportError:
        _rx_ok = False
    check("resetXformStack: pxr available to author the fixture", _rx_ok)
    if _rx_ok:
        import shutil as _rx_shutil

        import bpy

        from blendertk.env_utils.usd import UsdUtils

        _rx_dir = tempfile.mkdtemp(prefix="btk_resetxform_")
        _rx_usd = os.path.join(_rx_dir, "reset.usda")
        _rx_objs = []
        try:
            _st = Usd.Stage.CreateNew(_rx_usd)
            _rt = UsdGeom.Xform.Define(_st, "/rx_root")
            _rop = _rt.AddTranslateOp()
            _rop.Set(Gf.Vec3d(0, 0, 0), 1.0)
            _rop.Set(Gf.Vec3d(100, 0, 0), 10.0)  # the ancestor MOVES
            _ch = UsdGeom.Xform.Define(_st, "/rx_root/rx_child")
            _ch.AddTranslateOp().Set(Gf.Vec3d(0, 0, 50))  # static, parent-independent
            _ch.SetResetXformStack(True)
            # NESTED declarer: freeing its parent first must not truncate the path this
            # one is matched by, nor resolve its conversion against a detached root.
            _gk = UsdGeom.Xform.Define(_st, "/rx_root/rx_child/rx_grandchild")
            _gk.AddTranslateOp().Set(Gf.Vec3d(0, 0, 10))
            _gk.SetResetXformStack(True)
            # A SKELETON-BOUND mesh that also declares the token (mayaUsd writes it
            # for a pinned skinned mesh): UsdSkel places it through its skeleton and
            # Blender's Armature modifier deforms RELATIVE to the armature object,
            # so the repair must leave it parented -- freed, it lands its module's
            # motion away from its bones. It is dual-quaternion skinned, too.
            _sr = UsdSkel.Root.Define(_st, "/rx_root/rx_skelroot")
            _sk = UsdSkel.Skeleton.Define(_st, "/rx_root/rx_skelroot/rx_skel")
            _sk.CreateJointsAttr(["j0"])
            _sk.CreateBindTransformsAttr([Gf.Matrix4d(1.0)])
            _sk.CreateRestTransformsAttr([Gf.Matrix4d(1.0)])
            _an = UsdSkel.Animation.Define(_st, "/rx_root/rx_skelroot/rx_skel/anim")
            _an.CreateJointsAttr(["j0"])
            _an.CreateTranslationsAttr([Gf.Vec3f(0, 0, 0)])
            _an.CreateRotationsAttr([Gf.Quatf(1, 0, 0, 0)])
            _an.CreateScalesAttr([Gf.Vec3h(1, 1, 1)])
            UsdSkel.BindingAPI.Apply(
                _sk.GetPrim()
            ).CreateAnimationSourceRel().SetTargets([_an.GetPath()])
            _me = UsdGeom.Mesh.Define(_st, "/rx_root/rx_skelroot/rx_skinned")
            _me.CreatePointsAttr(
                [
                    Gf.Vec3f(0, 0, 0),
                    Gf.Vec3f(10, 0, 0),
                    Gf.Vec3f(10, 10, 0),
                    Gf.Vec3f(0, 10, 0),
                ]
            )
            _me.CreateFaceVertexCountsAttr([4])
            _me.CreateFaceVertexIndicesAttr([0, 1, 2, 3])
            _me.AddTranslateOp().Set(Gf.Vec3d(0, 0, 25))
            _me.SetResetXformStack(True)
            _mb = UsdSkel.BindingAPI.Apply(_me.GetPrim())
            _mb.CreateSkeletonRel().SetTargets([_sk.GetPath()])
            _mb.CreateJointIndicesPrimvar(False, 1).Set([0, 0, 0, 0])
            _mb.CreateJointWeightsPrimvar(False, 1).Set([1.0, 1.0, 1.0, 1.0])
            _mb.CreateSkinningMethodAttr().Set("dualQuaternion")
            _st.SetStartTimeCode(1.0)
            _st.SetEndTimeCode(10.0)
            _st.GetRootLayer().Save()

            _rx_objs = list(UsdUtils.import_scene(_rx_usd) or [])
            _kid = next((o for o in _rx_objs if o.name.startswith("rx_child")), None)
            check("resetXformStack: the fixture imported", _kid is not None)
            if _kid is not None:
                bpy.context.scene.frame_set(1)
                _w1 = _kid.matrix_world.translation.copy()
                bpy.context.scene.frame_set(10)
                _w10 = _kid.matrix_world.translation.copy()
                # Red first: this is the defect the repair exists for.
                check(
                    "resetXformStack: Blender's importer lets the ancestor move it",
                    (_w10 - _w1).length > 0.1,
                    f"{list(_w1)} -> {list(_w10)}",
                )
                _n = UsdUtils.honor_reset_xform_stack(_rx_usd, _rx_objs)
                check(
                    "resetXformStack: the repair frees exactly the declaring prims "
                    "(the child AND the nested grandchild, NOT the skeleton-bound mesh)",
                    _n == 2,
                    f"freed {_n}",
                )
                _gkid = next(
                    (o for o in _rx_objs if o.name.startswith("rx_grandchild")), None
                )
                # Its OWN 10-unit offset, converted: -0.1 m on Blender's -Y. Resolving
                # the paths AFTER detaching instead of before would leave this one
                # inheriting the freed child's -0.5 m and landing at -0.6.
                check(
                    "resetXformStack: a NESTED declarer is freed from its freed parent",
                    _gkid is not None
                    and _gkid.parent is None
                    and abs(_gkid.matrix_world.translation.y + 0.1) < 1e-4,
                    str(list(_gkid.matrix_world.translation)) if _gkid else "missing",
                )
                bpy.context.scene.frame_set(1)
                _f1 = _kid.matrix_world.translation.copy()
                bpy.context.scene.frame_set(10)
                _f10 = _kid.matrix_world.translation.copy()
                check(
                    "resetXformStack: after the repair no ancestor motion reaches it",
                    (_f10 - _f1).length < 1e-6,
                    f"{list(_f1)} -> {list(_f10)}",
                )
                # It keeps its OWN offset and gains the stage conversion: 50 along the
                # stage's up axis (Y, 0.01 m/unit) is -0.5 m on Blender's -Y. Not
                # zeroed (dragged to the root) and not left in raw USD units.
                check(
                    "resetXformStack: keeps its own offset, with the stage conversion",
                    abs(_kid.matrix_world.translation.y + 0.5) < 1e-4
                    and abs(_kid.matrix_world.translation.x) < 1e-4,
                    str(list(_kid.matrix_world.translation)),
                )
                check(
                    "resetXformStack: parenting cleared (no STATIC parent-inverse can "
                    "cancel an ANIMATED ancestor)",
                    _kid.parent is None,
                    str(_kid.parent.name if _kid.parent else None),
                )
                _skinned = next(
                    (o for o in _rx_objs if o.name.startswith("rx_skinned")), None
                )
                _arm_mods = [
                    m
                    for m in getattr(_skinned, "modifiers", ())
                    if m.type == "ARMATURE"
                ]
                check(
                    "resetXformStack: the skeleton-bound fixture prim imported bound "
                    "(an Armature modifier)",
                    _skinned is not None and len(_arm_mods) == 1,
                    str([m.type for m in getattr(_skinned, "modifiers", ())]),
                )
                check(
                    "resetXformStack: a skeleton-bound mesh KEEPS its parent (its "
                    "armature places it; freed, it lands the module's motion away)",
                    _skinned is not None and _skinned.parent is not None,
                    str(_skinned.parent.name if _skinned and _skinned.parent else None),
                )
                # Skinning method: Blender binds the skin but never reads the method.
                _methods = ptk.UsdLayers.skinning_methods(_rx_usd)
                check(
                    "skinning_methods: the authored UsdSkel method, by prim path",
                    _methods.get("/rx_root/rx_skelroot/rx_skinned") == "dualQuaternion",
                    str(_methods),
                )
                _switched = MayaSceneImport()._apply_skinning_methods(
                    _rx_usd, {}, _rx_objs
                )
                check(
                    "apply_skinning_methods: a dual-quaternion skin gets the Armature "
                    "modifier's Preserve Volume (Blender's own DQS)",
                    _switched == 1
                    and all(m.use_deform_preserve_volume for m in _arm_mods),
                    f"switched {_switched}",
                )
                check(
                    "apply_skinning_methods: already matched -> nothing switched",
                    MayaSceneImport()._apply_skinning_methods(_rx_usd, {}, _rx_objs)
                    == 0,
                )
        finally:
            for _o in _rx_objs:
                try:
                    bpy.data.objects.remove(_o, do_unlink=True)
                except Exception:  # noqa: BLE001
                    pass
            _rx_shutil.rmtree(_rx_dir, ignore_errors=True)

    # ---- skins: the FBX manifest names each mesh's method; ONE pre-pass per route --
    class _Mod:
        def __init__(self, kind):
            self.type = kind
            self.use_deform_preserve_volume = False

    _dq = SimpleNamespace(name="loomA.001", modifiers=[_Mod("ARMATURE")])
    _lin = SimpleNamespace(name="loomB", modifiers=[_Mod("ARMATURE"), _Mod("SUBSURF")])
    _plain = SimpleNamespace(name="wall", modifiers=[])
    _skins = {
        "loomA": "dualQuaternion",
        "loomB": "classicLinear",
        "wall": "dualQuaternion",
    }
    _n_fbx = MayaSceneImport()._apply_skinning_methods(
        "x.fbx", {MayaSceneImport.SKINS_SECTION: _skins}, [_dq, _lin, _plain]
    )
    check(
        "skins manifest (FBX): dual quaternion -> Preserve Volume, through the .001 "
        "rename; classic stays linear; an unskinned object is left alone",
        _n_fbx == 1
        and _dq.modifiers[0].use_deform_preserve_volume is True
        and _lin.modifiers[0].use_deform_preserve_volume is False
        and _lin.modifiers[1].use_deform_preserve_volume is False,
        f"switched {_n_fbx}",
    )
    check(
        "skins manifest (FBX): no section -> nothing switched",
        MayaSceneImport()._apply_skinning_methods("x.fbx", {}, [_dq]) == 0,
    )
    _fbx_src = _template_text(MayaSceneImport._template("fbx"))
    _usd_src = _template_text(MayaSceneImport._template("usd"))
    check(
        "skins: both routes run the pre-pass BEFORE their export reads the scene, "
        "the FBX route rooting the skeleton at the top level (its importer places a "
        "skinned mesh from the armature node's LOCAL bind matrix), the USD route on "
        "the mesh's own parent chain (its importer keeps the mesh transform literal)",
        _fbx_src.index('_export_ready_skins(cmds, frames, "world")')
        < _fbx_src.index("FBXExport -f")
        and _usd_src.index('"ancestor",')
        < _usd_src.index("export_usd(cmds, frame_range)")
        and _usd_src.index("_export_ready_skins(") < _usd_src.index('"ancestor",'),
    )
    check(
        "skins: the FBX template writes the engine's manifest section",
        '"' + MayaSceneImport.SKINS_SECTION + '": skins or {}' in _fbx_src
        and "def skinning_methods" in _fbx_src
        and "skins=skins" in _fbx_src,
    )

    # ---- bones: the flatten's record puts the skeleton back at the chain's scale --
    # Both carriers infer a bone length from the distance to its children, so the
    # flat skeleton a portable skin needs arrives drawn at the ROOT's spread:
    # measured on production looms, 2.49 m and 0.62 m bones on joints 0.89 cm apart.
    import bpy as _bpy_bone
    from mathutils import Vector
    from blendertk.rig_utils import _rig_utils

    _bpy_bone.ops.wm.read_factory_settings(use_empty=True)
    _ad = _bpy_bone.data.armatures.new("loom")
    _arm = _bpy_bone.data.objects.new("loom", _ad)
    _bpy_bone.context.collection.objects.link(_arm)
    _bpy_bone.context.view_layer.objects.active = _arm
    _bpy_bone.ops.object.mode_set(mode="EDIT")
    _root = _ad.edit_bones.new("root")  # the synthetic root, 2.4 m away
    _root.head, _root.tail = (0, 0, 0), (0, 2.4, 0)
    for _i in range(4):  # the chain, flat, 1 cm apart
        _b = _ad.edit_bones.new("j%d" % _i)
        _b.head = (2.40 + _i * 0.01, 0, 0)
        _b.tail = (2.40 + _i * 0.01, 0.6, 0)  # the length the importer guessed
        _b.parent = _root
    _bpy_bone.ops.object.mode_set(mode="OBJECT")
    _before = {b.name: round(b.length, 4) for b in _ad.bones}
    _sized = MayaSceneImport()._apply_bone_lengths(
        {MayaSceneImport.BONES_SECTION: {"j1": "j0", "j2": "j1", "j3": "j2"}}, [_arm]
    )
    _after = {b.name: round(b.length, 4) for b in _ad.bones}
    check(
        "bones manifest: each bone gets the distance to its recorded child, the "
        "chain's leaf inherits its parent's, and the synthetic root the mean -- "
        "not the 2.4 m / 0.6 m spread the carrier guessed",
        _sized == 5
        and _before == {"root": 2.4, "j0": 0.6, "j1": 0.6, "j2": 0.6, "j3": 0.6}
        and _after == {"root": 0.01, "j0": 0.01, "j1": 0.01, "j2": 0.01, "j3": 0.01},
        f"{_before} -> {_after}",
    )
    check(
        "bones manifest: no section -> nothing resized",
        MayaSceneImport()._apply_bone_lengths({}, [_arm]) == 0,
    )
    # A referenced rig's joints are namespaced; both carriers rewrite the colon.
    _bpy_bone.ops.object.mode_set(mode="EDIT")
    for _old, _new in (("j0", "ns_j0"), ("j1", "ns_j1")):
        _ad.edit_bones[_old].name = _new
    _bpy_bone.ops.object.mode_set(mode="OBJECT")
    _rig_utils.RigUtils.set_bone_lengths(_arm, {"ns_j0": 0.5})  # something to undo
    _ns = MayaSceneImport()._apply_bone_lengths(
        {MayaSceneImport.BONES_SECTION: {"ns:j1": "ns:j0"}}, [_arm]
    )
    check(
        "bones manifest: a namespaced joint matches the bone USD renamed",
        _ns and round(_ad.bones["ns_j0"].length, 4) == 0.01,
        f"{_ns} resized, ns_j0 {_ad.bones['ns_j0'].length}",
    )
    # Off an FBX the colon survives in the bone name: the same record finds it.
    _bpy_bone.ops.object.mode_set(mode="EDIT")
    for _old, _new in (("ns_j0", "ns:j0"), ("ns_j1", "ns:j1")):
        _ad.edit_bones[_old].name = _new
    _bpy_bone.ops.object.mode_set(mode="OBJECT")
    _rig_utils.RigUtils.set_bone_lengths(_arm, {"ns:j0": 0.5})  # something to undo
    _ns_fbx = MayaSceneImport()._apply_bone_lengths(
        {MayaSceneImport.BONES_SECTION: {"ns:j1": "ns:j0"}}, [_arm]
    )
    check(
        "bones manifest: a namespaced joint matches the bone FBX kept the colon in",
        _ns_fbx and round(_ad.bones["ns:j0"].length, 4) == 0.01,
        f"{_ns_fbx} resized, ns:j0 {_ad.bones['ns:j0'].length}",
    )

    # ---- the synthetic root bone is placed HERE, where it cannot move a skin -----
    # mayaUsd derives bindTransforms from the skinCluster's bindPreMatrix, so the
    # flatten's root -- which influences nothing -- has no bind and goes out as
    # IDENTITY: its bone lands at the WORLD ORIGIN, 2.5 m from its own skin on a
    # production module. Giving it a bind Maya-side (a zero-weight influence) is
    # deformation-neutral in Maya but makes mayaUsd prune it from the MESH's
    # skel:joints while keeping it in the skeleton's, and the pull then missed Maya
    # by 380 mm. A bone nothing is weighted to cannot affect a deform, so it is moved
    # on this side instead.
    _bpy_bone.ops.object.mode_set(mode="EDIT")
    for _old, _new in (("ns:j0", "j0"), ("ns:j1", "j1")):
        _ad.edit_bones[_old].name = _new
    _bpy_bone.ops.object.mode_set(mode="OBJECT")
    _skin = _bpy_bone.data.meshes.new("loomGeo")
    _skin.from_pydata([(2.40, 0.0, 0.0), (2.43, 0.0, 0.0)], [], [])
    _skin.update()
    _geo = _bpy_bone.data.objects.new("loomGeo", _skin)
    _bpy_bone.context.collection.objects.link(_geo)
    _geo.vertex_groups.new(name="j0").add([0], 1.0, "REPLACE")
    _geo.vertex_groups.new(name="j3").add([1], 1.0, "REPLACE")
    _geo.modifiers.new("Armature", "ARMATURE").object = _arm
    for _i in range(4):
        _pb = _arm.pose.bones["j%d" % _i]
        _pb.rotation_mode = "XYZ"
        _pb.rotation_euler = (0.3 + _i * 0.1, -0.2, 0.5)

    def _skin_points():
        _dg = _bpy_bone.context.evaluated_depsgraph_get()
        _dg.update()
        _ev = _geo.evaluated_get(_dg)
        _m = _ev.to_mesh()
        _out = [Vector(v.co) for v in _m.vertices]
        _ev.to_mesh_clear()
        return _out

    _skin_was = _skin_points()
    _root_was = Vector(_ad.bones["root"].head_local)
    _placed = MayaSceneImport()._place_skeleton_roots([_arm, _geo])
    _centre = (
        sum((Vector(_ad.bones["j%d" % _i].head_local) for _i in range(4)), Vector())
        / 4.0
    )
    _skin_drift = max((a - b).length for a, b in zip(_skin_was, _skin_points()))
    check(
        "skeleton root: the unweighted root bone moves to the centre of the bones "
        "it anchors, instead of sitting at the world origin",
        _placed == 1
        and (Vector(_ad.bones["root"].head_local) - _centre).length < 1e-6
        and (_root_was - _centre).length > 1.0,
        f"{_root_was} -> {_ad.bones['root'].head_local} (want {_centre})",
    )
    check(
        "skeleton root: moving it does not move the skin (nothing is weighted to it)",
        _skin_drift == 0.0,
        f"skin moved {_skin_drift:.3e} m",
    )
    check(
        "skeleton root: the whole bone translates -- length and direction keep",
        round(_ad.bones["root"].length, 4) == 0.01,
        f"{_ad.bones['root'].length}",
    )
    check(
        "skeleton root: already placed -> idempotent, nothing rewritten",
        MayaSceneImport()._place_skeleton_roots([_arm, _geo]) == 0,
    )
    # The guarantee is "nothing is weighted to it" -- so a root that IS a vertex
    # group is left alone, weights zero or not.
    _geo.vertex_groups.new(name="root")
    check(
        "skeleton root: a root ANY mesh has a vertex group for is never moved",
        MayaSceneImport()._place_skeleton_roots([_arm, _geo]) == 0,
    )
    _geo.vertex_groups.remove(_geo.vertex_groups["root"])
    # An authored rig has many top-level bones; only the flatten's single root is ours.
    _bpy_bone.ops.object.mode_set(mode="EDIT")
    _loose = _ad.edit_bones.new("loose")
    _loose.head, _loose.tail = (9, 9, 9), (9, 9.1, 9)
    _bpy_bone.ops.object.mode_set(mode="OBJECT")
    check(
        "skeleton root: an armature with two parentless bones is left alone",
        MayaSceneImport()._place_skeleton_roots([_arm, _geo]) == 0,
    )
    _bpy_bone.ops.object.mode_set(mode="EDIT")
    _ad.edit_bones.remove(_ad.edit_bones["loose"])
    _bpy_bone.ops.object.mode_set(mode="OBJECT")
    check(
        "skeleton root: an armature that deforms nothing is left alone (a rig's "
        "proxy joints arrive as one, unweighted and with a single root)",
        MayaSceneImport()._place_skeleton_roots([_arm]) == 0,
    )
    # An authored CHAIN has the same one root and no weights; only the flatten's
    # shape -- every other bone a direct child of the root -- may be touched.
    _bpy_bone.ops.object.mode_set(mode="EDIT")
    _ad.edit_bones["j1"].parent = _ad.edit_bones["j0"]
    _bpy_bone.ops.object.mode_set(mode="OBJECT")
    _chain_head = Vector(_ad.bones["root"].head_local)
    check(
        "skeleton root: a nested (authored) chain keeps the shape its author gave it",
        MayaSceneImport()._place_skeleton_roots([_arm, _geo]) == 0
        and Vector(_ad.bones["root"].head_local) == _chain_head,
    )
    check(
        "bones: both templates write the engine's manifest section from the "
        "pre-pass's record",
        '"' + MayaSceneImport.BONES_SECTION + '": bones or {}' in _fbx_src
        and '"' + MayaSceneImport.BONES_SECTION + '": bones or {}' in _usd_src
        and "bones = _export_ready_skins(" in _fbx_src
        and "bones = _export_ready_skins(" in _usd_src,
    )

    # Bake template: source-generalized (a USD intermediate imports natively, so
    # main() bypasses the texture/visibility replays -- but a sidecar DOES exist
    # beside a USD; it carries the instance grouping, replayed by apply_instances).
    check(
        "bake template: source token generalized (SRC_FILE, no SRC_FBX)",
        "__" + "SRC_FILE" + "__" in bake_txt and "SRC_FBX" not in bake_txt,
    )
    check(
        "import_payload: a USD payload imports natively (UsdUtils branch on the extension)",
        "UsdUtils.import_scene(src" in import_src and "USD_EXTENSIONS" in import_src,
    )
    bs_usd = eng.render_bake_script(r"C:\cache\conv.usd", r"C:\cache\conv.blend")
    _ok_bs = True
    try:
        compile(bs_usd, "bake_rendered.py", "exec")
    except SyntaxError:
        _ok_bs = False
    check(
        "bake render: .usd source substitutes + compiles",
        "C:/cache/conv.usd" in bs_usd and _ok_bs,
    )
    def _stub_blend(artifact, script_text):
        """What the bake template saves, as far as the parent reads it back: a
        .blend carrying the rendered BAKE_INFO as its bake record (placeholder
        bytes where no bpy can write one)."""
        import ast as _ast_stub
        import re as _re_stub

        found = _re_stub.search(r"^BAKE_INFO = (.*)$", script_text, _re_stub.M)
        info = _ast_stub.literal_eval(found.group(1)) if found else {}
        try:
            import bpy as _bpy_stub
        except ImportError:
            with open(artifact, "wb") as fh:
                fh.write(b"blend-bytes")
            return
        record = MayaSceneImport._write_bake_record(info)
        try:
            _bpy_stub.data.libraries.write(artifact, {record}, fake_user=True)
        finally:
            _bpy_stub.data.texts.remove(record)

    try:
        import bpy as _bpy_probe  # noqa: F401

        _HAVE_BPY_STUB = True
    except ImportError:
        _HAVE_BPY_STUB = False

    # Bakes are project files (2026-10-13): every stubbed bake below goes in this
    # test's own project, never temp and never a real one.
    _bake_proj = tempfile.mkdtemp(prefix="btk_bake_proj_")
    from blendertk.env_utils.maya_bridge import _scene_import as _si_bake

    # bake_scene orchestration: the default route's intermediate is a .usd.
    _bake_cap = {}

    class BakeCapture(MayaSceneImport):
        @staticmethod
        def _run_script(
            app_exe, script_text, *, artifact, timeout, env=None, on_output=None
        ):
            with open(artifact, "wb") as fh:
                fh.write(b"conv-bytes")
            return ptk.ScriptRunResult(artifact, 0, "stub", 0.1, "stub.py")

        @staticmethod
        def _run_bake_script(
            app_exe, script_text, *, artifact, timeout, env=None, on_output=None
        ):
            _bake_cap["script"] = script_text
            _bake_cap["runs"] = _bake_cap.get("runs", 0) + 1
            _stub_blend(artifact, script_text)
            return ptk.ScriptRunResult(artifact, 0, "stub", 0.1, "stub.py")

        def require_mayapy(self):
            return "stub_mayapy"

        def require_blender(self):
            return "stub_blender"

    src_usdbake = os.path.join(tempfile.gettempdir(), "btk_usdbake_src.ma")
    with open(src_usdbake, "w") as f:
        f.write("//Maya ASCII scene\n")
    baked_path = None
    try:
        baked_path = BakeCapture().bake_scene(
            src_usdbake, use_cache=False, project=_bake_proj
        )
        # Judge the SUBSTITUTED source line, not the template text (which always
        # contains ".usd" in its extension table) -- the default route is FBX.
        _src_line = next(
            (
                line
                for line in _bake_cap.get("script", "").splitlines()
                if line.startswith("SRC_FILE")
            ),
            "",
        )
        check(
            "bake_scene: default route bakes from an .fbx intermediate",
            _src_line.rstrip().endswith('.fbx"'),
            _src_line,
        )
        check("bake_scene: returns the .blend path", baked_path.endswith(".blend"))
        check(
            "bake_scene: the bake is a project file in <project>/cache/bridge, not temp",
            ptk.FileUtils.is_under(
                baked_path, os.path.join(_bake_proj, "cache", "bridge")
            )
            and os.path.basename(baked_path).startswith("btk_bake_cache_btk_usdbake_src_"),
            baked_path,
        )
        check(
            "bake_scene: an uncached bake leaves no scratch behind",
            not any(
                os.path.isfile(os.path.join(d, f))
                for d in [os.path.join(ptk.TempArtifacts.root(), "btk_bake")]
                if os.path.isdir(d)
                for f in os.listdir(d)
                if f.endswith(".blend")
            ),
        )
    finally:
        os.remove(src_usdbake)
    # The cached bake is keyed on the manifest it applies: a payload can land before
    # its sidecar (a synced drive), and a bake cached in that window replayed the
    # sidecar-less scene after the sidecar arrived.
    _key_tmp = ptk.TempArtifacts("btk_bake_key_test", policy="scoped")
    _key_src = os.path.join(_bake_proj, "scenes", "shots.fbx")
    os.makedirs(os.path.dirname(_key_src), exist_ok=True)
    _key_baked = []
    try:
        with open(_key_src, "wb") as fh:
            fh.write(b"fbx-bytes")
        _key_runs = []
        for _with_sidecar in (False, False, True):
            if _with_sidecar:
                ptk.HandoffManifest({"machinery": {"|ctrl": "control"}}).write(
                    ptk.HandoffManifest.path_for(_key_src)
                )
            _bake_cap.clear()
            _key_baked.append(
                BakeCapture().bake_scene(_key_src, use_cache=True, project=_bake_proj)
            )
            _key_runs.append("script" in _bake_cap)
        if _HAVE_BPY_STUB:
            check(
                "bake_scene: a sidecar arriving after a cached bake bakes again",
                _key_runs == [True, False, True],
                f"baked per call: {_key_runs}",
            )
            check(
                "bake_scene: a re-bake REPLACES the one slot of its source",
                len(set(_key_baked)) == 1
                and [
                    f
                    for f in os.listdir(os.path.join(_bake_proj, "cache", "bridge"))
                    if f.startswith("btk_bake_cache_shots_")
                ]
                == [os.path.basename(_key_baked[0])],
                str(_key_baked),
            )
            check(
                "bake_scene: the bake records its source (relative) and key inside",
                MayaSceneImport.bake_info(_key_baked[0]).get(_si_bake.BAKE_INFO_SOURCE)
                == "../../scenes/shots.fbx"
                and bool(
                    MayaSceneImport.bake_info(_key_baked[0]).get(
                        _si_bake.BAKE_INFO_KEY
                    )
                )
                and os.path.normcase(MayaSceneImport.bake_source(_key_baked[0]) or "")
                == os.path.normcase(os.path.normpath(_key_src))
                and not os.path.exists(_key_baked[0] + _si_bake.BAKE_SOURCE_SUFFIX),
                str(MayaSceneImport.bake_info(_key_baked[0])),
            )
            # An upgrade that changes nothing about bakes keeps them; a bump of
            # the bake format re-bakes.
            _eng = _si_bake.__file__
            _st = os.stat(_eng)
            _bake_cap.clear()
            try:
                os.utime(_eng, ns=(_st.st_atime_ns, _st.st_mtime_ns + 10**9))
                BakeCapture().bake_scene(_key_src, use_cache=True, project=_bake_proj)
            finally:
                os.utime(_eng, ns=(_st.st_atime_ns, _st.st_mtime_ns))
            _after_upgrade = "script" in _bake_cap
            _orig_format = _si_bake._BAKE_FORMAT
            _si_bake._BAKE_FORMAT = _orig_format + 1
            _bake_cap.clear()
            try:
                BakeCapture().bake_scene(_key_src, use_cache=True, project=_bake_proj)
            finally:
                _si_bake._BAKE_FORMAT = _orig_format
            check(
                "bake key: an engine upgrade keeps the bake, a format bump re-bakes",
                not _after_upgrade and "script" in _bake_cap,
                f"upgrade re-baked={_after_upgrade}",
            )
            # Purge: a bake no .blend in the project names goes; a named one stays.
            _other = os.path.join(_bake_proj, "scenes", "props.fbx")
            with open(_other, "wb") as fh:
                fh.write(b"fbx")
            _unused = BakeCapture().bake_scene(_other, project=_bake_proj)
            with open(os.path.join(_bake_proj, "scenes", "host.blend"), "wb") as fh:
                fh.write(
                    b"BLENDER-v405RENDH\x00\x00"
                    + b"//../cache/bridge/"
                    + os.path.basename(_key_baked[0]).encode("ascii")
                    + b"\x00"
                )
            _purged = MayaSceneImport().purge_unused_bakes(_bake_proj)
            check(
                "purge_unused_bakes removes the bakes no file references, keeps the rest",
                os.path.basename(_unused) in [os.path.basename(p) for p in _purged]
                and not os.path.exists(_unused)
                and os.path.isfile(_key_baked[0]),
                str(_purged),
            )
    finally:
        _key_sidecar = ptk.HandoffManifest.path_for(_key_src)
        if os.path.exists(_key_sidecar):
            os.remove(_key_sidecar)
        _key_tmp.cleanup()
    # The point stream an IMPORT copies into the project is per payload
    # version (a later import or the bake must not overwrite what an open
    # scene still reads), yet named for the source's slot, so it is kept and
    # purged with that bake.
    _st_src = os.path.join(_bake_proj, "scenes", "rig.ma")
    _st_bake = MayaSceneImport._stream_home(_st_src, _bake_proj)
    _st_imp = MayaSceneImport._stream_home(_st_src, _bake_proj, version="0a1b2c3d")
    _st_names = MayaSceneImport._bakes().name_pattern
    _st_key = ptk.BakeCache.slot_key(_st_src, _bake_proj)
    check(
        "an import's stream is <slot>.<version>.usd: apart from the bake's, "
        "grouped with its slot",
        os.path.basename(_st_imp).endswith(".0a1b2c3d.usd")
        and os.path.normcase(_st_imp) != os.path.normcase(_st_bake)
        and _st_names.match(os.path.basename(_st_imp)).group(1) == _st_key
        and _st_names.match(os.path.basename(_st_bake)).group(1) == _st_key,
        f"{_st_imp} / {_st_bake}",
    )
    from unittest import mock as _st_mock

    from blendertk.node_utils.data_nodes import DataNodes as _StNodes

    with ptk.TempArtifacts("btk_stream_home", policy="scoped") as _st_tmp:
        _st_homes = []
        for _st_text in ("one", "another", "one"):
            _st_payload = _st_tmp.path(extension=".usd")
            with open(_st_payload, "w") as _st_fh:
                _st_fh.write(_st_text)
            _st_homes.append([])
            for _st_root in (_bake_proj, None):
                with _st_mock.patch.object(_StNodes, "scene_project_root", return_value=_st_root):
                    _st_homes[-1].append(MayaSceneImport.import_stream_home(_st_src, _st_payload))
    check(
        "an import's stream home is the payload's own, in the open file's project, "
        "and none without one",
        len({h[0] for h in _st_homes}) >= 2
        and all(_st_names.match(os.path.basename(h[0])).group(1) == _st_key for h in _st_homes)
        and [h[1] for h in _st_homes] == [None] * 3,
        f"{_st_homes}",
    )
    check(
        "import_scene asks for that home",
        "stream_home=self.import_stream_home(src, out_path)"
        in _inspect.getsource(MayaSceneImport.import_scene),
    )
    # A bake made before 2026-10-13 still maps back through its sidecar.
    _legacy = os.path.join(_bake_proj, "maya_bake_btk_cache_abc.blend")
    open(_legacy, "wb").close()
    with open(_legacy + _si_bake.BAKE_SOURCE_SUFFIX, "w") as fh:
        fh.write('{"source": "C:/proj/a.ma"}')
    check(
        "bake_source: a legacy .source.json still maps an old bake back",
        MayaSceneImport.bake_source(_legacy) == "C:/proj/a.ma",
    )
    # No project at all: refuse rather than write a bake to temp.
    from blendertk.node_utils.data_nodes import DataNodes as _DNBake

    _orig_spr = _DNBake.__dict__["scene_project_root"]
    _DNBake.scene_project_root = staticmethod(lambda: None)
    _bake_cap.clear()
    try:
        BakeCapture().bake_scene(_key_src)
        check("bake_scene: no project refuses (nothing goes to temp)", False)
    except RuntimeError:
        check(
            "bake_scene: no project refuses (nothing goes to temp)",
            "script" not in _bake_cap,
        )
    finally:
        _DNBake.scene_project_root = _orig_spr
    # rig_mode applies to BOTH routes (schema 15.1): the same helper surfaces it
    # into the cache key and render context from import_scene AND bake_scene,
    # and the old FBX-only gating of the alias is gone.
    _is_src = _inspect.getsource(MayaSceneImport.import_scene)
    _bs_src = _inspect.getsource(MayaSceneImport.bake_scene)
    check(
        "both routes surface rig_mode through ONE helper (no FBX-only gating)",
        "self._rig_mode_opts(script_opts, rig_mode)" in _is_src
        and "self._rig_mode_opts(script_opts, rig_mode)" in _bs_src
        and 'script_opts["smart_bake"]' not in _is_src + _bs_src,
    )

    # ---- discovery / derivation ----------------------------------------------
    check(
        "mayapy derivation swaps the basename",
        MayaSceneImport.mayapy_from_maya_exe("X:/nowhere/bin/maya.exe") is None,
    )  # nonexistent -> None

    # Regression (caught live): the install scan returns 'maya.EXE' (uppercase) —
    # the suffix check must be case-insensitive or derivation silently fails.
    fake_bin = tempfile.mkdtemp(prefix="btk_fake_maya_bin_")
    open(os.path.join(fake_bin, "mayapy.exe"), "w").close()
    try:
        derived = MayaSceneImport.mayapy_from_maya_exe(
            os.path.join(fake_bin, "maya.EXE")
        )
        check(
            "mayapy derivation is suffix-case-insensitive",
            derived is not None and derived.endswith("mayapy.exe"),
            str(derived),
        )
    finally:
        import shutil

        shutil.rmtree(fake_bin, ignore_errors=True)
    check(
        "engine reuses the bridge AppSpec (no raise; None or str)",
        MayaSceneImport().maya_path is None
        or isinstance(MayaSceneImport().maya_path, str),
    )
    check(
        "explicit maya_path wins",
        MayaSceneImport("Y:/maya.exe").maya_path == "Y:/maya.exe",
    )

    # require_mayapy: fake maya.exe -> no mayapy beside it -> the error must name
    # the exe it derived from (NOT claim Maya itself wasn't found).
    try:
        eng.require_mayapy()
        check("require_mayapy raises naming the derivation source", False)
    except FileNotFoundError as e:
        check(
            "require_mayapy raises naming the derivation source",
            "mayapy" in str(e) and "X:/fake/bin/maya.exe" in str(e),
            str(e),
        )

    # ---- input validation ----------------------------------------------------
    try:
        eng.convert("no_such_scene.ma", "out.fbx")
        check("convert: missing scene raises", False)
    except FileNotFoundError:
        check("convert: missing scene raises", True)

    bad = os.path.join(tempfile.gettempdir(), "btk_scene_import_bad.fbx")
    open(bad, "w").close()
    try:
        eng.convert(bad, "out.fbx")
        check("convert: non-.ma/.mb raises", False)
    except ValueError:
        check("convert: non-.ma/.mb raises", True)
    finally:
        os.remove(bad)

    # ---- orchestration (mayapy run + bpy import + material rebuild stubbed) ----
    from types import SimpleNamespace

    src = os.path.join(tempfile.gettempdir(), "btk_scene_import_src.ma")
    with open(src, "w") as f:
        f.write("//Maya ASCII scene\n")
    tex = os.path.join(tempfile.gettempdir(), "btk_scene_import_BaseColor.png")
    with open(tex, "wb") as f:
        f.write(b"png-bytes")

    calls = {}

    class StubbedImport(MayaSceneImport):
        @staticmethod
        def _run_script(
            app_exe, script_text, *, artifact, timeout, env=None, on_output=None
        ):
            calls["ran"] = True
            calls["runs"] = calls.get("runs", 0) + 1
            calls["env"] = env
            with open(artifact, "wb") as fh:  # the Maya side "produces" the FBX
                fh.write(b"fbx-bytes")
            import json

            with open(artifact + ".manifest.json", "w") as mf:  # ...and the sidecar
                json.dump(
                    {
                        "version": ptk.HandoffManifest.VERSION,
                        "materials": [
                            # slot-swap primary path (carrier_material matches a slot)
                            {
                                "name": "M_test",
                                "family": "pbr",
                                "maps": [],
                                "files": [tex],
                                "objects": ["objA"],
                                "carrier_material": "M_test_fbxsafe",
                            },
                            # object-level fallback (no slot carries this name)
                            {
                                "name": "M_fb",
                                "family": "pbr",
                                "maps": [],
                                "files": [tex],
                                "objects": ["objB"],
                                "carrier_material": "M_renamed_by_importer",
                            },
                            {
                                "name": "M_gone",
                                "family": "pbr",
                                "maps": [],
                                "files": ["X:/missing.png"],
                                "objects": ["objB"],
                                "carrier_material": "M_gone_fbxsafe",
                            },  # all files gone -> skipped
                        ],
                    },
                    mf,
                )
            return ptk.ScriptRunResult(artifact, 0, "stub", 0.1, "stub.py")

        def require_mayapy(self):
            return "stub_mayapy"

    import blendertk.env_utils.fbx_utils as fbx_utils
    import blendertk.mat_utils._mat_utils as mat_utils

    orig_import = fbx_utils.FbxUtils.import_fbx
    orig_create = mat_utils.MatUtils.create_pbr_material
    orig_assign = mat_utils.MatUtils.assign_mat

    # objA carries the translated phong in ONE of two slots (multi-material mesh);
    # the swap must touch only that slot. objB's slot has an unrelated material.
    slot_stingray = SimpleNamespace(material=SimpleNamespace(name="M_test_fbxsafe.001"))
    slot_other = SimpleNamespace(material=SimpleNamespace(name="untranslated_phong"))
    obj_a = SimpleNamespace(name="objA", material_slots=[slot_stingray, slot_other])
    obj_b = SimpleNamespace(
        name="objB.001",
        material_slots=[SimpleNamespace(material=SimpleNamespace(name="other"))],
    )

    def fake_import(filepath, **opts):
        calls["fbx"] = filepath
        calls["opts"] = opts
        return [obj_a, obj_b]

    def fake_create(files, name=None, **kw):
        calls.setdefault("created", []).append((tuple(files), name))
        return SimpleNamespace(name=name)

    def fake_assign(objects, material):
        calls["assigned"] = (list(objects), material.name)

    fbx_utils.FbxUtils.import_fbx = staticmethod(fake_import)
    mat_utils.MatUtils.create_pbr_material = fake_create
    mat_utils.MatUtils.assign_mat = fake_assign
    try:
        # scene_settings=False: adoption needs a live scene (bpy); it is covered in
        # the bpy section, and this orchestration also runs under the .venv.
        result = StubbedImport().import_scene(
            src,
            via="fbx",
            use_cache=False,
            fbx_options={"use_anim": False},
            scene_settings=False,
        )
        check("import_scene returns the imported objects", result == [obj_a, obj_b])
        check(
            "conversion mayapy runs with the fast-startup env",
            all(
                calls["env"].get(k) == "1"
                for k in (
                    "MAYA_SKIP_USERSETUP_PY",
                    "MAYA_DISABLE_CIP",
                    "MAYA_DISABLE_CER",
                )
            ),
        )
        check(
            "conversion ran and produced the payload the import consumed",
            calls.get("ran") and calls["fbx"].endswith(".fbx"),
        )
        from blendertk.env_utils.maya_bridge._scene_import import FBX_IMPORT_OPTIONS

        check(
            "fbx_options forwarded over the shared FBX_IMPORT_OPTIONS",
            {k: v for k, v in calls["opts"].items() if k != "channels"}
            == dict(FBX_IMPORT_OPTIONS, use_anim=False),
            str(calls["opts"]),
        )
        check(
            "manifest: materials rebuilt from texture files (missing-file entry skipped)",
            calls.get("created") == [((tex,), "M_test"), ((tex,), "M_fb")],
            f"{calls.get('created')}",
        )
        check(
            "manifest: slot-level swap hit only the matching slot",
            slot_stingray.material.name == "M_test"
            and slot_other.material.name == "untranslated_phong",
        )
        check(
            "manifest: object-level fallback when no slot matches",
            calls.get("assigned") == ([obj_b], "M_fb"),
        )
        # The USD route replays by material IDENTITY only: its bindings are
        # exact per prim path, and a short-name fallback lands the wrong set's
        # textures on a scene carrying one leaf name under two hierarchies.
        import json as _json_ident

        _ident_manifest = os.path.join(tempfile.gettempdir(), "btk_ident.manifest.json")
        with open(_ident_manifest, "w", encoding="utf-8") as _mf:
            _json_ident.dump(
                {
                    "materials": [
                        {
                            "name": "M_fb2",
                            "family": "pbr",
                            "maps": [],
                            "files": [tex],
                            "objects": ["objB"],
                            "carrier_material": "M_not_on_any_slot",
                        }
                    ]
                },
                _mf,
            )
        calls.pop("assigned", None)
        MayaSceneImport()._apply_texture_manifest(
            _ident_manifest, [obj_a, obj_b], object_fallback=False
        )
        check(
            "manifest: object_fallback=False never assigns by short object name",
            calls.get("assigned") is None,
            str(calls.get("assigned")),
        )
        os.remove(_ident_manifest)
        check("intermediate FBX removed on success", not os.path.exists(calls["fbx"]))
        check(
            "manifest sidecar removed on success",
            not os.path.exists(calls["fbx"] + ".manifest.json"),
        )

        # conversion cache: identical scene + options -> the second import must
        # NOT relaunch Maya; use_cache=False must force a fresh conversion.
        import glob as _glob

        _cache_glob = os.path.join(tempfile.gettempdir(), "maya_to_btk_cache_*")
        _caches_before = set(_glob.glob(_cache_glob))
        runs_before = calls["runs"]
        StubbedImport().import_scene(
            src, via="fbx", fbx_options={"use_anim": False}, scene_settings=False
        )
        StubbedImport().import_scene(
            src, via="fbx", fbx_options={"use_anim": False}, scene_settings=False
        )
        check(
            "conversion cache: second identical import skips the Maya run",
            calls["runs"] == runs_before + 1,
            f"runs={calls['runs']}",
        )
        StubbedImport().import_scene(
            src,
            via="fbx",
            use_cache=False,
            fbx_options={"use_anim": False},
            scene_settings=False,
        )
        check(
            "use_cache=False forces a fresh conversion",
            calls["runs"] == runs_before + 2,
            f"runs={calls['runs']}",
        )
        # Only the entries THIS test promoted: outside the runner's sandbox the cache
        # store is the real temp dir, and a blanket glob deleted a production
        # scene's cached conversion (2026-09-15).
        for stale in set(_glob.glob(_cache_glob)) - _caches_before:
            os.remove(stale)

        # failure path: import blows up -> intermediate FBX kept for debugging
        def broken_import(filepath, **opts):
            calls["kept"] = filepath
            raise RuntimeError("import boom")

        fbx_utils.FbxUtils.import_fbx = staticmethod(broken_import)
        try:
            StubbedImport().import_scene(
                src, via="fbx", use_cache=False, scene_settings=False
            )
            check("failure propagates", False)
        except RuntimeError:
            check("failure propagates", True)
        check("intermediate FBX kept on failure", os.path.exists(calls["kept"]))
        os.remove(calls["kept"])
        os.remove(calls["kept"] + ".manifest.json")
    finally:
        fbx_utils.FbxUtils.import_fbx = orig_import
        mat_utils.MatUtils.create_pbr_material = orig_create
        mat_utils.MatUtils.assign_mat = orig_assign
        os.remove(src)
        os.remove(tex)

    # ---- import_payload: progress, cancellation, level validation --------------
    import json as _json_pl
    import shutil as _shutil_pl

    import blendertk.env_utils.fbx_utils as _fbx_pl
    from blendertk.env_utils.maya_bridge._scene_import import (
        FBX_IMPORT_OPTIONS as _FBX_OPTS,
    )

    _pl_dir = tempfile.mkdtemp(prefix="btk_payload_")
    _pl_fbx = os.path.join(_pl_dir, "payload.fbx")
    with open(_pl_fbx, "wb") as fh:
        fh.write(b"fbx-bytes")
    with open(_pl_fbx + ".manifest.json", "w", encoding="utf-8") as fh:
        _json_pl.dump({"version": ptk.HandoffManifest.VERSION, "transforms": {"grp": "group"}}, fh)
    _pl_seen = {}

    def _pl_import(filepath, **opts):
        _pl_seen["opts"] = opts
        return []

    _pl_orig = _fbx_pl.FbxUtils.import_fbx
    _fbx_pl.FbxUtils.import_fbx = staticmethod(_pl_import)
    try:
        _reports = []
        MayaSceneImport().import_payload(
            _pl_fbx,
            reduce_keys=False,
            progress=lambda d, t, m: _reports.append((d, t, m)),
        )
        check(
            "import_payload: progress before every step and once at the end",
            [m for _, _, m in _reports]
            == ["Importing the FBX", "Tagging groups and locators", "Imported"]
            and [d for d, _, _ in _reports] == [0, 1, 2]
            and all(t == 2 for _, t, _ in _reports),
            str(_reports),
        )
        # A damaged sidecar costs the sections, never the landed payload: the
        # plan admits nothing section-driven and the import still completes,
        # with one warning naming the file (mirror of mayatk's).
        with open(_pl_fbx + ".manifest.json", "w", encoding="utf-8") as fh:
            fh.write("{not json")
        _reports_bad = []
        _warned = []
        _engine_bad = MayaSceneImport()
        _engine_bad.logger.warning = lambda msg, *a, **k: _warned.append(str(msg))
        try:
            _engine_bad.import_payload(
                _pl_fbx,
                reduce_keys=False,
                progress=lambda d, t, m: _reports_bad.append((d, t, m)),
            )
        finally:
            # The class's one logger: left replaced, every later warning of
            # this suite went to this list and no handler saw it.
            del _engine_bad.logger.warning
        check(
            "import_payload: an unreadable sidecar warns once and still imports",
            [m for _, _, m in _reports_bad] == ["Importing the FBX", "Imported"]
            and any("Unreadable manifest" in w for w in _warned),
            str(_reports_bad) + " | " + str(_warned),
        )
        # A USD flattens its instancing and its sidecar replays it, so there a
        # damaged sidecar is refused before anything lands, as a missing one is
        # (mirror of mayatk's). It warned and landed the USD flat.
        _pl_usd = os.path.join(_pl_dir, "payload_damaged.usda")
        with open(_pl_usd, "w", encoding="utf-8") as fh:
            fh.write("#usda 1.0\n")
        with open(_pl_usd + ".manifest.json", "w", encoding="utf-8") as fh:
            fh.write("{not json")
        _objects_before = set(bpy.data.objects)
        try:
            MayaSceneImport().import_payload(_pl_usd, reduce_keys=False)
            _usd_refusal = ""
        except RuntimeError as e:
            _usd_refusal = str(e)
        check(
            "import_payload: an unreadable USD sidecar is refused, nothing landed",
            "Unreadable USD manifest" in _usd_refusal
            and set(bpy.data.objects) == _objects_before,
            _usd_refusal,
        )
        # A hand-off written by a newer toolkit is a setup to fix, said with both
        # numbers, never a scene landed without what its manifest held: the
        # import stops before the carrier is opened (mirror of mayatk's).
        _newer = ptk.HandoffManifest.VERSION + 1
        with open(_pl_fbx + ".manifest.json", "w", encoding="utf-8") as fh:
            _json_pl.dump({"version": _newer, "materials": []}, fh)
        _reports_newer = []
        _pl_seen.pop("opts", None)
        try:
            MayaSceneImport().import_payload(
                _pl_fbx,
                reduce_keys=False,
                progress=lambda d, t, m: _reports_newer.append((d, t, m)),
            )
            _stopped = ""
        except RuntimeError as error:
            _stopped = str(error)
        check(
            "import_payload: a manifest of an unknown version stops the import first",
            f"version {_newer}" in _stopped
            and f"{ptk.HandoffManifest.OLDEST} to {ptk.HandoffManifest.VERSION}" in _stopped
            and "update the toolkit on this side" in _stopped
            and not _reports_newer
            and "opts" not in _pl_seen,
            f"{_stopped!r} | {_reports_newer} | {_pl_seen}",
        )
        # The skins step runs only when the FBX manifest carries the section (a
        # USD payload always authors the method itself).
        with open(_pl_fbx + ".manifest.json", "w", encoding="utf-8") as fh:
            _json_pl.dump({"version": ptk.HandoffManifest.VERSION, "skins": {"loom": "dualQuaternion"}}, fh)
        _reports_skins = []
        MayaSceneImport().import_payload(
            _pl_fbx,
            reduce_keys=False,
            progress=lambda d, t, m: _reports_skins.append((d, t, m)),
        )
        check(
            "import_payload: an FBX manifest with a skins section adds the "
            "skinning-method step (and only then)",
            [m for _, _, m in _reports_skins]
            == ["Importing the FBX", "Matching skinning methods", "Imported"],
            str(_reports_skins),
        )
        # Same gate for the bones section -- the record of what the flatten removed.
        with open(_pl_fbx + ".manifest.json", "w", encoding="utf-8") as fh:
            _json_pl.dump({"version": ptk.HandoffManifest.VERSION, "bones": {"j1": "j0"}}, fh)
        _reports_bones = []
        MayaSceneImport().import_payload(
            _pl_fbx,
            reduce_keys=False,
            progress=lambda d, t, m: _reports_bones.append((d, t, m)),
        )
        check(
            "import_payload: a manifest with a bones section adds the skeleton-"
            "sizing step (and only then)",
            [m for _, _, m in _reports_bones]
            == ["Importing the FBX", "Sizing the skeletons", "Imported"],
            str(_reports_bones),
        )
        # Same gate for the shots section -- and it runs LAST, after the lights
        # rebuild replaces objects, because memberships name them.
        _shots_section = {
            "version": 1,
            "store": {
                "shots": [
                    {
                        "shot_id": 0,
                        "name": "Intro",
                        "start": 1.0,
                        "end": 24.0,
                        "objects": ["pCube1"],
                        "metadata": {},
                        "locked": False,
                        "description": "",
                    }
                ],
                "hidden_objects": [],
                "pinned_objects": [],
                "markers": [],
                "gap": 0.0,
                "locked_gaps": [],
                "scene_fps": 24.0,
                "snap_whole_frames": True,
            },
            "ledger": {"steps": {}, "keys": {}},
        }
        with open(_pl_fbx + ".manifest.json", "w", encoding="utf-8") as fh:
            _json_pl.dump(
                {
                    "version": ptk.HandoffManifest.VERSION,
                    "lights": [{"path": ["L"], "light": {"type": "SphereLight"}}],
                    "shots": _shots_section,
                },
                fh,
            )
        _reports_shots = []
        _orig_lights = MayaSceneImport.build_lights
        MayaSceneImport.build_lights = classmethod(lambda cls, manifest, objects: ([], []))
        try:
            MayaSceneImport().import_payload(
                _pl_fbx,
                reduce_keys=False,
                progress=lambda d, t, m: _reports_shots.append((d, t, m)),
            )
        finally:
            MayaSceneImport.build_lights = _orig_lights
        check(
            "import_payload: a manifest with a shots section adds the shot-rebuild "
            "step, last",
            [m for _, _, m in _reports_shots]
            == [
                "Importing the FBX",
                "Rebuilding lights",
                "Landing the scene data",
                "Imported",
            ],
            str(_reports_shots),
        )
        try:
            import bpy as _bpy_shots  # noqa: F401
        except ImportError:
            _bpy_shots = None
        if _bpy_shots is not None:
            from blendertk.anim_utils.shots._shots import ShotStore as _BSS

            check(
                "import_payload: the shot is rebuilt on the scene's store, at the "
                "frames the sender authored (the pull pins anim_offset to 0.0)",
                [(s.name, s.start, s.end) for s in _BSS.active().shots]
                == [("Intro", 1.0, 24.0)],
                str([(s.name, s.start, s.end) for s in _BSS.active().shots]),
            )
            _BSS.clear_active()
            _bpy_shots.context.scene.pop("shot_store", None)
        _reports_declined = []
        MayaSceneImport().import_payload(
            _pl_fbx,
            reduce_keys=False,
            scene_data=False,
            progress=lambda d, t, m: _reports_declined.append((d, t, m)),
        )
        check(
            "import_payload: scene_data=False leaves the sections alone",
            "Landing the scene data" not in [m for _, _, m in _reports_declined],
            str(_reports_declined),
        )
        check(
            "conversion templates: both routes carry the scene data through mayatk",
            all(
                "def scene_data_sections(cmds, spell):"
                in _template_text(_IMPORT_TEMPLATE.parent / t)
                and "scene_data=scene_data" in _template_text(_IMPORT_TEMPLATE.parent / t)
                for t in ("_import_scene.py", "_import_scene_usd.py")
            ),
        )
        # A scene baked before 2026-09-23 carries its lightmap folder ON the
        # markers, which ride the conversion's carrier, and the bracket stager
        # that lifts it never runs in a raw FBXExport: measured on the office
        # module, a pull shipped all 51 markers' old folders and no record. The
        # template lifts them first, then reads the records it sends.
        import ast as _ast_lm
        import types as _types_lm

        _lm_calls = []

        class _StubRecords:
            @staticmethod
            def migrate_folder_hints():
                _lm_calls.append("lift")
                return []

        class _StubNodes:
            @staticmethod
            def transfer_sections(spell=None):
                _lm_calls.append("send")
                return {}

        _stubs = {
            "mayatk": _types_lm.ModuleType("mayatk"),
            "mayatk.node_utils": _types_lm.ModuleType("mayatk.node_utils"),
            "mayatk.node_utils.data_nodes": _types_lm.ModuleType("dn"),
            "mayatk.light_utils": _types_lm.ModuleType("mayatk.light_utils"),
            "mayatk.light_utils.lightmap_baker": _types_lm.ModuleType("lb"),
            "mayatk.light_utils.lightmap_baker.lightmap_records": (
                _types_lm.ModuleType("lr")
            ),
        }
        _stubs["mayatk.node_utils.data_nodes"].DataNodes = _StubNodes
        _lr_stub = _stubs["mayatk.light_utils.lightmap_baker.lightmap_records"]
        _lr_stub.LightmapRecords = _StubRecords
        _lm_order = {}
        _saved = {k: sys.modules.get(k) for k in _stubs}
        try:
            sys.modules.update(_stubs)
            for _tmpl in ("_import_scene.py", "_import_scene_usd.py"):
                _tree = _ast_lm.parse(
                    _template_text(_IMPORT_TEMPLATE.parent / _tmpl)
                )
                _fn = next(
                    n
                    for n in _tree.body
                    if isinstance(n, _ast_lm.FunctionDef)
                    and n.name == "scene_data_sections"
                )
                _ns = {"traceback": traceback}
                exec(
                    compile(_ast_lm.Module(body=[_fn], type_ignores=[]), _tmpl, "exec"),
                    _ns,
                )
                _lm_calls.clear()
                _ns["scene_data_sections"](None, lambda n: n)
                _lm_order[_tmpl] = list(_lm_calls)
        finally:
            for _k, _v in _saved.items():
                if _v is None:
                    sys.modules.pop(_k, None)
                else:
                    sys.modules[_k] = _v
        check(
            "conversion templates: legacy lightmap folders are lifted into the "
            "record before the records are sent (both routes)",
            all(order == ["lift", "send"] for order in _lm_order.values())
            and len(_lm_order) == 2,
            str(_lm_order),
        )
        with open(_pl_fbx + ".manifest.json", "w", encoding="utf-8") as fh:
            _json_pl.dump({"version": ptk.HandoffManifest.VERSION, "transforms": {"grp": "group"}}, fh)
        check(
            "import_payload: fbx_options merge over FBX_IMPORT_OPTIONS",
            {k: v for k, v in (_pl_seen.get("opts") or {}).items() if k != "channels"}
            == _FBX_OPTS,
            str(_pl_seen.get("opts")),
        )
        # What the manifest replays from the source scene -- its visibility
        # section, its shot section's channel keys (when the scene data lands)
        # -- the FBX's own curves must not land as well; whatever it does not
        # carry, they do (FbxUtils.import_fbx's ``channels``).
        class _OptionsRead(Exception):
            """Ends the run at the import: only its options are asked for."""

        def _pl_import_options_only(filepath, **opts):
            _pl_seen["opts"] = opts
            raise _OptionsRead()

        _fbx_pl.FbxUtils.import_fbx = staticmethod(_pl_import_options_only)
        try:
            for _sections, _scene_data, _want in (
                ({"transforms": {"grp": "group"}}, True, ("visibility", "properties")),
                ({"visibility": {"grp": [[1, 0]]}}, True, ("properties",)),
                ({"shots": _shots_section}, True, ("visibility",)),
                ({"shots": _shots_section}, False, ("visibility", "properties")),
            ):
                with open(_pl_fbx + ".manifest.json", "w", encoding="utf-8") as fh:
                    _json_pl.dump({"version": ptk.HandoffManifest.VERSION, **_sections}, fh)
                _pl_seen.clear()
                try:
                    MayaSceneImport().import_payload(
                        _pl_fbx, reduce_keys=False, scene_data=_scene_data
                    )
                except _OptionsRead:
                    pass
                _got = (_pl_seen.get("opts") or {}).get("channels")
                check(
                    f"import_payload: the FBX lands {_want} of what its importer drops "
                    f"(manifest {sorted(_sections)}, scene_data={_scene_data})",
                    _got == _want,
                    str(_got),
                )
        finally:
            _fbx_pl.FbxUtils.import_fbx = staticmethod(_pl_import)
        _pl_seen.clear()
        try:
            MayaSceneImport().import_payload(
                _pl_fbx, reduce_keys=False, progress=lambda d, t, m: False
            )
            check("import_payload: a False progress stops before the first step", False)
        except ptk.OperationCancelled:
            check(
                "import_payload: a False progress stops before the first step",
                "opts" not in _pl_seen,
            )
        try:
            MayaSceneImport().import_payload(_pl_fbx, reduce_keys="no-such-level")
            check(
                "import_payload: an unknown reduce level raises before importing", False
            )
        except ValueError:
            check(
                "import_payload: an unknown reduce level raises before importing",
                "opts" not in _pl_seen,
            )
        # Once the payload has landed, a stop is logged and the landing finishes:
        # honored there, it left half an import (mirror of mayatk's).
        with open(_pl_fbx + ".manifest.json", "w", encoding="utf-8") as fh:
            _json_pl.dump({"version": ptk.HandoffManifest.VERSION, "transforms": {"grp": "group"}}, fh)
        _reports_late = []

        def _late_stop(d, t, m):
            _reports_late.append(m)
            return d == 0

        try:
            MayaSceneImport().import_payload(
                _pl_fbx, reduce_keys=False, progress=_late_stop
            )
            _late = "finished"
        except ptk.OperationCancelled as error:
            _late = f"stopped: {error}"
        check(
            "import_payload: a stop once the payload lands finishes the landing",
            _late == "finished"
            and _reports_late
            == ["Importing the FBX", "Tagging groups and locators", "Imported"],
            f"{_late} | {_reports_late}",
        )
        # A stop asked on the last tick, with nothing left to finish, says nothing:
        # it was logged as "finishing the import" there too.
        _warned_last = []
        _eng_last = MayaSceneImport()
        _eng_last.logger.warning = lambda msg, *a, **k: _warned_last.append(str(msg))
        try:
            _eng_last.import_payload(
                _pl_fbx, reduce_keys=False, progress=lambda d, t, m: m != "Imported"
            )
        finally:
            del _eng_last.logger.warning  # the class's one logger
        check(
            "import_payload: a stop asked on the last tick says nothing",
            not any("Asked to stop" in w for w in _warned_last),
            str(_warned_last),
        )
        # A step that fails after the landing is said and skipped: only the import
        # itself and the USD instance replay raise (the method's own contract).
        from unittest import mock as _mock_pl

        _failed = []
        with _mock_pl.patch.object(
            MayaSceneImport,
            "_apply_scene_manifest",
            side_effect=RuntimeError("bad fps"),
        ), _mock_pl.patch.object(
            MayaSceneImport,
            "_section_failed",
            side_effect=lambda what, error: _failed.append(what),
        ):
            try:
                MayaSceneImport().import_payload(
                    _pl_fbx, reduce_keys=False, scene_settings=True
                )
                _clock = "finished"
            except RuntimeError as error:
                _clock = f"raised: {error}"
        check(
            "import_payload: a clock adoption that fails is said, not raised",
            _clock == "finished" and "Adopting the scene clock" in _failed,
            f"{_clock} | {_failed}",
        )
        # The import is ONE undo step: Ctrl+Z takes it out whole and keeps what came
        # before it (with no step of its own, it went with the user's last one).
        try:
            import bpy as _bpy_undo
        except ImportError:
            _bpy_undo = None
        if _bpy_undo is not None:

            def _pl_import_object(filepath, **opts):
                ob = _bpy_undo.data.objects.new("PayloadObject", None)
                _bpy_undo.context.scene.collection.objects.link(ob)
                return [ob]

            _fbx_pl.FbxUtils.import_fbx = staticmethod(_pl_import_object)
            _before = _bpy_undo.data.objects.new("BeforeTheImport", None)
            _bpy_undo.context.scene.collection.objects.link(_before)
            _bpy_undo.ops.ed.undo_push(message="before the import")
            MayaSceneImport().import_payload(_pl_fbx, reduce_keys=False)
            _bpy_undo.ops.ed.undo()
            _names = set(_bpy_undo.data.objects.keys())
            check(
                "import_payload: the import is one undo step",
                "BeforeTheImport" in _names and "PayloadObject" not in _names,
                str(sorted(_names)),
            )
            for _name in ("BeforeTheImport", "PayloadObject"):
                _left = _bpy_undo.data.objects.get(_name)
                if _left is not None:
                    _bpy_undo.data.objects.remove(_left, do_unlink=True)
    finally:
        _fbx_pl.FbxUtils.import_fbx = _pl_orig
        _shutil_pl.rmtree(_pl_dir, ignore_errors=True)

    # ---- bake_scene: child markers drive ONE bar across both stages -------------
    _prog = {}

    class _ProgressStub(MayaSceneImport):
        @staticmethod
        def _run_script(
            app_exe, script_text, *, artifact, timeout, env=None, on_output=None
        ):
            for line in (
                "a line that is not a marker",
                "::progress:: 1/2 Opening the scene",
                "::progress:: 2/2 Writing the FBX",
            ):
                if on_output is not None and on_output(line) is False:
                    raise ptk.OperationCancelled("stub child stopped")
            with open(artifact, "wb") as fh:
                fh.write(b"conv-bytes")
            return ptk.ScriptRunResult(artifact, 0, "stub", 0.1, "stub.py")

        @staticmethod
        def _run_bake_script(
            app_exe, script_text, *, artifact, timeout, env=None, on_output=None
        ):
            _prog["bake_script"] = script_text
            if on_output is not None:
                on_output("::progress:: 1/2 Importing the FBX")
            with open(artifact, "wb") as fh:
                fh.write(b"blend-bytes")
            return ptk.ScriptRunResult(artifact, 0, "stub", 0.1, "stub.py")

        def require_mayapy(self):
            return "stub_mayapy"

        def require_blender(self):
            return "stub_blender"


    _psrc = os.path.join(tempfile.gettempdir(), "btk_progress_src.ma")
    with open(_psrc, "w") as fh:
        fh.write("//Maya ASCII scene\n")
    _pbakes = []
    try:
        _preports = []
        _pbakes.append(
            _ProgressStub().bake_scene(
                _psrc,
                use_cache=False,
                project=_bake_proj,
                progress=lambda c, t, m: _preports.append((c, t, m)),
            )
        )
        _pvalues = [c for c, _, _ in _preports if c is not None]
        check(
            "bake_scene progress: child markers map onto one bar across both stages",
            (25, 100, "Maya: Opening the scene") in _preports
            and (50, 100, "Maya: Writing the FBX") in _preports
            and (75, 100, "Blender: Importing the FBX") in _preports
            and _pvalues == sorted(_pvalues)
            and _pvalues[-1] == 100,
            str(_preports),
        )
        check(
            "bake_scene: ordinary child output keeps the bar alive (a keep-alive tick)",
            (None, 100, None) in _preports,
            str(_preports),
        )
        check(
            "bake_scene: the default reduction level reaches the bake script",
            "REDUCE_KEYS = 'extremes'" in _prog.get("bake_script", ""),
        )
        _pbakes.append(
            _ProgressStub().bake_scene(
                _psrc, use_cache=False, reduce_keys=False, project=_bake_proj
            )
        )
        check(
            "bake_scene: reduce_keys=False keeps every key (REDUCE_KEYS = None)",
            "REDUCE_KEYS = None" in _prog.get("bake_script", ""),
        )
        _prog.pop("bake_script", None)
        try:
            _ProgressStub().bake_scene(
                _psrc, use_cache=False, reduce_keys="bogus", project=_bake_proj
            )
            check(
                "bake_scene: an unknown reduce level fails before any child runs", False
            )
        except ValueError:
            check(
                "bake_scene: an unknown reduce level fails before any child runs",
                "bake_script" not in _prog,
            )
        try:
            _ProgressStub().bake_scene(
                _psrc, use_cache=False, project=_bake_proj, progress=lambda c, t, m: False
            )
            check("bake_scene: a False progress stops the running child", False)
        except ptk.OperationCancelled:
            check(
                "bake_scene: a False progress stops the running child",
                "bake_script" not in _prog,
            )
        # The reduction shapes the bake, so it is part of the bake key.
        _bound = MayaSceneImport.KEY_REDUCTION_MAX_ERROR
        _k_ext = MayaSceneImport._bake_key(_psrc, "fbx", {}, "extremes", _bound)
        _k_off = MayaSceneImport._bake_key(_psrc, "fbx", {}, None, _bound)
        _k_err = MayaSceneImport._bake_key(_psrc, "fbx", {}, "extremes", _bound * 2)
        check(
            "bake key: the reduction level and its bound are part of the identity",
            len({_k_ext, _k_off, _k_err}) == 3,
            str((_k_ext, _k_off, _k_err)),
        )
    finally:
        os.remove(_psrc)

    # ---- public surface --------------------------------------------------------
    import blendertk as btk

    check("btk.MayaSceneImport registered", btk.MayaSceneImport is MayaSceneImport)

    # ------------------------------------------------- an entry, by name or as stated
    # A manifest entry is a material's reading and what binds it
    # (``ptk.MaterialReading.entry``). The receiver places each map one of two
    # ways (``MaterialReading.placement``): a map the Principled BSDF builds
    # with nodes is built as stated, from its image where it lives
    # (``MatManifest.wire``), whatever its file is named; a file goes to the
    # engine by name only where its name tells more than the reading states of
    # it, and where no map states it. The engine and the builder are stubbed, so the routing is
    # tested on its own (and without bpy).
    import json as _json_entry
    import logging

    from blendertk.mat_utils import _mat_utils as _mu
    from blendertk.mat_utils import mat_manifest as _mm

    _real = (
        _mu.MatUtils.create_pbr_material,
        _mu.MatUtils.create_mat,
        _mm.MatManifest.wire,
        _mm.MatManifest.__dict__.get("set_values"),
    )
    _routed = {}
    _warned = []
    _mm.MatManifest.set_values = classmethod(
        lambda cls, mat, props: _routed.setdefault("values", []).append((mat.name, dict(props))) or []
    )
    _mu.MatUtils.create_pbr_material = staticmethod(
        lambda files, name=None, ambient_occlusion=True, **kw: _routed.setdefault("named", []).append(
            (tuple(files), name)
        )
        or _routed.setdefault("occludes", []).append(ambient_occlusion)
        or SimpleNamespace(name=name)
    )
    _mu.MatUtils.create_mat = staticmethod(
        lambda mat_type="standard", name="": _routed.setdefault("bare", []).append(name)
        or SimpleNamespace(name=name)
    )
    _mm.MatManifest.wire = classmethod(
        lambda cls, mat, maps: _routed.setdefault("stated", []).append((mat.name, list(maps)))
        or [f"{m['channel']}: refused for the test" for m in maps if m["channel"] == "coat"]
    )

    class _Lines(logging.Handler):
        def __init__(self):
            super().__init__(logging.INFO)
            self.lines = []

        def emit(self, record):
            self.lines.append(record.getMessage())
            if record.levelno >= logging.WARNING:
                _warned.append(record.getMessage())

    def _apply_entries(document, **options):
        """Apply *document* as a sidecar to one object wearing ``M_entry``;
        what was routed where, and the receiver's log lines (its warnings in
        ``_warned``)."""
        _routed.clear()
        del _warned[:]
        slot = SimpleNamespace(material=SimpleNamespace(name="M_entry"))
        obj = SimpleNamespace(name="objE", material_slots=[slot])
        path = os.path.join(tempfile.gettempdir(), "btk_entry.manifest.json")
        with open(path, "w", encoding="utf-8") as fh:
            _json_entry.dump(document, fh)
        engine = MayaSceneImport(log_level="INFO")
        seen = _Lines()
        engine.logger.addHandler(seen)
        try:
            engine._apply_texture_manifest(path, [obj], **options)
        finally:
            engine.logger.removeHandler(seen)
            os.remove(path)
        return dict(_routed), "\n".join(seen.lines), slot.material.name

    _entry_files = {}
    for _leaf in (
        "btk_entry_BaseColor.png",
        "btk_entry_ORM.png",
        "btk_entry_Roughness.png",
        "btk_entry_product.png",
        "btk_entry_MSAO.png",
        "btk_entry_AO.png",
    ):
        _entry_files[_leaf] = os.path.join(tempfile.gettempdir(), _leaf)
        with open(_entry_files[_leaf], "wb") as _fh:
            _fh.write(b"png-bytes")
    _typed, _packed, _loose, _silent = (
        _entry_files["btk_entry_BaseColor.png"],
        _entry_files["btk_entry_ORM.png"],
        _entry_files["btk_entry_Roughness.png"],
        _entry_files["btk_entry_product.png"],
    )
    _masked, _ao = _entry_files["btk_entry_MSAO.png"], _entry_files["btk_entry_AO.png"]
    try:
        _picked = {"channel": "metallic", "file": _silent, "output": "g"}
        _coat = {"channel": "coat", "file": _silent, "output": "b"}
        routed, said, worn = _apply_entries(
            {
                "version": ptk.HandoffManifest.VERSION,
                "materials": [
                    {
                        "name": "M_entry",
                        "family": "pbr",
                        "maps": [
                            {"channel": "baseColor", "file": _typed},
                            {"channel": "roughness", "file": _packed, "output": "g"},
                            _picked,
                            _coat,
                        ],
                        "files": [_loose],
                        "objects": ["objE"],
                        "unread": ["emission: two images mixed into one channel"],
                    }
                ],
            }
        )
        check(
            "entry: a map the shader builds is built as stated, whatever its file is named",
            routed.get("stated")
            == [
                (
                    "M_entry",
                    [
                        {"channel": "baseColor", "file": _typed},
                        {"channel": "roughness", "file": _packed, "output": "g"},
                        _picked,
                        _coat,
                    ],
                )
            ]
            and not routed.get("named"),
            str(routed),
        )
        check(
            "entry: a loose file named for a channel a stated map drives is left, and said",
            os.path.basename(_loose) in said and "left unwired" in said,
            said,
        )
        check(
            "entry: what the source could not read, and what could not be built here, is said",
            "emission: two images mixed into one channel" in said
            and "M_entry: coat: refused for the test" in said,
            said,
        )
        check(
            "entry: the carrier's material is the entry's own name where it states no other",
            worn == "M_entry",
            str((worn, routed.get("bare"))),
        )

        _occluded = [
            {"channel": "ambientOcclusion", "file": _packed, "output": "r"},
            {"channel": "roughness", "file": _packed, "output": "g"},
            {"channel": "metallic", "file": _packed, "output": "b"},
        ]
        routed, said, worn = _apply_entries(
            {
                "version": ptk.HandoffManifest.VERSION,
                "materials": [
                    {
                        "name": "M_entry",
                        "family": "pbr",
                        "maps": [{"channel": "baseColor", "file": _typed}] + _occluded,
                        "files": [_silent],
                    }
                ],
            }
        )
        check(
            "entry: a packed file's maps are built as stated, its occlusion with them",
            routed.get("named") == [((_silent,), "M_entry")]
            and routed.get("stated")
            == [("M_entry", [{"channel": "baseColor", "file": _typed}] + _occluded)]
            and not routed.get("bare"),
            str(routed),
        )

        # A game shader's metal input names its packed image whole, so only the name
        # tells the component, and the engine takes the rest of it by name too. A
        # stated occlusion is the one that counts: the engine took the packed image's
        # in its place, and the occlusion image was named by nothing (2026-12-07).
        _own = [
            {"channel": "metallic", "file": _masked},
            {"channel": "ambientOcclusion", "file": _ao},
        ]
        _entry = {"name": "M_entry", "family": "pbr", "maps": _own}
        _document = {"version": ptk.HandoffManifest.VERSION, "materials": [_entry]}
        routed, said, worn = _apply_entries(_document)
        check(
            "entry: a stated occlusion is built, and the engine adds none of its own",
            routed.get("named") == [((_masked,), "M_entry")]
            and routed.get("occludes") == [False]
            and routed.get("stated") == [("M_entry", _own[1:])],
            str(routed),
        )
        routed, said, worn = _apply_entries(_document, ambient_occlusion=False)
        check(
            "entry: a receiver that wants no occlusion gets none, stated or not",
            routed.get("occludes") == [False] and not routed.get("stated"),
            str(routed),
        )

        routed, said, worn = _apply_entries(
            {
                "version": ptk.HandoffManifest.VERSION,
                "materials": [
                    {
                        "name": "M_entry",
                        "family": "pbr",
                        "maps": [{"channel": "baseColor", "file": _silent}],
                    }
                ],
            }
        )
        check(
            "entry: stated maps alone are built on a bare material",
            routed.get("bare") == ["M_entry"]
            and not routed.get("named")
            and routed.get("stated") == [("M_entry", [{"channel": "baseColor", "file": _silent}])],
            str(routed),
        )

        # ---- values (2026-12-03): an entry's ``props`` are the material's
        # values, set on the rebuilt Principled BSDF wherever no map placed
        # here drives the channel; a material of values alone is rebuilt from
        # them. It had no entry, or (written file-less) got the "no texture
        # paths resolved" warning and stayed the carrier's.
        _VALUES = {"base_color": [0.2, 0.4, 0.6], "metallic": 0.35, "roughness": 0.45}

        def _valued(**more):
            return {
                "version": ptk.HandoffManifest.VERSION,
                "materials": [dict({"name": "M_entry", "family": "pbr", "props": _VALUES, "maps": []}, **more)],
            }

        routed, said, worn = _apply_entries(_valued())
        check(
            "values: an entry of values alone is built on a bare material and set",
            routed.get("bare") == ["M_entry"]
            and routed.get("values") == [("M_entry", _VALUES)]
            and not routed.get("named")
            and not routed.get("stated")
            and worn == "M_entry",
            str(routed),
        )
        check(
            "values: a material that never had an image warns of nothing",
            not _warned and "from its values" in said,
            said,
        )
        routed, said, worn = _apply_entries(
            _valued(maps=[{"channel": "baseColor", "file": _silent}], files=[_loose])
        )
        check(
            "values: beside maps they are set after them",
            routed.get("values") == [("M_entry", _VALUES)]
            and routed.get("named") == [((_loose,), "M_entry")]
            and routed.get("stated") == [("M_entry", [{"channel": "baseColor", "file": _silent}])]
            and "1 file(s)" not in said
            and "2 file(s) and its values" in said,
            str(routed) + said,
        )
        routed, said, worn = _apply_entries(
            _valued(unread=["baseColor: its image is not there to open (X:/gone/crate.png)"])
        )
        check(
            "values: an entry whose images could not be placed is built from its values, and warned of by name",
            routed.get("bare") == ["M_entry"]
            and routed.get("values") == [("M_entry", _VALUES)]
            and any("M_entry" in line and "X:/gone/crate.png" in line and "its values" in line for line in _warned),
            str(_warned),
        )
        # 2026-12-07: such a map was left out, and a real scene's 43 lost paths were
        # nowhere in the scene that received it, with nothing to relink.
        _lost = [{"channel": "baseColor", "file": "X:/missing/crate.png"}]
        routed, said, worn = _apply_entries(_valued(maps=_lost))
        check(
            "lost image: the material names it all the same, in one warning",
            routed.get("stated") == [("M_entry", _lost)]
            and routed.get("values") == [("M_entry", _VALUES)]
            and len(_warned) == 1
            and "not on disk" in _warned[0]
            and "X:/missing/crate.png" in _warned[0],
            str(routed) + str(_warned),
        )
        _lost_pack = "X:/missing/crate_MSAO.png"
        routed, said, worn = _apply_entries(
            _valued(maps=[{"channel": "metallic", "file": _lost_pack}], files=[_loose])
        )
        check(
            "lost image: one its name alone places is built as its name tells it, never the engine's to open",
            routed.get("named") == [((_loose,), "M_entry")]
            and {m["file"] for m in routed["stated"][0][1]} == {_lost_pack}
            and {m["channel"]: m.get("output") for m in routed["stated"][0][1]}.get("metallic") == "r",
            str(routed),
        )
        routed, said, worn = _apply_entries(_valued(maps=_lost), ambient_occlusion=False)
        check(
            "lost image: a bake leaves it out, whose magenta would light it",
            not routed.get("stated") and routed.get("values") == [("M_entry", _VALUES)],
            str(routed) + str(_warned),
        )
        routed, said, worn = _apply_entries(
            {
                "version": ptk.HandoffManifest.VERSION,
                "materials": [{"name": "M_entry", "family": "pbr", "maps": []}],
            }
        )
        check(
            "values: an entry with nothing to place and no value keeps the carrier's material, and says why",
            not routed and any("no texture paths resolved" in line for line in _warned),
            str(routed) + str(_warned),
        )

        # The shape hand-offs wrote before the reading (manifest version 2: a
        # slot named a file and no more) no longer arrives: both sides of a
        # transfer run one release, and the reader refuses an older document.
        routed, said, worn = _apply_entries(
            {
                "version": 2,
                "materials": [
                    {
                        "name": "M_entry",
                        "fbx_material": "M_entry",
                        "objects": ["objE"],
                        "files": [_silent],
                        "slots": {"baseColor": _silent},
                    }
                ],
            }
        )
        check(
            "a manifest of the entry shape before the reading is refused, nothing built",
            not routed and "2" in said and f"{ptk.HandoffManifest.OLDEST} to" in said,
            said,
        )

        routed, said, worn = _apply_entries(
            {
                "version": ptk.HandoffManifest.VERSION + 1,
                "materials": [{"name": "M_entry", "family": "pbr", "maps": [], "files": [_typed]}],
            }
        )
        check(
            "a manifest of a version this reader does not know is refused, both numbers named",
            not routed
            and str(ptk.HandoffManifest.VERSION + 1) in said
            and f"{ptk.HandoffManifest.OLDEST} to {ptk.HandoffManifest.VERSION}" in said,
            said,
        )
    finally:
        (
            _mu.MatUtils.create_pbr_material,
            _mu.MatUtils.create_mat,
            _mm.MatManifest.wire,
        ) = (staticmethod(_real[0]), staticmethod(_real[1]), classmethod(_real[2].__func__))
        _mm.MatManifest.set_values = _real[3]
        for _path in _entry_files.values():
            os.remove(_path)

    # ---- The sender's images are only read -------------------------------------
    # Of two packings the import keeps one, and the shared filter wrote the channel
    # only the other holds to a new image beside them: in the folder the sending
    # scene's textures live in. Added: 2026-12-07
    import shutil as _shutil_read

    _sender = tempfile.mkdtemp(prefix="btk_sender_")
    _rivals = [os.path.join(_sender, f"crate_{kind}.png") for kind in ("BaseMap", "MSAO", "MetallicSmoothness")]
    _pixels = bpy.data.images.new("btk_rival", 4, 4, alpha=True)
    for _path in _rivals:
        _pixels.filepath_raw, _pixels.file_format = _path, "PNG"
        _pixels.save()
    bpy.data.images.remove(_pixels)
    _crate = bpy.data.objects.new("btk_crate", bpy.data.meshes.new("btk_crate"))
    _crate.data.materials.append(bpy.data.materials.new("M_rivals"))
    _rival_doc = os.path.join(tempfile.gettempdir(), "btk_rivals.manifest.json")
    with open(_rival_doc, "w", encoding="utf-8") as _fh:
        _json_entry.dump(
            {
                "version": ptk.HandoffManifest.VERSION,
                "materials": [
                    {"name": "M_rivals", "family": "pbr", "maps": [], "files": _rivals, "objects": ["btk_crate"]}
                ],
            },
            _fh,
        )
    try:
        MayaSceneImport()._apply_texture_manifest(_rival_doc, [_crate])
        check(
            "an import writes nothing beside the sender's images",
            sorted(os.listdir(_sender)) == sorted(os.path.basename(p) for p in _rivals),
            str(sorted(os.listdir(_sender))),
        )
        _tree = _crate.material_slots[0].material.node_tree
        _worn = {os.path.basename(bpy.path.abspath(n.image.filepath)) for n in _tree.nodes if n.type == "TEX_IMAGE"}
        check(
            "and its material reads those images, the occlusion's too",
            {"crate_BaseMap.png", "crate_MSAO.png"} <= _worn <= {os.path.basename(p) for p in _rivals},
            str(sorted(_worn)),
        )
    finally:
        os.remove(_rival_doc)
        bpy.data.objects.remove(_crate)
        _shutil_read.rmtree(_sender, ignore_errors=True)

    # ---- USD instance replay: guaranteed-or-fail (v2 sidecar) -----------------
    # A silently flattened scene looks correct and only misbehaves when an artist
    # edits one duplicate and its siblings don't follow -- the one outcome a
    # non-destructive transfer forbids. The replay either fully rebuilds the
    # recorded sharing or the conversion FAILS atomically (imported objects
    # removed). The sidecar records SANITIZED PRIM PATHS (v2): mayaUSDExport
    # rewrites names the prim grammar forbids (probe-verified: ref:nsCube ->
    # ref_nsCube), and paths keep duplicate leaf names (/g1/wheel vs /g2/wheel)
    # unambiguous through Blender's .001 collision renames.
    usd_txt = _template_text(_IMPORT_TEMPLATE_USD)
    bake_txt = _template_text(_BAKE_TEMPLATE)
    check(
        "USD template: sidecar records sanitized prim PATHS",
        "def _sanitize_prim_name" in usd_txt
        and '"version": __MANIFEST_VERSION__' in usd_txt  # its renderer fills it in
        and '"format": "paths"' in usd_txt,
    )
    # A failed conversion must leave NO artifact: success is judged by it. Only a
    # failed sidecar used to withhold the payload (USD route only). An exporter
    # failing after it opened its file -- mayaUSDExport writes a layer before it
    # refuses a root-level joint -- left a partial payload that passed as the
    # conversion, and the pull reported a missing sidecar instead of the reason.
    import ast as _ast_wh
    import shutil as _shutil_wh

    for _out, _tpl in (
        ("OUT_FBX", _IMPORT_TEMPLATE),
        ("OUT_USD", _IMPORT_TEMPLATE_USD),
    ):
        _tree = _ast_wh.parse(_template_text(_tpl))
        _runs = [
            n
            for n in _tree.body
            if isinstance(n, _ast_wh.Try)
            and any(_ast_wh.unparse(s) == "main()" for s in n.body)
        ]
        _calls = (
            [_ast_wh.unparse(s) for s in _runs[0].handlers[0].body]
            if len(_runs) == 1
            else []
        )
        check(
            f"{_tpl.name}: the run's one failure exit withholds the payload first",
            f"_withhold({_out})" in _calls
            and "_exit(1)" in _calls
            and _calls.index(f"_withhold({_out})") < _calls.index("_exit(1)"),
            repr(_calls),
        )
        _fn = next(
            (
                n
                for n in _tree.body
                if isinstance(n, _ast_wh.FunctionDef) and n.name == "_withhold"
            ),
            None,
        )
        _left = "no _withhold"
        if _fn is not None:
            _ns = {"os": os}
            exec(  # noqa: S102 -- the template is repo-owned source
                compile(_ast_wh.Module(body=[_fn], type_ignores=[]), str(_tpl), "exec"),
                _ns,
            )
            _tmp = tempfile.mkdtemp(prefix="btk_withhold_")
            try:
                _payload = os.path.join(_tmp, "payload.usd")
                for _p in (_payload, _payload + ".manifest.json"):
                    with open(_p, "w", encoding="utf-8") as _fh:
                        _fh.write("partial")
                _ns["_withhold"](_payload)
                _ns["_withhold"](_payload)  # nothing left to remove: never raises
                _left = os.listdir(_tmp)
            finally:
                _shutil_wh.rmtree(_tmp, ignore_errors=True)
        check(
            f"{_tpl.name}: _withhold removes the payload and its sidecar",
            _left == [],
            repr(_left),
        )
    _withholds = [
        next(
            (
                _ast_wh.dump(n)
                for n in _ast_wh.parse(_template_text(_t)).body
                if isinstance(n, _ast_wh.FunctionDef) and n.name == "_withhold"
            ),
            None,
        )
        for _t in (_IMPORT_TEMPLATE, _IMPORT_TEMPLATE_USD)
    ]
    check(
        "template: the two _withhold copies are AST-identical (drift guard)",
        _withholds[0] is not None and _withholds[0] == _withholds[1],
    )
    check(
        "USD template: sanitize-collisions fail the export loudly",
        "collide" in usd_txt,
    )
    # ---- the USD route ships the FBX route's texture manifest -----------------
    # mayaUsd's registry exporter writes no normal off a bump2d chain (nor any
    # packed / AO map) -- probed: every UsdPreviewSurface in a production pull
    # arrived normal=None. The native USD materials are the baseline; the
    # manifest rebuild on top is what guarantees parity with FBX.
    check(
        "USD template: collects the texture manifest off the ORIGINAL shaders",
        "def collect_materials" in usd_txt
        and "materials, shading_groups = collect_materials(cmds)" in usd_txt
        and usd_txt.index("collect_materials(cmds)")
        < usd_txt.index("usd_safe_materials(cmds)" + "\n")
        and '"materials": materials or []' in usd_txt
        and '"shading_groups": shading_groups or {}' in usd_txt,
    )
    check(
        "USD template: normal maps wire straight into normalCamera (no bump2d chain)",
        "def _flatten_normal_chain" in usd_txt
        and "_usdsafe_bump" not in usd_txt
        and 'f"{file_node}.outColor", f"{ss}.normalCamera"' in usd_txt,
    )
    check(
        "USD template: Stingray data maps export raw",
        "STINGRAY_DATA_SLOTS" in usd_txt and '"Raw", type="string"' in usd_txt,
    )
    check(
        "USD template: Maya's primary UV set travels by NAME (preserveUVSetNames)",
        '"preserveUVSetNames": True' in usd_txt,
    )
    import inspect as _inspect_usd

    _engine_src = _inspect_usd.getsource(MayaSceneImport.import_payload)
    check(
        "engine: the USD route imports through UsdUtils.import_scene (every prim, hidden stay hidden, map1 active)",
        _engine_src.count("UsdUtils.import_scene(") == 1
        and "UsdUtils.import_usd(" not in _engine_src
        and "UsdUtils.import_scene("
        not in _inspect_usd.getsource(MayaSceneImport.import_scene),
    )
    check(
        "engine: the USD material replay is identity-only (no short-name fallback)",
        "object_fallback=False"
        in _inspect_usd.getsource(MayaSceneImport._apply_usd_materials),
    )
    check(
        "bake template: a USD source imports through the engine (no importer of its own)",
        "import_payload(" in bake_txt
        and "usd_import" not in bake_txt
        and "import_scene.fbx" not in bake_txt,
    )
    # The material readers are ONE text both templates place, never a copy per
    # template: each names where it goes, the script rendered from it defines
    # each reader once, and a fix to that text misses a payload cached before it.
    import ast as _ast2

    from blendertk.env_utils.maya_bridge import _scene_import as _si

    _READERS = (
        "_parent_pythontk",
        "_resolved_file",
        "_material_reading",
        "_material_entry",
        "_material_files",
    )

    def _script_readers(text):
        """A rendered script's functions, imports and literal constants on their
        own: its readers, without running the conversion."""
        tree = _ast2.parse(text)
        ns = {"__name__": "pull_script"}
        keep = [
            n
            for n in tree.body
            if isinstance(n, (_ast2.FunctionDef, _ast2.Import, _ast2.ImportFrom))
        ]
        exec(compile(_ast2.Module(body=keep, type_ignores=[]), "_pull", "exec"), ns)
        for node in tree.body:
            if isinstance(node, _ast2.Assign):
                try:
                    exec(
                        compile(_ast2.Module(body=[node], type_ignores=[]), "_pull", "exec"),
                        ns,
                    )
                except Exception:  # noqa: BLE001 -- a constant that needs the run
                    continue
        return ns

    _reader_ns = {}
    for _route, _tpl, _out in (
        ("fbx", _si._IMPORT_TEMPLATE, r"C:\o.fbx"),
        ("usd", _si._IMPORT_TEMPLATE_USD, r"C:\o.usd"),
    ):
        _raw = _tpl.read_text(encoding="utf-8")
        check(
            f"{_route} template: names the shared material readers once, holds no copy",
            _raw.count("__MATERIAL_READERS__") == 1
            and not any(f"def {fn}(" in _raw for fn in _READERS)
            and "STINGRAY_SLOT_CHANNELS" not in _raw,
        )
        _rendered = eng.render_script(r"C:\s.ma", _out, via=_route)
        _defined = [
            n.name for n in _ast2.parse(_rendered).body if isinstance(n, _ast2.FunctionDef)
        ]
        check(
            f"{_route} script: each material reader is defined once",
            all(_defined.count(fn) == 1 for fn in _READERS),
            str({fn: _defined.count(fn) for fn in _READERS}),
        )
        check(
            f"{_route} script: the parent's pythontk rides in as EXTRA_SYS_PATH",
            "EXTRA_SYS_PATH = {!r}".format(ptk.HandoffBridge.import_roots("pythontk"))
            in _rendered,
        )
        _reader_ns[_route] = _script_readers(_rendered)

    _key_before = MayaSceneImport._cache_key(__file__, {}, "fbx")
    _shared_held = dict(getattr(_si, "_SHARED_TEXTS", {}))
    with tempfile.TemporaryDirectory() as _folder:
        _other = type(_si._IMPORT_TEMPLATE)(_folder) / "_material_readers.py"
        _other.write_text("# another text\n", encoding="utf-8")
        try:
            getattr(_si, "_SHARED_TEXTS", {})["MATERIAL_READERS"] = _other
            _key_after = MayaSceneImport._cache_key(__file__, {}, "fbx")
        finally:
            getattr(_si, "_SHARED_TEXTS", {}).clear()
            getattr(_si, "_SHARED_TEXTS", {}).update(_shared_held)
    check(
        "cache key: the shared material readers are part of the conversion identity",
        _key_after != _key_before,
    )
    # The walk a script's readers call is pythontk's, outside the script's own
    # file: the manifest's version, raised whenever an entry's shape changes,
    # must miss a payload cached before it.
    _version_held = ptk.HandoffManifest.VERSION
    try:
        ptk.HandoffManifest.VERSION = _version_held + 1
        _key_newer = MayaSceneImport._cache_key(__file__, {}, "fbx")
    finally:
        ptk.HandoffManifest.VERSION = _version_held
    check(
        "cache key: the manifest's version is part of the conversion identity",
        _key_newer != _key_before,
    )

    # The readers read a material by the ONE walk every reader shares
    # (ptk.MaterialWalk): the script only lists the network in Maya's commands.
    # Run on the rendered scripts' own functions against a stand-in cmds (the
    # live listing is held by the corpus, m3trik/tests/material_corpus).
    class _Network:
        """A shading network as plain data, behind the commands the readers call."""

        _RGB = ("outColorR", "outColorG", "outColorB")

        def __init__(self, types, links, values):
            self.types, self.links, self.values = types, links, values

        def nodeType(self, node):
            return self.types[node]

        def listHistory(self, node):
            found, queue = [], [node]
            while queue:
                current = queue.pop(0)
                if current not in found:
                    found.append(current)
                    queue += [s.split(".")[0] for s, d in self.links if d.split(".")[0] == current]
            return found

        def getAttr(self, plug):
            if plug not in self.values:
                raise ValueError(f"No object matches name: {plug}")
            return self.values[plug]

        def attributeQuery(
            self,
            attr,
            node=None,
            exists=False,
            listParent=False,
            attributeType=False,
            listChildren=False,
        ):
            if exists:
                return f"{node}.{attr}" in self.values
            if listParent:
                return ["outColor"] if attr in self._RGB else None
            if attributeType:
                return "float3"
            return list(self._RGB) if listChildren else None

        def listConnections(self, name, **flags):
            if "." in name:  # the plug feeding an input (_plug_source)
                return [s for s, d in self.links if d == name] or None
            flat = []
            for source, target in self.links:
                if source.split(".")[0] == name:
                    flat += [source, target]
            return flat or None

        def workspace(self, expandName=None):
            return expandName

    with tempfile.TemporaryDirectory() as _folder:
        _tex = {}
        for _stem in ("crate", "packed", "bumps", "shell"):
            _tex[_stem] = os.path.abspath(os.path.join(_folder, _stem + ".png"))
            open(_tex[_stem], "wb").close()
        _file_values = {
            f"{_stem}.{attr}": value
            for _stem in _tex
            for attr, value in (
                ("fileTextureName", _tex[_stem]),
                ("colorSpace", "sRGB"),  # every file node has one
                ("alphaIsLuminance", False),
                ("uvTilingMode", 0),
            )
        }
        _surface = _Network(
            types={
                "M": "aiStandardSurface",
                "crate": "file",
                "packed": "file",
                "bumps": "file",
                "bump": "bump2d",
            },
            links=[
                ("crate.outColor", "M.baseColor"),
                ("packed.outColorG", "M.specularRoughness"),
                ("packed.outColorR", "M.metalness"),
                ("bumps.outAlpha", "bump.bumpValue"),
                ("bump.outNormal", "M.normalCamera"),
            ],
            values=dict(_file_values, **{"bump.bumpInterp": 1}),
        )
        for _route, _ns_r in _reader_ns.items():
            _reading = _ns_r["_material_reading"](_surface, "M", "aiStandardSurface") or {}
            _maps = {
                m["channel"]: {k: v for k, v in m.items() if k != "channel"}
                for m in _reading.get("maps") or ()
            }
            check(
                f"{_route} script: a surface reads through component plugs and a bump2d",
                _maps
                == {
                    "baseColor": {"file": _tex["crate"]},
                    "roughness": {"file": _tex["packed"], "output": "g"},
                    "metallic": {"file": _tex["packed"]},
                    "normal": {"file": _tex["bumps"]},
                },
                str(_reading),
            )
            # The entry is that reading, bound to what wears it: each map as
            # it is read, its file as _material_files spells it, and no file
            # listed twice.
            _carried = _ns_r["_material_files"](_surface, "M", "aiStandardSurface")
            _entry = _ns_r["_material_entry"](
                _surface, "M", "aiStandardSurface", "M", ["cube"], _carried
            )
            check(
                f"{_route} script: a surface's entry states its maps as they are read",
                {
                    m["channel"]: {k: v for k, v in m.items() if k != "channel"}
                    for m in _entry["maps"]
                }
                == _maps
                and "files" not in _entry
                and "slots" not in _entry
                and "carrier_material" not in _entry
                and _entry["objects"] == ["cube"]
                and _entry["shader_type"] == "aiStandardSurface"
                and ptk.MaterialReading.check(_entry) == []
                and sorted(_carried) == sorted(_tex[s] for s in ("crate", "packed", "bumps")),
                f"{_entry} | {_carried}",
            )
            _renamed = _ns_r["_material_entry"](
                _surface, "M", "aiStandardSurface", "M", ["cube"], _carried, carrier_material="M_fbxsafe"
            )
            check(
                f"{_route} script: an entry names the carrier's material where it is another",
                _renamed.get("carrier_material") == "M_fbxsafe",
                str(_renamed),
            )
            # Values (2026-12-03): what a shader holds beside its maps is in
            # its entry (``props``), in OpenPBR's names; never one a map drives.
            _flat_values = {
                "F.baseColor": [(0.2, 0.4, 0.6)],
                "F.base": 0.75,
                "F.metalness": 0.35,
                "F.specularRoughness": 0.45,
                "F.coat": 0.55,
                "F.specularIOR": 1.33,
                "F.opacity": [(1.0, 1.0, 1.0)],
            }
            _flat = _Network(types={"F": "standardSurface"}, links=[], values=_flat_values)
            _flat_entry = _ns_r["_material_entry"](_flat, "F", "standardSurface", "F", ["cube"], [])
            check(
                f"{_route} script: a surface's entry states the values it holds",
                _flat_entry.get("props")
                == {
                    "base_color": [0.2, 0.4, 0.6],
                    "base_weight": 0.75,
                    "metallic": 0.35,
                    "roughness": 0.45,
                    "coat_weight": 0.55,
                    "specular_ior": 1.33,
                    "opacity": [1.0, 1.0, 1.0],
                }
                and _flat_entry["maps"] == []
                and ptk.MaterialReading.check(_flat_entry) == [],
                str(_flat_entry),
            )
            _beside = _Network(
                _surface.types,
                _surface.links,
                dict(
                    _surface.values,
                    **{"M.baseColor": [(0.2, 0.4, 0.6)], "M.specularRoughness": 0.45, "M.coat": 0.55},
                ),
            )
            check(
                f"{_route} script: a value stands beside a map, never in its place",
                (_ns_r["_material_reading"](_beside, "M", "aiStandardSurface") or {}).get("props")
                == {"coat_weight": 0.55},
                str(_ns_r["_material_reading"](_beside, "M", "aiStandardSurface")),
            )
            _legacy = _Network(types={"L": "lambert"}, links=[], values={"L.color": [(1.0, 0.0, 0.0)]})
            check(
                f"{_route} script: a model FBX states itself states no values",
                "props" not in _ns_r["_material_entry"](_legacy, "L", "lambert", "L", ["cube"], []),
            )

            for _kind in ("StingrayPBS", "ShaderfxShader"):
                _game = _Network(
                    types={"S": _kind, "shell": "file"},
                    links=[("shell.outColor", "S.TEX_color_map")],
                    values=_file_values,
                )
                check(
                    f"{_route} script: a {_kind}'s color slot is stated by its channel",
                    _ns_r["_material_entry"](_game, "S", _kind, "S", [], [_tex["shell"]])["maps"]
                    == [{"channel": "baseColor", "file": _tex["shell"]}],
                )

            # Never fails the conversion: a network it cannot list, or a mayapy
            # that cannot import pythontk, states no channel (the entry is its
            # files alone, placed by their names).
            _files_alone = {
                "name": "M",
                "family": "pbr",
                "maps": [],
                "files": _carried,
                "objects": ["cube"],
                "shader_type": "aiStandardSurface",
            }
            class _Unlistable(_Network):
                def listConnections(self, name, **flags):
                    if "." not in name:
                        raise RuntimeError("unlistable")
                    return super().listConnections(name, **flags)

            _broken = _Unlistable(_surface.types, _surface.links, _surface.values)
            try:
                _unlisted = _ns_r["_material_entry"](
                    _broken, "M", "aiStandardSurface", "M", ["cube"], _carried
                )
            except Exception as error:  # noqa: BLE001 -- the failure is the result
                _unlisted = repr(error)
            check(
                f"{_route} script: an unlistable network's entry is its files alone",
                _unlisted == _files_alone,
                str(_unlisted),
            )
            _held_ptk = sys.modules.get("pythontk")
            sys.modules["pythontk"] = None  # an import of it now raises ImportError
            try:
                _bare = (
                    _ns_r["_material_entry"](
                        _surface, "M", "aiStandardSurface", "M", ["cube"], _carried
                    ),
                    _ns_r["_material_reading"](_surface, "M", "aiStandardSurface"),
                )
            except Exception as error:  # noqa: BLE001 -- the failure is the result
                _bare = repr(error)
            finally:
                sys.modules["pythontk"] = _held_ptk
            check(
                f"{_route} script: without pythontk no channel is stated",
                _bare == (_files_alone, None),
                str(_bare),
            )

            # The parent's root may be a whole site-packages of ANOTHER Python
            # (Blender's, where the toolkit is pip-installed): left leading this
            # mayapy's path, its binary modules would shadow the interpreter's own
            # for the rest of the conversion. It leads only while pythontk loads.
            _foreign = os.path.join(_folder, "parent site-packages")
            os.makedirs(_foreign, exist_ok=True)
            _ns_r["EXTRA_SYS_PATH"] = [_foreign]
            _path_before = list(sys.path)
            try:
                _still_reads = _ns_r["_material_entry"](
                    _surface, "M", "aiStandardSurface", "M", ["cube"], _carried
                )["maps"]
                _path_after = list(sys.path)
            finally:
                sys.path[:] = _path_before
            check(
                f"{_route} script: the parent's root never stays on the path",
                bool(_still_reads) and _path_after == _path_before,
                str([p for p in _path_after if p not in _path_before]),
            )
    # The USD route's collector skipped every material with no texture file
    # ("the native USD material stands"): a surface shader's values are an
    # entry now, a Lambert's still ride the layer (2026-12-03).
    class _Scene(_Network):
        """A network with shading groups and what each is assigned to."""

        def __init__(self, types, links, values, members):
            super().__init__(types, links, values)
            self.members = members

        def ls(self, type=None):
            return [node for node, kind in self.types.items() if kind == type]

        def sets(self, group, query=True):
            return list(self.members.get(group, ()))

        def listRelatives(self, node, parent=True):
            return None

    _usd_scene = _Scene(
        types={
            "FSG": "shadingEngine",
            "F": "standardSurface",
            "LSG": "shadingEngine",
            "L": "lambert",
            "USG": "shadingEngine",
            "U": "standardSurface",
            "GSG": "shadingEngine",
            "G": "lambert",
            "gone": "file",
            "cube": "transform",
            "wall": "transform",
            "label": "transform",
        },
        links=[
            ("F.outColor", "FSG.surfaceShader"),
            ("L.outColor", "LSG.surfaceShader"),
            ("U.outColor", "USG.surfaceShader"),
            ("G.outColor", "GSG.surfaceShader"),
            ("gone.outColor", "G.color"),
        ],
        values={
            "F.baseColor": [(0.2, 0.4, 0.6)],
            "F.metalness": 0.35,
            "U.metalness": 1.0,
            "gone.fileTextureName": "X:/missing/label.png",
            "gone.colorSpace": "sRGB",
            "gone.alphaIsLuminance": False,
            "gone.uvTilingMode": 0,
        },
        members={"FSG": ["cube"], "LSG": ["wall"], "USG": [], "GSG": ["label"]},
    )
    import contextlib as _contextlib
    import io as _io

    _printed = _io.StringIO()
    with _contextlib.redirect_stdout(_printed):
        _usd_entries, _usd_groups = _reader_ns["usd"]["collect_materials"](_usd_scene)
    check(
        "usd script: a surface shader of values alone is an entry; a Lambert's ride the layer",
        [(e["name"], e.get("props"), e["objects"]) for e in _usd_entries if e["name"] != "G"]
        == [("F", {"base_color": [0.2, 0.4, 0.6], "metallic": 0.35}, ["cube"])]
        and sorted(_usd_groups) == ["FSG", "GSG", "LSG", "USG"],
        str(_usd_entries) + str(_usd_groups),
    )
    # Blender's importer makes an image node with no image of a file that is not
    # there, so the path was nowhere in the scene it made (a real one, 2026-12-07).
    check(
        "usd script: a Lambert whose only image is not on disk is an entry that names it",
        [(e["maps"], e["objects"]) for e in _usd_entries if e["name"] == "G"]
        == [([{"channel": "baseColor", "file": "X:/missing/label.png"}], ["label"])],
        str(_usd_entries),
    )
    check(
        "usd script: an unassigned material with no texture is skipped without a line",
        "unassigned" not in _printed.getvalue(),
        _printed.getvalue(),
    )

    check(
        "engine: the USD branch renames SG materials and replays the manifest",
        "_apply_usd_materials(manifest, imported)"
        in _inspect.getsource(MayaSceneImport.import_payload),
    )

    _payload_src = _inspect.getsource(MayaSceneImport.import_payload)
    check(
        "bake template: USD sidecar replay is loud (no flattened .blend saved)",
        "_rollback_import(imported)" in _payload_src
        and "Instance rebuild failed; meshes stay independent" not in _payload_src
        and "_exit(1)" in bake_txt
        and bake_txt.index("_exit(1)") > bake_txt.index("traceback.print_exc()"),
    )
    check(
        "engine: materials-scope Empty stripped (prim-path keyed)",
        "_strip_materials_scope(imported, src)" in _payload_src,
    )

    import ast as _ast

    _fn = next(
        (
            n
            for n in _ast.walk(_ast.parse(usd_txt))
            if isinstance(n, _ast.FunctionDef) and n.name == "_sanitize_prim_name"
        ),
        None,
    )
    if _fn is None:
        check("USD template: _sanitize_prim_name extractable", False)
    else:
        _ns = {"re": __import__("re")}
        exec(compile(_ast.Module(body=[_fn], type_ignores=[]), "<tmpl>", "exec"), _ns)
        _san = _ns["_sanitize_prim_name"]
        # Pinned against live probes: mayaUSDExport flattens ':' (namespaces) and
        # Blender's exporter PREFIXES a leading digit (TfMakeValidIdentifier
        # replaces it -- the templates must match the DCC, not Tf).
        check(
            "sanitizer matches the probed exporter behavior",
            _san("ref:nsCube") == "ref_nsCube"
            and _san("Chair.001") == "Chair_001"
            and _san("1digit") == "_1digit"
            and _san("") == "_",
            f"{_san('ref:nsCube')}/{_san('Chair.001')}/{_san('1digit')}",
        )
        # The source-side direction: the copy and the method it mirrors answer
        # alike on every probe, so a change to UsdUtils.sanitize_prim_name fails
        # here too -- the literals above only catch the COPY drifting. The DCC-twin
        # ledger (m3trik check_dcc_twins.py) ties this UsdUtils to mayatk's.
        from blendertk.env_utils.usd import UsdUtils as _BtkUsd

        _probes = (
            "ref:nsCube",
            "Chair.001",
            "1digit",
            "",
            "a b-c",
            "café",
            "__x",
            "ns:sub:leaf",
            "9",
            "ok_name",
        )
        check(
            "sanitizer copy answers like btk.UsdUtils.sanitize_prim_name on every probe",
            [_san(n) for n in _probes]
            == [_BtkUsd.sanitize_prim_name(n) for n in _probes],
            str([(n, _san(n), _BtkUsd.sanitize_prim_name(n)) for n in _probes]),
        )

    # No USD write ships a data_export carrier, the plain pass included (mayatk
    # unreachable in the Maya the pull launches): its records cross as the
    # manifest's sections, read before the export. Added: 2026-12-04
    _usd_fns = [
        n
        for n in _ast.parse(usd_txt).body
        if isinstance(n, _ast.FunctionDef) and n.name in ("export_usd", "drop_carriers")
    ]
    _calls = []

    class _PlainCmds:
        def ls(self, *names, **flags):
            _calls.append(("ls", names, flags.get("type")))
            return ["|kit|data_export", "|MOD:data_export"]

        def delete(self, nodes):
            _calls.append(("delete", list(nodes)))

        def mayaUSDExport(self, **kwargs):
            _calls.append(("export", kwargs.get("file")))

    _ns = {"OUT_PART": "out.part.usd", "sys": sys, "re": __import__("re")}
    exec(compile(_ast.Module(body=_usd_fns, type_ignores=[]), "<tmpl>", "exec"), _ns)
    _blocked = {"mayatk": None, "mayatk.env_utils": None, "mayatk.env_utils.usd": None}
    _saved = {k: sys.modules.get(k) for k in _blocked}
    sys.modules.update(_blocked)
    try:
        _ns["export_usd"](_PlainCmds())
    except Exception as _err:  # noqa: BLE001 -- a failure is the check's detail
        _calls.append(("raised", repr(_err)))
    finally:
        for _k, _v in _saved.items():
            if _v is None:
                sys.modules.pop(_k, None)
            else:
                sys.modules[_k] = _v
    _kinds = [c[0] for c in _calls]
    check(
        "USD template: the plain pass deletes every data_export carrier before it writes",
        "delete" in _kinds
        and "export" in _kinds
        and _kinds.index("delete") < _kinds.index("export")
        and ["|kit|data_export", "|MOD:data_export"] in [c[1] for c in _calls if c[0] == "delete"],
        str(_calls),
    )

    # import leg: a USD conversion without its sidecar must fail BEFORE importing.
    _usd_stub = os.path.join(tempfile.gettempdir(), "btk_strict_nomanifest.usda")
    with open(_usd_stub, "w") as f:
        f.write("#usda 1.0\n")

    class _NoManifestStub(MayaSceneImport):
        def _cached_conversion(self, s, **kw):
            return SimpleNamespace(path=_usd_stub, scratch=None, hit=False)

    try:
        _NoManifestStub().import_scene("X:/nope/scene.ma", via="usd", use_cache=False)
        check("USD leg: missing sidecar fails the import", False)
    except RuntimeError as e:
        check(
            "USD leg: missing sidecar fails the import",
            "manifest" in str(e).lower(),
            str(e),
        )
    except Exception as e:  # noqa: BLE001
        check("USD leg: missing sidecar fails the import", False, repr(e))
    finally:
        os.remove(_usd_stub)

    # bake leg: bake_scene(via="usd") must refuse to bake without the sidecar.
    _bake_usd = os.path.join(tempfile.gettempdir(), "btk_strict_bake.usda")
    with open(_bake_usd, "w") as f:
        f.write("#usda 1.0\n")
    _bake_src = os.path.join(tempfile.gettempdir(), "btk_strict_bake_src.ma")
    with open(_bake_src, "w") as f:
        f.write("//Maya ASCII scene\n")
    _bake_ran = {}

    class _BakeManifestStub(MayaSceneImport):
        def _cached_conversion(self, s, **kw):
            return SimpleNamespace(path=_bake_usd, scratch=None, hit=False)

        @staticmethod
        def _run_bake_script(
            app_exe, script_text, *, artifact, timeout, env=None, on_output=None
        ):
            _bake_ran["ran"] = True
            with open(artifact, "wb") as fh:
                fh.write(b"blend-bytes")
            return ptk.ScriptRunResult(artifact, 0, "stub", 0.1, "stub.py")

        def require_mayapy(self):
            return "stub_mayapy"

        def require_blender(self):
            return "stub_blender"

    _baked2 = None
    try:
        _BakeManifestStub().bake_scene(
            _bake_src, via="usd", use_cache=False, project=_bake_proj
        )
        check("bake_scene: USD intermediate without sidecar refuses to bake", False)
    except RuntimeError as e:
        check(
            "bake_scene: USD intermediate without sidecar refuses to bake",
            "manifest" in str(e).lower() and "ran" not in _bake_ran,
            str(e),
        )
    except Exception as e:  # noqa: BLE001
        check(
            "bake_scene: USD intermediate without sidecar refuses to bake",
            False,
            repr(e),
        )
    try:
        import json as _json

        with open(_bake_usd + ".manifest.json", "w") as f:
            _json.dump({"version": 2, "format": "paths", "instances": []}, f)
        _baked2 = _BakeManifestStub().bake_scene(
            _bake_src, via="usd", use_cache=False, project=_bake_proj
        )
        check(
            "bake_scene: USD intermediate WITH sidecar bakes",
            _bake_ran.get("ran") and _baked2.endswith(".blend"),
        )
    finally:
        import shutil as _shutil_bp

        for p in [_bake_usd, _bake_usd + ".manifest.json", _bake_src]:
            if p and os.path.exists(p):
                os.remove(p)
        _shutil_bp.rmtree(_bake_proj, ignore_errors=True)

    # ---- behavioral (needs bpy): strict path matching + atomic rollback -------
    try:
        import bpy

        _HAVE_BPY = True
    except Exception:  # noqa: BLE001 -- also runs under the workspace .venv
        _HAVE_BPY = False

    if _HAVE_BPY:
        import json as _json

        bpy.ops.wm.read_factory_settings(use_empty=True)

        def _mk_mesh(name):
            m = bpy.data.meshes.new(name)
            m.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
            return m

        def _mk_obj(name, data=None, parent=None):
            o = bpy.data.objects.new(name, data)
            bpy.context.scene.collection.objects.link(o)
            o.parent = parent
            return o

        _g1 = _mk_obj("g1")
        _w1 = _mk_obj("wheel", _mk_mesh("M1"), _g1)
        _g2 = _mk_obj("g2")
        # Simulates Blender's collision rename of the second /g2/wheel prim.
        _w2 = _mk_obj("wheel.001", _mk_mesh("M2"), _g2)
        _c1 = _mk_obj("Chair_001", _mk_mesh("M3"))
        _c2 = _mk_obj("Chair_002", _mk_mesh("M4"))
        _matA = bpy.data.materials.new("strict_A")
        _matB = bpy.data.materials.new("strict_B")
        _c1.data.materials.append(_matA)
        _c2.data.materials.append(_matB)

        _mpath = os.path.join(tempfile.gettempdir(), "btk_strict_replay.manifest.json")
        with open(_mpath, "w") as f:
            _json.dump(
                {
                    "version": ptk.HandoffManifest.VERSION,
                    "format": "paths",
                    "instances": [
                        ["/g1/wheel", "/g2/wheel"],
                        ["/Chair_001", "/Chair_002"],
                    ],
                },
                f,
            )
        _eng2 = MayaSceneImport()
        try:
            _relinked = _eng2._apply_instance_manifest(
                _mpath, [_g1, _w1, _g2, _w2, _c1, _c2]
            )
            check(
                "strict replay: duplicate leaf names resolved by PATH through the "
                ".001 rename",
                _relinked == 2 and _w2.data is _w1.data,
            )
            check(
                "strict replay: root-level group shares one datablock",
                _c2.data is _c1.data,
            )
            check(
                "strict replay: per-instance material survives via OBJECT slot",
                _c2.material_slots[0].link == "OBJECT"
                and _c2.material_slots[0].material is _matB,
            )
        except Exception as e:  # noqa: BLE001
            check("strict replay: path-matched rebuild", False, repr(e))
        finally:
            os.remove(_mpath)

        # Per-face materials survive the share. The face -> slot map lives on the
        # MESH, so the relink hands a follower the master's map; comparing slot
        # LISTS left a whole-Red follower beside a Wood + Metal master half Red,
        # half Metal, and a follower with the two materials swapped took the
        # master's split (measured).
        _cube_v = [(x, y, z) for x in (0, 1) for y in (0, 1) for z in (0, 1)]
        _cube_f = [
            (0, 1, 3, 2),
            (4, 6, 7, 5),
            (0, 4, 5, 1),
            (2, 3, 7, 6),
            (0, 2, 6, 4),
            (1, 5, 7, 3),
        ]

        def _mk_split(name, mats, slot_of_face):
            me = bpy.data.meshes.new(name + "_mesh")
            me.from_pydata(_cube_v, [], _cube_f)
            for m in mats:
                me.materials.append(m)
            for f, poly in enumerate(me.polygons):
                poly.material_index = slot_of_face(f)
            return _mk_obj(name, me)

        def _face_mats(o):
            return [o.material_slots[p.material_index].material for p in o.data.polygons]

        _wood = bpy.data.materials.new("split_Wood")
        _metal = bpy.data.materials.new("split_Metal")
        _red = bpy.data.materials.new("split_Red")
        _halves = lambda f: 0 if f < 3 else 1  # noqa: E731
        for _n, (_label, _follower) in enumerate(
            (
                ("an identical split", ([_wood, _metal], _halves)),
                ("a whole-object material", ([_red], lambda f: 0)),
                ("the two materials swapped", ([_wood, _metal], lambda f: 1 - _halves(f))),
                # Crosses the master's slots: the shared mesh's slots are refined.
                ("a finer split of its own", ([_wood, _metal, _red], lambda f: f // 2)),
            )
        ):
            _a = _mk_split(f"Split{_n}_001", [_wood, _metal], _halves)
            _b = _mk_split(f"Split{_n}_002", *_follower)
            _want = {o.name: _face_mats(o) for o in (_a, _b)}
            with open(_mpath, "w") as f:
                _json.dump(
                    {
                        "version": ptk.HandoffManifest.VERSION,
                        "format": "paths",
                        "instances": [[f"/Split{_n}_001", f"/Split{_n}_002"]],
                    },
                    f,
                )
            try:
                _eng2._apply_instance_manifest(_mpath, [_a, _b])
                _got = {o.name: _face_mats(o) for o in (_a, _b)}
                check(
                    f"strict replay: a per-face split survives beside {_label}",
                    _b.data == _a.data and _got == _want,
                    f"want {_want} got {_got}",
                )
            except Exception as e:  # noqa: BLE001
                check(f"strict replay: a per-face split beside {_label}", False, repr(e))
            finally:
                os.remove(_mpath)

        # Unmatched member -> loud failure naming the path.
        with open(_mpath, "w") as f:
            _json.dump(
                {
                    "version": ptk.HandoffManifest.VERSION,
                    "format": "paths",
                    "instances": [["/Chair_001", "/Ghost"]],
                },
                f,
            )
        try:
            _eng2._apply_instance_manifest(_mpath, [_c1, _c2])
            check("strict replay: unmatched member raises", False)
        except RuntimeError as e:
            check("strict replay: unmatched member raises", "/Ghost" in str(e), str(e))
        finally:
            os.remove(_mpath)

        # The gate is the SPELLING, not the version (2026-09-17). A "names"
        # sidecar was written by a BLENDER producer, whose members are object
        # names; replaying it here -- where members are Maya DAG paths -- matches
        # nothing, and a silently flat scene only betrays itself when an artist
        # edits one "instance" and its siblings do not follow.
        with open(_mpath, "w") as f:
            _json.dump(
                {"version": ptk.HandoffManifest.VERSION, "format": "names", "instances": [["Chair_001"]]}, f
            )
        try:
            _eng2._apply_instance_manifest(_mpath, [_c1])
            check("strict replay: a foreign spelling is refused", False)
        except RuntimeError as e:
            check(
                "strict replay: a foreign spelling is refused",
                "names" in str(e),
                str(e),
            )
        finally:
            os.remove(_mpath)

        # No `format` at all: pre-2026-09-17 documents, and anything hand-rolled.
        with open(_mpath, "w") as f:
            _json.dump({"version": ptk.HandoffManifest.VERSION, "instances": [["Chair_001"]]}, f)
        try:
            _eng2._apply_instance_manifest(_mpath, [_c1])
            check("strict replay: a sidecar spelling nothing is refused", False)
        except RuntimeError:
            check("strict replay: a sidecar spelling nothing is refused", True)
        finally:
            os.remove(_mpath)

        # And the half of that decision which is easy to lose: `version` names
        # the SCHEMA now, so it must not quietly become a dialect gate again. A
        # group needs two members to mean anything, so this is a real replay
        # that has to SUCCEED -- a refusal here would be the old gate returning.
        # (A payload's manifest of another version is refused whole, where it is read.)
        _old = {"version": 1, "format": "paths", "instances": [["/Chair_001", "/Chair_002"]]}
        try:
            _eng2._apply_instance_manifest(_old, [_c1, _c2])
            check("strict replay: the version alone never refuses", True)
        except RuntimeError as e:
            check("strict replay: the version alone never refuses", False, str(e))

        # No route may reintroduce a per-carrier version number: until
        # 2026-09-17 the FBX route wrote 1 and the USD route 2 although the
        # schema was identical, so `version` named the CARRIER and a real schema
        # change had no number left to turn.
        import re as _re_ver

        _ver_bad = []
        _btk_bridge_dir = str(_IMPORT_TEMPLATE.parent.parent)
        for _pname in (
            os.path.join("templates", "_import_scene.py"),
            os.path.join("templates", "_import_scene_usd.py"),
            "_maya_bridge.py",
        ):
            _ppath = os.path.join(_btk_bridge_dir, _pname)
            with open(_ppath, encoding="utf-8") as _fh:
                _text = _fh.read()
            _found = _re_ver.findall(r'"version":\s*(\d+)', _text)
            # A producer building through ``HandoffManifest`` writes the class's
            # own number (``VERSION_KEY: HandoffManifest.VERSION``), and a
            # template the number its renderer fills in (``__MANIFEST_VERSION__``):
            # neither can drift, so the spelling counts as writing the version.
            _symbolic = _re_ver.search(
                r"VERSION_KEY\s*:\s*[\w.]*\bVERSION\b|"
                r'"version":\s*__MANIFEST_VERSION__',
                _text,
            )
            if not _found and not _symbolic:
                _ver_bad.append(f"{_pname}: writes no version")
            _ver_bad += [
                f"{_pname}: writes {_v}"
                for _v in _found
                if _v != str(ptk.HandoffManifest.VERSION)
            ]
        check(
            "manifest: every producer writes the one document version",
            not _ver_bad,
            "; ".join(_ver_bad),
        )

        # ---- materials-scope Empty strip (prim-path keyed, never name-keyed) --
        _scope_usda = os.path.join(tempfile.gettempdir(), "btk_strict_scope.usda")
        with open(_scope_usda, "w") as f:
            f.write(
                "#usda 1.0\n"
                'def Scope "mtl" {\n'
                '    def Material "M1" {}\n'
                "}\n"
                'def Mesh "Probe_Cube" {\n'
                "    int[] faceVertexCounts = [3]\n"
                "    int[] faceVertexIndices = [0, 1, 2]\n"
                "    point3f[] points = [(0,0,0), (1,0,0), (0,1,0)]\n"
                "}\n"
            )
        from blendertk.env_utils.usd import UsdUtils

        bpy.ops.wm.read_factory_settings(use_empty=True)
        _user_mtl = _mk_obj("mtl")  # a user's own object legitimately named mtl
        _imp = UsdUtils.import_usd(_scope_usda)
        _scope_empties = [o for o in _imp if o.type == "EMPTY"]
        check(
            "usd import materializes the materials Scope as an Empty (the defect)",
            len(_scope_empties) == 1,
            str([o.name for o in _imp]),
        )
        _kept = _eng2._strip_materials_scope(_imp, _scope_usda)
        check(
            "scope strip: the Scope Empty is removed from the import",
            all(o.type != "EMPTY" for o in _kept)
            and any(o.type == "MESH" for o in _kept),
            str([o.name for o in _kept]),
        )
        check(
            "scope strip: the user's own 'mtl' object survives",
            any(o is _user_mtl for o in bpy.data.objects.values()),
        )
        os.remove(_scope_usda)

        # An Xform named mtl carrying real geometry is NOT a materials scope.
        _xform_usda = os.path.join(tempfile.gettempdir(), "btk_strict_xform.usda")
        with open(_xform_usda, "w") as f:
            f.write(
                "#usda 1.0\n"
                'def Xform "mtl" {\n'
                '    def Mesh "sub" {\n'
                "        int[] faceVertexCounts = [3]\n"
                "        int[] faceVertexIndices = [0, 1, 2]\n"
                "        point3f[] points = [(0,0,0), (1,0,0), (0,1,0)]\n"
                "    }\n"
                "}\n"
            )
        bpy.ops.wm.read_factory_settings(use_empty=True)
        _imp2 = UsdUtils.import_usd(_xform_usda)
        _kept2 = _eng2._strip_materials_scope(_imp2, _xform_usda)
        check(
            "scope strip: an Xform named mtl with geometry is untouched",
            len(_kept2) == len(_imp2),
            str([o.name for o in _imp2]),
        )
        os.remove(_xform_usda)

        # A materials Scope NESTED under an exported root (what a SELECTION export
        # -- the send direction -- writes) is stripped too; prim-path keyed.
        _nested_usda = os.path.join(
            tempfile.gettempdir(), "btk_strict_nested_scope.usda"
        )
        with open(_nested_usda, "w") as f:
            f.write(
                "#usda 1.0\n"
                'def Xform "asset_grp" {\n'
                '    def Mesh "wall" {\n'
                "        int[] faceVertexCounts = [3]\n"
                "        int[] faceVertexIndices = [0, 1, 2]\n"
                "        point3f[] points = [(0,0,0), (1,0,0), (0,1,0)]\n"
                "    }\n"
                '    def Scope "mtl" {\n'
                '        def Material "wall_mat" {\n'
                "        }\n"
                "    }\n"
                "}\n"
            )
        bpy.ops.wm.read_factory_settings(use_empty=True)
        _imp3 = UsdUtils.import_usd(_nested_usda)
        _imp3_names = [o.name for o in _imp3]  # before the strip frees one
        _kept3 = _eng2._strip_materials_scope(_imp3, _nested_usda)
        check(
            "scope strip: a materials Scope nested under the exported root is removed",
            sorted(o.name for o in _kept3) == ["asset_grp", "wall"]
            and "mtl" not in bpy.data.objects,
            str(_imp3_names) + " -> " + str([o.name for o in _kept3]),
        )
        os.remove(_nested_usda)

        # ---- SG-named USD materials get their shader's name back ----------------
        _rn_manifest = os.path.join(
            tempfile.gettempdir(), "btk_usd_rename.manifest.json"
        )
        with open(_rn_manifest, "w", encoding="utf-8") as f:
            _json.dump(
                {
                    "shading_groups": {
                        "wall_matSG": "wall_mat",
                        "post_matSG": "taken_mat",
                    }
                },
                f,
            )
        bpy.ops.wm.read_factory_settings(use_empty=True)
        _taken = bpy.data.materials.new("taken_mat")  # a scene object WEARS this name
        _mk_obj("bystander", _mk_mesh("RN0")).data.materials.append(_taken)
        _orphan = bpy.data.materials.new("wall_mat")  # nobody wears this leftover
        _rn_obj = _mk_obj("wall", _mk_mesh("RN1"))
        _rn_obj.data.materials.append(bpy.data.materials.new("wall_matSG"))
        _rn_obj2 = _mk_obj("post", _mk_mesh("RN2"))
        _rn_obj2.data.materials.append(bpy.data.materials.new("post_matSG"))
        _renamed = _eng2._rename_usd_materials(_rn_manifest, [_rn_obj, _rn_obj2])
        check(
            "usd rename: wall_matSG -> wall_mat (unworn leftover purged); a WORN name is left alone",
            _renamed == 1
            and _rn_obj.data.materials[0].name == "wall_mat"
            and _rn_obj.data.materials[0] is not _orphan
            and _rn_obj2.data.materials[0].name == "post_matSG"
            and _taken.name == "taken_mat",
            f"{_renamed} {_rn_obj.data.materials[0].name} {_rn_obj2.data.materials[0].name}",
        )
        _eng2._apply_usd_materials(
            _rn_manifest, [_rn_obj, _rn_obj2]
        )  # no materials section: no-op, no raise
        check("usd materials: a manifest without entries is a quiet no-op", True)
        os.remove(_rn_manifest)

        # One Maya material feeding TWO shading groups arrives as two Blender
        # materials; they fold onto one (the FBX route's one-per-source rule).
        _mg_manifest = os.path.join(
            tempfile.gettempdir(), "btk_usd_merge.manifest.json"
        )
        with open(_mg_manifest, "w", encoding="utf-8") as f:
            _json.dump(
                {"shading_groups": {"e2e_ssSG": "e2e_ss", "e2e_ssSG2": "e2e_ss"}}, f
            )
        bpy.ops.wm.read_factory_settings(use_empty=True)
        _mg_a = _mk_obj("a", _mk_mesh("MG1"))
        _mg_a.data.materials.append(bpy.data.materials.new("e2e_ssSG"))
        _mg_b = _mk_obj("b", _mk_mesh("MG2"))
        _mg_b.data.materials.append(bpy.data.materials.new("e2e_ssSG2"))
        _mg_changed = _eng2._rename_usd_materials(_mg_manifest, [_mg_a, _mg_b])
        check(
            "usd rename: per-shading-group duplicates fold onto ONE named material",
            _mg_changed == 2
            and _mg_a.data.materials[0] is _mg_b.data.materials[0]
            and _mg_a.data.materials[0].name == "e2e_ss"
            and "e2e_ssSG2" not in bpy.data.materials,
            f"{_mg_changed} {_mg_a.data.materials[0].name} {_mg_b.data.materials[0].name}",
        )
        # ...whatever the slot order: a material already bearing the name wins
        # even when it is visited AFTER its SG-named twin.
        with open(_mg_manifest, "w", encoding="utf-8") as f:
            _json.dump(
                {"shading_groups": {"e2e_ssSG": "e2e_ss", "e2e_ss": "e2e_ss"}}, f
            )
        bpy.ops.wm.read_factory_settings(use_empty=True)
        _mg_a = _mk_obj("a", _mk_mesh("MG1"))
        _mg_a.data.materials.append(bpy.data.materials.new("e2e_ssSG"))
        _mg_b = _mk_obj("b", _mk_mesh("MG2"))
        _mg_b.data.materials.append(bpy.data.materials.new("e2e_ss"))
        _mg_changed = _eng2._rename_usd_materials(_mg_manifest, [_mg_a, _mg_b])
        check(
            "usd rename: the SG-named twin folds onto the already-named material regardless of order",
            _mg_changed == 1
            and _mg_a.data.materials[0] is _mg_b.data.materials[0]
            and _mg_b.data.materials[0].name == "e2e_ss"
            and "e2e_ssSG" not in bpy.data.materials,
            f"{_mg_changed} {_mg_a.data.materials[0].name} {_mg_b.data.materials[0].name}",
        )
        os.remove(_mg_manifest)

        # ---- atomic rollback: a failed replay removes everything it imported --
        _rb_usda = os.path.join(tempfile.gettempdir(), "btk_strict_rollback.usda")
        with open(_rb_usda, "w") as f:
            f.write(
                "#usda 1.0\n"
                'def Mesh "Chair_001" {\n'
                "    int[] faceVertexCounts = [3]\n"
                "    int[] faceVertexIndices = [0, 1, 2]\n"
                "    point3f[] points = [(0,0,0), (1,0,0), (0,1,0)]\n"
                "}\n"
            )
        with open(_rb_usda + ".manifest.json", "w") as f:
            _json.dump(
                {
                    "version": ptk.HandoffManifest.VERSION,
                    "format": "paths",
                    "instances": [["/Chair_001", "/Ghost_777"]],
                },
                f,
            )

        class _RollbackStub(MayaSceneImport):
            def _cached_conversion(self, s, **kw):
                return SimpleNamespace(path=_rb_usda, scratch=None, hit=False)

        bpy.ops.wm.read_factory_settings(use_empty=True)
        _before = set(bpy.data.objects)
        try:
            _RollbackStub().import_scene(
                "X:/nope/scene.ma", via="usd", use_cache=False, cleanup=False
            )
            check("USD leg: failed replay raises", False)
        except RuntimeError:
            check("USD leg: failed replay raises", True)
        except Exception as e:  # noqa: BLE001
            check("USD leg: failed replay raises", False, repr(e))
        check(
            "USD leg: failed replay rolls the import back out of the scene",
            set(bpy.data.objects) == _before,
            str([o.name for o in bpy.data.objects if o not in _before]),
        )
        for p in (_rb_usda, _rb_usda + ".manifest.json"):
            if os.path.exists(p):
                os.remove(p)

        # ---- name reclaim (real Blender datablock naming) --------------------
        # A rebuilt material is necessarily created while the FBX-carried one
        # still owns the name, so Blender hands it "M_x.001"; once the FBX one
        # is purged the name is free and must be taken back. Left unclaimed, the
        # suffix rides into the next hand-off and compounds -- names are the
        # binding for a game-engine-bound asset (live production report).
        bpy.ops.wm.read_factory_settings(use_empty=True)
        _engine = MayaSceneImport(log_level="WARNING")

        _clashed = bpy.data.materials.new("M_claim.001")
        _engine._claim_material_name(_clashed, "M_claim")
        check(
            "name reclaim: a freed source name is taken back",
            _clashed.name == "M_claim",
        )

        _holder = bpy.data.materials.new("M_held")
        _other = bpy.data.materials.new("M_held.001")
        _engine._claim_material_name(_other, "M_held")
        check(
            "name reclaim: a name still in use is never stolen",
            _other.name == "M_held.001" and _holder.name == "M_held",
            f"{_other.name} / {_holder.name}",
        )

        # ---- Maya groups arrive invisible (live user report) ------------------
        # A Maya group draws nothing in its viewport, but its FBX null lands as a
        # full-size PLAIN_AXES Empty. The node-type tagger (the one path every
        # Maya->Blender route funnels through: direct import, the reference bake,
        # mayatk's round-trip templates) shrinks a tagged group to the property's
        # hard minimum -- invisible, yet still selectable and transformable, and
        # with its display TYPE untouched (the send-back classification keys on
        # it). Locators keep the importer's display: Maya draws those.
        from blendertk.node_utils._node_utils import NodeUtils as _GroupNodeUtils

        MAYA_GROUP_EMPTY_DISPLAY_SIZE = _GroupNodeUtils.MAYA_GROUP_DISPLAY_SIZE

        bpy.ops.wm.read_factory_settings(use_empty=True)
        _grp = _mk_obj("asset_GRP")
        _grp_dup = _mk_obj("asset_GRP.001")  # Blender's collision rename of a twin
        _loc = _mk_obj("snap_LOC")
        _body = _mk_obj("body", _mk_mesh("M_body"), _grp)
        for _o in (_grp, _grp_dup, _loc):
            _o.empty_display_size = 1.0  # what the FBX importer hands us
        _tag_manifest = os.path.join(tempfile.gettempdir(), "btk_grp_tag.manifest.json")
        with open(_tag_manifest, "w") as f:
            _json.dump(
                {
                    "version": ptk.HandoffManifest.VERSION,
                    "transforms": {
                        "asset_GRP": "group",
                        "snap_LOC": "locator",
                        "body": "group",  # a MESH is never an Empty -- must be skipped
                    },
                },
                f,
            )
        try:
            _tagged = MayaSceneImport._tag_maya_node_types(
                _tag_manifest, [_grp, _grp_dup, _loc, _body]
            )
        finally:
            os.remove(_tag_manifest)
        check(
            "group tag: Maya groups shrink to the invisible display size",
            _tagged == 3
            and abs(_grp.empty_display_size - MAYA_GROUP_EMPTY_DISPLAY_SIZE) < 1e-9
            and abs(_grp_dup.empty_display_size - MAYA_GROUP_EMPTY_DISPLAY_SIZE) < 1e-9
            and _grp["maya_node_type"] == "group",
            f"tagged={_tagged} grp={_grp.empty_display_size} dup={_grp_dup.empty_display_size}",
        )
        check(
            "group tag: locators keep the importer's display size",
            _loc.empty_display_size == 1.0 and _loc["maya_node_type"] == "locator",
            f"loc={_loc.empty_display_size}",
        )
        check(
            "group tag: display TYPE untouched (send-back classification keys on it)",
            _grp.empty_display_type == "PLAIN_AXES",
            _grp.empty_display_type,
        )
        check(
            "group tag: a shrunk group is size-hidden, never visibility-hidden",
            not _grp.hide_viewport and not _grp.hide_get() and not _grp.hide_select,
        )
        check(
            "group tag: a mesh named like a group is never tagged",
            "maya_node_type" not in _body.keys(),
        )
        check(
            "group tag: the constant is Blender's hard minimum (sub-pixel, still drawn)",
            abs(
                _grp.bl_rna.properties["empty_display_size"].hard_min
                - MAYA_GROUP_EMPTY_DISPLAY_SIZE
            )
            < 1e-9,
            str(_grp.bl_rna.properties["empty_display_size"].hard_min),
        )

        # ---- scene settings: the manifest's ``scene`` section + file fallbacks ----
        # Measured before this existed: the USD route dropped the fps (30 -> 24),
        # the FBX route the range (1-250) -- a Maya scene never kept its clock.
        from blendertk.env_utils.fbx_utils import FbxUtils
        from blendertk.env_utils.usd import UsdUtils

        _tmp_scene = tempfile.mkdtemp(prefix="btk_scene_settings_")
        _rec = {
            "fps": 30.0,
            "frame_start": 10.0,
            "frame_end": 90.0,
            "anim_start": 5.0,
            "anim_end": 100.0,
            "frame_current": 42.0,
        }
        _man = os.path.join(_tmp_scene, "x.fbx.manifest.json")
        with open(_man, "w", encoding="utf-8") as fh:
            _json.dump({"version": ptk.HandoffManifest.VERSION, "materials": [], "scene": _rec}, fh)
        bpy.ops.wm.read_factory_settings(use_empty=True)
        _scn = bpy.context.scene
        _got = MayaSceneImport()._apply_scene_manifest(_man, None, frame_offset=1.0)
        check(
            "scene manifest: fps adopted",
            _scn.render.fps == 30 and _scn.render.fps_base == 1.0,
        )
        check(
            "scene manifest: ranges shifted by the FBX importer's anim_offset",
            (_scn.frame_start, _scn.frame_end) == (6, 101)
            and (_scn.frame_preview_start, _scn.frame_preview_end) == (11, 91)
            and _scn.use_preview_range
            and _scn.frame_current == 43,
            f"{_scn.frame_start}-{_scn.frame_end} / {_scn.frame_preview_start}-{_scn.frame_preview_end} @ {_scn.frame_current}",
        )
        check("scene manifest: the applied record is returned", _got.get("fps") == 30.0)
        # ...and at the offset the pull actually resolves (FBX_IMPORT_OPTIONS pins
        # anim_offset to 0.0) the clock is adopted VERBATIM. This is the check that
        # fails if the +1 ever comes back: a round trip drifted a frame per hop
        # while the importer's default shifted the curves and this shifted to match.
        bpy.ops.wm.read_factory_settings(use_empty=True)
        _scn = bpy.context.scene
        MayaSceneImport()._apply_scene_manifest(_man, None, frame_offset=0.0)
        check(
            "scene manifest: at the pull's pinned offset the clock is adopted verbatim",
            (_scn.frame_start, _scn.frame_end) == (5, 100)
            and (_scn.frame_preview_start, _scn.frame_preview_end) == (10, 90)
            and _scn.frame_current == 42,
            f"{_scn.frame_start}-{_scn.frame_end} / {_scn.frame_preview_start}-{_scn.frame_preview_end} @ {_scn.frame_current}",
        )
        check(
            "scene manifest: no manifest, no intermediate -> nothing applied, no raise",
            MayaSceneImport()._apply_scene_manifest(None, None) == {},
        )

        # File fallbacks: an FBX / USD written at 30 fps over 10-90 by Blender itself.
        bpy.ops.wm.read_factory_settings(use_empty=True)
        _scn = bpy.context.scene
        _scn.render.fps, _scn.render.fps_base = 30, 1.0
        _scn.frame_start, _scn.frame_end = 10, 90
        bpy.ops.mesh.primitive_cube_add()
        _anim_cube = bpy.context.active_object
        _anim_cube.name = "anim_cube"
        _anim_cube.location.x = 0.0
        _anim_cube.keyframe_insert("location", frame=10)
        _anim_cube.location.x = 2.0
        _anim_cube.keyframe_insert("location", frame=90)
        _fbx_out = os.path.join(_tmp_scene, "clock.fbx")
        FbxUtils.export(
            _fbx_out,
            objects=[_anim_cube],
            bake_anim=True,
            bake_anim_use_nla_strips=False,
            bake_anim_use_all_actions=False,
        )
        _fbx_rec = FbxUtils.scene_settings(_fbx_out)
        check(
            "FbxUtils.scene_settings: fps + animation span from GlobalSettings",
            _fbx_rec.get("fps") == 30.0
            and (_fbx_rec.get("anim_start"), _fbx_rec.get("anim_end")) == (10, 90),
            f"{_fbx_rec}",
        )
        check(
            "FbxUtils.scene_settings: unreadable file -> {}",
            FbxUtils.scene_settings(_man) == {},
        )
        _usd_out = os.path.join(_tmp_scene, "clock.usdc")
        UsdUtils.export(_usd_out, objects=[_anim_cube], export_animation=True)
        _usd_rec = UsdUtils.scene_settings(_usd_out)
        check(
            "UsdUtils.scene_settings: fps + authored range from the stage",
            _usd_rec.get("fps") == 30.0
            and (_usd_rec.get("anim_start"), _usd_rec.get("anim_end")) == (10, 90),
            f"{_usd_rec}",
        )
        check(
            "UsdUtils.scene_settings: unreadable file -> {}",
            UsdUtils.scene_settings(_man) == {},
        )

        # Fallback path through the engine: no manifest -> the file's own record
        # (fps from the FBX, no shift on the USD route).
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport()._apply_scene_manifest(None, _usd_out)
        check(
            "scene fallback: USD stage record adopted 1:1",
            bpy.context.scene.render.fps == 30
            and (bpy.context.scene.frame_start, bpy.context.scene.frame_end)
            == (10, 90),
        )

        # USD animation ownership: Blender's importer streams animated xforms from
        # the file through a TRANSFORM_CACHE constraint -- a by-path dependency on
        # a temp intermediate the cache lifecycle deletes. The engine bakes it to keys.
        bpy.ops.wm.read_factory_settings(use_empty=True)
        _usd_objs = UsdUtils.import_usd(_usd_out)
        _cached = [
            o
            for o in _usd_objs
            if any(c.type == "TRANSFORM_CACHE" for c in o.constraints)
        ]
        check(
            "USD import streams animation through a Transform Cache (the premise)",
            len(_cached) == 1,
            f"{[(o.name, [c.type for c in o.constraints]) for o in _usd_objs]}",
        )
        # The bake must write INTO the action the object already has: with a fresh
        # one the engine ASSIGNS it and whatever was there is gone -- and on a USD
        # pull that is the visibility apply_visibility keys at import time.
        if _cached:
            _cached[0].hide_viewport = True
            _cached[0].keyframe_insert("hide_viewport", frame=10)
            _cached[0].hide_viewport = False
            _cached[0].keyframe_insert("hide_viewport", frame=50)
        _baked_n = MayaSceneImport()._own_usd_animation(_usd_out, _usd_objs)
        _ob = _cached[0] if _cached else None
        check(
            "own_usd_animation: the bake keeps keys the object already carried "
            "(visibility survives the transform-cache bake)",
            _ob is not None
            and "hide_viewport"
            in {
                fc.data_path
                for layer in getattr(_ob.animation_data.action, "layers", []) or []
                for strip in layer.strips
                for cbag in strip.channelbags
                for fc in cbag.fcurves
            },
        )
        _ad = _ob.animation_data if _ob else None
        check(
            "own_usd_animation: constraint + cache file gone, keys own the motion",
            _baked_n == 1
            and _ob is not None
            and not _ob.constraints
            and len(bpy.data.cache_files) == 0
            and _ad is not None
            and _ad.action is not None,
        )
        if _ob is not None:
            _scn = bpy.context.scene
            _scn.frame_set(10)
            _x10 = _ob.matrix_world.translation.x
            _scn.frame_set(90)
            _x90 = _ob.matrix_world.translation.x
            check(
                "own_usd_animation: baked keys reproduce the motion",
                abs(_x10) < 1e-4 and abs(_x90 - 2.0) < 1e-4,
                f"x@10={_x10} x@90={_x90}",
            )
        check(
            "own_usd_animation: nothing to bake -> 0, never raises",
            MayaSceneImport()._own_usd_animation(_usd_out, _usd_objs) == 0,
        )
        # A stream the open scene reads from the bake cache is in use: the
        # purge keeps it though no saved file names it yet.
        import shutil

        bpy.ops.wm.read_factory_settings(use_empty=True)
        _pg_proj = tempfile.mkdtemp(prefix="btk_purge_stream_")
        try:
            ptk.Workspace.create(_pg_proj)
            _pg_dir = os.path.join(_pg_proj, "cache", "bridge")
            os.makedirs(_pg_dir, exist_ok=True)
            _pg_stream = os.path.join(_pg_dir, "btk_bake_cache_rig_0123abcd.9f8e7d6c.usd")
            shutil.copy2(_usd_out, _pg_stream)
            UsdUtils.import_usd(_pg_stream)
            _pg_purged = MayaSceneImport().purge_unused_bakes(_pg_proj)
            check(
                "purge keeps a stream the open scene's cache file reads",
                bpy.data.cache_files
                and os.path.isfile(_pg_stream)
                and not _pg_purged,
                f"purged={_pg_purged} caches={[c.filepath for c in bpy.data.cache_files]}",
            )
            # The bake child: a stream left in temp fails the bake (the save
            # would point at a file swept right after); one in the stream
            # home is written //-relative (it sits beside the bake).
            bpy.ops.wm.read_factory_settings(use_empty=True)
            UsdUtils.import_usd(_usd_out)
            _seal_home = os.path.join(_pg_dir, "btk_bake_cache_rig_0123abcd.usd")
            try:
                MayaSceneImport._seal_bake_streams(_seal_home)
                _sealed_refused = False
            except RuntimeError:
                _sealed_refused = True
            check(
                "bake: a stream still read from temp fails the bake",
                _sealed_refused,
                str([c.filepath for c in bpy.data.cache_files]),
            )
            shutil.copy2(_usd_out, _seal_home)
            for _cf in bpy.data.cache_files:
                _cf.filepath = _seal_home
            MayaSceneImport._seal_bake_streams(_seal_home)
            check(
                "bake: the stream it keeps is written //-relative beside the bake",
                [c.filepath for c in bpy.data.cache_files]
                == ["//" + os.path.basename(_seal_home)] * len(bpy.data.cache_files)
                and len(bpy.data.cache_files) >= 1,
                str([c.filepath for c in bpy.data.cache_files]),
            )
        finally:
            bpy.ops.wm.read_factory_settings(use_empty=True)
            shutil.rmtree(_pg_proj, ignore_errors=True)
        import shutil as _shutil

        _shutil.rmtree(_tmp_scene, ignore_errors=True)

    # ---- template contract: both Maya-side conversions record the scene clock ----
    for _tpl in (_IMPORT_TEMPLATE, _IMPORT_TEMPLATE_USD):
        _txt = _template_text(_tpl)
        check(
            f"{_tpl.name}: writes the manifest's scene section",
            "def scene_settings(cmds)" in _txt and '"scene": ' in _txt,
        )
        check(
            f"{_tpl.name}: fps read from the API (no unit-name table to drift)",
            "om.MTime(1.0, om.MTime.kSeconds).asUnits(om.MTime.uiUnit())" in _txt,
        )
    _bake_txt = _template_text(_BAKE_TEMPLATE)
    _payload_src2 = _inspect.getsource(MayaSceneImport.import_payload)
    check(
        "bake template adopts the scene clock and owns USD animation",
        "scene_settings=True" in _bake_txt
        and "_apply_scene_manifest" in _payload_src2
        and "_own_usd_animation" in _payload_src2,
    )
    from blendertk.env_utils.usd import UsdUtils as _UsdUtilsSrc

    _btc_src = _inspect.getsource(_UsdUtilsSrc.bake_transform_caches)
    # Production pull (2026-09-15): the bake of 205 prims over 4742 frames took 70 s,
    # and the Bake Action engine's own clean -- a remove() per key from the front of
    # each curve, quadratic in its length -- ran past the 600 s budget.
    check(
        "bake_transform_caches: never the Bake Action clean (quadratic on per-frame bakes)",
        "do_clean=False" in _btc_src
        and "do_clean=True" not in _btc_src
        and "AnimUtils.optimize_keys(" in _btc_src,
    )

    # ---- apply_world (needs bpy): explicit HDRI > the scene's sky dome > ambient --
    if _HAVE_BPY:
        import json as _json_world
        import shutil as _shutil_world

        from blendertk.light_utils._light_utils import LightUtils as _LightUtils

        _world_dir = tempfile.mkdtemp(prefix="btk_world_")

        def _png(name):
            image = bpy.data.images.new(name, 8, 4)
            path = os.path.join(_world_dir, f"{name}.png")
            image.filepath_raw = path
            image.file_format = "PNG"
            image.save()
            return path

        def _world_manifest(world):
            path = os.path.join(_world_dir, "scene.fbx.manifest.json")
            data = {"lights": []}
            if world:
                data["world"] = world
            with open(path, "w", encoding="utf-8") as fh:
                _json_world.dump(data, fh)
            return path

        def _dome(**fields):
            return {"name": "skydome", "axis_up": "Y", **fields}

        _sky, _override = _png("sky"), _png("override")
        _out = MayaSceneImport.apply_world(
            _world_manifest(_dome(hdri=_sky, strength=4.0, center=[1.0, 0.0, 0.0])),
            hdri=None,
            strength=0.35,
        )
        _state = _LightUtils.get_world_hdri() or {}
        check(
            "a sky dome lights the world when no HDRI is set, at its own strength",
            os.path.normcase(_state.get("filepath", "")) == os.path.normcase(_sky)
            and abs(_state.get("strength", 0.0) - 4.0) < 1e-5,
            f"{_state}",
        )
        check(
            "a dome whose image centre faces +X needs no turn",
            abs(_state.get("rotation", 99.0)) < 1e-4,
            f"{_state.get('rotation')}",
        )
        check(
            "the summary names the dome and its image, and no explicit HDRI",
            _out.get("sky_dome") == "skydome (sky.png)" and _out.get("hdri") == "",
            f"{_out}",
        )
        # An unturned Maya dome: a latlong centre faces local +Z, which the FBX
        # import's Y-up -> Z-up turn puts at Blender -Y, while Blender's own equirect
        # centre faces +X and a positive Z rotation turns it clockwise seen from
        # above -- both measured (kick and Cycles against a u-ramp).
        MayaSceneImport.apply_world(
            _world_manifest(_dome(hdri=_sky, strength=1.0, center=[0.0, 0.0, 1.0]))
        )
        _rot = (_LightUtils.get_world_hdri() or {}).get("rotation")
        check(
            "an unturned Maya dome is a 90 degree world rotation",
            _rot is not None and abs(_rot - 90.0) < 1e-4,
            f"{_rot}",
        )
        _out = MayaSceneImport.apply_world(
            _world_manifest(_dome(hdri=_sky, strength=4.0, center=[1.0, 0.0, 0.0])),
            hdri=_override,
            strength=0.5,
        )
        _state = _LightUtils.get_world_hdri() or {}
        check(
            "an explicit HDRI wins over the scene's dome",
            os.path.normcase(_state.get("filepath", "")) == os.path.normcase(_override)
            and abs(_state.get("strength", 0.0) - 0.5) < 1e-5
            and _out.get("hdri") == "override.png"
            and _out.get("sky_dome") == "",
            f"{_state} {_out}",
        )
        _out = MayaSceneImport.apply_world(
            _world_manifest(_dome(name="flatdome", color=[0.2, 0.3, 0.4], strength=2.0))
        )
        _bg = next(
            (
                n
                for n in bpy.context.scene.world.node_tree.nodes
                if n.type == "BACKGROUND"
            ),
            None,
        )
        check(
            "an untextured dome lights the world as its colour",
            _bg is not None
            and all(
                abs(a - b) < 1e-5
                for a, b in zip(_bg.inputs["Color"].default_value[:3], (0.2, 0.3, 0.4))
            )
            and abs(_bg.inputs["Strength"].default_value - 2.0) < 1e-5
            and _out.get("sky_dome") == "flatdome",
            f"{_out}",
        )
        _out = MayaSceneImport.apply_world(_world_manifest(None), strength=0.35)
        check(
            "no dome and no HDRI keeps the flat ambient",
            "flat ambient" in _out.get("description", "")
            and _out.get("sky_dome") == ""
            and _out.get("hdri") == "",
            f"{_out}",
        )
        _shutil_world.rmtree(_world_dir, ignore_errors=True)

    # ---- this suite writes into an ISOLATED temp root ------------------------
    # Nothing here used to fail, which was the problem: this suite's own
    # orchestration check globbed `maya_to_btk_cache_*` in the real temp dir and
    # deleted the user's cached production USD conversion, a multi-minute
    # headless Maya run to earn back. `run_tests.py` now routes the whole run's
    # temp into one throwaway root and announces it; assert we INHERITED it
    # rather than assume the env crossed the process boundary.
    _sandbox_root = os.environ.get("BLENDERTK_TEST_TEMP_ROOT")
    if _sandbox_root:
        check(
            "temp isolation: this suite writes under the runner's throwaway root",
            os.path.realpath(tempfile.gettempdir()) == os.path.realpath(_sandbox_root),
            f"{tempfile.gettempdir()} != {_sandbox_root}",
        )

    # ---- a chain's TIP joint survives the FBX pull ---------------------------
    # Maya's FBX exporter appends NO synthetic `<parent>_end` bones, so the
    # "leaf bone" the importer would ignore is a real tip joint. Dropping it cost
    # 7 of 217 rig records on the production module (`LookupError` on each
    # chain's last joint, demoted to the bake) while the USD route resolved all
    # 217, and any skin weighted to a tip lost that influence (backlog
    # 2026-09-17, decided: keep tips).
    #
    # Blender's own exporter writes those synthetic leaves unless told not to, so
    # `add_leaf_bones=False` produces a MAYA-SHAPED file here -- the mechanism
    # reproduced faithfully without a Maya on the far side.
    import bpy as _bpy_tip

    _tip_fbx = os.path.join(tempfile.gettempdir(), "btk_tip_chain.fbx")
    try:
        for _o in list(_bpy_tip.data.objects):
            _bpy_tip.data.objects.remove(_o, do_unlink=True)
        _arm_data = _bpy_tip.data.armatures.new("TipRig")
        _arm = _bpy_tip.data.objects.new("TipRig", _arm_data)
        _bpy_tip.context.scene.collection.objects.link(_arm)
        _bpy_tip.context.view_layer.objects.active = _arm
        _bpy_tip.ops.object.mode_set(mode="EDIT")
        _prev = None
        for _i, _bname in enumerate(("jnt_0", "jnt_1", "jnt_2")):
            _eb = _arm_data.edit_bones.new(_bname)
            _eb.head = (0.0, 0.0, float(_i))
            _eb.tail = (0.0, 0.0, float(_i) + 1.0)
            if _prev is not None:
                _eb.parent = _prev
                _eb.use_connect = True
            _prev = _eb
        _bpy_tip.ops.object.mode_set(mode="OBJECT")
        _bpy_tip.ops.export_scene.fbx(
            filepath=_tip_fbx, add_leaf_bones=False, use_selection=False
        )
        for _o in list(_bpy_tip.data.objects):
            _bpy_tip.data.objects.remove(_o, do_unlink=True)
        _bpy_tip.ops.import_scene.fbx(filepath=_tip_fbx, **_FBX_OPTS)
        _bones = {
            b.name: b
            for a in _bpy_tip.data.objects
            if a.type == "ARMATURE"
            for b in a.data.bones
        }
        _pulled = sorted(_bones)
        check(
            "FBX pull: a chain's TIP joint arrives as a bone",
            _pulled == ["jnt_0", "jnt_1", "jnt_2"],
            f"{_pulled}",
        )
        check(
            "FBX pull: ignore_leaf_bones stays OFF (Maya writes no _end bones)",
            _FBX_OPTS.get("ignore_leaf_bones") is False,
            f"{_FBX_OPTS}",
        )
        # Keeping the tip changes the SHAPE of every chain -- the parent bone no
        # longer has to stretch to the tip -- so the decision that keeps it owes
        # this measurement, not just a presence check. Each head must still land
        # on its source joint, and no bone may come back degenerate (Blender
        # deletes a zero-length bone on leaving edit mode, which would take the
        # tip straight back out again by another route).
        _head_err = {
            n: max(abs(_bones[n].head_local[i] - e) for i, e in enumerate(_expect))
            for n, _expect in (
                ("jnt_0", (0.0, 0.0, 0.0)),
                ("jnt_1", (0.0, 0.0, 1.0)),
                ("jnt_2", (0.0, 0.0, 2.0)),
            )
            if n in _bones
        }
        check(
            "FBX pull: every bone head still lands on its source joint",
            len(_head_err) == 3 and max(_head_err.values()) < 1e-4,
            f"{ {k: round(v, 6) for k, v in _head_err.items()} }",
        )
        _lengths = {n: round(b.length, 6) for n, b in _bones.items()}
        check(
            "FBX pull: no bone comes back degenerate",
            _lengths and min(_lengths.values()) > 1e-4,
            f"{_lengths}",
        )
    finally:
        if os.path.exists(_tip_fbx):
            os.remove(_tip_fbx)

    # ---- uniquify_short_names: the pull leg's half of the name contract -------
    # Every by-name manifest section is keyed by SHORT name and Maya lets two
    # nodes share one, so each collector degrades on a duplicate (visibility
    # DROPS the name; the machinery census KEEPS apparatus it should have
    # dropped). Lifted out of the template and run against a stub Maya -- the
    # template carries __PLACEHOLDER__ tokens at module scope, so it cannot be
    # imported, and this half runs under mayapy where these tests do not.
    import ast as _ast_uniq

    _src = _template_text(_IMPORT_TEMPLATE)
    _picked = [
        n
        for n in _ast_uniq.parse(_src).body
        if isinstance(n, _ast_uniq.FunctionDef) and n.name == "uniquify_short_names"
    ]
    check("the template still defines uniquify_short_names", len(_picked) == 1)
    # Both routes run it, before any collector reads a name: a fix on one route
    # and not the other means FBX and USD disagree about the same scene. (The
    # USD copy is the FBX one by the drift guard below.)
    _usd_src = _template_text(_IMPORT_TEMPLATE_USD)
    check(
        "FBX route: names are made unique after the open, before the first collector",
        -1
        < _src.find("_open_scene(cmds, SRC_PATH)")
        < _src.find("    uniquify_short_names(cmds)")
        < _src.find("scene_data = scene_data_sections("),
    )
    check(
        "USD route: names are made unique after the armature fold, before the "
        "first collector",
        -1
        < _usd_src.find("    _fold_armature_transforms(cmds)")
        < _usd_src.find("    uniquify_short_names(cmds)")
        < _usd_src.find("scene_data = scene_data_sections("),
    )
    _ns = {}
    exec(compile(_ast_uniq.Module(body=_picked, type_ignores=[]), "tpl", "exec"), _ns)
    uniquify = _ns["uniquify_short_names"]

    class _StubCmds:
        """Just the two calls the pass makes, over a fake DAG."""

        def __init__(self, paths, joints=(), locked=()):
            self.paths, self.joints, self.locked = list(paths), set(joints), set(locked)
            self.renames = []

        def ls(self, type=None, long=False):
            return list(self.joints) if type == "joint" else list(self.paths)

        def rename(self, path, name):
            if path in self.locked:
                raise RuntimeError("locked node")
            self.renames.append((path, name))
            self.paths[self.paths.index(path)] = path.rsplit("|", 1)[0] + "|" + name
            return name

    # Four `handle_A` under four parents: the production shape, exactly.
    stub = _StubCmds(
        [
            "|rig|A|handle_A",
            "|rig|B|handle_A",
            "|rig|C|handle_A",
            "|rig|D|handle_A",
            "|rig|A|unique_one",
        ]
    )
    moved = uniquify(stub)
    leaves = sorted(p.rsplit("|", 1)[-1] for p in stub.paths)
    check(
        "duplicate short names are made unique, one keeping the artist's name",
        moved == 3
        and leaves
        == ["handle_A", "handle_A_1", "handle_A_2", "handle_A_3", "unique_one"],
        f"moved={moved} leaves={leaves}",
    )

    # A name the scene already holds must not be handed out as the new one.
    stub = _StubCmds(["|a|x", "|b|x", "|c|x_1"])
    uniquify(stub)
    check(
        "a candidate the scene already holds is skipped",
        sorted(p.rsplit("|", 1)[-1] for p in stub.paths) == ["x", "x_1", "x_2"],
        str(stub.paths),
    )

    # Deepest first, so renaming an ancestor cannot invalidate a descendant's path.
    stub = _StubCmds(["|a|dup", "|b|dup", "|b|dup|deep", "|c|deep"])
    uniquify(stub)
    depths = [p.count("|") for p, _ in stub.renames]
    check(
        "renames run deepest first",
        depths == sorted(depths, reverse=True),
        str(stub.renames),
    )

    # A joint's short name is still SPOKEN FOR: it is excluded from being renamed,
    # not from holding a name, so handing it to something else would create the
    # duplicate this pass exists to remove.
    stub = _StubCmds(["|a|d", "|b|d", "|c|d_1"], joints=["|c|d_1"])
    uniquify(stub)
    check(
        "a candidate a joint already holds is skipped",
        sorted(p.rsplit("|", 1)[-1] for p in stub.paths) == ["d", "d_1", "d_2"],
        str(stub.paths),
    )

    # Joints keep whatever ambiguity they have: nothing measured needs them, and a
    # joint name rides in expression text and the flattened-skeleton build.
    stub = _StubCmds(["|a|j", "|b|j"], joints=["|a|j", "|b|j"])
    check("joints are left alone", uniquify(stub) == 0 and not stub.renames)

    # A referenced/locked node keeps its name rather than failing the conversion.
    stub = _StubCmds(["|a|d", "|b|d"], locked=["|b|d"])
    check("a locked node is refused, not fatal", uniquify(stub) == 0)

    # Nothing to do is not a rename storm.
    stub = _StubCmds(["|a|one", "|b|two"])
    check("a scene with unique names is untouched", uniquify(stub) == 0)

    # ---- USD route: a locator that parents children leaves no stray Empty -----
    # mergeTransformAndShape folds a shape into its transform only when the
    # transform holds nothing else, so every `*_LOC` anchor with children arrived
    # with a childless `*_LOCShape` Empty under it (32 on the production module).
    # Lifted out of the template and run against a stub Maya, like the pass above.
    _drop = [
        n
        for n in _ast_uniq.parse(_usd_src).body
        if isinstance(n, _ast_uniq.FunctionDef)
        and n.name == "drop_unmergeable_locator_shapes"
    ]
    check("the USD template defines drop_unmergeable_locator_shapes", len(_drop) == 1)
    check(
        "USD route: locator shapes fold after every collector, right before the write",
        -1
        < _usd_src.find("machinery = {} if RIG_MODE")
        < _usd_src.find("    drop_unmergeable_locator_shapes(cmds)")
        < _usd_src.find("    export_usd(cmds, frame_range)"),
    )
    _ns = {}
    exec(compile(_ast_uniq.Module(body=_drop, type_ignores=[]), "tpl", "exec"), _ns)
    drop_locs = _ns["drop_unmergeable_locator_shapes"]

    class _LocCmds:
        """``ls(type="locator")`` / ``listRelatives`` / ``delete`` over a fake DAG."""

        def __init__(self, shapes, children, locked=()):
            self.shapes, self.children, self.locked = shapes, children, set(locked)
            self.deleted = []

        def ls(self, type=None, long=False):
            return list(self.shapes)

        def listRelatives(self, node, parent=False, children=False, **_kw):
            if parent:
                return [node.rsplit("|", 1)[0]]
            return list(self.children.get(node, []))

        def delete(self, node):
            if node in self.locked:
                raise RuntimeError("locked node")
            self.deleted.append(node)

    stub = _LocCmds(
        [
            "|g|DA1_LOC|DA1_LOCShape",  # anchors a child: unmergeable
            "|data_export|data_exportShape",  # childless: mayaUSD merges it
            "|g|LOCK_LOC|LOCK_LOCShape",  # anchors a child, but locked
        ],
        {"|g|DA1_LOC": ["|g|DA1_LOC|DA1"], "|g|LOCK_LOC": ["|g|LOCK_LOC|x"]},
        locked=["|g|LOCK_LOC|LOCK_LOCShape"],
    )
    check(
        "only a locator shape under a parenting transform is folded (locked stays)",
        drop_locs(stub) == 1 and stub.deleted == ["|g|DA1_LOC|DA1_LOCShape"],
        str(stub.deleted),
    )

    # ---- a converted scene turns the Relationship Lines overlay off ---------
    # A Maya DAG draws a dashed parent line per object; the overlay has no
    # per-object switch, so the import turns it off on every 3D viewport.
    import bpy

    bpy.ops.wm.read_factory_settings()  # the factory UI: real 3D viewports
    _overlays = [
        sp.overlay
        for scr in bpy.data.screens
        for ar in scr.areas
        if ar.type == "VIEW_3D"
        for sp in ar.spaces
        if getattr(sp, "overlay", None) is not None
    ]
    for _ov in _overlays:
        _ov.show_relationship_lines = True
    check(
        "hide_relationship_lines turns the overlay off on every 3D viewport",
        _overlays
        and MayaSceneImport.hide_relationship_lines() is True
        and not any(o.show_relationship_lines for o in _overlays),
        f"{len(_overlays)} viewports",
    )
    from blendertk.display_utils._display_utils import DisplayUtils

    check(
        "set_viewport_overlay is a no-op once off",
        DisplayUtils.set_viewport_overlay(show_relationship_lines=False) == 0,
    )
    # 2026-10-10: hidden right after an Open, the lines came back on UiState's next
    # tick (the load only queues its re-apply of the user's saved overlays).
    from blendertk.ui_utils.ui_state import UiState

    for _ov in _overlays:
        _ov.show_relationship_lines = True
    UiState._installed, UiState._pending_apply = True, True
    try:
        _waited = MayaSceneImport.hide_relationship_lines() is False and all(
            o.show_relationship_lines for o in _overlays
        )
        UiState._run_after_restore()
        check(
            "hide_relationship_lines waits for a pending UiState re-apply, then lands",
            _waited and not any(o.show_relationship_lines for o in _overlays),
        )
    finally:
        UiState._installed, UiState._pending_apply = False, False
        UiState._after_restore = []
    try:
        DisplayUtils.set_viewport_overlay(show_relationship_linez=False)
        check("an unknown overlay flag raises, never no-ops", False)
    except AttributeError:
        check("an unknown overlay flag raises, never no-ops", True)
    bpy.ops.wm.read_factory_settings(use_empty=True)

    # ---- a baked document opens with nothing selected -------------------------
    # Production (2026-10-10, a 1,612-object module): the FBX importer selects all
    # it imports, the bake saved that, and Open showed 1,518 selected objects --
    # an origin dot each, most metres off their geometry (Maya's translate, not
    # its pivot), and every light's ground line orange. Maya opens a scene with
    # nothing selected. A real child bake of a parented pair, read back by append
    # (which keeps the saved bases' select / active state).
    # Production (2026-10-12, a production scene): the import removed 80 rig
    # objects through ``bpy.data.objects.remove``, which leaves each view layer a
    # base with no object until it resyncs -- and a ``view_layer.objects`` walk does
    # not resync, so the selection clear met ``None`` and no .blend was saved. The
    # manifest here names a control the import strips the same way.
    _sel_tmp = ptk.TempArtifacts("btk_bake_selection_test", policy="scoped")
    _sel_baked = _sel_sidecar = None
    try:
        _sel_mesh = bpy.data.meshes.new("SelBox")
        _sel_mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
        _sel_grp = bpy.data.objects.new("SEL_GRP", None)
        _sel_box = bpy.data.objects.new("SEL_BOX", _sel_mesh)
        _sel_ctrl = bpy.data.objects.new("SEL_CTRL", None)
        _sel_box.parent = _sel_ctrl.parent = _sel_grp
        for _o in (_sel_grp, _sel_box, _sel_ctrl):
            bpy.context.scene.collection.objects.link(_o)
        _sel_fbx = _sel_tmp.path(extension=".fbx")
        bpy.ops.export_scene.fbx(filepath=_sel_fbx)
        _sel_sidecar = ptk.HandoffManifest(
            {"machinery": {"|SEL_GRP|SEL_CTRL": "control"}}
        ).write(ptk.HandoffManifest.path_for(_sel_fbx))
        _sel_baked = MayaSceneImport().bake_scene(
            _sel_fbx, use_cache=False, project=_sel_tmp.dir_path()
        )
        check(
            "bake (real child): the bake's scene records its source",
            os.path.normcase(MayaSceneImport.bake_source(_sel_baked) or "")
            == os.path.normcase(os.path.normpath(_sel_fbx)),
            str(MayaSceneImport.bake_info(_sel_baked)),
        )
        with bpy.data.libraries.load(_sel_baked) as (_sel_src, _sel_dst):
            _sel_dst.scenes = list(_sel_src.scenes)
            # As saved: the append renames each to ".001" beside the originals.
            _sel_names = set(_sel_src.objects)
            _sel_texts = list(_sel_src.texts)
        check(
            "bake (real child): the record is one Text block; the scene holds none",
            _sel_texts == [_si_bake.BAKE_INFO_TEXT]
            and not any(
                _si_bake.BAKE_INFO_SOURCE in scn or _si_bake.BAKE_INFO_KEY in scn
                for scn in _sel_dst.scenes
            ),
            f"texts={_sel_texts}",
        )
        _sel_vls = [vl for scn in _sel_dst.scenes for vl in scn.view_layers]
        _sel_pairs = [(vl, o) for vl in _sel_vls for o in vl.objects]
        _sel_on = [o.name for vl, o in _sel_pairs if o.select_get(view_layer=vl)]
        _sel_active = [vl.objects.active.name for vl in _sel_vls if vl.objects.active]
        check(
            "bake: the saved .blend has nothing selected and nothing active",
            len(_sel_pairs) >= 2 and not _sel_on and not _sel_active,
            f"objects={len(_sel_pairs)} selected={_sel_on} active={_sel_active}",
        )
        check(
            "bake: the manifest's rig control was stripped before the save",
            "SEL_CTRL" not in _sel_names and "SEL_BOX" in _sel_names,
            str(sorted(_sel_names)),
        )
    finally:
        bpy.ops.wm.read_factory_settings(use_empty=True)
        for _p in [_sel_sidecar] if _sel_sidecar else []:
            if os.path.exists(_p):
                os.remove(_p)
        _sel_tmp.cleanup()

    # ---- what both pull routes do to a scene is one text ----------------------
    # Placed in each template (`_SHARED_TEXTS`). Copies of it would let a fix reach one
    # route and not the other: the two would disagree about the same scene, and the
    # route is a per-call argument. Mirror of mayatk's
    # `TestConversionTemplatesShareOneText`.
    import ast as _ast_own

    def _own_names(path):
        with open(path, encoding="utf-8") as fh:
            source = fh.read()
        names = set()
        for node in _ast_own.parse(source).body:
            if isinstance(node, (_ast_own.FunctionDef, _ast_own.ClassDef)):
                names.add(node.name)
            elif isinstance(node, _ast_own.Assign) and "__" not in _ast_own.get_source_segment(source, node):
                names.update(t.id for t in node.targets)  # a value of the run is neither's
        return names

    _both = _own_names(_IMPORT_TEMPLATE) & _own_names(_IMPORT_TEMPLATE_USD)
    check(
        "neither pull template defines what the other does, their route's steps aside",
        _both == {"main", "write_manifest"},
        f"{sorted(_both)} -- its home is templates/_scene_readers.py",
    )

    # ---- Blender's USD importer appends the UV map name, repeatedly ----------
    # For a UV-specific binding it appends the primvar name, and appends it AGAIN
    # to the already-suffixed name for the next mesh, so one shading group arrives
    # as <SG>, <SG>_map1, <SG>_map1_map1, ... Measured on a production module: 7 of
    # 15 materials were such variants, one with 45 repetitions, and 539 of 1505
    # meshes wore one -- unrebuilt, because none matched the sidecar. A bare
    # wm.usd_import reproduces it, and neither mtl_name_collision_mode helps.
    _mapping = {"wall_matSG": "wall_mat", "trim_matSG1": "trim_mat"}
    for _name, _want in (
        ("wall_matSG", "wall_matSG"),
        ("wall_matSG.001", "wall_matSG"),
        ("wall_matSG_map1", "wall_matSG"),
        ("wall_matSG_map1_map1_map1", "wall_matSG"),
        ("trim_matSG1_map1_map1_", "trim_matSG1"),
        # A name the producer never wrote keeps its own: the mapping-membership
        # test is what makes an over-strip impossible.
        ("unrelated_material", "unrelated_material"),
        ("wall_matSG_extra_notauv", "wall_matSG"),
    ):
        check(
            f"usd material key: {_name[:34]} -> {_want}",
            MayaSceneImport._usd_material_key(_name, _mapping) == _want,
            MayaSceneImport._usd_material_key(_name, _mapping),
        )

    # ---- glTF: Blender's own importer, through a decoded copy when it must ----
    # REGRESSION (2026-10-09): tentacle's Import glTF ran the stock operator, which
    # refuses a file that REQUIRES KHR_texture_basisu ("Extension KHR_texture_basisu
    # is not available on this addon version") -- every KTX2 deliverable. The
    # engine imports a copy with those images decoded; the decode itself is
    # pythontk's (test_mesh_convert.TestDecodeGlbTextures), stubbed here.
    import json as _json
    import struct as _struct
    from unittest import mock as _mock

    import bpy as _bpy

    def _tri_glb(path, required=()):
        positions = _struct.pack("<9f", 0, 0, 0, 1, 0, 0, 0, 1, 0)
        gltf = {
            "asset": {"version": "2.0"},
            "scene": 0,
            "scenes": [{"nodes": [0]}],
            "nodes": [{"name": "GltfTri", "mesh": 0}],
            "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
            "accessors": [
                {
                    "bufferView": 0,
                    "componentType": 5126,
                    "count": 3,
                    "type": "VEC3",
                    "min": [0, 0, 0],
                    "max": [1, 1, 0],
                }
            ],
            "bufferViews": [{"buffer": 0, "byteLength": len(positions)}],
            "buffers": [{"byteLength": len(positions)}],
        }
        if required:
            gltf["extensionsUsed"] = gltf["extensionsRequired"] = list(required)
        payload = _json.dumps(gltf).encode("utf-8")
        payload += b" " * ((4 - len(payload) % 4) % 4)
        rest = _struct.pack("<I4s", len(positions), b"BIN\x00") + positions
        with open(path, "wb") as fh:
            fh.write(_struct.pack("<4sII", b"glTF", 2, 20 + len(payload) + len(rest)))
            fh.write(_struct.pack("<I4s", len(payload), b"JSON") + payload)
            fh.write(rest)
        return path

    _gltf_tmp = ptk.TempArtifacts("btk_gltf_import_test", policy="scoped")
    try:
        _objs = MayaSceneImport().import_scene(
            _tri_glb(_gltf_tmp.path(extension=".glb"))
        )
        check(
            "glTF: import_scene imports it natively",
            [o.name for o in _objs] == ["GltfTri"],
            str([o.name for o in _objs]),
        )
        _required = _tri_glb(
            _gltf_tmp.path(extension=".glb"), required=("KHR_texture_basisu",)
        )
        _decoded_from = []

        def _decode(src, dst, overwrite=False):
            _decoded_from.append(src)
            return _tri_glb(dst)

        with _mock.patch.object(
            ptk.MeshConvert, "decode_glb_textures", side_effect=_decode
        ):
            _objs = MayaSceneImport().import_scene(_required)
        check(
            "glTF: a KTX2-requiring file imports from the decoded copy",
            _decoded_from == [os.path.abspath(_required)] and len(_objs) == 1,
            f"{_decoded_from} {len(_objs)}",
        )
        # Why the copy exists. When Blender's importer learns KTX2 this fails,
        # and the decode step can go.
        try:
            _bpy.ops.import_scene.gltf(filepath=_required)
            _refused = ""
        except RuntimeError as e:
            _refused = str(e)
        check(
            "glTF: Blender's own importer still refuses required KHR_texture_basisu",
            "KHR_texture_basisu" in _refused,
            _refused[:120],
        )
    finally:
        _gltf_tmp.cleanup()


except Exception as e:
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())

ok = all(line.startswith("OK") for line in lines)
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
