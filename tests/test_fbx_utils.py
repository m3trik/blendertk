"""blendertk FbxUtils feature test — export (selection / whole-scene) + import round-trip
(mirror of mayatk's ``env_utils.fbx_utils.FbxUtils``). ``export_selection_fbx`` selection-only
behavior is covered by ``test_bridges.py``; this exercises the import side + ``selection_only=False``.

Run: blender --background --factory-startup --python blendertk/tests/test_fbx_utils.py
"""

import math
import os
import struct
import sys
import tempfile
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
MONO = os.path.dirname(REPO)
for p in (REPO, os.path.join(MONO, "pythontk")):
    if p not in sys.path:
        sys.path.insert(0, p)

import pythontk as ptk  # noqa: E402 -- after the sibling paths above

lines = []


def check(name, cond, detail=""):
    lines.append(
        f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail else ''}"
    )


try:
    import bpy
    import blendertk as btk
    from blendertk.env_utils.fbx_utils import FbxUtils

    check("btk.FbxUtils resolves from env_utils.fbx_utils", btk.FbxUtils is FbxUtils)

    def reset():
        bpy.ops.object.select_all(action="DESELECT")
        for o in list(bpy.data.objects):
            bpy.data.objects.remove(o, do_unlink=True)

    tmp = tempfile.mkdtemp(prefix="btk_fbx_")

    # ---- an authoring publish whose record JSON cannot carry ----------------
    # Each tool's publish returned its record's text, which encodes again: the
    # commit had refused the non-finite number, said it and left the carrier as
    # stored, and the tool then raised it out of the bake or edit that published.
    # It answers what the commit stored now: nothing (2026-12-09).
    import json as _json
    from unittest import mock as _mock

    from blendertk.light_utils.lightmap_baker.lightmap_records import LightmapRecords
    from blendertk.mat_utils.render_opacity.render_effects import RenderEffects
    from blendertk.node_utils.data_nodes import DataNodes
    from blendertk.rig_utils.articulated_rig._articulated_rig import ArticulatedRig
    from blendertk.rig_utils.shadow_rig._shadow_rig import ShadowRig

    reset()
    for _spec, _tool, _producer in (
        (ptk.SceneRecords.LIGHTMAPS, LightmapRecords, "_record"),
        (ptk.SceneRecords.VISIBILITY, RenderEffects, "export_record"),
        (ptk.SceneRecords.ARTICULATION, ArticulatedRig, "export_record"),
        (ptk.SceneRecords.SHADOWS, ShadowRig, "export_record"),
    ):
        _stored = _json.dumps({"version": _spec.version})
        _spec.write_text(DataNodes, _stored)
        _nan = ptk.Record(_spec, {"version": _spec.version, "value": float("nan")})
        try:
            with _mock.patch.object(
                _tool, _producer, classmethod(lambda cls, *a, _r=_nan, **k: _r)
            ):
                _got, _raised = _tool.refresh_export_metadata(), None
        except Exception as _error:  # noqa: BLE001 -- the defect under test
            _got, _raised = None, _error
        finally:
            FbxUtils.disable_export_producer(_spec)
        check(
            f"{_tool.__name__}: a record JSON cannot carry publishes nothing, left as stored",
            _raised is None and _got is None and _spec.read_text(DataNodes) == _stored,
            f"raised={_raised!r} got={_got!r} stored={_spec.read_text(DataNodes)!r}",
        )
        _spec.write_text(DataNodes, None)
    reset()

    # ---- FbxUtils.export(objects=...) + import round-trip -------------------
    reset()
    bpy.ops.mesh.primitive_cube_add()
    cube = bpy.context.active_object
    cube.name = "ExportCube"

    out = os.path.join(tmp, "rt.fbx")
    written = FbxUtils.export(filepath=out, objects=[cube])
    check(
        "FbxUtils.export writes the file",
        written == out and os.path.isfile(out) and os.path.getsize(out) > 0,
    )
    # No path: a fresh ptk.TempArtifacts folder per write, never a fixed
    # <system temp>/<stem>_bridge.fbx two writes (or two files) share.
    import pythontk as _ptk

    first = FbxUtils.export(objects=[cube])
    second = FbxUtils.export(objects=[cube])
    _root = os.path.normcase(os.path.realpath(_ptk.TempArtifacts.root()))
    check(
        "a default FBX export is a fresh temp artifact named for the file",
        all(
            os.path.normcase(os.path.realpath(p)).startswith(_root)
            and os.path.basename(p) == "untitled_bridge.fbx"
            and os.path.isfile(p)
            for p in (first, second)
        )
        and os.path.dirname(first) != os.path.dirname(second),
        f"{first} / {second}",
    )

    reset()
    check("scene cleared before import", len(bpy.data.objects) == 0)
    created = FbxUtils.import_fbx(out)
    check(
        "import_fbx returns the created objects",
        len(created) >= 1,
        f"{[o.name for o in created]}",
    )
    check(
        "import_fbx actually adds a mesh to the scene",
        any(o.type == "MESH" for o in bpy.data.objects),
    )

    # ---- .fbx auto-append + parent-dir creation -----------------------------
    reset()
    bpy.ops.mesh.primitive_cube_add()
    nested = os.path.join(tmp, "sub", "dir", "noext")  # no extension, missing dirs
    w2 = FbxUtils.export(filepath=nested, objects=[bpy.context.active_object])
    check(
        "export appends .fbx and creates parent dirs",
        w2 == nested + ".fbx" and os.path.isfile(nested + ".fbx"),
    )

    # ---- selection_only=False exports the whole scene -----------------------
    reset()
    bpy.ops.mesh.primitive_cube_add(location=(0, 0, 0))
    bpy.ops.mesh.primitive_cube_add(location=(5, 0, 0))
    bpy.ops.object.select_all(action="DESELECT")  # nothing selected
    all_out = os.path.join(tmp, "all.fbx")
    written_all = FbxUtils.export(filepath=all_out, selection_only=False)
    check(
        "export(selection_only=False) ignores selection + writes",
        written_all == all_out and os.path.isfile(all_out),
    )
    reset()
    created_all = FbxUtils.import_fbx(all_out)
    check(
        "whole-scene export round-trips both meshes",
        sum(1 for o in created_all if o.type == "MESH") == 2,
        f"{[o.name for o in created_all]}",
    )

    # ---- the default export set preserves PARENTING -------------------------
    # Regression: ``_EXPORT_DEFAULTS`` pinned ``object_types={"MESH"}``, and Blender's FBX
    # exporter drops every excluded type and RE-ROOTS its children — so every bridge
    # hand-off (Maya / Unity) arrived with the scene graph flattened to parentless meshes.
    reset()
    grp = bpy.data.objects.new("HierGrp", None)  # EMPTY == Maya group
    sub = bpy.data.objects.new("HierSub", None)
    for empty in (grp, sub):
        bpy.context.scene.collection.objects.link(empty)
    sub.parent = grp
    bpy.ops.mesh.primitive_cube_add()
    leaf = bpy.context.active_object
    leaf.name = "HierLeaf"
    leaf.parent = sub

    hier_out = os.path.join(tmp, "hierarchy.fbx")
    FbxUtils.export(filepath=hier_out, objects=[grp, sub, leaf])
    reset()
    FbxUtils.import_fbx(hier_out)
    parents = {o.name: (o.parent.name if o.parent else None) for o in bpy.data.objects}
    check(
        "default export set carries the Empties (hierarchy) through the round trip",
        parents.get("HierLeaf") == "HierSub" and parents.get("HierSub") == "HierGrp",
        f"{parents}",
    )

    # The DCC hand-off (Maya + Unity bridges) widens that set: an armature dropped from a
    # bridge FBX is silent skin loss on the far side (mirror of mayatk's FBXExportSkins).
    # Driven through the mixin's real producer, not just its option dict — the set has to
    # survive ``export_scene.fbx``'s enum validation AND carry the hierarchy.
    from blendertk.env_utils.handoff_export import BlenderExportMixin

    handoff_types = BlenderExportMixin()._fbx_options({}).get("object_types", set())
    check(
        "BlenderExportMixin hand-off options carry EMPTY + ARMATURE",
        {"EMPTY", "ARMATURE"} <= set(handoff_types),
        f"{sorted(handoff_types)}",
    )

    reset()
    rig_grp = bpy.data.objects.new("RigGrp", None)
    bpy.context.scene.collection.objects.link(rig_grp)
    bpy.ops.object.armature_add()
    arm = bpy.context.active_object
    arm.name = "RigArm"
    arm.parent = rig_grp
    bpy.ops.mesh.primitive_cube_add()
    skinned = bpy.context.active_object
    skinned.name = "RigMesh"
    skinned.parent = arm

    handoff_out = os.path.join(tmp, "handoff.fbx")
    BlenderExportMixin()._export_fbx(
        [rig_grp, arm, skinned], handoff_out, {"EMBED_TEXTURES": False}
    )
    reset()
    FbxUtils.import_fbx(handoff_out)
    kinds = {o.name: o.type for o in bpy.data.objects}
    hier = {o.name: (o.parent.name if o.parent else None) for o in bpy.data.objects}
    check(
        "hand-off export carries the armature and its hierarchy",
        "ARMATURE" in kinds.values()
        and hier.get("RigArm") == "RigGrp"
        and hier.get("RigMesh") == "RigArm",
        f"{kinds} {hier}",
    )

    # ---- the data_export carrier: opt-in, and both halves of the opt-in ------
    # A bridge whose consumer READS in-band metadata (the WebXR preview, whose GLB
    # conversion binds ``lightmaps``) has to ship the carrier Empty AND the
    # custom properties on it -- Blender's exporter drops custom props by default, so
    # half the switch would ship a named Empty carrying nothing.
    reset()
    from blendertk.node_utils.data_nodes import DataNodes
    from blendertk.env_utils.webxr_preview import WebXrPreview

    check(
        "hand-off bridges do not ship the carrier by default",
        BlenderExportMixin().include_data_export is False,
    )
    check("WebXrPreview opts in", WebXrPreview().include_data_export is True)

    # The options that make the carrier readable are forced where it is APPENDED, not
    # declared in _fbx_options -- a subclass overriding that method wholesale
    # must not be able to ship a carrier holding nothing. Driven through a
    # stubbed exporter so it pins the real call.
    _seen_opts = {}

    class _CarrierProbe(WebXrPreview):
        def _fbx_options(self, params):  # a hostile override: neither half present
            # `object_types` deliberately a BARE STRING -- the preset-sourced shape
            # that set("MESH") explodes into {'M','E','S','H'}. Pins that the carrier
            # union goes through the shared coercion.
            return dict(object_types="MESH", use_custom_props=False)

    _real_export = btk.FbxUtils.export_selection_fbx
    try:
        btk.FbxUtils.export_selection_fbx = lambda filepath=None, objects=None, **o: (
            _seen_opts.update(o) or filepath
        )
        _CarrierProbe()._export_fbx([], os.path.join(tmp, "probe.fbx"), {})
    finally:
        btk.FbxUtils.export_selection_fbx = _real_export
    check(
        "no carrier in the scene -> a hostile override is left alone",
        _seen_opts.get("use_custom_props") is False
        and _seen_opts.get("object_types") == "MESH",
        f"{_seen_opts}",
    )

    check(
        "no carrier in the scene -> nothing added, and none invented",
        WebXrPreview()._data_export_carrier() == []
        and DataNodes.get_export_node(create=False) is None,
    )

    DataNodes.write(ptk.Scope.DELIVERABLE, "lightmaps", '{"version": 1}')
    bpy.ops.mesh.primitive_cube_add()
    lit = bpy.context.active_object
    lit.name = "LitMesh"

    _seen_opts.clear()
    _real_export = btk.FbxUtils.export_selection_fbx
    try:
        btk.FbxUtils.export_selection_fbx = lambda filepath=None, objects=None, **o: (
            _seen_opts.update(o) or filepath
        )
        _CarrierProbe()._export_fbx([lit], os.path.join(tmp, "probe2.fbx"), {})
    finally:
        btk.FbxUtils.export_selection_fbx = _real_export
    check(
        "carrier shipped -> the options it needs are forced past the override",
        _seen_opts.get("use_custom_props") is True
        and _seen_opts.get("object_types") == {"MESH", "EMPTY"},
        f"{_seen_opts}",
    )

    carrier_out = os.path.join(tmp, "carrier.fbx")
    WebXrPreview()._export_fbx([lit], carrier_out, {"EMBED_TEXTURES": False})
    reset()
    FbxUtils.import_fbx(carrier_out, use_custom_props=True)
    shipped = bpy.data.objects.get(DataNodes.EXPORT)
    check(
        "the WebXR preview export round-trips the manifest on the carrier",
        shipped is not None and shipped.get("lightmaps") == '{"version": 1}',
        f"{shipped and dict(shipped.items())}",
    )

    # ---- a hand-off states what it ships (mirror of mayatk's) ----------------
    # Its context is scoped to the objects it sends, as the Scene Exporter's
    # is: a send of one of two shaded meshes states that mesh's material alone,
    # and the scene keeps its own records -- the materials record, the
    # write's alone, cleared after it. Added: 2026-10-20
    reset()
    from blendertk.mat_utils._mat_utils import MatUtils as _HoMatUtils

    def _ho_shaded(name):
        bpy.ops.mesh.primitive_cube_add()
        obj = bpy.context.active_object
        obj.name = name
        mat = bpy.data.materials.new(f"{name}_mat")
        _HoMatUtils.get_node_tree(mat, create=True)
        obj.data.materials.append(mat)
        return obj, mat

    _ho_sent, _ho_sent_mat = _ho_shaded("HoSent")
    _ho_kept, _ho_kept_mat = _ho_shaded("HoKept")
    _ho_stated = {}

    def _ho_capture(filepath=None, objects=None, **_opts):
        _ho_stated["record"] = ptk.SceneRecords.MATERIALS.load(DataNodes)
        return filepath

    _real_export = btk.FbxUtils.export_selection_fbx
    try:
        btk.FbxUtils.export_selection_fbx = _ho_capture
        WebXrPreview()._export_fbx([_ho_sent], os.path.join(tmp, "subset.fbx"), {})
    finally:
        btk.FbxUtils.export_selection_fbx = _real_export
    _ho_names = {
        m.get("name")
        for m in (_ho_stated.get("record") or {}).get("materials", [])
    }
    check(
        "a hand-off of a subset states only that subset's materials",
        _ho_sent_mat.name in _ho_names and _ho_kept_mat.name not in _ho_names,
        f"{sorted(_ho_names)}",
    )
    check(
        "...and the scene keeps its own records: the write's materials cleared",
        ptk.SceneRecords.MATERIALS.load(DataNodes) is None,
    )

    # ---- the start camera: the page's views start through it ----------------
    # The page opens its views through the scene's `user_pos` camera and stands a
    # headset under it -- so the preview lets cameras through its FBX (the hand-off
    # default keeps them out), and a push joins the start camera to whatever its
    # scope chose. Mirror of mayatk's check.
    reset()
    preview = WebXrPreview()
    types = preview._fbx_options({})["object_types"]
    check(
        "the preview's FBX lets cameras through, keeping the hand-off's types",
        types >= {"MESH", "EMPTY", "ARMATURE", "OTHER", "CAMERA"},
        f"{types}",
    )
    check("no start camera -> none found", preview._start_node("user_pos") is None)
    bpy.ops.mesh.primitive_cube_add()
    start_mesh = bpy.context.active_object
    start_mesh.name = "StartMesh"
    start = bpy.data.objects.new("user_pos", bpy.data.cameras.new("user_pos"))
    check(
        "an object no scene links is not the start",
        preview._start_node("user_pos") is None,
    )
    bpy.context.scene.collection.objects.link(start)
    check("the scene's user_pos is the start", preview._start_node("user_pos") == start)
    _sent = []
    preview.send = lambda objects, **kwargs: _sent.append(list(objects))
    preview.push(objects=[start_mesh])
    preview.push(objects=[])
    check(
        "a push ships the start camera it was not given; an empty one stays empty",
        _sent == [[start_mesh, start], []],
        f"{_sent}",
    )
    start_out = os.path.join(tmp, "start.fbx")
    WebXrPreview()._export_fbx(
        [start_mesh, start], start_out, {"EMBED_TEXTURES": False}
    )
    reset()
    FbxUtils.import_fbx(start_out)
    arrived = bpy.data.objects.get("user_pos")
    check(
        "the start camera survives the preview's FBX",
        arrived is not None and arrived.type == "CAMERA",
        f"{arrived and arrived.type}",
    )

    # The materials strip copies what it clears, and only that: a camera has no
    # slots, and its copy would ship as `user_pos.001` -- found by nothing.
    reset()
    bpy.ops.mesh.primitive_cube_add()
    strip_mesh = bpy.context.active_object
    strip_mesh.name = "StripMesh"
    strip_cam = bpy.data.objects.new("user_pos", bpy.data.cameras.new("user_pos"))
    bpy.context.scene.collection.objects.link(strip_cam)
    strip_out = os.path.join(tmp, "strip.fbx")
    WebXrPreview()._export_fbx(
        [strip_mesh, strip_cam],
        strip_out,
        {"EMBED_TEXTURES": False, "INCLUDE_MATERIALS": False},
    )
    reset()
    FbxUtils.import_fbx(strip_out)
    names = sorted(o.name for o in bpy.data.objects)
    check(
        "a materials strip ships the start camera as itself, under its own name",
        "user_pos" in names and bpy.data.objects["user_pos"].type == "CAMERA",
        f"{names}",
    )

    # ---- declared takes reach ANY animated hand-off, not just the exporter ----
    # Mirror of mayatk's check of the same contract. The take split lived only in
    # the Scene Exporter's task, so a preview push of a shot-carrying scene came
    # back with one whole-timeline take -- two writers of the same deliverable
    # disagreeing about whether shots survive. Armed takes are sticky, so the
    # reset matters as much as the arm: left armed they would split the next
    # export nobody asked to split. The take is declared the way a scene
    # declares it: a shot in the store, which the send's own refresh
    # publishes (the shots record is DERIVED: the store is its authority).
    # A live object to send: every reset above removed ``lit``, and a send now
    # reads what it ships (its records are scoped to it).
    bpy.ops.mesh.primitive_cube_add()
    takes_mesh = bpy.context.active_object
    takes_mesh.name = "TakesMesh"
    from blendertk.anim_utils.shots._shots import ShotStore as _TakesStore

    _TakesStore.clear_active()
    _takes_store = _TakesStore.active()
    _takes_store.shots = []
    _takes_store.define_shot("Shot_1", 1, 10, objects=[takes_mesh.name])
    for include_animation, expect_armed in ((True, 1), (False, 0)):
        _armed = {}
        _real_export = btk.FbxUtils.export_selection_fbx
        try:
            btk.FbxUtils.export_selection_fbx = (
                lambda filepath=None, objects=None, **o: (
                    _armed.update(during=btk.FbxUtils._pending_takes) or filepath
                )
            )
            WebXrPreview()._export_fbx(
                [takes_mesh],
                os.path.join(tmp, "takes.fbx"),
                {"INCLUDE_ANIMATION": include_animation},
            )
        finally:
            btk.FbxUtils.export_selection_fbx = _real_export
        during = _armed.get("during") or []
        check(
            f"INCLUDE_ANIMATION={include_animation} -> "
            f"{expect_armed} take(s) armed during the write",
            len(during) == expect_armed,
            f"{during}",
        )
        check(
            f"INCLUDE_ANIMATION={include_animation} -> takes cleared afterwards",
            not btk.FbxUtils._pending_takes,
            f"{btk.FbxUtils._pending_takes}",
        )
    ptk.SceneRecords.SHOTS.clear(DataNodes)
    ptk.SceneRecords.SHOT_STORE.clear(DataNodes)
    _TakesStore.clear_active()

    # ---- the producer table: every row a declared record, every row importable ----
    _specs = ptk.SceneRecords.check_producers(FbxUtils.PRODUCERS)
    check(
        "every PRODUCERS row is a declared deliverable record and imports",
        len(_specs) == len(FbxUtils.PRODUCERS)
        and set(FbxUtils.producers()) == set(FbxUtils.PRODUCERS),
        str(sorted(s.key for s in FbxUtils.PRODUCERS)),
    )
    # A misspelt row warns (mirror of mayatk's ``_resolve_row``): producers()
    # swallowed it at debug level and stagers() resolved it to None, so a typo
    # in a row dropped that record from every export, or left a stager
    # staged, with no word. A None column is declared: quiet. Added: 2026-10-24
    import logging as _rr_logging
    from unittest import mock as _rr_mock

    class _RowLog(_rr_logging.Handler):
        def __init__(self):
            super().__init__(_rr_logging.WARNING)
            self.messages = []

        def emit(self, record):
            self.messages.append(record.getMessage())

    _rr_log = _rr_logging.getLogger("blendertk.env_utils.fbx_utils")
    _rr_handler = _RowLog()
    _rr_log.addHandler(_rr_handler)
    try:
        _row = FbxUtils.PRODUCERS[ptk.SceneRecords.MATERIALS]
        with _rr_mock.patch.dict(
            FbxUtils.PRODUCERS,
            {ptk.SceneRecords.MATERIALS: (_row[0], _row[1], "export_recrd")},
        ):
            _typo_producers = FbxUtils.producers([ptk.SceneRecords.MATERIALS])
        _stage_row = FbxUtils.STAGERS["shadow_v2_fade"]
        with _rr_mock.patch.dict(
            FbxUtils.STAGERS,
            {
                "probe_typo": (*_stage_row[:3], "finsh_export"),
                "probe_one_way": (*_stage_row[:3], None),
            },
        ):
            _typo_stagers = FbxUtils.stagers(["probe_typo", "probe_one_way"])
    finally:
        _rr_log.removeHandler(_rr_handler)
    check(
        "a misspelt producer or stager method warns rather than vanishing",
        not _typo_producers
        and _typo_stagers["probe_typo"][1] is None
        and any("export_recrd" in m for m in _rr_handler.messages)
        and any("finsh_export" in m for m in _rr_handler.messages),
        _rr_handler.messages,
    )
    check(
        "...and a declared empty column resolves quietly",
        callable(_typo_stagers["probe_one_way"][0])
        and _typo_stagers["probe_one_way"][1] is None
        and len(_rr_handler.messages) == 2,
        _rr_handler.messages,
    )
    # ---- data_internal must never ride a hand-off -----------------------------
    # Structural for a current file: Maya's is a network node, and Blender's
    # private records live in a scene ID property group, not on an object. A
    # file saved before 2026-09-18 keeps them on a ``data_internal`` Empty until
    # its first private write folds them in, so the closure drops that by name.
    reset()
    DataNodes.write(ptk.Scope.PRIVATE, "smart_bake_sessions", "[]")
    bpy.ops.mesh.primitive_cube_add()
    _mesh = bpy.context.active_object
    _mesh.name = "HandoffMesh"
    _legacy = bpy.data.objects.new(DataNodes.INTERNAL, None)  # an unfolded file's
    bpy.context.scene.collection.objects.link(_legacy)
    _legacy[ptk.SceneRecords.EMISSIVE_REGISTRY.key] = "{}"
    _closure = BlenderExportMixin()._hierarchy_closure(list(bpy.context.scene.objects))
    _names = {o.name for o in _closure}
    check(
        "hierarchy closure drops data_internal (whole-scene send)",
        "HandoffMesh" in _names and DataNodes.INTERNAL not in _names,
        f"{_names}",
    )

    # ---- Scene Exporter contract: the exact kwargs the tentacle slot passes -
    # (object_types set incl. CAMERA/LIGHT/ARMATURE, use_tspace, embed/path_mode).
    reset()
    bpy.ops.mesh.primitive_cube_add()
    bpy.ops.object.camera_add(location=(7, 0, 0))
    bpy.ops.object.light_add(type="POINT", location=(0, 7, 0))
    exp_out = os.path.join(tmp, "exporter.fbx")
    written_exp = FbxUtils.export(
        filepath=exp_out,
        selection_only=False,
        object_types={"MESH", "EMPTY", "OTHER", "CAMERA", "LIGHT", "ARMATURE"},
        use_tspace=True,
        path_mode="COPY",
        embed_textures=True,
    )
    check(
        "Scene Exporter kwargs export writes the file",
        written_exp == exp_out
        and os.path.isfile(exp_out)
        and os.path.getsize(exp_out) > 0,
    )
    # A delivered FBX states its lights: read back through FbxUtils, the light and
    # the mesh beside it arrive, then go again so
    # the GLB below writes the scene the export wrote.
    try:
        arrived = FbxUtils.import_fbx(exp_out)
        said = sorted(o.type for o in arrived)
    except Exception as error:  # an importer that refuses a light imports nothing
        arrived, said = [], str(error)[-300:]
    check(
        "an FBX holding a light imports through FbxUtils, the mesh beside it too",
        {"LIGHT", "MESH"} <= {o.type for o in arrived},
        said,
    )
    bpy.data.batch_remove(arrived)

    # ---- GLB sidecar: the slot's 'Also Export GLB' native glTF call ---------
    glb_out = os.path.join(tmp, "exporter.glb")
    bpy.ops.export_scene.gltf(
        filepath=glb_out,
        export_format="GLB",
        use_selection=False,
        export_cameras=True,
        export_lights=True,
    )
    check(
        "GLB sidecar (export_scene.gltf) writes the file",
        os.path.isfile(glb_out) and os.path.getsize(glb_out) > 0,
    )

    # ---- import_fbx missing file -> FileNotFoundError -----------------------
    try:
        FbxUtils.import_fbx(os.path.join(tmp, "does_not_exist.fbx"))
        check("import_fbx missing file -> FileNotFoundError", False)
    except FileNotFoundError:
        check("import_fbx missing file -> FileNotFoundError", True)

    # ---- animation takes: armed state -> post-write AnimStack splitting -----
    # Mirror of mayatk's apply_takes/apply_takes_from_node/reset_takes. The
    # write's single baked scene-range stack is split into one windowed stack
    # per take (fbx_utils module docstring documents why Blender's own
    # multi-stack modes can't be used: they null active actions and emit one
    # stack per strip/action, so every OTHER object freezes inside a take).
    def reset_anim():  # reset() leaves zero-user action datablocks behind
        reset()
        for a in list(bpy.data.actions):
            bpy.data.actions.remove(a)

    reset_anim()
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, 30
    bpy.ops.mesh.primitive_cube_add()
    tk_cube = bpy.context.active_object
    tk_cube.name = "TakesCube"
    for frame, x in ((1, 0.0), (10, 10.0), (20, 10.0), (30, 0.0)):
        tk_cube.location.x = x
        tk_cube.keyframe_insert("location", frame=frame)
    bpy.ops.mesh.primitive_uv_sphere_add()
    tk_ball = bpy.context.active_object
    tk_ball.name = "TakesBall"
    for frame, z in ((1, 0.0), (30, 6.0)):
        # Sideways too: the stock importer drops the keys of a node moved up alone.
        tk_ball.location.x, tk_ball.location.z = z, z
        tk_ball.keyframe_insert("location", frame=frame)

    n_armed = FbxUtils.apply_takes(
        [{"name": "shotA", "start": 1, "end": 10}, ("shotB", 20, 30)]
    )
    check(
        "apply_takes arms both dict- and tuple-shaped defs",
        n_armed == 2
        and FbxUtils._pending_takes == [("shotA", 1, 10), ("shotB", 20, 30)],
        f"{FbxUtils._pending_takes}",
    )

    takes_out = os.path.join(tmp, "takes.fbx")
    FbxUtils.export(filepath=takes_out, objects=[tk_cube, tk_ball], bake_anim=True)
    check(
        "armed state is sticky through the write (Maya-parity; reset is the caller's)",
        FbxUtils._pending_takes is not None,
    )
    FbxUtils.reset_takes()
    check("reset_takes clears the armed state", FbxUtils._pending_takes is None)

    reset_anim()
    # The stock importer is the oracle of what the file holds: it makes an
    # action per take, a slot in it per object. import_fbx plays only the
    # covering take.
    bpy.ops.wm.fbx_import(filepath=takes_out, anim_offset=0.0)

    def action_fcurves(act, owner=None):  # Blender 5.1 slotted-action walk
        layers = getattr(act, "layers", None)
        if not layers:
            yield from getattr(act, "fcurves", None) or ()
            return
        for layer in layers:
            for strip in layer.strips:
                for cb in strip.channelbags:
                    if owner is None or cb.slot.name_display == owner:
                        yield from cb.fcurves

    # One take per shot REPLACES the whole-timeline stack (2026-11-05): a
    # file of shots carries no take no shot names, in Blender's split as in
    # Maya's once its Take 001 is dropped.
    take_actions = sorted(a.name for a in bpy.data.actions)
    check(
        "the FBX ships one AnimStack per declared take and no whole timeline",
        take_actions == ["shotA", "shotB"],
        f"{take_actions}",
    )
    _takes_file = ptk.FbxFile.load(takes_out, raw_payloads=False)
    _windows = {
        name: tuple(round(t * scene.render.fps) for t in span)
        for name, span in _takes_file.take_windows().items()
    }
    check(
        "each take is named after its shot and declares its range "
        "(FbxFile.take_names / take_windows)",
        _takes_file.take_names() == ["shotA", "shotB"]
        and _windows == {"shotA": (1, 10), "shotB": (20, 30)},
        f"{_takes_file.take_names()} {_windows}",
    )

    def x_extent(owner, take):
        act = bpy.data.actions.get(take)
        for fc in action_fcurves(act, owner) if act else ():
            if fc.data_path == "location" and fc.array_index == 0:
                vals = [k.co[1] for k in fc.keyframe_points]
                return (min(vals), max(vals)) if vals else None
        return None

    def z_extent(owner, take):
        act = bpy.data.actions.get(take)
        for fc in action_fcurves(act, owner) if act else ():
            if fc.data_path == "location" and fc.array_index == 2:
                vals = [k.co[1] for k in fc.keyframe_points]
                return (min(vals), max(vals)) if vals else None
        return None

    xa = x_extent("TakesCube", "shotA")
    xb = x_extent("TakesCube", "shotB")
    check(
        "cube's motion is windowed per take (0->10 in shotA, back down in shotB)",
        xa is not None
        and abs(xa[0]) < 0.01
        and abs(xa[1] - 10.0) < 0.01
        and xb is not None
        and abs(xb[0]) < 0.01
        and abs(xb[1] - 10.0) < 0.01,
        f"shotA={xa} shotB={xb}",
    )
    # THE multi-object guarantee (what NLA-strip takes cannot do): the second
    # object keeps moving inside both takes, values continuous with its curve.
    za = z_extent("TakesBall", "shotA")
    zb = z_extent("TakesBall", "shotB")
    check(
        "second object animates inside BOTH takes (no frozen bystanders)",
        za is not None
        and za[1] > 0.5
        and zb is not None
        and zb[0] > 3.5
        and abs(zb[1] - 6.0) < 0.01,
        f"shotA={za} shotB={zb}",
    )

    # ---- no takes armed: still ONE scene-range take (2026-09-19) -------------
    # Blender's operator defaults turn both multi-stack modes ON, and either
    # one writes a start-zeroed take per action INSTEAD of the scene-range take
    # -- so a caller passing only bake_anim=True got a file whose takes matched
    # neither the scene clock nor the data_export carrier's clip span (seeded
    # from the scene range). Every animated write is one scene-range take now;
    # an explicit request for the per-action modes is overridden, and said.
    from unittest import mock as _mock

    from blendertk.env_utils import fbx_utils as _fbx_module

    def written_takes(**opts):
        """``{take: [action frame spans]}`` for what the write shipped."""
        reset_anim()
        scene.frame_start, scene.frame_end = 1, 30
        bpy.ops.mesh.primitive_cube_add()
        early = bpy.context.active_object
        early.name = "EarlyCube"
        for frame, x in ((5, 0.0), (15, 4.0)):
            early.location.x = x
            early.keyframe_insert("location", frame=frame)
        bpy.ops.mesh.primitive_uv_sphere_add()
        late = bpy.context.active_object
        late.name = "LateBall"
        for frame, z in ((20, 0.0), (30, 3.0)):
            late.location.z = z
            late.keyframe_insert("location", frame=frame)
        out = os.path.join(tmp, "no_takes.fbx")
        FbxUtils.export(filepath=out, objects=[early, late], bake_anim=True, **opts)
        reset_anim()
        FbxUtils.import_fbx(out)
        takes = {}
        for act in bpy.data.actions:
            take = act.name.split("|", 1)[-1]
            takes.setdefault(take, []).append(
                round(act.frame_range[1] - act.frame_range[0])
            )
        return takes

    bare = written_takes()
    check(
        "no takes armed: the write is ONE take spanning the scene range",
        len(bare) == 1 and all(span == 29 for spans in bare.values() for span in spans),
        f"{bare}",
    )
    with _mock.patch.object(_fbx_module.logger, "warning") as warned:
        asked = written_takes(bake_anim_use_all_actions=True)
    check(
        "an explicit per-action request is overridden, and said",
        len(asked) == 1
        and any("bake_anim_use_all_actions" in str(c) for c in warned.call_args_list),
        f"{asked} warnings={warned.call_args_list}",
    )
    reset_anim()

    # ---- apply_takes_from_node arms the takes the shot store declares --------
    # One per shot, spanning its range (ptk.ShotStore.declared_takes): the
    # record publishes no frames, so neither its clips nor a retired
    # fbx_takes list arms anything (2026-11-05).
    from blendertk.anim_utils.shots._shots import ShotStore as _ArmStore

    reset()
    _ArmStore.clear_active()
    _ArmStore.active().shots = []
    check(
        "apply_takes_from_node -> 0 with no shot in the store",
        FbxUtils.apply_takes_from_node() == 0,
    )
    _ArmStore.active().define_shot("intro", 1, 12)
    n_node = FbxUtils.apply_takes_from_node()
    check(
        "apply_takes_from_node arms the store's shots, one take each",
        n_node == 1 and FbxUtils._pending_takes == [("intro", 1, 12)],
        f"{FbxUtils._pending_takes}",
    )
    FbxUtils.reset_takes()
    import json as _takes_json

    for _sid in [s.shot_id for s in list(_ArmStore.active().shots)]:
        _ArmStore.active().remove_shot(_sid)
    ptk.SceneRecords.SHOTS.save(DataNodes, {"shots": [{"clip": "intro"}]})
    _list = _takes_json.dumps([{"name": "intro", "start": 2, "end": 14}])
    DataNodes.write(ptk.Scope.DELIVERABLE, "fbx_takes", _list)
    check(
        "the record's clips arm nothing, and a retired fbx_takes is not read",
        FbxUtils.apply_takes_from_node() == 0 and not FbxUtils._pending_takes,
        f"{FbxUtils._pending_takes}",
    )
    _ArmStore.clear_active()
    # An explicit attr reads the JSON take list it names; a node alone names none.
    DataNodes.write(ptk.Scope.DELIVERABLE, "btk_takes", _list)
    check(
        "an explicit attr arms the take list it names",
        FbxUtils.apply_takes_from_node(attr="btk_takes") == 1
        and FbxUtils._pending_takes == [("intro", 2, 14)],
        f"{FbxUtils._pending_takes}",
    )
    FbxUtils.reset_takes()
    # ...and says so: a node alone read the retired fbx_takes list before
    # 2026-10-20, so a silent 0 on that public signature hid the change
    # (CODE_STANDARD §8). Added: 2026-10-24
    from unittest import mock as _takes_mock

    with _takes_mock.patch.object(_fbx_module.logger, "warning") as _takes_warned:
        _alone = FbxUtils.apply_takes_from_node(node=DataNodes.EXPORT)
    check(
        "...and a node alone names no list, arms nothing, and warns why",
        _alone == 0
        and _takes_warned.called
        and "attr=" in str(_takes_warned.call_args),
        str(_takes_warned.call_args),
    )
    FbxUtils.reset_takes()
    ptk.SceneRecords.SHOTS.clear(DataNodes)
    for _key in ("fbx_takes", "btk_takes"):
        DataNodes.remove(ptk.Scope.DELIVERABLE, _key)

    # ---- armed takes + a write with no baked animation: file left as written -
    reset_anim()
    bpy.ops.mesh.primitive_cube_add()
    static = bpy.context.active_object
    FbxUtils.apply_takes([("ghost", 1, 10)])
    static_out = os.path.join(tmp, "takes_static.fbx")
    FbxUtils.export(filepath=static_out, objects=[static])  # bake_anim defaults False
    FbxUtils.reset_takes()
    reset_anim()
    created_static = FbxUtils.import_fbx(static_out)
    check(
        "no-anim write with armed takes stays a valid single-mesh FBX (warned, not broken)",
        any(o.type == "MESH" for o in created_static) and not bpy.data.actions,
        f"{[o.name for o in created_static]} actions={[a.name for a in bpy.data.actions]}",
    )

    # ---- a bracket that fails to OPEN finishes what it staged ---------------
    from unittest import mock

    ran = []
    FbxUtils.register_export_stager(
        "probe",
        prepare=lambda: ran.append("prepare"),
        finish=lambda: ran.append("finish"),
    )
    raised = False
    try:
        with mock.patch.object(FbxUtils, "publish", side_effect=RuntimeError("x")):
            FbxUtils.begin_export(FbxUtils.export_context(), stagers=())
    except RuntimeError:
        raised = True
    finally:
        FbxUtils.unregister_export_stager("probe")
    check(
        "a bracket whose publish raises finishes its stagers, depth restored",
        raised and ran == ["prepare", "finish"] and FbxUtils._export_depth == 0,
        f"raised={raised} ran={ran} depth={FbxUtils._export_depth}",
    )

    # ---- a take named like the scene's stack: the one take of that name -------
    # The scene-range stack is named after the scene and is replaced by the
    # takes, so a shot named the same is simply the file's one take.
    reset_anim()
    scene.frame_start, scene.frame_end = 1, 20
    bpy.ops.mesh.primitive_cube_add()
    twin = bpy.context.active_object
    twin.name = "TwinCube"
    for frame, x in ((1, 0.0), (20, 2.0)):
        twin.location.x = x
        twin.keyframe_insert("location", frame=frame)
    FbxUtils.apply_takes([(scene.name, 1, 10)])
    twin_out = os.path.join(tmp, "takes_twin.fbx")
    try:
        FbxUtils.export(filepath=twin_out, objects=[twin], bake_anim=True)
    finally:
        FbxUtils.reset_takes()
    twin_takes = ptk.FbxFile.load(twin_out, raw_payloads=False).take_names()
    check(
        "a take named like the scene is the file's one take",
        twin_takes == [scene.name],
        f"{twin_takes}",
    )
    scene.frame_start, scene.frame_end = 1, 30

    # ---- the data_export carrier ships READABLE from any write (2026-10-05) --
    # Blender's exporter defaults custom-property export OFF, and the carrier
    # can be hidden: both repairs lived in the Scene Exporter and the bridges
    # alone, so a scripted btk.FbxUtils.export shipped the carrier as an Empty
    # holding no channel -- or, hidden, dropped it with a warning -- and the
    # deliverable arrived with no metadata.
    def carrier_round_trip(label, prepare=None, **opts):
        """Export a cube + the carrier; return (shipped channel, state after)."""
        reset()
        DataNodes.write(ptk.Scope.DELIVERABLE, "lightmaps", '{"version": 1}')
        node = DataNodes.get_export_node(create=False)
        bpy.ops.mesh.primitive_cube_add()
        mesh = bpy.context.active_object
        mesh.name = "CarrierCube"
        if prepare is not None:
            prepare(node)
        out = os.path.join(tmp, f"carrier_{label}.fbx")
        FbxUtils.export(filepath=out, objects=[mesh, node], **opts)
        vl = bpy.context.view_layer
        after = {
            "hide_viewport": node.hide_viewport,
            "hide_select": node.hide_select,
            "collections": sorted(c.name for c in node.users_collection),
            "visible": node.visible_get(view_layer=vl),
        }
        reset()
        FbxUtils.import_fbx(out, use_custom_props=True)
        arrived = bpy.data.objects.get(DataNodes.EXPORT)
        return (arrived.get("lightmaps") if arrived else None), after

    shipped, _after = carrier_round_trip("plain")
    check(
        "a scripted export with no options ships the carrier readable",
        shipped == '{"version": 1}',
        f"{shipped!r}",
    )
    with mock.patch.object(_fbx_module.logger, "warning") as warned:
        shipped, _after = carrier_round_trip(
            "denied", use_custom_props=False, object_types={"MESH"}
        )
    check(
        "options that would ship it unreadable are forced, and said",
        shipped == '{"version": 1}'
        and any("use_custom_props" in str(c) for c in warned.call_args_list),
        f"{shipped!r} warnings={warned.call_args_list}",
    )

    def hide_carrier(node):
        node.hide_viewport = True
        node.hide_select = True

    shipped, after = carrier_round_trip("hidden", prepare=hide_carrier)
    check(
        "a hidden carrier ships, and is hidden again after the write",
        shipped == '{"version": 1}'
        and after["hide_viewport"] is True
        and after["hide_select"] is True,
        f"{shipped!r} {after}",
    )

    def exclude_carrier(node):
        coll = bpy.data.collections.get("CarrierHold") or bpy.data.collections.new(
            "CarrierHold"
        )
        if coll.name not in bpy.context.scene.collection.children:
            bpy.context.scene.collection.children.link(coll)
        for owner in list(node.users_collection):
            owner.objects.unlink(node)
        coll.objects.link(node)
        bpy.context.view_layer.layer_collection.children[coll.name].exclude = True

    shipped, after = carrier_round_trip("excluded", prepare=exclude_carrier)
    check(
        "a carrier in an excluded collection ships, and is left where it was",
        shipped == '{"version": 1}' and after["collections"] == ["CarrierHold"],
        f"{shipped!r} {after}",
    )
    _hold = bpy.data.collections.get("CarrierHold")
    if _hold is not None:
        bpy.data.collections.remove(_hold)

    # The bridges' USD route ships no carrier, wherever it sits (2026-12-04:
    # it was shown for the write and rode as userProperties nothing read), and
    # leaves it where it was.
    from pxr import Usd

    reset()
    DataNodes.write(ptk.Scope.DELIVERABLE, "lightmaps", '{"version": 1}')
    usd_carrier = DataNodes.get_export_node(create=False)
    bpy.ops.mesh.primitive_cube_add()
    usd_mesh = bpy.context.active_object
    usd_mesh.name = "UsdCarrierCube"
    exclude_carrier(usd_carrier)
    usd_out = os.path.join(tmp, "carrier_excluded.usd")
    WebXrPreview()._export_usd([usd_mesh], usd_out, {})
    usd_stage = Usd.Stage.Open(usd_out)  # held: a temporary stage expires mid-walk
    usd_prims = {prim.GetName() for prim in usd_stage.Traverse()}
    del usd_stage
    check(
        "the bridge USD route ships no carrier, one in an excluded collection left there",
        DataNodes.EXPORT not in usd_prims
        and "UsdCarrierCube" in usd_prims
        and sorted(c.name for c in usd_carrier.users_collection) == ["CarrierHold"],
        f"{sorted(usd_prims)}",
    )
    _hold = bpy.data.collections.get("CarrierHold")
    if _hold is not None:
        bpy.data.collections.remove(_hold)

    # The carrier test is the record contract's (``DataNodes.is_carrier``: a
    # module's carrier, a copy an import numbered), never a name spelled here.
    reset()
    bpy.ops.object.empty_add()
    carrier_copy = bpy.context.active_object
    carrier_copy.name = "CarrierCopy"
    carrier_copy.hide_select = True
    with mock.patch.object(
        DataNodes,
        "is_carrier",
        side_effect=lambda n, *a, **k: str(n) in (DataNodes.EXPORT, "CarrierCopy"),
    ):
        named_transport = FbxUtils._is_transport_node(carrier_copy)
        with FbxUtils._carriers_shippable([carrier_copy]):
            shown_for_write = not carrier_copy.hide_select
    check(
        "a carrier the record contract names is a transport node, shown for the write",
        named_transport and shown_for_write and carrier_copy.hide_select,
        f"transport={named_transport} shown={shown_for_write}",
    )

    # ---- a bracketed write ships the keyed channel in its record -------------
    # The record states each keyed channel's curve, so the bracket stages no
    # node: a write ships its objects and the carrier, and the record names
    # the curves of what it ships (until 2026-12-06 a curve-proxy Empty per
    # channel rode beside its object, selected with it).
    def keyed_fader(name):
        bpy.ops.mesh.primitive_cube_add()
        obj = bpy.context.active_object
        obj.name = name
        for frame, alpha in ((1, 1.0), (10, 0.0)):
            obj["opacity"] = alpha
            obj.keyframe_insert('["opacity"]', frame=frame)
        return obj

    reset_anim()
    scene.frame_start, scene.frame_end = 1, 10
    fader = keyed_fader("FadeCube")
    keyed_fader("OtherCube")
    record_out = os.path.join(tmp, "effects_record.fbx")
    check(
        "no export stager stages render effects: the record states the curves",
        "render_effects" not in FbxUtils.STAGERS,
        f"{sorted(FbxUtils.STAGERS)}",
    )
    with FbxUtils.export_prepared(FbxUtils.export_context(scope=("FadeCube",))):
        FbxUtils.export(
            filepath=record_out, objects=[fader, DataNodes.EXPORT], bake_anim=True
        )
    shipped_models = ptk.FbxFile.load(record_out, raw_payloads=False).object_names(
        "Model"
    )
    shipped_curves = ptk.MeshConvert.record_curves(
        ptk.FbxMedia.record(record_out, ptk.SceneRecords.VISIBILITY.key)
    )
    check(
        "the record names the shipped object's curve, its sibling's stays out",
        {t for by_clip in shipped_curves.values() for t, _c in by_clip} == {"FadeCube"},
        f"{shipped_curves}",
    )
    check(
        "the write staged no node",
        not [n for n in shipped_models if "__" in n]
        and not [o.name for o in bpy.data.objects if "__" in o.name],
        f"{sorted(shipped_models)}",
    )

    # A carrier in an excluded collection is shown for the write, and its
    # record carries the keyed emissive weight (it once carried them on proxy
    # Empties under the carrier, which the exclusion kept out of the file).
    from blendertk.mat_utils.emissive_groups import EmissiveGroups

    reset_anim()
    glow_cube = keyed_fader("GlowCube")
    glow_mat = bpy.data.materials.new("GlowMat")
    from blendertk.mat_utils._mat_utils import MatUtils as _GlowMatUtils

    next(n for n in _GlowMatUtils.get_node_tree(glow_mat, create=True).nodes if n.type == "BSDF_PRINCIPLED").inputs[
        "Emission Strength"
    ].default_value = 1.0
    glow_cube.data.materials.append(glow_mat)
    EmissiveGroups.add_group("glow", {"GlowCube": [0]})
    EmissiveGroups.key_weight("glow", value=1.0, frame=1)
    EmissiveGroups.key_weight("glow", value=0.0, frame=10)
    DataNodes.ensure_export()
    glow_carrier = DataNodes.get_export_node(create=False)
    if glow_carrier is None:
        check("the keyed emissive group made a carrier", False)
    else:
        exclude_carrier(glow_carrier)
        glow_out = os.path.join(tmp, "emissive_excluded.fbx")
        with FbxUtils.export_prepared(FbxUtils.export_context()):
            FbxUtils.export(
                filepath=glow_out, objects=[glow_cube, glow_carrier], bake_anim=True
            )
        glow_models = ptk.FbxFile.load(glow_out, raw_payloads=False).object_names(
            "Model"
        )
        glow_curves = ptk.MeshConvert.record_curves(
            ptk.FbxMedia.record(glow_out, ptk.SceneRecords.VISIBILITY.key)
        )
        check(
            "a carrier in an excluded collection ships, its record carrying the keyed weight",
            DataNodes.EXPORT in glow_models
            and any(("GlowMat_glow", "emission") in by_clip for by_clip in glow_curves.values()),
            f"{sorted(glow_models)} {glow_curves}",
        )
        check(
            "the carrier is left in its excluded collection after the write",
            sorted(c.name for c in glow_carrier.users_collection) == ["CarrierHold"],
            f"{sorted(c.name for c in glow_carrier.users_collection)}",
        )
    _hold = bpy.data.collections.get("CarrierHold")
    if _hold is not None:
        bpy.data.collections.remove(_hold)
    scene.frame_start, scene.frame_end = 1, 30

    # ---- keyed visibility rides the FBX's own Visibility channel -------------
    # Blender's exporter writes no visibility animation, so keyed hide_render
    # with no opacity never reached Unity; Maya writes it as each node's
    # Visibility curve, which Unity imports as the Renderer's m_Enabled.
    def visibility_keys(path, model_name):
        """``{stack: ([(frame, value), ...], KeyAttrFlags)}`` for *model_name*."""
        from io_scene_fbx import parse_fbx

        root, version = parse_fbx.parse(path)

        def kids(parent, eid):
            return [e for e in parent.elems if e.id == eid]

        objects = kids(root, b"Objects")[0]
        by_uid = {e.props[0]: e for e in objects.elems if e.props}
        parents, children = {}, {}
        for c in kids(root, b"Connections")[0].elems:
            prop = c.props[3] if len(c.props) > 3 else None
            parents.setdefault(c.props[1], []).append((c.props[2], prop))
            children.setdefault(c.props[2], []).append((c.props[1], prop))

        def label(e):
            return e.props[1].split(b"\x00")[0].decode()

        def parent_of(uid, kind):
            for p, _prop in parents.get(uid, []):
                if by_uid.get(p) is not None and by_uid[p].id == kind:
                    return p
            return None

        model = next(
            uid
            for uid, e in by_uid.items()
            if e.id == b"Model" and label(e) == model_name
        )
        per_frame = FbxUtils._file_ktime(root, version) / (
            scene.render.fps / scene.render.fps_base
        )
        found = {}
        for uid, e in by_uid.items():
            if e.id != b"AnimationCurveNode":
                continue
            if (model, b"Visibility") not in parents.get(uid, []):
                continue
            stack = parent_of(parent_of(uid, b"AnimationLayer"), b"AnimationStack")
            curve = next(
                c for c, prop in children.get(uid, []) if prop == b"d|Visibility"
            )
            times = kids(by_uid[curve], b"KeyTime")[0].props[0]
            values = kids(by_uid[curve], b"KeyValueFloat")[0].props[0]
            flags = list(kids(by_uid[curve], b"KeyAttrFlags")[0].props[0])
            found[label(by_uid[stack])] = (
                [(round(t / per_frame, 3), float(v)) for t, v in zip(times, values)],
                flags,
            )
        return found

    def blinker(name="Blink"):
        bpy.ops.mesh.primitive_cube_add(location=(0, 4, 0))
        obj = bpy.context.active_object
        obj.name = name
        for frame, hidden in ((1, False), (10, True), (20, False)):
            obj.hide_render = hidden
            obj.keyframe_insert("hide_render", frame=frame)
        obj.hide_render = False
        return obj

    reset_anim()
    scene.frame_start, scene.frame_end = 1, 30
    bpy.ops.mesh.primitive_cube_add()
    walker = bpy.context.active_object
    walker.name = "Walker"
    for frame, x in ((1, 0.0), (30, 3.0)):
        walker.location.x = x
        walker.keyframe_insert("location", frame=frame)
    blink = blinker()
    vis_out = os.path.join(tmp, "visibility.fbx")
    FbxUtils.export(filepath=vis_out, objects=[walker, blink], bake_anim=True)
    keyed = visibility_keys(vis_out, "Blink")
    keys, flags = keyed.get(scene.name, ([], []))
    check(
        "keyed hide_render ships as the node's stepped Visibility curve",
        keys == [(1.0, 1.0), (10.0, 0.0), (20.0, 1.0), (30.0, 1.0)]
        and flags
        and all((f & 0x0E) == 0x02 for f in flags),
        f"{keyed}",
    )
    check(
        "an object with no keyed visibility gets no Visibility curve",
        visibility_keys(vis_out, "Walker") == {},
    )
    reset_anim()
    created_vis = FbxUtils.import_fbx(vis_out)
    check(
        "Blender's importer still reads the file",
        {"Walker", "Blink"} <= {o.name for o in created_vis},
        f"{[o.name for o in created_vis]}",
    )

    # Nothing else animated: the exporter writes no stack at all, so the
    # visibility needs one of its own to ride.
    reset_anim()
    blink = blinker()
    only_out = os.path.join(tmp, "visibility_only.fbx")
    FbxUtils.export(filepath=only_out, objects=[blink], bake_anim=True)
    keys, _flags = visibility_keys(only_out, "Blink").get(scene.name, ([], []))
    check(
        "visibility alone still ships, in a scene-range stack of its own",
        keys == [(1.0, 1.0), (10.0, 0.0), (20.0, 1.0), (30.0, 1.0)]
        and ptk.FbxFile.load(only_out, raw_payloads=False).take_names() == [scene.name],
        f"{keys}",
    )
    static_vis_out = os.path.join(tmp, "visibility_static.fbx")
    FbxUtils.export(filepath=static_vis_out, objects=[blink])  # bake_anim off
    check(
        "a write that bakes no animation carries no visibility curve either",
        visibility_keys(static_vis_out, "Blink") == {}
        and not ptk.FbxFile.load(static_vis_out, raw_payloads=False).take_names(),
    )

    # Split into takes: each take carries its own window of the curve, held
    # at the boundary rather than interpolated across the step.
    reset_anim()
    blink = blinker()
    bpy.ops.mesh.primitive_cube_add()
    walker = bpy.context.active_object
    walker.name = "Walker"
    for frame, x in ((1, 0.0), (30, 3.0)):
        walker.location.x = x
        walker.keyframe_insert("location", frame=frame)
    FbxUtils.apply_takes([("early", 1, 15), ("late", 15, 30)])
    split_out = os.path.join(tmp, "visibility_takes.fbx")
    try:
        FbxUtils.export(filepath=split_out, objects=[walker, blink], bake_anim=True)
    finally:
        FbxUtils.reset_takes()
    split = {
        take: keys for take, (keys, _f) in visibility_keys(split_out, "Blink").items()
    }
    check(
        "each take carries its window of the visibility, held across the step",
        split.get("early") == [(1.0, 1.0), (10.0, 0.0), (15.0, 0.0)]
        and split.get("late") == [(15.0, 0.0), (20.0, 1.0), (30.0, 1.0)],
        f"{split}",
    )

    # ---- a shadow source LIGHT ships through a type filter without LIGHT -----
    # The shadow record names its source for the engine to follow; Blender's
    # exporter drops every object whose type the filter excludes, so a SUN
    # source never reached Unity and follow-source fell back to the baked keys.
    reset()
    sun = bpy.data.objects.new("ShadowSun", bpy.data.lights.new("ShadowSun", "SUN"))
    lamp = bpy.data.objects.new("FillLamp", bpy.data.lights.new("FillLamp", "POINT"))
    for light in (sun, lamp):
        bpy.context.scene.collection.objects.link(light)
    bpy.ops.mesh.primitive_cube_add()
    caster = bpy.context.active_object
    caster.name = "Caster"
    ptk.SceneRecords.SHADOWS.save(
        DataNodes,
        {"planes": [{"name": "Caster_shadow", "source": "ShadowSun"}]},
    )
    sun_out = os.path.join(tmp, "shadow_source.fbx")
    try:
        FbxUtils.export(filepath=sun_out, objects=[caster, sun, lamp])
    finally:
        ptk.SceneRecords.SHADOWS.clear(DataNodes)
    sun_models = ptk.FbxFile.load(sun_out, raw_payloads=False).object_names("Model")
    check(
        "the shadow record's source light ships; a light it does not name stays out",
        "ShadowSun" in sun_models and "FillLamp" not in sun_models,
        f"{sorted(sun_models)}",
    )

    # ---- an armed take outside the scene range is baked, not clamped ---------
    # Only the Scene Exporter's takes task widened the scene range to cover the
    # takes it arms; a bridge hand-off arms them too and wrote with the scene
    # range as it stood, so a shot past it was clamped to the baked span. The
    # write now covers every armed take for itself (as Maya's apply_takes sets
    # the bake range), and gives the scene its range back after.
    reset_anim()
    scene.frame_start, scene.frame_end = 1, 20
    bpy.ops.mesh.primitive_cube_add()
    outrun = bpy.context.active_object
    outrun.name = "OutrunCube"
    for frame, x in ((1, 0.0), (40, 4.0)):
        outrun.location.x = x
        outrun.keyframe_insert("location", frame=frame)
    FbxUtils.apply_takes([("late", 25, 40)])
    outrun_out = os.path.join(tmp, "takes_outrun.fbx")
    try:
        FbxUtils.export(filepath=outrun_out, objects=[outrun], bake_anim=True)
    finally:
        FbxUtils.reset_takes()
    outrun_spans = {
        take: tuple(round(t * 24) for t in span)
        for take, span in ptk.FbxFile.load(
            outrun_out, raw_payloads=False, span_arrays=("KeyTime",)
        )
        .take_spans()
        .items()
    }
    check(
        "an armed take past the scene range ships its whole window, alone",
        outrun_spans == {"late": (25, 40)},
        f"{outrun_spans}",
    )
    check(
        "the write gives the scene its own range back",
        (scene.frame_start, scene.frame_end) == (1, 20),
        f"{(scene.frame_start, scene.frame_end)}",
    )
    scene.frame_start, scene.frame_end = 1, 30

    # ---- a shotless take declares exactly what it holds (2026-11-05) --------
    # Unity's model importer cuts a file's default clip by its take's declared
    # window (LocalTime), a GLB by what the take holds: Maya declared the
    # playback range over a take holding its keys (keys 0-100, range 20-80:
    # a 20-80 Unity clip beside a 0-100 GLB). Blender bakes exactly its range,
    # so its one take declares the span it holds -- mayatk's twin test holds
    # Maya's write to the same (TestAShotlessTakeDeclaresWhatItHolds).
    reset_anim()
    scene.frame_start, scene.frame_end = 20, 80
    bpy.ops.mesh.primitive_cube_add()
    held = bpy.context.active_object
    held.name = "HeldCube"
    for frame, x in ((0, 0.0), (100, 10.0)):
        held.location.x = x
        held.keyframe_insert("location", frame=frame)
    held_out = os.path.join(tmp, "shotless_held.fbx")
    FbxUtils.export(filepath=held_out, objects=[held], bake_anim=True)
    held_file = ptk.FbxFile.load(held_out, raw_payloads=False, span_arrays=("KeyTime",))
    def held_frames(spans):
        return {k: tuple(round(t * scene.render.fps) for t in v) for k, v in spans.items()}

    held_windows, held_spans = held_frames(held_file.take_windows()), held_frames(held_file.take_spans())
    check(
        "a shotless take declares the span it holds (FbxFile.take_windows == take_spans)",
        len(held_spans) == 1 and held_windows == held_spans
        and list(held_spans.values())[0] == (20, 80),
        f"windows {held_windows} spans {held_spans}",
    )
    scene.frame_start, scene.frame_end = 1, 30

    # ---- baked keys are the scene's own values (2026-10-05) ------------------
    # Blender's exporter thins its baked keys by default (simplify factor 1.0),
    # and the thinned curve is interpolated back: a 0-5 m ease-out shipped
    # 1.47e-3 m off at frame 98, in the sequence and every shot cut from it,
    # where Maya's bake is exact. A factor of 0.0 is exact too but keys EVERY
    # channel of every shipped object, static ones included.
    reset_anim()
    scene.frame_start, scene.frame_end = 1, 100
    bpy.ops.mesh.primitive_cube_add()
    eased = bpy.context.active_object
    eased.name = "EasedCube"
    for frame, x in ((1, 0.0), (100, 5.0)):
        eased.location.x = x
        eased.keyframe_insert("location", index=0, frame=frame)
    bpy.ops.mesh.primitive_cube_add(location=(0, 3, 0))
    parked = bpy.context.active_object
    parked.name = "ParkedCube"
    eased_truth = {}
    for frame in range(1, 101):
        scene.frame_set(frame)
        eased_truth[frame] = eased.matrix_world.translation.x
    scene.frame_set(1)

    def eased_error(path):
        """Worst |FBX - scene| over every frame for EasedCube's X, in meters,
        and the names of the Models the file animates."""
        import numpy as np
        from io_scene_fbx import parse_fbx

        root, version = parse_fbx.parse(path)

        def kids(parent, eid):
            return [e for e in parent.elems if e.id == eid]

        objects = kids(root, b"Objects")[0]
        by_uid = {e.props[0]: e for e in objects.elems if e.props}
        conns = kids(root, b"Connections")[0].elems
        models = {
            e.props[0]: e.props[1].split(b"\x00")[0].decode()
            for e in kids(objects, b"Model")
        }
        animated = {
            models[c.props[2]]
            for c in conns
            if len(c.props) > 3
            and c.props[2] in models
            and by_uid.get(c.props[1]) is not None
            and by_uid[c.props[1]].id == b"AnimationCurveNode"
        }
        model = next(uid for uid, name in models.items() if name == "EasedCube")
        node = next(
            c.props[1]
            for c in conns
            if len(c.props) > 3
            and c.props[2] == model
            and c.props[3] == b"Lcl Translation"
        )
        curve = next(
            c.props[1]
            for c in conns
            if len(c.props) > 3 and c.props[2] == node and c.props[3] == b"d|X"
        )
        kt = np.array(kids(by_uid[curve], b"KeyTime")[0].props[0], dtype=np.float64)
        kv = np.array(
            kids(by_uid[curve], b"KeyValueFloat")[0].props[0], dtype=np.float64
        )
        per_frame = FbxUtils._file_ktime(root, version) / (
            scene.render.fps / scene.render.fps_base
        )
        # The FBX is in centimeters (the exporter's unit scale).
        error = max(
            abs(np.interp(f * per_frame, kt, kv) / 100.0 - eased_truth[f])
            for f in range(1, 101)
        )
        return error, animated

    exact_out = os.path.join(tmp, "eased_exact.fbx")
    FbxUtils.export(filepath=exact_out, objects=[eased, parked], bake_anim=True)
    exact_error, exact_animated = eased_error(exact_out)
    check(
        "baked keys are the scene's per-frame values, and a static object gets none",
        exact_error < 1e-5 and exact_animated == {"EasedCube"},
        f"error={exact_error:.3e} m animated={sorted(exact_animated)}",
    )
    thinned_out = os.path.join(tmp, "eased_thinned.fbx")
    FbxUtils.export(
        filepath=thinned_out,
        objects=[eased, parked],
        bake_anim=True,
        bake_anim_simplify_factor=1.0,
    )
    check(
        "a caller's own simplify factor is honored",
        eased_error(thinned_out)[0] > 1e-4,
    )
    scene.frame_start, scene.frame_end = 1, 30

    # ---- a multi-take import carries ALL its animation (2026-10-11) ---------
    # No importer merges takes: Blender's makes an action per (stack, object),
    # assigns each object the FIRST stack's and parks the rest under a fake
    # user -- a Shots Only file played its first shot, a whole-timeline take
    # listed after its slices played the first slice. import_fbx reads the
    # file's take layout (ptk.FbxFile.take_layout) and hands the importer ONE
    # file holding exactly what plays (merged where the file splits it) and
    # what is parked (each conflicting take whole, into Key Stash).
    import logging as _logging

    from blendertk.anim_utils.key_stash._key_stash import KeyStash

    class _Records(_logging.Handler):
        def __init__(self):
            super().__init__(_logging.DEBUG)
            self.records = []

        def emit(self, record):
            self.records.append((record.levelname, record.getMessage()))

    fbx_log = _logging.getLogger(_fbx_module.__name__)

    def import_logged(path, **kwargs):
        """``(created, [(level, message)])`` of one ``import_fbx``."""
        handler, level = _Records(), fbx_log.level
        fbx_log.addHandler(handler)
        fbx_log.setLevel(_logging.DEBUG)
        try:
            return FbxUtils.import_fbx(path, **kwargs), handler.records
        finally:
            fbx_log.removeHandler(handler)
            fbx_log.setLevel(level)

    def reset_stash():
        backend = KeyStash._persistence
        if backend is not None and hasattr(backend, "remove_callbacks"):
            backend.remove_callbacks()
        KeyStash._active = None
        KeyStash.set_persistence(None)

    def fresh():
        bpy.ops.wm.read_factory_settings(use_empty=True)
        reset_stash()

    def shots_file(name, takes, drop=("Scene",)):
        """A cube keyed every frame 1-100 (x = f / 10), written with *takes*
        armed, then -- as the Scene Exporter's Shots Only does -- the
        whole-timeline take dropped."""
        fresh()
        bpy.context.scene.frame_start, bpy.context.scene.frame_end = 1, 100
        bpy.ops.mesh.primitive_cube_add()
        cube = bpy.context.active_object
        cube.name = "TkCube"
        for f in range(1, 101):
            cube.location.x = f * 0.1
            cube.keyframe_insert("location", index=0, frame=f)
        FbxUtils.apply_takes(takes)
        path = os.path.join(tmp, name)
        try:
            FbxUtils.export(filepath=path, objects=[cube], bake_anim=True)
        finally:
            FbxUtils.reset_takes()
        if drop:
            ptk.FbxMedia.drop_takes(path, names=list(drop))
        return path

    def x_keys(action, owner=None):
        """``[(frame, value)]`` of *action*'s location.x curve, each value to what
        a 32-bit one keeps (an importer's matrices move the last bit)."""
        for fc in action_fcurves(action, owner) if action is not None else ():
            if fc.data_path == "location" and fc.array_index == 0:
                return [(round(k.co.x, 3), round(k.co.y, 6)) for k in fc.keyframe_points]
        return []

    def played(name):
        obj = bpy.data.objects.get(name)
        ad = obj.animation_data if obj is not None else None
        return ad.action if ad is not None else None

    def importer_actions():
        """The actions named ``<object>|<take>`` -- what the importer made."""
        return sorted(a.name for a in bpy.data.actions if "|" in a.name)

    # Shots Only: every take holds only its window, so ANY one take loses the
    # rest; the union is the whole performance.
    shots_only = shots_file("shots_only.fbx", [("early", 1, 30), ("late", 50, 70)])
    fresh()
    _created, logged = import_logged(shots_only)
    keys = x_keys(played("TkCube"))
    want = list(range(1, 31)) + list(range(50, 71))
    check(
        "Shots Only: the one action plays every shot's keys",
        [f for f, _v in keys] == want,
        f"{len(keys)} keys, {keys[:2]}..{keys[-2:]}",
    )
    check(
        "Shots Only: each key keeps its value",
        keys and all(abs(v - f * 0.1) < 1e-4 for f, v in keys),
    )
    check(
        "Shots Only: no per-take action is left behind (one action, named for "
        "the merged take)",
        importer_actions() == ["TkCube|Take 001"],
        importer_actions(),
    )
    info = [m for lvl, m in logged if lvl == "INFO" and "shots_only.fbx" in m]
    check(
        "Shots Only: one INFO line names the layout and the takes merged",
        len(info) == 1
        and "merged" in info[0]
        and "early" in info[0]
        and "late" in info[0],
        logged,
    )

    # The scratch rewrite failing never refuses the import: the file lands as
    # written (each object its first take), and a warning says why.
    with _mock.patch.object(
        ptk.FbxMedia, "merge_takes", side_effect=ValueError("no merge here")
    ):
        fresh()
        created, logged = import_logged(shots_only)
    check(
        "a failed merge never refuses: the file imports as written, warned",
        [o.name for o in created] == ["TkCube"]
        and x_keys(played("TkCube"))
        and any(lvl == "WARNING" and "no merge here" in m for lvl, m in logged),
        logged,
    )

    # The layout read tripping on an odd file (a KeyError, not the reader's
    # ValueError) never refuses either: the importer's own take rule runs, as
    # it did before the layout was read (mayatk's twin, 2026-10-12).
    with _mock.patch.object(ptk.FbxFile, "load", side_effect=KeyError("Takes")):
        fresh()
        try:
            created, logged = import_logged(shots_only)
            tripped = None
        except Exception as exc:  # noqa: BLE001 -- the defect raised KeyError
            created, logged, tripped = [], [], repr(exc)
    check(
        "a layout read that trips never refuses: the file imports, warned",
        tripped is None
        and [o.name for o in created] == ["TkCube"]
        and any(lvl == "WARNING" and "Takes" in m for lvl, m in logged),
        f"raised={tripped} {logged}",
    )

    # A whole-timeline take listed AFTER its slices: the stock importer hands
    # every object the first stack's action -- a slice.
    cover_last = shots_file(
        "cover_last.fbx",
        [("early", 1, 30), ("late", 50, 70), ("Whole", 1, 100)],
    )
    fresh()
    import_logged(cover_last)
    keys = x_keys(played("TkCube"))
    check(
        "covered, the cover listed last: the covering take plays",
        [f for f, _v in keys] == list(range(1, 101)),
        f"{len(keys)} keys, {keys[:1]}..{keys[-1:]}",
    )
    check(
        "covered: no slice's action is left behind",
        importer_actions() == ["TkCube|Whole"],
        importer_actions(),
    )

    # A gap-0 seam: two shots share a frame; its key lands once.
    seam = shots_file("seam.fbx", [("s1", 1, 30), ("s2", 30, 60)])
    fresh()
    import_logged(seam)
    keys = x_keys(played("TkCube"))
    check(
        "gap-0 seam: both shots play, the shared frame keyed once",
        [f for f, _v in keys] == list(range(1, 61))
        and abs(dict(keys).get(30.0, 0.0) - 3.0) < 1e-4,
        f"{len(keys)} keys",
    )

    # A clip library: alternatives keying the same channels over the same
    # frames. Blender's all-actions mode writes one take per (object, action).
    fresh()
    bpy.ops.mesh.primitive_cube_add()
    lib_cube = bpy.context.active_object
    lib_cube.name = "LibCube"
    bpy.ops.mesh.primitive_uv_sphere_add()
    lib_ball = bpy.context.active_object
    lib_ball.name = "LibBall"
    for act_name, rate in (("Walk", 0.1), ("Run", 0.3)):
        act = bpy.data.actions.new(act_name)
        lib_cube.animation_data_create()
        lib_cube.animation_data.action = act
        for f in range(1, 21):
            lib_cube.location.x = f * rate
            lib_cube.keyframe_insert("location", index=0, frame=f)
    # The exporter applies every action to every ANIMATED object.
    lib_ball.animation_data_create()
    lib_ball.animation_data.action = bpy.data.actions["Walk"]
    library = os.path.join(tmp, "clip_library.fbx")
    for o in (lib_cube, lib_ball):
        o.select_set(True)
    bpy.ops.export_scene.fbx(
        filepath=library,
        use_selection=True,
        bake_anim=True,
        bake_anim_use_all_actions=True,
        bake_anim_use_nla_strips=False,
    )
    lib_layout = ptk.FbxFile.load(library).take_layout()
    check(
        "the clip library is conflicted: two takes play (one per object, so "
        "they merge), the rest are alternatives",
        lib_layout["kind"] == "conflicted"
        and len(lib_layout["live"]) == 2
        and lib_layout["stash"],
        {k: lib_layout[k] for k in ("kind", "live", "stash")},
    )
    # The oracle: what the stock importer reads each take as.
    fresh()
    bpy.ops.wm.fbx_import(filepath=library, anim_offset=0.0)
    oracle = {}
    for take in lib_layout["live"] + lib_layout["stash"]:
        for obj_name in ("LibCube", "LibBall"):
            act = bpy.data.actions.get(take)
            if act is not None and x_keys(act, obj_name):
                oracle[take] = (obj_name, x_keys(act, obj_name))
    fresh()
    _created, logged = import_logged(library)
    for take in lib_layout["live"]:
        obj_name, take_keys = oracle[take]
        got = x_keys(played(obj_name))
        check(
            f"conflicted: live take {take!r} plays on {obj_name}",
            got == take_keys,
            f"{got[:2]} vs {take_keys[:2]}",
        )
    clips = {c.label: c for c in KeyStash.active().clips}
    check(
        "conflicted: one Key Stash clip per stashed take, named after it",
        sorted(clips) == sorted(lib_layout["stash"]),
        sorted(clips),
    )
    for take in lib_layout["stash"]:
        clip = clips.get(take)
        obj_name, take_keys = oracle[take]
        recs = [
            r for r in (clip.curves if clip else ()) if r["data_path"] == "location"
        ]
        rec = next((r for r in recs if r["array_index"] == 0), None)
        parked = bpy.data.actions.get(rec["action"]) if rec else None
        parked_keys = []
        for fc in action_fcurves(parked) if parked else ():
            if fc.data_path == "location" and fc.array_index == 0:
                parked_keys = [(round(k.co.x, 3), round(k.co.y, 6)) for k in fc.keyframe_points]
        check(
            f"conflicted: clip {take!r} holds that take's keys on {obj_name}",
            clip is not None
            and clip.objects == [obj_name]
            and parked_keys == take_keys
            and clip.metadata
            == {"source": "fbx", "path": "clip_library.fbx", "take": take},
            f"{parked_keys[:2]} vs {take_keys[:2]} meta={clip and clip.metadata}",
        )
    check(
        "conflicted: no importer action is left behind",
        importer_actions() == ["LibBall|Take 001", "LibCube|Take 001"]
        and len(bpy.data.actions) == 2 + len(clips),
        [a.name for a in bpy.data.actions],
    )
    info = [m for lvl, m in logged if lvl == "INFO" and "clip_library.fbx" in m]
    check(
        "conflicted: the INFO line names the stashed takes and why",
        len(info) == 1
        and "conflicted" in info[0]
        and all(t in info[0] for t in lib_layout["stash"]),
        logged,
    )

    # A throwaway import (a staged comparison scene) must not write records:
    # stash=False plays the same, parks nothing, and says -- to the caller's
    # own logger -- what it left out (mirror of mayatk's import_scene).
    fresh()
    caller_log = _logging.getLogger("fbx_take_opt_out")
    caller_records, caller_level = _Records(), caller_log.level
    caller_log.addHandler(caller_records)
    caller_log.setLevel(_logging.DEBUG)
    try:
        _created, logged = import_logged(library, stash=False, logger=caller_log)
    finally:
        caller_log.removeHandler(caller_records)
        caller_log.setLevel(caller_level)
    warned = [m for lvl, m in caller_records.records if lvl == "WARNING"]
    check(
        "stash=False: a WARNING to the caller's logger names every take left out",
        len(warned) == 1
        and all(t in warned[0] for t in lib_layout["stash"])
        and not logged,
        (caller_records.records, logged),
    )
    check(
        "stash=False: no Key Stash clip, no stash action, no leftover",
        not KeyStash.active().clips
        and not [a for a in bpy.data.actions if a.name.startswith("keyStash")]
        and importer_actions() == ["LibBall|Take 001", "LibCube|Take 001"],
        [a.name for a in bpy.data.actions],
    )
    for take in lib_layout["live"]:
        obj_name, take_keys = oracle[take]
        check(
            f"stash=False: live take {take!r} still plays on {obj_name}",
            x_keys(played(obj_name)) == take_keys,
        )

    # A takeless file (a static export) imports as it is.
    fresh()
    bpy.ops.mesh.primitive_cube_add()
    static_cube = bpy.context.active_object
    static_cube.name = "StaticCube"
    takeless = os.path.join(tmp, "takeless.fbx")
    FbxUtils.export(filepath=takeless, objects=[static_cube])
    fresh()
    created, logged = import_logged(takeless)
    check(
        "takeless: the objects land, no action, no error",
        [o.name for o in created] == ["StaticCube"]
        and not len(bpy.data.actions)
        and not [m for lvl, m in logged if lvl in ("WARNING", "ERROR")],
        f"{[o.name for o in created]} {logged}",
    )
    # A reader reports, it never guesses (ptk.FbxMedia.report, 2026-12-06): a
    # plain file is said at DEBUG alone, and a record the file's note names
    # and the file lacks is a warning naming it.
    check(
        "a plain file is said at DEBUG alone",
        ("DEBUG", f"FBX takeless.fbx: {ptk.HandoffRecord.PLAIN}.") in logged,
        logged,
    )
    ptk.FbxMedia.set_note(takeless, ptk.HandoffRecord.block("fbx", {"audio": {"version": 1}}))
    fresh()
    _created, logged = import_logged(takeless)
    check(
        "a record the note names and the file lacks is a warning naming it",
        ("WARNING", f"FBX takeless.fbx: audio: {ptk.HandoffRecord.MISSING}.") in logged,
        logged,
    )

    # ---- the curves Blender's importer drops land too (2026-10-17) ----------
    # The importer animates transforms, shape keys and camera lenses only: a
    # node's Visibility and every user-property curve (Maya's extra
    # attributes -- the render effects' opacity / highlight) were read and
    # dropped; a production module keyed them on 558 channel-takes and none
    # arrived. import_fbx lands them where the Maya bridge's pull lands the
    # same channels, in the same take structure.
    import array as _array

    from io_scene_fbx import data_types as _fbx_types
    from io_scene_fbx import encode_bin as _fbx_encode
    from io_scene_fbx import parse_fbx as _fbx_parse
    from io_scene_fbx.fbx_utils import FBX_ANIM_KEY_VERSION as _KEY_VERSION

    CONST, LIN, CUBIC_USER = 0x2, 0x4, 0x408  # KeyAttrFlags, as Maya writes them

    def add_property_curves(path, curves):
        """Key user properties in a Blender-written FBX as Maya writes them:
        *curves* ``{take: {(model, prop): [(frame, value, KeyAttrFlags)]}}`` --
        a ``d|<prop>`` curve on the take's layer, the property declared on the
        Model as an animated user property (``A+U``)."""
        root, version = _fbx_parse.parse(path)
        find, finds = FbxUtils._find_elem, FbxUtils._find_elems
        make, conn = FbxUtils._make_parsed, FbxUtils._connection
        objects_el, conns_el = find(root, b"Objects"), find(root, b"Connections")
        fps, ktime = FbxUtils._file_frame_scale(root, version)

        def label(e):
            return e.props[1].split(b"\x00\x01")[0].decode()

        models = {label(e): e for e in finds(objects_el, b"Model")}
        stacks = {label(e): e.props[0] for e in finds(objects_el, b"AnimationStack")}
        layers = {e.props[0] for e in finds(objects_el, b"AnimationLayer")}
        layer_of = {}
        for c in conns_el.elems:
            if c.props[0] == b"OO" and c.props[1] in layers:
                layer_of.setdefault(c.props[2], c.props[1])
        new_uid = FbxUtils._uid_allocator(objects_el)
        added = 0
        for take, channels in curves.items():
            for (model_name, prop), keys in channels.items():
                model, prop_b = models[model_name], prop.encode()
                node, curve = new_uid(), new_uid()
                first = float(keys[0][1])
                channel = make(
                    _fbx_parse,
                    b"P",
                    [b"d|" + prop_b, b"Number", b"", b"A", first],
                    b"SSSSD",
                )
                objects_el.elems.append(
                    make(
                        _fbx_parse,
                        b"AnimationCurveNode",
                        [node, prop_b + b"\x00\x01AnimCurveNode", b""],
                        b"LSS",
                        [make(_fbx_parse, b"Properties70", elems=[channel])],
                    )
                )
                arrays = (
                    (
                        b"KeyTime",
                        "l",
                        _fbx_types.ARRAY_INT64,
                        [round(f * ktime / fps) for f, _v, _m in keys],
                    ),
                    (
                        b"KeyValueFloat",
                        "f",
                        _fbx_types.ARRAY_FLOAT32,
                        [float(v) for _f, v, _m in keys],
                    ),
                    (
                        b"KeyAttrFlags",
                        "i",
                        _fbx_types.ARRAY_INT32,
                        [m for _f, _v, m in keys],
                    ),
                    (
                        b"KeyAttrDataFloat",
                        "f",
                        _fbx_types.ARRAY_FLOAT32,
                        [0.0, 0.0, 9.419963346924634e-30, 0.0] * len(keys),
                    ),
                    (b"KeyAttrRefCount", "i", _fbx_types.ARRAY_INT32, [1] * len(keys)),
                )
                objects_el.elems.append(
                    make(
                        _fbx_parse,
                        b"AnimationCurve",
                        [curve, b"\x00\x01AnimCurve", b""],
                        b"LSS",
                        [
                            make(_fbx_parse, b"Default", [first], b"D"),
                            make(_fbx_parse, b"KeyVer", [_KEY_VERSION], b"I"),
                        ]
                        + [
                            make(
                                _fbx_parse,
                                name,
                                [_array.array(code, values)],
                                kind.encode(),
                            )
                            for name, kind, code, values in arrays
                        ],
                    )
                )
                conns_el.elems.extend(
                    [
                        conn(_fbx_parse, b"OO", node, layer_of[stacks[take]]),
                        conn(_fbx_parse, b"OP", node, model.props[0], prop_b),
                        conn(_fbx_parse, b"OP", curve, node, b"d|" + prop_b),
                    ]
                )
                props70 = find(model, b"Properties70")
                if props70 is None:
                    props70 = make(_fbx_parse, b"Properties70")
                    model.elems.append(props70)
                declared = next(
                    (p for p in props70.elems if p.props and p.props[0] == prop_b), None
                )
                if declared is None:
                    props70.elems.append(
                        make(
                            _fbx_parse,
                            b"P",
                            [prop_b, b"Number", b"", b"A+U", first],
                            b"SSSSD",
                        )
                    )
                else:
                    declared.props[3] = b"A+U"
                added += 1
        FbxUtils._count_definitions(
            _fbx_parse, root, {b"AnimationCurveNode": added, b"AnimationCurve": added}
        )
        enc = _fbx_encode.FBXElem(b"")
        for child in root.elems:
            enc.elems.append(FbxUtils._parsed_to_encode(child, _fbx_encode))
        _fbx_encode.write(path, enc, version)
        return path

    def fcurve_keys(obj, data_path):
        """``[(frame, value, interpolation)]`` of the curve *obj* plays."""
        ad = obj.animation_data
        for fc in action_fcurves(ad.action) if ad and ad.action else ():
            if fc.data_path == data_path:
                return [
                    (round(k.co.x, 3), round(k.co.y, 4), k.interpolation)
                    for k in fc.keyframe_points
                ]
        return []

    def hidden_at(obj, frames):
        """Per channel, the frames of *frames* the played hide curve hides."""
        ad = obj.animation_data
        out = {}
        for fc in action_fcurves(ad.action) if ad and ad.action else ():
            if fc.data_path in ("hide_render", "hide_viewport"):
                out[fc.data_path] = [f for f in frames if fc.evaluate(f) >= 0.5]
        return out

    # A Shots Only file (two windows, merged on import): a keyed Empty whose
    # visibility steps over a child that keys nothing, an opacity curve per
    # shot, and an object keying only a custom property.
    fresh()
    bpy.context.scene.frame_start, bpy.context.scene.frame_end = 1, 60
    lamp = bpy.data.objects.new("Lamp", None)
    bpy.context.scene.collection.objects.link(lamp)
    for f in range(1, 61):
        lamp.location.x = f * 0.1
        lamp.keyframe_insert("location", index=0, frame=f)
    for f, hide in ((1, False), (10, True), (20, False), (40, True), (50, False)):
        lamp.hide_render = hide
        lamp.keyframe_insert("hide_render", frame=f)
    lamp.hide_render = False
    lamp["opacity"] = 0.5
    bpy.ops.mesh.primitive_cube_add()
    bulb = bpy.context.active_object
    bulb.name = "Bulb"
    bulb.parent = lamp
    dial = bpy.data.objects.new("Dial", None)
    bpy.context.scene.collection.objects.link(dial)
    dial["highlight"] = 0.0
    dropped_fbx = os.path.join(tmp, "dropped_channels.fbx")
    FbxUtils.apply_takes([("ShotA", 1, 30), ("ShotB", 31, 60)])
    try:
        FbxUtils.export(
            filepath=dropped_fbx,
            objects=[lamp, bulb, dial],
            bake_anim=True,
            use_custom_props=True,
        )
    finally:
        FbxUtils.reset_takes()
    ptk.FbxMedia.drop_takes(dropped_fbx, names=["Scene"])
    add_property_curves(
        dropped_fbx,
        {
            "ShotA": {
                ("Lamp", "opacity"): [(1, 0.0, LIN), (15, 1.0, LIN), (30, 1.0, LIN)],
                ("Dial", "highlight"): [(5, 0.0, CUBIC_USER), (10, 1.0, CUBIC_USER)],
            },
            "ShotB": {
                ("Lamp", "opacity"): [(31, 1.0, CONST), (45, 0.0, LIN), (60, 0.0, LIN)]
            },
        },
    )
    fixture = ptk.FbxFile.load(dropped_fbx).take_keys(("Visibility",), user=True)
    check(
        "the fixture: two shots keying Visibility and the user properties, merged "
        "on import",
        ptk.FbxFile.load(dropped_fbx).take_layout()["kind"] == "merged"
        and {k[:2] for k in fixture.get("ShotA", {})}
        == {("Lamp", "Visibility"), ("Lamp", "opacity"), ("Dial", "highlight")}
        and {k[:2] for k in fixture.get("ShotB", {})}
        == {("Lamp", "Visibility"), ("Lamp", "opacity")},
        {t: sorted(k[:2] for k in c) for t, c in fixture.items()},
    )
    probe = list(range(1, 61, 3))
    want_hidden = [f for f in probe if 10 <= f < 20 or 40 <= f < 50]
    # The premise, pinned: the stock importer drops every one of them.
    fresh()
    bpy.ops.wm.fbx_import(filepath=dropped_fbx, anim_offset=0.0)
    stock = {
        "curves": sorted(
            (o.name, fc.data_path)
            for o in bpy.data.objects
            for a in [o.animation_data.action if o.animation_data else None]
            for fc in (action_fcurves(a) if a else ())
            if fc.data_path
            in ('["opacity"]', '["highlight"]', "hide_render", "hide_viewport")
        ),
        "opacity": bpy.data.objects["Lamp"].get("opacity"),
        "hide": (
            bpy.data.objects["Lamp"].hide_render,
            bpy.data.objects["Lamp"].hide_viewport,
        ),
        "unkeyed": [n for n in ("Bulb", "Dial") if played(n) is None],
    }
    check(
        "the stock importer drops Visibility and the user-property curves",
        stock["curves"] == [] and stock["opacity"] is not None,
        stock,
    )
    check(
        "the fixture: the child and the property-only object key no transform",
        stock["unkeyed"] == ["Bulb", "Dial"],
        stock,
    )
    fresh()
    _created, logged = import_logged(dropped_fbx)
    lamp, bulb, dial = (bpy.data.objects[n] for n in ("Lamp", "Bulb", "Dial"))
    check(
        "dropped channels: the opacity curve plays, both shots' keys, each "
        "key's own interpolation",
        fcurve_keys(lamp, '["opacity"]')
        == [
            (1.0, 0.0, "LINEAR"),
            (15.0, 1.0, "LINEAR"),
            (30.0, 1.0, "LINEAR"),
            (31.0, 1.0, "CONSTANT"),
            (45.0, 0.0, "LINEAR"),
            (60.0, 0.0, "LINEAR"),
        ],
        fcurve_keys(lamp, '["opacity"]'),
    )
    check(
        "dropped channels: Visibility plays as stepped hide_render + hide_viewport",
        hidden_at(lamp, probe)
        == {"hide_render": want_hidden, "hide_viewport": want_hidden}
        and {i for _f, _v, i in fcurve_keys(lamp, "hide_render")} == {"CONSTANT"},
        f"{hidden_at(lamp, probe)} {fcurve_keys(lamp, 'hide_render')}",
    )
    check(
        "dropped channels: the child of a hidden node is hidden with it",
        hidden_at(bulb, probe)
        == {"hide_render": want_hidden, "hide_viewport": want_hidden},
        hidden_at(bulb, probe),
    )
    check(
        "dropped channels: an object keying only a custom property plays it",
        fcurve_keys(dial, '["highlight"]')
        == [(5.0, 0.0, "BEZIER"), (10.0, 1.0, "BEZIER")],
        fcurve_keys(dial, '["highlight"]'),
    )
    check(
        "dropped channels: one action per object, named for the take it plays",
        importer_actions() == ["Bulb|Take 001", "Dial|Take 001", "Lamp|Take 001"]
        and all(
            played(n) is not None and played(n).name == f"{n}|Take 001"
            for n in ("Lamp", "Bulb", "Dial")
        ),
        importer_actions(),
    )
    check(
        "dropped channels: static values stay as imported",
        abs(lamp["opacity"] - stock["opacity"]) < 1e-6
        and (lamp.hide_render, lamp.hide_viewport) == stock["hide"],
        f"{lamp['opacity']} {(lamp.hide_render, lamp.hide_viewport)} vs {stock}",
    )
    info = [m for lvl, m in logged if lvl == "INFO" and ": landed " in m]
    check(
        "dropped channels: one INFO line says what landed",
        len(info) == 1
        and "Visibility on 1 object(s), inherited by 1 more" in info[0]
        and "custom-property curve(s)" in info[0],
        logged,
    )
    # A caller that carries them itself (the bridge) lands none.
    fresh()
    import_logged(dropped_fbx, channels=())
    check(
        "channels=(): nothing the importer drops is landed",
        not fcurve_keys(bpy.data.objects["Lamp"], '["opacity"]')
        and not hidden_at(bpy.data.objects["Lamp"], probe)
        and played("Bulb") is None
        and played("Dial") is None,
        importer_actions(),
    )
    try:
        FbxUtils.import_fbx(dropped_fbx, channels=("visibility", "opacity"))
        check("an unknown channel family raises before importing", False)
    except ValueError:
        check("an unknown channel family raises before importing", True)
    # Two nodes of one name under two groups, shown and hidden at different times:
    # each takes its own curve, told by its id in the file (a production module
    # repeats hundreds of names; both were left unkeyed). Added: 2026-12-15
    fresh()
    bpy.context.scene.frame_start, bpy.context.scene.frame_end = 1, 30
    _twins = []
    for _n, _off in ((1, 10), (2, 20)):
        _side = bpy.data.objects.new(f"Side{_n}", None)
        _twin = bpy.data.objects.new(f"Blink{_n}", None)
        _twin.parent = _side
        for _o in (_side, _twin):
            bpy.context.scene.collection.objects.link(_o)
        for _f, _hide in ((1, False), (_off, True)):
            _twin.hide_render = _hide
            _twin.keyframe_insert("hide_render", frame=_f)
        _twin.hide_render = False
        _twins += [_side, _twin]
    twins_fbx = os.path.join(tmp, "repeated_name.fbx")
    FbxUtils.export(filepath=twins_fbx, objects=_twins, bake_anim=True)
    with open(twins_fbx, "rb") as _fh:
        _raw = _fh.read()
    with open(twins_fbx, "wb") as _fh:
        _fh.write(_raw.replace(b"Blink2\x00\x01Model", b"Blink1\x00\x01Model"))
    fresh()
    FbxUtils.import_fbx(twins_fbx)
    _hidden = {
        o.parent.name: hidden_at(o, (5, 15, 25)).get("hide_render")
        for o in bpy.data.objects
        if o.name.startswith("Blink")
    }
    check(
        "dropped channels: two nodes of one name each play their own visibility",
        _hidden == {"Side1": [15, 25], "Side2": [25]},
        _hidden,
    )

    # FBX hides a node with what is above it, so an object that keys its own shows
    # only while its ancestors do too: Blender inherits nothing, and one under a
    # hidden group stood on screen by its own keys. Fixed: 2026-12-15
    def _below(static=()):
        """What each node under a blinking group hides, of frames 5, 15 and 25,
        once *static* (names) are switched off with no keys."""
        fresh()
        bpy.context.scene.frame_start, bpy.context.scene.frame_end = 1, 30
        nodes = {}
        for name, parent, keys in (
            ("Group", None, ((1, False), (10, True), (20, False))),
            ("Own", "Group", ((1, False), (20, True))),
            ("OwnChild", "Own", ()),
            ("Within", "Group", ((1, False), (8, True), (22, False))),
            ("Helper", "Group", ()),
            ("HelperOwn", "Helper", ((1, True), (3, False))),
            ("Plain", "Group", ()),
            ("Free", None, ((1, False), (12, True))),
        ):
            node = nodes[name] = bpy.data.objects.new(name, None)
            bpy.context.scene.collection.objects.link(node)
            node.parent = nodes.get(parent)
            for frame, hide in keys:
                node.hide_render = hide
                node.keyframe_insert("hide_render", frame=frame)
            node.hide_render = False
            node.hide_viewport = name in static
        path = os.path.join(tmp, "hidden_below.fbx")
        FbxUtils.export(filepath=path, selection_only=False, bake_anim=True)
        fresh()
        FbxUtils.import_fbx(path)
        seen = {}
        for name in nodes:
            obj = bpy.data.objects[name]
            played_keys = hidden_at(obj, (5, 15, 25))
            seen[name] = {
                path: played_keys.get(path, [5, 15, 25] if getattr(obj, path) else [])
                for path in ("hide_render", "hide_viewport")
            }
        return {
            n: h["hide_render"] if h["hide_render"] == h["hide_viewport"] else h
            for n, h in seen.items()
        }

    _seen = _below()
    check(
        "dropped channels: an object with its own keys hides while what is above it does",
        (_seen["Own"], _seen["Within"], _seen["HelperOwn"]) == ([15, 25], [15], [15]),
        _seen,
    )
    check(
        "dropped channels: what hangs under it plays what it shows",
        (_seen["OwnChild"], _seen["Helper"], _seen["Plain"]) == ([15, 25], [15], [15]),
        _seen,
    )
    check(
        "dropped channels: an object nothing above hides keeps its own keys",
        _seen["Free"] == [15, 25] and _seen["Group"] == [15],
        _seen,
    )
    _seen = _below(static=("Helper",))
    check(
        "dropped channels: a node switched off with no keys stays off under a group "
        "that shows, and so does what it holds, keyed or not",
        (_seen["Helper"], _seen["HelperOwn"], _seen["Plain"])
        == ([5, 15, 25], [5, 15, 25], [15]),
        _seen,
    )

    # A skin deforms by the method its file states, Maya's dual quaternion one by
    # Preserve Volume: Blender's importer reads none, so each arrived linear. Added:
    # 2026-12-15
    def state_skinning(path, words):
        """Write each skin's ``SkinningType`` into *path* (``{mesh: word}``), as
        another application's exporter would: a skin with no word here states none."""
        root, version = _fbx_parse.parse(path)
        find, finds = FbxUtils._find_elem, FbxUtils._find_elems
        objects_el = find(root, b"Objects")
        links = [
            (c.props[1], c.props[2])
            for c in find(root, b"Connections").elems
            if c.props[0] == b"OO"
        ]
        names = {
            e.props[0]: e.props[1].split(b"\x00\x01")[0].decode()
            for e in finds(objects_el, b"Model")
        }
        meshes = {child: names[parent] for child, parent in links if parent in names}
        skins = {child: meshes[parent] for child, parent in links if parent in meshes}
        for skin in finds(objects_el, b"Deformer"):
            word = words.get(skins.get(skin.props[0])) if skin.props[2] == b"Skin" else None
            skin.elems[:] = [e for e in skin.elems if e.id != b"SkinningType"]
            if word:
                skin.elems.append(FbxUtils._make_parsed(_fbx_parse, b"SkinningType", [word], b"S"))
        enc = _fbx_encode.FBXElem(b"")
        for child in root.elems:
            enc.elems.append(FbxUtils._parsed_to_encode(child, _fbx_encode))
        _fbx_encode.write(path, enc, version)

    fresh()
    _rig = bpy.data.objects.new("Rig", bpy.data.armatures.new("Rig"))
    bpy.context.scene.collection.objects.link(_rig)
    bpy.context.view_layer.objects.active = _rig
    bpy.ops.object.mode_set(mode="EDIT")
    _bone = _rig.data.edit_bones.new("Bend")
    _bone.head, _bone.tail = (0, 0, 0), (0, 0, 1)
    bpy.ops.object.mode_set(mode="OBJECT")
    _skins = []
    for _name in ("Dual", "Plain", "Unsaid"):
        bpy.ops.mesh.primitive_cube_add()
        _cube = bpy.context.object
        _cube.name, _cube.parent = _name, _rig
        _cube.vertex_groups.new(name="Bend").add(range(8), 1.0, "REPLACE")
        _cube.modifiers.new("Armature", "ARMATURE").object = _rig
        _skins.append(_cube)
    skins_fbx = os.path.join(tmp, "skinning.fbx")
    FbxUtils.export(
        filepath=skins_fbx, objects=[_rig, *_skins], object_types={"ARMATURE", "MESH"}
    )
    state_skinning(skins_fbx, {"Dual": b"DualQuaternion", "Plain": b"Linear"})
    fresh()
    bpy.ops.mesh.primitive_cube_add()
    bpy.context.object.name = "Dual"  # the file's takes the clash name
    FbxUtils.import_fbx(skins_fbx)
    _volume = {
        o.name: [m.use_deform_preserve_volume for m in o.modifiers if m.type == "ARMATURE"]
        for o in bpy.data.objects
        if o.type == "MESH"
    }
    check(
        "a skin deforms by the method its FBX states, dual quaternion by Preserve Volume",
        _volume == {"Dual": [], "Dual.001": [True], "Plain": [False], "Unsaid": [False]},
        _volume,
    )
    # A keyed enum the importer made a string (use_custom_props_enum_as_string,
    # its default) is no channel: landed as a float, the static value put back
    # after keying left its curve on a string property. Added: 2026-10-19
    fresh()
    switch = bpy.data.objects.new("Switch", None)
    bpy.context.scene.collection.objects.link(switch)
    switch["space"], switch["opacity"] = "World", 1.0
    _vis, _props = FbxUtils._take_channels(
        [
            {
                ("Switch", "space", "d|space"): [[0, 1.0, "step"]],
                ("Switch", "opacity", "d|opacity"): [[0, 0.5, "linear"]],
            }
        ],
        lambda target: switch if target == "Switch" else None,
        1.0,
        0.0,
        set(),
    )
    check(
        "a property the importer made a string (an enum) lands no curve",
        sorted(_props.get(switch, {})) == ["opacity"],
        _props,
    )

    # A clip library: the take that plays keys no custom property, a stashed
    # alternative does -- its curve rides its Key Stash clip, and the playing
    # action gains none.
    fresh()
    clip_obj = bpy.data.objects.new("Clip", None)
    bpy.context.scene.collection.objects.link(clip_obj)
    clip_obj["opacity"] = 0.25
    for act_name, rate in (("Walk", 0.1), ("Run", 0.3)):
        act = bpy.data.actions.new(act_name)
        clip_obj.animation_data_create()
        clip_obj.animation_data.action = act
        for f in range(1, 21):
            clip_obj.location.x = f * rate
            clip_obj.keyframe_insert("location", index=0, frame=f)
    clip_obj.select_set(True)
    clips_fbx = os.path.join(tmp, "dropped_channels_library.fbx")
    bpy.ops.export_scene.fbx(
        filepath=clips_fbx,
        use_selection=True,
        object_types={"EMPTY"},
        use_custom_props=True,
        bake_anim=True,
        bake_anim_use_all_actions=True,
        bake_anim_use_nla_strips=False,
    )
    clips_layout = ptk.FbxFile.load(clips_fbx).take_layout()
    plays, alt = clips_layout["live"][:1], clips_layout["stash"][:1]
    if alt:
        add_property_curves(
            clips_fbx,
            {alt[0]: {("Clip", "opacity"): [(1, 1.0, LIN), (20, 0.0, LIN)]}},
        )
    fresh()
    import_logged(clips_fbx)
    clip_obj = bpy.data.objects["Clip"]
    stashed = {c.label: c for c in KeyStash.active().clips}
    rec = next(
        (
            r
            for r in (stashed[alt[0]].curves if alt and alt[0] in stashed else ())
            if r["data_path"] == '["opacity"]'
        ),
        None,
    )
    parked_keys = []
    parked_act = bpy.data.actions.get(rec["action"]) if rec else None
    for fc in action_fcurves(parked_act) if parked_act else ():
        if fc.data_path == '["opacity"]':
            parked_keys = [(round(k.co.x, 3), k.co.y) for k in fc.keyframe_points]
    played_opacity = fcurve_keys(clip_obj, '["opacity"]')
    check(
        "a stashed take's custom-property curve rides its clip; the take that "
        "plays gains none",
        plays
        and alt
        and parked_keys == [(1.0, 1.0), (20.0, 0.0)]
        and not played_opacity
        and abs(clip_obj["opacity"] - 0.25) < 1e-6,
        f"layout={clips_layout['kind']} {plays} {alt} parked={parked_keys} "
        f"played={played_opacity} static={clip_obj.get('opacity')}",
    )
    reset_stash()
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, 30

    # ---- skins beside their armatures keep every motion (2026-10-11) --------
    # A Maya payload leaves each skeleton at the scene root beside the mesh it
    # deforms. Blender's importer binds such a mesh UNDER its armature at the
    # FBX bind matrix and, by design, reads no animation on it -- a skinned
    # mesh's own node transform is ignored by FBX and glTF skinning too (on the
    # production assembly those channels were constant). What must not be lost
    # is the skin's MOTION: every vertex, at every frame of every shot, where
    # the skeleton puts it. Stock, half the sibling skins stayed unbound (no
    # Armature modifier, frozen) and one shot played (SIBLING_ARMATURES + the
    # take merge); measured on this fixture: 2.0 m and 1.54 m off.
    import numpy as _np

    def skin_scene(count=4):
        fresh()
        bpy.context.scene.frame_start, bpy.context.scene.frame_end = 1, 30
        objects = []
        for i in range(count):
            data = bpy.data.armatures.new(f"Rig_{i}")
            arm = bpy.data.objects.new(f"Rig_{i}", data)
            bpy.context.scene.collection.objects.link(arm)
            arm.location.x = i * 3.0
            bpy.context.view_layer.objects.active = arm
            bpy.ops.object.mode_set(mode="EDIT")
            root = data.edit_bones.new("root")
            root.head, root.tail = (0, 0, 0), (0, 0, 0.5)
            tip = data.edit_bones.new("tip")
            tip.head, tip.tail = (0, 0, 0.5), (0, 0, 1)
            tip.parent = root
            bpy.ops.object.mode_set(mode="OBJECT")
            for frame, travel, bend in ((1, 0.0, 0.0), (30, 2.0, 0.8)):
                arm.pose.bones["root"].location.y = travel
                arm.pose.bones["root"].keyframe_insert("location", index=1, frame=frame)
                arm.pose.bones["tip"].rotation_mode = "XYZ"
                arm.pose.bones["tip"].rotation_euler.x = bend
                arm.pose.bones["tip"].keyframe_insert(
                    "rotation_euler", index=0, frame=frame
                )
            bpy.ops.mesh.primitive_cylinder_add(
                vertices=8, radius=0.2, depth=1.0, location=(i * 3.0, 0, 0.5)
            )
            skin = bpy.context.active_object
            skin.name = f"Loom_{i}"  # sorts ahead of its rig: the Maya root order
            lower, upper = (
                skin.vertex_groups.new(name="root"),
                skin.vertex_groups.new(name="tip"),
            )
            for v in skin.data.vertices:
                group = lower if (skin.matrix_world @ v.co).z < 0.5 else upper
                group.add([v.index], 1.0, "REPLACE")
            skin.modifiers.new("Armature", "ARMATURE").object = arm
            objects += [arm, skin]
        return objects

    skin_frames = (1, 5, 10, 20, 25, 30)

    def skin_positions(names):
        found = {}
        for frame in skin_frames:
            bpy.context.scene.frame_set(frame)
            graph = bpy.context.evaluated_depsgraph_get()
            for name in names:
                evaluated = bpy.data.objects[name].evaluated_get(graph)
                mesh = evaluated.to_mesh()
                world = _np.array(evaluated.matrix_world)
                co = _np.array([v.co[:] for v in mesh.vertices])
                found[(name, frame)] = co @ world[:3, :3].T + world[:3, 3]
                evaluated.to_mesh_clear()
        return found

    skin_objects = skin_scene()
    skins = [o.name for o in skin_objects if o.type == "MESH"]
    skin_truth = skin_positions(skins)
    skin_fbx = os.path.join(tmp, "sibling_skins.fbx")
    FbxUtils.apply_takes([("a", 1, 10), ("b", 20, 30)])
    try:
        FbxUtils.export(
            filepath=skin_fbx,
            objects=skin_objects,
            bake_anim=True,
            object_types={"MESH", "ARMATURE", "EMPTY"},
        )
    finally:
        FbxUtils.reset_takes()
    ptk.FbxMedia.drop_takes(skin_fbx, names=["Scene"])  # Shots Only
    fresh()
    FbxUtils.import_fbx(skin_fbx)
    bound = [
        n
        for n in skins
        if n in bpy.data.objects
        and any(
            m.type == "ARMATURE" and m.object for m in bpy.data.objects[n].modifiers
        )
    ]
    landed = skin_positions([n for n in skins if n in bpy.data.objects])
    skin_error = {
        n: max(
            float(_np.abs(landed[(n, f)] - skin_truth[(n, f)]).max())
            if (n, f) in landed and landed[(n, f)].shape == skin_truth[(n, f)].shape
            else float("inf")
            for f in skin_frames
        )
        for n in skins
    }
    check(
        "sibling skins: every skin binds to its armature",
        bound == skins,
        f"{bound} of {skins}",
    )
    check(
        "sibling skins: every vertex follows its skeleton through both shots",
        all(err < 1e-4 for err in skin_error.values()),
        {n: round(e, 5) for n, e in skin_error.items()},
    )
    fresh()
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, 30

    # ---- upstream patches: still needed, and still working ------------------
    from blendertk.env_utils.upstream_patches import (
        ORTHO_WRITTEN,
        PROPERTY_REPRS,
        SKIN_METHODS,
        TURNED_PARENTS,
        _beam_child,
        _written_properties,
        _written_skins,
        _written_spot,
        _written_zoom,
    )

    # The sweep. Every patch declares a probe that reproduces the defect against
    # the STOCK code, so the release that fixes one upstream makes this fail and
    # names the patch to delete -- which is the only reason a monkey patch here
    # ever gets removed.
    for patch in ptk.UpstreamPatch.registry():
        check(
            f"upstream patch still needed: {patch.name}",
            patch.available and patch.still_needed(),
            f"{patch.target} -- if upstream fixed this, DELETE the patch and this "
            "check goes with it",
        )

    # ...and the replacement actually corrects it, on the same fixture the probe
    # measured, so the two can never drift apart (``test_fbx_landing`` holds the
    # stand-ins for Blender's compiled importer to theirs).
    # What hangs under a light is written in the light's FBX frame: 1 m down a
    # spot's beam is its -Y.
    with TURNED_PARENTS.applied() as active:
        got = _beam_child()
    check(
        "a spot's child is written down the spot's FBX beam",
        active and max(abs(a - b) for a, b in zip(got, (0.0, -1.0, 0.0))) < 1e-4,
        got,
    )

    # A custom property FBX cannot hold is left out, not written as a repr; a
    # string still goes as it is.
    with PROPERTY_REPRS.applied() as active:
        got = _written_properties()
    check(
        "a group and an ID pointer custom property are left out of the FBX, a string kept",
        active and set(got) == {"text"},
        got,
    )

    # Added: 2026-12-15. A skin states the method it deforms by, and an
    # orthographic camera's zoom counts views 30 cm wide, as the FBX SDK means both.
    with SKIN_METHODS.applied() as active:
        got = _written_skins()
    check(
        "a skin is written with the method its Armature modifier deforms by",
        active and got == {"twisted": "dualQuaternion", "bent": "classicLinear"},
        got,
    )
    with ORTHO_WRITTEN.applied() as active:
        got = [round(_written_zoom(*size), 4) for size in ((1920, 1080), (1080, 1920))]
    check(
        "an orthographic camera's FBX zoom is its view's width, in a tall picture too",
        active and got == [5.0, 2.8125],
        got,
    )

    # The glTF writer's spot, once pythontk states it: an inner angle below the
    # outer and a color within 0 to 1, as KHR_lights_punctual holds them.
    got = _written_spot(restated=True)
    check(
        "a spot the glTF writer wrote against the spec is stated within it",
        got["spot"]["innerConeAngle"] < got["spot"]["outerConeAngle"] and max(got["color"]) <= 1.0,
        got,
    )

    # Keys arrive as they were set: two keys each, eased (flat tangents), one of
    # them two whole turns.
    # Blender writes linear keys alone, so the file's own bytes are set.
    fresh()
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, 31
    bpy.ops.mesh.primitive_cube_add()
    mover = bpy.context.active_object
    mover.name = "Mover"
    for frame, x, turn in ((1, 0.0, 0.0), (31, 4.0, 1.0)):
        mover.location.x, mover.rotation_euler.z = x, turn
        mover.keyframe_insert("location", index=0, frame=frame)
        mover.keyframe_insert("rotation_euler", index=2, frame=frame)
    eased_fbx = os.path.join(tmp, "eased.fbx")
    FbxUtils.export(
        filepath=eased_fbx, objects=[mover], bake_anim=True, bake_anim_step=30.0, bake_anim_simplify_factor=0.0
    )
    with open(eased_fbx, "rb") as fh:
        raw = fh.read()

    def edited(raw, name, code, count, edit):
        """*raw* with each ``name`` array of *count* values passed through *edit*."""
        head = name + code.encode() + struct.pack("<III", count, 0, 4 * count)
        first, *rest = raw.split(head)
        fmt, size = f"<{count}{code}", 4 * count
        return first + b"".join(
            head + struct.pack(fmt, *edit(struct.unpack(fmt, part[:size]))) + part[size:] for part in rest
        )

    # Cubic, its tangents the writer's zeros; and the turn of one radian made two whole ones.
    raw = edited(raw, b"KeyAttrFlags", "i", 1, lambda _flags: (0x00000408,))
    raw = edited(
        raw, b"KeyValueFloat", "f", 2, lambda v: (0.0, 720.0) if abs(v[1] - math.degrees(1.0)) < 1e-3 else v
    )
    with open(eased_fbx, "wb") as fh:
        fh.write(raw)
    fresh()
    FbxUtils.import_fbx(eased_fbx)
    mover = bpy.data.objects["Mover"]
    curves = {(fc.data_path, fc.array_index): fc for fc in btk.AnimUtils.get_fcurves([mover])}
    ease = [3 * s * s - 2 * s**3 for s in (0.0, 0.25, 0.5, 1.0)]
    frames = (1.0, 8.5, 16.0, 31.0)
    moved = [curves["location", 0].evaluate(f) for f in frames]
    turned = [curves["rotation_euler", 2].evaluate(f) for f in frames]
    check(
        "an object's eased move arrives eased",
        all(abs(got - 4.0 * want) < 1e-3 for got, want in zip(moved, ease)),
        moved,
    )
    check(
        "an object's whole turns arrive, eased",
        all(abs(abs(got) - 4 * math.pi * want) < 1e-3 for got, want in zip(turned, ease)),
        turned,
    )
    check(
        "on the two keys the file has",
        {len(fc.keyframe_points) for fc in curves.values()} == {2},
        {k: len(fc.keyframe_points) for k, fc in curves.items()},
    )

    # Blender's importer glues a bone's head to a tail that ends on it, and a
    # glued bone ignores its location: a joint that slides (a telescoping arm,
    # measured 2026-12-15: 5.8 cm off) stayed put, its keys all there. A joint
    # that only turns keeps its glue.
    fresh()
    slide_arm = bpy.data.objects.new("SlideRig", bpy.data.armatures.new("SlideRig"))
    bpy.context.scene.collection.objects.link(slide_arm)
    bpy.context.view_layer.objects.active = slide_arm
    bpy.ops.object.mode_set(mode="EDIT")
    slide_above = None
    for index, name in enumerate(("slide_root", "slide_turns", "slide_slides", "slide_end")):
        ebone = slide_arm.data.edit_bones.new(name)
        ebone.head, ebone.tail, ebone.parent = (0, 0, index), (0, 0, index + 1), slide_above
        slide_above = ebone
    bpy.ops.object.mode_set(mode="OBJECT")
    for frame, turn, slide in ((1, 0.0, 0.0), (20, 0.4, 0.5), (40, 0.1, 0.2)):
        bone = slide_arm.pose.bones["slide_turns"]
        bone.rotation_mode, bone.rotation_euler = "XYZ", (turn, 0.0, 0.0)
        bone.keyframe_insert("rotation_euler", frame=frame)
        bone = slide_arm.pose.bones["slide_slides"]
        bone.location = (0.0, slide, 0.0)
        bone.keyframe_insert("location", frame=frame)

    def slide_heads(arm):
        heads = {}
        for frame in (1, 20, 40):
            bpy.context.scene.frame_set(frame)
            bpy.context.view_layer.update()
            heads[frame] = (arm.matrix_world @ arm.pose.bones["slide_slides"].matrix).translation.copy()
        return heads

    slide_want = slide_heads(slide_arm)
    slide_fbx = os.path.join(tmp, "slide.fbx")
    bpy.ops.export_scene.fbx(filepath=slide_fbx, bake_anim=True, bake_anim_simplify_factor=0.0, add_leaf_bones=False)
    fresh()
    # Blender's exporter writes a frame early, which its importer's own offset takes back.
    slide_got = [
        o
        for o in FbxUtils.import_fbx(slide_fbx, automatic_bone_orientation=True, anim_offset=1.0)
        if o.type == "ARMATURE"
    ][0]
    slide_off = {f: (p - slide_want[f]).length for f, p in slide_heads(slide_got).items()}
    check(
        "a joint that slides from its parent's end slides in Blender",
        max(slide_off.values()) < 1e-4,
        str({f: round(d, 5) for f, d in slide_off.items()}),
    )
    slide_glued = {b.name: b.use_connect for b in slide_got.data.bones if b.parent}
    check(
        "only the joint that slides is let go of its parent's end",
        slide_glued == {"slide_turns": True, "slide_slides": False, "slide_end": True},
        str(slide_glued),
    )

    # Every import reads a node's turn order as its file states it (the FBX's
    # own ``RotationOrder``), the bridge's and a plain one alike: one reading
    # of one file, whoever opens it. A bone a file keys in Euler turns so,
    # where Blender's own importer leaves its quaternion.
    fresh()
    order_arm = bpy.data.objects.new("OrderRig", bpy.data.armatures.new("OrderRig"))
    bpy.context.scene.collection.objects.link(order_arm)
    bpy.context.view_layer.objects.active = order_arm
    bpy.ops.object.mode_set(mode="EDIT")
    order_root = order_arm.data.edit_bones.new("order_root")
    order_root.head, order_root.tail = (0, 0, 0), (0, 0, 1)
    order_limb = order_arm.data.edit_bones.new("order_limb")
    order_limb.head, order_limb.tail, order_limb.parent = (0, 0, 1), (0, 0, 2), order_root
    bpy.ops.object.mode_set(mode="OBJECT")
    order_bone = order_arm.pose.bones["order_limb"]
    order_bone.rotation_mode = "XYZ"
    for frame, value in ((1, 0.0), (20, 1.2), (40, 0.3)):
        order_bone.rotation_euler = (value, 0.0, 0.0)
        order_bone.keyframe_insert("rotation_euler", frame=frame)
    order_fbx = os.path.join(tmp, "turn_order.fbx")
    bpy.ops.export_scene.fbx(filepath=order_fbx, bake_anim=True)
    fresh()
    arrived = [o for o in FbxUtils.import_fbx(order_fbx) if o.type == "ARMATURE"]
    order_modes = {b.name: b.rotation_mode for b in arrived[0].pose.bones} if arrived else {}
    check(
        "every import turns a keyed bone in its file's order, a still one as Blender does",
        order_modes.get("order_limb") == "XYZ" and order_modes.get("order_root") == "QUATERNION",
        order_modes,
    )

    # ---- every record states its lengths in meters, as the geometry lands --
    # Mirror of mayatk's TestRecordUnits. bpy answers every length in Blender
    # units (BU) and converts nothing; the Scene Exporter sets the scene's
    # units before it runs the producers (``set_linear_unit``) and the FBX
    # write scales the geometry by them (``apply_unit_scale``): a BU is written
    # as ``scale_length`` meters, or one meter under a unit system of None
    # (io_scene_fbx ``units_blender_to_fbx_factor``). So a record states each
    # length in meters (lightmaps and shadows version 4: the frame, no
    # ``unit_scale``): the BU the tool used times the meters per BU in effect
    # when it is PRODUCED, whatever scale the tool ran under (the probe kept
    # the bake's: a centimeter bake exported in meters stood 100x too near).
    # The articulation record is in glTF's frame too, each length the FBX's
    # own value (BU, whatever the unit) x 0.01 (``ArticulatedRig.unit_scale``),
    # so it ships the same numbers under every setting. Moved to meters:
    # 2026-12-05.
    import json as _ru_json

    from blendertk.env_utils._env_utils import EnvUtils
    from blendertk.light_utils.lightmap_baker.lightmap_records import LightmapRecords
    from blendertk.node_utils.data_nodes import DataNodes as _RuDataNodes
    from blendertk.rig_utils.articulated_rig import ArticulatedRig
    from blendertk.rig_utils.shadow_rig import ShadowRig

    #: The producers whose records carry no length, and what they carry
    #: instead. A new producer belongs here or in ``ru_fixtures``.
    RU_UNITLESS = {
        ptk.SceneRecords.SHOTS.key: "frames, with their fps",
        ptk.SceneRecords.VISIBILITY.key: "frames with their fps, and colors",
        ptk.SceneRecords.AUDIO.key: "seconds and file names",
        ptk.SceneRecords.MATERIALS.key: "factors and file names",
        ptk.SceneRecords.LODS.key: "node names and screen-height fractions",
    }
    #: The scale each fixture is authored under.
    RU_AUTHORED = (1.0, 0.01)
    #: ``(unit system, scale_length) -> meters per BU`` the FBX write uses.
    RU_PRODUCED = {("METRIC", 1.0): 1.0, ("METRIC", 0.01): 0.01, ("NONE", 0.01): 1.0}
    ru_store = ptk.TempArtifacts("btk_record_units", policy="session")
    ru_dir = ru_store.dir_path()
    ru_pin = _RuDataNodes._session_root
    EnvUtils.set_current_workspace(ru_dir)  # the shadow rig writes its maps there

    def ru_file(name):
        """An empty stand-in for a baked map: the records name it, nothing reads it."""
        path = os.path.join(ru_dir, name)
        open(path, "wb").close()
        return path

    def ru_cube(name, location, size=2.0):
        bpy.ops.mesh.primitive_cube_add(size=size, location=location)
        obj = bpy.context.active_object
        obj.name = name
        return obj

    def ru_lightmaps():
        """A marked bench, and a probe recorded at a point and a box, in BU."""
        bench = ru_cube("Bench", (0.0, 0.0, 1.0))
        btk.UvUtils.create_lightmap_uvs([bench], quiet=True)
        LightmapRecords.commit({bench.name: ru_file("Bench_Lightmap.exr")})
        LightmapRecords.commit_probe(
            ru_file("Bench_Probe.exr"),
            (0.0, 1.2, 0.5),
            [(-2.0, 0.0, -1.0), (2.0, 2.5, 1.5)],
        )

    def ru_lightmap_scaled(payload, factor):
        """*payload* with each of its lengths times *factor*."""
        probe = payload["probe"]
        probe["position"] = [c * factor for c in probe["position"]]
        probe["box"] = {k: [c * factor for c in v] for k, v in probe["box"].items()}
        return payload

    ru_shadow_maps = []

    def ru_shadows():
        """A horizon shadow rig on a box, its ground raised off the world's.
        The last build's maps go first: its file is gone, and to this one they
        are another file's, which a rig never writes over
        (``ShadowRig._free_path``) -- a ``_1`` name, a record unlike the last."""
        for path in ru_shadow_maps:
            if os.path.exists(path):
                os.remove(path)
        ru_shadow_maps.clear()
        box = ru_cube("Box", (0.0, 0.0, 1.5))
        bpy.context.view_layer.update()
        rig = ShadowRig.create(
            [box],
            light_pos=(5.0, 5.0, 10.0),
            texture_res=32,
            ground_height=0.25,
            rig_type="horizon",
            horizon_size=32,
            horizon_spans=2,
        )
        ru_shadow_maps.extend(p for p in (rig.texture_path, rig.horizon_path) if p)

    def ru_shadow_scaled(payload, factor):
        """*payload* with each of its lengths times *factor*: the source ramp
        is a centimeter whatever the unit (``ptk.ShadowRecord.SOURCE_RAMP``)."""
        for plane in payload["planes"]:
            for key in ("source_size", "ground", "radius", "height", "fade_height"):
                plane[key] *= factor
            horizon = plane.get("horizon")
            if horizon:
                horizon["bounds"] = [c * factor for c in horizon["bounds"]]
                horizon["height_scale"] *= factor
        return payload

    def ru_articulation():
        """A hinge and a slide, a limit typed on each (degrees, BU), then each
        max taken from a pose."""
        names = []
        for i, x in enumerate((0.0, 4.0, 8.0)):
            names.append(ru_cube(f"RU{i}", (x, 0.0, 0.0), size=1.5).name)
        joints = [
            {
                "link": i,
                "parent": i - 1,
                "type": kind,
                "position": [4.0 * i - 2.0, 0.0, 0.0],
                "aim": [1.0, 0.0, 0.0],
                "normal": [0.0, 0.0, 1.0],
                "limits": limits,
                "size": 1.0,
            }
            for i, kind, limits in (
                (1, "hinge", {"rz": [-30.0, 45.0]}),
                (2, "slide", {"tx": [-1.0, 2.0]}),
            )
        ]
        rig = ArticulatedRig.create(
            [[n] for n in names], joints, name="units", end_control=False
        )
        hinge, slide = (j["id"] for j in rig.spec["joints"])
        rig.set_state([20.0, 1.5], key=False)  # model order: degrees, BU
        rig.set_limit_from_pose(hinge, "rz", "max")
        rig.set_limit_from_pose(slide, "tx", "max")

    #: key -> (fixture, how its lengths scale with the meters per BU of the
    #: write, or None for a record that ships the same numbers under every
    #: setting: articulation v2, in meters as the file frames each joint --
    #: 0.01 per BU whatever the unit, ArticulatedRig.unit_scale).
    ru_fixtures = {
        ptk.SceneRecords.LIGHTMAPS.key: (ru_lightmaps, ru_lightmap_scaled),
        ptk.SceneRecords.SHADOWS.key: (ru_shadows, ru_shadow_scaled),
        ptk.SceneRecords.ARTICULATION.key: (ru_articulation, None),
    }

    def ru_differences(want, got, where, out):
        """Every place *got* differs from *want* (floats to the records' 6 places)."""
        if isinstance(want, dict):
            if not isinstance(got, dict) or sorted(want) != sorted(got):
                out.append(f"{where}: keys {sorted(want)} vs {got!r}")
                return out
            for k in want:
                ru_differences(want[k], got[k], f"{where}.{k}", out)
        elif isinstance(want, list):
            if not isinstance(got, list) or len(want) != len(got):
                out.append(f"{where}: {want!r} vs {got!r}")
                return out
            for i, (a, b) in enumerate(zip(want, got)):
                ru_differences(a, b, f"{where}[{i}]", out)
        elif isinstance(want, float) or isinstance(got, float):
            if not isinstance(got, (int, float)) or abs(float(want) - float(got)) > (
                2e-6 + 1e-6 * abs(float(want))
            ):
                out.append(f"{where}: {want} vs {got}")
        elif want != got:
            out.append(f"{where}: {want!r} vs {got!r}")
        return out

    def ru_unit_scales(payload, where="", out=None):
        """``(where, unit_scale)`` of every ``unit_scale`` in *payload*."""
        out = [] if out is None else out
        if isinstance(payload, dict):
            if "unit_scale" in payload:
                out.append((where or "payload", payload["unit_scale"]))
            for k, v in payload.items():
                ru_unit_scales(v, f"{where}.{k}", out)
        elif isinstance(payload, list):
            for i, v in enumerate(payload):
                ru_unit_scales(v, f"{where}[{i}]", out)
        return out

    def ru_produce(key):
        """``{(authored scale, (system, produced scale)): payload}`` for *key*."""
        fixture, _metres = ru_fixtures[key]
        payloads = {}
        for authored in RU_AUTHORED:
            bpy.ops.wm.read_factory_settings(use_empty=True)
            bpy.context.scene.unit_settings.scale_length = authored
            fixture()
            for setting in RU_PRODUCED:
                units = bpy.context.scene.unit_settings
                units.system, units.scale_length = setting
                (producer,) = FbxUtils.producers([key]).values()
                record = producer(FbxUtils.export_context())
                payloads[(authored, setting)] = (
                    _ru_json.loads(record.text) if record is not None else None
                )
        return payloads

    def ru_copy(payload):
        return _ru_json.loads(_ru_json.dumps(payload))

    check(
        "record units: every producer is measured or declared unitless",
        {spec.key for spec in FbxUtils.PRODUCERS}
        == set(RU_UNITLESS) | set(ru_fixtures),
        sorted({spec.key for spec in FbxUtils.PRODUCERS}),
    )
    ru_payloads = {}
    for ru_key, (_fixture, ru_scaled) in ru_fixtures.items():
        try:
            payloads = ru_payloads[ru_key] = ru_produce(ru_key)
        except Exception:  # noqa: BLE001 -- one fixture's crash is its own FAIL
            check(f"record units: {ru_key} fixture runs", False, traceback.format_exc())
            continue
        reference = payloads[(1.0, ("METRIC", 1.0))]  # a BU is a meter: BU == m
        if reference is None or None in payloads.values():
            check(f"record units: {ru_key} fixture made a record", False, payloads)
            continue
        wrong, labels = [], []
        for (authored, setting), payload in payloads.items():
            where = f"authored {authored}, produced {setting}"
            labels += [(where, u) for u in ru_unit_scales(payload)]
            want = (
                reference
                if ru_scaled is None
                else ru_scaled(ru_copy(reference), RU_PRODUCED[setting])
            )
            ru_differences(want, payload, where, wrong)
        if ru_scaled is None:
            check(
                f"record units: {ru_key} ships the same numbers whatever the units, unlabelled",
                not wrong and not labels,
                "; ".join(wrong[:6]) or labels[:4],
            )
            continue
        check(
            f"record units: {ru_key} states its lengths in meters, as the geometry lands",
            not wrong,
            "; ".join(wrong[:6]),
        )
        check(
            f"record units: {ru_key} carries no unit_scale",
            not labels,
            labels[:4],
        )

    # Anchors: under a scale of 1 a record's lengths ARE the BU the tool used.
    ru_probe = (ru_payloads.get(ptk.SceneRecords.LIGHTMAPS.key) or {}).get(
        (0.01, ("METRIC", 1.0))
    ) or {}
    check(
        "record units: a centimeter bake's probe exported in meters stands where it was baked",
        "unit_scale" not in ru_probe
        and not ru_differences(
            {
                "position": [0.0, 1.2, 0.5],
                "box": {"min": [-2.0, 0.0, -1.0], "max": [2.0, 2.5, 1.5]},
            },
            {
                "position": (ru_probe.get("probe") or {}).get("position"),
                "box": (ru_probe.get("probe") or {}).get("box"),
            },
            "probe",
            [],
        ),
        ru_probe,
    )
    ru_rig = (ru_payloads.get(ptk.SceneRecords.ARTICULATION.key) or {}).get(
        (1.0, ("METRIC", 1.0))
    ) or {"rigs": [{"joints": []}]}
    ru_limits = {
        c["channel"]: [c["min"], c["max"]]
        for j in ru_rig["rigs"][0]["joints"]
        for c in j["channels"]
    }
    check(
        "record units: a limit typed and one taken from a pose ship as set (degrees, "
        "metres as the file frames a joint: 0.01 per BU)",
        not ru_differences(
            {"rz": [-30.0, 20.0], "tx": [-0.01, 0.015]}, ru_limits, "limits", []
        ),
        ru_limits,
    )

    # ---- every record a producer makes is one its declaration reads --------
    # The shared reader gate (``MeshConvert.glb_record``) refuses what a
    # record's declared shape refuses, so a producer drifting from its shape
    # ships a record nothing applies -- which a test pinning a copy of the
    # producer's own dict never sees. Every producer runs, through the
    # pipeline's own publish, on one small scene that gives each something to
    # say, and each record -- the handoff the commit stamps too -- is checked
    # against its declaration (``ptk.SceneRecords.problems``). Mirror of
    # mayatk's. Added: 2026-10-20
    import wave as _ev_wave

    from blendertk.anim_utils.shots._shots import ShotStore
    from blendertk.audio_utils._audio_utils import AudioUtils as _EvAudio
    from blendertk.mat_utils._mat_utils import MatUtils as _EvMatUtils
    from blendertk.mat_utils.emissive_groups import EmissiveGroups
    from blendertk.mat_utils.render_opacity.render_effects import RenderEffects

    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.scene.frame_start, bpy.context.scene.frame_end = 1, 40
    ru_lightmaps()
    ru_shadows()
    ru_articulation()
    ev_cube = ru_cube("EvCube", (0.0, 6.0, 1.0))
    ev_mat = bpy.data.materials.new("EvMat")
    _EvMatUtils.get_node_tree(ev_mat, create=True)
    next(n for n in ev_mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED").inputs[
        "Emission Strength"
    ].default_value = 1.0
    ev_cube.data.materials.append(ev_mat)
    ShotStore.clear_active()
    ShotStore.active().define_shot("Intro", 1, 20, objects=[ev_cube.name])
    RenderEffects.create([ev_cube])
    RenderEffects.key_fade([ev_cube], start=1, end=11, direction="out")
    EmissiveGroups.add_group("glow", {ev_cube.name: [0]})
    EmissiveGroups.key_weight("glow", value=0.0, frame=1)
    EmissiveGroups.key_weight("glow", value=1.0, frame=10)
    ev_wav = os.path.join(ru_dir, "ev_tone.wav")
    with _ev_wave.open(ev_wav, "wb") as ev_file:
        ev_file.setnchannels(1)
        ev_file.setsampwidth(2)
        ev_file.setframerate(8000)
        ev_file.writeframes(b"\x00\x00" * 800)
    _EvAudio.add_clip(ev_wav, frame_start=5, name="tone")
    from blendertk.edit_utils.lods import LodUtils as _EvLodUtils

    bpy.ops.mesh.primitive_uv_sphere_add(segments=32, ring_count=32, location=(0.0, -6.0, 1.0))
    bpy.context.active_object.name = "EvRock"
    _EvLodUtils.generate([bpy.context.active_object])

    # A field a record's shape no longer declares is pruned as the record
    # is made, with a warning (``RecordSpec.make``): what a producer still
    # writes ships nothing, but says so on every export. Added: 2026-10-20
    import logging as _ev_logging
    import warnings as _ev_warnings

    class _EvPruned(_ev_logging.Handler):
        """The shape-pruning warnings a publish logs."""

        def __init__(self):
            super().__init__(_ev_logging.WARNING)
            self.messages = []

        def emit(self, record):
            message = record.getMessage()
            if "left out what its shape does not declare" in message:
                self.messages.append(message)

    ev_pruned = _EvPruned()
    ev_log = _ev_logging.getLogger(ptk.SceneRecords.__module__)
    ev_log.addHandler(ev_pruned)
    try:
        with _ev_warnings.catch_warnings(record=True) as ev_warned:
            _ev_warnings.simplefilter("always")
            ev_snapshot = FbxUtils.publish()
        ev_log.removeHandler(ev_pruned)
        ev_retired = sorted(
            {
                str(w.message)
                for w in ev_warned
                if issubclass(w.category, DeprecationWarning)
            }
        )
        check(
            "...and no producer writes a field its record's shape does not "
            "declare (nothing pruned) or calls a retired API",
            not ev_pruned.messages and not ev_retired,
            {"pruned": ev_pruned.messages, "retired": ev_retired},
        )
        ev_made = {k for k, r in ev_snapshot.produced.items() if r is not None}
        check(
            "every record: each producer made one, on a scene giving each something to say",
            ev_made >= {spec.key for spec in FbxUtils.PRODUCERS}
            and not ev_snapshot.failed,
            f"made {sorted(ev_made)}; failed {sorted(ev_snapshot.failed)}",
        )
        ev_problems = {
            key: ptk.SceneRecords.problems(record.spec, record.payload)
            for key, record in ev_snapshot.produced.items()
            if record is not None
        }
        ev_problems[ptk.SceneRecords.HANDOFF.key] = ptk.SceneRecords.problems(
            ptk.SceneRecords.HANDOFF, ptk.SceneRecords.HANDOFF.load(_RuDataNodes)
        )
        check(
            "...and each, the handoff the commit stamps too, is one its declaration reads",
            not any(ev_problems.values()),
            {k: v for k, v in ev_problems.items() if v},
        )
    finally:
        ev_log.removeHandler(ev_pruned)
        _EvAudio.remove_all_clips()
        ShotStore.clear_active()

    EnvUtils.set_current_workspace(ru_pin)
    ru_store.cleanup()

    # ---- a scoped context names every object the write ships, and a scoped
    # hand-off ships the stored bake narrowed and keeps it whole (mirror of
    # mayatk's; measured 2026-10-31: the bridges shipped every object's
    # lightmaps and the other object's shadow plane). Added: 2026-10-31 -----
    from blendertk.node_utils.data_nodes import DataNodes as _ScDataNodes

    reset()
    sc_grp = bpy.data.objects.new("KEEP_grp", None)
    bpy.context.collection.objects.link(sc_grp)
    bpy.ops.mesh.primitive_cube_add()
    sc_keep = bpy.context.active_object
    sc_keep.name = "KEEP_cube"
    sc_keep.parent = sc_grp
    bpy.ops.mesh.primitive_cube_add()
    bpy.context.active_object.name = "DROP_cube"
    sc_ctx = FbxUtils.export_context(scope=("KEEP_grp",))
    check(
        "a scoped context names each root and its descendants",
        sc_ctx.nodes == frozenset({"KEEP_grp", "KEEP_cube"})
        and not sc_ctx.ships("DROP_cube"),
        sc_ctx.nodes,
    )
    check("no scope names none", FbxUtils.export_context().nodes is None)
    sc_arm = bpy.data.armatures.new("KEEP_rig_data")
    sc_rig = bpy.data.objects.new("KEEP_rig", sc_arm)
    bpy.context.collection.objects.link(sc_rig)
    sc_rig.parent = sc_grp
    bpy.context.view_layer.objects.active = sc_rig
    bpy.ops.object.mode_set(mode="EDIT")
    sc_bone = sc_arm.edit_bones.new("hinge_jnt")
    sc_bone.tail = (0.0, 0.0, 1.0)
    bpy.ops.object.mode_set(mode="OBJECT")
    check(
        "...and each shipped armature's bones, which the FBX writes as nodes",
        "hinge_jnt" in FbxUtils.export_context(scope=("KEEP_grp",)).nodes,
        FbxUtils.export_context(scope=("KEEP_grp",)).nodes,
    )
    ptk.SceneRecords.LIGHTMAPS.save(
        _ScDataNodes,
        {
            "objects": [
                {"name": "KEEP_cube", "map": "K.exr"},
                {"name": "DROP_cube", "map": "D.exr"},
            ]
        },
    )
    ptk.SceneRecords.SHADOWS.save(
        _ScDataNodes, {"planes": [{"name": "DROP_cube_shadow"}]}
    )
    with FbxUtils.export_prepared(
        FbxUtils.export_context(mode=ptk.ExportContext.HANDOFF, scope=("KEEP_grp",))
    ):
        sc_shipped = ptk.SceneRecords.LIGHTMAPS.load(_ScDataNodes) or {}
        sc_planes = ptk.SceneRecords.SHADOWS.load(_ScDataNodes)
    check(
        "a scoped hand-off ships the stored lightmaps of what it sends",
        [o["name"] for o in sc_shipped.get("objects") or []] == ["KEEP_cube"]
        and sc_planes is None,
        (sc_shipped, sc_planes),
    )
    sc_after = ptk.SceneRecords.LIGHTMAPS.load(_ScDataNodes) or {}
    check(
        "...and the scene keeps its whole copy after the write",
        len(sc_after.get("objects") or []) == 2
        and (ptk.SceneRecords.SHADOWS.load(_ScDataNodes) or {}).get("planes"),
        sc_after,
    )
    # A raw selected write (no bracket: Blender has no before-export event)
    # ships them narrowed too (mirror of mayatk's raw Export Selection;
    # measured 2026-10-31, ``_scope_probe.py`` path D). Added: 2026-10-31
    sc_keys = [ptk.SceneRecords.LIGHTMAPS.key, ptk.SceneRecords.SHADOWS.key]
    sc_raw = os.path.join(tmp, "raw_selection.fbx")
    FbxUtils.export(
        filepath=sc_raw, objects=[sc_grp, _ScDataNodes.EXPORT], selection_only=True
    )
    sc_raw_records = ptk.FbxMedia.records(sc_raw, sc_keys)
    check(
        "a raw selected write ships the stored records of what it writes",
        [o["name"] for o in (sc_raw_records.get(sc_keys[0]) or {}).get("objects") or []]
        == ["KEEP_cube"]
        and sc_keys[1] not in sc_raw_records,
        sc_raw_records,
    )
    check(
        "...and the scene keeps its whole copy",
        len((ptk.SceneRecords.LIGHTMAPS.load(_ScDataNodes) or {}).get("objects") or [])
        == 2,
        ptk.SceneRecords.LIGHTMAPS.load(_ScDataNodes),
    )
    ptk.SceneRecords.LIGHTMAPS.clear(_ScDataNodes)
    ptk.SceneRecords.SHADOWS.clear(_ScDataNodes)

    # ---- the writer states the records' unit (mirror of mayatk's): the FBX
    # writer's scale_length with apply_unit_scale on, one BU a meter with it
    # off or through the native glTF writer; a producer states its record in
    # meters at it. Measured 2026-10-17. Added: 2026-10-31 --------
    from unittest import mock as _un_mock
    from blendertk.rig_utils.shadow_rig._shadow_rig import ShadowRig as _UnRig

    un_units = bpy.context.scene.unit_settings
    un_was = (un_units.system, un_units.scale_length)
    un_units.system, un_units.scale_length = "METRIC", 0.01
    try:
        un_got = {
            "fbx": FbxUtils.export_context().unit_scale,
            "fbx_off": FbxUtils.export_context(
                writer_options={"apply_unit_scale": False}
            ).unit_scale,
            "gltf": FbxUtils.export_context(writer="gltf").unit_scale,
            "usd": FbxUtils.export_context(writer="usd").unit_scale,
            "usd_off": FbxUtils.export_context(
                writer="usd", writer_options={"apply_unit_scale": False}
            ).unit_scale,
            "none": FbxUtils.export_context(writer=None).unit_scale,
        }
        check(
            "each writer states the metres one BU is in its file",
            un_got["none"] is None
            and abs(un_got["fbx"] - 0.01) < 1e-9
            and un_got["fbx_off"] == 1.0
            and un_got["gltf"] == 1.0
            # UsdUtils.export states the scene's unit (2026-12-04)
            and abs(un_got["usd"] - 0.01) < 1e-9
            and un_got["usd_off"] == 1.0,
            un_got,
        )
        # shadows v4: a plane rides with its horizon map, which the producer
        # bakes first where one is missing (nothing to bake here); each plane's
        # lengths are its Blender units times the unit the producer reads.
        un_units_read = []

        def un_plane_record(plane, unit_scale=None):
            un_units_read.append(unit_scale)
            return {"name": plane, "horizon": {}}

        with _un_mock.patch.object(
            _UnRig, "find_shadow_planes", return_value=["plane"]
        ), _un_mock.patch.object(
            _UnRig, "bake_horizon_maps", return_value=[]
        ), _un_mock.patch.object(
            _UnRig, "retire_v2_fade", return_value=[]
        ), _un_mock.patch.object(
            _UnRig, "plane_record", side_effect=un_plane_record
        ), _un_mock.patch.object(_UnRig, "silhouette_is_stale", return_value=False):
            un_stated = _UnRig.export_record(
                FbxUtils.export_context(writer_options={"apply_unit_scale": False})
            )
            un_bare = _UnRig.export_record(ptk.ExportContext())
        check(
            "a producer states its record in meters at the writer's unit, else the scene's",
            len(un_units_read) == 2
            and un_units_read[0] == 1.0
            and abs(un_units_read[1] - 0.01) < 1e-9
            and "unit_scale" not in un_stated.payload
            and "unit_scale" not in un_bare.payload,
            (un_units_read, un_stated.payload, un_bare.payload),
        )
    finally:
        un_units.system, un_units.scale_length = un_was

    # ---- FBX's own node settings are nobody's custom properties ----------------
    # Maya's importer makes 124 such attributes on each part that shares a mesh, the
    # next file states them as a person's properties, and Maya then reads the copy:
    # the part lands at the world's origin. Added: 2026-12-07 ----------------------
    def _stated(path, name):
        """The property names the Model *name* of the file *path* states, each as
        often as it is there."""
        for record in ptk.FbxFile.load(path, raw_payloads=False).iter_objects():
            if record["name"] == "Model" and ptk.FbxFile.display_name(record["props"][1]) == name:
                block = next(c for c in record["children"] if c["name"] == "Properties70")
                return [p["props"][0].decode() for p in block["children"]]
        return []

    reset()
    bpy.ops.mesh.primitive_cube_add()
    own = bpy.context.active_object
    own.name = "own_part"
    own["InheritType"], own["BBoxMax"], own["part_number"] = 1, 2.0, "A-12"
    own_out, own_raw = os.path.join(tmp, "own.fbx"), os.path.join(tmp, "own_raw.fbx")
    FbxUtils.export(filepath=own_out, objects=[own], use_custom_props=True)
    bpy.ops.export_scene.fbx(filepath=own_raw, use_custom_props=True)
    own_names, raw_names = _stated(own_out, "own_part"), _stated(own_raw, "own_part")
    check(
        "export: FBX's own settings, held as custom properties, are left out of the file",
        raw_names.count("InheritType") == 2
        and own_names.count("InheritType") == 1
        and "BBoxMax" not in own_names
        and "part_number" in own_names
        and own["InheritType"] == 1,  # the scene is not touched
        (own_names, raw_names),
    )
    reset()
    own_in = {o.name: o for o in FbxUtils.import_fbx(own_raw)}["own_part"]
    check(
        "import: FBX's own settings make no custom property, a person's does",
        not ptk.FbxFile.own_properties(own_in.keys()) and own_in.get("part_number") == "A-12",
        str(sorted(own_in.keys())),
    )

    # ---- a hidden group hides what it holds, in a render too --------------------
    reset()
    bpy.ops.object.empty_add()
    hb_group = bpy.context.active_object
    hb_group.name = "hb_group"
    for hb_name, hb_parent in (("hb_held", hb_group), ("hb_loose", None)):
        bpy.ops.mesh.primitive_cube_add()
        bpy.context.active_object.name = hb_name
        bpy.context.active_object.parent = hb_parent
    hb_out = os.path.join(tmp, "hidden_group.fbx")
    hb_group.hide_viewport = True  # its exporter's one way to say it
    bpy.ops.export_scene.fbx(filepath=hb_out)
    reset()
    hb_in = {o.name: (o.hide_viewport, o.hide_render) for o in FbxUtils.import_fbx(hb_out)}
    check(
        "import: a hidden group hides what it holds, in the render too, and nothing else",
        hb_in == {"hb_group": (True, True), "hb_held": (True, True), "hb_loose": (False, False)},
        str(hb_in),
    )

    # ---- a cloud-only texture is named by the import, never opened: that
    # downloads it. Fixed: 2026-12-07 ---------------------------------------
    from unittest import mock as _cl_mock

    reset()
    cl_png = os.path.join(tmp, "cl_wall.png")
    cl_image = bpy.data.images.new("cl_wall", 4, 4)
    cl_image.filepath_raw, cl_image.file_format = cl_png, "PNG"
    cl_image.save()
    bpy.ops.mesh.primitive_cube_add()
    cl_mat = bpy.data.materials.new("cl_mat")
    cl_tree = btk.MatUtils.get_node_tree(cl_mat, create=True)
    cl_node = cl_tree.nodes.new("ShaderNodeTexImage")
    cl_node.image = bpy.data.images.load(cl_png)
    cl_tree.links.new(cl_node.outputs["Color"], cl_tree.nodes["Principled BSDF"].inputs["Base Color"])
    bpy.context.active_object.data.materials.append(cl_mat)
    cl_fbx = os.path.join(tmp, "cloud.fbx")
    bpy.ops.export_scene.fbx(filepath=cl_fbx)
    for cl_cloud in (False, True):
        reset()
        for cl_old in list(bpy.data.images):
            bpy.data.images.remove(cl_old)
        with _cl_mock.patch.object(ptk.FileUtils, "is_cloud_placeholder", lambda path: cl_cloud):
            FbxUtils.import_fbx(cl_fbx)
        cl_named = [os.path.normcase(os.path.normpath(i.filepath)) for i in bpy.data.images if i.source == "FILE"]
        check(
            f"import: a texture {'that is cloud-only' if cl_cloud else 'that is here'} is named by its own path",
            cl_named == [os.path.normcase(cl_png)],
            cl_named,
        )

    # ...nor where the importer asks a map what it holds: it reads a transparency
    # map's channels to wire it, and a diffuse map's depth to take its alpha, and
    # either read opened the file (measured 2026-12-07 by access times). Each file
    # here is cloud-only as Windows marks one (its offline attribute), and a read
    # is seen in its last-access time. Fixed: 2026-12-09.
    if os.name == "nt":
        import ctypes
        import time as _ta_time

        _ta_attrs = ctypes.windll.kernel32

        def _ta_offline(path, on):
            stated = _ta_attrs.GetFileAttributesW(path)
            _ta_attrs.SetFileAttributesW(path, (stated | 0x1000) if on else (stated & ~0x1000))

        def _ta_age(path):
            stamp = _ta_time.time() - 3 * 86400  # a read moves it, an hour off or more
            os.utime(path, (stamp, os.stat(path).st_mtime))
            return stamp

        reset()
        for ta_old in list(bpy.data.images):
            bpy.data.images.remove(ta_old)
        ta_files = {}
        for ta_name in ("ta_wall", "ta_cut"):
            ta_image = bpy.data.images.new(ta_name, 4, 4, alpha=False)
            ta_image.filepath_raw, ta_image.file_format = os.path.join(tmp, f"{ta_name}.png"), "PNG"
            ta_image.save()
            ta_files[ta_name] = os.path.normcase(ta_image.filepath_raw)
        bpy.ops.mesh.primitive_cube_add()
        ta_mat = bpy.data.materials.new("ta_mat")
        ta_tree = btk.MatUtils.get_node_tree(ta_mat, create=True)
        for ta_name, ta_socket in (("ta_wall", "Base Color"), ("ta_cut", "Alpha")):
            ta_node = ta_tree.nodes.new("ShaderNodeTexImage")
            ta_node.image = bpy.data.images.load(ta_files[ta_name])
            ta_tree.links.new(ta_node.outputs["Color"], ta_tree.nodes["Principled BSDF"].inputs[ta_socket])
        bpy.context.active_object.data.materials.append(ta_mat)
        ta_fbx = os.path.join(tmp, "cloud_transparency.fbx")
        bpy.ops.export_scene.fbx(filepath=ta_fbx)
        ta_aged = _ta_age(ta_files["ta_cut"])
        with open(ta_files["ta_cut"], "rb") as ta_fh:
            ta_fh.read()
        ta_live = os.stat(ta_files["ta_cut"]).st_atime - ta_aged > 3600  # the detector works here
        reset()
        for ta_old in list(bpy.data.images):
            bpy.data.images.remove(ta_old)
        ta_aged = {path: _ta_age(path) for path in ta_files.values()}
        try:
            for path in ta_files.values():
                _ta_offline(path, True)
            ta_cloud = all(ptk.FileUtils.is_cloud_placeholder(path) for path in ta_files.values())
            FbxUtils.import_fbx(ta_fbx)
        finally:
            for path in ta_files.values():
                _ta_offline(path, False)
        ta_read = sorted(
            os.path.basename(path) for path, stamp in ta_aged.items() if os.stat(path).st_atime - stamp > 3600
        )
        ta_named = {
            os.path.normcase(os.path.normpath(bpy.path.abspath(i.filepath)))
            for i in bpy.data.images
            if i.source == "FILE" and i.users
        }
        check(
            "import: a cloud-only transparency map and diffuse map are named and not opened",
            ta_cloud and ta_named == set(ta_files.values()) and (not ta_live or not ta_read),
            f"cloud={ta_cloud} named={sorted(ta_named)} read={ta_read} detector={'live' if ta_live else 'off'}",
        )

    # ---- finish_deliverable: a scene that cannot say where its files are
    # still gets the split, the copies and the drop, which need none of them
    # (mirror of mayatk). Added: 2026-10-19 --------------------------------
    from unittest import mock as _fd_mock

    fd_path = os.path.join(tmp, "finish.fbx")
    with open(fd_path, "wb") as fh:
        fh.write(b"Kaydara FBX Binary  \x00\x1a\x00")
    fd_seen = {}

    def _fd_embed(fbx, search_dirs=(), walk_root="", files=(), logger=None):
        fd_seen.update(fbx=fbx, search_dirs=search_dirs, walk_root=walk_root, files=list(files))
        return {"embedded": []}

    # The guard is pythontk's (``finish_fbx_deliverable(inputs=)``), run with
    # this host's resolver (mirror of mayatk).
    with _fd_mock.patch.object(
        FbxUtils, "_dependency_inputs", side_effect=RuntimeError("no scene")
    ), _fd_mock.patch.object(
        ptk.FbxMedia, "embed_dependencies", side_effect=_fd_embed
    ):
        fd_report = FbxUtils.finish_deliverable(fd_path, search_dirs=["D:/maps"])
    check(
        "finish_deliverable: a scene whose files are not resolved still finishes",
        "dependencies" in (fd_report or {})
        and fd_seen.get("fbx") == fd_path
        and (fd_seen.get("search_dirs"), fd_seen.get("walk_root"), fd_seen.get("files"))
        == (["D:/maps"], "", []),
        fd_seen,
    )

    # ---- state_lights: the written FBX states each light as its statement ----
    # Measured 2026-12-08: Blender's writer states a light as its energy times
    # 100, a point's watts like a sun's strength, which no reader takes for the
    # light Blender draws.
    from blendertk.light_utils.light_statements import LightStatements

    reset()
    sl_made = {}
    for sl_name, sl_kind, sl_energy in (
        ("SL_Lamp", "POINT", 100.0),
        ("SL_Spot", "SPOT", 250.0),
        ("SL_Sun", "SUN", 2.0),
    ):
        sl_data = bpy.data.lights.new(sl_name, sl_kind)
        sl_data.energy = sl_energy
        sl_made[sl_name] = bpy.data.objects.new(sl_name, sl_data)
        bpy.context.scene.collection.objects.link(sl_made[sl_name])
    sl_rig = bpy.data.objects.new("SL_Rig", None)
    bpy.context.scene.collection.objects.link(sl_rig)
    sl_made["SL_Lamp"].parent = sl_rig
    sl_pairs, _sl_notices = LightStatements.read(list(sl_made.values()))
    sl_path = FbxUtils.export(
        filepath=os.path.join(tmp, "lights.fbx"),
        objects=[sl_rig, *sl_made.values()],
        object_types={"EMPTY", "LIGHT"},
    )
    sl_wrote = {
        light["name"]: light["rows"].get("Intensity")
        for light in ptk.FbxFile.load(sl_path, raw_payloads=False).lights()
    }
    sl_report = FbxUtils.state_lights(sl_path)
    sl_file = ptk.FbxFile.load(sl_path, raw_payloads=False)
    sl_rows = {light["name"]: light["rows"] for light in sl_file.lights()}
    sl_off = []
    for sl_obj, sl_statement in sl_pairs:
        sl_want = ptk.MeshConvert.fbx_light_values(
            ptk.LightStatement.punctual(sl_statement), sl_file.meters_per_unit()
        )
        sl_got = sl_rows.get(sl_obj.name, {})
        if sl_got.get("LightType") != sl_want["LightType"] or abs(
            sl_got.get("Intensity", 0.0) - sl_want["Intensity"]
        ) > 1e-6 * sl_want["Intensity"]:
            sl_off.append((sl_obj.name, sl_got.get("Intensity"), sl_want["Intensity"]))
    check(
        "state_lights: each light of the written FBX is its statement, by the FBX convention",
        len(sl_pairs) == 3
        and sorted(sl_report["stated"]) == ["|SL_Rig|SL_Lamp", "|SL_Spot", "|SL_Sun"]
        and not sl_off,
        (sl_report, sl_off),
    )
    check(
        "state_lights: Blender's writer states a point's watts times 100, not the light",
        abs((sl_wrote.get("SL_Lamp") or 0.0) - 10000.0) < 1e-3
        and (sl_rows.get("SL_Lamp", {}).get("Intensity") or 0.0) > 100.0 * sl_wrote["SL_Lamp"],
        (sl_wrote, sl_rows.get("SL_Lamp")),
    )
    # A light whose energy the scene keys: Blender's FBX writer keys none of a
    # light's values (measured 2026-12-08: no curve into the light, its
    # Intensity the frame's), so the file states it at rest, and says so.
    import logging

    sl_data = sl_made["SL_Lamp"].data
    sl_data.keyframe_insert("energy", frame=1)
    sl_data.energy = 400.0
    sl_data.keyframe_insert("energy", frame=10)
    bpy.context.scene.frame_set(1)
    sl_anim = FbxUtils.export(
        filepath=os.path.join(tmp, "lights_keyed.fbx"),
        objects=[sl_rig, *sl_made.values()],
        object_types={"EMPTY", "LIGHT"},
    )
    sl_said = []

    class _SlSaid(logging.Handler):
        def emit(self, record):
            sl_said.append(record.getMessage())

    sl_log = logging.getLogger("test_fbx_utils.state_lights")
    sl_log.setLevel(logging.INFO)
    sl_handler = _SlSaid()
    sl_log.addHandler(sl_handler)
    try:
        sl_anim_report = FbxUtils.state_lights(sl_anim, logger=sl_log)
    finally:
        sl_log.removeHandler(sl_handler)
    check(
        "state_lights: a light the scene animates ships at rest, and is named once",
        sl_anim_report["animated"] == []
        and "|SL_Rig|SL_Lamp" in sl_anim_report["stated"]
        and sum(line.startswith("FBX: ") and "SL_Lamp" in line and "animated" in line for line in sl_said) == 1
        and not any("SL_Spot" in line and "animated" in line for line in sl_said),
        (sl_anim_report, sl_said),
    )
    sl_data.animation_data_clear()
    # A light the read states nothing of (a point at radius 0 with normalize
    # off: UsdLux has no such light) keeps Blender's numbers in the file, and
    # is named once, with the read's reason, as the GLB pass names its own.
    sl_bare = bpy.data.objects.new("SL_Bare", bpy.data.lights.new("SL_Bare", "POINT"))
    sl_bare.data.shadow_soft_size = 0.0
    sl_bare.data.normalize = False
    bpy.context.scene.collection.objects.link(sl_bare)
    sl_bare_fbx = FbxUtils.export(
        filepath=os.path.join(tmp, "lights_bare.fbx"),
        objects=[sl_bare, sl_made["SL_Sun"]],
        object_types={"LIGHT"},
    )
    del sl_said[:]
    sl_log.addHandler(sl_handler)
    try:
        sl_bare_report = FbxUtils.state_lights(sl_bare_fbx, logger=sl_log)
    finally:
        sl_log.removeHandler(sl_handler)
    check(
        "state_lights: a light the read cannot state is named once, with why",
        not LightStatements.read([sl_bare])[0]
        and sl_bare_report["stated"] == ["|SL_Sun"]
        and sum("SL_Bare" in line and "left as written" in line for line in sl_said) == 1
        and not any("SL_Lamp" in line or "SL_Spot" in line for line in sl_said),
        (sl_bare_report, sl_said),
    )
    bpy.data.objects.remove(sl_bare)
    # A hand-off's FBX states its lights as the Scene Exporter's does
    # (BlenderExportMixin._export_fbx): the web preview's, whose GLB conversion
    # reads an FBX by the convention, so the page gets each light's statement.
    from blendertk.env_utils.webxr_preview import WebXrPreview as _SlPreview

    sl_now = dict(LightStatements.read(list(sl_made.values()))[0])
    sl_preview = os.path.join(tmp, "preview_lights.fbx")
    _SlPreview()._export_fbx(
        [sl_rig, *sl_made.values()],
        sl_preview,
        {"INCLUDE_LIGHTS": True, "EMBED_TEXTURES": False},
    )
    sl_glb = ptk.MeshConvert.fbx_to_glb(
        sl_preview,
        dst=os.path.join(tmp, "preview_lights.glb"),
        overwrite=True,
        prompt=False,
        lightmaps=False,
    )
    with ptk.MeshConvert.open_glb(sl_glb) as sl_edit:
        sl_gltf = sl_edit.gltf
    sl_lights = (
        ((sl_gltf.get("extensions") or {}).get("KHR_lights_punctual") or {}).get("lights")
        or []
    )
    sl_shone = {
        n["name"][: -len("_light")]: sl_lights[n["extensions"]["KHR_lights_punctual"]["light"]]
        for n in sl_gltf.get("nodes") or []
        if "KHR_lights_punctual" in (n.get("extensions") or {})
        and str(n.get("name", "")).endswith("_light")
    }
    sl_glb_off = []
    for sl_obj, sl_statement in sl_now.items():
        sl_want = ptk.LightStatement.punctual(sl_statement)["intensity"]
        sl_got = (sl_shone.get(sl_obj.name) or {}).get("intensity", 0.0)
        if abs(sl_got - sl_want) > 1e-5 * sl_want:
            sl_glb_off.append((sl_obj.name, sl_got, sl_want))
    check(
        "hand-off FBX: the web preview's GLB carries each light as its statement",
        len(sl_shone) == 3 and not sl_glb_off,
        (sl_glb_off, sorted(sl_shone)),
    )

    # ---- what hangs under a light or a camera stands where the scene has it --
    # Measured 2026-12-08: Blender's writer turns a light (a camera) to FBX's
    # axes and not what hangs under it, so a part under a spot stood 0.9 m off,
    # turned about the light's X axis (upstream_patches.TURNED_PARENTS).
    from mathutils import Euler, Matrix, Quaternion, Vector

    def tp_object(name, data, parent=None, at=(0, 0, 0), turn=(0, 0, 0)):
        made = bpy.data.objects.new(name, data)
        bpy.context.scene.collection.objects.link(made)
        made.location, made.rotation_euler, made.parent = at, turn, parent
        return made

    def tp_mesh(name):
        data = bpy.data.meshes.new(name)
        data.from_pydata([(0, 0, 0), (0.1, 0, 0), (0, 0.1, 0)], [], [(0, 1, 2)])
        return data

    reset()
    tp_scene = bpy.context.scene
    tp_scene.frame_start, tp_scene.frame_end = 1, 10
    tp_ref = tp_object("TP_Ref", None)
    tp_spot = tp_object(
        "TP_Spot", bpy.data.lights.new("TP_Spot", "SPOT"), at=(-0.5, 1.0, 0.8), turn=(0.3, 0.2, 0.5)
    )
    tp_part = tp_object("TP_Part", tp_mesh("TP_Part"), tp_spot, at=(0.4, 0.3, -0.6), turn=(0.1, 0.0, 0.2))
    tp_bolt = tp_object("TP_Bolt", tp_mesh("TP_Bolt"), tp_part, at=(0.0, 0.2, 0.1))
    tp_cam = tp_object(
        "TP_Cam", bpy.data.cameras.new("TP_Cam"), at=(2.0, -1.0, 1.0), turn=(1.1, 0.0, 0.6)
    )
    tp_lens = tp_object("TP_Lens", tp_mesh("TP_Lens"), tp_cam, at=(0.1, 0.2, -0.3))
    for tp_frame, tp_x in ((1, 0.1), (10, 0.9)):
        tp_lens.location.x = tp_x
        tp_lens.keyframe_insert("location", index=0, frame=tp_frame)
    tp_scene.frame_set(10)
    tp_lens_end = tp_lens.matrix_world.copy()
    tp_scene.frame_set(1)
    tp_want = {o.name: o.matrix_world.copy() for o in (tp_part, tp_bolt, tp_lens)}
    tp_path = FbxUtils.export(
        filepath=os.path.join(tmp, "turned_parents.fbx"),
        objects=[tp_ref, tp_spot, tp_cam, tp_part, tp_bolt, tp_lens],
        object_types={"EMPTY", "MESH", "LIGHT", "CAMERA"},
        bake_anim=True,
    )
    tp_file = ptk.FbxFile.load(tp_path, raw_payloads=False, decode_arrays=True)
    tp_records = {r["props"][0]: r for r in tp_file.iter_objects() if r["props"]}
    tp_models = {oid: r for oid, r in tp_records.items() if r["name"] == "Model"}
    tp_ids = {tp_file.object_name(r): oid for oid, r in tp_models.items()}
    tp_links = tp_file.connections()
    tp_above = {c: p for kind, c, p, _ in tp_links if kind == "OO" and c in tp_models and p in tp_models}

    def tp_world(oid, moved=None):
        """A Model's world matrix as the file states it: Blender writes no
        pre-rotation or pivot, so each node is its Lcl values."""
        rows = {
            bytes(row["props"][0]).decode("utf-8", "replace"): list(row["props"][4:])
            for block in tp_models[oid]["children"]
            if block["name"] == "Properties70"
            for row in block["children"]
        }
        at = list(rows.get("Lcl Translation", (0.0, 0.0, 0.0)))
        for axis, value in (moved or {}).items():
            at[axis] = value
        local = Matrix.LocRotScale(
            Vector(at),
            Euler([math.radians(a) for a in rows.get("Lcl Rotation", (0.0, 0.0, 0.0))], "XYZ"),
            Vector(rows.get("Lcl Scaling", (1.0, 1.0, 1.0))),
        )
        return tp_world(tp_above[oid]) @ local if oid in tp_above else local

    def tp_apart(a, b):
        return round(max(abs(x - y) for ra, rb in zip(a, b) for x, y in zip(ra, rb)), 4)

    # Against the empty at the origin, so the file's axes and units drop out.
    tp_origin = tp_world(tp_ids["TP_Ref"]).inverted()
    tp_off = {n: tp_apart(tp_origin @ tp_world(tp_ids[n]), want) for n, want in tp_want.items()}
    check(
        "FBX: what hangs under a light or a camera, at any depth, stands where the scene has it",
        max(tp_off.values()) < 1e-4,
        tp_off,
    )
    # Its keys too: the camera's child's last key, each axis the file keys.
    tp_curve_nodes = {
        c for kind, c, p, prop in tp_links if kind == "OP" and p == tp_ids["TP_Lens"] and prop == "Lcl Translation"
    }
    tp_last = {
        "XYZ".index(prop[-1]): next(
            k["props"][0] for k in tp_records[c]["children"] if k["name"] == "KeyValueFloat"
        )[-1]
        for kind, c, p, prop in tp_links
        if kind == "OP" and p in tp_curve_nodes and c in tp_records
    }
    tp_end_off = tp_apart(tp_origin @ tp_world(tp_ids["TP_Lens"], tp_last), tp_lens_end)
    check(
        "FBX: a keyed child of a camera moves where the scene has it",
        bool(tp_last) and tp_end_off < 1e-4,
        (tp_end_off, tp_last),
    )
    # ...and the GLB converted from the file places a light's and a camera's
    # where the scene does: the conversion turns each to glTF's axes on a
    # child of its own (pythontk's `_Lights.turned_child`).
    tp_glb = ptk.MeshConvert.fbx_to_glb(
        tp_path, dst=os.path.join(tmp, "turned_parents.glb"), overwrite=True, prompt=False, lightmaps=False
    )
    with ptk.MeshConvert.open_glb(tp_glb) as tp_edit:
        tp_gltf = tp_edit.gltf
    tp_placed = {}

    def tp_walk(index, above):
        node = tp_gltf["nodes"][index]
        x, y, z, w = node.get("rotation", (0.0, 0.0, 0.0, 1.0))
        world = above @ Matrix.LocRotScale(
            Vector(node.get("translation", (0.0, 0.0, 0.0))),
            Quaternion((w, x, y, z)),
            Vector(node.get("scale", (1.0, 1.0, 1.0))),
        )
        tp_placed[node.get("name")] = world
        for child in node.get("children") or ():
            tp_walk(child, world)

    for tp_root in tp_gltf["scenes"][tp_gltf.get("scene", 0)]["nodes"]:
        tp_walk(tp_root, Matrix())
    # glTF's axes (Y up) and meters; a node's own scale keeps the file's units.
    tp_glb_off = {
        n: round((Vector((t.x, -t.z, t.y)) - want.translation).length, 4)
        for n, want in tp_want.items()
        for t in [tp_placed[n].translation]
    }
    check(
        "GLB from the FBX: what hangs under a light or a camera stands where the scene has it",
        max(tp_glb_off.values()) < 1e-4,
        tp_glb_off,
    )

    import shutil

    shutil.rmtree(tmp, ignore_errors=True)

except Exception as e:
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())

ok = all(line.startswith("OK") for line in lines)
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
