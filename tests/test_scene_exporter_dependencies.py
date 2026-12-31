"""Scene Exporter: the FBX carries every file its scene records name (blendertk).

The user's decision (2026-10-05): "all dependencies should be embedded into the
fbx. 0 sidecar." A cube with a committed lightmap and a HORIZON shadow rig is
exported through the real ``SceneExporter.perform_export``: the FBX must embed
its material's texture (``embed_textures``, pinned over any preset), the
lightmap, the silhouette and the horizon map -- ``FbxUtils.finish_deliverable``
(``pythontk.FbxMedia.embed_dependencies``), the same post-write step as mayatk's
-- and nothing may land beside it: processed maps stage in scratch, and the
exporter's own ``.scene_data.json`` record lives in the per-user store. The
Unity half of the contract (only the FBX copied in, every map resolved) is
the Unity package's samples' Edit Mode tests (``<F>SampleTests``) and their
twins' (``m3trik/tests/unity_e2e/``: each sample delivered again, this
exporter's among them, and held to the same tests).

Run: blender --background --factory-startup --python blendertk/tests/test_scene_exporter_dependencies.py
"""

import contextlib
import os
import sys
import traceback
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
MONO = os.path.dirname(REPO)
# uitk: the task definitions build their tooltips with its TooltipFormat.
for p in (REPO, os.path.join(MONO, "pythontk"), os.path.join(MONO, "uitk")):
    if p not in sys.path:
        sys.path.insert(0, p)

import pythontk as ptk  # noqa: E402 -- after the sibling paths above

store = ptk.TempArtifacts("btk_export_deps", policy="scoped")
root = store.dir_path()
# Never the real presets store: the exporter reads its FBX preset tier.
os.environ["UITK_PRESETS_ROOT"] = os.path.join(root, "presets")

lines = []


def check(name, cond, detail=""):
    lines.append(
        f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail else ''}"
    )


try:
    import bpy
    from blendertk.mat_utils._mat_utils import MatUtils
    from blendertk.env_utils.fbx_utils import FbxUtils
    from blendertk.env_utils.scene_exporter._scene_exporter import SceneExporter
    from blendertk.env_utils.scene_exporter.task_manager import TaskManager
    from blendertk.light_utils.lightmap_baker.lightmap_baker import LightmapBaker
    from blendertk.rig_utils.shadow_rig import ShadowRig

    bpy.ops.wm.read_factory_settings(use_empty=True)
    # Saved first, so the rig writes its PNGs to <root>/sourceimages.
    bpy.ops.wm.save_as_mainfile(filepath=os.path.join(root, "embedded_deps.blend"))
    images = os.path.join(root, "sourceimages")
    os.makedirs(images, exist_ok=True)

    bpy.ops.mesh.primitive_cube_add(size=2)
    cube = bpy.context.active_object
    cube.name = "Crate"

    # An authored material reading a PNG: a loose-media FBX needed it copied
    # beside the deliverable.
    base_color = os.path.join(images, "Crate_Base_color.png")
    texture = bpy.data.images.new("Crate_Base_color", 4, 4)
    texture.pixels.foreach_set([0.5, 0.25, 0.125, 1.0] * 16)
    texture.filepath_raw = base_color
    texture.file_format = "PNG"
    texture.save()
    material = bpy.data.materials.new("Crate_mat")
    tree = MatUtils.get_node_tree(material, create=True)
    tex_node = tree.nodes.new("ShaderNodeTexImage")
    tex_node.image = texture
    tree.links.new(
        tex_node.outputs["Color"], tree.nodes["Principled BSDF"].inputs["Base Color"]
    )
    cube.data.materials.append(material)

    lightmap = os.path.join(images, "Crate_Lightmap.exr")
    image = bpy.data.images.new("Crate_Lightmap", 8, 8, float_buffer=True)
    image.pixels.foreach_set([0.5, 0.4, 0.3, 1.0] * 64)
    image.filepath_raw = lightmap
    image.file_format = "OPEN_EXR"
    image.save()
    check("the lightmap EXR is on disk", os.path.isfile(lightmap), lightmap)
    # The lightmap UVs on the second UV map, where the record reads every map
    # (a set the mesh lacks is refused).
    cube.data.uv_layers.new(name="Lightmap")
    LightmapBaker().commit_lightmap({cube.name: lightmap})

    rig = ShadowRig.create(
        [cube],
        light_pos=(5, 5, 10),
        texture_res=64,
        rig_type="horizon",
        horizon_size=32,
    )
    rig.bake(1, 3)
    sources = {
        os.path.basename(p): p for p in (lightmap, rig.texture_path, rig.horizon_path)
    }
    check(
        "the rig wrote its silhouette and horizon map",
        all(os.path.isfile(p) for p in sources.values()),
        f"{sources}",
    )

    # A sound strip on the timeline: Unity matches an AudioClip to an
    # ``audio`` event by name, and an event names its TRACK (the
    # strip), not the strip's file -- so the file goes in under the event's
    # name, its extension kept (mirror of mayatk's
    # test_the_shipped_audio_rides_inside_under_its_event_names).
    import json
    import wave

    from blendertk.audio_utils._audio_utils import AudioUtils

    wav = os.path.join(root, "sound", "footstep_take3.wav")
    os.makedirs(os.path.dirname(wav), exist_ok=True)
    with wave.open(wav, "wb") as clip:
        clip.setnchannels(1)
        clip.setsampwidth(2)
        clip.setframerate(22050)
        clip.writeframes(b"\x00\x10" * 2205)
    track = AudioUtils.add_clip(wav, frame_start=1, name="footstep")

    out = os.path.join(root, "deliverable")
    os.makedirs(out, exist_ok=True)
    ok = SceneExporter().perform_export(
        export_dir=out,
        objects=[cube, rig.group, rig.shadow_plane, rig.contact],
        output_name="embedded_deps",
        export_visible=True,
        tasks={"export_data_node": True},
    )
    fbx = os.path.join(out, "embedded_deps.fbx")
    check("the export succeeded", bool(ok) and os.path.isfile(fbx))

    named = ptk.FbxMedia.dependencies(fbx)
    embedded = {row["name"]: row["bytes"] for row in ptk.FbxMedia.embedded(fbx)}
    # The materials record names the material's map too, so the dependency
    # pass embeds it as it does the other records' files (pythontk, 2026-10-31).
    recorded = sorted([*sources, os.path.basename(base_color)])
    check(
        "the records name the lightmap, the silhouette, the horizon map and the material's map",
        sorted(named) == recorded,
        f"named={named}",
    )
    for name, path in sources.items():
        check(
            f"{name} is inside the FBX, whole",
            embedded.get(name) == os.path.getsize(path),
            f"embedded={embedded.get(name)} disk={os.path.getsize(path)}",
        )
    check(
        "the material's texture is inside the FBX, whole",
        embedded.get("Crate_Base_color.png") == os.path.getsize(base_color),
        f"embedded={sorted(embedded)}",
    )
    manifests = [
        json.loads(bytes(value).decode("utf-8"))
        for value in ptk.FbxFile.load(fbx, raw_payloads=False).user_properties(
            ptk.SceneRecords.AUDIO.key
        )
    ]
    check(
        "the FBX's audio record names the strip's sound by its delivered file",
        [c.get("sound") for m in manifests for c in m.get("cues", [])]
        == [f"{track}.wav"],
        f"{manifests}",
    )
    check(
        "the strip's file is inside the FBX, whole, under its sound's name",
        embedded.get(f"{track}.wav") == os.path.getsize(wav),
        f"embedded={sorted(embedded)}",
    )
    # The record's digest of the track is the SHA-256 of the bytes inside --
    # what Unity hashes an extracted or library clip to before it stands in
    # for the track (ptk.AudioUtils.media_digests; mayatk's too). Added:
    # 2026-10-31
    import hashlib

    inside = os.path.join(root, "inside")
    os.makedirs(inside, exist_ok=True)
    written = ptk.FbxMedia.extract(fbx, inside, names=[f"{track}.wav"])
    with open(written.get(f"{track}.wav", wav), "rb") as fh:
        inside_digest = hashlib.sha256(fh.read()).hexdigest()
    check(
        "the audio record's digest of the strip is the SHA-256 of the bytes inside",
        f"{track}.wav" in written
        and [m.get("media") for m in manifests] == [{f"{track}.wav": inside_digest}],
        f"{[m.get('media') for m in manifests]} vs {inside_digest}",
    )
    beside = sorted(os.listdir(out))
    check("nothing ships beside the FBX", beside == ["embedded_deps.fbx"], f"{beside}")
    # Bug: the FBX carried the producer's user name and folders -- the source
    # .blend, each map's path in the staging folder under the user's temp
    # folder -- to whoever opened it; the deliverable names none (pythontk
    # ``FbxMedia.strip_machine_paths``, mirror of mayatk's). Fixed: 2026-11-08
    with open(fbx, "rb") as fh:
        data = fh.read().lower()
    leaked = [
        spelling
        for folder in (os.path.expanduser("~"), root, images)
        for spelling in (folder.replace("\\", "/"), folder.replace("/", "\\"))
        if spelling.lower().encode("utf-8") in data
    ] + ([b"appdata"] if b"appdata" in data else [])
    check("the FBX names no folder of this machine", not leaked, f"{leaked}")
    from blendertk.env_utils.hierarchy_sync.scene_data_sidecar import (
        SceneDataSidecar,
    )

    check(
        "the exporter's record of the export is in the per-user store",
        os.path.isfile(SceneDataSidecar.manifest_path_for(fbx)),
        SceneDataSidecar.manifest_path_for(fbx),
    )

    # A preset owns content choices, never whether the deliverable carries its
    # media: the bundled preset and one that turns Embed Media off are both
    # pinned back to it, their content choices standing.
    preset_out = os.path.join(root, "with_preset")
    os.makedirs(preset_out, exist_ok=True)
    SceneExporter().perform_export(
        export_dir=preset_out,
        objects=[cube],
        output_name="with_preset",
        preset_file="default",
        tasks={"export_data_node": False},
    )
    preset_fbx = os.path.join(preset_out, "with_preset.fbx")
    inside = {row["name"] for row in ptk.FbxMedia.embedded(preset_fbx)}
    check(
        "the bundled preset's export carries the material's texture",
        "Crate_Base_color.png" in inside,
        f"embedded={sorted(inside)}",
    )
    exporter = SceneExporter()
    exporter._fbx_preset_options = {
        "embed_textures": False,
        "path_mode": "AUTO",
        "use_tspace": True,
    }
    resolved = exporter._resolved_fbx_options()
    check(
        "a preset cannot leave an FBX's media outside",
        resolved.get("embed_textures") is True
        and resolved.get("path_mode") == "COPY"
        and resolved.get("use_tspace") is True,
        f"{ {k: resolved.get(k) for k in ('embed_textures', 'path_mode', 'use_tspace')} }",
    )

    # Processed maps stage in scratch for every format: an FBX embeds them, a
    # USD package holds them (a ``textures/`` folder beside either was a
    # sidecar).
    tm = SceneExporter().task_manager
    for staged_name, staged_format in (("staged.fbx", "fbx"), ("staged.usdz", "usd")):
        tm.begin_run(
            ptk.ExportRun(export_path=os.path.join(out, staged_name), output_format=staged_format)
        )
        staging = tm._texture_staging_dir("convert")
        check(
            f"a {staged_format} run stages its processed maps in scratch",
            not os.path.normcase(os.path.abspath(staging)).startswith(
                os.path.normcase(os.path.abspath(out))
            )
            and not os.path.exists(os.path.join(out, "textures")),
            staging,
        )

    # The same scene as a USD delivery: one ``.usdz`` package, the layer
    # Blender writes under a root layer that states the scene's records on the
    # prim ``data_export``, every file the layer or a record names inside --
    # what the FBX of the scene carries (mirror of mayatk's
    # TestSelfContainedUsd). Added: 2026-12-05
    import zipfile

    usd_out = os.path.join(root, "deliverable_usd")
    os.makedirs(usd_out, exist_ok=True)
    usd_ok = SceneExporter().perform_export(
        export_dir=usd_out,
        objects=[cube, rig.group, rig.shadow_plane, rig.contact],
        output_name="embedded_deps",
        export_visible=True,
        tasks={"export_data_node": True, "output_format": "usd"},
    )
    usdz = os.path.join(usd_out, "embedded_deps.usdz")
    check("the USD export succeeded", bool(usd_ok) and os.path.isfile(usdz))
    beside = sorted(os.listdir(usd_out))
    check("nothing ships beside the USD package", beside == ["embedded_deps.usdz"], f"{beside}")
    packaged = ptk.UsdFile.list_package(usdz) if os.path.isfile(usdz) else []
    check(
        "the package is a text root layer over the layer Blender wrote, well formed",
        packaged[:2] == ["embedded_deps.usda", "embedded_deps.usdc"]
        and ptk.UsdzPackager.verify(usdz)["issues"] == [],
        f"{packaged[:4]}",
    )
    inside_names = {os.path.basename(arc): arc for arc in packaged}
    check(
        "every file the records name, and the sound the cue plays, is inside the package",
        set(recorded) <= set(inside_names) and inside_names.get(f"{track}.wav") == f"audio/{track}.wav",
        f"recorded={recorded} packaged={packaged}",
    )
    from_fbx = ptk.FbxMedia.records(fbx)
    from_usd = ptk.UsdDelivery.records(usdz) if os.path.isfile(usdz) else {}
    # The note describes its own file, each file names the materials' images its
    # own way and draws its own ids; every other record is the FBX's, value for value.
    own = {ptk.SceneRecords.HANDOFF.key, ptk.SceneRecords.MATERIALS.key}
    differing = [
        k for k in sorted(set(from_fbx) - own)
        if len({json.dumps(ptk.SceneRecords.by_key(k).without_ids(r.get(k)), sort_keys=True) for r in (from_usd, from_fbx)}) > 1
    ]
    check(
        "the package states the records the FBX of the scene carries",
        sorted(from_usd) == sorted(from_fbx) and not differing,
        f"fbx={sorted(from_fbx)} usd={sorted(from_usd)} differing={differing}",
    )
    with zipfile.ZipFile(usdz) as package:
        sound_inside = package.read(f"audio/{track}.wav") if f"audio/{track}.wav" in packaged else b""
    check(
        "the package's audio record states the digest of the sound inside",
        (from_usd.get(ptk.SceneRecords.AUDIO.key) or {}).get("media")
        == {f"{track}.wav": hashlib.sha256(sound_inside).hexdigest()},
        f"{(from_usd.get(ptk.SceneRecords.AUDIO.key) or {}).get('media')}",
    )
    from pxr import Sdf as _Sdf, Usd as _Usd, UsdShade as _UsdShade

    usd_stage = _Usd.Stage.Open(usdz)
    carriers = [
        str(p.GetPath()) for p in usd_stage.Traverse() if ptk.SceneStoreBase.is_carrier(p.GetName())
    ]
    check(
        "the records ride one prim, data_export, under the default prim",
        carriers == ["/embedded_deps/data_export"],
        f"{carriers}",
    )
    maps = [
        attr.Get()
        for prim in usd_stage.Traverse()
        if prim.IsA(_UsdShade.Shader)
        for attr in prim.GetAttributes()
        if isinstance(attr.Get(), _Sdf.AssetPath) and attr.Get().path
    ]
    check(
        "every map the stage names resolves inside the package",
        bool(maps) and all("embedded_deps.usdz[" in a.resolvedPath for a in maps),
        f"{[(a.path, a.resolvedPath) for a in maps]}",
    )
    del usd_stage

    # Export Scene Data Node off: the same scene but for the node and the
    # files only a record names, in every format (mirror of mayatk's
    # test_the_data_node_turned_off_leaves_the_formats_own_scene). 2026-12-07
    plain_out = os.path.join(root, "plain")
    os.makedirs(plain_out, exist_ok=True)
    for plain_format in ("fbx_glb", "usd"):
        SceneExporter().perform_export(
            export_dir=plain_out,
            objects=[cube, rig.group, rig.shadow_plane, rig.contact],
            output_name="embedded_deps",
            export_visible=True,
            tasks={"export_data_node": False, "output_format": plain_format},
        )
    plain_fbx, plain_glb, plain_usd = (
        os.path.join(plain_out, f"embedded_deps.{ext}") for ext in ("fbx", "glb", "usdz")
    )

    def models(path):
        return {r["props"][1].split(b"\x00")[0] for r in ptk.FbxFile.load(path).iter_objects() if r["name"] == "Model"}

    check(
        "data node off: the FBX holds every node but it",
        models(fbx) - models(plain_fbx) == {b"data_export"} and not ptk.FbxMedia.records(plain_fbx),
        f"{models(fbx) ^ models(plain_fbx)} {sorted(ptk.FbxMedia.records(plain_fbx))}",
    )
    plain_inside = {row["name"] for row in ptk.FbxMedia.embedded(plain_fbx)}
    plain_entries = {os.path.basename(arc) for arc in ptk.UsdFile.list_package(plain_usd)}
    check(
        "data node off: the material's map stays, the lightmap and the horizon map go",
        all(
            "Crate_Base_color.png" in held
            and not {"Crate_Lightmap.exr", os.path.basename(rig.horizon_path)} & held
            for held in (plain_inside, plain_entries)
        ),
        f"fbx={sorted(plain_inside)} usd={sorted(plain_entries)}",
    )
    with open(plain_fbx, "rb") as fh:
        plain_riff = fh.read().count(b"RIFF")
    check(
        "data node off: the sound stays in the FBX's and the USD's own slot",
        plain_riff == 1 and f"{track}.wav" in plain_entries,
        f"riff={plain_riff} usd={sorted(plain_entries)}",
    )
    usd_stage = _Usd.Stage.Open(plain_usd)
    plain_prims = [p.GetName() for p in usd_stage.Traverse()]
    check(
        "data node off: the USD holds no such prim",
        "Crate" in plain_prims and not [n for n in plain_prims if ptk.SceneStoreBase.is_carrier(n)],
        f"{plain_prims}",
    )
    del usd_stage
    if os.path.isfile(plain_glb):
        with ptk.MeshConvert.open_glb(plain_glb) as edit:
            plain_nodes = {n["name"] for n in edit.gltf["nodes"]}
            plain_views = [v["name"] for v in edit.gltf["bufferViews"] if "name" in v]
        check(
            "data node off: the GLB holds neither it nor a file it names",
            "Crate" in plain_nodes and "data_export" not in plain_nodes and not plain_views,
            f"{sorted(plain_nodes)} {plain_views}",
        )
    plain_notes = [ptk.FbxMedia.note(plain_fbx), ptk.UsdDelivery.note(plain_usd)]
    check(
        "data node off: each file's note names no record and says they were left out",
        all(
            note["records"] == {} and [line for line in note["left_out"] if line.startswith("records (")]
            for note in plain_notes
        ),
        f"{[note and (note['records'], note['left_out']) for note in plain_notes]}",
    )

    # A map is the exported object's own, whatever else the scene baked: the
    # folders a USD's files were looked for in were the whole scene's,
    # most-read first (mirror of mayatk's). 2026-12-07
    others = []
    for name in ("Stool", "Shelf"):
        bpy.ops.mesh.primitive_cube_add(size=2)
        others.append(bpy.context.active_object)
        others[-1].name = name
        others[-1].data.uv_layers.new(name="Lightmap")
    room_map = os.path.join(root, "room", "Room_Lightmap.exr")
    os.makedirs(os.path.dirname(room_map), exist_ok=True)
    image.pixels.foreach_set([0.9, 0.9, 0.9, 1.0] * 64)
    # Each folder holds an old copy of the other's map.
    for path in (room_map, os.path.join(root, "room", "Crate_Lightmap.exr"), os.path.join(images, "Room_Lightmap.exr")):
        image.filepath_raw = path
        image.save()
    LightmapBaker().commit_lightmap({each.name: room_map for each in others})
    own_out = os.path.join(root, "own")
    os.makedirs(own_out, exist_ok=True)
    SceneExporter().perform_export(
        export_dir=own_out,
        objects=[cube],
        output_name="own",
        export_visible=True,
        tasks={"export_data_node": True, "output_format": "usd"},
    )
    extracted = ptk.UsdDelivery.extract(os.path.join(own_out, "own.usdz"), own_out, ["Crate_Lightmap.exr"])
    with open(extracted["Crate_Lightmap.exr"], "rb") as inside, open(lightmap, "rb") as source:
        check("a USD ships the exported object's own map", inside.read() == source.read())

    # A delivered file knows a map by its file name, so two folders' maps of one
    # name were one map in it: each has its own for the write, and the scene
    # keeps its paths (mirror of mayatk's
    # test_two_maps_of_one_name_ship_under_two). 2026-12-07
    woods, wood_paths = [], {}
    for look, color in (("Oak", (0.8, 0.2, 0.1, 1.0)), ("Pine", (0.1, 0.3, 0.6, 1.0))):
        wood = bpy.data.images.new(f"{look}_wood", 4, 4)
        wood.pixels.foreach_set(color * 16)
        wood.filepath_raw = os.path.join(root, look.lower(), "Wood_Base_color.png")
        wood.file_format = "PNG"
        os.makedirs(os.path.dirname(wood.filepath_raw), exist_ok=True)
        wood.save()
        wood_paths[wood.name] = wood.filepath
        wood_mat = bpy.data.materials.new(f"{look}_mat")
        tree = MatUtils.get_node_tree(wood_mat, create=True)
        tex_node = tree.nodes.new("ShaderNodeTexImage")
        tex_node.image = wood
        tree.links.new(tex_node.outputs["Color"], tree.nodes["Principled BSDF"].inputs["Base Color"])
        bpy.ops.mesh.primitive_cube_add(size=2)
        woods.append(bpy.context.active_object)
        woods[-1].name = look
        woods[-1].data.materials.append(wood_mat)
    for wood_format in ("fbx", "usd"):
        wood_out = os.path.join(root, f"woods_{wood_format}")
        os.makedirs(wood_out, exist_ok=True)
        SceneExporter().perform_export(
            export_dir=wood_out,
            objects=woods,
            output_name="woods",
            export_visible=True,
            tasks={"export_data_node": True, "output_format": wood_format},
        )
        reader = ptk.UsdDelivery if wood_format == "usd" else ptk.FbxMedia
        wood_file = os.path.join(wood_out, "woods.usdz" if wood_format == "usd" else "woods.fbx")
        wood_record = reader.records(wood_file)["materials"]
        worn = {}
        for each in wood_record["materials"]:
            index = each["pbrMetallicRoughness"]["baseColorTexture"]["index"]
            uri = wood_record["images"][wood_record["textures"][index]["source"]]["uri"]
            with open(reader.extract(wood_file, wood_out, [uri])[uri], "rb") as inside:
                worn[each["name"]] = (uri, inside.read())
        wanted = {}
        for look, uri in (("Oak", "Wood_Base_color.png"), ("Pine", "pine_Wood_Base_color.png")):
            with open(os.path.join(root, look.lower(), "Wood_Base_color.png"), "rb") as source:
                wanted[f"{look}_mat"] = (uri, source.read())
        check(
            f"{wood_format}: two maps of one name ship under two, each material wearing its own",
            worn == wanted,
            f"{ {name: (uri, len(data)) for name, (uri, data) in worn.items()} }",
        )
    check(
        "the scene's images keep their paths",
        {name: bpy.data.images[name].filepath for name in wood_paths} == wood_paths,
    )

    # Exporting again embeds nothing twice.
    again = ptk.FbxMedia.embed_dependencies(fbx, search_dirs=[images])
    check(
        "a second pass finds every file already inside",
        again["embedded"] == [] and sorted(again["present"]) == recorded,
        f"{again}",
    )

    # The embedded map still resolves with nothing beside the file: imported
    # from a copy elsewhere, its source gone, the material's image has pixels.
    elsewhere = os.path.join(root, "client")
    os.makedirs(elsewhere, exist_ok=True)
    copy = os.path.join(elsewhere, "embedded_deps.fbx")
    with open(fbx, "rb") as src, open(copy, "wb") as dst:
        dst.write(src.read())
    os.remove(base_color)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.fbx(filepath=copy)
    read = [
        node.image
        for mat in bpy.data.materials
        if mat.node_tree
        for node in mat.node_tree.nodes
        if node.type == "TEX_IMAGE" and node.image
    ]
    check(
        "the re-imported material's map resolves from inside the FBX",
        any(
            ptk.FileDependencies.file_name(image.filepath) == "Crate_Base_color.png"
            and image.has_data
            and image.size[0] == 4
            for image in read
        ),
        f"{[(i.name, i.filepath, i.has_data, tuple(i.size)) for i in read]}",
    )

    # Bug: a delivered file's records know a material by its name, and a library's may have
    # the name of the file's own or of another library's: one entry was stated for both, both
    # maps shipped by one file name, and a GLB drew one's on both. Fixed: 2026-12-26
    kits = os.path.join(root, "kits")
    RED, GREEN, BLUE = (1, 0, 0), (0, 1, 0), (0, 0, 1)

    def panel(name, color, mapped):
        """An object *name* on a material ``Panel``, *color* its map or its own value."""
        material = bpy.data.materials.new("Panel")
        tree = MatUtils.get_node_tree(material, create=True)
        surface = next(n for n in tree.nodes if n.type == "BSDF_PRINCIPLED")
        if mapped:
            folder = os.path.join(kits, f"{name}_maps")
            os.makedirs(folder, exist_ok=True)
            image = bpy.data.images.new("Panel.png", 4, 4)
            image.pixels = [*color, 1.0] * 16
            image.filepath_raw, image.file_format = os.path.join(folder, "Panel.png"), "PNG"
            image.save()
            texture = tree.nodes.new("ShaderNodeTexImage")
            texture.image = image
            tree.links.new(texture.outputs["Color"], surface.inputs["Base Color"])
        else:
            surface.inputs["Base Color"].default_value = (*color, 1.0)
        bpy.ops.mesh.primitive_plane_add()
        made = bpy.context.object
        made.name = made.data.name = name
        made.data.materials.append(material)

    def drawn(path):
        """What each object of the GLB at *path* draws: ``{object: (material, color)}``."""
        found = {}
        with ptk.MeshConvert.open_glb(path) as edit:
            document = edit.gltf
            for node in (n for n in document["nodes"] if n.get("mesh") is not None):
                worn = document["meshes"][node["mesh"]]["primitives"][0]["material"]
                shades = document["materials"][worn]["pbrMetallicRoughness"]
                color = shades.get("baseColorFactor", [1, 1, 1, 1])[:3]
                if "baseColorTexture" in shades:
                    shown = document["textures"][shades["baseColorTexture"]["index"]]["source"]
                    copied = os.path.join(kits, "shown.png")
                    with open(copied, "wb") as file:
                        file.write(edit.image_bytes(document["images"][shown]))
                    image = bpy.data.images.load(copied, check_existing=False)
                    color = image.pixels[:3]
                    bpy.data.images.remove(image)
                found[node["name"]] = document["materials"][worn]["name"], tuple(round(c) for c in color)
        return found

    def worn(path):
        """The material each object of the FBX at *path* wears, by its name in the file."""
        file = ptk.FbxFile.load(path)
        called = {o["props"][0]: (o["name"], file.object_name(o)) for o in file.iter_objects() if o["props"]}
        links = [(called.get(child, ("", "")), called.get(parent, ("", ""))) for _, child, parent, _ in file.connections()]
        return {model: material for (kind, material), (of, model) in links if (kind, of) == ("Material", "Model")}

    def holds():
        """What the open file holds of its materials and images."""
        return (
            {o.name: [slot.material for slot in o.material_slots] for o in bpy.data.objects},
            [(m.name_full, m.users) for m in bpy.data.materials],
            [(i.name_full, i.filepath) for i in bpy.data.images],
        )

    for mapped in (True, False):
        # In one library each; the last two alike.
        for name, color in (("First", RED), ("Second", GREEN), ("Third", GREEN)):
            bpy.ops.wm.read_factory_settings(use_empty=True)
            panel(name, color, mapped)
            bpy.ops.wm.save_as_mainfile(filepath=os.path.join(kits, f"{name}_{mapped}.blend"))
        for own in (True, False):
            bpy.ops.wm.read_factory_settings(use_empty=True)
            wanted = {"First": RED, "Second": GREEN, "Third": GREEN}
            if own:
                panel("Own", BLUE, mapped)
                wanted["Own"] = BLUE
            for name in ("First", "Second", "Third"):
                with bpy.data.libraries.load(os.path.join(kits, f"{name}_{mapped}.blend"), link=True) as (_, to):
                    to.objects = [name]
                bpy.context.scene.collection.objects.link(to.objects[0])
            bpy.context.view_layer.update()
            before = holds()
            out = os.path.join(kits, f"out_{mapped}_{own}")
            os.makedirs(out)
            shipped = SceneExporter(log_level="ERROR").perform_export(
                out,
                objects=list(bpy.context.scene.objects),
                output_name="kit",
                tasks={"export_data_node": True, "output_format": "fbx_glb"},
            )
            which = f"({'mapped' if mapped else 'plain'}, {'beside the own' if own else 'libraries alone'})"
            shows = drawn(os.path.join(out, "kit.glb")) if shipped else {}
            check(
                f"materials of one name ship as each is {which}",
                {name: color for name, (_, color) in shows.items()} == wanted,
                shows,
            )
            names = {name: material for name, (material, _) in shows.items()}
            check(
                f"...the first by its own name, two alike by one {which}",
                names.get("Own" if own else "First") == "Panel"
                and names.get("Second") == names.get("Third")
                and len(set(names.values())) == len(set(wanted.values())),
                names,
            )
            stated = ptk.FbxMedia.record(os.path.join(out, "kit.fbx"), "materials") or {}
            media = [entry["name"] for entry in ptk.FbxMedia.embedded(os.path.join(out, "kit.fbx"))]
            check(
                f"...and so does the FBX name and state them {which}",
                worn(os.path.join(out, "kit.fbx")) == names
                and sorted(entry["name"] for entry in stated.get("materials", ())) == sorted(set(names.values()))
                and len(set(media)) == (len(set(wanted.values())) if mapped else 0),
                f"{worn(os.path.join(out, 'kit.fbx'))} "
                f"{[entry['name'] for entry in stated.get('materials', ())]} {media}",
            )
            check(f"...the scene is as it was {which}", holds() == before, (before, holds()))

            # And after a run that wrote nothing: canceled or failed at the write, or stopped
            # between two objects.
            named, wear = [], TaskManager._wear

            def apart():
                """Notes whether a linked object wears a copy now."""
                linked = [bpy.data.objects[name] for name in ("First", "Second", "Third")]
                named.append(any(o.material_slots[0].material.library is None for o in linked))

            def cancel(_current, _total, message):
                if (message or "").startswith("Writing"):
                    apart()
                    return False

            def fail(*_args, **_options):
                apart()
                raise OSError("disk full")

            def fail_after_one(*args):
                wear(*args)
                if not named:
                    fail()

            for how, broken in (
                ("canceled", {}),
                ("failed", {"target": FbxUtils, "attribute": "export_selection_fbx", "new": fail}),
                ("stopped halfway", {"target": TaskManager, "attribute": "_wear", "new": staticmethod(fail_after_one)}),
            ):
                named.clear()
                with mock.patch.object(**broken) if broken else contextlib.nullcontext():
                    try:
                        shipped = SceneExporter(log_level="CRITICAL").perform_export(
                            out,
                            objects=list(bpy.context.scene.objects),
                            output_name=how,
                            tasks={"export_data_node": True, "output_format": "fbx_glb"},
                            progress_callback=None if broken else cancel,
                        )
                    except (OSError, RuntimeError):
                        shipped = False
                check(
                    f"...and after a write that is {how} {which}",
                    not shipped and named == [True] and holds() == before,
                    (shipped, named, before, holds()),
                )

    # Bug: with Convert To Relative Paths, on in the panel, a linked kit's picture was looked
    # for beside the open file: it shipped without, and its path grew at each export. Fixed: 2026-12-26
    bpy.ops.wm.read_factory_settings(use_empty=True)
    with bpy.data.libraries.load(os.path.join(kits, "First_True.blend"), link=True) as (_, to):
        to.objects = ["First"]
    bpy.context.scene.collection.objects.link(to.objects[0])
    bpy.ops.wm.save_as_mainfile(filepath=os.path.join(root, "opener.blend"))
    before = holds()
    for turn in ("once", "twice"):
        SceneExporter(log_level="ERROR").perform_export(
            root,
            objects=list(bpy.context.scene.objects),
            output_name=f"relative_{turn}",
            tasks={"convert_to_relative_paths": True, "output_format": "fbx_glb"},
        )
        shows = drawn(os.path.join(root, f"relative_{turn}.glb"))
        check(
            f"a linked kit ships its picture with paths made relative ({turn})",
            shows == {"First": ("Panel", RED)} and holds() == before,
            (shows, before, holds()),
        )

    # Bug: of two libraries called alike the second's number stood first (2_kit_Panel), a name
    # a USD cannot spell, so its material matched none. Fixed: 2026-12-26
    for folder, name, color in (("a", "First", RED), ("b", "Second", GREEN)):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        panel(name, color, True)
        os.makedirs(os.path.join(kits, folder))
        bpy.ops.wm.save_as_mainfile(filepath=os.path.join(kits, folder, "kit.blend"))
    bpy.ops.wm.read_factory_settings(use_empty=True)
    panel("Own", BLUE, True)
    for folder, name in (("a", "First"), ("b", "Second")):
        with bpy.data.libraries.load(os.path.join(kits, folder, "kit.blend"), link=True) as (_, to):
            to.objects = [name]
        bpy.context.scene.collection.objects.link(to.objects[0])
    SceneExporter(log_level="ERROR").perform_export(
        root, objects=list(bpy.context.scene.objects), output_name="alike", tasks={"output_format": "fbx_glb"}
    )
    shows = drawn(os.path.join(root, "alike.glb"))
    check(
        "the materials of two libraries called alike are numbered behind the library",
        shows == {"Own": ("Panel", BLUE), "First": ("kit_Panel", RED), "Second": ("kit_2_Panel", GREEN)},
        shows,
    )

    # Bug: the materials an instance of a linked collection shows were not told apart from the
    # file's own, which shipped the kit's picture, nor stated at all. Fixed: 2026-12-26
    bpy.ops.wm.read_factory_settings(use_empty=True)
    panel("First", RED, True)
    inner, outer = bpy.data.collections.new("Inner"), bpy.data.collections.new("Outer")
    inner.objects.link(bpy.data.objects["First"])
    holder = bpy.data.objects.new("Holder", None)
    holder.instance_type, holder.instance_collection = "COLLECTION", inner
    outer.objects.link(holder)
    outer.use_fake_user = True
    bpy.ops.wm.save_as_mainfile(filepath=os.path.join(kits, "instanced.blend"))
    for within in ("Inner", "Outer"):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        panel("Own", BLUE, True)
        with bpy.data.libraries.load(os.path.join(kits, "instanced.blend"), link=True) as (_, to):
            to.collections = [within]
        shown = bpy.data.objects.new("Shown", None)
        shown.instance_type, shown.instance_collection = "COLLECTION", to.collections[0]
        bpy.context.scene.collection.objects.link(shown)
        bpy.context.view_layer.update()
        before = holds()
        SceneExporter(log_level="ERROR").perform_export(
            root,
            objects=list(bpy.context.scene.objects),
            output_name=f"shown_{within}",
            tasks={"export_data_node": True, "output_format": "fbx_glb"},
        )
        shows = drawn(os.path.join(root, f"shown_{within}.glb"))
        stated = ptk.FbxMedia.record(os.path.join(root, f"shown_{within}.fbx"), "materials") or {}
        check(
            f"what an instance of a linked collection shows ships as it is ({within})",
            shows.pop("Own", None) == ("Panel", BLUE)
            and list(shows.values()) == [("instanced_Panel", RED)]
            and sorted(entry["name"] for entry in stated.get("materials", ())) == ["Panel", "instanced_Panel"]
            and holds() == before,
            (shows, stated.get("materials"), before, holds()),
        )

    bpy.ops.wm.read_factory_settings(use_empty=True)

except Exception as e:
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())
finally:
    store.cleanup()

ok = all(line.startswith("OK") for line in lines)
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
