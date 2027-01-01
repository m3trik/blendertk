"""blendertk operations test: the ``blender`` host (BlenderSceneFiles) and its declarations.

Runs inside the harness Blender; the round trip launches a FRESH ``blender --background``
per call (never this session), the batch runner's contract (an MCP session keeps one
instance instead: pythontk's ``test_session_operation_host.py``). Mirror of mayatk's
``test_maya_scene_files.py``.

Run: blender --background --factory-startup --python blendertk/tests/test_blender_scene_files.py
"""
import importlib.util
import os
import sys
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
MONO = os.path.dirname(REPO)
for p in (REPO, os.path.join(MONO, "pythontk"), os.path.join(MONO, "uitk")):
    if p not in sys.path:
        sys.path.insert(0, p)

lines = []


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail else ''}")


try:
    import bpy
    import pythontk as ptk
    import blendertk.operations as declarations
    from blendertk.env_utils.blender_scene_files import BlenderSceneFiles, BlenderWindowSceneFiles

    problems = ptk.OperationProvider.problems(declarations.__name__)
    check("the committed catalog is current and within the rules", not problems, problems)

    store = ptk.TempArtifacts.scoped("btk_ops_test")
    scene = os.path.join(store.dir_path(), "ops_scene.blend")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.data.materials.new("M_old").use_fake_user = True
    bpy.ops.wm.save_as_mainfile(filepath=scene)
    catalog = ptk.OperationCatalog.discover(
        [declarations.__name__], hosts={"blender": BlenderSceneFiles.operation_host()}
    )
    args = {"code": 'import bpy\nbpy.data.materials["M_old"].name = "M_new"'}

    plan = catalog.run("blender.python.exec", args, scenes=[scene])
    check(
        "code has no plan: apply runs it",
        plan.status == "failed" and "no dry run" in (plan.error or ""),
        plan.error,
    )
    bpy.ops.wm.open_mainfile(filepath=scene)
    check("a refused plan leaves the file", "M_old" in bpy.data.materials)

    left = catalog.run("blender.python.exec", args, apply=True, scenes=[scene])
    check("apply runs the code", left.ok, left.error)
    bpy.ops.wm.open_mainfile(filepath=scene)
    check("code that saved nothing leaves the file as it was", "M_old" in bpy.data.materials)
    saved = {"code": args["code"] + "\nbpy.ops.wm.save_mainfile()"}
    done = catalog.run("blender.python.exec", saved, apply=True, scenes=[scene])
    check("code that saves keeps its change", done.ok, done.error)
    bpy.ops.wm.open_mainfile(filepath=scene)
    check(
        "the saved file holds the new name",
        "M_new" in bpy.data.materials and "M_old" not in bpy.data.materials,
    )

    # The same operation, as a program calls it: a value back, an error as text.
    found = BlenderSceneFiles.find_blender()
    check("a Blender is found on this computer", bool(found) and os.path.isfile(found), found)
    here = BlenderSceneFiles.operation_host(bpy.app.binary_path, timeout=300)
    done = ptk.PythonConsole.run_in(
        here, "import bpy\nsorted(m.name for m in bpy.data.materials)", [scene], host="blender"
    )
    check("code reads the file it is given", done.ok and done.result["value"] == ["M_new"], done.error or done.result)
    done = ptk.PythonConsole.run_in(here, "raise ValueError('no such part')", host="blender")
    check(
        "an error comes back as its traceback, not raised",
        not done.ok and "ValueError: no such part" in (done.error or ""),
        done.error,
    )

    # The whole Blender, window and all, hidden: a viewport drawn and read, nothing of the person's written.
    shown = BlenderWindowSceneFiles.operation_host(show=True)
    check("a windowed Blender is hidden unless someone asks to see it",
          BlenderWindowSceneFiles.operation_host().hidden and not shown.hidden)
    shot, config = os.path.join(store.dir_path(), "window.png"), bpy.utils.user_resource("CONFIG")
    code = (
        "import bpy, os\n"
        "window = bpy.context.window_manager.windows[0]\n"
        "with bpy.context.temp_override(window=window):\n"
        "    bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=1)\n"
        f"    bpy.ops.screen.screenshot(filepath={shot!r})\n"
        "print('drawn')\n"
        "[bpy.app.background, 'VIEW_3D' in [a.type for a in window.screen.areas], sorted(m.name for m in bpy.data.materials),"
        " bpy.utils.user_resource('CONFIG'), bpy.app.tempdir]"
    )
    heard = []
    window = BlenderWindowSceneFiles.operation_host(bpy.app.binary_path, timeout=300, on_output=heard.append)
    if ptk.AppLauncher.can_hide():
        done = ptk.PythonConsole.run_in(window, code, [scene], host="blender")
        check("code works in a window that draws", done.ok and os.path.getsize(shot) > 0, done.error)
        background, view, materials, folder, temp = (done.result or {}).get("value") or [None] * 5
        check("it is a whole Blender with a viewport, on the file it is given",
              (background, view, materials) == (False, True, ["M_new"]), done.result)
        check("its configuration is not the person's", folder and os.path.normcase(folder) != os.path.normcase(config), folder)
        check("what it prints is heard as it comes", "drawn\n" in heard, heard)
        check("it leaves no temp folder behind", temp and not os.path.exists(temp), temp)
        done = ptk.PythonConsole.run_in(window, "raise ValueError('no such part')", host="blender")
        check("a windowed run's error comes back too", "ValueError: no such part" in (done.error or ""), done.error)
    else:
        lines.append("SKIP a windowed Blender: this platform hides no window")

    code = (
        "from qtpy import QtWidgets\nfrom uitk.testing import PanelStage\n"
        "with PanelStage.open(lambda: QtWidgets.QPushButton('Go')) as stage:\n"
        "    stage.click('Go')\n    path = stage.picture()\npath"
    )
    if importlib.util.find_spec("qtpy"):  # Blender ships no Qt: its menu installs one
        done = catalog.run("blender.python.exec", {"code": code}, apply=True)
        check(
            "a panel opens in it unseen and hands back its picture",
            done.ok and os.path.isfile(done.result["value"]),
            (done.error or "")[-400:].replace("\n", " / "),
        )
    else:
        lines.append("SKIP a panel opens in it unseen: this Blender has no qtpy")

    # What a kept instance holds: background Blender's is_dirty is never set by
    # a data-API edit and never cleared by a save once set, so the class keeps it.
    files = BlenderSceneFiles()
    files.open([scene])
    check("a file just opened holds nothing", not files.unsaved() and not files.modified())
    files.changed()
    check("a live change is held", files.unsaved() and files.modified() == [bpy.data.filepath])
    copy = os.path.join(store.dir_path(), "ops_copy.blend")
    bpy.ops.wm.save_as_mainfile(filepath=copy, copy=True)  # a backup elsewhere
    check("a copy saved elsewhere keeps it", files.unsaved())
    bpy.ops.wm.save_as_mainfile(filepath=scene)  # as code saves it
    check("a save the code makes clears it", not files.unsaved(), bpy.data.is_dirty)
    BlenderSceneFiles()
    check(
        "its handlers are added once",
        list(bpy.app.handlers.save_post).count(BlenderSceneFiles._saved) == 1,
    )
    files.changed()
    bpy.ops.wm.open_mainfile(filepath=scene)
    check("opening a file clears it", not files.unsaved())

    import blendertk as btk

    check("a scene is read by name", btk.EnvUtils.scene_settings(scene="Scene").get("fps", 0) > 0)
    try:
        btk.EnvUtils.scene_settings(scene="Nope")
        check("an unknown scene name is refused", False, "no error")
    except ValueError as exc:
        check("an unknown scene name is refused", "No scene named 'Nope'" in str(exc), exc)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    store.cleanup()
except Exception:
    check("unexpected exception", False, traceback.format_exc())

failed = [line for line in lines if line.startswith("FAIL")]
print("\n".join(lines))
print(f"===RESULT: {'FAIL' if failed else 'PASS'}===")
