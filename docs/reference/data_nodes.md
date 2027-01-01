# Scene data nodes (`DataNodes`)

How blendertk's scene records differ from mayatk's: its carriers, what diverges, and its producers. The model, every
record and what an export carries are on mayatk's page (linked below).

`blendertk.node_utils.data_nodes.DataNodes` is the Blender `ptk.SceneStoreBase`:
the same class name and the same `read` / `write` / `remove` / `values`
contract as `mtk.DataNodes`, so every record (`ptk.SceneRecords`) loads and
saves through it unchanged and a producer ports across DCCs without renaming
anything.

## The two carriers

```text
scene["data_internal"]     ID property group, on each Scene     PRIVATE -- never exported
└─ <record key>            string: the record's JSON            one per private record

data_export                Empty, kept out of the viewport      DELIVERABLE -- rides every export
└─ <record key>            string custom property: JSON         one per deliverable record
```

A record is stored as on Maya: one string per key, enveloped or bare, a clear
leaving `""` and `remove` deleting the property. `values` turns an ID property
group or array into a dict or list and skips `_`-prefixed keys. Blender has no
`audio_clip_<track_id>` enums: its sound strips are the audio's authoring
state.

## What diverges from Maya

| Aspect | Maya | Blender |
|---|---|---|
| Private carrier | a `network` node | one scene ID property group, `scene["data_internal"]` -- outside every object-set export by construction, no Outliner row. Blender's glTF writer puts a scene's custom properties in the file whole, so every GLB is finished without it (`ptk.MeshConvert.finish_glb`) |
| Private scope | one scene per file | **per scene**: each scene of a multi-scene `.blend` keeps its own group, and the shot store and the key stash read and write their own scene's, whichever is in the window; another scene there has its own store active: the one that leaves writes what waits, and is kept until its scene is back |
| Deliverable carrier | a locked, hidden `transform` + zero-scale locator | an Empty, whose custom properties Blender's FBX exporter writes as user properties |
| Carrier visibility | stays hidden; Maya exports hidden nodes in a selection | out of the viewport, listed in the Outliner (`DataNodes.conceal`). A write gives its file a data node of its own, so the scene's stays as it is |
| Duplicate carrier | the scene's is the root-level `data_export`; one under a group is its module's, never adopted | names are unique per library; an FBX re-import lands as `data_export.001`, its module's. A module grouped with its own `data_export` holds the name: a tool's next publish numbers it `data_export.001`, in the same undo step, and makes the scene's own at the root. An export states what all of them hold on one `data_export`, the scene's own entries first, and writes none of theirs. A tool writes only the file's own; a library-linked one is never renamed, and is listed by `get_export_nodes` (Maya's `NS:data_export`). An unlinked carrier is relinked on the next write |
| Carrier lifetime | a `keepAlive` input stops Maya deleting the node | a property group has no inputs |
| Legacy layout | -- | an older file keeps private records on a `data_internal` **Empty** and the shot store / key stash as top-level `scene["shot_store"]` / `scene["key_stash"]`. Reads find them without migrating; the first private write **folds** them: each scene's top-level pair into its own group, the Empty's properties into every local scene's group, then the Empty goes, or, where something is parented to it, stays without them, so nothing moves (a legacy value found beside the group wins: an older blendertk wrote it). Until then no written file keeps the Empty, nor a numbered copy an import left (`ptk.FbxMedia.drop_private`, `finish_glb`, `UsdUtils.export`). A library-linked `data_internal` is never read or folded |
| Record migration (`migrate`) | in every commit, and when a scene opens (`kAfterOpen`) | in every commit, and when a file loads (`load_post`: an open, a revert, File ▸ New); the move leaves the file unmodified |
| Writer stamp | the scene file spelled from its own project | the same, except a UNC path keeps its leading `\\`: a forward-slash `//` reads as Blender's file-relative prefix |
| Files written since the last save (`ptk.PendingFiles`: a bake's lightmaps wait in a session folder until the save) | committed at `kBeforeSave` of the open scene; an autosave or a `.ma` export is a copy and commits nothing; dropped at `kAfterOpen` / `kAfterNew` | committed in `save_pre`, after the records are re-spelled (the target does not exist yet, so a stamp naming it would read as a gone file's). `save_pre` cannot tell a Save As from a Save Copy (both hand it the new path while `bpy.data.filepath` is still the old one), so both commit as a fork: nothing over a file the open one reads, a taken name moved to the next free one. After a copy, the open file keeps the records the commit wrote (its maps are home, no longer in the session): a copy can cost the open file a name, never a map. Dropped at `load_post`: an open, a revert, or File ▸ New. A new file a tool wrote straight to its home (`PendingFiles.add_new`, the Shadow Rig's images) stays there, whatever becomes of the file: Blender announces no autosave, copy to another session or export of its own, any of which may name it |
| A node a private record means | its UUID, beside its name | a key `HeldBlocks` finds it by, whatever it is called by then, beside the name it had: the target of a driver on `.data_held`, a speaker datablock no scene uses, there while something is held. It keeps nothing in the file and ships nowhere; a record brought from another file finds nothing by it, and goes by the name (Shots, Blendshape Animator) or is refused (Smart Bake). One from an earlier version of the same file, or a copied scene's, has the same keys, so each holds what it is on as well, the scene or the shape keys: the first two use no key of a record that does not find it, and Smart Bake restores a bake in the scene it was made in, or in one that has its very objects (a linked copy), and in any other says where to. Held in the step that writes the record, for an undo takes back a hold made outside one; what Shots hold, by names that change with no step, as the file is saved. A key no record states any more is let go of as a file is opened, never at a save: that is no step either, and a deleted scene an undo brings back would have lost its own |
| A node renamed after an import | known: the import hook notes the nodes the records name | the tools' imports and appends note them; one a person ran is noted at the scene's next update |
| Before-export hook | the check before Maya's own export states every record in any FBX that holds the data node | **none** -- `bpy.app.handlers` has no FBX-export event, so a plain File ▸ Export ships whatever the carrier holds (`FbxUtils.export`, called on its own, composes the records for its file); producers also publish at authoring time (`FbxUtils.publish_authored`), and `enable_export_producer` records the opt-in for parity |
| Stagers (`FbxUtils.STAGERS`) | a shadow preview stands down for every write (`shadow_preview`); an old marker's folder moves to the private record once (`lightmap_folder_hints`), a referenced file's left as it is | the same; a linked object's marker is left as it is. The Scene Exporter and every hand-off bridge stage them all. The preview and the session's own stagers `prepare` and `finish` around every bracket, and around a publish with no write (a library's records merged) |
| Shadow preview and the scene file | the plane wears the preview's shader in the file; an export reads that off the scene | the preview hides its plane, and a save writes it with its own visibility (`ShadowPreview.install`) |
| Crossing a carrier's non-record properties | value and curve move | the value moves; the curve does not |

## What the export carries

As on Maya (mayatk's *What an export carries*). Blender's FBX exporter ships no
material animation and no visibility, so every keyed effect reaches a reader as
a curve of the `render_effects` record (`ptk.SceneRecords.TRANSPORT`): an
object's visibility, opacity and highlight, and an animated material's emission
weight (an emissive group's copy, keyed by the group's weight). Nothing is
staged in the scene for it.

### Getting the carrier into the FBX

Two exporter options make the carrier readable, both in the Scene Exporter's
shipped `game_asset` preset (what an export with no preset chosen loads):

- `use_custom_props=True` -- Blender's FBX exporter drops custom properties
  unless asked. The shipped `default` preset (Blender's own operator defaults)
  leaves it off.
- `object_types` including `"EMPTY"` -- otherwise the carrier Empty itself is
  filtered out of the export.

**No preset can defeat either**: the write repairs both, with a warning,
whenever the file states records, and the settings report is emitted
after the repair. `FbxUtils.export_selection_fbx` (the Substance and Marmoset
writes) repairs them the same way.

The Scene Exporter's default-on *Export Scene Data Node* task
(`export_data_node`) is the one publish of an export -- `FbxUtils.publish` with
the run's context -- and the file states them in every export mode. A run whose
records cannot be published stops, says why, and writes no file. Turned off, the
records are published all the same and the finished file lets go of every
carrier and of the files only a record names; its note says so, and what the
records state in the format's own terms stays.

**Hand-off bridges**: `BlenderExportMixin.include_data_export` (on for
`WebXrPreview`, off by default; the Unity bridge runs the Scene Exporter)
states every record in the file, as the Scene Exporter does, and **forces** both
options outside the overridable `_fbx_options`, so a subclass overriding that method
cannot ship records of nodes the file lacks. A send that holds the data node states
them too, and the scene gets none for it. A send whose records cannot be published
stops, and says so. A send with animation is written at the first frame, as the
Scene Exporter's file is, so the two state the same shadows; one without is
written at the current frame.

## Producers (Blender side)

`btk.FbxUtils.PRODUCERS` names the same records as mayatk's, with the
same payload schemas -- one Unity reader and one GLB build serve both DCCs:

| Record | Producer | Blender notes |
|---|---|---|
| `animation` | `ShotStore.produce_export_records` | per shot its clip, description and metadata, and the scene's `fps` (a shotless animated scene's record states the rate alone); the write replaces its baked scene-range AnimStack with one windowed stack per shot, named after it (`ShotStore.declared_takes`; `fbx_utils.py`'s module docstring), and a scene with no shots keeps its one scene-range take |
| `audio` | `AudioUtils.export_record` | each playing sound strip cut into cues per clip by `ptk.AudioUtils.clip_cues` (mayatk's rule): per shot take, in seconds from its start, the strip's visible span, its head trim the offset into its file; with no shots the one take holds exactly the range the write bakes (the Scene Exporter's predicted Bake Range) |
| `render_effects` | `RenderEffects.export_record` | -- |
| `shadows` | `ShadowRig.export_record` | image file names, no folder: found beside the image each plane shows, a linked rig's in its own file's project (`FbxUtils.dependency_dirs()`) |
| `articulation` | `ArticulatedRig.export_record` | -- |
| `lightmaps` | `LightmapRecords.export_record` | map file names, no folder; a GLB build is handed `FbxUtils.dependency_dirs()` |
| `lods` | `LodUtils.export_record` | -- |
| `materials` | `MaterialRecords.export_record` | a Principled BSDF read into a literal glTF 2.0 material (metal and roughness packed into one delivery image, never beside the maps; emission strength, unlit, a Mapping node's UV transform) |

The Scene Exporter and the Unity bridge finish the written FBX through
`FbxUtils.finish_deliverable`, as on Maya: each record's files embedded (each
audio event's under its name), the `lightmapInfo` markers and empty channels
dropped.

## Crossing into another file

The records cross by the same rules as on Maya (mayatk's *Crossing into another
scene*: one engine, `ptk.RecordTransfer`, driven by each record's declaration),
through Blender's own routes:

- **A linked library made local** -- the Reference Manager's *Make Local* /
  *Unlink and Import* (`EnvUtils.make_library_local(library, scene_data=...)`).
  A library's private records live on its scenes, which no link reaches, so
  `DataNodes.carriers_in(library)` links them for the read and removes what it
  linked. The panel asks only when a merge would keep something -- **Yes**
  merges, **No** drops, **Cancel** leaves the library linked -- and names are
  respelled to where the move put each object and action (Blender's `.001`
  clash suffix). The library's actions come local with it (its parked clips
  name them), and the library is dropped only once nothing of it is still
  linked.
- **A Maya hand-off** -- `MayaBridge`'s *Include Scene Data*
  (`INCLUDE_SCENE_DATA`) and `MayaSceneImport.import_scene(scene_data=...)`:
  the portable records ride the sidecar's `shots` / `records` sections both
  ways.

`DataNodes.OWNERS` names the Blender owners (`ShotStore`, `KeyStash`,
`EmissiveGroups`); there is no bake-session owner -- a Blender bake parks
nothing beside its record. `SubstanceEngine` keeps nothing beside its record
either: its row gives the store the record it declares, the mesh last sent to
Painter. An emissive group's faces wear its copies, plain
materials a make-local carries with the mesh; its hand-off payload (per copy
its group, base material, strength and emission keys) crosses a bridge.

## Links

- [mayatk's data nodes](https://github.com/m3trik/mayatk/blob/main/docs/reference/data_nodes.md): the model,
  every record, and what an export carries.
