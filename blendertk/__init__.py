# !/usr/bin/python
# coding=utf-8
from pythontk.core_utils.module_resolver import bootstrap_package


__package__ = "blendertk"
__version__ = "0.34.0"

"""blendertk — the Blender host library: each tool's API half (its operations and record
rows), as mayatk is Maya's. tentacle holds the panels and their Slots, shared by both
hosts, and reaches this package as ``self.tk``.

The public surface **mirrors mayatk's names** (``btk.X`` ↔ ``mtk.X``) so the shared
tentacle Slots stay branch-free. Lazy attribute resolution via pythontk's
``bootstrap_package`` keeps this module lean; helpers are implemented as the shared
Slots demand them (do not pre-create empty ``*_utils`` groups — YAGNI).

Mirror at the *name + behavior* level, not signatures (mayatk speaks string-node idioms,
bpy speaks object refs). Where a domain's data model diverges (rigging, NURBS, shader
graphs) the name mirror is relaxed in favor of Blender-idiomatic names. Prefer a native
``bpy.ops`` / ``bmesh.ops`` over reimplementing a mayatk algorithm. Parity SSoT:
``tentacle/docs/PARITY_AUDIT.md`` (measured) + ``tentacle/docs/design/parity.md`` (how a tool is ported).
"""

# Include spec — mirrors mayatk's namespace layout. Main ``_*_utils`` modules use "*"
# (wildcard AST scan): the resolver publishes each engine class, its public methods, and the
# module-level helpers flat, so a symbol resolves as both ``btk.<method>`` and
# ``btk.<Namespace>.<method>`` with no per-name upkeep. Hide internals with a leading
# underscore — the default predicate ignores ``_``-prefixed names — never by omission.
DEFAULT_INCLUDE = {
    "core_utils._core_utils": "*",
    # An action's fcurves: the base of AnimUtils, so a wildcard keeps its flat names (btk.get_fcurves).
    "core_utils.fcurves": "*",
    "core_utils.preview": ["Preview"],
    # Auto-instancer — mirror of mayatk's ``core_utils.auto_instancer``
    # (``btk.AutoInstancer`` ↔ ``mtk.AutoInstancer``; one-shot via ``.run_once``);
    # matching math and assembly clustering are shared via pythontk (PointCloud/AssemblySorter).
    "core_utils.auto_instancer._auto_instancer": "AutoInstancer",
    # Event-subscription manager — mirror of mayatk's ``core_utils.script_job_manager`` over
    # ``bpy.app.handlers`` (``btk.ScriptJobManager`` ↔ ``mtk.ScriptJobManager``).
    "core_utils.script_job_manager": ["ScriptJobManager"],
    # Lengths and angles by the kind of value -- mirror of mayatk's ``core_utils.units``
    # (``btk.Units`` ↔ ``mtk.Units``): Blender units and radians to what a record ships.
    "core_utils.units": "Units",
    # Rays through the scene's meshes (a ptk.ProbeRays), for what any tool asks by sight.
    "core_utils.mesh_rays": "MeshRays",
    # Diagnostics subpackage — mirror of mayatk's ``core_utils.diagnostics``. Class-only (a submodule,
    # not a ``_*_utils`` root — kept out of the flat namespace). The ``->Diagnostics`` alias
    # multi-inherits the per-module diag classes into one ``btk.Diagnostics`` namespace; the
    # problem-detection methods are reached as ``btk.Diagnostics.find_problem_geometry`` /
    # ``.fix_non_orthogonal_axes`` (or via ``btk.MeshDiagnostics`` / ``btk.TransformDiagnostics``).
    "core_utils.diagnostics->Diagnostics": "*",
    "core_utils.diagnostics.mesh_diag": "MeshDiagnostics",
    "core_utils.diagnostics.scene_diag": "SceneDiagnostics",
    "core_utils.diagnostics.transform_diag": "TransformDiagnostics",
    # Get Scene Info's engine + its section vocabulary (mirror of mtk.SceneAnalyzer /
    # mtk.SceneInfoSection; mayatk keeps the latter in ``audit_records``).
    "core_utils.diagnostics.scene_audit": [
        "SceneAnalyzer",
        "SceneInfoSection",
    ],
    "xform_utils._xform_utils": "*",
    # Matrix helpers — mirror of mayatk's ``xform_utils.matrices.Matrices`` (the portable
    # compose/decompose/space-conversion + object-matrix IO subset over ``mathutils.Matrix``;
    # the Maya rigging node-graph builders have no Blender analog — see the module docstring).
    "xform_utils.matrices": [
        "Matrices",
    ],
    "node_utils._node_utils": "*",
    # The Channels table's API (its panel is tentacle's shared Channels tool).
    "node_utils.attributes.channels._channels": ["Channels"],
    # DataNodes lives in its own module (mirror of mayatk's ``node_utils.data_nodes``).
    "node_utils.data_nodes": "*",
    "node_utils.held_blocks": ["HeldBlocks"],
    "node_utils.properties": ["Properties"],
    "cam_utils._cam_utils": "*",
    # Per-camera visibility sets — rolled engine for Maya's camera-sets isolate commands
    # (SetExclusiveToCamera family); class-only, use btk.CameraVisibility.<fn>.
    "cam_utils.camera_visibility": [
        "CameraVisibility",
    ],
    "uv_utils._uv_utils": "*",
    # A tool tried over awkward scenes (development only): btk.Trial(tool).run().
    "testing.trial": ["Trial"],
    "testing.trial_host": ["BlenderTrialHost"],
    # UV-to-UV texture transfer adapter -- mirror of mayatk.uv_utils.texture_transfer
    "uv_utils.texture_transfer": ["TextureTransfer"],
    # Texture Combine engine -- mirror of mayatk's (its panel is tentacle's shared tool).
    "uv_utils.texture_combine.texture_combine": ["TextureCombine"],
    # RizomUV bridge engine — mirror of mayatk's ``uv_utils.rizom_bridge._rizom_bridge.RizomUVBridge``
    # (its panel is tentacle's shared RizomUV Bridge tool).
    "uv_utils.rizom_bridge._rizom_bridge": [
        "RizomUVBridge",
    ],
    "display_utils._display_utils": "*",
    # Color ID — mirror of mayatk's ``display_utils.color_id.ColorId`` (its panel is tentacle's).
    "display_utils.color_id": [
        "ColorId",
    ],
    # Exploded View -- mirror of mayatk's ``ExplodedView`` (``btk.ExplodedView``), over the
    # explode/unexplode engine module-level in ``_display_utils`` above.
    "display_utils.exploded_view": ["ExplodedView"],
    "env_utils._env_utils": "*",
    # Reference Manager's engine over linked libraries (its panel is tentacle's shared tool).
    "env_utils.reference_manager": ["ReferenceManager"],
    # The workspaces under a root as a tree (the Workspaces tool's map) — mirror of mayatk's.
    "env_utils.workspace_map": "WorkspaceMap",
    # FBX import/export — mirror of mayatk's ``env_utils.fbx_utils.FbxUtils`` (``btk.FbxUtils`` ↔
    # ``mtk.FbxUtils``). Scope-limited to the class on purpose: ``FbxUtils.export`` is a generic name
    # that would collide flat with ``UsdUtils.export`` under "*" — the source-side fix for the
    # collision (matching mayatk). Consumers use ``btk.FbxUtils.export_selection_fbx`` / ``.import_fbx``.
    "env_utils.fbx_utils": "FbxUtils",
    # USD import/export over Blender's native USD runtime — mirror of mayatk's
    # ``env_utils.usd.UsdUtils`` (``btk.UsdUtils`` ↔ ``mtk.UsdUtils``). Class-only (like
    # ``fbx_utils``, and matching mayatk): a generic ``export`` would collide flat with
    # ``FbxUtils.export`` under "*". Consumers use ``btk.UsdUtils.export_selection_usd`` /
    # ``.import_usd``. The zero-dep sniffing/packaging floor is shared in ``pythontk.file_utils.usd``.
    "env_utils.usd": "UsdUtils",
    "env_utils.scene_import": "SceneImport",
    # The ``blender`` operation host — mirror of mayatk's ``env_utils.maya_scene_files``.
    "env_utils.blender_scene_files": ["BlenderSceneFiles", "BlenderWindowSceneFiles"],
    # Script Output console — mirror of mayatk's ``env_utils.script_output``. Docks a native
    # Info Log area into the main window (the anchor) and shadows it with a frameless
    # ``uitk.ScriptOutput`` skin (Route 2+); capture (stdout/stderr/logging) runs from startup
    # and the shown/hidden state persists across sessions. Module-level ``show``/``toggle``/
    # ``hide`` drive it from the editors slot; ``begin_capture``/``restore`` from the host.
    "env_utils.script_output": [
        "ScriptConsole",
    ],
    # Maya bridge engine — one-way send of the selection to a fresh Maya (its panel is
    # tentacle's DCC Bridge, the Maya Bridge in Blender). Counterpart of mayatk's
    # ``BlenderBridge``.
    # The converter's writer: ``MaStating.save`` makes a Maya scene of this one, with no Maya.
    "env_utils.ma_file.ma_stating": "MaStating",
    "env_utils.maya_bridge._maya_bridge": [
        "MayaBridge",
        "ForeignSceneBridge",
    ],
    # Pull direction — import a Maya scene (.ma/.mb) via a headless-Maya FBX
    # round-trip. btk-only by design (Maya opens its own scenes natively);
    # ledgered in tentacle/docs/parity_map.py.
    "env_utils.maya_bridge._scene_import": "MayaSceneImport",
    # Live browser / WebXR preview — a hand-off bridge whose target is a loopback
    # PreviewServer rather than an app. Mirror of mayatk's ``WebXrPreview``.
    "env_utils.webxr_preview": [
        "WebXrPreview",
    ],
    # The Unity hand-off's Blender half — mirror of mayatk's
    # ``env_utils.unity_bridge._unity_bridge`` (its panel is extapps' Unity Scripts
    # app, opened by tentacle with this engine injected).
    "env_utils.unity_bridge._unity_bridge": [
        "UnityBridge",
    ],
    # What every bridge panel asks of the host: scope, closure, package install.
    "env_utils.handoff_export": ["BridgeHost"],
    # Scene Exporter — batch FBX/GLB export task pipeline, mirror of mayatk's
    # ``env_utils.scene_exporter`` (its panel is tentacle's shared Scene Exporter tool).
    "env_utils.scene_exporter._scene_exporter": [
        "SceneExporter",
    ],
    "env_utils.scene_exporter.task_manager": [
        "TaskManager",
    ],
    # Hierarchy Sync — diff/repair a scene hierarchy against a reference .blend linked as a
    # library (mirror of mayatk's ``env_utils.hierarchy_sync._hierarchy_sync``; its panel is
    # tentacle's shared tool, over ``HierarchySyncSession``).
    "env_utils.hierarchy_sync._hierarchy_sync": [
        "HierarchySync",
        # Pull: ``HierarchySyncSession.pull`` drives this class; the mayatk twin
        # registers ``mtk.ObjectSwapper`` too (the name-level mirror).
        "ObjectSwapper",
    ],
    "env_utils.hierarchy_sync.hierarchy_sync_session": ["HierarchySyncSession"],
    "env_utils.hierarchy_sync.scene_data_sidecar": "SceneDataSidecar",
    # The open scene's census in pythontk's shape, held against itself after a trip.
    "env_utils.scene_census": "SceneCensus",
    "light_utils._light_utils": "*",
    "render_utils._render_utils": "RenderUtils",
    # Lightmap Baker — the engine (its panel is tentacle's shared Lightmap Baker tool) and
    # the bake's Exclude / Isolate sets the panel's rows read.
    "mat_utils.bake_sets": ["BakeSourceSet", "LightmapExcludeSet", "LightmapIsolateSet"],
    "light_utils.lightmap_baker.lightmap_baker": [
        "LightmapBaker",
    ],
    "light_utils.lightmap_baker.lightmap_records": [
        "LightmapRecords",
    ],
    # The WebXR delivery half of the same tool: everything between a Cycles
    # lightmap EXR and a browser-ready GLB, over ``FbxUtils``'s export bracket.
    # Cross-package public surface: mayatk's ``bake_lightmaps`` bridge template
    # is its consumer.
    "env_utils.web_export": [
        "LightmapWebExport",
    ],
    "ui_utils._ui_utils": "*",
    # Object-type icons (``Object.type`` → uitk named icon), mirror of ``mtk.NodeIcons``.
    "ui_utils.node_icons": "NodeIcons",
    # Switchboard launchable-entry handler + the native-menu driver — mirrors mayatk's
    # ``ui_utils.maya_ui_handler`` / ``ui_utils.maya_native_menus`` (``btk.BlenderUiHandler``
    # ↔ ``mtk.MayaUiHandler``), so the tentacle host composes both DCCs the same way
    # instead of deep-importing one and namespacing the other.
    "ui_utils.blender_ui_handler": [
        "BlenderUiHandler",
    ],
    # The Calculator's host half (scene FPS, current frame) -- mirror of mayatk's.
    "ui_utils.calculator": ["CalculatorController"],
    # Host cancellation strategy for uitk's slot dispatcher — parity twin of
    # ``mtk.MayaCancelProvider``. Qt-side (imports uitk), so it resolves lazily
    # and stays out of the headless engine surface.
    "ui_utils.cancel_provider": [
        "BlenderCancelProvider",
    ],
    "ui_utils.blender_native_menus": [
        "BlenderNativeMenus",
    ],
    # Native-window helpers (win32) for hosting Qt widgets around a Blender window: the
    # child-embed primitives behind ``QtDock`` and the owned-top-level ``set_owner`` mode.
    # No bpy dependency (callers pass the region object). Exposed as a class to keep the
    # flat ``btk.*`` namespace clean.
    "ui_utils.blender_window": [
        "BlenderWindow",
    ],
    # Qt inside Blender (moved from tentacle's tcl_blender): provision a binding before the
    # first qtpy import, stand up the QApplication + hidden parent widget, pump Qt's posted
    # events from bpy.app.timers. Qt-free at import; the methods import qtpy / bpy.
    "ui_utils.qt_runtime": [
        "HostedApp",
        "QtBootstrap",
        "QtRuntime",
        "QtPlatformUnavailable",
    ],
    # Hosting a uitk marking menu in Blender: the uitk.MarkingMenuHost adapter tentacle's
    # launcher builds its menu with (mirror of mtk.MayaMarkingMenuHost), the activation
    # keymap bridge (GHOST eats the viewport keystrokes a Qt shortcut would need) and its
    # live-state report.
    "ui_utils.marking_menu_host._marking_menu_host": ["BlenderMarkingMenuHost"],
    "ui_utils.marking_menu_host.keymap_bridge": ["KeymapBridge", "ActivationDiagnostics"],
    # Opt-in mouse/slot tracer for "buttons need several clicks" support captures.
    "ui_utils.marking_menu_host.click_debugger": ["ClickDebugger"],
    # The native dock container: hosts ANY Qt widget as the body of a true docked Blender
    # area (a WS_CHILD of the GHOST window glued to the area's content region — no overlay,
    # no polling). Backs ``env_utils.script_output``; reusable for any docked Qt panel.
    "ui_utils.qt_dock": [
        "QtDock",
    ],
    # Session-persistent UI visibility state (hidden editors, viewport overlays, region flags)
    # — Blender keeps these in the .blend, not in prefs, so a startup-script ``UiState.install()``
    # is what makes them stick the way Maya's prefs do. Blender-only; no mayatk twin needed.
    "ui_utils.ui_state": [
        "UiState",
    ],
    # App-style setter — match Blender's UI chrome to another DCC's look via Blender's NATIVE
    # interface_theme preset system (ships a canonical Maya.xml theme preset in
    # style_setter/styles/ that shows up in Preferences > Themes > preset dropdown). Exposed as
    # just the class (like Bevel/Bridge/Selection) — its helpers have generic names (install,
    # is_installed, …) that don't belong in the flat btk.* namespace; use btk.StyleSetter.<fn>.
    "ui_utils.style_setter._style_setter": [
        "StyleSetter",
    ],
    "mat_utils._mat_utils": "*",
    # Texture Path Editor's engine (its panel is tentacle's shared tool).
    "mat_utils.texture_path_editor": ["TexturePathEditor"],
    # Structural mirror of ``mtk.ArnoldBridge`` — a documented no-op on Blender, kept
    # registered (not just importable) so duck-typed code across the twins needs no branch.
    "mat_utils.arnold_bridge": "ArnoldBridge",
    # Generic Cycles bake-to-texture primitive — mirror of mayatk's ``mat_utils.texture_baker``.
    # ``LightmapBaker`` (light_utils) composes this; use it directly for one-off/preview bakes.
    "mat_utils.texture_baker": [
        "TextureBaker",
    ],
    # Image-to-Plane — mirror of mayatk's ``mat_utils.image_to_plane`` (its panel is tentacle's).
    "mat_utils.image_to_plane._image_to_plane": [
        "ImageToPlane",
    ],
    # Per-object render effects (its panel is tentacle's shared Render Effects tool).
    # Mirror of mayatk's ``mat_utils.render_opacity`` subpackage.
    "mat_utils.render_opacity.render_effects": ["RenderEffects"],
    # Material manifest (baked-map metadata carrier) — mirror of mayatk's
    # ``mat_utils.mat_manifest``; shared by the Marmoset/Substance bridges.
    "mat_utils.mat_manifest": [
        "MatManifest",
    ],
    # The ``materials`` record's producer (``FbxUtils.PRODUCERS``): every
    # exported material stated as glTF states it. Mirror of mayatk's.
    "env_utils.material_records": ["MaterialRecords"],
    # Emissive Groups: the API, pythontk's model over the Blender half (its panel
    # is tentacle's). Mirror of mayatk's ``mat_utils.emissive_groups``.
    "mat_utils.emissive_groups": ["EmissiveGroups", "BlenderEmissiveGroups"],
    # Game Shader — the workflow-profile / map-pipeline / reporting layer around
    # ``MatUtils.create_pbr_material`` (its panel is tentacle's shared Game Shader tool).
    # Mirror of mayatk's ``mat_utils.game_shader`` (``btk.GameShader`` ↔
    # ``mtk.GameShader``, both exposing ``create_network``).
    "mat_utils.game_shader": ["GameShader"],
    # HDR Manager and Shader Templates -- mirrors of mayatk's engines (their panels are
    # tentacle's shared tools).
    "light_utils.hdr_manager": ["HdrManager"],
    # The light rig engine is pythontk's; this binds Blender to it (mirror of mtk.LightRig).
    "light_utils.light_rig": ["LightRig", "BlenderLightRigHost"],
    # Blender's read and build adapters for a light in UsdLux's terms (mirror of
    # mtk.LightStatements); the bridge's lights section goes through them.
    "light_utils.light_statements": ["LightStatements"],
    "mat_utils.shader_templates._shader_templates": ["ShaderTemplates"],
    # Marmoset Bridge — mirror of mayatk's ``mat_utils.marmoset_bridge._marmoset_bridge``
    # (its panel is tentacle's shared tool).
    "mat_utils.marmoset_bridge._marmoset_bridge": [
        "MarmosetBridge",
    ],
    # Substance Bridge — mirror of mayatk's ``mat_utils.substance_bridge._substance_bridge``
    # (its panel is tentacle's shared tool).
    "mat_utils.substance_bridge._substance_bridge": [
        "SubstanceBridge",
    ],
    "anim_utils._anim_utils": "*",
    "anim_utils.anim_layers": "AnimLayers",
    "anim_utils.deformation": "Deformation",
    "anim_utils.playblast_exporter": ["PlayblastExporter"],
    # Per-concern key-timing modules — mirror of mayatk's ``anim_utils.scale_keys`` /
    # ``stagger_keys`` (engine class + module-level fn). The fns also stay on ``AnimUtils``
    # via a cycle-safe re-import in ``_anim_utils``.
    "anim_utils.scale_keys": "*",
    "anim_utils.stagger_keys": "*",
    # Shots — Blender acquisition + persistence under pythontk's shots engine
    # (``core_utils.engines.shots``).  The one store (``ptk.ShotStore``,
    # re-exported), its model / planner / detection math and hand-off transfer
    # are shared upstream; only ``BlenderShotsHost`` (the store's host adapter)
    # and ``BlenderScenePersistence`` (scene-property JSON) live here.  The
    # Shots panel is tentacle's shared tool.
    "anim_utils.shots._shots": [
        "BlenderShotsHost",
        "BlenderScenePersistence",
        "ShotStore",
    ],
    # Shot detection — ``Detection`` (mirror of mayatk's ``anim_utils.shots._detection``):
    # auto / selected-key shot-region discovery over the scene's fcurves.
    "anim_utils.shots._detection": ["Detection"],
    # Animation-segment collection (motion runs split at holds) — mirror of
    # ``mtk.SegmentKeys`` Stage 1; the sequencer's track + sub-row data source.
    "anim_utils.segment_keys": "SegmentKeys",
    # Shot sequencer engine — full mayatk ``ShotSequencer`` surface (define /
    # detect / sequences / fit / key motion / ripple / reorder / respace) over
    # the shared planner, plus ``SequencerHost``, every scene call tentacle's
    # shared Shot Sequencer panel makes.
    "anim_utils.shots.shot_sequencer._shot_sequencer": ["ShotSequencer"],
    "anim_utils.shots.shot_sequencer.sequencer_host": ["SequencerHost"],
    # Shot Manifest adapter — Blender scene hooks over the shared manifest engine
    # (CSV → shots + fade/audio behaviors); its panel is tentacle's shared tool.
    "anim_utils.shots.shot_manifest._shot_manifest": ["BlenderShotManifest"],
    "anim_utils.shots.shot_manifest.manifest_host": ["ManifestHost"],
    # Key stash — key clips parked out of the working animation (Blender adapter
    # over ``ptk.KeyStash``; same name as mayatk's so tentacle's shared Key Stash
    # tool stays branch-free).
    "anim_utils.key_stash._key_stash": "KeyStash",
    # Smart Bake — engine + session/restore store, mirror of mayatk's
    # ``anim_utils.smart_bake`` (its panel is tentacle's shared Smart Bake tool).
    "anim_utils.smart_bake._smart_bake": "SmartBake",
    "anim_utils.smart_bake.bake_session": "RestoreResult",
    # Blendshape Animator — morph-authoring engine (base+target mesh -> keyed shape key, with
    # driver-driven corrective "tween" shapes for a custom curve), mirror of mayatk's
    # ``anim_utils.blendshape_animator.BlendshapeAnimator`` (its panel is tentacle's shared
    # Blendshape Animator tool).
    "anim_utils.blendshape_animator._blendshape_animator": [
        "BlendshapeAnimator",
    ],
    # Audio Clips — scene-wide sound-strip CRUD over the Video Sequence Editor, mirror of
    # mayatk's ``audio_utils`` (``AudioClips`` is the API tentacle's shared Audio Clips
    # tool calls).
    "audio_utils._audio_utils": [
        "AudioUtils",
    ],
    "audio_utils.audio_clips": ["AudioClips"],
    # Audio-segment snapshots over VSE sound strips (mirror of mayatk's
    # ``audio_utils.segments.AudioSegment``) — the sequencer's audio tracks.
    "audio_utils.segments": ["AudioSegment"],
    "edit_utils._edit_utils": "*",
    "edit_utils.primitives": "Primitives",
    # Component-level mesh operations - mirror of mayatk's ``core_utils.components.Components``
    # (the normals operations tentacle's shared ``slots/normals.py`` calls).
    "edit_utils.components": "Components",
    # Category-driven select-by-type — mirror of mayatk's ``edit_utils.selection.Selection``
    # (``btk.Selection`` <-> ``mtk.Selection``), backing the shared ``list000`` "Select by Type"
    # list in ``tentacle/slots/selection.py``.
    # SelectionOrder: rolled ordered-object-selection tracker (Blender records no object
    # click order natively) — backs Reorder Selection + any order-consuming tool.
    "edit_utils.selection": [
        "Selection",
        "SelectionOrder",
    ],
    # Array-duplication tools — one module per pattern, mirroring mayatk's duplicate_linear /
    # _radial / _grid split (their panels are tentacle's). Class-only (matching mayatk): the
    # engine method is reached as ``btk.DuplicateLinear.duplicate_linear`` etc.; the shared
    # object-array primitives live flat in ``_edit_utils``.
    "edit_utils.duplicate_linear": "DuplicateLinear",
    "edit_utils.duplicate_radial": "DuplicateRadial",
    "edit_utils.duplicate_grid": "DuplicateGrid",
    # Curtain: the tool's API and its rig (``mtk.Curtain`` / ``mtk.CurtainRig``
    # twins). The drape engine is ``Rail`` + ``CurtainMesh`` in
    # ``edit_utils.curtain``, unregistered as in mayatk.
    "edit_utils.curtain._curtain": ["Curtain", "CurtainRig"],
    # Bevel engine — mirror of mayatk's ``edit_utils.bevel.Bevel`` (``btk.Bevel`` ↔ ``mtk.Bevel``).
    "edit_utils.bevel": [
        "Bevel",
    ],
    # Bridge engine — mirror of mayatk's ``edit_utils.bridge.Bridge`` (``btk.Bridge`` ↔ ``mtk.Bridge``).
    "edit_utils.bridge": [
        "Bridge",
    ],
    # Target Weld — interactive drag-a-vertex-onto-another merge tool, the Blender build of
    # Maya's native ``targetWeldCtx`` / ``MergeVertexTool`` (which mayatk drives directly, so
    # there is no ``mtk`` counterpart module — the mirror is name + behavior of the Maya tool
    # itself). Backs tentacle's ``polygons.b043`` / ``b008`` (mergeToCenter) on Blender. Class-only:
    # activate via ``btk.TargetWeld.activate``. (The module keeps its interactive tool as module-level
    # functions — the modal-operator body + numpy pick helpers, unit-tested by direct module import —
    # with ``TargetWeld`` the thin public facade over them; none leak onto the flat ``btk.*`` surface.)
    "edit_utils.target_weld": "TargetWeld",
    # Cut On Axis -- mirror of mayatk's ``edit_utils.cut_on_axis.CutOnAxis``.
    "edit_utils.cut_on_axis": ["CutOnAxis"],
    # Snap -- mirror of mayatk's ``edit_utils.snap.Snap``, over the ``_edit_utils`` math above.
    "edit_utils.snap": ["Snap"],
    "edit_utils.lods": ["LodUtils"],
    # Dynamic Pipe — mirror of mayatk's ``edit_utils.dynamic_pipe`` (Hook-driven beveled curve in
    # place of Maya's NURBS-circle loft — no native loft in Blender).
    "edit_utils.dynamic_pipe": [
        "DynamicPipe",
    ],
    # Naming tool engine (its panel is tentacle's shared Naming tool). Mirror of mayatk's
    # ``edit_utils.naming`` subpackage.
    "edit_utils.naming._naming": [
        "Naming",
    ],
    # Hotkey macros — mirror of mayatk's ``edit_utils.macros`` (``btk.Macros`` ↔ ``mtk.Macros``).
    # Only ``Macros`` is exposed, matching mayatk (``MacroManager`` is the base, not a public symbol).
    "edit_utils.macros._macros": [
        "Macros",
    ],
    # Procedural rigs — mirror of mayatk's ``rig_utils`` (one module or subpackage per rig engine;
    # each rig's panel is tentacle's). ``RigUtils`` is the shared constraint/driver/handle base
    # (mirror of mayatk's ``rig_utils.RigUtils``); each rig engine is exposed too.
    "rig_utils._rig_utils": "*",
    "rig_utils.rig_graph_build": "RigGraphBuilder",
    "rig_utils.rig_graph_extract": "RigGraphExtractor",
    "rig_utils.controls": [
        "Controls",
        "ControlNodes",
    ],
    "rig_utils.tube_rig.tube_path": [
        "TubePath",
    ],
    "rig_utils.tube_rig._tube_rig": [
        "TubeRig",
    ],
    "rig_utils.tube_rig.strategies": [
        "TubeStrategy",
        "TubeRigBundle",
    ],
    "rig_utils.telescope_rig": [
        "TelescopeRig",
    ],
    "rig_utils.wheel_rig": [
        "WheelRig",
    ],
    "rig_utils.shadow_rig._shadow_rig": [
        "ShadowRig",
    ],
    "rig_utils.shadow_rig.shadow_preview": ["ShadowPreview"],
    "rig_utils.articulated_rig._articulated_rig": [
        "ArticulatedRig",
    ],
    "rig_utils.articulated_rig.grab_tool": ["ArticulatedRigGrab"],
    # Curve / NURBS-adjacent tools — mirror of mayatk's ``nurbs_utils``. ``NurbsUtils`` is the shared
    # curve-build / curve→mesh-bake base (Blender's bevel + 2D-fill replace Maya's loft/planarSrf/
    # nurbsToPoly layer); each curve tool engine is exposed too (their panels are tentacle's).
    "nurbs_utils._nurbs_utils": "*",
    "nurbs_utils.image_tracer": [
        "ImageTracer",
    ],
    "nurbs_utils.curve_to_tube": [
        "CurveToTube",
    ],
}

#: Public names that left this package (CODE_STANDARD section 5): no alias, so a
#: read raises MovedNameError naming the new home. ``{name: (new home, version)}``;
#: a move adds its names here in the same change set.
MOVED_NAMES = {
    # The FBX stage runs through the operation host, and a converter names its own sources (2026-12-29).
    "env_utils.maya_bridge.BAKE_SOURCE_EXTENSIONS": ("blendertk.MayaSceneImport.SCENE_EXTENSIONS and DIRECT_EXTENSIONS", "0.34.0"),
    "env_utils.hierarchy_sync.WARNING_PREFIX": ("blendertk.HierarchySync.stage_reference_blend (it relays the warnings itself)", "0.34.0"),
    "env_utils.hierarchy_sync.main": ("blendertk.HierarchySync.stage_reference_blend", "0.34.0"),
    # What an object draws undeformed is asked where it is written (2026-12-26).
    "ScenePlaces.mesh": ("removed: a save reads each mesh as it writes it (blendertk.MaStating)", "0.34.0"),
    "ScenePlaces.shaped": ("removed: a save reads each mesh as it writes it (blendertk.MaStating)", "0.34.0"),
    "MaStating.mesh": ("removed: a save reads each mesh as it writes it (blendertk.MaStating)", "0.34.0"),
    # A Blender is found and started one way, the operation host's (2026-12-26).
    "BlenderConnection": (
        "blendertk.BlenderSceneFiles (find_blender, operation_host), its code run by pythontk.PythonConsole.run_in",
        "0.34.0",
    ),
    "RESULT_PASS": ("removed: a run answers for itself (blendertk.BlenderSceneFiles.operation_host)", "0.34.0"),
    # Baked maps for the web are part of a web export, as the rest of it is.
    "light_utils.lightmap_baker.LightmapWebExport": ("blendertk.LightmapWebExport (blendertk.env_utils.web_export)", "0.34.0"),
    # The engine keys through the host's `Behaviors` (2026-12-26).
    "BlenderShotManifest.apply_behaviors": ("blendertk.BlenderShotManifest.apply_behaviors (inherited)", "0.34.0"),
    # The Graph view is one class for both hosts, over what `SequencerHost` answers (2026-12-26).
    "anim_utils.shots.shot_sequencer.GraphSync": ("tentacle.slots.tools._shot_sequencer.graph_sync.GraphSync", "0.34.0"),
    "SequencerHost.graph_sync_cls": ("tentacle.slots.tools._shot_sequencer.graph_sync.GraphSync", "0.34.0"),
    # Which keys a panel row draws is decided in pythontk (2026-12-25).
    "KEY_PROXIMITY_EPS": ("removed: a detail of pythontk.core_utils.engines.shots.segment_collector.SegmentCollector", "0.34.0"),
    # The session is pythontk's, over the host's scene calls; the linked library's
    # collection is the host's own (2026-12-23).
    "HierarchySyncSession.REFERENCE_SANDBOX_COLLECTION": (
        "blendertk.env_utils.hierarchy_sync.hierarchy_sync_session.BlenderHierarchySyncHost.REFERENCE_SANDBOX_COLLECTION",
        "0.34.0",
    ),
    # One scene report: the audit in diagnostics, as in mayatk (2026-12-24).
    "CoreUtils.get_scene_info": ("blendertk.SceneAnalyzer.format_audit_html", "0.34.0"),
    "CoreUtils.format_scene_info_html": ("blendertk.SceneAnalyzer.format_audit_html", "0.34.0"),
    "CoreUtils.analyze_scene": ("blendertk.SceneAnalyzer.format_audit_html", "0.34.0"),
    # Asked of the scene alone, by parts below the animation module too (2026-12-25).
    "AnimUtils.scene_reads_time": ("blendertk.CoreUtils.scene_reads_time", "0.34.0"),
    # A combine's inputs are pythontk's, shared by both hosts (2026-12-23).
    "CombineInputs": ("pythontk.CombineInputs", "0.34.0"),
    "TextureCombine.SOURCE_UV_SET": ("removed: the combined picture knows its sources, no mesh keeps a set", "0.34.0"),
    "TextureCombine.PACKAGES": ("blendertk.TextureCombine.HOST.PACKAGES", "0.34.0"),
    "TextureCombine.WELD_EPSILON": ("blendertk.TextureCombine.HOST.WELD_EPSILON", "0.34.0"),
    # The Marmoset bake is a tool its script names, not the bridge's own code (2026-12-24).
    "MarmosetBridge.source_material_name": ("blendertk.mat_utils.marmoset_bridge.marmoset_bake.MarmosetBake.source_material_name", "0.34.0"),
    "MarmosetBridge.baked_material_name": ("blendertk.mat_utils.marmoset_bridge.marmoset_bake.MarmosetBake.baked_material_name", "0.34.0"),
    "MarmosetBridge.texture_set_aliases": ("blendertk.mat_utils.marmoset_bridge.marmoset_bake.MarmosetBake.texture_set_aliases", "0.34.0"),
    "MarmosetBridge.BAKED_SUFFIX": ("blendertk.mat_utils.marmoset_bridge.marmoset_bake.MarmosetBake.BAKED_SUFFIX", "0.34.0"),
    "MarmosetBridge.COINCIDENT_FRACTION": ("blendertk.mat_utils.marmoset_bridge.marmoset_bake.MarmosetBake.COINCIDENT_FRACTION", "0.34.0"),
    "MarmosetBridge.build_bake_pairs_manifest": ("blendertk.mat_utils.marmoset_bridge.marmoset_bake.MarmosetBake.pairs (over HOST.meshes)", "0.34.0"),
    "MarmosetBridge.baked_texture_dir": ("blendertk.mat_utils.marmoset_bridge.marmoset_bake.MarmosetBake.HOST.texture_dir", "0.34.0"),
    "MarmosetBridge.BAKED_TEXTURE_SUBDIR": ("blendertk.mat_utils.marmoset_bridge.marmoset_bake.MarmosetBake.HOST.TEXTURE_SUBDIR", "0.34.0"),
    "MarmosetBridge.source_model_path_for": ("blendertk.mat_utils.bake_sets.BakeSourceSet.companion_path", "0.34.0"),
    # The Blendshape Animator is one model over a host adapter, shared with mayatk (2026-12-23).
    "anim_utils.blendshape_animator.Creator": ("pythontk.BlendshapeAnimatorBase (edit_weight_based, edit_frame_based)", "0.34.0"),
    "anim_utils.blendshape_animator.Applicator": ("pythontk.BlendshapeAnimatorBase.apply_tweens", "0.34.0"),
    "anim_utils.blendshape_animator.ApplyStatus": ("pythontk.TweenStatus", "0.34.0"),
    "anim_utils.blendshape_animator.Target": ("pythontk.BlendshapeTween", "0.34.0"),
    "anim_utils.blendshape_animator.Targets": ("pythontk.BlendshapeAnimatorBase.tween_topology (a setup's own tweens)", "0.34.0"),
    "anim_utils.blendshape_animator.Validator": ("pythontk.BlendshapeAnimatorBase (has_setup, diagnose_topology_issues)", "0.34.0"),
    "anim_utils.blendshape_animator.Keyframes": ("blendertk.anim_utils.blendshape_animator.blendshape_host.ShapeKeySetup (and BlenderBlendshapeHost.keys, set_keys, try_weight)", "0.34.0"),
    "anim_utils.blendshape_animator.TWEEN_GROUP_NAME": ("blendertk.BlendshapeAnimator.TWEEN_GROUP", "0.34.0"),
    # The embedding is one pass of the ones a written FBX takes; nothing ran it alone (2026-12-23).
    "FbxUtils.embed_dependencies": ("blendertk.FbxUtils.finish_deliverable (or pythontk.FbxMedia.embed_dependencies)", "0.34.0"),
    # The bridge to the other app is the toolkit's own name, ranked with the bridges;
    # EnvUtils, a library below them, no longer names it (2026-12-18; mirror of mayatk's).
    "EnvUtils.foreign_scene_bridge": ("blendertk.ForeignSceneBridge (the class itself)", "0.34.0"),
    "EnvUtils.foreign_scene_import": ("blendertk.ForeignSceneBridge.importer()", "0.34.0"),
    # What a scene says is read for its file by the converter, not by a bridge (2026-12-23).
    "MayaBridge.key_curves": ("blendertk.MaStating.save (what a scene's keys say is read as it writes)", "0.34.0"),
    "MayaBridge.KEYED_PATHS": ("blendertk.MaStating.save (as above)", "0.34.0"),
    "MayaBridge.MAYA_UNREADABLE_FORMATS": ("blendertk.MaStating.save (an image Maya cannot read is written as one it can)", "0.34.0"),
    # Read as before (2026-12-22): what tells a helper is a node switch's too, so a part both use holds it.
    "RigGraphBuilder.is_helper": ("blendertk.RigGraphBuilder.is_helper (inherited)", "0.34.0"),
    "ScenePlaces.stand_up": ("pythontk.SceneCrossing (the scene's axes and unit in the target's, one declaration)", "0.34.0"),
    # One rule in both apps says whether a UV set can hold a lightmap: no overlap wider than a texel.
    "LIGHTMAP_OVERLAP_TOLERANCE": ("pythontk.UvLimits.lightmap (an overlap's width, for a map's size)", "0.34.0"),
    "UvDiagnostics.OVERLAP_TOLERANCE": ("pythontk.UvLimits.lightmap (as above)", "0.34.0"),
    # render_effects is version 3 (2026-12-06; mirror of mayatk's rows): the
    # record states each curve per take (RenderEffects.export_record), so an
    # export stages no curve proxy and a still hand-off states the take it plays.
    "RenderEffects.stage_export_proxies": ("blendertk.RenderEffects.export_record", "0.31.0"),
    "RenderEffects.scope_export": ("blendertk.RenderEffects.export_record", "0.31.0"),
    "RenderEffects.remove_export_proxies": ("blendertk.RenderEffects.export_record (no proxy is staged)", "0.31.0"),
    "RenderEffects.prepare_for_export": ("blendertk.RenderEffects.export_record (no proxy is staged)", "0.31.0"),
    "RenderEffects.finish_export": ("blendertk.RenderEffects.export_record (no proxy is staged)", "0.31.0"),
    "RenderEffects.PROXY_MARKER": ("blendertk.RenderEffects.export_record (no proxy is staged)", "0.31.0"),
    "RenderEffects.PROXY_SEPARATOR": ("blendertk.RenderEffects.export_record (no proxy is staged)", "0.31.0"),
    "BlenderEmissiveGroups.stage_emission_proxy": (
        "pythontk.EmissiveGroupsModel.render_effect_materials (no proxy is staged)",
        "0.31.0",
    ),
    "BlenderEmissiveGroups.emission_proxies": (
        "pythontk.EmissiveGroupsModel.render_effect_materials (no proxy is staged)",
        "0.31.0",
    ),
    "BlenderEmissiveGroups.remove_emission_proxies": (
        "pythontk.EmissiveGroupsModel.render_effect_materials (no proxy is staged)",
        "0.31.0",
    ),
    "FbxUtils.stage_curve_proxy": ("blendertk.RenderEffects.export_record (no proxy is staged)", "0.31.0"),
    "FbxUtils.unstage": ("blendertk.FbxUtils.register_export_stager (a stager stages no node)", "0.31.0"),
    # A GLB is written with its lights (2026-12-08); the pass over it names each it leaves out, by its reason.
    "LightmapWebExport.lights_left_out": (
        "blendertk.LightmapWebExport.export_glb (a GLB is written with its lights, each it cannot state named in the log)",
        "0.31.0",
    ),
    # A light crosses as its statement in UsdLux's terms (sidecar version 5),
    # built on the node of its path (2026-12-05).
    "LightUtils.lights_from_records": ("blendertk.MayaSceneImport.build_lights (one light: blendertk.LightStatements.build)", "0.30.0"),
    # The light rig is version 2 (2026-12-05): a light is its statement in
    # UsdLux's terms, read and built by blendertk.LightStatements.
    "BlenderLightRigHost.defaults": ("pythontk.LightStatement.fallback (a key left out is UsdLux's fallback)", "0.30.0"),
    "BlenderLightRigHost.gobo_filter": ("pythontk.LightRigPayload.upgrade (a version 2 light holds no gobo; the upgrade names one)", "0.30.0"),
    "LightRig.HOST_TYPES": ("pythontk.LightStatement.TYPES (a version 2 light's type)", "0.30.0"),
    "LightRig.KELVIN_ATTRS": ("pythontk.LightStatement (enableColorTemperature, colorTemperature)", "0.30.0"),
    # Shadows version 4 states meters (2026-12-05): the quad's lift is the
    # record's, which every reader lifts by, in the scene's units.
    "ShadowRig.GROUND_OFFSET": ("pythontk.ShadowRecord.GROUND_LIFT (meters)", "0.30.0"),
    # Pure pxr, copied in mayatk's pull template: written once in pythontk (2026-12-07).
    "UsdUtils.fold_single_mesh_xforms": ("pythontk.UsdObjects.fold", "0.31.0"),
    "UsdUtils.pin_primvar_indices": ("pythontk.UsdLayers.pin_primvar_indices", "0.31.0"),
    "UsdUtils.collapse_static_xforms": ("pythontk.UsdLayers.collapse_static_xforms", "0.31.0"),
    "UsdUtils.mark_container_skeletons": (
        "pythontk.UsdJoints.mark_containers (its key: blendertk.UsdUtils.CONTAINER_KEY)",
        "0.31.0",
    ),
    # Pure pxr, identical in mayatk and blendertk: written once in pythontk,
    # over the host's own USD (2026-12-02).
    "UsdUtils.author_lod_variants": ("pythontk.UsdLayers.author_lod_variants", "0.29.0"),
    "UsdUtils.expand_lod_variants": ("pythontk.UsdLayers.expand_lod_variants", "0.29.0"),
    "UsdUtils.skinning_methods": ("pythontk.UsdLayers.skinning_methods", "0.29.0"),
    # Aliases of their one home that nothing read (2026-12-03).
    "MayaSceneImport.SHOTS_SECTION": ("pythontk.HandoffManifest.SHOTS", "0.29.0"),
    "MAYA_GROUP_EMPTY_DISPLAY_SIZE": ("blendertk.NodeUtils.MAYA_GROUP_DISPLAY_SIZE", "0.29.0"),
    # mayatk's name and value for the bake-level line (2026-12-03).
    "LightmapBaker.BLACK_BAKE_MEAN": ("blendertk.LightmapBaker.UNLIT_BAKE_MEAN", "0.29.0"),
    # The Scene Exporter's informational LOD listing retired with its row
    # (2026-11-10): every export reads the LOD groups, and the LODs row
    # decides what ships.
    "TaskManager.check_geometry_lod_suffix": ("blendertk.TaskManager.prepare_lods", "0.25.0"),
    # The Substance bridge runs scripts in Painter and finds a Painter by its
    # instance record (2026-11-05): the Painter row's values, no fixed port, no
    # code-evaluating op, no render template.
    "TARGET_AUTO": ("blendertk.mat_utils.substance_bridge.PAINTER_AUTO", "0.24.0"),
    "TARGET_NEW": ("blendertk.mat_utils.substance_bridge.PAINTER_NEW", "0.24.0"),
    "TARGET_CURRENT": ("blendertk.mat_utils.substance_bridge.PAINTER_AUTO (a script on a project runs where it is open)", "0.24.0"),
    "SubstanceEngine.ensure_rpc_plugin": ("blendertk.mat_utils.substance_bridge.SubstanceBridge.refresh_rpc_plugin", "0.24.0"),
    "SubstanceEngine.find_live_managed": ("blendertk.mat_utils.substance_bridge.SubstanceBridge.pick_painter", "0.24.0"),
    "Parameters.render_cli_context": ("blendertk.mat_utils.substance_bridge.SubstanceBridge.script_args", "0.24.0"),
    "Parameters.render_js_context": ("blendertk.mat_utils.substance_bridge.SubstanceBridge.script_args", "0.24.0"),
    "DEFAULT_RPC_PORT": ("blendertk.mat_utils.substance_bridge.substance_rpc.PainterRpcClient.painters", "0.24.0"),
    "PainterRpcClient.eval_js": ("blendertk.mat_utils.substance_bridge.substance_rpc.PainterRpcClient.run_script", "0.24.0"),
    "PainterRpcClient.eval_py": ("blendertk.mat_utils.substance_bridge.substance_rpc.PainterRpcClient.run_script", "0.24.0"),
    "eval_python": ("blendertk.mat_utils.substance_bridge.substance_rpc.PainterRpcClient.run_script", "0.24.0"),
    "js_evaluate": ("blendertk.mat_utils.substance_bridge.substance_rpc.PainterRpcClient.run_script", "0.24.0"),
    # The lightmap tier alias and the Get Scene Info section key, their
    # deprecation windows closed (2026-11-01): a tier name is looked up as
    # given, and the removed key's table is the Materials section (mirror of mayatk).
    "LightmapBaker.preset_name": ("blendertk.LightmapBaker.from_preset", "0.23.0"),
    "SceneInfoSection.CATEGORIES": ("blendertk.SceneInfoSection.MATERIALS", "0.23.0"),
    # The sections of live-scene state a GLB took beside its FBX: the FBX's
    # materials record states every material (removed 2026-10-31).
    "SceneState": ("blendertk.MaterialRecords", "0.23.0"),
    # The host seam's one convention: a model's host adapter is its HOST (2026-11-01).
    "EmissiveGroups.adapter": ("blendertk.EmissiveGroups.HOST", "0.23.0"),
    # The curtain drape, written once for both hosts (CurtainMesh subclasses it).
    "CurtainDrape": ("pythontk.CurtainDrape", "0.23.0"),
    "DuplicateRadialSlots": (
        "tentacle.slots.tools.duplicate_radial.DuplicateRadialSlots",
        "0.23.0",
    ),
    "EmissiveGroupsSlots": (
        "tentacle.slots.tools.emissive_groups.EmissiveGroupsSlots",
        "0.23.0",
    ),
    # The Shot Manifest panel: tentacle's slots/tools/shot_manifest.py and its
    # private _shot_manifest/ package (the .ui in ui/tools/).
    "ShotManifestSlots": (
        "tentacle.slots.tools.shot_manifest.ShotManifestSlots",
        "0.23.0",
    ),
    "ShotManifestController": (
        "tentacle.slots.tools._shot_manifest.controller.ShotManifestController",
        "0.23.0",
    ),
    "ExportPreviewMixin": (
        "tentacle.slots.tools._shot_manifest.export_preview.ExportPreviewMixin",
        "0.23.0",
    ),
    "HeaderMenuMixin": (
        "tentacle.slots.tools._shot_manifest.header_menu.HeaderMenuMixin",
        "0.23.0",
    ),
    "ManifestEditor": (
        "tentacle.slots.tools._shot_manifest.manifest_editor.ManifestEditor",
        "0.23.0",
    ),
    "ManifestSourceMixin": (
        "tentacle.slots.tools._shot_manifest.manifest_source.ManifestSourceMixin",
        "0.23.0",
    ),
    "MappingPickerMixin": (
        "tentacle.slots.tools._shot_manifest.mapping_picker.MappingPickerMixin",
        "0.23.0",
    ),
    "RangeColumnMixin": (
        "tentacle.slots.tools._shot_manifest.range_column.RangeColumnMixin",
        "0.23.0",
    ),
    "RowMenusMixin": (
        "tentacle.slots.tools._shot_manifest.row_menus.RowMenusMixin",
        "0.23.0",
    ),
    "StoreFollowMixin": (
        "tentacle.slots.tools._shot_manifest.store_follow.StoreFollowMixin",
        "0.23.0",
    ),
    "ManifestTableMixin": (
        "tentacle.slots.tools._shot_manifest.table_presenter.ManifestTableMixin",
        "0.23.0",
    ),
    "ViewCombosMixin": (
        "tentacle.slots.tools._shot_manifest.view_combos.ViewCombosMixin",
        "0.23.0",
    ),
    "ManifestData": (
        "tentacle.slots.tools._shot_manifest.manifest_data.ManifestData",
        "0.23.0",
    ),
    "SETTINGS_NS": (
        "tentacle.slots.tools._shot_manifest.manifest_data.SETTINGS_NS",
        "0.23.0",
    ),
    "HEADERS": (
        "tentacle.slots.tools._shot_manifest.manifest_data.HEADERS",
        "0.23.0",
    ),
    "COL_STEP": (
        "tentacle.slots.tools._shot_manifest.manifest_data.COL_STEP",
        "0.23.0",
    ),
    "COL_SECTION": (
        "tentacle.slots.tools._shot_manifest.manifest_data.COL_SECTION",
        "0.23.0",
    ),
    "COL_DESC": (
        "tentacle.slots.tools._shot_manifest.manifest_data.COL_DESC",
        "0.23.0",
    ),
    "COL_BEHAVIORS": (
        "tentacle.slots.tools._shot_manifest.manifest_data.COL_BEHAVIORS",
        "0.23.0",
    ),
    "COL_START": (
        "tentacle.slots.tools._shot_manifest.manifest_data.COL_START",
        "0.23.0",
    ),
    "COL_END": (
        "tentacle.slots.tools._shot_manifest.manifest_data.COL_END",
        "0.23.0",
    ),
    "STEP_ICON_COLOR": (
        "tentacle.slots.tools._shot_manifest.manifest_data.STEP_ICON_COLOR",
        "0.23.0",
    ),
    "PASTEL_STATUS": (
        "tentacle.slots.tools._shot_manifest.manifest_data.PASTEL_STATUS",
        "0.23.0",
    ),
    "ERROR_COLOR": (
        "tentacle.slots.tools._shot_manifest.manifest_data.ERROR_COLOR",
        "0.23.0",
    ),
    # Small shared tools (tentacle's slots/tools/<tool>.py, the .ui in ui/tools/).
    "BevelSlots": (
        "tentacle.slots.tools.bevel.BevelSlots",
        "0.23.0",
    ),
    "DuplicateLinearSlots": (
        "tentacle.slots.tools.duplicate_linear.DuplicateLinearSlots",
        "0.23.0",
    ),
    "DuplicateGridSlots": (
        "tentacle.slots.tools.duplicate_grid.DuplicateGridSlots",
        "0.23.0",
    ),
    "ExplodedViewSlots": (
        "tentacle.slots.tools.exploded_view.ExplodedViewSlots",
        "0.23.0",
    ),
    "DynamicPipeSlots": (
        "tentacle.slots.tools.dynamic_pipe.DynamicPipeSlots",
        "0.23.0",
    ),
    "CalculatorSlots": (
        "tentacle.slots.tools.calculator.CalculatorSlots",
        "0.23.0",
    ),
    "SnapSlots": (
        "tentacle.slots.tools.snap.SnapSlots",
        "0.23.0",
    ),
    "CutOnAxisSlots": (
        "tentacle.slots.tools.cut_on_axis.CutOnAxisSlots",
        "0.23.0",
    ),
    "MirrorSlots": (
        "tentacle.slots.tools.mirror.MirrorSlots",
        "0.23.0",
    ),
    "ImageTracerSlots": (
        "tentacle.slots.tools.image_tracer.ImageTracerSlots",
        "0.23.0",
    ),
    "CurveToTubeSlots": (
        "tentacle.slots.tools.curve_to_tube.CurveToTubeSlots",
        "0.23.0",
    ),
    "TelescopeRigSlots": (
        "tentacle.slots.tools.telescope_rig.TelescopeRigSlots",
        "0.23.0",
    ),
    "WheelRigSlots": (
        "tentacle.slots.tools.wheel_rig.WheelRigSlots",
        "0.23.0",
    ),
    "BridgeSlots": (
        "tentacle.slots.tools.bridge.BridgeSlots",
        "0.23.0",
    ),
    "ShellXformSlots": (
        "tentacle.slots.tools.shell_xform.ShellXformSlots",
        "0.23.0",
    ),
    "ColorIdSlots": (
        "tentacle.slots.tools.color_id.ColorIdSlots",
        "0.23.0",
    ),
    "ImageToPlaneSlots": (
        "tentacle.slots.tools.image_to_plane.ImageToPlaneSlots",
        "0.23.0",
    ),
    "KeyStashSlots": (
        "tentacle.slots.tools.key_stash.KeyStashSlots",
        "0.23.0",
    ),
    "SmartBakeSlots": (
        "tentacle.slots.tools.smart_bake.SmartBakeSlots",
        "0.23.0",
    ),
    "GameShaderSlots": (
        "tentacle.slots.tools.game_shader.GameShaderSlots",
        "0.23.0",
    ),
    "MatUpdaterSlots": (
        "tentacle.slots.tools.mat_converter.MatConverterSlots",
        "0.23.0",
    ),
    "HdrManagerSlots": (
        "tentacle.slots.tools.hdr_manager.HdrManagerSlots",
        "0.23.0",
    ),
    "ShaderTemplatesSlots": (
        "tentacle.slots.tools.shader_templates.ShaderTemplatesSlots",
        "0.23.0",
    ),
    "ArticulatedRigSlots": (
        "tentacle.slots.tools.articulated_rig.ArticulatedRigSlots",
        "0.23.0",
    ),
    "ShadowRigSlots": (
        "tentacle.slots.tools.shadow_rig.ShadowRigSlots",
        "0.23.0",
    ),
    "CurtainSlots": (
        "tentacle.slots.tools.curtain.CurtainSlots",
        "0.23.0",
    ),
    "NamingSlots": (
        "tentacle.slots.tools.naming.NamingSlots",
        "0.23.0",
    ),
    "TubeRigSlots": (
        "tentacle.slots.tools.tube_rig.TubeRigSlots",
        "0.23.0",
    ),
    "BlendshapeAnimatorSlots": (
        "tentacle.slots.tools.blendshape_animator.BlendshapeAnimatorSlots",
        "0.23.0",
    ),
    "COL_FRAME": (
        "tentacle.slots.tools.blendshape_animator.COL_FRAME",
        "0.23.0",
    ),
    "COL_NAME": (
        "tentacle.slots.tools.blendshape_animator.COL_NAME",
        "0.23.0",
    ),
    "COL_STATUS": (
        "tentacle.slots.tools.blendshape_animator.COL_STATUS",
        "0.23.0",
    ),
    "COL_TOPOLOGY": (
        "tentacle.slots.tools.blendshape_animator.COL_TOPOLOGY",
        "0.23.0",
    ),
    "COL_WEIGHT": (
        "tentacle.slots.tools.blendshape_animator.COL_WEIGHT",
        "0.23.0",
    ),
    "MODE_FRAME": (
        "tentacle.slots.tools.blendshape_animator.MODE_FRAME",
        "0.23.0",
    ),
    "MODE_WEIGHT": (
        "tentacle.slots.tools.blendshape_animator.MODE_WEIGHT",
        "0.23.0",
    ),
    "LightmapBakerSlots": (
        "tentacle.slots.tools.lightmap_baker.LightmapBakerSlots",
        "0.23.0",
    ),
    "RenderEffectsSlots": (
        "tentacle.slots.tools.render_effects.RenderEffectsSlots",
        "0.23.0",
    ),
    "AudioClipsSlots": (
        "tentacle.slots.tools.audio_clips.AudioClipsSlots",
        "0.23.0",
    ),
    "SceneExporterSlots": (
        "tentacle.slots.tools.scene_exporter.SceneExporterSlots",
        "0.23.0",
    ),
    "TextureCombineSlots": (
        "tentacle.slots.tools.texture_combine.TextureCombineSlots",
        "0.23.0",
    ),
    "ChannelsSlots": (
        "tentacle.slots.tools.channels.ChannelsSlots",
        "0.23.0",
    ),
    # Channels' copy / paste took mayatk's names (no alias: the panel was their one caller).
    "copy_values": ("blendertk.Channels.copy_attr_values", "0.23.0"),
    "paste_values": ("blendertk.Channels.paste_attr_values", "0.23.0"),
    "HierarchySyncSlots": (
        "tentacle.slots.tools.hierarchy_sync.HierarchySyncSlots",
        "0.23.0",
    ),
    # Hierarchy Sync's panel helpers: tentacle's private _hierarchy_sync package.
    "HierarchySyncController": (
        "tentacle.slots.tools._hierarchy_sync.controller.HierarchySyncController",
        "0.23.0",
    ),
    "HierarchyTreeRenderer": (
        "tentacle.slots.tools._hierarchy_sync.tree_renderer.HierarchyTreeRenderer",
        "0.23.0",
    ),
    "TreePathMatcher": (
        "tentacle.slots.tools._hierarchy_sync.tree_matcher.TreePathMatcher",
        "0.23.0",
    ),
    # The Unity panel: tentacle's for a while, now the one Unity app, extapps' Unity
    # Workflow, which tentacle opens with ``UnityBridge`` as its engine.
    "UnityBridgeSlots": ("extapps.UnityScriptsSlots", "0.23.0"),
    "UnityPanelMixin": ("extapps.UnityScriptsSlots", "0.23.0"),
    # The delivery is the app's, over pythontk's file bridge and its modes.
    "UnityBridge.list_template_modes": (
        "pythontk.FileDeliveryBridge.list_template_modes",
        "0.23.0",
    ),
    "UnityBridge.list_delivery_modes": (
        "pythontk.FolderDeliverer.DELIVERY_MODES",
        "0.23.0",
    ),
    # Removed with no caller left: the Unity Scripts app installs nothing into
    # the host; a Unity project installs its packages with Unity's Package Manager
    # (mirror of mayatk).
    "UnityBridge.install_package": ("Unity's Package Manager", "0.24.0"),
    "ShotsSlots": (
        "tentacle.slots.tools.shots.ShotsSlots",
        "0.23.0",
    ),
    "ShotsController": (
        "tentacle.slots.tools._shots.controller.ShotsController",
        "0.23.0",
    ),
    "ReferenceManagerSlots": (
        "tentacle.slots.tools.reference_manager.ReferenceManagerSlots",
        "0.23.0",
    ),
    "TexturePathEditorSlots": (
        "tentacle.slots.tools.texture_path_editor.TexturePathEditorSlots",
        "0.23.0",
    ),
    # The panel went (2026-11-11): an Arnold render bridges what it needs itself.
    "ArnoldBridgeSlots": (
        "removed: an Arnold render bridges the game shaders itself; Blender has no Arnold",
        "0.23.0",
    ),
    "WorkspaceEditorSlots": (
        "tentacle.slots.tools.workspaces.WorkspacesSlots",
        "0.23.0",
    ),
    "MarmosetBridgeSlots": (
        "tentacle.slots.tools.marmoset_bridge.MarmosetBridgeSlots",
        "0.23.0",
    ),
    "SubstanceBridgeSlots": (
        "tentacle.slots.tools.substance_bridge.SubstanceBridgeSlots",
        "0.23.0",
    ),
    # The bridge panels' Bake Source row actions: tentacle's HostBridge, once.
    "set_bake_source_from_selection": (
        "tentacle.slots.tools._app_bridge.host_bridge.HostBridge.set_bake_source_from_selection",
        "0.23.0",
    ),
    "select_bake_source": (
        "tentacle.slots.tools._app_bridge.host_bridge.HostBridge.select_bake_source",
        "0.23.0",
    ),
    "clear_bake_source": (
        "tentacle.slots.tools._app_bridge.host_bridge.HostBridge.clear_bake_source",
        "0.23.0",
    ),
    "RizomBridgeSlots": (
        "tentacle.slots.tools.rizom_bridge.RizomBridgeSlots",
        "0.23.0",
    ),
    "MayaBridgeSlots": (
        "tentacle.slots.tools.dcc_bridge.DccBridgeSlots",
        "0.23.0",
    ),
    # RizomUVBridge.send took mayatk's name (no alias: the panel was its one caller).
    "send": ("blendertk.RizomUVBridge.send_to_rizomuv", "0.23.0"),
    "ShotSequencerSlots": (
        "tentacle.slots.tools.shot_sequencer.ShotSequencerSlots",
        "0.23.0",
    ),
    "ShotEditDialog": (
        "tentacle.slots.tools._shot_sequencer.shot_edit_dialog.ShotEditDialog",
        "0.23.0",
    ),
    "ShotSequencerController": (
        "tentacle.slots.tools._shot_sequencer.controller.ShotSequencerController",
        "0.23.0",
    ),
    "ClipMenuMixin": (
        "tentacle.slots.tools._shot_sequencer.clip_menu.ClipMenuMixin",
        "0.23.0",
    ),
    "ClipMotionMixin": (
        "tentacle.slots.tools._shot_sequencer.clip_motion.ClipMotionMixin",
        "0.23.0",
    ),
    "GapManagerMixin": (
        "tentacle.slots.tools._shot_sequencer.gap_manager.GapManagerMixin",
        "0.23.0",
    ),
    "KeyMenuMixin": (
        "tentacle.slots.tools._shot_sequencer.key_menu.KeyMenuMixin",
        "0.23.0",
    ),
    "MarkerManagerMixin": (
        "tentacle.slots.tools._shot_sequencer.marker_manager.MarkerManagerMixin",
        "0.23.0",
    ),
    "SceneCallbacksMixin": (
        "tentacle.slots.tools._shot_sequencer.scene_callbacks.SceneCallbacksMixin",
        "0.23.0",
    ),
    "SceneSelectionMixin": (
        "tentacle.slots.tools._shot_sequencer.scene_selection.SceneSelectionMixin",
        "0.23.0",
    ),
    "ShotLaneMixin": (
        "tentacle.slots.tools._shot_sequencer.shot_lane.ShotLaneMixin",
        "0.23.0",
    ),
    "ShotNavMixin": (
        "tentacle.slots.tools._shot_sequencer.shot_nav.ShotNavMixin",
        "0.23.0",
    ),
    "TransportMixin": (
        "tentacle.slots.tools._shot_sequencer.transport.TransportMixin",
        "0.23.0",
    ),
    "UndoLedgerMixin": (
        "tentacle.slots.tools._shot_sequencer.undo_ledger.UndoLedgerMixin",
        "0.23.0",
    ),
    "WidgetSyncMixin": (
        "tentacle.slots.tools._shot_sequencer.widget_sync.WidgetSyncMixin",
        "0.23.0",
    ),
    "FLOAT_ZERO_EPS": (
        "tentacle.slots.tools._shot_sequencer.clip_motion.FLOAT_ZERO_EPS",
        "0.23.0",
    ),
    "TIME_SNAP_EPS": (
        "tentacle.slots.tools._shot_sequencer.gap_manager.TIME_SNAP_EPS",
        "0.23.0",
    ),
    "BlenderBridgeSlotsBase": (
        "tentacle.slots.tools._app_bridge.host_bridge.HostBridge",
        "0.23.0",
    ),
    "EditUtils.loft": ("blendertk.NurbsUtils.loft", "0.23.0"),
    "CoreUtils.get_recent_files": ("blendertk.EnvUtils.get_recent_files", "0.23.0"),
    "CoreUtils.get_recent_autosave": (
        "blendertk.EnvUtils.get_recent_autosave",
        "0.23.0",
    ),
    # Re-homed onto mayatk's class names (mayatk is the reference).
    "CoreUtils.get_env_info": ("blendertk.EnvUtils.get_env_info", "0.23.0"),
    "clean_geometry": ("blendertk.Diagnostics.clean_geometry", "0.23.0"),
    "get_standoff_distances": (
        "blendertk.Components.get_standoff_distances",
        "0.23.0",
    ),
    "EditUtils.STANDOFF_SAMPLES": ("blendertk.Components.STANDOFF_SAMPLES", "0.23.0"),
    # Scene Cleanup's hand-rolled purge: Blender's own one (Optimize's) instead.
    "cleanup_scene": ("blendertk.CoreUtils.purge_unused_data", "0.23.0"),
    # The library answers the color; the Materials panel paints the icon.
    "get_mat_swatch_icon": ("blendertk.MatUtils.get_mat_swatch_color", "0.23.0"),
    # Blender's parenting operation, named apart from mayatk's ``reparent``
    # (``CoreUtils.reparent``, a decorator): one flat name, one behavior.
    "reparent": ("blendertk.NodeUtils.set_parent", "0.23.0"),
    # The Blender store subclass became pythontk's one store plus the host
    # adapter it is injected with: the store is ``ShotStore``, its
    # Blender-only members are ``BlenderShotsHost``'s.
    "BlenderShotStore": ("blendertk.ShotStore", "0.23.0"),
    "BlenderShotStore.is_transform_path": (
        "blendertk.BlenderShotsHost.is_transform_path",
        "0.23.0",
    ),
    "BlenderShotStore.fcurve_for_key": (
        "blendertk.BlenderShotsHost.fcurve_for_key",
        "0.23.0",
    ),
    "BlenderShotStore.curve_key": ("blendertk.BlenderShotsHost.curve_key", "0.23.0"),
    "BlenderShotStore.edit_serial": (
        "blendertk.BlenderShotsHost.edit_serial",
        "0.23.0",
    ),
    "BlenderShotStore.iter_action_fcurves": (
        "blendertk.AnimUtils.get_fcurves",
        "0.23.0",
    ),
    "BlenderShotStore.collect_transform_segments": (
        "blendertk.BlenderShotsHost.collect_transform_segments",
        "0.23.0",
    ),
    "BlenderShotStore.collect_selected_key_entries": (
        "blendertk.BlenderShotsHost.collect_selected_key_entries",
        "0.23.0",
    ),
    # Preview is uitk's PreviewController bound to BlenderPreviewSession, the
    # one controller mayatk's binds too: the commit is mayatk's name.
    "Preview.commit": ("blendertk.Preview.finalize_changes", "0.23.0"),
    # Find & Copy keyed its files by NAME (two same-named textures shared one
    # copy); it is the Texture Path Editor's Resolve-then-Collect now, keyed by
    # image, mayatk's shape (ptk.FileCollect).
    "plan_find_and_copy_textures": (
        "blendertk.TexturePathEditor.plan_find_and_copy",
        "0.23.0",
    ),
    "find_and_copy_textures": (
        "blendertk.TexturePathEditor.find_and_copy_textures",
        "0.23.0",
    ),
    "MatUtils.plan_find_and_copy_textures": (
        "blendertk.TexturePathEditor.plan_find_and_copy",
        "0.23.0",
    ),
    "MatUtils.find_and_copy_textures": (
        "blendertk.TexturePathEditor.find_and_copy_textures",
        "0.23.0",
    ),
    # Emissive groups become materials (2026-11-07): the masks, slots and
    # emissive_groups record retire (pythontk's rows name the model's).
    "EmissiveGroups.set_default": ("blendertk.EmissiveGroups.set_weight", "0.24.0"),
    "EmissiveGroups.make_weights_keyable": ("blendertk.EmissiveGroups.key_weight", "0.24.0"),
    "EmissiveGroups.remove_keyable_weights": ("blendertk.EmissiveGroups.remove_keys", "0.24.0"),
    "EmissiveGroups.weight_attrs": ("blendertk.EmissiveGroups.list_groups", "0.24.0"),
    "EmissiveGroups.compact_slots": ("blendertk.EmissiveGroups.convert_legacy", "0.24.0"),
    "EmissiveGroups.bake_vertex_colors": ("blendertk.EmissiveGroups.convert_legacy", "0.24.0"),
    "EmissiveGroups.bake_mask": ("blendertk.EmissiveGroups.convert_legacy", "0.24.0"),
    "EmissiveGroups.export_record": ("blendertk.EmissiveGroups.render_effect_materials", "0.24.0"),
    "EmissiveGroups.refresh_export_metadata": ("blendertk.EmissiveGroups.render_effect_materials", "0.24.0"),
    "EmissiveGroups.merge_carrier": ("blendertk.EmissiveGroups.transfer_in", "0.24.0"),
    "EmissiveGroups.discard_carrier": ("blendertk.EmissiveGroups.transfer_in", "0.24.0"),
    "EmissiveGroups.create_export_curve_proxies": ("blendertk.RenderEffects.export_record (no proxy is staged)", "0.24.0"),
    "EmissiveGroups.remove_export_curve_proxies": ("blendertk.RenderEffects.export_record (no proxy is staged)", "0.24.0"),
    "EmissiveGroups.PROXY_MARKER": ("blendertk.BlenderEmissiveGroups.PROXY_MARKER", "0.24.0"),
    # The Blender half of the old host seam (pythontk's EmissiveGroupsHost rows).
    "BlenderEmissiveGroups.add_members": ("blendertk.BlenderEmissiveGroups.assign", "0.24.0"),
    "BlenderEmissiveGroups.remove_members": ("blendertk.BlenderEmissiveGroups.delete_material", "0.24.0"),
    "BlenderEmissiveGroups.members": ("blendertk.BlenderEmissiveGroups.material_faces", "0.24.0"),
    "BlenderEmissiveGroups.membership_stores": ("blendertk.BlenderEmissiveGroups.legacy_store_names", "0.24.0"),
    "BlenderEmissiveGroups.carrier_weights": ("blendertk.BlenderEmissiveGroups.copies", "0.24.0"),
    "BlenderEmissiveGroups.weight_exists": ("blendertk.BlenderEmissiveGroups.copies", "0.24.0"),
    "BlenderEmissiveGroups.ensure_weight": ("blendertk.BlenderEmissiveGroups.set_emission", "0.24.0"),
    "BlenderEmissiveGroups.delete_weight": ("blendertk.BlenderEmissiveGroups.clear_emission_keys", "0.24.0"),
    "BlenderEmissiveGroups.sync_weight": ("blendertk.BlenderEmissiveGroups.set_emission", "0.24.0"),
    "BlenderEmissiveGroups.key_weight": ("blendertk.BlenderEmissiveGroups.key_emission", "0.24.0"),
    "BlenderEmissiveGroups.foreign_color_sets": ("blendertk.BlenderEmissiveGroups.remove_legacy", "0.24.0"),
    "BlenderEmissiveGroups.write_colors": ("blendertk.BlenderEmissiveGroups.remove_legacy", "0.24.0"),
    "BlenderEmissiveGroups.uv_triangles": ("blendertk.BlenderEmissiveGroups.remove_legacy", "0.24.0"),
    "BlenderEmissiveGroups.mask_path": ("blendertk.BlenderEmissiveGroups.remove_legacy", "0.24.0"),
    "BlenderEmissiveGroups.object_names": ("blendertk.BlenderEmissiveGroups.faces", "0.24.0"),
    "BlenderEmissiveGroups.face_count": ("blendertk.BlenderEmissiveGroups.material_faces", "0.24.0"),
    "BlenderEmissiveGroups.mesh": ("blendertk.BlenderEmissiveGroups.material", "0.24.0"),
    "BlenderEmissiveGroups.merge_stores": ("blendertk.BlenderEmissiveGroups.copies", "0.24.0"),
    "BlenderEmissiveGroups.discard_stores": ("blendertk.BlenderEmissiveGroups.remove_legacy", "0.24.0"),
    "BlenderEmissiveGroups.publish": ("pythontk.EmissiveGroupsModel.render_effect_materials", "0.24.0"),
    # The native GLB carries the lightmaps record and its files (2026-11-07):
    # one layout with the FBX route's, so nothing is wired into a material slot,
    # cloned, or stated in the retired block.
    "LightmapWebExport.CARRIERS": ("blendertk.LightmapWebExport.native_record", "0.24.0"),
    "LightmapWebExport.LIGHTMAP_IMAGE_MARKER": ("blendertk.LightmapWebExport.embed_media", "0.24.0"),
    "LightmapWebExport.wire_lightmaps": ("blendertk.LightmapWebExport.wired_for_export", "0.24.0"),
    "LightmapWebExport.unwire_lightmaps": ("blendertk.LightmapWebExport.wired_for_export", "0.24.0"),
    "LightmapWebExport.embed_probe": ("blendertk.LightmapWebExport.embed_media", "0.24.0"),
    # Retired aliases whose window closed (2026-11-26). The flat name
    # ``btk.convert_materials`` reaches the owner still.
    "EnvUtils.set_scene_source": ("blendertk.DataNodes.set_scene_source", "0.27.0"),
    "EnvUtils.twin_save_target": ("blendertk.DataNodes.twin_save_target", "0.27.0"),
    "EnvUtils.scene_source": ("blendertk.DataNodes.scene_source", "0.27.0"),
    "EnvUtils.scene_project_root": ("blendertk.DataNodes.scene_project_root", "0.27.0"),
    "EnvUtils.scene_workspace": ("blendertk.DataNodes.scene_workspace", "0.27.0"),
    "EnvUtils.scene_source_images_dir": ("blendertk.DataNodes.scene_source_images_dir", "0.27.0"),
    # An export takes an old shadow rig as it stands (2026-12-24).
    "ShadowRig.stage_v2_fade": ("removed: an old rig's fade keys ship beside the shadows record (blendertk.ShadowRig.unbake_planes clears them)", "0.34.0"),
    "ShadowRig.stage_preview_fade": ("removed: an old rig ships as it stands (blendertk.ShadowRig.rebuild moves its fade onto its material)", "0.34.0"),
    "ShadowRig.retire_v2_fade": ("blendertk.ShadowRig.unbake_planes", "0.34.0"),
    "ShadowRig.retire_preview_fade": ("blendertk.ShadowRig.rebuild", "0.34.0"),
    "FbxUtils.write_context": ("removed: no stager reads the write's context any more", "0.34.0"),
    # What an auto-instancing run finds is pythontk's, one for both hosts (2026-12-24).
    "core_utils.auto_instancer.InstanceCandidate": ("pythontk.core_utils.engines.instancing.auto_instancer.InstanceCandidate (obj is node)", "0.34.0"),
    "core_utils.auto_instancer.InstanceGroup": ("pythontk.core_utils.engines.instancing.auto_instancer.InstanceGroup", "0.34.0"),
    # The scene's source and project are its store's, inherited (2026-12-23).
    "set_scene_source": ("blendertk.DataNodes.set_scene_source", "0.34.0"),
    "twin_save_target": ("blendertk.DataNodes.twin_save_target", "0.34.0"),
    "scene_source": ("blendertk.DataNodes.scene_source", "0.34.0"),
    "scene_project_root": ("blendertk.DataNodes.scene_project_root", "0.34.0"),
    "scene_workspace": ("blendertk.DataNodes.scene_workspace", "0.34.0"),
    "scene_source_images_dir": ("blendertk.DataNodes.scene_source_images_dir", "0.34.0"),
    "MatUtils.update_materials": ("blendertk.MatConverter.convert_materials", "0.27.0"),
    # A record's key and version are its declaration's.
    "DataNodes.SHOT_METADATA": ("pythontk.SceneRecords.SHOTS.key", "0.27.0"),
    "DataNodes.FBX_TAKES": ("pythontk.SceneRecords.SHOTS (each shot's range rides its clip)", "0.27.0"),
    "ShadowRig.SHADOW_METADATA": ("pythontk.SceneRecords.SHADOWS.key", "0.27.0"),
    "LightmapBaker.LIGHTMAP_METADATA": ("pythontk.SceneRecords.LIGHTMAPS.key", "0.27.0"),
    "LightmapBaker.LIGHTMAP_METADATA_VERSION": ("pythontk.SceneRecords.LIGHTMAPS.version", "0.27.0"),
    "LightmapRecords.LIGHTMAP_METADATA": ("pythontk.SceneRecords.LIGHTMAPS.key", "0.27.0"),
    "LightmapRecords.LIGHTMAP_METADATA_VERSION": ("pythontk.SceneRecords.LIGHTMAPS.version", "0.27.0"),
    "LightmapWebExport.EXTRAS_KEY": ("pythontk.SceneRecords.LIGHTMAPS.key", "0.27.0"),
    "LightmapWebExport.MANIFEST_VERSION": ("pythontk.SceneRecords.LIGHTMAPS (a GLB carries the record as it stands)", "0.27.0"),
    "LightmapWebExport.build_manifest": ("blendertk.LightmapWebExport.native_record", "0.27.0"),
    # The table that held those two until their window closed.
    "HELD_UNTIL_0_25": ("blendertk.MOVED_NAMES (its rows moved there)", "0.27.0"),
    # The Lightmap Baker saves no Bake Set (2026-10-22).
    "LightmapBakeSet": ("blendertk.LightmapBaker (its Manage page selects and re-bakes each map's objects)", "0.27.0"),
    # Each effect is declared once, in pythontk's recipe (2026-11-28): the
    # channel it keys is ``EffectRecipe.channel_of`` (mirror of mayatk's).
    "RenderEffects.EFFECT_CHANNELS": ("pythontk.EffectRecipe.channel_of", "0.28.0"),
    # The Material Updater is the Material Converter (2026-12-12; mirror of
    # mayatk's row): the class, and its run's flat name.
    "MatUpdater": ("blendertk.MatConverter (update_materials is convert_materials)", "0.32.0"),
    "update_materials": ("blendertk.convert_materials", "0.32.0"),
    # A Maya scene comes in over FBX alone, which streams nothing (2026-12-15).
    "MayaSceneImport.import_stream_home": (
        "removed: an FBX's animation lands as keys, so no file is kept to stream it", "0.33.0"
    ),
    # The bakes a project keeps are the shared base's, one for both hosts (2026-12-16).
    "BAKE_CACHE_KIND": ("pythontk.ForeignSceneImport.BAKE_CACHE_KIND", "0.33.0"),
    "BAKE_SOURCE_SUFFIX": ("pythontk.ForeignSceneImport.BAKE_SOURCE_SUFFIX", "0.33.0"),
    # An FBX is read by Blender's compiled importer, which the patches of the
    # Python add-on do not reach (2026-12-15).
    "KEY_INTERPOLATION": (
        "blendertk.FbxUtils.import_fbx (Blender's compiled reader, its gaps filled from the file)",
        "0.33.0",
    ),
    "LIGHT_SHADOWS": (
        "blendertk.FbxUtils.import_fbx (Blender's compiled reader, its gaps filled from the file)",
        "0.33.0",
    ),
    "NODE_OFFSETS": (
        "blendertk.FbxUtils.import_fbx (Blender's compiled reader, its gaps filled from the file)",
        "0.33.0",
    ),
    "NODE_SETTINGS": (
        "blendertk.FbxUtils.import_fbx (Blender's compiled reader, its gaps filled from the file)",
        "0.33.0",
    ),
    "SIBLING_ARMATURES": (
        "blendertk.FbxUtils.import_fbx (Blender's compiled reader, its gaps filled from the file)",
        "0.33.0",
    ),
    "LightmapRecords.withheld": ("removed: a producer refuses its own record (pythontk.ExportContext.withhold)", "0.34.0"),
    "DataNodes.discard_if_empty": ("removed: a write makes no carrier in the scene", "0.34.0"),
}

bootstrap_package(
    globals(),
    include=DEFAULT_INCLUDE,
    moved=MOVED_NAMES,
)
