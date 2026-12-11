# blendertk user guide

Installing blendertk, calling it from a script, and the tools that have no guide of their own.

## Quick start

In Blender's Python console:

```python
import subprocess, sys, bpy
target = bpy.utils.user_resource("SCRIPTS", path="addons/modules", create=True)
subprocess.check_call([sys.executable, "-m", "pip", "install", "--target", target, "blendertk"])
```

Then restart Blender. That per-user folder is one Blender already reads, so nothing is written into Blender's own install. Blender 4.x and later.

## Calling it

```python
import blendertk as btk

@btk.undoable                        # one undo step, even when a Qt panel calls it
def tidy(objects):
    btk.freeze_transforms(objects)   # stored, so btk.restore_transforms puts them back
```

Every class is at the package root, and so are the `*_utils` classes' methods: `btk.freeze_transforms` is `btk.XformUtils.freeze_transforms`, and the class-qualified form never collides. The names are mayatk's (`mtk.freeze_transforms`). Find any public name with `python -m pythontk ops run api.search "query=<words>"`, or `api_search` over MCP (the [agent setup](https://github.com/m3trik/m3trik/blob/main/docs/design/AGENT_INSTRUCTIONS.md#elsewhere)).

## Smart Bake

`SmartBake` finds what drives each object (constraints, IK, drivers, driven shape keys) and bakes only those, over a range taken from the drivers' own animation. Blender has no animation layers, so a bake swaps in a baked action and mutes its sources. The scene keeps a record of the bake, so it can be taken back even after the file is saved and reopened.

```python
result = btk.SmartBake(optimize_keys=True).execute()   # every mesh, empty and armature; objects=[...] narrows it
btk.SmartBake.restore()                                # the original action back, the sources live again
```

## The Maya bridge

`MayaBridge` sends the selection to a fresh Maya, or writes Maya's own scene format with no Maya window; `MayaSceneImport` brings a Maya scene in the other way. Both find the Maya install on their own (`maya_path` sets it).

```python
bridge = btk.MayaBridge()
bridge.send()                               # the selection, in a fresh interactive Maya
bridge.save_as("C:/out/asset.ma")           # the whole scene as a .ma, through a headless mayapy
btk.MayaSceneImport().import_scene("C:/in/shot.ma", rig_mode="rig")
```

`rig_mode="rig"` rebuilds the scene's constraints and drivers where Blender can build them and bakes the rest; the default, `"auto"`, bakes what drives the scene. The lights arrive as lights, and the scene's units, frame rate and ranges come along.

## Driving Blender from outside

`BlenderConnection` runs code in a Blender from any Python process:

```python
from blendertk import BlenderConnection

conn = BlenderConnection()   # finds Blender: $BLENDER_EXE, PATH, then the usual install folders
result = conn.run_code("import bpy; print(len(bpy.data.objects))")
print(result.stdout)
```

Every run is a fresh `blender --background`, so a session someone has open is never touched.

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
