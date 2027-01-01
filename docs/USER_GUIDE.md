# blendertk user guide

Installing blendertk, calling it from a script, and the tools that have no guide of their own.

## Quick start

In Blender's Python console:

```python
import subprocess, sys, bpy
target = bpy.utils.user_resource("SCRIPTS", path="addons/modules", create=True)
subprocess.check_call([sys.executable, "-m", "pip", "install", "--target", target, "blendertk"])
```

Then restart Blender. That per-user folder is one Blender already reads, so nothing is written into Blender's own install. Blender 5.1 or later.

## Calling it

```python
import blendertk as btk

@btk.undoable                        # one undo step, even when a Qt panel calls it
def tidy(objects):
    btk.freeze_transforms(objects)   # stored, so btk.restore_transforms puts them back
```

Every class is at the package root, and so are the `*_utils` classes' methods: `btk.freeze_transforms` is `btk.XformUtils.freeze_transforms`, and the class-qualified form never collides. The names are mayatk's (`mtk.freeze_transforms`). Find any public name with `python -m pythontk ops run api.search "query=<words>"`, or `api_search` over MCP (the [agent setup](https://github.com/m3trik/m3trik/blob/main/docs/design/AGENT_INSTRUCTIONS.md#elsewhere)).

## The Maya bridge

`MayaBridge` sends the selection to a fresh Maya, or writes the scene as a `.ma`; `MayaSceneImport` brings a Maya scene in the other way. Blender writes and reads a `.ma` itself, with no Maya on the computer; the rest finds the Maya install on its own (`maya_path` sets it).

```python
bridge = btk.MayaBridge()
bridge.send()                               # the selection, in a fresh interactive Maya
bridge.save_as("C:/out/asset.ma")           # the whole scene as a .ma, with no Maya installed
btk.MayaSceneImport().import_scene("C:/in/shot.ma", rig_mode="rig")

```

A `.ma` is read whole (its rig, materials, shots and lights) from its own text: nothing else runs and nothing is downloaded. What only Maya can work out is named in the log with the fix: a mesh whose modeling history was never deleted arrives as it was before those steps, and an object HumanIK or a plug-in drives stands still until its keys are baked in Maya.

A scene that already holds work keeps its frame rate, and what comes in keeps its speed: at 24 frames a second, a key from frame 30 of a 30 fps scene lands on frame 24. An empty scene takes Maya's rate and range. A scene that is linked instead of imported plays by its frame numbers, as Blender plays any linked file, so link it into a scene of its own rate.

An FBX, a USD or a glTF is Blender's own to read and needs no bridge: `btk.SceneImport().import_scene("C:/in/prop.fbx")` brings it in under the same frame-rate rule, its baked keys thinned. `MayaSceneImport` takes those files too and hands them to it.

A `.mb` is Maya's own binary, so a headless Maya saves it as one, with mayatk where it is found (`btk.MayaSceneImport().toolkit.fetch()` downloads it once, about 6 MB, into a private folder and installs it in neither app); save it as a `.ma` yourself to open it without either.

From a command line, one file in and one out: `python -m blendertk shot.ma shot.blend` (`MayaSceneImport().convert_file`). `--rig-mode rig` keeps its rigs as rigs, and `--fetch` downloads what a `.mb` needs and this computer lacks. The File Converter panel lists the same conversion, `.ma` to `.blend`. mayatk has the same [the other way](https://github.com/m3trik/mayatk/blob/main/docs/USER_GUIDE.md#the-blender-bridge).

`rig_mode="rig"`, the default, rebuilds the scene's constraints and drivers where Blender can build them, checks them against Maya, and bakes the rest; `"bake"` bakes what drives the scene, and `"raw"` keeps the rig's own objects with their logic gone. A rebuilt rig's controls, and the groups they hang in, arrive as bones of its armature, each control drawn by its curves, so they are posed as a Blender rig's are (a curve the rig follows, such as a spline's path, stays a curve); they go back to Maya as the transforms and curves they were. A baked rig's controls, constraints and IK handles drive nothing once its motion is keys, so they are dropped. An animator's keys arrive as Maya keyed them, tangents, weights, steps and cycles included, and keys set in Blender go back to Maya as they were set; keys are thinned only where the transfer is asked to optimize a bake. The lights arrive as lights, and the scene's units, frame rate and ranges come along. A mesh under a deformer only Maya works out (a wave, a lattice, a simulation) arrives playing as blend shapes where Maya saved the `.ma` for the bridge; one that cannot, such as a deformer after the skin, is named in the log. A group that takes nothing from its parent, under one both turned and scaled unevenly, stands sheared in Maya; Blender's own transform holds no shear, so that group's place comes off while what it carries stays right.

Each conversion stands alone. A scene that came from Maya goes back as the Blender scene it is: a key as a key, a rig rebuilt where the file can state it, and the rest as keyed joints. Nothing is kept of the Maya scene it came from, so what only Maya holds (construction history, a deformer Blender has no like of) is not in the file that returns.

## Driving Blender from outside

`ptk.PythonConsole.run_in` runs code in a Blender from any Python process:

```python
import pythontk as ptk
from blendertk import BlenderSceneFiles

blender = BlenderSceneFiles.operation_host()   # finds Blender: $BLENDER_EXE, PATH, then the usual install folders
done = ptk.PythonConsole.run_in(blender, "import bpy; len(bpy.data.objects)", ["C:/in/shot.blend"], host="blender")
print(done.result["value"] if done.ok else done.error)   # the last expression's value, or the traceback
```

Every run is a fresh `blender --background`, so a session someone has open is never touched. Code that changes the file saves it itself.

## Qt in Blender

Blender has no Qt application of its own. blendertk installs a Qt binding on first use, starts the application and delivers its events from Blender's own loop, so a Qt widget runs beside the viewport. On Windows, `QtDock` hosts one as the body of a real docked Blender area.

```python
btk.QtBootstrap.ensure_qt()         # PySide6 and qtpy, installed on first use
from qtpy import QtWidgets

app = btk.QtRuntime.ensure_qapp()
btk.QtRuntime.start_pump(app)       # Qt's events, delivered from Blender's loop

panel = QtWidgets.QLabel("Hello from Qt")
dock = btk.QtDock()
if dock.supported():                # Windows, with a Blender window open
    dock.dock(panel)
else:
    panel.show()
```

`btk.UiState.install()`, called from a startup script, keeps the editors and overlays you hid hidden across files, as Maya keeps its own.

## More building blocks

- `Preview`: uitk's `PreviewController` bound to a Blender session. A tool shows its result live, rolls it back on cancel and keeps it on commit as one undo step.
- `SceneAnalyzer`: tentacle's Get Scene Info report from a Blender scene, the same sections as mayatk's: triangles, draw calls, each material's texture cost, and what to fix first.
- `HierarchySync`: compares a working scene with a reference `.blend` (or `.fbx`) and repairs it: creates stubs, quarantines extras, fixes fuzzy renames and reparents.
- `AutoInstancer`: meshes that match become instances of one mesh datablock, each keeping its name, parent and collections.
- `TubeRig`, `WheelRig`, `ShadowRig`: rigs from a mesh's centerline, wheels that roll with their travel, and projected contact shadows.
- `CameraVisibility`, `OutlinerTint`, `SelectionOrder`: per-camera visibility, Outliner text colors and the order objects were picked in, none of which Blender has.

## Links

- **[Front page](README.md)**: what blendertk is, its packages, and each tool's guide.
- **[Structure map](design/structure.md)**: each part of this package beside its mayatk twin, and what is absent on either side.
- **[Test suite](../tests/README.md)**: how the tests run, in a Blender of their own.
