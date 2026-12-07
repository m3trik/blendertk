# What the mayapy conversion scripts read of a scene and do to it, whatever the carrier
# (Maya -> Blender pull).
#
# Not a script of its own: ``MayaSceneImport.render_script`` places this text in each
# conversion template where the template names it, so the FBX and the USD scripts hold
# one text. It uses what the script it is placed in defines (its imports, its run's
# values).

# ShaderFX game shaders, which neither carrier holds: FBX writes a "Maya|TEX_*"
# custom-property set that Blender's importer ignores outright ("material link ...
# ignored"), and the mayaUsd registry has no exporter for them (they would arrive as
# displayColor only).
STINGRAY_SHADER_TYPES = ("StingrayPBS", "ShaderfxShader")
# The StingrayPBS texture slots worth carrying (the env/IBL cubes and BRDF lut
# are renderer plumbing, not material textures).
STINGRAY_TEX_SLOTS = (
    "TEX_color_map",
    "TEX_normal_map",
    "TEX_metallic_map",
    "TEX_roughness_map",
    "TEX_ao_map",
    "TEX_emissive_map",
)


def _ns_safe(name):
    """*name* with namespace colons flattened (``ns:mat`` -> ``ns_mat``).

    Nodes we CREATE must live at the root namespace under a colon-free name:
    a referenced scene's materials are namespaced (``loadReferenceDepth="all"``),
    and a colon in the exported node name is at the mercy of the exporter's
    mangling -- the Blender-side slot match then silently misses. A flat name
    round-trips verbatim."""
    return name.replace(":", "_")


def _get_first(cmds, node, names, default):
    """First readable attribute value among *names* (attr-name drift across the
    standardSurface family), else *default*."""
    for name in names:
        try:
            value = cmds.getAttr(f"{node}.{name}")
            return value[0] if isinstance(value, list) else value
        except Exception:
            continue
    return default


def _resolve_workspace(cmds, scene_path):
    """Open the Maya project owning *scene_path* (nearest workspace.mel above it).

    Without it, headless Maya cannot resolve project-relative texture paths
    (``sourceimages/...``): the file then carries unresolvable strings (pink
    materials in Blender -- Blender's image search only looks near the file,
    which sits in the temp dir) and the manifest collects no files. Returns the
    project root, or None when the scene lives outside any project.
    """
    directory = os.path.dirname(os.path.abspath(scene_path))
    while True:
        if os.path.isfile(os.path.join(directory, "workspace.mel")):
            try:
                cmds.workspace(directory, openWorkspace=True)
                return directory
            except Exception:
                return None
        parent = os.path.dirname(directory)
        if parent == directory:
            return None
        directory = parent


def _open_scene(cmds, path):
    """Open *path*, tolerating the RuntimeError noise of a scene that LOADED but
    reported errors -- missing renderer plugins, unknown nodes, deprecated
    requires lines (routine for production scenes on a vanilla mayapy). The
    content is in memory either way; aborting the whole conversion over it
    costs the user an import that would have worked. A failed open -- nothing
    loaded -- still raises."""
    try:
        cmds.file(
            path, open=True, force=True, ignoreVersion=True, loadReferenceDepth="all"
        )
    except RuntimeError as error:
        opened = cmds.file(query=True, sceneName=True) or ""
        if os.path.normcase(os.path.abspath(opened)) != os.path.normcase(
            os.path.abspath(path)
        ):
            raise
        print("scene opened with load errors (tolerated): {}".format(error))


def _plug_source(cmds, attr):
    """Return the source plug connected into *attr*, or None."""
    try:
        cons = cmds.listConnections(attr, source=True, destination=False, plugs=True)
        return cons[0] if cons else None
    except Exception:
        return None


def _drawn_off(cmds, node):
    """Whether the drawing override of *node* (a transform or a shape) hides it: its
    own, or a display layer's, which Maya drives each member's override with."""
    return cmds.getAttr(node + ".overrideEnabled") and not cmds.getAttr(node + ".overrideVisibility")


def hide_as_drawn(cmds):
    """Switch off each transform the screen does not show for a reason no carrier
    holds -- a hidden display layer, a drawing override, a shape hidden by itself --
    and return how many.

    Both carriers state a transform's own ``visibility`` and nothing else, so what a
    layer hides arrived visible. Only a plain switch is set: a keyed, driven or
    referenced one says more than the layer, and stays. This scene is a throwaway
    copy. A live send, which may not touch the scene, states the same objects in its
    manifest (mayatk's ``BlenderBridge._manifest_undrawn``).
    """
    shapes = cmds.ls(shapes=True, long=True, noIntermediate=True) or []
    doomed = {n for n in (cmds.ls(type="transform", long=True) or []) + shapes if _drawn_off(cmds, n)}
    for shape in shapes:
        if not cmds.getAttr(shape + ".visibility") and not cmds.listConnections(
            shape + ".visibility", source=True, destination=False
        ):
            doomed.add(shape)
    hidden = 0
    for node in sorted(doomed):
        if not cmds.objectType(node, isAType="transform"):
            node = node.rsplit("|", 1)[0]
            drawn = cmds.listRelatives(node, shapes=True, noIntermediate=True, fullPath=True) or []
            if any(other not in doomed for other in drawn) or cmds.listRelatives(node, children=True, type="transform"):
                continue  # it draws something else: the transform cannot say it
        plug = node + ".visibility"
        if not cmds.getAttr(plug) or cmds.listConnections(plug, source=True, destination=False):
            continue
        try:
            cmds.setAttr(plug, lock=False)
            cmds.setAttr(plug, False)
            hidden += 1
        except RuntimeError as error:  # a reference holds it
            print("hidden on screen, not carried: {} ({})".format(node, str(error).strip()))
    if hidden:
        print("visibility: {} object(s) a layer, an override or their shape hides.".format(hidden))
    return hidden


def state_lost_textures(cmds, home):
    """Spell whole each texture path that is relative and names no file; return how
    many. *home* is the scene's project, or its folder where it has none.

    A carrier takes such a path as it is, so the receiver reads it against the payload:
    the material named a folder of a temp run that was gone by then, where a person
    has to see which of their own files is lost. This scene is a throwaway copy.
    """
    lost = 0
    for node in cmds.ls(type="file") or []:
        path = cmds.getAttr(node + ".fileTextureName") or ""
        if not path or os.path.isabs(path) or _resolved_file(cmds, node):
            continue
        try:
            cmds.setAttr(node + ".fileTextureName", os.path.join(home, path).replace(os.sep, "/"), type="string")
            lost += 1
        except RuntimeError as error:  # a reference holds it
            print("texture path kept as it is: {} ({})".format(node, str(error).strip()))
    return lost


def uniquify_short_names(cmds):
    """Rename transforms until no two share a short name; return how many moved.

    Maya permits duplicate short names under different parents, and production
    scenes are full of them: the module this was measured on holds FOUR transforms
    called ``handle_A``, four ``handle_B``, and 466 duplicated names over 487 extra
    nodes. Every by-name section of the manifest is keyed by SHORT name, because
    the Blender side has no DAG path to match on -- so a duplicate is ambiguous and
    each collector degrades rather than guess:

    * the FBX route's ``_collect_baked_visibility`` DROPS a name whose same-named
      objects baked different curves ("no keys beats wrong keys"), which is why
      20 instanced parts arrived in Blender still drawn through the frames Maya
      hides them -- and why they started arriving correctly only after a round
      trip had made the names unique by accident. Measured as `hop1` 65 animated
      objects against `hop3` 85, where hop3 is the right answer.
    * ``_classify_rig_machinery`` KEEPS apparatus that shares a short name with a
      node that must survive, so a rig's leftovers travel with the payload.

    Renaming here retires the whole class, and makes the two legs symmetric: the
    return direction already folds every name to something Maya can hold
    (``sanitize_names``), and this one makes every name it sends unique. Between
    them, a payload this bridge writes carries globally-unique, Maya-legal names.

    JOINTS are left alone. Nothing measured needs them (the production module has
    no duplicated joint name at all), while a joint name can be embedded in an
    expression's text and is what ``_export_ready_skins`` builds its flattened
    skeletons against -- so they keep whatever ambiguity they have, and the
    collectors keep degrading for them exactly as before.

    Renames run DEEPEST FIRST: renaming an ancestor invalidates the DAG paths of
    every descendant below it, and the deepest node's path can never be
    invalidated by a rename still to come. A locked or referenced node simply
    keeps its name, the way ``fbx_safe_materials`` keeps an untranslatable shader.
    This Maya session is throwaway -- opened from the source, never saved -- so no
    rename reaches the artist's file.
    """
    every = cmds.ls(type="transform", long=True) or []
    joints = set(cmds.ls(type="joint", long=True) or [])
    by_short = {}
    for path in every:
        if path not in joints:
            by_short.setdefault(path.rsplit("|", 1)[-1], []).append(path)

    # Seeded from EVERY transform, joints included: they are excluded from being
    # renamed, not from holding a name, and handing their short name to something
    # else would create the duplicate this pass exists to remove.
    taken = {path.rsplit("|", 1)[-1] for path in every}
    planned = []
    for short, paths in sorted(by_short.items()):
        if len(paths) < 2:
            continue
        # The first keeps the artist's name; only its twins move.
        for path in sorted(paths)[1:]:
            index, candidate = 1, "{}_1".format(short)
            while candidate in taken:
                index += 1
                candidate = "{}_{}".format(short, index)
            taken.add(candidate)
            planned.append((path, candidate))
    if not planned:
        return 0

    renamed, refused = 0, 0
    for path, candidate in sorted(planned, key=lambda item: -item[0].count("|")):
        try:
            cmds.rename(path, candidate)
            renamed += 1
        except RuntimeError:  # locked or referenced -- it keeps its name
            refused += 1
    print(
        "names: {} duplicate short name(s) made unique for the carrier{}.".format(
            renamed,
            "; {} locked/referenced and left".format(refused) if refused else "",
        )
    )
    return renamed


def _export_ready_skins(cmds, frames, root_parent):
    """One shear-free skeleton per mesh skin, before the export reads the scene.

    mayaUsd's exporter writes NO skin for a skinCluster whose influences do not share
    one root joint -- silently: the deformed points get baked per frame instead
    and Blender streams them from the payload (measured: 14 production wire
    looms, each skinned to a joint chain plus an anchor joint under a second
    root). Blender's FBX importer fails the same skin differently (two armatures,
    the mesh parented to the wrong one), so both routes run this. mayatk's
    ``SkinUtils.flatten_influences`` reparents every influence flat under one
    new root with world-fitted keys at *frames* -- the joint locals are then
    TRS-exact too, where a stretched chain shears -- and un-pins the skinned
    meshes for an armature-relative importer. *root_parent* is where that root
    goes, and the two importers need different answers: ``"ancestor"`` (USD)
    keeps the skeleton on the mesh's own parent chain, ``"world"`` (FBX) puts
    it in a new top-level group, because Blender's FBX importer places a
    skinned mesh from its armature node's LOCAL bind matrix -- right only for a
    top-level armature node (nested: seven production looms 2.4-3.7 m out).
    Guarded like the FBX route's smart bake: without mayatk on ``PYTHONPATH``
    the export proceeds as authored and says so.

    Returns the manifest's ``bones`` section -- ``{joint: the joint that was its
    parent}``, short names, only where both ends are flattened influences. The
    flatten is what removes that hierarchy and nothing in the payload records it,
    yet both importers size a bone from the distance to its children: a skeleton
    of siblings arrives drawn at the ROOT's spread (measured: 2.49 m bones on a
    loom whose joints sit 0.89 cm apart). Blender re-derives the lengths from
    this; the joint transforms stay flat, which is what keeps them exact.
    """
    try:
        from mayatk.rig_utils.skinning import SkinUtils
    except Exception as error:
        print(
            "skins: mayatk unavailable ({}); a skin spanning several joint roots "
            "exports as baked points.".format(error)
        )
        return {}
    try:
        roots = SkinUtils.flatten_influences(
            frames=frames, root_parent=root_parent, orient_bones=True
        )
    except Exception:
        print("skins: flatten failed; skins export as authored.")
        traceback.print_exc()
        return {}
    bones = {}
    for root, influences in roots.items():
        # Short names: the parents were read BEFORE the flatten, so their long
        # paths are stale -- and a bone is named for the joint either way.
        shorts = set(path.rsplit("|", 1)[-1] for path in influences)
        for path, parent in influences.items():
            parent = parent.rsplit("|", 1)[-1]
            if parent in shorts:
                bones[path.rsplit("|", 1)[-1]] = parent
        print(
            "skins: {} <- {} influence(s)".format(
                root.rsplit("|", 1)[-1], len(influences)
            )
        )
    return bones


def scene_settings(cmds):
    """The scene's time setup -- the manifest's ``scene`` section, the one part of a
    scene neither intermediate round-trips whole (FBX carries the fps, USD the
    sampled range). Keys mirror ``btk.scene_settings`` / ``mtk.scene_settings``:
    ``fps`` (frames per second, from the API so a custom rate needs no name
    table), the playback range the timeline plays (``frame_start``/``frame_end``
    = Maya's min/max), the full animation range (``anim_start``/``anim_end`` =
    ast/aet) and ``frame_current``. Dependency-free copy of
    ``mtk.EnvUtils.scene_settings`` (the send direction's in-process reader),
    drift-guarded by
    ``mayatk/tests/test_blender_bridge.py::TestPullTemplateCopiesMatchTheirSource``.
    """
    import maya.api.OpenMaya as om

    def playback(**flag):
        return cmds.playbackOptions(query=True, **flag)

    return {
        "fps": om.MTime(1.0, om.MTime.kSeconds).asUnits(om.MTime.uiUnit()),
        "frame_start": playback(minTime=True),
        "frame_end": playback(maxTime=True),
        "anim_start": playback(animationStartTime=True),
        "anim_end": playback(animationEndTime=True),
        "frame_current": cmds.currentTime(query=True),
    }


def scene_lights(cmds, carrier="fbx"):
    """The manifest's ``lights`` section: every light in the scene, stated once
    in UsdLux's terms (``pythontk.LightTransfer`` entries), each keyed to its
    light's path in the *carrier* the route writes.

    Each route passes its own: the FBX ships a light's transform as a null
    (lights never ride inside it: Blender 5.1's importer aborts on the first
    one), keyed by the transform's path, namespace kept, and loses its
    rotation, so its entries carry the aim; on USD each is keyed by the light
    prim mayaUsd writes (the shape's own beneath its transform's where the
    transform holds another child) and carries no aim, a prim keeping the
    rotation. The Blender side makes each node the light its entry states.
    The entries come from mayatk's ``BlenderBridge._manifest_lights`` -- the
    send direction's writer, not a copy of it -- so without mayatk importable
    the scene arrives without them rather than not at all, and a printed line
    says so.
    """
    try:
        from mayatk.env_utils.blender_bridge._blender_bridge import BlenderBridge
    except Exception as error:  # noqa: BLE001 -- degrade, never fail the conversion
        print("lights: mayatk unavailable ({}); not carried.".format(error))
        return []
    try:
        return BlenderBridge()._manifest_lights(
            cmds.ls(type="transform", long=True) or [], carrier=carrier
        )
    except Exception:  # noqa: BLE001
        print("lights: collection failed; not carried.")
        traceback.print_exc()
        return []


def _reads_time(cmds):
    """Whether anything in the scene can change with the frame: a time-input
    curve, or a node wired to a time node's value (an expression that reads
    time, a simulation, a cache; a message plug carries none, as the records
    carrier's keep-alive input). A constraint, an IK handle or a driven key is
    not on the list: its motion is its driver's, and a driver nothing animates
    holds one pose. mayatk's ``AnimUtils.scene_has_animation``, restated in Maya's own
    modules so a bare mayapy can ask. Measured on a real rig with no animation and an 11,250-frame
    range: 595 objects baked on every frame, 160 MB of constant keys in a
    166 MB FBX."""
    if cmds.ls(type=("animCurveTL", "animCurveTA", "animCurveTU", "animCurveTT")):
        return True
    return any(
        not plug.endswith(".message")
        for clock in cmds.ls(type="time") or []
        for plug in (
            cmds.listConnections(
                clock, source=False, destination=True, connections=True, plugs=True
            )
            or []
        )[::2]
    )


def _transfer_rig(cmds, frames):
    """Rig mode (schema 15.2): extract the RigGraph, plan it against the
    CONSUMER's capability (``RIG_CAPABILITY``, sent into this template), smart-
    bake ONLY what the plan says, and sample the built records' targets so the
    consumer can verify what it builds. Returns the manifest's ``rig`` section,
    or ``{}`` when mayatk is unavailable -- printed, never silent. Kept
    dependency-free and IDENTICAL between the FBX and USD templates (guarded)."""
    import json

    if not RIG_CAPABILITY:
        print("rig: no consumer capability was sent; nothing to plan against.")
        return {}
    try:
        from mayatk.rig_utils.rig_graph_extract import RigGraphExtractor
        from pythontk import RigCapability, RigGraph, RigPlanner
    except Exception as error:
        print("rig: mayatk unavailable ({}); rig logic is not carried.".format(error))
        return {}
    try:
        data = RigGraphExtractor().extract()
        graph = RigGraph.from_dict(data)
        plan = RigPlanner.plan(
            graph, RigCapability.from_dict(json.loads(RIG_CAPABILITY))
        )
    except Exception:
        print("rig: extraction or planning failed; rig logic is not carried.")
        traceback.print_exc()
        return {}
    coverage = graph.coverage()
    print(
        "rig: {} record(s); {} to build, {} node(s) to bake, {} unaccounted driver(s).".format(
            len(data["records"]),
            len(plan.build),
            len(plan.bake),
            coverage["unaccounted"],
        )
    )
    path_of = {n["id"]: n.get("path") for n in data["nodes"]}
    bake_paths = [
        path_of[i] for i in plan.bake if path_of.get(i) and cmds.objExists(path_of[i])
    ]
    if bake_paths and INCLUDE_ANIMATION:
        try:
            from mayatk.anim_utils.smart_bake._smart_bake import SmartBake

            result = SmartBake(
                objects=bake_paths,
                use_override_layer=True,
                bake_blend_shapes=True,
                bake_inherited_visibility=False,
                optimize_keys=False,
                restorable=False,
            ).execute()
            print(
                "rig: baked {} object(s) the plan could not build.".format(
                    result.baked_count
                )
            )
        except Exception:
            print("rig: scoped bake failed; unbuilt records arrive static.")
            traceback.print_exc()
    verify_frames = sorted(
        {
            f
            for rid in plan.build
            for f in (plan.verify.get(rid, {}).get("frames") or [])
        }
    )
    if not verify_frames:
        verify_frames = (
            [frames[0], frames[-1]] if frames else [cmds.currentTime(query=True)]
        )
    targets = sorted({i for rid in plan.build for i in graph.record(rid).target_ids()})
    samples = {}
    now = cmds.currentTime(query=True)
    try:
        for frame in verify_frames:
            cmds.currentTime(frame)
            for node_id in targets:
                path = path_of.get(node_id)
                if path and cmds.objExists(path):
                    samples.setdefault(node_id, {})[str(frame)] = cmds.xform(
                        path, query=True, worldSpace=True, translation=True
                    )
    finally:
        cmds.currentTime(now)
    return {
        "graph": data,
        "plan": plan.to_dict(),
        "coverage": coverage,
        "verify_samples": samples,
    }


def _classify_rig_machinery(rig=None):
    """Name the rig apparatus the bake left inert, for the consumer to drop.

    A carrier ships every DAG node as an object, so a rig that could not travel
    arrives TWICE over: its motion, as keys on whatever renders, AND the whole
    apparatus that used to produce that motion -- which in the target selects,
    draws and drives nothing. On the production module it is 924 of 2727
    transforms, and it lands identically in BAKE mode, because baking never
    removed it.

    Named here rather than DELETED here, deliberately: the USD route has no bake
    (mayaUsd samples the live scene per frame), so deleting a constraint on this
    side would delete the motion it was about to sample. What this names, the
    consumer drops once the payload is in.

    The census is mayatk's ``RigGraphExtractor.machinery`` (the Maya facts, over
    ``ptk.RigMachinery``'s rule) -- the one the Scene Exporter and the WebXR
    preview drop the same apparatus from their own FBX with -- so every route
    holds the same opinion of what a rig's apparatus is.

    Parameters:
        rig: The manifest's ``rig`` section when rig mode built one; its graph
            is reused and its BUILT records' nodes are kept.

    Returns:
        dict: ``{maya dag path: kind}``. Empty when nothing qualifies, and empty
        on ANY failure: this is a cleanup, never a reason to lose a conversion.
    """
    try:
        from mayatk.rig_utils.rig_graph_extract import RigGraphExtractor
    except Exception as error:
        print(
            "rig: mayatk unavailable ({}); the rig's apparatus travels with it.".format(
                error
            )
        )
        return {}
    try:
        kinds, kept = RigGraphExtractor().machinery(rig=rig)
    except Exception:
        print("rig: machinery census failed; the rig's apparatus travels with it.")
        traceback.print_exc()
        return {}
    if kept:
        print(
            "rig: {} apparatus node(s) share a short name with a node that "
            "must survive; kept.".format(len(kept))
        )
    return kinds


def _progress(done, total, text):
    """A ``pythontk.ProgressRelay`` marker line, flushed so the parent's footer sees it
    while the conversion runs. Spelled out: the marker protocol needs no import."""
    print("::progress:: {}/{} {}".format(done, total, text), flush=True)


def scene_data_sections(cmds, spell):
    """The scene's portable records as manifest sections (``shots``,
    ``records``), or ``{}``.

    Neither carrier has a place for a shot, an emissive group's membership or
    any other tool record, so they cross as data and ``MayaSceneImport`` lands
    them 1:1. mayatk writes them (``DataNodes.transfer_sections`` over
    ``pythontk.RecordTransfer``), names spelled by *spell* as the carrier will
    write them. Guarded like the other mayatk pre-passes: without mayatk on
    ``PYTHONPATH`` nothing is carried, and a printed line says so.
    """
    try:
        from mayatk.node_utils.data_nodes import DataNodes
    except Exception as error:  # noqa: BLE001 -- degrade, never fail the conversion
        print("scene data: mayatk unavailable ({}); not carried.".format(error))
        return {}
    try:
        # A scene baked before the lightmap folder moved off the markers still
        # carries it ON them (2026-09-23): lift it into the private record
        # first -- the markers ride this conversion's carrier, and the record is
        # what crosses (shipped absolute from this scene's own project). The
        # scene is this conversion's throwaway copy, so the lift is never saved.
        from mayatk.light_utils.lightmap_baker.lightmap_records import (
            LightmapRecords,
        )

        LightmapRecords.migrate_folder_hints()
    except Exception:  # noqa: BLE001 -- degrade: the maps are still searched for
        print("scene data: legacy lightmap folders not lifted:")
        traceback.print_exc()
    try:
        return DataNodes.transfer_sections(spell=spell) or {}
    except Exception:  # noqa: BLE001
        print("scene data: could not read the scene's records; not carried:")
        traceback.print_exc()
        return {}


def _exit(code):
    """Leave without teardown. ``os._exit`` is not enough on Windows: it still runs
    every DLL's detach, where Maya's static destructors fault and its crash handler
    saves the open scene into the temp dir -- a 366 MB ``[Recovered]`` copy per
    production conversion (measured). ``pythontk.ProcessExit`` skips detach; without
    pythontk on the path this degrades to ``os._exit``."""
    sys.stdout.flush()
    sys.stderr.flush()
    try:
        from pythontk.core_utils.process_exit import ProcessExit
    except Exception:  # noqa: BLE001 -- the exit must never raise
        os._exit(code)
    ProcessExit.hard_exit(code)


def _withhold(artifact):
    """Remove *artifact* and its sidecar after a failed run: whatever it left
    behind must never pass as the conversion.

    Success is judged by the artifact, and an exporter can fail AFTER opening its
    file -- Maya's USD exporter writes a layer before it refuses a scene
    (measured: a root-level joint), so the partial payload passed, the non-zero exit was
    tolerated as a teardown crash, and the caller reported a missing sidecar in
    place of the exporter's own message. A payload whose sidecar failed is as
    wrong: it imports without what the sidecar rebuilds."""
    for path in (artifact, artifact + ".manifest.json"):
        try:
            os.remove(path)
        except OSError:
            pass
