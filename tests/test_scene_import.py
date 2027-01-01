"""blendertk MayaSceneImport feature test (Qt-free; bpy optional).

Run: blender --background --factory-startup --python blendertk/tests/test_scene_import.py

Covers the pull-direction engine: the conversion script (mayatk's one writer is asked
for the transfer file, and the run is judged by the file it leaves), mayapy derivation from the discovered
maya.exe, input validation, and the convert -> import -> cleanup orchestration with
the mayapy run and the FBX import stubbed. The live conversion is exercised by the
gated end-to-end check (requires Maya + a license), not here.
"""

import atexit
import contextlib
import copy
import io
import os
import re
import runpy
import shutil
import sys
import tempfile
import traceback
from importlib.metadata import EntryPoint
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
MONO = os.path.dirname(REPO)
for p in (REPO, os.path.join(MONO, "pythontk")):
    if p not in sys.path:
        sys.path.insert(0, p)
# Its own temp: the files below have fixed names, and two runs at once removed each other's.
tempfile.tempdir = tempfile.mkdtemp(prefix="btk_test_scene_import_")
atexit.register(shutil.rmtree, tempfile.tempdir, ignore_errors=True)

lines = []


def check(name, cond, detail=""):
    lines.append(
        f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail else ''}"
    )


def _template_text(path):
    """A template's text as it stands, its per-run values still to be filled in."""
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def _run_conversion(engine, folder, saver=None, unknown=(), **options):
    """Run the conversion script *engine* renders, here in place of a mayapy: Maya and
    mayatk's saver are stand-ins, the exit is recorded.

    *saver* stands for ``MaSaving.save``, None where mayatk is not to be found; *unknown*
    are the scene's nodes of a plug-in this Maya lacks. Returns ``(exit code, what Maya and
    the saver were asked, what was said, the converted file's path)``.
    """
    import logging
    import types

    class Left(Exception):
        """The script left; its argument is the exit code."""

    def leave(code):
        raise Left(code)

    out = os.path.join(folder, "out.ma")
    if os.path.exists(out):
        os.remove(out)
    script = engine.render_script(os.path.join(folder, "scene.mb"), out, **options)
    asked, unknown, named = [], list(unknown), []
    modules = {name: types.ModuleType(name) for name in ("maya", "maya.standalone", "maya.cmds", "maya.mel", "mayatk")}
    modules["maya"].standalone, cmds = modules["maya.standalone"], modules["maya.cmds"]
    modules["maya"].cmds, modules["maya"].mel = cmds, modules["maya.mel"]
    modules["maya.mel"].eval = lambda _text: unknown.clear()  # Maya's own Optimize Scene Size
    modules["maya.standalone"].initialize = lambda **_: None

    def file(*path, **asks):
        if asks.get("query"):
            return []
        asked.append(("file", [*path], asks))
        if asks.get("rename"):
            named.append(asks["rename"])
        elif asks.get("save"):
            with open(named[-1], "w") as fh:
                fh.write("//Maya ASCII 2025 scene\n")

    cmds.file = file
    cmds.ls = lambda **asks: ["|rig", "|persp"] if asks.get("assemblies") else ["perspShape"] if asks else ["|rig", *unknown]
    cmds.objExists = lambda node: node == "|rig" or node in unknown
    cmds.camera = lambda *_a, **_k: True
    cmds.listRelatives = lambda *_a, **_k: ["|persp"]
    if saver:

        def save(nodes, path):
            asked.append(("save", nodes, {}))
            return saver(nodes, path)

        modules["mayatk"].MaSaving = types.SimpleNamespace(save=save, drop_unknown=lambda: [f"Left out: {', '.join(unknown)}."] if unknown else [])
    said, root = io.StringIO(), logging.getLogger()
    handlers, level, code = root.handlers[:], root.level, None
    try:
        with mock.patch.dict(sys.modules, modules), mock.patch.object(
            ptk.ProcessExit, "hard_exit", side_effect=leave
        ), mock.patch.object(sys, "path", sys.path[:]), contextlib.redirect_stdout(
            said
        ), contextlib.redirect_stderr(said):
            exec(compile(script, "_import_scene_rendered.py", "exec"), {"__name__": "__main__"})
    except Left as left:
        code = left.args[0]
    finally:
        root.handlers[:] = handlers
        root.setLevel(level)
    return code, asked, said.getvalue(), out


try:
    import pythontk as ptk
    from blendertk.env_utils.maya_bridge import _maya_bridge as mb
    from blendertk.env_utils.maya_bridge._landed_names import _LandedNames
    from blendertk.env_utils.maya_bridge._material_landing import _MaterialLanding
    from blendertk.env_utils.maya_bridge._apparatus_landing import _ApparatusLanding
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

    # ---- the command: python -m blendertk ------------------------------------------
    with mock.patch.object(
        MayaSceneImport, "convert_file", lambda _self, src, out=None, **k: f"{src} {out} {k['rig_mode']}"
    ), mock.patch.object(sys, "argv", ["blendertk", "a.ma", "b.blend", "--rig-mode", "rig"]), mock.patch.object(
        MayaSceneImport, "toolkit", None
    ), contextlib.redirect_stdout(io.StringIO()) as _said:
        try:
            runpy.run_module("blendertk", run_name="__main__")
        except SystemExit as _left:
            _code = _left.code
    check("python -m blendertk writes one file from another", (_code, _said.getvalue()) == (0, "a.ma b.blend rig\n"), _said.getvalue())

    # ---- the conversion any front end lists: .ma to .blend (ptk.FileConversions) -----
    _group = ptk.FileConversions.GROUP
    with open(os.path.join(REPO, "pyproject.toml"), encoding="utf-8") as _fh:
        _entry = re.search(rf'entry-points\."{re.escape(_group)}"\]\n(\w+) = "([^"]+)"', _fh.read())
    _planner = ptk.FileConversions(EntryPoint(*_entry.groups(), _group).load()())
    (_step,) = _planner.route("ma", "blend")
    check(
        "a Maya scene becomes a Blender one, by the entry point declared",
        (_step.method, [_planner.format_of(n) for n in ("a.ma", "a.mb", "a.blend")], [s["key"] for s in _step.settings])
        == ("ma_to_blend", ["ma", "ma", "blend"], ["rig", "overwrite"]),
        _step,
    )
    _calls = []
    with mock.patch.object(
        MayaSceneImport, "convert_file", lambda _self, src, out=None, **k: _calls.append(k) or out
    ):
        _out = _planner.convert("X:/none/shot.ma", "blend", ma_to_blend={"rig": "bake_optimize"})
    check(
        "the person's choices reach the conversion",
        (_out, _calls[0]["rig_mode"], _calls[0]["reduce_keys"]) == ("X:/none/shot.blend", "bake", "extremes"),
        (_out, _calls),
    )

    # ---- the conversion script: a .mb saved as the .ma Blender's side reads ----------
    eng = MayaSceneImport(maya_path="X:/fake/bin/maya.exe")

    def _wrote(_nodes, out):
        with open(out, "w") as fh:
            fh.write("//Maya ASCII 2025 scene\n")
        return ["said of it"]

    def _broke(_nodes, _out):
        raise RuntimeError("disk full")

    with tempfile.TemporaryDirectory(prefix="btk_conversion_") as _cv_dir:
        _src = ptk.ScriptTemplate.child_path(os.path.join(_cv_dir, "scene.mb"))
        _code, _asked, _said, _out = _run_conversion(eng, _cv_dir, _wrote)
        check(
            "conversion: mayatk saves the scene it opened, its view cameras left out",
            _code == 0
            and os.path.isfile(_out)
            and [(what, names) for what, names, _ in _asked] == [("file", [_src]), ("save", ["|rig"])]
            and _asked[0][2]["open"]
            and ptk.ScriptRunResult("x", 0, _said, 0.0, "s.py").warnings == ["said of it"],
            str((_code, _asked, _said[-300:])),
        )
        check("conversion: the parent's footer is told how far it is", "::progress:: 3/3" in _said, _said)
        _code, _asked, _said, _out = _run_conversion(eng, _cv_dir, _broke)
        check(
            "conversion: a failed one says why, and leaves no file",
            _code == 1 and "disk full" in _said and not os.path.exists(_out),
            str((_code, _said[-300:])),
        )
        _code, _asked, _said, _out = _run_conversion(eng, _cv_dir, unknown=("gone1", "gone2"))
        check(
            "conversion: a Maya without mayatk saves it itself, less what a missing plug-in left in it",
            _code == 0
            and _asked[-1][2] == {"save": True, "type": "mayaAscii", "force": True}
            and [w for w in ptk.ScriptRunResult("x", 0, _said, 0.0, "s.py").warnings if "gone1, gone2" in w]
            and ptk.HandoffManifest.read(_out).get("source") == {"path": _src},
            str((_code, _asked, _said[-300:])),
        )
        if os.name == "nt":  # a reader blocks no rename elsewhere
            _readers = []

            def _read_meanwhile(_nodes, out):
                _wrote(_nodes, out)
                _readers.append(open(out, "rb"))
                return []

            with mock.patch("time.sleep", side_effect=lambda _: _readers[0].close()):
                _code, _asked, _said, _out = _run_conversion(eng, _cv_dir, _read_meanwhile)
            _met = _readers[0].closed
            _readers[0].close()
            check(
                "conversion: a file a virus scanner is still reading is taken once it lets go",
                _code == 0 and _met and os.path.isfile(_out),
                str((_code, _said[-300:])),
            )

    # ---- rendering -----------------------------------------------------------
    script = eng.render_script(
        r"C:\scenes\test scene.ma",
        r"C:\tmp\out.fbx",
    )
    check("render: no placeholders left", "__" + "SRC_PATH" + "__" not in script)
    check(
        "render: forward-slashed paths substituted",
        'r"C:/scenes/test scene.ma"' in script and "C:/tmp/out.fbx" in script,
    )
    _rendered_packages = ptk.ScriptTemplate.import_text(MayaSceneImport().toolkit.roots())
    check(
        "render: the child is handed the toolkit packages by name, never the folders that hold them",
        _rendered_packages in script,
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
            ansi_out = os.path.join(ansi_dir, "out.fbx")
            s = eng.render_script(ansi_src, ansi_out)
            got_src = re.search(r'SRC_PATH = r"(.*)"', s).group(1)
            got_out = re.search(r'OUT_PATH = r"(.*)"', s).group(1)
            # "Zoë ★" is one component, so its 8.3 name makes the path ASCII.
            # (Not an mbcs check: Blender's code page is UTF-8, Maya's is not.)
            ok = got_src.isascii() and got_out.isascii()
            check(
                "render: paths reach mayapy in a form Maya can open",
                ok
                and os.path.samefile(got_src, ansi_src)
                and os.path.samefile(os.path.dirname(got_out), ansi_dir)
                and os.path.basename(got_out) == "out.fbx",
                ascii((got_src, got_out)),
            )
        shutil.rmtree(ansi_root, ignore_errors=True)

    import inspect as _inspect

    # import_scene hands the payload to import_payload -- the ONE consumer the bake
    # template and mayatk's receiving templates run too -- so the replays live there.
    check(
        "import_scene routes through import_payload (one consumer for every door)",
        "self.import_payload(" in _inspect.getsource(MayaSceneImport.import_scene),
    )
    import_src = _inspect.getsource(MayaSceneImport.import_payload)
    from blendertk.env_utils.scene_import import SceneImport as _SceneImport
    from blendertk.env_utils.maya_bridge._scene_import import _BAKE_TEMPLATE

    bake_txt = _template_text(_BAKE_TEMPLATE)
    check(
        "bake template replays the manifest through the SHARED engine consumer",
        'MayaSceneImport(log_level="INFO").import_payload(' in bake_txt
        and "scene_settings=True" in bake_txt
        and "**OPTIONS" in bake_txt
        and ".vis.json" not in bake_txt,
    )
    import json as _json

    # Frame alignment: Blender's FBX importer shifts every imported curve by
    # anim_offset. An FBX's import PINS it to zero, so frames arrive
    # exactly as Maya authored them. Measured before this:
    # .ma -> .blend -> .ma moved the whole clock +1 frame per round trip on the
    # production module (3845/4738/0/4741 -> 3846/4739/1/4742 -> 3847/4740/2/4743).
    from blendertk.env_utils.maya_bridge._scene_import import FBX_IMPORT_OPTIONS

    check(
        "pull imports FBX at anim_offset 0.0 (frames as authored, no per-hop drift)",
        FBX_IMPORT_OPTIONS.get("anim_offset") == 0.0,
        repr(FBX_IMPORT_OPTIONS.get("anim_offset")),
    )

    # scene_has_complex_animation — the cheap .ma text probe that lets the Reference
    # Manager prompt bake-vs-raw without launching Maya. It reads the node types
    # that mean rig logic (constraints / SDK / expr / IK / motion path). A keyed visibility is no such signal: the FBX states its curve.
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
            "scan: keyed visibility alone -> not complex (the FBX states it)",
            scan(ma_vis) is False,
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
        check("mb scan: keyed visibility alone -> not complex", scan(mb_vis) is False)
        check(
            "mb scan: plain keys/static tokens -> not complex", scan(mb_plain) is False
        )
    finally:
        for p in (mb_con, mb_vis, mb_plain):
            os.remove(p)

    # ---- rig_mode: ONE parameter for how rig logic travels (schema 15.1) ------
    try:
        eng.render_script(r"C:\s.ma", r"C:\o.fbx", smart_bake=True)
        _alias_gone = False
    except TypeError:
        _alias_gone = True
    check(
        "render: the smart_bake= alias is gone (its remove_in was 0.7.0)",
        _alias_gone,
    )
    # A .ma is read in the Blender that takes it (tests/test_ma_making.py); a .mb by Maya.
    check(
        "a .ma is a bake's own input, a .mb converted first",
        MayaSceneImport.is_direct("X:/set.MA") and not MayaSceneImport.is_direct("X:/set.mb"),
    )

    # A failed run is one line for the panel (2026-12-15: a full disk put the
    # child's whole output tail in the message box), each stage's.
    class FailedRun(MayaSceneImport):
        @staticmethod
        def _run_script(*_args, **_kwargs):
            error = RuntimeError("app did not produce ... Output tail: " + "x" * 900)
            error.output, error.returncode = "x" * 900, 1
            error.summary = "[Errno 28] No space left on device"
            error.script_path = "s.py"
            raise error

        _run_bake_script = _run_script

        def require_mayapy(self):
            return "stub_mayapy"

        def require_blender(self):
            return "stub_blender"

    with tempfile.TemporaryDirectory(prefix="btk_one_line_") as _fail_dir:
        for _name, _stage, _said in (
            ("asset.mb", "convert", "asset.mb could not be read by Maya"),
            ("asset.fbx", "bake", "Blender could not convert asset.fbx"),
        ):
            _src = os.path.join(_fail_dir, _name)
            open(_src, "wb").close()
            try:
                getattr(FailedRun(), _stage)(_src, _src + ".out")
                _got = "nothing raised"
            except RuntimeError as _e:
                _got = str(_e)
            check(
                f"{_stage}: a failed run is one line naming the file and the cause",
                _got == _said + ": [Errno 28] No space left on device",
                _got[:200],
            )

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
    # One that says it hangs at Maya's root names no node: the strip took the empty name for one
    # and failed, and every scene with a skin there kept its apparatus. Fixed: 2026-12-21.
    from blendertk.node_utils._node_utils import NodeUtils as _Nodes

    _body[_Nodes.MAYA_PARENT_PROP] = _Nodes.MAYA_ROOT
    check("a node said to hang at Maya's root hangs on nothing", _Nodes.hung_on(_body) == (None, "") and _Nodes.maya_parent(_body) == (None, ""))
    _section = {
        "|rig|ctrl": "control",
        "|rig|up_loc": "locator",
        "|skel": "joint",  # a lie: something is skinned to it
        "|rig|driven_ctrl": "control",  # a lie: a rebuilt rig drives it
        "|rig|bone_rig": "joint",  # a lie: a rebuilt rig drives one of its BONES
    }
    _numbered = bpy.data.objects.new("ctrl", None)  # another node of a control's name
    _coll.objects.link(_numbered)
    _made = {path: (path.rpartition("|")[2], "") for path in _section}
    _made["|props|ctrl"] = (_numbered.name, "")
    _kept = _ApparatusLanding(MayaSceneImport().logger).strip(
        _section,
        [_body, _arm, _ctrl, _ctrl_shape, _up, _marker, _driven, _bone_rig, _numbered],
        _made,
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
        "machinery strip: another node of a control's name stays, whatever Blender numbered it",
        "ctrl.001" in _live,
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

    # Bug (2026-12-13): an FBX payload lands a rig's joints as BONES of the one
    # armature its skin uses, so the strip, which removes objects, left a Tube
    # Rig's proxy and driver chains in the hose's armature (the "7 m bones").
    # The apparatus bones go; a bone the skin deforms with, or a rebuilt rig
    # drives, stays.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    _hose_rig = _RigUtils.create_armature("hose_rig")
    _deform = _RigUtils.add_bone_chain(
        _hose_rig, [(0, 0, 0), (0, 1, 0), (0, 2, 0)], prefix="jnt"
    )
    _proxy = _RigUtils.add_bone_chain(
        _hose_rig, [(1, 0, 0), (1, 1, 0), (1, 2, 0)], prefix="proxy"
    )
    _tweak = _RigUtils.add_bone_chain(_hose_rig, [(2, 0, 0), (2, 1, 0)], prefix="tweak")
    _hose_rig.pose.bones[_tweak[0]].constraints.new("COPY_LOCATION")
    _hose_mesh = bpy.data.meshes.new("hose")
    _hose_mesh.from_pydata([(0, 0, 0), (0, 1, 0), (0.1, 2, 0)], [], [(0, 1, 2)])
    _hose = bpy.data.objects.new("hose", _hose_mesh)
    bpy.context.scene.collection.objects.link(_hose)
    for _name in _deform:
        _hose.vertex_groups.new(name=_name)
    _hose.modifiers.new("Armature", "ARMATURE").object = _hose_rig
    _shapes = bpy.data.collections.new("WGTS_hose_rig")
    bpy.context.scene.collection.children.link(_shapes)
    _shape = bpy.data.objects.new("WGT-proxy", bpy.data.curves.new("WGT-proxy", "CURVE"))
    _shape["maya_node_type"] = "nurbsCurve"  # one a landing made
    _shapes.objects.link(_shape)
    _hose_rig.pose.bones[_proxy[0]].custom_shape = _shape
    _held = _RigUtils.add_bone_chain(_hose_rig, [(3, 0, 0), (3, 1, 0)], prefix="held")
    _rider = bpy.data.objects.new("rider", None)  # a rebuilt rig's helper hangs on it
    bpy.context.scene.collection.objects.link(_rider)
    _rider.parent, _rider.parent_type, _rider.parent_bone = _hose_rig, "BONE", _held[0]
    _shown = _RigUtils.add_bone_chain(_hose_rig, [(4, 0, 0), (4, 1, 0)], prefix="shown")
    _shows = _hose_rig.data.driver_add(f'bones["{_shown[0]}"].hide')  # a rig's switch
    _shows.driver.expression = "0"
    _lone = _RigUtils.create_armature("lone_rig")  # a chain nothing deforms with, whole
    _lone_bones = _RigUtils.add_bone_chain(_lone, [(5, 0, 0), (5, 1, 0)], prefix="lone")
    _in_hose = lambda path: (path, (_hose_rig.name, path.rpartition("|")[2]))
    _ApparatusLanding(MayaSceneImport().logger).strip(
        {
            "|rig|" + _lone_bones[0]: "joint",
            "|rig|" + _proxy[0]: "joint",
            "|rig|" + _proxy[0] + "|" + _proxy[1]: "joint",
            "|rig|" + _deform[0]: "joint",  # a lie: the skin uses it
            "|rig|" + _tweak[0]: "joint",  # a lie: a rebuilt rig drives it
            "|rig|" + _held[0]: "control",  # a lie: an object hangs on it
            "|rig|" + _shown[0]: "control",  # a lie: a rebuilt rig shows it
        },
        [_hose_rig, _hose],
        {
            "|rig|" + _lone_bones[0]: (_lone.name, _lone_bones[0]),
            **dict(map(_in_hose, ("|rig|" + _proxy[0] + "|" + _proxy[1], *("|rig|" + n for n in (_proxy[0], _deform[0], _tweak[0], _held[0], _shown[0]))))),
        },
    )
    check("machinery strip: an armature that held only apparatus goes with it", "lone_rig" not in bpy.data.objects, sorted(bpy.data.objects.keys()))
    _bones = {b.name for b in _hose_rig.data.bones}
    check(
        "machinery strip: the apparatus BONES go from the skin's armature",
        not (set(_proxy) & _bones),
        str(sorted(_bones)),
    )
    check(
        "machinery strip: a bone the skin deforms with, or a rebuilt rig drives, stays",
        set(_deform) | set(_tweak) <= _bones and "hose_rig" in bpy.data.objects,
        str(sorted(_bones)),
    )
    check(
        "machinery strip: a bone an object hangs on stays, as an object's child keeps it",
        _held[0] in _bones and _rider.parent_bone == _held[0],
        str(sorted(_bones)),
    )
    check(
        "machinery strip: a bone a driver on its armature's data shows and hides stays",
        _shown[0] in _bones,
        str(sorted(_bones)),
    )
    check(
        "machinery strip: a dropped bone's shape goes with it, and its emptied collection",
        "WGT-proxy" not in bpy.data.objects and "WGTS_hose_rig" not in bpy.data.collections,
        str(sorted(bpy.data.objects.keys())),
    )

    # Bug (2026-12-14): a rebuilt rig reads a control, and drives a channel,
    # through a DRIVER as well as a constraint, and the strip counted only
    # constraints: a send carrying its rig would lose the controls its drivers
    # read, and the bones they read or drive.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    _drv_rig = _RigUtils.create_armature("drv_rig")
    _read_bones = _RigUtils.add_bone_chain(_drv_rig, [(0, 0, 0), (0, 1, 0)], prefix="read")
    _driven_bones = _RigUtils.add_bone_chain(_drv_rig, [(1, 0, 0), (1, 1, 0)], prefix="driven")
    _free_bones = _RigUtils.add_bone_chain(_drv_rig, [(2, 0, 0), (2, 1, 0)], prefix="free")
    _objs = {n: bpy.data.objects.new(n, None) for n in ("read_ctrl", "driven_grp", "free_ctrl", "helper")}
    for _o in _objs.values():
        bpy.context.scene.collection.objects.link(_o)
    _objs["read_ctrl"]["roll"] = 0.0
    _fc = _objs["helper"].driver_add("location", 0)
    for _name, _id, _path in (
        ("roll", _objs["read_ctrl"], '["roll"]'),
        ("s", _drv_rig, f'pose.bones["{_read_bones[0]}"].scale[1]'),
    ):
        _var = _fc.driver.variables.new()
        _var.name = _name
        _var.targets[0].id = _id
        _var.targets[0].data_path = _path
    _fc.driver.expression = "roll + s"
    _objs["driven_grp"].driver_add("location", 1).driver.expression = "1.0"
    _drv_rig.driver_add(f'pose.bones["{_driven_bones[0]}"].scale', 1).driver.expression = "1.0"
    _ApparatusLanding(MayaSceneImport().logger).strip(
        {
            "|rig|read_ctrl": "control",  # a lie: a driver reads it
            "|rig|driven_grp": "group",  # a lie: a driver drives it
            "|rig|free_ctrl": "control",
            "|rig|" + _read_bones[0]: "joint",  # a lie: a driver reads it
            "|rig|" + _driven_bones[0]: "joint",  # a lie: a driver drives it
            "|rig|" + _free_bones[0]: "joint",
        },
        [_drv_rig, *_objs.values()],
        {
            **{"|rig|" + n: (n, "") for n in _objs},
            **{"|rig|" + n: (_drv_rig.name, n) for n in (_read_bones[0], _driven_bones[0], _free_bones[0])},
        },
    )
    _live = {o.name for o in bpy.data.objects}
    _bones = {b.name for b in _drv_rig.data.bones}
    check(
        "machinery strip: what a driver reads or drives stays, objects and bones",
        {"read_ctrl", "driven_grp"} <= _live
        and {_read_bones[0], _driven_bones[0]} <= _bones,
        f"{sorted(_live)} {sorted(_bones)}",
    )
    check(
        "machinery strip: the apparatus no driver touches still goes",
        "free_ctrl" not in _live and not (set(_free_bones) & _bones),
        f"{sorted(_live)} {sorted(_bones)}",
    )

    # ---- hand-set keys: Blender's own curves cross whole (2026-12-14) ---------
    import math

    bpy.ops.wm.read_factory_settings(use_empty=True)
    # Blender's FBX writer bakes, so its own hand-set curves ride the
    # manifest, an object's and a pose bone's, in the shared vocabulary.
    from blendertk.env_utils.ma_file._said import SceneSaid as _BEM

    _prop = bpy.data.objects.new("authored", None)
    bpy.context.scene.collection.objects.link(_prop)
    for _f, _v in ((1, 0.0), (12, 2.0), (24, -1.0)):
        _prop.location.z = _v
        _prop.keyframe_insert("location", index=2, frame=_f)
    _arm = bpy.data.objects.new("rigged", bpy.data.armatures.new("rigged"))
    bpy.context.scene.collection.objects.link(_arm)
    bpy.context.view_layer.objects.active = _arm
    bpy.ops.object.mode_set(mode="EDIT")
    _arm.data.edit_bones.new("arm").tail = (0.0, 1.0, 0.0)
    bpy.ops.object.mode_set(mode="OBJECT")
    for _f, _a in ((1, 0.0), (10, 0.7)):
        _arm.pose.bones["arm"].rotation_quaternion = (math.cos(_a), math.sin(_a), 0.0, 0.0)
        _arm.pose.bones["arm"].keyframe_insert("rotation_quaternion", frame=_f)
    _bake = bpy.data.objects.new("baked", None)
    bpy.context.scene.collection.objects.link(_bake)
    for _f in range(1, 31):
        _bake.location.x = math.sin(_f * 0.2)
        _bake.keyframe_insert("location", index=0, frame=_f)
    _sent = _BEM.keys([_prop, _arm, _bake])
    check(
        "hand-set keys: Blender's own curves cross in the shared vocabulary, a bake left out",
        set(_sent) == {"authored", "arm"}
        and list(_sent["authored"]) == ["translateZ"]
        and _sent["authored"]["translateZ"]["times"] == [1.0, 12.0, 24.0]
        and sorted(_sent["arm"]) == ["quaternionW", "quaternionX", "quaternionY", "quaternionZ"],
        {k: sorted(v) for k, v in _sent.items()},
    )
    # A bone's curve is named by its joint's axis (``_NodeLanding.JOINT_TURN``): a bone's
    # X is its joint's Y, so a bone stretched along it keys the joint's scaleY.
    _pose = _arm.pose.bones["arm"]
    _pose.rotation_mode = "XYZ"
    for _f, _v in ((1, 1.0), (12, 2.0)):
        _pose.scale.x, _pose.rotation_euler.z = _v, _v
        _pose.keyframe_insert("scale", index=0, frame=_f)
        _pose.keyframe_insert("rotation_euler", index=2, frame=_f)
    _sent = _BEM.keys([_arm])
    check(
        "hand-set keys: a bone's curve crosses on its joint's axis",
        {"scaleY", "rotateZ"} <= set(_sent.get("arm", {})) and "scaleX" not in _sent["arm"],
        sorted(_sent.get("arm", {})),
    )
    # Which axis that is, the bone says (``NodeUtils.joint_turn``): one that runs along
    # its joint's Y keys the joint's own X for its X, and a transform's bone turns no way.
    from blendertk.node_utils._node_utils import NodeUtils as _NU

    _NU.say_joint_turn(_arm.data.bones["arm"], _NU.axes_turn("Y", "X"))
    _said = sorted(_BEM.keys([_arm]).get("arm", {}))
    _NU.say_joint_turn(_arm.data.bones["arm"], _NU.JOINT_TURN)
    _arm.data.bones["arm"][_NU.MAYA_NODE_TYPE_PROP] = "transform"
    _marked = sorted(_BEM.keys([_arm]).get("arm", {}))
    del _arm.data.bones["arm"][_NU.MAYA_NODE_TYPE_PROP]
    check(
        "hand-set keys: a bone that says its joint's axes, and a transform's bone, key by them",
        "scaleX" in _said and "scaleY" not in _said and "scaleX" in _marked and "scaleY" not in _marked,
        (_said, _marked),
    )
    check(
        "key reduction thins only a bake: an author's keys stay as they were set",
        "baked_only=True" in _inspect.getsource(_SceneImport.thin_keys)
        and "SceneImport.thin_keys(" in _inspect.getsource(MayaSceneImport.import_payload),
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
    _res = _ApparatusLanding(MayaSceneImport().logger).build(
        {"graph": _graph}, [_a, _b]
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
    # targets a node the payload never made, and r1 (which drives what r2 reads)
    # is `cascaded` with it -- a rig component is all-or-nothing.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    _a = bpy.data.objects.new("ctrl_a", None)
    _b = bpy.data.objects.new("driven", None)
    for _o in (_a, _b):
        bpy.context.scene.collection.objects.link(_o)
    _a["stretch"] = 0.0

    def _linear(rid, target, source):
        return {
            "id": rid,
            "shape": "channel",
            "op": "linear",
            "target": target,
            "sources": [{"plug": source, "role": "a"}],
            "params": {"scale": 2.0, "offset": 0.0},
        }

    _graph2 = {
        "version": 1,
        "source": {"app": "maya", "census": {}},
        "policy": {"fallback": "bake"},
        "nodes": [{"id": "/rig/ctrl_a"}, {"id": "/rig/driven"}, {"id": "/rig/missing"}],
        "records": [
            _linear("r1", "/rig/driven.scale.y", "/rig/ctrl_a.stretch"),
            _linear("r2", "/rig/missing.scale.x", "/rig/driven.scale.y"),
        ],
    }
    _res2 = _ApparatusLanding(MayaSceneImport().logger).build(
        {"graph": _graph2}, [_a, _b]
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

    def _holds(d, pkg):
        return os.path.isfile(os.path.join(d, pkg, "__init__.py"))

    _found = MayaSceneImport().toolkit.roots()
    check(
        "toolkits: each is named with the folder that HOLDS it (not a namespace dir)",
        sorted(_found) == ["mayatk", "pythontk"] and all(_holds(d, n) for n, d in _found.items()),
        str(_found),
    )
    check(
        "toolkits: an explicit mayatk_path that holds none leaves mayatk out",
        sorted(MayaSceneImport(mayatk_path="X:/definitely/not/mayatk").toolkit.roots()) == ["pythontk"],
    )

    # convert: what the child is run with (the env-capturing _run_script seam).
    src2 = os.path.join(tempfile.gettempdir(), "btk_smartbake_src.mb")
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
            said = "stub\n::WARNING:: cloth: left as it stands\n::INFO:: done\n"
            return ptk.ScriptRunResult(artifact, 0, said, 0.1, "stub.py")

        def require_mayapy(self):
            return "stub_mayapy"

    try:
        _puller = EnvCaptureImport()
        from unittest import mock as _mock_warn

        with _mock_warn.patch.object(_puller.logger, "warning") as _warned:
            _puller.convert(src2, out2, rig_mode="raw")
        check(
            "convert: what only the child saw is said to whoever pulled",
            [c.args[0] for c in _warned.call_args_list]
            == ["btk_smartbake_src.mb: cloth: left as it stands"],
            str(_warned.call_args_list),
        )
        check(
            "convert: the child's search path is its own (the script names its packages)",
            (envs["last"] or {}).get("PYTHONPATH") == os.environ.get("PYTHONPATH"),
        )
        check(
            "convert: the fast-startup env is applied",
            (envs["last"] or {}).get("MAYA_SKIP_USERSETUP_PY") == "1",
        )
        # The conversion mayapy is launched FROM Blender and inherits its OCIO --
        # a 2.5-profile config Maya 2025's OCIO 2.3 cannot load (color-management
        # init fails on every conversion). The send path already strips it; the
        # pull path must go through the SAME helper, not a second copy.
        from blendertk.env_utils.maya_bridge._maya_bridge import _FAST_MAYA_ENV, MayaBridge

        _ocio_was = os.environ.get("OCIO")
        os.environ["OCIO"] = os.path.join(os.path.dirname(bpy.app.binary_path), "datafiles", "config.ocio")
        try:
            _env_scrubbed = MayaSceneImport()._app_env()
            _env_launched = {**(MayaBridge._launch_env() or os.environ), **_FAST_MAYA_ENV}
        finally:
            os.environ.pop("OCIO", None)
            if _ocio_was is not None:
                os.environ["OCIO"] = _ocio_was
        check(
            "convert: OCIO hand-off scrub reuses MayaBridge._launch_env",
            "OCIO" not in _env_scrubbed
            and _env_scrubbed == _env_launched,
        )
    finally:
        for p in (src2, out2):
            if os.path.exists(p):
                os.remove(p)

    # ---- one carrier + USD-capable bake ----------------------------------------
    # FBX is the one format a conversion travels in (2026-12-15): its instancing
    # is native on both sides. A USD file is imported and baked as it is.
    for _fn in (
        MayaSceneImport.import_scene,
        MayaSceneImport.bake_scene,
        MayaSceneImport.render_script,
        MayaSceneImport.convert,
    ):
        check(
            f"no route to pick: {_fn.__name__} has no via",
            "via" not in _inspect.signature(_fn).parameters,
        )
    # The writer and every call it makes are outside the script's
    # file: a fix to any of them can keep the manifest's shape, and must miss a
    # payload cached before it. The key reads the code itself, never a version.
    from unittest import mock as _mock_key

    import blendertk.env_utils.maya_bridge._scene_import as _si_code

    _key_before = MayaSceneImport._cache_key(__file__, {})
    with _mock_key.patch.object(MayaSceneImport, "conversion_code", lambda app=True, at=None: "fixed"):
        _key_after = MayaSceneImport._cache_key(__file__, {})
    with _mock_key.patch.object(ptk, "__version__", "999.0.0"):
        _key_bumped = MayaSceneImport._cache_key(__file__, {})
    check(
        "cache key: the code the conversion runs is part of it, not a version",
        _key_after != _key_before and _key_bumped == _key_before,
    )
    _read = []
    with _mock_key.patch.object(
        ptk.CachedArtifact, "code_key", lambda *folders, **_: _read.append(folders) or "k"
    ):
        MayaSceneImport.conversion_code()
        MayaSceneImport.conversion_code(app=False)
    _names = [[os.path.basename(f) for f in folders] for folders in _read]
    _texts = [
        _si_code._IMPORT_TEMPLATE,
        _si_code._BAKE_TEMPLATE,
    ]
    check(
        "code key: pythontk, blendertk and the conversion's mayatk; no mayatk for "
        "a direct source; every template it renders is inside",
        _names == [["pythontk", "blendertk", "mayatk"], ["pythontk", "blendertk"]]
        and all(
            any(
                os.path.normcase(str(text)).startswith(os.path.normcase(f) + os.sep)
                for f in _read[0]
            )
            for text in _texts
        ),
        str(_names),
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

            # What Blender's importer does alone: the reader's own repair held off.
            with mock.patch.object(UsdUtils, "honor_reset_xform_stack", return_value=0):
                _rx_objs = list(UsdUtils.import_scene(_rx_usd, own_animation=False) or [])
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
                # Skinning method: Blender binds the skin but never reads the method;
                # the shared import does (UsdUtils.import_scene).
                _methods = ptk.UsdLayers.skinning_methods(_rx_usd)
                check(
                    "skinning_methods: the authored UsdSkel method, by prim path",
                    _methods.get("/rx_root/rx_skelroot/rx_skinned") == "dualQuaternion",
                    str(_methods),
                )
                check(
                    "import_scene: a dual-quaternion skin arrives with the Armature "
                    "modifier's Preserve Volume (Blender's own DQS)",
                    bool(_arm_mods)
                    and all(m.use_deform_preserve_volume for m in _arm_mods),
                    str([m.use_deform_preserve_volume for m in _arm_mods]),
                )
                # The reader's own: with nothing held off, the declaring prims are
                # freed before their motion is keyed, whoever imports the file.
                _rx_whole = list(UsdUtils.import_scene(_rx_usd) or [])
                _rx_objs.extend(_rx_whole)
                _wkid = next((o for o in _rx_whole if o.name.startswith("rx_child")), None)
                _wspan = []
                for _wf in (1, 10):
                    bpy.context.scene.frame_set(_wf)
                    _wspan.append(_wkid.matrix_world.translation.copy() if _wkid else None)
                check(
                    "import_scene: the reader frees a resetXformStack prim itself, no "
                    "ancestor motion reaching it",
                    _wkid is not None
                    and _wkid.parent is None
                    and not _wkid.constraints
                    and (_wspan[1] - _wspan[0]).length < 1e-6,
                    str([list(v) if v is not None else None for v in _wspan]),
                )
        finally:
            for _o in _rx_objs:
                try:
                    bpy.data.objects.remove(_o, do_unlink=True)
                except Exception:  # noqa: BLE001
                    pass
            _rx_shutil.rmtree(_rx_dir, ignore_errors=True)

    # ---- curves: a control's curves arrive as one object, the control ------------
    # Maya's USD export writes a transform's curve shapes as prims of their own
    # where it holds more than one or holds children too, each marked its
    # parent's data, and Blender landed each as an object under the Empty that
    # moves: a click on a production cube control picked one of its 12 edges.
    # The read joins them (``ptk.UsdObjects.joined``). Fixed: 2026-12-14
    if _rx_ok:
        import json as _fc_json
        import shutil as _fc_shutil

        import bpy

        _fc_dir = tempfile.mkdtemp(prefix="btk_fold_curves_")
        _fc_usd = os.path.join(_fc_dir, "controls.usda")
        _fc_objs = []
        try:
            _st = Usd.Stage.CreateNew(_fc_usd)
            _st.SetStartTimeCode(1.0)
            _st.SetEndTimeCode(10.0)
            UsdGeom.Xform.Define(_st, "/fc_root")
            _fc_shapes = []

            def _fc_curves(path, count, hide=None):
                # As Maya's USD export writes a curve shape (measured, 0.30).
                for i in range(count):
                    shape = UsdGeom.NurbsCurves.Define(
                        _st, f"{path}/{path.rsplit('/', 1)[-1]}Shape{i or ''}"
                    )
                    shape.CreatePointsAttr([Gf.Vec3f(i, 0, 0), Gf.Vec3f(i, 1, 0)])
                    shape.CreateCurveVertexCountsAttr([2])
                    shape.CreateOrderAttr([2])
                    shape.CreateKnotsAttr([0.0, 0.0, 1.0, 1.0])
                    shape.CreateRangesAttr([Gf.Vec2d(0.0, 1.0)])
                    shape.CreateWidthsAttr([1.0])
                    shape.SetWidthsInterpolation(UsdGeom.Tokens.constant)
                    if i == hide:
                        shape.CreateVisibilityAttr("invisible")
                    _fc_shapes.append(str(shape.GetPath()))

            _ctrl = UsdGeom.Xform.Define(_st, "/fc_root/fc_ctrl")
            _op = _ctrl.AddTranslateOp()
            _op.Set(Gf.Vec3d(0, 0, 0), 1.0)
            _op.Set(Gf.Vec3d(0, 50, 0), 10.0)
            _fc_curves("/fc_root/fc_ctrl", 3)
            UsdGeom.Xform.Define(_st, "/fc_root/fc_ctrl/fc_kid").AddTranslateOp().Set(
                Gf.Vec3d(10, 0, 0)
            )
            # One curve hides on its own: one object cannot, so it stays as it came.
            UsdGeom.Xform.Define(_st, "/fc_root/fc_lone")
            _fc_curves("/fc_root/fc_lone", 2, hide=1)
            _st.GetRootLayer().Save()
            ptk.UsdObjects.mark(_fc_usd, _fc_shapes)
            with open(_fc_usd + ".manifest.json", "w", encoding="utf-8") as fh:
                _fc_json.dump(
                    {"version": ptk.HandoffManifest.VERSION},
                    fh,
                )
            _fc_objs = list(MayaSceneImport().import_payload(_fc_usd, reduce_keys=False))
            _fc = bpy.data.objects.get("fc_ctrl")
            _kid = bpy.data.objects.get("fc_kid")
            _lone = bpy.data.objects.get("fc_lone")
            check(
                "joined curves: a control holding three curves and a child is one "
                "curves object with all three, named for it",
                _fc is not None
                and _fc.type == "CURVES"
                and len(_fc.data.curves) == 3
                and not any(o.name.startswith("fc_ctrlShape") for o in bpy.data.objects),
                str(sorted((o.name, o.type) for o in bpy.data.objects if o.name.startswith("fc_"))),
            )
            if _fc is not None and _kid is not None:
                bpy.context.scene.frame_set(1)
                _k1 = _kid.matrix_world.translation.copy()
                bpy.context.scene.frame_set(10)
                _k10 = _kid.matrix_world.translation.copy()
                check(
                    "joined curves: the control keeps its motion and its child rides it",
                    _kid.parent is _fc and (_k10 - _k1).length > 0.1,
                    f"parent {getattr(_kid.parent, 'name', None)}; {list(_k1)} -> {list(_k10)}",
                )
            check(
                "joined curves: the returned objects hold the control",
                any(o is _fc for o in _fc_objs),
            )
            check(
                "joined curves: a control one of whose curves hides alone stays as it came",
                _lone is not None
                and _lone.type == "EMPTY"
                and sorted(c.name for c in _lone.children)
                == ["fc_loneShape", "fc_loneShape1"],
                str(getattr(_lone, "type", None)),
            )
        finally:
            for _o in list(bpy.data.objects):
                if _o.name.startswith("fc_"):
                    bpy.data.objects.remove(_o, do_unlink=True)
            _fc_shutil.rmtree(_fc_dir, ignore_errors=True)

    # ---- skins: they cross as authored -----------------------------------------------
    # The import stands every joint off the file, so no skeleton is taken apart first:
    # the pull once flattened every skin's influences under one new root, which cost a
    # rig its controls and a skeleton its hierarchy (2026-12-15).
    check("skins: the manifest lists no bones", not hasattr(ptk.HandoffManifest, "BONES"))

    # Bake template: source-generalized (a USD file a person gives it bakes as it is).
    check(
        "bake template: source token generalized (SRC_FILE, no SRC_FBX)",
        "__" + "SRC_FILE" + "__" in bake_txt and "SRC_FBX" not in bake_txt,
    )
    check(
        "import_payload: a file Blender reads itself is the neutral importer's, no reader of its own here",
        "SceneImport(log_level" in import_src
        and "UsdUtils.import_scene(" not in import_src
        and "import_fbx(" not in import_src
        and "UsdUtils.import_scene(" in _inspect.getsource(_SceneImport.import_scene),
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

    # bake_scene orchestration: the conversion's intermediate is an .fbx.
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

    src_mabake = os.path.join(tempfile.gettempdir(), "btk_mabake_src.mb")
    with open(src_mabake, "w") as f:
        f.write("//Maya ASCII scene\n")
    baked_path = None
    try:
        baked_path = BakeCapture().bake_scene(
            src_mabake, use_cache=False, project=_bake_proj
        )
        # Judge the SUBSTITUTED source line, not the template text.
        _src_line = next(
            (
                line
                for line in _bake_cap.get("script", "").splitlines()
                if line.startswith("SRC_FILE")
            ),
            "",
        )
        check(
            "bake_scene: bakes from the .ma Maya saved of it",
            _src_line.rstrip().endswith('.ma"'),
            _src_line,
        )
        check("bake_scene: returns the .blend path", baked_path.endswith(".blend"))
        BakeCapture().bake_scene(
            src_mabake, use_cache=False, project=_bake_proj, rig_mode="rig", include_animation=False
        )
        check(
            "bake_scene: how a .mb's rigs travel, and whether its motion does, is its reader's to know",
            "'rig_mode': 'rig'" in _bake_cap["script"] and "'include_animation': False" in _bake_cap["script"],
        )
        BakeCapture().bake_scene(src_mabake, use_cache=False, project=_bake_proj, lights=False, triangulate=True)
        check(
            "bake_scene: each other choice of a transfer reaches it too",
            "'lights': False" in _bake_cap["script"] and "'triangulate': True" in _bake_cap["script"] and "'materials': True" in _bake_cap["script"],
            _bake_cap["script"][-3000:],
        )
        _bake_cap.clear()
        try:
            BakeCapture().bake_scene(src_mabake, use_cache=False, project=_bake_proj, shader_type="stingray")
            _refused = ""
        except TypeError as e:
            _refused = str(e)
        check("bake_scene: a choice of a scene this side writes is refused before a launch", "'shader_type'" in _refused and not _bake_cap, _refused)
        import inspect

        _stated = ptk.TransferOptions.read()
        _apart = [
            f"{door.__name__}: {name}"
            for door in (MayaSceneImport.import_scene, MayaSceneImport.import_payload)
            for name, parameter in inspect.signature(door).parameters.items()
            if name in _stated and parameter.default != _stated[name]
        ]
        check("import_scene: a door states no default of its own", not _apart, _apart)
        check(
            "bake_scene: the bake is a project file in <project>/cache/bridge, not temp",
            ptk.FileUtils.is_under(
                baked_path, os.path.join(_bake_proj, "cache", "bridge")
            )
            and os.path.basename(baked_path).startswith("btk_bake_cache_btk_mabake_src_"),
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
        os.remove(src_mabake)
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
                ptk.HandoffManifest.of({"scene": {"fps": 24.0}}).write(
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
                and not os.path.exists(_key_baked[0] + MayaSceneImport.BAKE_SOURCE_SUFFIX),
                str(MayaSceneImport.bake_info(_key_baked[0])),
            )
            # A touch that leaves the engine's code as it was keeps the bake; a
            # change to the code that bakes re-bakes.
            _eng = _si_bake.__file__
            _st = os.stat(_eng)
            _bake_cap.clear()
            try:
                os.utime(_eng, ns=(_st.st_atime_ns, _st.st_mtime_ns + 10**9))
                BakeCapture().bake_scene(_key_src, use_cache=True, project=_bake_proj)
            finally:
                os.utime(_eng, ns=(_st.st_atime_ns, _st.st_mtime_ns))
            _after_touch = "script" in _bake_cap
            _bake_cap.clear()
            with _mock_key.patch.object(MayaSceneImport, "conversion_code", lambda app=True, at=None: "changed"):
                BakeCapture().bake_scene(_key_src, use_cache=True, project=_bake_proj)
            check(
                "bake key: a touched engine keeps the bake, changed code re-bakes",
                not _after_touch and "script" in _bake_cap,
                f"touch re-baked={_after_touch}",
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

    # Added: 2026-12-16. From a command line no Blender runs around it: the installed
    # one writes the .blend, found wherever it is installed, not on PATH alone.
    from types import SimpleNamespace
    from unittest import mock

    from blendertk.env_utils.blender_scene_files import BlenderSceneFiles

    with mock.patch.dict(sys.modules, {"bpy": None}):
        with mock.patch.object(BlenderSceneFiles, "find_blender", return_value="X:/installed/blender.exe"):
            got = MayaSceneImport().blender_path
    check("outside Blender the installed one is found", got == "X:/installed/blender.exe", got)

    # Added: 2026-12-16. With no Maya, the refusal names what opens a .ma without one.
    class _NoMaya(MayaSceneImport):
        maya_path = None

    try:
        said = _NoMaya().require_mayapy()
    except FileNotFoundError as error:
        said = str(error)
    check("no Maya: the refusal says a .ma opens without it", "a .ma opens without" in said, said)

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

    src = os.path.join(tempfile.gettempdir(), "btk_scene_import_src.mb")
    with open(src, "w") as f:
        f.write("//Maya ASCII scene\n")
    tex = os.path.join(tempfile.gettempdir(), "btk_scene_import_BaseColor.png")
    with open(tex, "wb") as f:
        f.write(b"png-bytes")

    calls = {}
    from blendertk.env_utils.ma_file.ma_making import MaMaking

    class _MaStandIn:
        """A ``.ma`` as ``ptk.MaReading`` reads it and ``MaMaking`` lands it: what the test
        says it states (:attr:`says`) and what it becomes (:attr:`lands`)."""

        says: dict = {}
        lands: list = []
        opts: list = []
        rig: dict = {}
        machinery: dict = {}

        def __init__(self, path, **_options):
            self.nodes = SimpleNamespace(nodes={}, curves=lambda: None, parked={}, clips={}, span=None, anim_layers=SimpleNamespace(held={}))

        def manifest(self, **_options):
            return ptk.HandoffManifest.of({"version": ptk.HandoffManifest.VERSION, **self.says})

        def apparatus(self, rig_mode="rig"):
            return dict(self.rig), dict(self.machinery)

        def world(self):
            return None

        def sky(self):
            return None

        def replays(self, **_options):
            return {}

        def rigged(self):
            return set()

        def parked(self):
            return {}

        def clips(self):
            return {}

        def tracks(self):
            return {}

        def slots(self):
            return {}

        def rigs(self, carried=False):
            return []

        def unread(self):
            return []

        @staticmethod
        def spell(path):
            return str(path).rsplit("|", 1)[-1]

        @staticmethod
        def taken_in(_record):
            return []  # no node of the file: a record here took none in

        @classmethod
        def land(cls, nodes, **options):
            cls.opts.append(options)
            if options.get("made") is not None:
                # The maker says what it made of each node: one whose name the scene held
                # already is the object Blender numbered.
                options["made"].update((f"|{obj.name.split('.')[0]}", (obj.name, "")) for obj in cls.lands)
            if options.get("shaders") is not None:  # and which plain material it made of each shader
                worn = [slot.material for obj in cls.lands for slot in getattr(obj, "material_slots", ())]
                options["shaders"].update((mat.name.split(".")[0], (mat, mat.name.split(".")[0])) for mat in worn)
            return list(cls.lands)

        @classmethod
        @contextlib.contextmanager
        def read(cls, *lands, rig=None, machinery=None, **says):
            """Every ``.ma`` read in the block says *says*, holds *rig* and *machinery*
            (``MaReading.apparatus``) and becomes *lands*."""
            cls.says, cls.lands = says, list(lands)
            cls.rig, cls.machinery = rig or {}, machinery or {}
            cls.opts.clear()
            with mock.patch.object(ptk, "MaReading", cls), mock.patch.object(MaMaking, "land", cls.land):
                yield cls

    class StubbedImport(MayaSceneImport):
        @staticmethod
        def _run_script(
            app_exe, script_text, *, artifact, timeout, env=None, on_output=None
        ):
            calls["ran"] = True
            calls["runs"] = calls.get("runs", 0) + 1
            calls["env"], calls["made"] = env, artifact
            with open(artifact, "w") as fh:  # the Maya side saves its .ma
                fh.write("//Maya ASCII scene\n")
            return ptk.ScriptRunResult(artifact, 0, "stub", 0.1, "stub.py")

        def require_mayapy(self):
            return "stub_mayapy"

    wears = [
        # its shader's name in the file, whatever Blender numbered the material made of it
        {
            "name": "M_test",
            "family": "pbr",
            "maps": [],
            "files": [tex],
            "objects": ["objA"],
        },
        # the other object's
        {
            "name": "M_fb",
            "family": "pbr",
            "maps": [],
            "files": [tex],
            "objects": ["objB"],
        },
        {
            "name": "M_nowhere",
            "family": "pbr",
            "maps": [],
            "files": [tex],
            "objects": ["objB"],
        },  # nothing that landed wears it -> skipped
        {
            "name": "M_gone",
            "family": "pbr",
            "maps": [],
            "files": ["X:/missing.png"],
            "objects": ["objB"],
        },  # all files gone -> skipped
    ]

    import blendertk.mat_utils._mat_utils as mat_utils

    orig_create = mat_utils.MatUtils.create_pbr_material
    orig_assign = mat_utils.MatUtils.assign_mat

    class Shown(SimpleNamespace):
        """An object that shows: an import asks each it made whether it does."""

        __hash__ = object.__hash__

        def visible_get(self) -> bool:
            return True

    # objA carries the translated phong in ONE of two slots (multi-material mesh);
    # the swap must touch only that slot. objB's slot has an unrelated material.
    slot_stingray = SimpleNamespace(material=SimpleNamespace(name="M_test.001", keys=lambda: ()))
    slot_other = SimpleNamespace(material=SimpleNamespace(name="untranslated_phong"))
    obj_a = Shown(name="objA", material_slots=[slot_stingray, slot_other])
    slot_fb, slot_gone = (SimpleNamespace(material=SimpleNamespace(name=name, keys=lambda: ())) for name in ("M_fb", "M_gone"))
    obj_b = Shown(name="objB.001", material_slots=[slot_fb, slot_gone])

    def fake_create(files, name=None, **kw):
        calls.setdefault("created", []).append((tuple(files), name))
        return SimpleNamespace(name=name, keys=lambda: ())

    def fake_assign(objects, material, own=False):
        calls["assigned"] = (list(objects), material.name)

    mat_utils.MatUtils.create_pbr_material = fake_create
    mat_utils.MatUtils.assign_mat = fake_assign
    try:
        # scene_settings=False: adoption needs a live scene (bpy); it is covered in
        # the bpy section, and this orchestration also runs under the .venv.
        with _MaStandIn.read(obj_a, obj_b, materials=wears):
            result = StubbedImport().import_scene(src, use_cache=False, scene_settings=False)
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
            "conversion ran and produced the .ma the import consumed",
            calls.get("ran") and calls["made"].endswith(".ma"),
        )
        check(
            "manifest: materials rebuilt from texture files (an entry of missing files, or worn by nothing, skipped)",
            calls.get("created") == [((tex,), "M_test"), ((tex,), "M_fb")],
            f"{calls.get('created')}",
        )
        check(
            "manifest: slot-level swap hit only the matching slot",
            slot_stingray.material.name == "M_test"
            and slot_other.material.name == "untranslated_phong",
        )
        check(
            "manifest: each entry takes its own slots, and one that builds nothing leaves the plain material",
            ("assigned" not in calls, slot_fb.material.name, slot_gone.material.name) == (True, "M_fb", "M_gone"),
            (calls.get("assigned"), slot_fb.material.name, slot_gone.material.name),
        )
        check("the .ma Maya made goes with the import", not os.path.exists(calls["made"]))

        # conversion cache: identical scene + options -> the second import must
        # NOT relaunch Maya; use_cache=False must force a fresh conversion.
        import glob as _glob

        _cache_glob = os.path.join(tempfile.gettempdir(), "maya_to_btk_cache_*")
        _caches_before = set(_glob.glob(_cache_glob))
        runs_before = calls["runs"]
        with _MaStandIn.read(obj_a, obj_b):
            StubbedImport().import_scene(src, scene_settings=False)
            StubbedImport().import_scene(src, scene_settings=False, rig_mode="raw", include_animation=False)
            check(
                "conversion cache: a second import skips the Maya run, however the scene is read",
                calls["runs"] == runs_before + 1,
                f"runs={calls['runs']}",
            )
            StubbedImport().import_scene(src, use_cache=False, scene_settings=False)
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

        # failure path: import blows up -> what Maya made is kept for debugging
        with _MaStandIn.read(), mock.patch.object(MaMaking, "land", side_effect=RuntimeError("import boom")):
            try:
                StubbedImport().import_scene(src, use_cache=False, scene_settings=False)
                check("failure propagates", False)
            except RuntimeError as error:
                check("failure propagates", "import boom" in str(error), str(error))
        check("the .ma Maya made is kept on failure", os.path.exists(calls["made"]))
        os.remove(calls["made"])
    finally:
        mat_utils.MatUtils.create_pbr_material = orig_create
        mat_utils.MatUtils.assign_mat = orig_assign
        os.remove(src)
        os.remove(tex)

    # ---- import_payload: progress, cancellation, level validation --------------
    import shutil as _shutil_pl

    import blendertk.env_utils.fbx_utils as _fbx_pl
    from blendertk.env_utils._env_utils import EnvUtils as _env_pl
    from blendertk.env_utils.maya_bridge._scene_import import (
        FBX_IMPORT_OPTIONS as _FBX_OPTS,
    )

    _pl_dir = tempfile.mkdtemp(prefix="btk_payload_")
    _pl_fbx = os.path.join(_pl_dir, "payload.fbx")
    _pl_ma = os.path.join(_pl_dir, "payload.ma")
    for _pl_path in (_pl_fbx, _pl_ma):
        with open(_pl_path, "wb") as fh:
            fh.write(b"bytes")
    _pl_seen = {}
    _pl_reads = ("Reading the Maya scene", "Reading its rigs and materials")

    def _steps(reports):
        """What an import of the ``.ma`` reported once it was read."""
        return [m for _, _, m in reports if m not in _pl_reads]

    def _pl_import(filepath, **opts):
        _pl_seen["opts"] = opts
        return []

    _pl_orig = _fbx_pl.FbxUtils.import_fbx
    _fbx_pl.FbxUtils.import_fbx = staticmethod(_pl_import)
    try:
        _reports = []
        with _MaStandIn.read():
            MayaSceneImport().import_payload(
                _pl_ma,
                reduce_keys=False,
                progress=lambda d, t, m: _reports.append((d, t, m)),
            )
        check(
            "import_payload: progress before every step and once at the end",
            [m for _, _, m in _reports]
            == [*_pl_reads, "Importing the scene", "Imported"]
            and [d for d, _, _ in _reports] == [0, 0, 0, 1]
            and all(t == 1 for _, t, _ in _reports[2:]),
            str(_reports),
        )
        _reports_fbx = []
        MayaSceneImport().import_payload(
            _pl_fbx,
            reduce_keys=False,
            fbx_options={"use_anim": False},
            progress=lambda d, t, m: _reports_fbx.append(m),
        )
        check(
            "import_payload: an FBX is imported as it is, its options over FBX_IMPORT_OPTIONS, its rate for an empty scene alone",
            (_reports_fbx, _pl_seen.get("opts"))
            == (["Importing the FBX", "Imported"], dict(_FBX_OPTS, use_anim=False, adopt_rate=not _env_pl.scene_has_content())),
            (_reports_fbx, _pl_seen.pop("opts", None)),
        )
        # A step runs only when the manifest carries its section.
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
        _reports_shots = []
        with _MaStandIn.read(
            lights=[{"path": ["L"], "light": {"type": "SphereLight"}}], shots=_shots_section
        ), mock.patch.object(MayaSceneImport, "build_lights", classmethod(lambda cls, manifest, objects: ([], []))):
            MayaSceneImport().import_payload(
                _pl_ma,
                reduce_keys=False,
                progress=lambda d, t, m: _reports_shots.append((d, t, m)),
            )
        check(
            "import_payload: a manifest with a shots section adds the shot-rebuild "
            "step, last",
            _steps(_reports_shots)
            == [
                "Importing the scene",
                "Building the lights",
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
            # A joint is a bone here: the shot lists its armature, and remembers the joint.
            _arm_st = _bpy_shots.data.objects.new("hose_rig", _bpy_shots.data.armatures.new("hose_rig"))
            _bpy_shots.context.scene.collection.objects.link(_arm_st)
            _bpy_shots.context.view_layer.objects.active = _arm_st
            _bpy_shots.ops.object.mode_set(mode="EDIT")
            _arm_st.data.edit_bones.new("hose_jnt").tail = (0, 1, 0)
            _bpy_shots.ops.object.mode_set(mode="OBJECT")
            _joint_shots = copy.deepcopy(_shots_section)
            _joint_shots["store"]["shots"][0].update(name="Joints", objects=["hose_jnt", "an_ikHandle"])
            MayaSceneImport()._apply_scene_data(
                {"version": ptk.HandoffManifest.VERSION, "shots": _joint_shots}, [_arm_st]
            )
            _joint_shot = _BSS.active().shot_by_name("Joints")
            check(
                "a joint a shot lists: its armature is listed here, for the joint",
                (_joint_shot.objects, _joint_shot.metadata.get("stands_for"))
                == (["hose_rig"], {"hose_rig": ["hose_jnt"], "": ["an_ikHandle"]}),
                f"{_joint_shot.objects} {_joint_shot.metadata}",
            )
            _joint_home = _BSS.export_transfer(objects=["hose_rig"])["store"]["shots"][-1]
            check(
                "and the joint goes home as the shot's member",
                (_joint_home["objects"], _joint_home["metadata"]) == (["hose_jnt", "an_ikHandle"], {}),
                str(_joint_home),
            )
            _BSS.clear_active()
            _bpy_shots.context.scene.pop("shot_store", None)
            _bpy_shots.data.objects.remove(_arm_st)
        _reports_declined = []
        with _MaStandIn.read(shots=_shots_section):
            MayaSceneImport().import_payload(
                _pl_ma,
                reduce_keys=False,
                scene_data=False,
                progress=lambda d, t, m: _reports_declined.append((d, t, m)),
            )
        check(
            "import_payload: scene_data=False leaves the sections alone",
            "Landing the scene data" not in [m for _, _, m in _reports_declined],
            str(_reports_declined),
        )
        # A payload an older release wrote may still carry what it kept to come
        # home by (a ``native`` section): it lands as any other, no step its own.
        _reports_native = []
        with _MaStandIn.read(
            shots=_shots_section, native={"arrivals": [{"app": "maya", "nodes": {"pCube1": "0"}, "units": [["pCube1"]]}]}
        ):
            MayaSceneImport().import_payload(
                _pl_ma,
                reduce_keys=False,
                progress=lambda d, t, m: _reports_native.append((d, t, m)),
            )
        _steps_native = [m for _, _, m in _reports_native]
        check(
            "import_payload: a payload that still carries a native section lands as any other",
            _steps_native[-2:] == ["Landing the scene data", "Imported"],
            str(_steps_native),
        )
        if _bpy_shots is not None:
            _BSS.clear_active()
            _bpy_shots.context.scene.pop("shot_store", None)
        # Bug: the lights were rebuilt after the rig, and a light's rebuild
        # replaces the empty the carrier landed it as: a rig record built on
        # that empty (a spot aimed at a target) went with it, and the light
        # stood still. Fixed: 2026-12-14
        if _bpy_shots is not None:
            _lamp = _bpy_shots.data.objects.new("lamp_LT", None)
            _look = _bpy_shots.data.objects.new("look_LT", None)
            for _obj in (_lamp, _look):
                _bpy_shots.context.scene.collection.objects.link(_obj)
            _engine_lt = MayaSceneImport()

            def _rig_aims(self, manifest, imported, made=None, names=None, rests=None, solves=None):
                node = next(o for o in imported if o.name == "lamp_LT")
                node.constraints.new("TRACK_TO").target = _bpy_shots.data.objects["look_LT"]

            with mock.patch.object(_ApparatusLanding, "build", _rig_aims), _MaStandIn.read(
                _lamp,
                _look,
                lights=[{"path": ["lamp_LT"], "light": {"type": "SphereLight"}}],
                rig={"graph": {"records": [{"id": "r"}]}, "plan": {}},
            ):
                _engine_lt.import_payload(_pl_ma, reduce_keys=False)
            _lit = _bpy_shots.data.objects.get("lamp_LT")
            _lit_said = (getattr(_lit, "type", None), [c.type for c in getattr(_lit, "constraints", ())])
            check(
                "import_payload: a rig record built on a light's node stays on the light",
                _lit_said == ("LIGHT", ["TRACK_TO"]),
                str(_lit_said),
            )
            for _name in ("lamp_LT", "look_LT"):
                if _name in _bpy_shots.data.objects:
                    _bpy_shots.data.objects.remove(_bpy_shots.data.objects[_name])
        # An attribute the file's own curve plays keeps that curve: the shots section's
        # channel, a coarser record of the same keys, is not laid over it. Bug: with a
        # shots section, empty or not, the file's curves of a person's attributes were left
        # out whole, so one no shot names lost its keys. Fixed: 2026-12-21
        if _bpy_shots is not None:
            _own = _bpy_shots.data.objects.new("own_keys", None)
            _bpy_shots.context.scene.collection.objects.link(_own)
            for _frame, _value in ((1, 0.0), (20, 3.0)):
                _own["spin"] = _value
                _own.keyframe_insert('["spin"]', frame=_frame)
            _over = {"spin": {"value": 0.0, "keys": [[1.0, 0.0, "linear"], [11.0, 90.0, "linear"]]}}
            with _MaStandIn.read(_own, shots=dict(_shots_section, channels={"own_keys": _over})):
                MayaSceneImport().import_payload(_pl_ma, reduce_keys=False)
            from blendertk.anim_utils._anim_utils import AnimUtils as _AU_own

            _keys_own = [tuple(k.co) for c in _AU_own.get_fcurves(_own) for k in c.keyframe_points]
            check("import_payload: an attribute the file keys keeps the file's keys", _keys_own == [(1.0, 0.0), (20.0, 3.0)], str(_keys_own))
            _bpy_shots.data.objects.remove(_own)
        if _bpy_shots is not None:
            _BSS.clear_active()
            _bpy_shots.context.scene.pop("shot_store", None)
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
        _reports_late = []

        def _late_stop(d, t, m):
            _reports_late.append((d, t, m))
            return d == 0

        try:
            with _MaStandIn.read(lights=[{"path": ["L"], "light": {"type": "SphereLight"}}]), mock.patch.object(
                MayaSceneImport, "build_lights", classmethod(lambda cls, manifest, objects: ([], []))
            ):
                MayaSceneImport().import_payload(_pl_ma, reduce_keys=False, progress=_late_stop)
            _late = "finished"
        except ptk.OperationCancelled as error:
            _late = f"stopped: {error}"
        check(
            "import_payload: a stop once the payload lands finishes the landing",
            _late == "finished"
            and _steps(_reports_late) == ["Importing the scene", "Building the lights", "Imported"],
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
        # itself raises (the method's own contract).
        from unittest import mock as _mock_pl

        _failed = []
        _eng_clock = MayaSceneImport()
        _eng_clock.logger.warning = lambda msg, *a, **k: _failed.append(str(msg))
        try:
            with _mock_pl.patch.object(
                MayaSceneImport, "_apply_scene_manifest", side_effect=RuntimeError("bad fps")
            ), _MaStandIn.read():
                _eng_clock.import_payload(_pl_ma, reduce_keys=False, scene_settings=True)
            _clock = "finished"
        except RuntimeError as error:
            _clock = f"raised: {error}"
        finally:
            del _eng_clock.logger.warning  # the class's one logger
        check(
            "import_payload: a clock adoption that fails is said, not raised",
            _clock == "finished" and any("Adopting the scene clock failed (bad fps)" in w for w in _failed),
            f"{_clock} | {_failed}",
        )
        # A stop before the file lands changed nothing, so it leaves no empty step in the
        # history: the neutral importer's, as the conversion's.
        import blendertk.env_utils.scene_import as _plain_home

        def _stop_the_conversion():
            with _MaStandIn.read():
                MayaSceneImport().import_payload(_pl_ma, reduce_keys=False, progress=lambda d, t, m: False)

        for _stopped_label, _stopped in (
            ("SceneImport", lambda: _SceneImport().import_scene(_pl_fbx, reduce_keys=False, progress=lambda d, t, m: False)),
            ("import_payload", _stop_the_conversion),
        ):
            with _mock_pl.patch.object(_plain_home.CoreUtils, "undo_push") as _undo_pushed:
                try:
                    _stopped()
                    _stop_early = "finished"
                except ptk.OperationCancelled:
                    _stop_early = "stopped"
            check(
                f"{_stopped_label}: a stop before the file lands pushes no undo step",
                _stop_early == "stopped" and not _undo_pushed.called,
                f"{_stop_early} | pushed {_undo_pushed.call_count} step(s)",
            )
        # The neutral importer has it the same way, of a file Blender reads itself.
        _plain, _plain_warned = _SceneImport(), []
        _plain.logger.warning = lambda msg, *a, **k: _plain_warned.append(str(msg))
        try:
            with _mock_pl.patch.object(_SceneImport, "adopt_clock", side_effect=RuntimeError("bad fps")):
                _plain.import_scene(_pl_fbx, reduce_keys=False, scene_settings=True)
            _clock = "finished"
        except RuntimeError as error:
            _clock = f"raised: {error}"
        finally:
            del _plain.logger.warning  # the class's one logger
        check(
            "SceneImport: a clock adoption that fails is said, not raised",
            _clock == "finished" and any("Adopting the scene clock failed (bad fps)" in w for w in _plain_warned),
            f"{_clock} | {_plain_warned}",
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
            if HERE not in sys.path:
                sys.path.insert(0, HERE)
            from scene_states import undone_in_sculpt_mode

            for _name in ("PayloadObject",):
                if _name in _names:
                    _bpy_undo.data.objects.remove(_bpy_undo.data.objects[_name])
            _fault = undone_in_sculpt_mode(lambda: MayaSceneImport().import_payload(_pl_fbx, reduce_keys=False))
            check("import_payload: in Sculpt Mode, one undo takes the import out", not _fault, _fault)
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


    _psrc = os.path.join(tempfile.gettempdir(), "btk_progress_src.mb")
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
            "bake_scene: the default reduction level reaches the bake script (None: every key lands)",
            "'reduce_keys': None" in _prog.get("bake_script", ""),
        )
        _pbakes.append(
            _ProgressStub().bake_scene(
                _psrc, use_cache=False, reduce_keys=False, project=_bake_proj
            )
        )
        check(
            "bake_scene: reduce_keys=False keeps every key (None)",
            "'reduce_keys': None" in _prog.get("bake_script", ""),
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
        _k_ext = MayaSceneImport._bake_key(_psrc, MayaSceneImport._options(reduce_keys="extremes"))
        _k_off = MayaSceneImport._bake_key(_psrc)
        with _mock_key.patch.object(MayaSceneImport, "KEY_REDUCTION_MAX_ERROR", _bound * 2):
            _k_err = MayaSceneImport._bake_key(_psrc, MayaSceneImport._options(reduce_keys="extremes"))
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
        or SimpleNamespace(name=name, keys=lambda: ())
    )
    _mu.MatUtils.create_mat = staticmethod(
        lambda mat_type="standard", name="": _routed.setdefault("bare", []).append(name)
        or SimpleNamespace(name=name, keys=lambda: ())
    )
    _mm.MatManifest.wire = classmethod(
        lambda cls, mat, maps, plays=(), seen=None: _routed.setdefault("stated", []).append((mat.name, list(maps)))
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
        slot = SimpleNamespace(material=SimpleNamespace(name="M_entry", keys=lambda: ()))
        obj = SimpleNamespace(name="objE", material_slots=[slot])
        path = os.path.join(tempfile.gettempdir(), "btk_entry.manifest.json")
        with open(path, "w", encoding="utf-8") as fh:
            _json_entry.dump(document, fh)
        engine = MayaSceneImport(log_level="INFO")
        seen = _Lines()
        engine.logger.addHandler(seen)
        try:
            _MaterialLanding(engine.logger).rebuild(path, [obj], **options)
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
        _MaterialLanding(MayaSceneImport().logger).rebuild(_rival_doc, [_crate])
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

    bake_txt = _template_text(_BAKE_TEMPLATE)
    _engine_src = _inspect.getsource(MayaSceneImport.import_payload)
    check(
        "engine: a USD file imports through UsdUtils.import_scene (every prim, hidden stay hidden, map1 active)",
        _inspect.getsource(_SceneImport.import_scene).count("UsdUtils.import_scene(") == 1
        and "UsdUtils.import_usd(" not in _inspect.getsource(_SceneImport.import_scene)
        and "UsdUtils.import_scene(" not in _engine_src
        and "UsdUtils.import_scene(" not in _inspect.getsource(MayaSceneImport.import_scene),
    )
    check(
        "bake template: a source imports through the engine (no importer of its own)",
        "import_payload(" in bake_txt
        and "usd_import" not in bake_txt
        and "fbx_import" not in bake_txt and "import_fbx" not in bake_txt,
    )
    _key_before = MayaSceneImport._cache_key(__file__, {})
    # The manifest's version, raised whenever an entry's shape changes,
    # must miss a payload cached before it.
    _version_held = ptk.HandoffManifest.VERSION
    try:
        ptk.HandoffManifest.VERSION = _version_held + 1
        _key_newer = MayaSceneImport._cache_key(__file__, {})
    finally:
        ptk.HandoffManifest.VERSION = _version_held
    check(
        "cache key: the manifest's version is part of the conversion identity",
        _key_newer != _key_before,
    )

    check(
        "engine: a USD file's materials scope is stripped (prim-path keyed)",
        "_strip_materials_scope(imported, given, log)"
        in _inspect.getsource(__import__("blendertk").UsdUtils.import_scene),
    )
    import shutil as _shutil_bp

    _shutil_bp.rmtree(_bake_proj, ignore_errors=True)

    # ---- behavioral (needs bpy) --------------------------------------------------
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

        _eng2 = MayaSceneImport()

        # `version` names the document's schema, never the writer: a producer
        # with a number of its own leaves a schema change no number to turn.
        import re as _re_ver

        with open(mb.__file__, encoding="utf-8") as _fh:
            check(
                "manifest: the producer states no version of its own",
                not _re_ver.findall(r'"version":\s*\d+', _fh.read()),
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
        _kept = UsdUtils._strip_materials_scope(_imp, _scope_usda, _eng2.logger)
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
        bpy.ops.wm.read_factory_settings(use_empty=True)
        _scope_whole = list(UsdUtils.import_scene(_scope_usda) or [])
        check(
            "import_scene: the reader strips the materials Scope itself",
            all(o.type != "EMPTY" for o in _scope_whole)
            and any(o.type == "MESH" for o in _scope_whole)
            and not any(o.type == "EMPTY" for o in bpy.data.objects),
            str([(o.name, o.type) for o in bpy.data.objects]),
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
        _kept2 = UsdUtils._strip_materials_scope(_imp2, _xform_usda, _eng2.logger)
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
        _kept3 = UsdUtils._strip_materials_scope(_imp3, _nested_usda, _eng2.logger)
        check(
            "scope strip: a materials Scope nested under the exported root is removed",
            sorted(o.name for o in _kept3) == ["asset_grp", "wall"]
            and "mtl" not in bpy.data.objects,
            str(_imp3_names) + " -> " + str([o.name for o in _kept3]),
        )
        os.remove(_nested_usda)

        # ---- name reclaim (real Blender datablock naming) --------------------
        # A rebuilt material is necessarily created while the FBX-carried one
        # still owns the name, so Blender hands it "M_x.001"; once the FBX one
        # is purged the name is free and must be taken back. Left unclaimed, the
        # suffix rides into the next hand-off and compounds -- names are the
        # binding for a game-engine-bound asset (live production report).
        bpy.ops.wm.read_factory_settings(use_empty=True)
        _engine = MayaSceneImport(log_level="WARNING")

        _clashed = bpy.data.materials.new("M_claim.001")
        _MaterialLanding(_engine.logger)._claim_material_name(_clashed, "M_claim")
        check(
            "name reclaim: a freed source name is taken back",
            _clashed.name == "M_claim",
        )

        _holder = bpy.data.materials.new("M_held")
        _other = bpy.data.materials.new("M_held.001")
        _MaterialLanding(_engine.logger)._claim_material_name(_other, "M_held")
        check(
            "name reclaim: a name still in use is never stolen",
            _other.name == "M_held.001" and _holder.name == "M_held",
            f"{_other.name} / {_holder.name}",
        )

        # A later step may remove what a landing made (a baked rig's controls): what a
        # document calls it then means nothing among what is left, never the name it had.
        # (What each Empty was, its size and what the screen shows of it are the maker's,
        # read of the file: test_ma_making.)
        bpy.ops.wm.read_factory_settings(use_empty=True)
        _grp, _loc = _mk_obj("asset_GRP"), _mk_obj("snap_LOC")
        _tag_names = _LandedNames.of_paths({_grp.name: "|asset_GRP", _loc.name: "|snap_LOC"}, spell=lambda path: path.rsplit("|", 1)[-1])
        _left = [_tag_names.standing(objects)[0]("snap_LOC") for objects in ([_grp, _loc], [_grp])]
        check("names: a record names only what stands still", _left == [_loc.name, None], _left)

        # ---- scene settings: the manifest's ``scene`` section + file fallbacks ----
        # Measured before this existed: a USD dropped the fps (30 -> 24),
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
        _got = MayaSceneImport()._apply_scene_manifest(_man)
        check(
            "scene manifest: fps adopted",
            _scn.render.fps == 30 and _scn.render.fps_base == 1.0,
        )
        # VERBATIM: a round trip drifted a frame per hop while an importer's default
        # shifted the curves and this shifted to match.
        check(
            "scene manifest: the clock is adopted verbatim",
            (_scn.frame_start, _scn.frame_end) == (5, 100)
            and (_scn.frame_preview_start, _scn.frame_preview_end) == (10, 90)
            and _scn.use_preview_range
            and _scn.frame_current == 42,
            f"{_scn.frame_start}-{_scn.frame_end} / {_scn.frame_preview_start}-{_scn.frame_preview_end} @ {_scn.frame_current}",
        )
        check("scene manifest: the applied record is returned", _got.get("fps") == 30.0)
        check(
            "scene manifest: no manifest -> nothing applied, no raise",
            MayaSceneImport()._apply_scene_manifest(None) == {},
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
        _fbx_by = ptk.FbxFile.load(_fbx_out, raw_payloads=False).creator()
        check(
            "FbxFile.creator: a file Blender wrote names Blender (what Maya's reader goes by)",
            "blender" in _fbx_by.lower(),
            repr(_fbx_by),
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

        # A file Blender reads itself states its own clock, the neutral importer's to
        # adopt (fps from the FBX, no shift on a USD's).
        bpy.ops.wm.read_factory_settings(use_empty=True)
        _SceneImport().adopt_clock(_usd_out)
        check(
            "scene fallback: a USD file's stage record adopted 1:1",
            bpy.context.scene.render.fps == 30
            and (bpy.context.scene.frame_start, bpy.context.scene.frame_end)
            == (10, 90),
        )
        # A ``.ma`` states its own too, read of the file with no Maya (the twin of
        # mayatk's ``SceneImport.stated_settings``).
        _timed = ptk.MaText.new(linear="centimeter", angle="degree", time="ntsc")
        ptk.MaLanding(_timed, {}).clock({"frame_start": 10, "frame_end": 90, "anim_start": 5, "anim_end": 100, "frame_current": 42, "linear_unit": "in"})
        _ma_rec = _SceneImport.stated_settings(_timed.write(os.path.join(_tmp_scene, "timed.ma")))
        check(
            "scene fallback: a .ma states its own clock",
            _ma_rec
            == {"fps": 30.0, "frame_start": 10.0, "frame_end": 90.0, "anim_start": 5.0, "anim_end": 100.0, "frame_current": 42.0, "linear_unit": "in", "angular_unit": None, "image_size": None, "color_management": None},
            str(_ma_rec),
        )
        # An importer that lands its curves late has the range follow them.
        bpy.ops.wm.read_factory_settings(use_empty=True)
        _shifted = _SceneImport().adopt_clock(_fbx_out, frame_offset=1.0)
        check(
            "scene fallback: an FBX's span shifted with its curves",
            (_shifted.get("anim_start"), _shifted.get("anim_end")) == (11.0, 91.0)
            and bpy.context.scene.render.fps == 30,
            str(_shifted),
        )

        # USD animation ownership: Blender's importer streams animated xforms from
        # the file through a TRANSFORM_CACHE constraint, a by-path dependency. The
        # engine bakes it to keys.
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
        _baked_n = UsdUtils._own_animation(_usd_out, _usd_objs, MayaSceneImport().logger)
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
            UsdUtils._own_animation(_usd_out, _usd_objs, MayaSceneImport().logger) == 0,
        )
        # The neutral importer: each file by its own reader, whole. A USD's motion
        # is the scene's own keys, an FBX's too, a glTF arrives natively; the
        # transfer's class hands such a file down and adds no step of its own.
        _plain_got = {}
        for _plain_kind, _plain_file in (("usd", _usd_out), ("fbx", _fbx_out)):
            bpy.ops.wm.read_factory_settings(use_empty=True)
            _plain_objs = _SceneImport(log_level="WARNING").import_scene(_plain_file)
            _plain_cube = next((o for o in _plain_objs if o.name.startswith("anim_cube")), None)
            bpy.context.scene.frame_set(90)
            _plain_got[_plain_kind] = (
                _plain_cube is not None
                and not _plain_cube.constraints
                and abs(_plain_cube.matrix_world.translation.x - 2.0) < 1e-3,
                bpy.context.scene.render.fps,
                len(bpy.data.cache_files),
            )
        check(
            "SceneImport: a USD and an FBX arrive with their motion keyed and their clock, into an empty scene",
            _plain_got == {"usd": (True, 30, 0), "fbx": (True, 30, 0)},
            str(_plain_got),
        )
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.ops.mesh.primitive_cube_add()
        bpy.context.active_object.name = "gl_cube"
        _glb_out = os.path.join(_tmp_scene, "plain.glb")
        bpy.ops.export_scene.gltf(filepath=_glb_out)
        bpy.ops.wm.read_factory_settings(use_empty=True)
        _glb_objs = _SceneImport(log_level="WARNING").import_scene(_glb_out)
        check(
            "SceneImport: a glTF arrives through Blender's own importer",
            [o.type for o in _glb_objs] == ["MESH"] and _SceneImport.reads(_glb_out) and not _SceneImport.reads("a.ma"),
            str([(o.name, o.type) for o in _glb_objs]),
        )
        # Thinning takes the level, as mayatk's does: a bake's per-frame keys go, and
        # a falsy level keeps every key.
        from blendertk.anim_utils._anim_utils import AnimUtils as _AU_thin

        bpy.ops.wm.read_factory_settings(use_empty=True)
        _thin_objs = _SceneImport(log_level="WARNING").import_scene(_fbx_out, reduce_keys=False)

        def _thin_count():
            return sum(len(fc.keyframe_points) for fc in _AU_thin.get_fcurves(_thin_objs))

        _thin_before = _thin_count()
        _thin_off = _SceneImport.thin_keys(_thin_objs, False)
        _thin_kept = _thin_count()
        _thin_on = _SceneImport.thin_keys(_thin_objs, "extremes")
        check(
            "SceneImport.thin_keys: by level, a bake's keys thinned and a falsy level keeping every key",
            _thin_off is None and _thin_on is None and _thin_before == _thin_kept > _thin_count() > 0,
            f"{_thin_before} -> {_thin_kept} -> {_thin_count()}",
        )
        bpy.ops.wm.read_factory_settings(use_empty=True)
        with mock.patch.object(MayaSceneImport, "_apply_scene_manifest") as _no_step, mock.patch.object(
            MayaSceneImport, "hide_relationship_lines"
        ) as _no_overlay, mock.patch.object(_SceneImport, "import_scene", return_value=["landed"]) as _handed:
            _down = MayaSceneImport().import_payload(_usd_out, reduce_keys=False, usd_options={"scale": 2.0})
        check(
            "import_payload: a file Blender reads itself is handed to the neutral importer, with no step of the transfer",
            _down == ["landed"]
            and not _no_step.called
            and not _no_overlay.called
            and _handed.call_args.kwargs.get("usd_options") == {"scale": 2.0}
            and _handed.call_args.kwargs.get("reduce_keys") is False,
            str(_handed.call_args),
        )
        try:
            _SceneImport().import_scene(os.path.join(_tmp_scene, "scene.ma"))
            _refused = False
        except ValueError:
            _refused = True
        check("SceneImport: another application's scene is not its to read", _refused)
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
        finally:
            bpy.ops.wm.read_factory_settings(use_empty=True)
            shutil.rmtree(_pg_proj, ignore_errors=True)
        import shutil as _shutil

        _shutil.rmtree(_tmp_scene, ignore_errors=True)

    _bake_txt = _template_text(_BAKE_TEMPLATE)
    _payload_src2 = _inspect.getsource(MayaSceneImport.import_payload)
    check(
        "bake template adopts the scene clock and owns a USD file's animation",
        "scene_settings=True" in _bake_txt
        and "_apply_scene_manifest" in _payload_src2
        and "_own_animation(" in _inspect.getsource(__import__("blendertk").UsdUtils.import_scene),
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

        def _dome(**fields):
            return {"name": "skydome", "axis_up": "Y", **fields}

        _sky, _override = _png("sky"), _png("override")
        _out = MayaSceneImport.apply_world(
            _dome(hdri=_sky, strength=4.0, center=[1.0, 0.0, 0.0]),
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
            _dome(hdri=_sky, strength=1.0, center=[0.0, 0.0, 1.0])
        )
        _rot = (_LightUtils.get_world_hdri() or {}).get("rotation")
        check(
            "an unturned Maya dome is a 90 degree world rotation",
            _rot is not None and abs(_rot - 90.0) < 1e-4,
            f"{_rot}",
        )
        _out = MayaSceneImport.apply_world(
            _dome(hdri=_sky, strength=4.0, center=[1.0, 0.0, 0.0]),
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
            _dome(name="flatdome", color=[0.2, 0.3, 0.4], strength=2.0)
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
        _hidden = _dome(name="offdome", color=[0.2, 0.3, 0.4], strength=2.0, hidden=True)
        _out = MayaSceneImport.apply_world(_hidden, strength=0.35)
        check("a dome the scene hides lights no world", _out.get("sky_dome") == "", f"{_out}")
        _out = MayaSceneImport.apply_world(_hidden, strength=0.35, include_hidden=True)
        check(
            "...unless the hidden ones are asked for (a bake's Include Hidden Lights)",
            _out.get("sky_dome") == "offdome",
            f"{_out}",
        )
        _out = MayaSceneImport.apply_world(None, strength=0.35)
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
    # temp into one throwaway root and announces it; assert we INHERITED it (this
    # suite's own folder lies under it) rather than assume the env crossed the
    # process boundary.
    _sandbox_root = os.environ.get("BLENDERTK_TEST_TEMP_ROOT")
    if _sandbox_root:
        check(
            "temp isolation: this suite writes under the runner's throwaway root",
            os.path.commonpath([os.path.realpath(tempfile.gettempdir()), os.path.realpath(_sandbox_root)])
            == os.path.realpath(_sandbox_root),
            f"{tempfile.gettempdir()} != {_sandbox_root}",
        )

    # ---- a chain's TIP joint survives the FBX pull ---------------------------
    # Maya's FBX exporter appends NO synthetic `<parent>_end` bones, so the
    # "leaf bone" the importer would ignore is a real tip joint. Dropping it cost
    # 7 of 217 rig records on the production module (`LookupError` on each
    # chain's last joint, demoted to the bake), and any skin weighted to a tip lost that influence (backlog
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
    # scene here holds a control the import strips the same way.
    _sel_tmp = ptk.TempArtifacts("btk_bake_selection_test", policy="scoped")
    _sel_baked = None
    try:
        _sel_ma = _sel_tmp.path(extension=".ma")
        with open(_sel_ma, "w", encoding="utf-8") as fh:
            fh.write(
                """//Maya ASCII 2025 scene
requires maya "2025";
currentUnit -l centimeter -a degree -t film;
createNode transform -n "SEL_GRP";
createNode transform -n "SEL_BOX" -p "SEL_GRP";
createNode mesh -n "SEL_BOXShape" -p "SEL_BOX";
    setAttr -s 3 ".vt[0:2]"  0 0 0 10 0 0 0 10 0;
    setAttr -s 3 ".ed[0:2]"  0 1 0 1 2 0 2 0 0;
    setAttr ".fc[0]" -type "polyFaces" f 3 0 1 2 ;
createNode transform -n "SEL_CTRL" -p "SEL_GRP";
createNode nurbsCurve -n "SEL_CTRLShape" -p "SEL_CTRL";
    setAttr ".cc" -type "nurbsCurve" 1 1 0 no 3 2 0 1 2 0 0 0 5 0 0;
createNode controller -n "SEL_CTRL_tag";
connectAttr "SEL_CTRL.msg" "SEL_CTRL_tag.act";
"""
            )
        _sel_baked = MayaSceneImport().bake_scene(
            _sel_ma, use_cache=False, project=_sel_tmp.dir_path(), rig_mode="bake"
        )
        check(
            "bake (real child): the bake's scene records its source",
            os.path.normcase(MayaSceneImport.bake_source(_sel_baked) or "")
            == os.path.normcase(os.path.normpath(_sel_ma)),
            str(MayaSceneImport.bake_info(_sel_baked)),
        )
        _sel_file = MayaSceneImport().convert_file(_sel_ma, _sel_baked + ".person.blend", use_cache=False)
        with bpy.data.libraries.load(_sel_file) as (_sel_src, _sel_dst):
            _sel_texts = list(_sel_src.texts)
        check(
            "convert (real child): a file made for a person holds no record of ours",
            _sel_texts == [],  # Bug, fixed 2026-12-23: an empty record in every converted file
            f"texts={_sel_texts}",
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
        _sel_tmp.cleanup()

    # ---- a node lands as the kind it is; a rig's parts are bones only where it must
    # Added: 2026-12-19. Every transform a rig read or drove landed as a bone, so an
    # Empty an IK or a constraint reads, made in Blender and sent to Maya, came back a
    # bone of a new armature. Only a rig that reads a node's own channel while it moves
    # what that node hangs under needs bones (RIG_GRAPH_SCHEMA 15.26).
    _kind_tmp = ptk.TempArtifacts("btk_land_by_kind_test", policy="scoped")
    try:
        _kind_ma = _kind_tmp.path(extension=".ma")
        with open(_kind_ma, "w", encoding="utf-8") as fh:
            fh.write(
                """//Maya ASCII 2025 scene
requires maya "2025";
currentUnit -l centimeter -a degree -t film;
createNode transform -n "lead";
createNode locator -n "leadShape" -p "lead";
createNode joint -n "j0";
createNode joint -n "j1" -p "j0";
    setAttr ".t" -type "double3" 10 0 0 ;
createNode transform -n "grp";
createNode transform -n "ctl" -p "grp";
createNode locator -n "ctlShape" -p "ctl";
connectAttr "lead.rz" "j0.rz";
connectAttr "ctl.rz" "grp.rz";
"""
            )
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport(log_level="ERROR").import_scene(_kind_ma, rig_mode="rig", use_cache=False)
        _kind_objs = {o.name: o.type for o in bpy.data.objects if o.type in ("EMPTY", "ARMATURE")}
        _kind_bones = sorted(b.name for o in bpy.data.objects if o.type == "ARMATURE" for b in o.data.bones)
        check(
            "rig landing: a node a rig reads is the kind it is, an Empty beside the joints it turns",
            _kind_objs.get("lead") == "EMPTY" and "lead" not in _kind_bones and "j0" in _kind_bones,
            f"{_kind_objs} bones={_kind_bones}",
        )
        check(
            "rig landing: a rig that reads a node while it moves what holds it is bones, joints or none",
            {"ctl", "grp"} <= set(_kind_bones) and "ctl" not in _kind_objs and "grp" not in _kind_objs,
            f"{_kind_objs} bones={_kind_bones}",
        )
    finally:
        bpy.ops.wm.read_factory_settings(use_empty=True)
        _kind_tmp.cleanup()

    # ---- a hierarchy is as deep as it is -------------------------------------
    # Bug, fixed 2026-12-25: a chain of more than some 900 joints did not land, for the walks of
    # a skeleton call themselves once a joint and Python stops them near 1,000.
    _deep_tmp = ptk.TempArtifacts("btk_land_deep_test", policy="scoped")
    try:
        _deep_ma, _deep_path = _deep_tmp.path(extension=".ma"), ""
        with open(_deep_ma, "w", encoding="utf-8") as fh:
            fh.write('//Maya ASCII 2025 scene\nrequires maya "2025";\ncurrentUnit -l centimeter -a degree -t film;\n')
            for _i in range(1050):
                fh.write(f'createNode joint -n "j{_i}"' + (f' -p "{_deep_path}"' if _i else "") + ';\n\tsetAttr ".t" -type "double3" 1 0 0;\n')
                _deep_path += f"|j{_i}"
        bpy.ops.wm.read_factory_settings(use_empty=True)
        try:
            MayaSceneImport(log_level="ERROR").import_scene(_deep_ma, use_cache=False)
            _deep_said = [round((o.matrix_world @ o.data.bones["j1049"].head_local).length * 100.0, 2) for o in bpy.data.objects if o.type == "ARMATURE"]
        except RecursionError as e:
            _deep_said = str(e)
        check("a chain of 1,050 joints lands whole", _deep_said == [1050.0], _deep_said)
    finally:
        bpy.ops.wm.read_factory_settings(use_empty=True)
        _deep_tmp.cleanup()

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
        # Why the copy exists: 5.1 refuses the file. 5.3 reads it (its importer says
        # so); decoded there too, a scene's images are the same PNGs on each version.
        from io_scene_gltf2.io.imp import gltf2_io_gltf as _reader

        _reads_ktx2 = "KHR_texture_basisu" in open(_reader.__file__, encoding="utf-8").read()
        try:
            _bpy.ops.import_scene.gltf(filepath=_required)
            _refused = ""
        except RuntimeError as e:
            _refused = str(e)
        check(
            "glTF: Blender's own importer refuses required KHR_texture_basisu where it does not read it",
            ("KHR_texture_basisu" in _refused) != _reads_ktx2,
            _refused[:120] or "read",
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
