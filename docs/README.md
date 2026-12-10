[![License: GPL v3+](https://img.shields.io/badge/License-GPL%20v3%2B-blue.svg)](https://github.com/m3trik/blendertk/blob/main/COPYING)
[![PyPI](https://img.shields.io/pypi/v/blendertk.svg)](https://pypi.org/project/blendertk/)
[![Python](https://img.shields.io/badge/Python-3.10+-blue.svg)](https://www.python.org/downloads/)
[![Blender](https://img.shields.io/badge/Blender-4.x+-orange.svg)](https://www.blender.org/)
[![Tests](https://img.shields.io/badge/Tests-8847%20passed-brightgreen.svg)](../tests/)
![Platform](https://img.shields.io/badge/Platform-Windows%2C%20Linux-lightgrey.svg)

# blendertk

**A Python toolkit for building production tools in Blender.**

It covers a production scene from the first polygon to the delivered file: modeling tools from radial arrays and bevels to deformation and traced images, most with a live preview; UVs auto-unwrapped, packed and combined into atlases that restore exactly, and textures transferred between UV layouts without a bake; PBR materials built from map sets for each engine; lightmaps, light rigs and HDR worlds; procedural rigs; audio clips, cameras, color IDs and exploded views; transforms frozen and later restored; diagnostics and QA, from a game-readiness audit to mesh and scene repairs; workspaces shared with Maya; and export, with round trips to Maya, Unity, Marmoset, Substance, RizomUV and the browser.

Its [shot animation workflow](https://github.com/m3trik/tentacle/blob/main/docs/tools/shot_sequencer.md) runs from plan to engine. Shots come from a procedure's [build sheet](https://github.com/m3trik/tentacle/blob/main/docs/tools/shot_manifest.md) or from the animation itself, and one timeline edits them as shots, rippling each object's keys with its shot and holding the gaps, the scene's audio alongside. Keys are scaled, staggered, stashed for later and smart-baked, and each shot exports as a take Unity imports as a named clip.

Its [lightmaps](https://github.com/m3trik/tentacle/blob/main/docs/tools/lightmap_baker.md) bake Cycles bounce onto a second UV set with the material untouched, leave moving parts out, re-bake only what an edit changed, and bind themselves in Unity and the WebXR preview. Its [rigs](https://github.com/m3trik/tentacle/blob/main/docs/tools/articulated_rig.md) read a prop's hinges, swivels and slides from how its parts touch, each control keyed in its joint's own angle. Its [exporter](https://github.com/m3trik/tentacle/blob/main/docs/tools/scene_exporter.md) stops a bad delivery before a file is written and carries the scene's records in the FBX and the GLB, and its Maya round trip writes a native `.ma` with no Maya window, the rig, lights and scene settings included.

Under all of it, Qt runs inside Blender: panels docked as Blender areas on Windows, Blender's own menus as live Qt menus, a marking menu on a key. Each linked guide covers both hosts. Every [tentacle](https://github.com/m3trik/tentacle) tool is built from these parts, so a script can do whatever a panel does, and a tool of your own starts from the same place.

It mirrors [mayatk](https://github.com/m3trik/mayatk)'s API by name and behavior, and a [gate](https://github.com/m3trik/tentacle/blob/main/docs/PARITY_SURFACE.md) checks that every call the shared panels make resolves in both. Built on `bpy` and `bmesh`; Blender 4.x and later.

## What's in it

<!-- map:blendertk -->
<!-- Each package's docstring, written here by m3trik/scripts/sync_doc_blocks.py: edit it there, never here. -->
| Package | What it holds |
|:---|:---|
| `anim_utils` | Keys and curves, the shots system ([Shot Sequencer](https://github.com/m3trik/tentacle/blob/main/docs/tools/shot_sequencer.md), [Shot Manifest](https://github.com/m3trik/tentacle/blob/main/docs/tools/shot_manifest.md)), Smart Bake, blendshape animation, playblast |
| `audio_utils` | Sound strips in the Video Sequence Editor |
| `cam_utils` | Cameras, visibility per camera |
| `core_utils` | Undo steps, units, edit mode, `AutoInstancer`, live preview, script jobs over Blender's handlers, diagnostics |
| `display_utils` | Color ID, exploded view, Outliner colors |
| `edit_utils` | `EditUtils`, naming, snap, bevel, bridge, mirror, cut on axis, duplicate (linear, radial, grid), curtain rig, target weld |
| `env_utils` | [Scene Exporter](https://github.com/m3trik/tentacle/blob/main/docs/tools/scene_exporter.md), FBX and USD, `BlenderConnection`, scene files, workspaces shared with Maya, references, hierarchy sync, the Maya and Unity bridges, the [live WebXR preview](https://github.com/m3trik/pythontk/blob/main/docs/reference/webxr_preview.md), a docked script console |
| `light_utils` | [Lightmap Baker](https://github.com/m3trik/tentacle/blob/main/docs/tools/lightmap_baker.md) and its web export, [light rigs](https://github.com/m3trik/tentacle/blob/main/docs/tools/light_rig.md), HDR manager, lights from geometry |
| `mat_utils` | `GameShader`, texture path editor, shader templates, render opacity, image to plane, [emissive groups](https://github.com/m3trik/tentacle/blob/main/docs/tools/emissive_groups.md), the Marmoset and Substance bridges |
| `node_utils` | Nodes, the Channels engine, [scene data nodes](https://github.com/m3trik/blendertk/blob/main/docs/reference/data_nodes.md) |
| `nurbs_utils` | Curves, `ImageTracer`, curve to tube |
| `render_utils` | Render engines, render settings and presets, render cameras |
| `rig_utils` | Constraints, drivers, armatures; tube, wheel, telescope and [shadow rigs](https://github.com/m3trik/tentacle/blob/main/docs/tools/shadow_rig.md), the [Articulated Rig](https://github.com/m3trik/tentacle/blob/main/docs/tools/articulated_rig.md) |
| `ui_utils` | `BlenderUiHandler`, the marking-menu host, Qt in Blender, the dock, native menus as Qt menus, UI state, style setter |
| `uv_utils` | UV tools, [Texture Combine](https://github.com/m3trik/tentacle/blob/main/docs/tools/texture_combine.md) (atlas combine, UV and texture transfer), the RizomUV bridge |
| `xform_utils` | Transforms and matrices |
<!-- /map -->

## Install

<!-- embed:docs/USER_GUIDE.md#quick-start -->
<!-- Embedded from docs/USER_GUIDE.md#quick-start by m3trik/scripts/sync_doc_blocks.py: edit it there, never here. -->
In Blender's Python console:

```python
import subprocess, sys, bpy
target = bpy.utils.user_resource("SCRIPTS", path="addons/modules", create=True)
subprocess.check_call([sys.executable, "-m", "pip", "install", "--target", target, "blendertk"])
```

Then restart Blender. That per-user folder is one Blender already reads, so nothing is written into Blender's own install. Blender 4.x and later.
<!-- /embed -->

## For scripts and agents

Every class is at the package root (`btk.SmartBake`), as are the `*_utils` classes' methods. Over MCP, an agent gets the same API: `api_search` finds a public function by its words, `api_describe` reads it, `blender_python_exec` runs code in a Blender the tooling launched (never one someone has open), and `blender_scene_view` shows the result.

```bash
pip install "pythontk[mcp]" blendertk
claude mcp add ops -- python -m pythontk ops mcp
claude mcp add ops-apply -- python -m pythontk ops mcp --apply
```

Other clients and the command line: the [agent setup](https://github.com/m3trik/m3trik/blob/main/docs/design/AGENT_INSTRUCTIONS.md#elsewhere).

## Links

- **[User guide](https://github.com/m3trik/blendertk/blob/main/docs/USER_GUIDE.md)**: the quick start, and scripting the tools without a guide of their own (the Maya bridge, Smart Bake, driving Blender from outside, Qt in Blender).
- **[Every feature](https://github.com/m3trik/mayatk/blob/main/docs/reference/features.md)**: the whole list for both hosts, by package, with where each feature runs.
- **[Structure map](https://github.com/m3trik/blendertk/blob/main/docs/design/structure.md)**: each part of this package beside its mayatk twin, and what is absent on either side.
- **[Contributing](https://github.com/m3trik/blendertk/blob/main/AGENTS.md)**, the **[changelog](https://github.com/m3trik/blendertk/blob/main/CHANGELOG.md)** and the **[issues](https://github.com/m3trik/blendertk/issues)**.

<!-- diagram:ecosystem/blendertk -->
<!-- Generated by m3trik/scripts/generate_readme_diagrams.py from the workspace's declarations: change those and re-run it, never this block. -->
<p align="center">
<a href="https://github.com/m3trik/m3trik#readme"><picture><source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/m3trik/m3trik/main/docs/diagrams/ecosystem-blendertk-dark.svg"><source media="(prefers-color-scheme: light)" srcset="https://raw.githubusercontent.com/m3trik/m3trik/main/docs/diagrams/ecosystem-blendertk-light.svg"><img alt="blendertk (highlighted) in the ecosystem: uitk requires pythontk; unitytk requires pythontk; mayatk requires uitk; blendertk requires uitk; tentacle requires uitk; extapps requires uitk; tentacle installs mayatk as its [maya] extra; tentacle installs blendertk as its [blender] extra; tentacle opens extapps by name (its [apps] extra) and never imports it; mayatk and blendertk share a mirrored API. tentacle and extapps are products, which nothing imports." src="https://raw.githubusercontent.com/m3trik/m3trik/main/docs/diagrams/ecosystem-blendertk-light.svg" width="781"></picture></a>
</p>
<!-- /diagram:ecosystem/blendertk -->

## License

GPL-3.0 or later: see [COPYING](https://github.com/m3trik/blendertk/blob/main/COPYING). An [added permission](https://github.com/m3trik/blendertk/blob/main/COPYING.EXCEPTION) lets it be combined with mayatk, tentacle and Autodesk Maya.
