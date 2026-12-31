# !/usr/bin/python
# coding=utf-8
"""Blender shots adapter test — the DCC layer over pythontk's shots engine.

bpy-only suite (no Qt): exercises ``ShotStore`` on ``BlenderShotsHost`` + ``BlenderScenePersistence``
against a real headless Blender scene, proving the acquisition + persistence layer
correctly feeds the shared pythontk detection/model core:

- ``_scene_fps`` reads ``render.fps / render.fps_base``;
- ``has_animation`` (staticmethod) flips False→True on a keyed transform;
- ``detect_regions`` auto-mode clusters two disjoint keyed cubes into two shots,
  excludes a keyed-but-flat cube (per-fcurve motion filter), and resolves each
  shot's objects;
- ``collect_transform_segments`` / ``collect_selected_key_entries`` walk the 5.1
  slotted-action fcurve structure;
- ``detect_regions`` selected-keys mode builds boundaries from selected keys;
- ``BlenderScenePersistence`` round-trips the store through the private carrier (``scene["data_internal"]["shot_store"]``),
  and ``ShotStore.active()`` auto-installs the backend + reloads it;
- ``assess`` flags a shot whose object is missing from the file;
- the mayatk-parity lifecycle hooks: ``SceneBeforeSave`` (``save_pre``) flushes a
  dirty store before the ``.blend`` is written, ``_on_time_unit_changed`` records a
  new ``render.fps`` and moves no shot or claim (Blender keys stay on their frames),
  the ``bpy.msgbus`` framerate watch is (re)armed across file loads, and
  ``_schedule_flush`` is immediate headless;
- ``scene_edit`` writes the record inside its undo step, ``discard_carrier``
  reloads the store for a dropped shot record, and ``resolve_member`` finds a
  namespaced object by its bare name.

Run headless (fresh instance — session-safety rule):
  & "C:\\Program Files\\Blender Foundation\\Blender 5.1\\blender.exe" --background \\
    --factory-startup --python blendertk/tests/test_shots_adapter.py

Prints the ``===RESULT: PASS/FAIL===`` sentinel ``Run-Tests.ps1`` greps for.
"""

import os
import shutil
import sys
import tempfile
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
MONO = os.path.dirname(REPO)
for p in (REPO, os.path.join(MONO, "pythontk")):
    if p not in sys.path:
        sys.path.insert(0, p)

import pythontk as ptk  # noqa: E402 -- after the sibling paths above
from pythontk.core_utils.engines.shots.shot_conformance import (  # noqa: E402
    ShotStoreConformance,
)


def _run_shots_adapter_checks():
    lines = []

    def check(label, cond, detail=""):
        ok = bool(cond)
        lines.append(
            f"{'OK' if ok else 'FAIL'}: {label}"
            + (f" — {detail}" if detail and not ok else "")
        )
        return ok

    import bpy

    from blendertk import BlenderScenePersistence, BlenderShotsHost, ShotStore
    from blendertk.anim_utils._anim_utils import AnimUtils

    ATTR_NAME = BlenderScenePersistence.ATTR_NAME
    from blendertk.node_utils.data_nodes import DataNodes

    def stored():
        """The shot store record as the scene holds it (the private carrier)."""
        return DataNodes.read(ptk.Scope.PRIVATE, ATTR_NAME)

    def clear_stored():
        DataNodes.write(ptk.Scope.PRIVATE, ATTR_NAME, None)

    # ---- isolate class state + user-prefs side effects -------------------
    ShotStore._prefs_dir_override = tempfile.mkdtemp(prefix="btk_shots_prefs_")
    ShotStore.clear_active()

    scene = bpy.context.scene
    clear_stored()

    # clean scene
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete()

    # ---- has_animation: empty scene --------------------------------------
    check(
        "has_animation False on empty scene", ShotStore.has_animation() is False
    )

    def add_keyed_cube(name, frames, base_x, vary=True):
        bpy.ops.mesh.primitive_cube_add()
        obj = bpy.context.active_object
        obj.name = name
        for f in frames:
            x = base_x + (f * 0.1 if vary else 0.0)
            obj.location = (x, 0.0, 0.0)
            obj.keyframe_insert(data_path="location", frame=f)
        return obj

    cube_a = add_keyed_cube("CubeA", [1, 5, 10], 0.0)
    add_keyed_cube("CubeB", [50, 55, 60], 5.0)
    # keyed but constant location -> flat, must be excluded from motion detection
    add_keyed_cube("CubeFlat", [5, 8], 3.0, vary=False)

    # ---- has_animation: keyed scene --------------------------------------
    check(
        "has_animation True with keyed transforms",
        ShotStore.has_animation() is True,
    )

    # ---- _scene_fps hook -------------------------------------------------
    scene.render.fps = 30
    scene.render.fps_base = 1.0
    fps_store = ShotStore()
    check(
        "_scene_fps reads render.fps/fps_base",
        abs(fps_store._scene_fps() - 30.0) < 1e-6,
        f"got {fps_store._scene_fps()}",
    )
    scene.render.fps = 24  # restore

    # ---- fcurve walk (5.1 slotted action) --------------------------------
    fcs_a = list(AnimUtils.get_fcurves(cube_a))
    check(
        "get_fcurves yields CubeA fcurves", len(fcs_a) >= 1, f"n={len(fcs_a)}"
    )

    # ---- collect_transform_segments (flat cube excluded) -----------------
    segs = BlenderShotsHost.collect_transform_segments(gap_threshold=5.0)
    seg_objs = sorted({s["obj"] for s in segs})
    check(
        "segments only from moving cubes",
        seg_objs == ["CubeA", "CubeB"],
        f"got {seg_objs}",
    )
    seg_a = next((s for s in segs if s["obj"] == "CubeA"), None)
    check(
        "CubeA segment spans its keys",
        seg_a and seg_a["start"] == 1.0 and seg_a["end"] == 10.0,
        f"{seg_a}",
    )

    # ---- detect_regions auto mode ----------------------------------------
    store = ShotStore()
    store.detection_mode = "auto"
    store.detection_threshold = 5.0
    regions = store.detect_regions()
    check("auto detect finds 2 shots", len(regions) == 2, f"n={len(regions)}")
    if len(regions) == 2:
        r0, r1 = sorted(regions, key=lambda r: r["start"])
        check(
            "shot 1 bounds+objects",
            r0["start"] == 1.0 and r0["end"] == 10.0 and r0["objects"] == ["CubeA"],
            f"{r0}",
        )
        check(
            "shot 2 bounds+objects",
            r1["start"] == 50.0 and r1["end"] == 60.0 and r1["objects"] == ["CubeB"],
            f"{r1}",
        )
        all_objs = set(r0["objects"]) | set(r1["objects"])
        check("flat cube excluded from detection", "CubeFlat" not in all_objs)

    # ---- detect_regions selected-keys mode -------------------------------
    for obj in scene.objects:
        for fc in AnimUtils.get_fcurves(obj):
            for kp in fc.keyframe_points:
                kp.select_control_point = False
    for fc in AnimUtils.get_fcurves(cube_a):
        for kp in fc.keyframe_points:
            kp.select_control_point = True
    entries = BlenderShotsHost.collect_selected_key_entries()
    ent_objs = sorted({e[2] for e in entries})
    check(
        "selected-key entries only from CubeA", ent_objs == ["CubeA"], f"got {ent_objs}"
    )
    sk_store = ShotStore()
    sk_store.detection_mode = "all"
    sk_store.detection_threshold = 5.0
    sk_regions = sk_store.detect_regions()
    check(
        "selected-keys mode yields a region at first key",
        bool(sk_regions) and sk_regions[0]["start"] == 1.0,
        f"{sk_regions}",
    )

    # ---- persistence round-trip + active() auto-install ------------------
    ShotStore.clear_active()
    clear_stored()
    active = ShotStore.active()
    check("active() returns a ShotStore", isinstance(active, ShotStore))
    check(
        "active() auto-installs BlenderScenePersistence",
        isinstance(ShotStore._persistence, BlenderScenePersistence),
    )
    active.define_shot("Intro", 1, 20, objects=["CubeA"])
    check(
        "scene prop written on define (immediate flush)",
        stored() is not None,
    )

    ShotStore.clear_active()
    reloaded = ShotStore.active()
    check(
        "reloaded exactly 1 shot", len(reloaded.shots) == 1, f"n={len(reloaded.shots)}"
    )
    if reloaded.shots:
        sh = reloaded.shots[0]
        check(
            "reloaded shot fields intact",
            sh.name == "Intro"
            and sh.start == 1.0
            and sh.end == 20.0
            and sh.objects == ["CubeA"],
            f"{sh}",
        )

    # ---- a corrupt record REFUSES to load (mirror of mayatk) ----------------
    # REGRESSION (2026-09-18): an undecodable shot_store loaded as None -- an
    # EMPTY store -- whose next save overwrote the recoverable record. Raising
    # leaves no active store to save, so the text stays as the scene holds it.
    ShotStore.clear_active()
    DataNodes.write(ptk.Scope.PRIVATE, ATTR_NAME, '{"shots": [')
    refused = ""
    try:
        ShotStore.active()
    except ValueError as e:
        refused = str(e)
    check(
        "a corrupt shot_store raises ValueError and is left untouched",
        ATTR_NAME in refused
        and ShotStore._active is None
        and stored() == '{"shots": [',
        f"refused={refused!r} stored={stored()!r}",
    )
    ShotStore.clear_active()
    clear_stored()

    # ---- assess: missing object flagged ----------------------------------
    ShotStore.clear_active()
    a_store = ShotStore()
    real = a_store.define_shot("Real", 1, 10, objects=["CubeA"])
    ghost = a_store.define_shot("Ghost", 20, 30, objects=["NoSuchObj"])
    verdict = a_store.assess()
    check(
        "assess valid for existing-object shot",
        verdict.get(real.shot_id) == "valid",
        f"{verdict}",
    )
    check(
        "assess missing_object for ghost shot",
        verdict.get(ghost.shot_id) == "missing_object",
        f"{verdict}",
    )

    # ---- publish_export_view: the shot record on the carrier ---------------
    # Mirror of the Maya store's projection (shot_export_unity.md contract):
    # ONE record, version 3, per shot only what a clip cannot hold -- its clip
    # name (the take's), description and metadata; the take ranges are the
    # store's at export time (ShotStore.declared_takes) and the file's own
    # takes after it. Cleared by an empty store.
    import json

    if DataNodes.get_export_node(create=False) is not None:
        import bpy as _bpy

        _bpy.data.objects.remove(
            DataNodes.get_export_node(create=False), do_unlink=True
        )

    pub_store = ShotStore()
    pub_store.define_shot("shotA", 1, 10, objects=["CubeA"])
    pub_store.define_shot(
        "shotB",
        20,
        30,
        objects=["CubeA"],
        description="The door swings open.",
        metadata={"section": "A", "weights": (1, 2), "object_status": {}},
    )
    # The keys its author ships (a manifest Build sets them); the rest stays.
    pub_store.set_shipped_metadata(["section", "weights"])
    carrier_name = pub_store.publish_export_view()
    check(
        "publish_export_view creates + returns the data_export carrier",
        carrier_name == DataNodes.EXPORT
        and DataNodes.get_export_node(create=False) is not None,
        f"{carrier_name}",
    )
    meta_raw = DataNodes.read(ptk.Scope.DELIVERABLE, ptk.SceneRecords.SHOTS.key)
    meta = json.loads(meta_raw) if meta_raw else {}
    clips = meta.get("shots") or []
    check(
        "the shot record (v3) carries per shot its clip, description and "
        "metadata, and nothing else",
        clips
        == [
            {"clip": "shotA"},
            {
                "clip": "shotB",
                "description": "The door swings open.",
                "metadata": {"section": "A", "weights": [1, 2]},
            },
        ],
        f"{meta}",
    )
    check(
        "the envelope is version 3 and states no range or clip mode -- and the "
        "scene's rate, the one thing of the timing a GLB cannot hold",
        meta.get("version") == 3 == ptk.SceneRecords.SHOTS.version
        and sorted(meta) == ["fps", "shots", "version"]
        and abs(
            meta["fps"]
            - bpy.context.scene.render.fps / bpy.context.scene.render.fps_base
        )
        < 1e-6,
        f"{sorted(meta)}",
    )
    check(
        "no take list of its own is written (fbx_takes is retired)",
        "fbx_takes" not in DataNodes.get_export_node(create=False).keys(),
        f"{list(DataNodes.get_export_node(create=False).keys())}",
    )
    from blendertk.env_utils.fbx_utils import FbxUtils

    ShotStore.set_active(pub_store)
    declared = FbxUtils.declared_takes()
    check(
        "the export's takes are the store's: one per shot, named after it, "
        "spanning its range (ShotStore.declared_takes)",
        declared
        == [
            {"name": "shotA", "start": 1, "end": 10},
            {"name": "shotB", "start": 20, "end": 30},
        ]
        == ShotStore.declared_takes(),
        f"{declared}",
    )
    # A retired take list an old file still holds goes with the next commit
    # (its store migration runs first), so no two lists can disagree.
    DataNodes.write(
        ptk.Scope.DELIVERABLE,
        "fbx_takes",
        json.dumps([{"name": "stale", "start": 1, "end": 5}]),
    )
    pub_store.publish_export_view()
    check(
        "the next shots publish's commit removes a retired fbx_takes",
        "fbx_takes" not in DataNodes.get_export_node(create=False).keys()
        and DataNodes.read(ptk.Scope.DELIVERABLE, ptk.SceneRecords.SHOTS.key) is not None,
    )
    for sid in [s.shot_id for s in list(pub_store.shots)]:
        pub_store.remove_shot(sid)
    pub_store.publish_export_view()
    check(
        "empty store clears the shot record (carrier not recreated to hold it)",
        DataNodes.read(ptk.Scope.DELIVERABLE, ptk.SceneRecords.SHOTS.key) is None
        and DataNodes.read(ptk.Scope.DELIVERABLE, "fbx_takes") is None,
    )
    check(
        "an empty store declares no take: the one whole-timeline take ships",
        FbxUtils.declared_takes() == [],
        f"{FbxUtils.declared_takes()}",
    )
    ShotStore.clear_active()

    # ---- stale shots: every member gone, nothing keyed in the window ------
    # A file saved from another keeps its shots; with their objects deleted
    # they describe nothing (mayatk mirror, 2026-09-24).  An export leaves
    # them out, and Remove Stale Shots drops their records -- nothing moves.
    gone = add_keyed_cube("StaleGone", [100, 120], 0.0)
    live = add_keyed_cube("StaleLive", [200, 220], 0.0)
    stale_store = ShotStore()
    stale_store.define_shot("GoneShot", 100, 120, objects=["StaleGone"])
    stale_store.define_shot("LiveShot", 200, 220, objects=["StaleLive"])
    bpy.data.objects.remove(gone, do_unlink=True)
    check(
        "a shot whose object and keys are gone is stale",
        [s.name for s in stale_store.stale_shots()] == ["GoneShot"],
        f"{[s.name for s in stale_store.stale_shots()]}",
    )
    def published_clips():
        stale_store.publish_export_view()
        raw = DataNodes.read(ptk.Scope.DELIVERABLE, ptk.SceneRecords.SHOTS.key)
        return [s.get("clip") for s in (json.loads(raw) if raw else {"shots": []})["shots"]]

    clips = published_clips()
    check(
        "an export ships the stale shot by default",
        clips == ["GoneShot", "LiveShot"],
        f"{clips}",
    )
    stale_store.drop_stale_shots = True
    clips = published_clips()
    check(
        "drop_stale_shots leaves the stale shot out",
        clips == ["LiveShot"],
        f"{clips}",
    )

    def live_key_times():
        return sorted(
            {
                kp.co[0]
                for fc in AnimUtils.get_fcurves(live)
                for kp in fc.keyframe_points
            }
        )

    removed = stale_store.remove_stale_shots()
    check(
        "Remove Stale Shots drops only the stale record and moves no key",
        [s.name for s in removed] == ["GoneShot"]
        and [s.name for s in stale_store.shots] == ["LiveShot"]
        and live_key_times() == [200.0, 220.0],
        f"removed={[s.name for s in removed]} "
        f"kept={[s.name for s in stale_store.shots]} keys={live_key_times()}",
    )
    bpy.data.objects.remove(live, do_unlink=True)
    stale_store.publish_export_view()
    check(
        "a wholly stale store clears the shot record",
        DataNodes.read(ptk.Scope.DELIVERABLE, ptk.SceneRecords.SHOTS.key) is None,
    )
    # Content is ANY key in the window, not only an object's own action: a
    # light's energy is keyed on its data (mayatk asks every animation curve).
    lamp = bpy.data.lights.new("StaleLamp", "POINT")
    lamp_obj = bpy.data.objects.new("StaleLampObj", lamp)
    scene.collection.objects.link(lamp_obj)
    for frame, energy in ((300, 10.0), (320, 50.0)):
        lamp.energy = energy
        lamp.keyframe_insert("energy", frame=frame)
    lamp_store = ShotStore()
    lamp_store.define_shot("LampShot", 300, 320, objects=["GoneLampRig"])
    check(
        "a light's own keys keep a shot whose members are gone",
        lamp_store.stale_shots() == [],
        f"{[s.name for s in lamp_store.stale_shots()]}",
    )
    bpy.data.objects.remove(lamp_obj, do_unlink=True)
    bpy.data.lights.remove(lamp)
    # A PARKED action animates nothing: a Key Stash clip, SmartBake's original
    # -- an orphan kept alive by its fake user, which ``users`` counts.  Its
    # keys must not keep a dead shot declared (mayatk mirror: a stash curve's
    # message link to its registry drives nothing either).
    parked_obj = add_keyed_cube("StaleParked", [100, 120], 0.0)
    parked = parked_obj.animation_data.action
    parked.use_fake_user = True
    parked_store = ShotStore()
    parked_store.define_shot("ParkedShot", 100, 120, objects=["StaleParked"])
    bpy.data.objects.remove(parked_obj, do_unlink=True)
    check(
        "a parked (fake-user) action's keys keep no dead shot declared",
        [s.name for s in parked_store.stale_shots()] == ["ParkedShot"],
        f"users={parked.users} {[s.name for s in parked_store.stale_shots()]}",
    )
    bpy.data.actions.remove(parked)
    # The shot system's own bound samples are its bookkeeping, not content, in
    # the scene-wide scan too (``_members_keyed_windows`` already skipped them):
    # with a gap, a New Shot -- naming nothing -- got a gap hold's start pin on
    # every curve through it, read as keyed, and Delete Empty left it behind.
    pinned = add_keyed_cube("EmptyPinned", [9400, 9440], 0.0)
    pin_fc = next(iter(AnimUtils.get_fcurves(pinned)))
    pin_fc.keyframe_points.insert(9410.0, pin_fc.evaluate(9410.0))
    pin_fc.update()
    pin_key = BlenderShotsHost.curve_key(
        pinned.name, pin_fc.data_path, pin_fc.array_index
    )
    pin_store = ShotStore()
    pin_store.define_shot("PinnedShot", 9410, 9420, objects=[])
    pin_store.edit_ledger.record_key(pin_key, 9410.0)
    check(
        "a claimed bound sample is not content: the shot naming nothing is empty",
        [s.name for s in pin_store.empty_shots()] == ["PinnedShot"],
        f"{[s.name for s in pin_store.empty_shots()]}",
    )
    pin_store.edit_ledger.release_key(pin_key, 9410.0)
    check(
        "... and the same key unclaimed is the animator's: the shot is keyed",
        pin_store.empty_shots() == [],
        f"{[s.name for s in pin_store.empty_shots()]}",
    )
    pin_action = pinned.animation_data.action
    bpy.data.objects.remove(pinned, do_unlink=True)
    bpy.data.actions.remove(pin_action)

    # ---- scene-swap invalidation lifecycle (C1) ---------------------------
    # BlenderScenePersistence must wire load_post (via ScriptJobManager) so a
    # File > New/Open (1) nulls the active store, (2) fires the class-level
    # invalidation listeners (open panels rebind + re-register their
    # non-persistent bpy.app handlers), and (3) the NEXT save can never write
    # the OLD file's shots JSON into the NEW scene. Pre-fix (no scene jobs)
    # every one of these failed — verified by monkeypatching the wiring off.
    from blendertk.core_utils.script_job_manager import ScriptJobManager

    ShotStore.clear_active()
    clear_stored()

    swap_store = ShotStore.active()
    backend = ShotStore._persistence
    check(
        "persistence backend installed its SceneOpened scene job",
        isinstance(backend, BlenderScenePersistence) and backend._scene_subs_installed,
    )
    status = ScriptJobManager.instance().status()
    check(
        "SJM installed the persistent load_post master handler",
        "load_post" in status["installed_handlers"],
        f"{status['installed_handlers']}",
    )
    swap_store.define_shot("OldSceneShot", 1, 20, objects=["CubeA"])

    fired = []

    def _record_invalidation(event):
        fired.append(event)

    ShotStore.add_invalidation_listener(_record_invalidation)
    bpy.ops.wm.read_homefile(use_empty=True)  # File > New — fires load_post for real
    scene = bpy.context.scene  # the old scene datablock is gone

    check(
        "invalidation listener fired exactly once on file load",
        len(fired) == 1,
        f"n={len(fired)}",
    )
    check("active store nulled on file load", ShotStore._active is None)
    fresh = ShotStore.active()
    check(
        "post-load active() yields the NEW file's (empty) store",
        len(fresh.shots) == 0,
        f"n={len(fresh.shots)}",
    )
    fresh.define_shot("NewSceneShot", 1, 5, objects=[])
    raw = stored() or ""
    check(
        "old file's shots never leak into the new scene's property",
        "OldSceneShot" not in raw and "NewSceneShot" in raw,
        f"{raw[:120]}",
    )
    ShotStore.remove_invalidation_listener(_record_invalidation)

    # teardown path: clear_active() -> backend.remove_callbacks() drops the job
    backend2 = ShotStore._persistence
    ShotStore.clear_active()
    subs_after = ScriptJobManager.instance().status()["subscriptions"]
    check(
        "clear_active tears down the backend's scene job",
        not any(s["owner"] == repr(backend2) for s in subs_after),
        f"{subs_after}",
    )

    # ---- mayatk-parity lifecycle hooks -------------------------------------
    # (a) SceneBeforeSave -> save_pre: a dirty store is flushed before the file
    #     is written (mirror of MayaScenePersistence._on_before_save).

    ShotStore.clear_active()
    clear_stored()
    hook_store = ShotStore.active()
    hook_backend = ShotStore._persistence
    status = ScriptJobManager.instance().status()
    check(
        "persistence backend subscribed SceneBeforeSave (save_pre master installed)",
        "save_pre" in status["installed_handlers"]
        and any(
            sub["event"] == "SceneBeforeSave" and sub["owner"] == repr(hook_backend)
            for sub in status["subscriptions"]
        ),
        f"{status}",
    )
    # An empty store takes a new rate too, and writes nothing. Bug: the hook
    # skipped it, so it kept the rate the file opened at, and the shots typed
    # next were saved under that one. Fixed: 2026-12-02
    scene.render.fps, scene.render.fps_base = 24, 1.0
    hook_store.scene_fps = 24.0
    scene.render.fps = 30
    hook_backend._on_time_unit_changed()
    check(
        "an empty store takes a new framerate and writes nothing (24 -> 30)",
        hook_store.is_empty()
        and abs(hook_store.scene_fps - 30.0) < 1e-6
        and not stored(),
        f"fps={hook_store.scene_fps} raw={stored()!r}",
    )
    scene.render.fps = 24
    hook_store.scene_fps = 24.0
    hook_store.define_shot("Flushed", 1, 10, objects=[])
    # Force the dirty state the deferred flush would leave behind in a GUI
    # session (headless flushes immediately — see (d)).
    hook_store.shots[0].name = "FlushedBySavePre"
    hook_store._dirty = True
    with ptk.TempArtifacts(prefix="btk_shots_save_") as tmp:
        save_path = tmp.path(".blend")
        bpy.ops.wm.save_as_mainfile(filepath=str(save_path), copy=True)
    check(
        "save_pre flushed the dirty store into the scene property",
        not hook_store._dirty and "FlushedBySavePre" in (stored() or ""),
        f"dirty={hook_store._dirty} raw={(stored() or '')[:80]}",
    )

    # (b) _on_time_unit_changed: a framerate change records the rate and moves
    #     no shot.  Blender keys stay on their FRAMES when the rate changes
    #     (Maya's keep real time, which is why the Maya store rescales), so
    #     shots that stay with their keys stay where they are -- the key
    #     stash's rule too.
    scene.render.fps = 24
    scene.render.fps_base = 1.0
    hook_store.scene_fps = 24.0
    hook_store.shots[0].start, hook_store.shots[0].end = 12.0, 24.0
    fps_claim = "FpsCube|location|0"
    hook_store.edit_ledger.record_key(fps_claim, 24.0, hook_store.shots[0].shot_id)
    scene.render.fps = 48
    hook_backend._on_time_unit_changed()
    sh = hook_store.shots[0]
    check(
        "fps change records the rate and leaves the shot on its frames (24 -> 48)",
        abs(hook_store.scene_fps - 48.0) < 1e-6 and sh.start == 12.0 and sh.end == 24.0,
        f"fps={hook_store.scene_fps} {sh.start}-{sh.end}",
    )
    check(
        "fps change leaves the ledger's claims on their frames too",
        hook_store.edit_ledger.key_times(fps_claim) == [24.0],
        f"{hook_store.edit_ledger.key_times(fps_claim)}",
    )
    hook_backend._on_time_unit_changed()  # same fps -> no-op
    check(
        "fps hook is a no-op when the framerate is unchanged",
        abs(hook_store.scene_fps - 48.0) < 1e-6 and sh.start == 12.0 and sh.end == 24.0,
        f"fps={hook_store.scene_fps} {sh.start}-{sh.end}",
    )
    scene.render.fps = 24

    # (c) msgbus framerate watch: armed by the backend, re-armed after a file
    #     load (msgbus drops subscriptions on load), cleared on remove_callbacks.
    check("msgbus fps watch armed by the backend", hook_backend._fps_sub_installed)
    hook_backend._fps_sub_installed = False
    hook_backend._on_scene_changed()
    check(
        "SceneOpened handler re-arms the msgbus fps watch",
        hook_backend._fps_sub_installed,
    )
    ShotStore.clear_active()
    check(
        "remove_callbacks clears the msgbus fps watch flag",
        not hook_backend._fps_sub_installed and not hook_backend._scene_subs_installed,
    )

    # (d) _schedule_flush: headless (bpy.app.background) flushes immediately —
    #     the timer loop never runs in --background.
    scene = bpy.context.scene
    clear_stored()
    flush_store = ShotStore.active()
    flush_store.define_shot("Immediate", 1, 5, objects=[])
    check(
        "_schedule_flush writes immediately in --background",
        bpy.app.background
        and not flush_store._dirty
        and not flush_store.host_state.flush_pending
        and "Immediate" in (stored() or ""),
        f"dirty={flush_store._dirty} pending={flush_store.host_state.flush_pending}",
    )

    # (e) scene_edit writes the record INSIDE its undo step (BTK-SHOTS-2).  A GUI
    #     session defers the write to a timer that ran after the step was
    #     pushed, so the step held the record from BEFORE the edit -- and
    #     undoing whatever came next put that back under the store.
    edit_shot = flush_store.define_shot("Deferred", 20, 30, objects=[])
    deferred = []
    flush_store._schedule_flush = lambda: deferred.append(True)  # the GUI timer
    bpy.ops.ed.undo_push(message="before the edit")
    with flush_store.scene_edit("Grow"):
        flush_store.update_shot(edit_shot.shot_id, end=40.0)
    flush_store._flush_dirty()  # the timer fires, after the step was pushed
    bpy.context.scene.frame_current += 1
    bpy.ops.ed.undo_push(message="unrelated")
    bpy.ops.ed.undo()
    scene = bpy.context.scene  # memfile undo replaced it: fetch it again
    del flush_store._schedule_flush
    on_record = {
        s["name"]: (s["start"], s["end"])
        for s in (ShotStore._persistence.load() or {}).get("shots", [])
    }
    in_store = {s.name: (s.start, s.end) for s in flush_store.shots}
    check(
        "scene_edit: the record its step holds is the edit's, not the one before",
        bool(deferred)
        and on_record == in_store
        and in_store["Deferred"] == (20.0, 40.0),
        f"record={on_record} store={in_store}",
    )

    if HERE not in sys.path:
        sys.path.insert(0, HERE)
    from scene_states import undone_in_sculpt_mode

    moved = bpy.data.objects.new("ShotMoved", None)
    scene.collection.objects.link(moved)

    def move_in_a_shot_edit():
        with ShotStore.active().scene_edit("Move"):
            bpy.data.objects["ShotMoved"].location.x = 5.0

    fault = undone_in_sculpt_mode(move_in_a_shot_edit)
    check("scene_edit: in Sculpt Mode, one undo takes the edit back", not fault, fault)
    scene, flush_store = bpy.context.scene, ShotStore.active()

    # (f) discard_carrier: another scene's dropped shot record reloads the active
    #     store (it may hold them); a drop that carried none leaves it alone.
    ShotStore.discard_carrier([], {}, None)
    kept_active = ShotStore._active is flush_store
    ShotStore.discard_carrier([], {ptk.SceneRecords.SHOT_STORE: None}, None)
    check(
        "discard_carrier: reloads the active store only for a dropped shot record",
        kept_active and ShotStore._active is None,
        f"kept={kept_active} active={ShotStore._active!r}",
    )

    # (g) resolve_member: exact, else the one object whose namespace-free name
    #     it is -- an FBX from Maya names its objects "AC:door_geo" for the
    #     doc's "door_geo" (BTK-SHOTS-9; mirror of mayatk's).
    for ns_name in ("AC:door_geo", "AC:twin", "BC:twin"):
        add_keyed_cube(ns_name, [1, 2], 0.0)
    ns_store = ShotStore()
    check(
        "resolve_member: a namespaced object answers for its bare name",
        ns_store.resolve_member("door_geo") == ("AC:door_geo", "found")
        and ns_store.resolve_member("AC:door_geo") == ("AC:door_geo", "found"),
        f"{ns_store.resolve_member('door_geo')}",
    )
    check(
        "resolve_member: two answering is ambiguous, none (or a wrong namespace) missing",
        ns_store.resolve_member("twin") == ("twin", "ambiguous")
        and ns_store.resolve_member("CC:door_geo") == ("CC:door_geo", "missing")
        and ns_store.resolve_member("nothing") == ("nothing", "missing"),
        f"{ns_store.resolve_member('twin')} {ns_store.resolve_member('CC:door_geo')}",
    )
    check(
        "member_nodes: every object a name answers to (duplicates to fix)",
        sorted(ns_store.member_nodes("twin")) == ["AC:twin", "BC:twin"]
        and ns_store.member_nodes("AC:door_geo") == ["AC:door_geo"]
        and ns_store.member_nodes("CC:door_geo") == [],
        f"{ns_store.member_nodes('twin')}",
    )
    for ns_name in ("AC:door_geo", "AC:twin", "BC:twin"):
        bpy.data.objects.remove(bpy.data.objects[ns_name], do_unlink=True)

    # (h) a path's tail (ptk.NodeNames.ends): two nodes an FBX names alike arrive as LIGHTS and LIGHTS.001, told apart
    #     by the names above them, as Maya's ls reads a partial path (2026-11-26: the real task's solenoid lights).
    made = []
    for parent_name, child_name in (("SOLENOID_LOC", "LIGHTS"), ("SPARE", "LIGHTS")):
        parent = bpy.data.objects.new(parent_name, None)
        child = bpy.data.objects.new(child_name, None)
        child.parent = parent
        bpy.context.scene.collection.objects.link(parent)
        bpy.context.scene.collection.objects.link(child)
        made += [parent, child]
    spare_lights = made[3].name
    # A shot keeps a bare object name: a step listing SOLENOID_LOC|LIGHTS read its own LIGHTS as unlisted (2026-11-26).
    host = ns_store.host
    check(
        "member_lineage: a member's path is its parents, compared by the one rule (ShotStore.names_member)",
        host.member_lineage("LIGHTS") == ["SOLENOID_LOC", "LIGHTS"]
        and host.member_lineage(spare_lights) == ["SPARE", "LIGHTS"]
        and host.member_lineage("NONE|GONE") == ["NONE", "GONE"]
        and ShotStore.names_member("SOLENOID_LOC|LIGHTS", "LIGHTS", host)
        and not ShotStore.names_member("SPARE|LIGHTS", "LIGHTS", host)
        and ShotStore.names_member("SPARE|LIGHTS", spare_lights, host)
        and not ShotStore.names_member("LIGHTS", spare_lights, host)
        and ShotStore.name_pairs(["SOLENOID_LOC|LIGHTS"], ["LIGHTS", spare_lights], host) == [("SOLENOID_LOC|LIGHTS", "LIGHTS")],
        f"{host.member_lineage('LIGHTS')} {host.member_lineage(spare_lights)}",
    )
    check(
        "member_nodes: a path's tail names the one object whose parents end with it",
        ns_store.member_nodes("SOLENOID_LOC|LIGHTS") == ["LIGHTS"]
        and ns_store.member_nodes("SPARE|LIGHTS") == [spare_lights] and spare_lights != "LIGHTS"
        and ns_store.resolve_member("SPARE|LIGHTS") == (spare_lights, "found")
        and ns_store.member_nodes("NONE|LIGHTS") == [],
        f"{ns_store.member_nodes('SOLENOID_LOC|LIGHTS')} {ns_store.member_nodes('SPARE|LIGHTS')}",
    )
    # A tail read in a namespace (an FBX from Maya: AC:SOLENOID_LOC|AC:LIGHTS), and the node it names exactly first, as
    # Maya's ls reads a partial path (mayatk's test_a_path_tail_finds_its_node_in_a_namespace_an_exact_one_first).
    ns_parent = bpy.data.objects.new("AC:SOLENOID_LOC", None)
    ns_child = bpy.data.objects.new("AC:LIGHTS", None)
    ns_child.parent = ns_parent
    for obj in (ns_parent, ns_child):
        bpy.context.scene.collection.objects.link(obj)
    made += [ns_parent, ns_child]
    exact_first = ns_store.member_nodes("SOLENOID_LOC|LIGHTS")
    bpy.data.objects.remove(made[1], do_unlink=True)  # the plain LIGHTS
    del made[1]
    check(
        "member_nodes: a path's tail names its node exactly first, else in a namespace",
        exact_first == ["LIGHTS"] and ns_store.member_nodes("SOLENOID_LOC|LIGHTS") == ["AC:LIGHTS"],
        f"{exact_first} {ns_store.member_nodes('SOLENOID_LOC|LIGHTS')}",
    )
    for obj in made:
        bpy.data.objects.remove(obj, do_unlink=True)

    # ---- hand-off transfer: export_transfer / apply_transfer ----------------
    #     (mirror of mayatk's; the codec is pythontk's ShotTransfer)
    ShotStore.clear_active()
    clear_stored()
    scene.render.fps = 24
    xfer_store = ShotStore.active()
    add_keyed_cube("XferCube", [1, 10, 20], 0.0)
    add_keyed_cube("XferMate", [1, 20], 5.0)
    xfer_shot = xfer_store.define_shot("Xfer", 1, 20, objects=["XferCube", "XferMate"])
    xfer_key = BlenderShotsHost.curve_key("XferCube", "location", 0)
    xfer_store.edit_ledger.record_key(xfer_key, 20.0, xfer_shot.shot_id, "end")
    xfer_store.edit_ledger.record_key(xfer_key, 15.0, xfer_shot.shot_id, "end")
    xfer_store.set_object_hidden("XferMate", True)
    section = ShotStore.export_transfer()
    check(
        "export_transfer: the section carries the shot as Blender spells it",
        sorted(section["store"]["shots"][0]["objects"]) == ["XferCube", "XferMate"]
        and section["store"]["hidden_objects"] == ["XferMate"],
        str(section["store"]["shots"]),
    )
    check(
        "export_transfer: claims are keyed by object + mayatk channel label",
        section["ledger"]["keys"]
        == {
            "XferCube": {
                "translateX": [
                    [15.0, xfer_shot.shot_id, "end"],
                    [20.0, xfer_shot.shot_id, "end"],
                ]
            }
        },
        str(section["ledger"]),
    )
    scoped = ShotStore.export_transfer(objects=["XferMate"])
    check(
        "export_transfer: the objects scope keeps the shot, drops the rest",
        scoped["store"]["shots"][0]["objects"] == ["XferMate"]
        and scoped["ledger"] == {"steps": {}, "keys": {}, "authored": {}},
        str(scoped),
    )
    check(
        "_curve_ref: a ledger key becomes each owner + mayatk label",
        BlenderShotsHost.transfer().curve_ref(xfer_key) == [("XferCube", "translateX")]
        and BlenderShotsHost.transfer().curve_ref("X|rotation_euler|1") == [("X", "rotateY")],
        str(BlenderShotsHost.transfer().curve_ref(xfer_key)),
    )
    check(
        "_curve_ref: a scalar channel carries no axis, visibility is aliased",
        BlenderShotsHost.transfer().curve_ref("X|hide_render|0") == [("X", "visibility")]
        and BlenderShotsHost.transfer().curve_ref('X|["audio_trigger"]|0')
        == [("X", "audio_trigger")],
        str(BlenderShotsHost.transfer().curve_ref("X|hide_render|0")),
    )
    check(
        "_curve_key: object + label back to the fcurve's ledger key, exact only",
        BlenderShotsHost.transfer().curve_key("XferCube", "translateX") == xfer_key
        and BlenderShotsHost.transfer().curve_key("XferCube", "rotateY") is None
        and BlenderShotsHost.transfer().curve_key("Nobody", "translateX") is None,
        str(BlenderShotsHost.transfer().curve_key("XferCube", "translateX")),
    )
    # Apply into a clean scene, as a Maya section would land after the import.
    ShotStore.clear_active()
    clear_stored()
    landed = ShotStore.apply_transfer(section)
    check(
        "apply_transfer: the shot lands 1:1 on the live objects",
        [(s.name, s.start, s.end, sorted(s.objects)) for s in landed.shots]
        == [("Xfer", 1.0, 20.0, ["XferCube", "XferMate"])]
        and landed.hidden_objects == {"XferMate"},
        str([(s.name, s.start, s.end, s.objects) for s in landed.shots]),
    )
    check(
        "apply_transfer: a claim lands only where the fcurve has a key",
        landed.edit_ledger.key_times(xfer_key) == [20.0],
        str(landed.edit_ledger.to_dict()),
    )
    check(
        "apply_transfer: the record persists on the scene",
        "Xfer" in (stored() or ""),
    )
    shifted = ShotStore.apply_transfer(section, frame_offset=1.0)
    check(
        "apply_transfer: a second apply merges after the existing shot, times shifted",
        [(s.shot_id, s.start, s.end) for s in shifted.sorted_shots()]
        == [
            (landed.shots[0].shot_id, 1.0, 20.0),
            (landed.shots[0].shot_id + 1, 2.0, 21.0),
        ],
        str([(s.shot_id, s.start, s.end) for s in shifted.sorted_shots()]),
    )
    replaced = ShotStore.apply_transfer(section, replace=True)
    check(
        "apply_transfer: replace discards the scene's own shots",
        len(replaced.shots) == 1,
    )
    # A root the importer put through the Y-up / Z-up crossing: a Maya translateZ
    # claim names its location[1] (Y) channel; unconverted it would find nothing.
    bpy.ops.mesh.primitive_cube_add()
    xfer_root = bpy.context.active_object
    xfer_root.name = "XferRoot"
    for f in (1, 20):
        xfer_root.location.y = float(f)
        xfer_root.keyframe_insert(data_path="location", index=1, frame=f)
    swapped_section = {
        "version": 1,
        "store": {
            **section["store"],
            "shots": [{**section["store"]["shots"][0], "objects": ["XferRoot"]}],
        },
        "ledger": {
            "steps": {},
            "keys": {"XferRoot": {"translateZ": [[20.0, 0, "end"]]}},
        },
    }
    plain = ShotStore.apply_transfer(swapped_section, replace=True)
    swapped = ShotStore.apply_transfer(
        swapped_section, replace=True, converted=lambda name: name == "XferRoot"
    )
    root_key = BlenderShotsHost.curve_key("XferRoot", "location", 1)
    check(
        "apply_transfer: a converted root's translateZ claim lands on location[1]",
        plain.edit_ledger.key_times(root_key) == []
        and swapped.edit_ledger.key_times(root_key) == [20.0],
        str((plain.edit_ledger.to_dict(), swapped.edit_ledger.to_dict())),
    )

    # ---- a format-1 ledger loads by curve identity (ledger format 2) ---------
    # A scene saved with claims named by OWNER (``object|data_path|index``)
    # loads each on its curve's ``action|slot|data_path|index`` -- linked
    # duplicates' merged onto the one curve they share (BACKLOG 2026-10-05),
    # one naming nothing kept as stored -- and the record stays as stored:
    # opening the file changes nothing in it.
    ShotStore.clear_active()
    clear_stored()
    v1_obj = add_keyed_cube("V1Cube", [1, 20], 0.0)
    v1_link = v1_obj.copy()  # Alt+D: its action shared
    v1_link.name = "V1Link"
    scene.collection.objects.link(v1_link)
    v1_store = ShotStore.active()
    v1_shot = v1_store.define_shot("V1", 1, 20, objects=["V1Cube", "V1Link"])
    v1_id = v1_shot.shot_id
    v1_data = v1_store.to_dict()
    v1_data["edit_ledger"] = {
        "keys": {
            "V1Cube|location|0": [[20.0, v1_id, "end"]],
            "V1Link|location|0": [[1.0, v1_id, "start"]],
            "V1Gone|location|0": [[5.0, v1_id, "end"]],
        },
        "steps": {"V1Cube|location|1": [[20.0, "BEZIER", "BEZIER"]]},
    }
    ShotStore._persistence.save(v1_data)
    v1_raw = stored()
    ShotStore.invalidate()
    v1_led = ShotStore.active().edit_ledger
    v1_key = BlenderShotsHost.curve_key("V1Cube", "location", 0)
    check(
        "format 1 load: claims land on their curve's identity, a linked pair's merged",
        v1_key == BlenderShotsHost.curve_key("V1Link", "location", 0)
        and v1_led.key_records(v1_key) == [(1.0, v1_id, "start"), (20.0, v1_id, "end")]
        and v1_led.step_times(BlenderShotsHost.curve_key("V1Cube", "location", 1))
        == [20.0]
        and v1_led.key_times("V1Gone|location|0") == [5.0],
        str(v1_led.to_dict()),
    )
    check("format 1 load: the record stays as stored", stored() == v1_raw)
    # A curve linked duplicates share crosses for EACH sharer -- the carrier
    # bakes one curve per object -- and lands once on a curve both share.
    v1_section = ShotStore.export_transfer()
    v1_keys = v1_section["ledger"]["keys"]
    v1_wanted = {"translateX": [[1.0, v1_id, "start"], [20.0, v1_id, "end"]]}
    check(
        "export_transfer: a linked pair's shared claims cross for each sharer",
        v1_keys.get("V1Cube") == v1_wanted and v1_keys.get("V1Link") == v1_wanted,
        str(v1_keys),
    )
    v1_landed = ShotStore.apply_transfer(v1_section, replace=True)
    check(
        "apply_transfer: a curve two arrivals share takes each claim once",
        [(t, e) for t, _o, e in v1_landed.edit_ledger.key_records(v1_key)]
        == [(1.0, "start"), (20.0, "end")],
        str(v1_landed.edit_ledger.to_dict()),
    )

    # ---- channels + audio through the transfer -----------------------------
    #     (render-effect properties, an ad-hoc keyed property, a sound strip)
    import wave

    from blendertk.audio_utils._audio_utils import AudioUtils
    from blendertk.mat_utils.render_opacity.render_effects import RenderEffects

    xfer_wav = os.path.join(tempfile.gettempdir(), "btk_xfer_footstep.wav")
    with wave.open(xfer_wav, "wb") as fh:  # one second of silence
        fh.setnchannels(1)
        fh.setsampwidth(2)
        fh.setframerate(44100)
        fh.writeframes(b"\x00\x00" * 44100)
    fx = add_keyed_cube("FxCube", [1, 20], 0.0)
    RenderEffects.key_fade([fx], start=1, end=20, direction="in")
    RenderEffects.ensure_highlight_props(fx, color=(1.0, 0.0, 0.0))
    RenderEffects.set_key(fx, '["highlight"]', 1, 0.0, "CONSTANT")
    RenderEffects.set_key(fx, '["highlight"]', 10, 1.0, "BEZIER")
    fx["wobble"] = 0.0
    RenderEffects.set_key(fx, '["wobble"]', 5, 2.0, "LINEAR")
    AudioUtils.remove_all_clips()
    AudioUtils.add_clip(xfer_wav, frame_start=10, name="footstep")
    AudioUtils.trim_clip("footstep", offset_end=4)
    clip_end = AudioUtils.get_clip("footstep")["frame_end"]
    ShotStore.clear_active()
    clear_stored()
    fx_store = ShotStore.active()
    fx_store.define_shot("Fx", 1, 20, objects=["FxCube"])
    section = ShotStore.export_transfer()
    rec = section["channels"]["FxCube"]
    check(
        "channel_records: the fade, the pulse and its colour, the ad-hoc property",
        rec["opacity"]["keys"] == [[1.0, 0.0, "linear"], [20.0, 1.0, "linear"]]
        and rec["highlight"]["keys"] == [[1.0, 0.0, "step"], [10.0, 1.0, "smooth"]]
        and rec["highlightColorR"]["value"] == 1.0
        and rec["wobble"]["keys"] == [[5.0, 2.0, "linear"]]
        and "hide_render" not in rec,
        str(rec),
    )
    check(
        "audio records: the strip's placed span, head trim carried",
        section["audio"]
        == [
            {
                "name": "footstep",
                "file": xfer_wav.replace("\\", "/"),
                "start": 10.0,
                "end": float(clip_end),
                "offset": 0.0,
            }
        ],
        str(section["audio"]),
    )
    # Land on a fresh object and an empty sequencer, twice: a re-apply doubles nothing.
    bpy.data.objects.remove(fx, do_unlink=True)
    AudioUtils.remove_all_clips()
    landed_fx = add_keyed_cube("FxCube", [1, 20], 0.0)
    for _ in range(2):
        ShotStore.apply_transfer(section, replace=True)
    opacity_fc = RenderEffects._fcurve(landed_fx, '["opacity"]')
    highlight_fc = RenderEffects._fcurve(landed_fx, '["highlight"]')
    wobble_fc = RenderEffects._fcurve(landed_fx, '["wobble"]')
    check(
        "apply_channel_records: keys, interpolation, colour and the ad-hoc property land",
        [k.co[0] for k in opacity_fc.keyframe_points] == [1.0, 20.0]
        and [k.interpolation for k in opacity_fc.keyframe_points]
        == ["LINEAR", "LINEAR"]
        and [(k.co[0], k.interpolation) for k in highlight_fc.keyframe_points]
        == [(1.0, "CONSTANT"), (10.0, "BEZIER")]
        and abs(landed_fx["highlightColor"][0] - 1.0) < 1e-6
        and [k.co[0] for k in wobble_fc.keyframe_points] == [5.0],
        str(RenderEffects.channel_records([landed_fx])),
    )
    landed_clip = AudioUtils.get_clip("footstep") or {}
    check(
        "audio lands once, on its placed span",
        len(AudioUtils.list_clips()) == 1
        and landed_clip.get("frame_start") == 10
        and landed_clip.get("frame_end") == clip_end,
        str(AudioUtils.list_clips()),
    )
    AudioUtils.remove_all_clips()
    os.remove(xfer_wav)

    # ---- release_replaced: a key Align / Invert overwrites loses its claims --
    # Left on the frame, a fade's claim passed to the key that landed there,
    # and the next Build deleted that animator key as a dropped behavior
    # (BACKLOG 2026-10-04). A claim names an fcurve by OWNER (``curve_key``).
    import blendertk as btk

    def keyed_x(name, frames):
        bpy.ops.mesh.primitive_cube_add()
        obj = bpy.context.active_object
        obj.name = name
        for f in frames:
            obj.location.x = float(f)
            obj.keyframe_insert(data_path="location", index=0, frame=f)
        return obj

    def select_keys(obj, frames):
        for fc in AnimUtils.get_fcurves(obj):
            for k in fc.keyframe_points:
                k.select_control_point = any(abs(k.co.x - f) < 1e-3 for f in frames)

    ShotStore.clear_active()  # no backend: the stores below write nowhere
    rel_store = ShotStore()
    led = rel_store.edit_ledger
    align_obj = keyed_x("ClaimAlign", (10, 20, 30))
    align_key = BlenderShotsHost.curve_key(align_obj.name, "location", 0)
    led.record_authored(align_key, 20.0, 0, "show", align_obj.name)
    led.record_step(align_key, 20.0, "AUTO", "BEZIER")
    select_keys(align_obj, (10,))
    btk.align_selected_keyframes(
        align_obj, target_frame=20, on_replace=rel_store.release_replaced([align_obj])
    )
    check(
        "release_replaced: Align drops every claim of the key it lands on",
        not led.owns_any(align_key, 20.0) and not led.owns_step(align_key, 20.0),
        str(led.to_dict()),
    )

    invert_obj = keyed_x("ClaimInvert", (10, 20, 30))
    invert_key = BlenderShotsHost.curve_key(invert_obj.name, "location", 0)
    led.record_authored(invert_key, 20.0, 0, "show", invert_obj.name)
    # The reversed copy at 0 (absolute): t' = 30 - t, so 10's copy lands on 20.
    btk.invert_keys(
        invert_obj,
        mode="time",
        start_frame=0,
        relative=False,
        on_replace=rel_store.release_replaced([invert_obj.name]),
    )
    check(
        "release_replaced: Invert's copy drops the claims of the key it lands on",
        not led.owns_any(invert_key, 20.0),
        str(led.to_dict()),
    )

    # Claims name the object as it was called when they were made: a rename
    # since then is followed before the claims are resolved, as every shot
    # edit does (``scene_edit``), or the release names a curve nobody claims.
    renamed = keyed_x("ClaimOldName", (10, 20, 30))
    ren_store = ShotStore()  # has seen the object under its old name
    ren_store.edit_ledger.record_authored(
        BlenderShotsHost.curve_key("ClaimOldName", "location", 0),
        20.0,
        0,
        "show",
        "ClaimOldName",
    )
    renamed.name = "ClaimNewName"
    select_keys(renamed, (10,))
    btk.align_selected_keyframes(
        renamed, target_frame=20, on_replace=ren_store.release_replaced([renamed])
    )
    check(
        "release_replaced: a renamed object's claims are followed, then released",
        not ren_store.edit_ledger.authored(),
        str(ren_store.edit_ledger.to_dict()),
    )

    # ---- remap_moved: a claimed key Align / Invert MOVES keeps its claim -----
    # The in-place Invert of {10, 15, 25, 30} with a fade claimed at 15: the
    # claim rides to 25 with its key.  Left at 15 it passed to the animator key
    # that arrived from 25, which the next Build deleted before keying the fade
    # again beside its own key.
    def value_at(obj, frame):
        fc = next(iter(AnimUtils.get_fcurves(obj)))
        return next(k.co.y for k in fc.keyframe_points if abs(k.co.x - frame) < 1e-3)

    moving = keyed_x("ClaimMoved", (10, 15, 25, 30))
    moving_key = BlenderShotsHost.curve_key(moving.name, "location", 0)
    led.record_authored(moving_key, 15.0, 0, "show", moving.name)
    btk.invert_keys(
        moving,
        mode="time",
        on_replace=rel_store.release_replaced([moving]),
        on_move=rel_store.remap_moved([moving]),
    )
    check(
        "remap_moved: Invert carries a claimed key's claim to its new frame",
        led.authored(obj=moving.name) == [(moving_key, 25.0)]
        and abs(value_at(moving, 25) - 15.0) < 1e-4,
        str(led.to_dict()),
    )
    aligned = keyed_x("ClaimAligned", (10, 30))
    aligned_key = BlenderShotsHost.curve_key(aligned.name, "location", 0)
    led.record_authored(aligned_key, 10.0, 0, "show", aligned.name)
    select_keys(aligned, (10,))
    btk.align_selected_keyframes(
        aligned,
        target_frame=20,
        on_replace=rel_store.release_replaced([aligned]),
        on_move=rel_store.remap_moved([aligned]),
    )
    check(
        "remap_moved: Align carries a claimed key's claim to its new frame",
        led.authored(obj=aligned.name) == [(aligned_key, 20.0)],
        str(led.to_dict()),
    )

    # The owners behind a claim are resolved lazily and ONCE per edit: building
    # the hooks scans nothing; the first curve resolved follows renames and
    # maps the owners for both hooks (claim_hooks shares one resolution).
    lazy = keyed_x("ClaimLazy", (10, 20))
    lazy_key = BlenderShotsHost.curve_key(lazy.name, "location", 0)
    lazy_store = ShotStore()
    lazy_store.edit_ledger.record_authored(lazy_key, 10.0, 0, "show", lazy.name)
    scans = []
    real_follow = lazy_store.follow_renames
    lazy_store.follow_renames = lambda: scans.append(1) or real_follow()
    lazy_rep, lazy_mov = lazy_store.claim_hooks([lazy])
    built = len(scans)
    lazy_fc = next(iter(AnimUtils.get_fcurves(lazy)))
    lazy_mov(lazy_fc, [(10.0, 15.0)])
    lazy_rep(lazy_fc, [20.0])
    check(
        "claim hooks: owners resolved once, lazily, for both hooks",
        built == 0
        and len(scans) == 1
        and lazy_store.edit_ledger.authored(obj=lazy.name) == [(lazy_key, 15.0)],
        f"built={built} scans={len(scans)} {lazy_store.edit_ledger.to_dict()}",
    )

    # ---- a never-keyed HOLD member renamed, then saved (BACKLOG 2026-10-11) --
    # Nothing names a never-keyed object's old name in a later session (no
    # action slot; session_uid is per session), so a rename the store had not
    # followed when the file was saved left its hold shot stale on reopen,
    # and the export dropped its take.  The store follows the session's
    # renames before it is written (``save_pre``).  Last: it loads a file.
    ShotStore.clear_active()
    clear_stored()
    hold_obj = bpy.data.objects.new("HoldProp", None)
    scene.collection.objects.link(hold_obj)
    hold_store = ShotStore.active()
    hold_store.define_shot("HoldShot", 500, 520, objects=["HoldProp"])
    hold_store.save()  # the record names HoldProp
    hold_obj.name = "HoldPropRenamed"
    with ptk.TempArtifacts("btk_hold_rename", policy="scoped") as hold_tmp:
        hold_blend = hold_tmp.path(extension=".blend")
        bpy.ops.wm.save_as_mainfile(filepath=hold_blend)
        bpy.ops.wm.open_mainfile(filepath=hold_blend)  # the next session
        reopened = ShotStore.active()
        reopened.publish_export_view()
        hold_meta = DataNodes.read(ptk.Scope.DELIVERABLE, ptk.SceneRecords.SHOTS.key)
        hold_shots = json.loads(hold_meta)["shots"] if hold_meta else []
        hold_clips = [s.get("clip") for s in hold_shots]
        check(
            "a renamed never-keyed hold member is followed before the save: its "
            "shot is live on reopen, its take declared",
            [s.objects for s in reopened.shots] == [["HoldPropRenamed"]]
            and reopened.stale_shots() == []
            and hold_clips == ["HoldShot"],
            f"{[(s.name, s.objects) for s in reopened.shots]} "
            f"stale={[s.name for s in reopened.stale_shots()]} clips={hold_clips}",
        )
        bpy.ops.wm.read_factory_settings(use_empty=True)  # release the file

    # ---- the one store on the Blender host ---------------------------------
    import blendertk as btk
    from blendertk.anim_utils.shots import _shots as _shots_module

    check(
        "btk.ShotStore is pythontk's one store, running on the Blender host",
        btk.ShotStore is ptk.ShotStore
        and isinstance(ShotStore.running_host(), BlenderShotsHost)
        and isinstance(ShotStore().host, ptk.ShotsHost),
        repr(ShotStore.running_host()),
    )
    try:
        btk.BlenderShotStore
        moved = False
    except AttributeError as e:  # MovedNameError names the new home
        moved = "blendertk.ShotStore" in str(e)
    check(
        "btk.BlenderShotStore is a moved name; the module keeps its binding",
        moved and _shots_module.BlenderShotStore is ShotStore,
    )

    # ---- characterization pin: the saved record, byte for byte -----------
    # Through the scene persistence, as a session saves it.
    ShotStore.clear_active()
    bpy.context.scene.render.fps = 24
    bpy.context.scene.render.fps_base = 1.0
    clear_stored()
    ShotStore.set_persistence(BlenderScenePersistence())
    pin_store = ShotStoreConformance.fill(ShotStore())
    ShotStore.set_active(pin_store)
    pin_store.mark_dirty()
    ShotStore.flush_pending()
    check(
        "the saved shot record is pinned byte for byte",
        stored() == ShotStoreConformance.payload(),
        repr(stored()),
    )
    ShotStore.invalidate()  # the file-open path: reload from the record
    pin_reloaded = ShotStore.active()
    pin_again = ptk.SceneRecords.SHOT_STORE.encode(pin_reloaded.to_dict())
    check(
        "a reloaded store saves the same bytes",
        pin_reloaded is not pin_store
        and pin_again == ShotStoreConformance.payload(),
        repr(pin_again),
    )

    # cleanup class state so a later suite in the same process starts clean
    ShotStore.clear_active()
    ShotStore._prefs_dir_override = None
    clear_stored()

    return lines


def scene_checks(check):
    """Each scene of a file has its own shots and stash: what one's store holds is written to no other.

    Bug (2026-12-29): with another scene in the window the store of the one before stayed active, and
    its next write (an edit, a rename noticed as the file was saved) put its shots over the other's."""
    import json
    import bpy
    from blendertk import BlenderShotsHost, KeyStash, ShotStore

    folder = tempfile.mkdtemp(prefix="btk_scenes_")
    both = {"SA": {"SHOT_A": ["A"]}, "SB": {"SHOT_B": ["B"]}}

    def record(scene, key="shot_store"):
        group = scene.get("data_internal")
        return json.loads(group.get(key) or "{}") if group else {}

    def held():
        """``{scene: {shot: members}}``, as the file says it."""
        return {s.name: {one["name"]: one["objects"] for one in record(s).get("shots", ())} for s in bpy.data.scenes}

    def names():
        return [shot.name for shot in ShotStore.active().sorted_shots()]

    def go(name):
        bpy.context.window.scene = bpy.data.scenes[name]

    def step(name):
        bpy.ops.ed.undo_push(message=name)

    def add(name, members=(), start=100, store=None):
        store = store or ShotStore.active()
        with store.scene_edit(name):
            store.define_shot(name, start, start + 20, objects=list(members))
        return store

    def two(at="SA"):
        """A file of two scenes, a shot in each, the one called *at* in the window and its store active."""
        ShotStore.clear_active(), KeyStash.set_persistence(None), KeyStash.invalidate()
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.context.scene.name = "SA"
        bpy.data.scenes.new("SB")
        step("scenes")
        for scene, member in ("SA", "A"), ("SB", "B"):
            go(scene), step("switched")
            obj = bpy.data.objects.new(member, bpy.data.meshes.new(member))
            bpy.context.scene.collection.objects.link(obj)
            ShotStore.clear_active()
            add(f"SHOT_{member}", [member], 0)
        go(at), step("switched")
        ShotStore.clear_active()
        return ShotStore.active()

    def saved():
        bpy.ops.wm.save_as_mainfile(filepath=os.path.join(folder, "two.blend"))

    # ---- the scene in the window
    two(), go("SB")
    got = names()
    check("another scene in the window: active() has that one's shots", got == ["SHOT_B"], got)
    two(), go("SB"), add("NEW")
    check("a shot made there is that scene's, and the other keeps its own", held() == {**both, "SB": {"SHOT_B": ["B"], "NEW": []}}, held())
    two()
    bpy.data.objects["A"].name = "A2"
    go("SB"), saved()
    check("a member renamed, another scene, a save: each scene keeps its own", held() == {"SA": {"SHOT_A": ["A2"]}, "SB": both["SB"]}, held())
    two(), go("SB"), names()
    obj = bpy.data.objects["A"]
    copy = obj.copy()
    copy.animation_data_create()
    bpy.data.scenes["SA"].collection.objects.link(copy)
    obj.name = "A2"
    go("SA"), ShotStore.active().follow_renames()
    got = ShotStore.active().shots[0].objects
    check("a member renamed while another scene is in the window is followed once it is back", got == ["A2"], got)
    two(), go("SB"), saved()
    check("another scene and a save change nothing", held() == both, held())
    two()
    got = []
    for name in ("SB", "SA", "SB"):
        with bpy.context.temp_override(scene=bpy.data.scenes[name]):  # as from a window that shows it
            got.append(names())
            add(f"IN_{name}_{len(got)}")
    want = {"SA": {**both["SA"], "IN_SA_2": []}, "SB": {**both["SB"], "IN_SB_1": [], "IN_SB_3": []}}
    check("two windows on two scenes: each is read and written as the one that asks", got == [["SHOT_B"], ["SHOT_A"], ["SHOT_B", "IN_SB_1"]] and held() == want, (got, held()))

    # ---- a write that waits, as in a windowed session
    with mock.patch.object(BlenderShotsHost, "schedule_flush", staticmethod(lambda _store: None)):
        for said, asked in ("before anything asks", False), ("once the other's store is active", True):
            store = two()
            store.define_shot("LATE", 100, 120, objects=[])
            go("SB")
            if asked:
                names()
            store._flush_dirty()
            check(f"a write that waited, made {said}, lands in its own scene", held() == {**both, "SA": {"SHOT_A": ["A"], "LATE": []}}, held())

    # ---- an edit that runs
    for said, asked in ("", False), (", and asks for that one's store", True):
        store = two()
        with store.scene_edit("moves on"):
            store.define_shot("FIRST", 100, 120, objects=[])
            go("SB")
            other = names() if asked else ["SHOT_B"]
            store.define_shot("THEN", 200, 220, objects=[])
        check(f"an edit whose script changes the scene{said} is its own scene's, whole", held() == {**both, "SA": {"SHOT_A": ["A"], "FIRST": [], "THEN": []}} and other == names() == ["SHOT_B"], (held(), other))

    # ---- deleted, copied
    store = two()
    store.shots[0].name = "PENDING"
    store._dirty = True
    bpy.data.scenes.remove(bpy.data.scenes["SA"])
    saved()
    check("a scene deleted with its store active: nothing is written elsewhere", held() == {"SB": both["SB"]} and names() == ["SHOT_B"], (held(), names()))
    two()
    bpy.ops.scene.new(type="FULL_COPY")
    copy = bpy.context.scene.name
    got = names()
    add("IN_COPY")
    check("a scene copied has the shots of its source, and its own from then on", got == ["SHOT_A"] and held()["SA"] == both["SA"] and list(held()[copy]) == ["SHOT_A", "IN_COPY"], (got, held()))

    # ---- undo
    two(), add("E1"), go("SB"), step("switched")
    got = [names()]
    for direction in ("undo", "undo", "redo", "redo"):
        getattr(bpy.ops.ed, direction)()
        got.append(names())
        saved()  # writes what the store holds
        got[-1] = got[-1], list(held()["SA"]), list(held()["SB"])
    ea, e1 = ["SHOT_A"], ["SHOT_A", "E1"]
    want = [["SHOT_B"], (e1, e1, ["SHOT_B"]), (ea, ea, ["SHOT_B"]), (e1, e1, ["SHOT_B"]), (["SHOT_B"], e1, ["SHOT_B"])]
    check("undo a change of scene and the edit before it, and redo both", got == want, got)
    two(), add("E1"), go("SB"), step("switched"), names(), go("SA"), step("switched"), names()
    got = []
    for direction in ("undo", "undo", "undo", "redo"):
        getattr(bpy.ops.ed, direction)()
        got.append((bpy.context.scene.name, names()))
    ShotStore.active().mark_dirty()
    check("...with the scene left and come back to", got == [("SB", ["SHOT_B"]), ("SA", e1), ("SA", ea), ("SA", e1)] and list(held()["SA"]) == e1, (got, held()))

    # ---- the scene left and come back to: the same store
    store = add("E1") if two() else None
    store.gap, store.source_csv = 7, "sheet.csv"
    store.set_object_hidden("A")
    go("SB"), names(), go("SA")
    check("a scene back in the window has the store it had", ShotStore.active() is store, ShotStore.active())
    store.shots[0].name = "MOVED"
    store.mark_dirty(), store._flush_dirty()
    check("...and what is done through one kept meanwhile is saved", list(held()["SA"]) == ["MOVED", "E1"], held())
    store.shots[0].name = "SHOT_A"
    store.mark_dirty(), store._flush_dirty()
    bpy.ops.ed.undo()
    now = ShotStore.active()
    got = names(), now.gap, now.source_csv, sorted(now.hidden_objects)
    check("...and an undo winds back the edit alone, as with no look at another", got == (["SHOT_A"], 7, "sheet.csv", ["A"]), got)
    two(), go("SB"), names()
    group = bpy.data.scenes["SA"]["data_internal"]
    group["shot_store"] = group["shot_store"].replace("SHOT_A", "CHANGED")
    bpy.data.scenes["SA"].render.fps = 60
    go("SA")
    got = names(), ShotStore.active().scene_fps
    check("...but is read again where its record was changed meanwhile", got == (["CHANGED"], 60.0), got)
    two(), go("SB"), names()
    bpy.data.scenes["SA"].render.fps = 60
    go("SA")
    got = names(), ShotStore.active().scene_fps
    check("...and takes the rate its scene has by now", got == (["SHOT_A"], 60.0), got)

    # ---- its rate, its listeners
    store = two()
    store.mark_dirty()
    go("SB")
    bpy.context.scene.render.fps = 60
    ShotStore._persistence._on_time_unit_changed()
    got = record(bpy.data.scenes["SA"])["scene_fps"], ShotStore.active().scene_fps
    check("another scene's frame rate is not taken for this one's", got == (24.0, 60.0) and held() == both, (got, held()))
    two()
    heard = []
    listener = lambda _event: heard.append(names())
    ShotStore.add_invalidation_listener(listener)
    go("SB"), names(), names()
    check("an open panel is told once, and reads the new scene's", heard == [["SHOT_B"]], heard)
    go("SA")
    getattr(ShotStore._persistence, "follow_scene", names)()  # as the window tells it, which no headless one does
    check("...once the window changes it, asked or not", heard == [["SHOT_B"], ["SHOT_A"]], heard)
    ShotStore.remove_invalidation_listener(listener)

    # ---- the key stash is a scene's too
    two()
    for name in ("SA", "SB"):
        go(name)
        obj = bpy.context.scene.objects[name[-1]]
        for frame in (1, 10):
            obj.location.x = frame
            obj.keyframe_insert("location", index=0, frame=frame)
        KeyStash.active().stash([obj], (1, 10), label=f"CLIP_{name}")
    clips = lambda: {s.name: [clip["label"] for clip in record(s, "key_stash").get("clips", ())] for s in bpy.data.scenes}
    got = clips()
    go("SA")
    KeyStash.active().clips[0].label = "RENAMED"
    KeyStash.active()._dirty = True
    go("SB")
    now = [clip.label for clip in KeyStash.active().clips]
    check("each scene has its own stash", got == {"SA": ["CLIP_SA"], "SB": ["CLIP_SB"]} and now == ["CLIP_SB"] and clips() == {"SA": ["RENAMED"], "SB": ["CLIP_SB"]}, (got, now, clips()))

    ShotStore.clear_active(), KeyStash.set_persistence(None), KeyStash.invalidate()
    bpy.ops.wm.read_factory_settings(use_empty=True)
    shutil.rmtree(folder, ignore_errors=True)


if __name__ == "__main__":
    try:
        result_lines = _run_shots_adapter_checks()

        def checked(label, cond, detail=""):
            tail = f" - {detail}" if detail and not cond else ""
            result_lines.append(f"{'OK' if cond else 'FAIL'}: {label}{tail}")

        scene_checks(checked)
    except Exception as e:  # pragma: no cover - harness failure prints its own trace
        import traceback

        traceback.print_exc()
        result_lines = [f"FAIL: harness raised — {e!r}"]

    print("\n".join(result_lines))
    passed = sum(1 for ln in result_lines if ln.startswith("OK"))
    ok = bool(result_lines) and all(ln.startswith("OK") for ln in result_lines)
    print(f"===RESULT: {'PASS' if ok else 'FAIL'}=== ({passed}/{len(result_lines)})")
