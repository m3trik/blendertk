# !/usr/bin/python
# coding=utf-8
"""Ship a committed lightmap bake in a web (GLB) deliverable.

**Export-time only.** The bake itself is
:class:`~blendertk.light_utils.lightmap_baker.lightmap_baker.LightmapBaker`'s job, and it is
platform-agnostic: it commits to the *scene* (markers + the ``lightmaps`` record
on the ``data_export`` carrier), which the Unity/FBX path and Maya round trip read without
this module. This module is the **web consumer** of that committed state -- what runs when a
GLB is exported from Blender natively. One layout, two containers: a native GLB carries
what an FBX-built one does --

* **The record** -- what a write states of the scene (``FbxUtils._native_glb_write``: its
  ``lightmaps`` record in meters at the unit the finished file holds a Blender unit in),
  which ``ptk.MeshConvert.finish_glb`` puts on the file's ``data_export`` node, where
  every GLB holds its records, and takes every marker and other copy off the nodes.
* **Its files** -- :meth:`~LightmapWebExport.embed_media`: each map the record lights an
  object of the file with rides it as the bufferView named by its file
  (``ptk.SceneRecords.GLB_MEDIA``: 8-bit sRGB PNG whose decoded texels times
  ``extras.scale`` are the map), the reflection probe (``LightmapBaker.bake_probe``) as
  OpenEXR -- through ``ptk.MeshConvert.apply_glb_lightmaps``, the FBX route's own pass,
  with Blender's image I/O as its codec (:meth:`encode_hdr_for_web`,
  :meth:`encode_hdr_exr`): Blender's Python ships no cv2.

No material is wired, cloned or rebound: the second UV map reaches the file on its own
(Blender's glTF exporter writes every UV layer as a ``TEXCOORD_n``; measured on 5.1.2: a
second layer no texture reads ships as ``TEXCOORD_1``), and a reader binds each map from the
record to the object it names (pythontk's WebXR viewer, on a material copy of its own made at
load). The Maya-side GLB converts through ``ptk.MeshConvert.fbx_to_glb``, which runs the same
pass. One committed bake, N consumers, none aware of each other.

**A lightmap's dynamic range does not fit in a PNG.** A real interior bake measured
0 -> 129.8 with a mean of 0.33 (emissive fixtures against a dim room), so clamping at 1.0
blows out the fixtures and crushes everything else. :meth:`encode_hdr_for_web` instead
divides by the map's peak, held between its 99.5th percentile and four times that
(``ptk.ImgUtils.encode_hdr_pixels_for_web``), and the divisor rides the map's view as its
``extras.scale``, which the viewer multiplies back through three.js's ``lightMapIntensity``.
Only what passes the cap clips, scaled whole so its hue survives.

The engine surface is Qt-free and defers ``import bpy`` (headless-importable).
"""

from __future__ import annotations

import json
import os
from contextlib import contextmanager
from typing import Any, Dict, Iterator, List, Optional, Tuple

import pythontk as ptk

from blendertk.light_utils.lightmap_baker.lightmap_baker import LightmapBaker
from blendertk.light_utils.lightmap_baker.lightmap_records import LightmapRecords


class LightmapWebExport(ptk.LoggingMixin):
    """Ship a scene's committed lightmaps in a natively-exported GLB.

    Composes :class:`LightmapBaker` rather than extending it: the bake is a DCC concern the
    Unity/FBX path shares, while everything here is specific to shipping a browser
    deliverable. Usage (a scene whose lightmaps are already committed)::

        web = LightmapWebExport()
        with web.wired_for_export() as record:
            web.export_glb("C:/out/office.glb", manifest=record)
    """

    #: The floor of the encode divisor, as a percentile of a map's lit values: pythontk's
    #: ``ImgUtils.HDR_WEB_PERCENTILE``, whose encode this is (see :meth:`encode_for_web`).
    DEFAULT_PERCENTILE: float = ptk.ImgUtils.HDR_WEB_PERCENTILE

    def __init__(
        self,
        baker: Optional[LightmapBaker] = None,
        resolution: int = 1024,
        samples: int = 128,
        denoise: bool = True,
        device: Optional[str] = "AUTO",
    ):
        super().__init__()
        # GPU wherever it pays, by default: a web deliverable is baked at production
        # sample counts, and the difference between a minutes-long and an hours-long
        # bake is the whole iteration loop -- while a tiny atlas tile finishes on the
        # CPU before a GPU session is even up (``TextureBaker.GPU_MIN_WORK``). Falls
        # back to the CPU with a warning when no compute device is available.
        self.baker = baker or LightmapBaker(
            resolution=resolution, samples=samples, denoise=denoise, device=device
        )

    # ------------------------------------------------------------------ encode

    @classmethod
    def encode_for_web(
        cls,
        mapping: Dict[str, str],
        output_dir: Optional[str] = None,
        percentile: Optional[float] = None,
        suffix: str = "",
    ) -> Dict[str, Tuple[str, float]]:
        """Encode linear HDR lightmap EXRs as sRGB PNGs the browser can load.

        Each unique source file is encoded once (an atlas shared by six objects costs one
        PNG, not six). The pixels go through ``ptk.ImgUtils.encode_hdr_pixels_for_web``
        (the divisor is the map's peak, held between its :attr:`DEFAULT_PERCENTILE` and
        ``ptk.ImgUtils.HDR_WEB_HEADROOM`` times that; the hue-keeping clip; the dither),
        so a Blender map encodes as a cv2 one does; the divisor is returned so the viewer
        can multiply it back and recover the original intensity.

        Blender's save-time color management is the trap here, and it is not symmetric:
        the destination image's colorspace must be set to ``Non-Color`` **before** its
        pixels are written. Setting it afterwards discards the buffer (the map saves pure
        black); leaving it unset makes Blender apply its own linear->sRGB on top of this
        one, double-encoding the map. Both were measured, not assumed.

        Parameters:
            mapping: ``{object_name: exr_path}`` from :meth:`LightmapBaker.bake_separated`
                (or the atlas paths from :meth:`LightmapBaker.pack_atlas`).
            output_dir: Destination. Defaults to a fresh ``TempArtifacts``
                folder (``lightmap_web``): the PNGs are export intermediates,
                never files beside the authored EXRs.
            percentile: Divide by this percentile of the lit values instead (the
                encode before 2026-10-17). Default: the peak, as above.
            suffix: Appended to the PNG stem.

        Returns:
            ``{object_name: (png_path, scalar)}`` -- multiply the sampled color by
            ``scalar`` to recover linear intensity.
        """
        if not output_dir:
            output_dir = ptk.TempArtifacts("lightmap_web").dir_path()
        encoded: Dict[str, Tuple[str, float]] = {}
        done: Dict[str, Tuple[str, float]] = {}  # abspath -> result, encode once

        for name, src in mapping.items():
            key = os.path.abspath(src)
            if key in done:
                encoded[name] = done[key]
                continue
            if not os.path.isfile(src):
                continue

            stem = os.path.splitext(os.path.basename(src))[0] + suffix
            os.makedirs(output_dir, exist_ok=True)
            dst = os.path.join(output_dir, f"{stem}.png")
            scalar = cls._encode_png(key, dst, percentile)

            done[key] = (dst, scalar)
            encoded[name] = done[key]

        return encoded

    @classmethod
    def _encode_png(cls, src: str, dst: str, percentile: Optional[float]) -> float:
        """Encode the linear HDR image *src* as the sRGB PNG *dst*; its scalar.

        One map of :meth:`encode_for_web` (see there): Blender reads the
        pixels, ``ptk.ImgUtils.encode_hdr_pixels_for_web`` encodes them, and
        Blender saves the codes ``Non-Color`` -- set BEFORE the pixels.

        Raises:
            ValueError: Blender could not read *src*.
        """
        import bpy
        import numpy as np

        try:
            image = bpy.data.images.load(src, check_existing=False)
        except RuntimeError as e:
            raise ValueError(f"Unreadable image: {src} ({e})") from e
        try:
            width, height = image.size
            buf = np.empty(len(image.pixels), dtype=np.float32)
            image.pixels.foreach_get(buf)
            px = buf.reshape(-1, image.channels)
            # Quantized HERE (stochastic rounding, inside the pythontk encode):
            # Blender's own 8-bit save rounds to nearest, which terraced smooth
            # walls into contour bands; exact codes survive that save unchanged.
            codes, scalar = ptk.ImgUtils.encode_hdr_pixels_for_web(
                px[:, :3], percentile
            )
            out_rgb = codes / 255.0
        finally:
            bpy.data.images.remove(image)

        out = bpy.data.images.new(
            os.path.basename(dst), width=width, height=height, alpha=False
        )
        try:
            # BEFORE the pixel write -- see encode_for_web's docstring.
            out.colorspace_settings.name = "Non-Color"
            flat = np.ones((out_rgb.shape[0], 4), dtype=np.float32)
            flat[:, :3] = out_rgb
            out.pixels.foreach_set(flat.reshape(-1))
            out.filepath_raw = dst
            out.file_format = "PNG"
            out.save()
        finally:
            bpy.data.images.remove(out)
        return scalar

    @classmethod
    def encode_hdr_for_web(
        cls, path: str, percentile: Optional[float] = None
    ) -> Tuple[bytes, float]:
        """A linear HDR image as sRGB PNG bytes for the web, and its scalar.

        The twin of ``ptk.ImgUtils.encode_hdr_for_web`` -- the same encode
        (``ptk.ImgUtils.encode_hdr_pixels_for_web``; both suites pin it) --
        through Blender's own image I/O, so with :meth:`encode_hdr_exr`
        this class is the HDR codec a GLB built in Blender hands the pipeline
        (``ptk.MeshConvert.apply_glb_lightmaps(hdr_codec=)``, ``ptk.GlbPipeline.build``):
        Blender's Python has no cv2, pythontk's only float-image codec, and without it a
        Scene Exporter GLB or a WebXR push of a baked scene shipped unlit (measured
        2026-10-17).

        Parameters:
            path: An EXR/HDR file.
            percentile: See :meth:`encode_for_web` (default: the peak).

        Returns:
            ``(png_bytes, scalar)`` -- multiply the decoded color by ``scalar``
            to recover linear intensity.

        Raises:
            ValueError: Blender could not read the file.
        """
        with ptk.TempArtifacts("lightmap_web_png", policy="scoped") as tmp:
            dst = os.path.join(tmp.dir_path(), "lightmap.png")
            scalar = cls._encode_png(path, dst, percentile)
            with open(dst, "rb") as fh:
                return fh.read(), scalar

    @staticmethod
    def encode_hdr_radiance(path: str) -> bytes:
        """An HDR image file (EXR/HDR) as Radiance ``.hdr`` bytes, by Blender's own writer.

        The twin of ``ptk.ImgUtils.encode_hdr_radiance``, which reads through
        cv2 -- absent from Blender's Python. A delivery's probe rides as
        OpenEXR (:meth:`encode_hdr_exr`); this is the Radiance form of the same
        image, for a reader that wants one. The pixels stay as stored (a float
        image is written linear, no view transform); the rows run top-down
        (``-Y h +X w``), as every Radiance reader -- three.js' ``RGBELoader``
        included -- expects.

        Raises:
            ValueError: Blender could not read the file or write the HDR.
        """
        import bpy

        try:
            image = bpy.data.images.load(path, check_existing=False)
        except RuntimeError as e:
            raise ValueError(f"Unreadable image: {path} ({e})") from e
        try:
            # A loaded image reads its file lazily: repointed first, it saves
            # "no image data". Its pixels are read here, from *path*.
            if not len(image.pixels) or not image.has_data:
                raise ValueError(f"Unreadable image: {path}")
            with ptk.TempArtifacts("probe_radiance", policy="scoped") as tmp:
                out = os.path.join(tmp.dir_path(), "probe.hdr")
                image.filepath_raw = out
                image.file_format = "HDR"
                try:
                    image.save()
                except RuntimeError as e:
                    raise ValueError(f"Radiance HDR encode failed for {path}") from e
                with open(out, "rb") as fh:
                    return fh.read()
        finally:
            bpy.data.images.remove(image)

    @staticmethod
    def encode_hdr_exr(path: str) -> bytes:
        """An HDR image file (EXR/HDR) as OpenEXR bytes, by Blender's own writer.

        The twin of ``ptk.ImgUtils.encode_hdr_exr``, which reads through cv2
        -- absent from Blender's Python; with :meth:`encode_hdr_for_web` this
        class is the HDR codec a GLB built in Blender hands the pipeline. One
        flavor whatever wrote the source, as the twin's: RGB, half float,
        scanlines, ZIP (the delivered lightmaps' writer,
        ``LightmapBaker._write_lightmap_exr``). The values stay as stored;
        alpha is dropped; non-finite and negative values, which are no
        radiance, become zero, and one past the largest half float is held
        there.

        Raises:
            ValueError: Blender could not read the file or write the OpenEXR.
        """
        import bpy
        import numpy as np

        try:
            image = bpy.data.images.load(path, check_existing=False)
        except RuntimeError as e:
            raise ValueError(f"Unreadable image: {path} ({e})") from e
        try:
            # A loaded image reads its file lazily: asked for its pixels, one
            # Blender cannot read has none.
            if not len(image.pixels) or not image.has_data:
                raise ValueError(f"Unreadable image: {path}")
            width, height = image.size
            buf = np.empty(len(image.pixels), dtype=np.float32)
            image.pixels.foreach_get(buf)
            pixels = buf.reshape(height, width, image.channels)
        finally:
            bpy.data.images.remove(image)
        if pixels.shape[2] < 3:  # a gray image: its value in every channel
            pixels = pixels[..., :1].repeat(3, axis=2)
        # The writer holds +inf at the half-float ceiling, as a lightmap wants
        # a firefly; in a probe it is no radiance, as the twin encodes it.
        rgb = np.nan_to_num(pixels[..., :3], nan=0.0, posinf=0.0, neginf=0.0)
        with ptk.TempArtifacts("probe_exr", policy="scoped") as tmp:
            out = os.path.join(tmp.dir_path(), "probe.exr")
            try:
                LightmapBaker._write_lightmap_exr(out, rgb, color_mode="RGB")
            except RuntimeError as e:
                raise ValueError(f"OpenEXR encode failed for {path}") from e
            if not os.path.isfile(out):
                raise ValueError(f"OpenEXR encode failed for {path}")
            with open(out, "rb") as fh:
                return fh.read()

    # ------------------------------------------------------------------ the record

    @staticmethod
    def native_record(objects=None) -> Optional[Dict[str, Any]]:
        """The scene's ``lightmaps`` record as a native GLB carries it, or ``None``.

        The FBX route's record, entry for entry: what the markers say, and what the scene
        has stored that stands beside it (``ptk.StoredEntries``: a delivery opened again
        holds no markers), its
        lengths in meters at the unit the finished GLB holds a Blender unit
        in (:meth:`_file_unit`: the scene's, as the FBX route's).
        ``None`` for a scene with no committed bake, and -- warned with its fix
        -- for one whose record is refused (a lightmap layer off the second UV
        map, ``ptk.LightmapRecord.UvSetRefused``).

        Parameters:
            objects: Scope it to these objects (``None``: the file), as a
                scoped export narrows the record.
        """
        from blendertk.env_utils.fbx_utils import FbxUtils

        spec = ptk.SceneRecords.LIGHTMAPS
        with FbxUtils._raw_write(objects, writer=None, only=[spec]) as records:
            return spec.stored_in(records or {})

    #: Each GLB :meth:`_finish_file` finished in this session, by its absolute
    #: path, with the stamp (size, modified time) it left the file with: a file
    #: found as it was left is in meters already, so a second finish (a caller's
    #: :meth:`wired_for_export` around :meth:`export_glb` of one path) never
    #: scales its roots twice. Every other step restates the file whole.
    _finished: Dict[str, Tuple[int, int]] = {}

    @staticmethod
    def _stamp(path: str) -> Tuple[int, int]:
        """The file at *path*'s size and modified time, in nanoseconds."""
        info = os.stat(path)
        return info.st_size, info.st_mtime_ns

    @staticmethod
    def _file_unit() -> float:
        """The meters one Blender unit is in the GLB this class finishes: the
        scene's (``Units.metres_per``), where :meth:`_state_units` puts the
        written file."""
        from blendertk.core_utils.units import Units

        return Units.metres_per("internal")

    # ------------------------------------------------------------------ export

    def export_glb(
        self,
        path: str,
        objects=None,
        manifest: Optional[Dict[str, Any]] = None,
        texture_max_size: Optional[int] = 2048,
        image_format: str = "WEBP",
        image_quality: int = 85,
    ) -> str:
        """Export a GLB through Blender's native glTF exporter.

        Native rather than the FBX->FBX2glTF chain the Maya deliverable uses: the source is
        already Blender, so Principled BSDF maps straight onto ``pbrMetallicRoughness`` with
        no second translation, and every UV map ships (the lightmaps' second as
        ``TEXCOORD_1``). It is written at rest, and the scene is left as it is.
        The written file is then put in glTF's meters (:meth:`_state_units`: the writer
        ignores the scene's unit) and stated as every deliverable states itself
        (``ptk.MeshConvert.finish_glb``): the scene's records on its ``data_export`` node,
        *objects* narrowing them, the handoff they imply embedded, and no record left on
        another node -- the lightmap markers the exporter wrote as the scene holds them
        included. Each
        light it holds is then its statement (:meth:`_state_lights`): the numbers and the
        ``<node>_light`` child the FBX route's GLB has, an area light named and left out.
        What animation layers play is written as they play together, one clip an object,
        where Blender's writer gives each layer a clip (``AnimLayers.together_now``).
        Last, the files the records name ride it: the lightmaps' (:meth:`embed_media`), the
        shadow rigs' and the sounds the cues play (``ptk.MeshConvert.embed_glb_sounds``), as in the FBX
        route's GLB.

        Passing *objects* exports **only those objects**: Blender's exporter has no
        "include ancestors" option, so a mesh list drops the group Empties above it. World
        transforms are baked, so placement is unaffected (verified against a bridged Maya
        room) -- what is lost is the grouping, which a static baked environment does not
        use and which costs nodes in a file whose whole point is to be small. Pass ``None``
        to export the scene as authored, hierarchy included.

        **The texture budget is the whole file size.** Measured on a real environment
        module, the lightmaps came to 0.8 MB and the source PBR set to 96 MB -- two 4096²
        normal maps alone were 50 MB. A headset streaming that over the network, then
        holding it in GPU memory uncompressed, is the difference between a deliverable and
        a demo that never loads. So the web path downsizes and recompresses by default:

        Parameters:
            manifest: The ``lightmaps`` record to state, as :meth:`wired_for_export`
                yields it; ``None``: the scene's.
            texture_max_size: Longest edge any image may have; larger ones are scaled down
                before export and reloaded from disk afterwards (the scale is destructive
                in-memory). ``None`` keeps authored resolution. The lightmaps are no
                image of the export's: they ride as the record's media, at the size the
                bake wrote them.
            image_format: ``"WEBP"`` (default -- roughly an order of magnitude smaller than
                PNG at visually equal quality, and universally supported by WebXR-capable
                browsers), ``"JPEG"``, or ``"AUTO"`` to keep each image's own format.
            image_quality: Lossy quality for WEBP / JPEG.
        """
        import bpy

        from blendertk.core_utils._core_utils import CoreUtils
        from blendertk.env_utils.fbx_utils import FbxUtils

        path = path if path.lower().endswith(".glb") else path + ".glb"
        os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)

        with FbxUtils._native_glb_write(objects, path) as records:
            if manifest is not None:
                records = {**(records or {}), ptk.SceneRecords.LIGHTMAPS.key: json.dumps(manifest)}

            # The window's view layer: windowless, select_all / select_set address the scene's
            # default one. The selection and active object come back after, as
            # FbxUtils.export / UsdUtils.export put theirs back.
            with CoreUtils.window_context_override(), CoreUtils.preserved_selection():
                use_selection = objects is not None
                if use_selection:
                    bpy.ops.object.select_all(action="DESELECT")
                    for obj in ptk.make_iterable(objects):
                        obj = bpy.data.objects.get(obj) if isinstance(obj, str) else obj
                        if obj is not None:
                            obj.select_set(True)

                resized = self._downsize_images(texture_max_size)
                try:
                    self._write_native(
                        path,
                        use_selection=use_selection,
                        export_lights=True,  # each then its statement (_state_lights)
                        export_extras=True,
                        export_apply=False,
                        export_yup=True,
                        export_image_format=image_format,
                        export_image_quality=image_quality,
                    )
                finally:
                    for image in resized:
                        try:  # the scale was destructive; disk is the only way back
                            image.reload()
                        except RuntimeError:
                            pass
            self._finish_file(path, objects, records=records)
        return path

    @staticmethod
    def _write_native(path: str, **options) -> None:
        """Write the GLB *path* with Blender's own exporter, *options* its own, as each of ours is:
        under a window's context (windowless, it raises), and what animation layers play as they play
        together, one clip an object (``AnimLayers.together_now``). A skeleton that plays layers
        takes no other of the file's actions along, which the exporter gives a file's only
        skeleton: its layers' own are among them, each alone what nothing in the scene plays."""
        import bpy

        from blendertk.anim_utils.anim_layers import AnimLayers
        from blendertk.core_utils._core_utils import CoreUtils

        with CoreUtils.window_context_override(), AnimLayers.together_now(AnimLayers.blocks(bpy.context.scene.objects)) as layered:
            bpy.ops.export_scene.gltf(
                filepath=path,
                export_format="GLB",
                export_anim_single_armature=not any(getattr(data, "pose", None) for data in layered),
                **options,
            )

    def _finish_file(
        self,
        glb_path: str,
        objects=None,
        percentile: Optional[float] = None,
        media: bool = True,
        records: Optional[Dict[str, str]] = None,
    ) -> None:
        """Finish the native GLB at *glb_path* as the FBX route's build
        finishes its GLB: in glTF's meters first (:meth:`_state_units`), then
        ``ptk.MeshConvert.finish_glb`` (*records*, what the write states, on the
        data_export node, the markers and other copies off the nodes, the transfer's
        own marks off all it holds), state
        each light it holds (:meth:`_state_lights`), and only then ride the
        files its records name in the written file's own buffer: the
        lightmaps' (:meth:`embed_media`, with *media*), the shadow rigs'
        (:meth:`_embed_shadows`) and the sounds the cues play, each resolved by
        the scene's strips
        (``ptk.MeshConvert.embed_glb_sounds``). A sound that cannot ride is
        said, never a failed export, as in the FBX route. A file this session
        finished and nothing wrote since keeps its units (:attr:`_finished`)."""
        from blendertk.audio_utils._audio_utils import AudioUtils
        from blendertk.node_utils._node_utils import NodeUtils

        key = os.path.abspath(glb_path)
        if LightmapWebExport._finished.get(key) != self._stamp(glb_path):
            self._state_units(glb_path)
        ptk.MeshConvert.finish_glb(glb_path, records=records, marks=NodeUtils.TRANSFER_PROPS)
        self._state_lights(glb_path)
        if media:
            self.embed_media(glb_path, objects, percentile)
        self._embed_shadows(glb_path, objects)
        try:
            ptk.MeshConvert.embed_glb_sounds(glb_path, track_files=AudioUtils.track_files)
        except Exception as exc:  # noqa: BLE001 -- a sound is no reason to fail the export
            self.logger.warning("GLB sounds skipped: %s", exc)
        LightmapWebExport._finished[key] = self._stamp(glb_path)

    def _embed_shadows(self, glb_path: str, objects=None) -> None:
        """Carry the images the ``shadows`` record of the GLB at *glb_path*
        names into it (``ptk.MeshConvert.apply_glb_shadows``, the FBX route's
        own pass), as they are. A rig's maps lie beside the image its plane
        shows, for a linked rig in its library's project; one baked for this file
        alone is found as a pack is (``ptk.MaterialFamilies.packed_file``)."""
        from blendertk.rig_utils.shadow_rig._shadow_rig import ShadowRig

        shown = map(ShadowRig.HOST.bound_map, ShadowRig.find_shadow_planes(objects))
        folders = [os.path.dirname(path) for path in shown if path]
        ptk.MeshConvert.apply_glb_shadows(
            glb_path,
            search_dirs=[*dict.fromkeys(folders), *LightmapRecords.search_dirs(objects)],
        )

    def _state_units(self, glb_path: str) -> float:
        """Put the GLB Blender's glTF writer wrote at *glb_path* in glTF's
        meters (``ptk.MeshConvert.scale_glb_roots``: its roots and their
        keys), by the meters a Blender unit is in the finished file
        (:meth:`_file_unit`) over those the writer wrote it as
        (``ptk.ExportContext.writer_unit``: one, whatever the scene's
        ``scale_length``; glTF-Blender-IO issue 365). A light's values ignore
        its node's scale, so the light pass states them in meters. A file the
        writer wrote in the finished unit is left as written.

        Returns:
            The factor the roots were scaled by (1.0: none).

        Raises:
            ValueError: A root's keys the pass cannot rewrite; nothing is
                written.
        """
        unit = self._file_unit()  # imports Units, which registers the rows
        written = ptk.ExportContext.writer_unit("blender", "gltf", unit)
        factor = unit / float(f"{written:.7g}")
        if abs(factor - 1.0) <= 1e-9:
            return 1.0
        ptk.MeshConvert.scale_glb_roots(glb_path, factor)
        return factor

    def _state_lights(self, glb_path: str) -> Dict[str, List[str]]:
        """Make each light Blender's glTF writer put in *glb_path* its
        statement (``ptk.MeshConvert.state_written_glb_lights``): the numbers
        and the ``<node>_light`` child the FBX route's GLB of the scene has.

        The writer's own numbers are another rule (measured on 5.1: its
        default lighting mode multiplies every light by 683, a color
        temperature is folded into the color past 1, and a light sits on its
        object's node, turned); its node names are the objects', which join
        each light of the scene whose node the file holds to its statement
        (``LightStatements._file_entries``), whoever chose what it holds (a
        caller's own export inside :meth:`wired_for_export` too). The file is
        in glTF's meters by then (:meth:`_state_units`), which the pass states
        a point's or a spot's candela in. A light the
        pass cannot state is named and leaves the file, as does every light
        of a file it cannot rewrite: the writer's numbers ship nowhere. The
        writer keys none of a light's values (``export_pointer_animation``
        off), so one whose data the scene animates is stated at the scene's
        frame, and named.

        Returns:
            The pass's report (``"stated"``, ``"left_out"``, ``"animated"``).
        """
        from blendertk.light_utils.light_statements import LightStatements
        from blendertk.node_utils.data_nodes import DataNodes

        import bpy

        with ptk.MeshConvert.open_glb(glb_path) as edit:  # read: the JSON alone
            gltf = edit.gltf
            held = ((gltf.get("extensions") or {}).get("KHR_lights_punctual") or {}).get("lights")
            written = {str(node.get("name")) for node in gltf.get("nodes") or ()}
        if not held:
            return {"stated": [], "left_out": [], "animated": []}
        lights = [o for o in bpy.context.scene.objects if o.type == "LIGHT" and DataNodes.written_name(o) in written]
        entries, _refused = LightStatements._file_entries(lights, DataNodes.written_name)  # the pass names those
        try:  # its own session: a pass that raises writes nothing
            report = ptk.MeshConvert.state_written_glb_lights(
                glb_path, entries, logger=self.logger
            )
        except ValueError as error:  # a buffer the pass cannot rewrite
            dropped = ptk.MeshConvert.strip_glb_baked_lights(glb_path)
            self.logger.warning(
                "GLB: no light for %s (its lights could not be stated: %s).",
                ", ".join(dropped),
                error,
            )
            return {"stated": [], "left_out": dropped, "animated": []}
        LightStatements._name_animated("GLB", report["stated"], self.logger)
        return report

    def embed_media(
        self, glb_path: str, objects=None, percentile: Optional[float] = None
    ) -> List[Dict[str, Any]]:
        """Carry the files a native GLB's ``lightmaps`` record names into it.

        ``ptk.MeshConvert.apply_glb_lightmaps`` -- the FBX route's own pass -- on
        the written file, with Blender's image I/O as its codec (this class: its
        Python ships no cv2): each map the record lights an object of the file
        with rides as the bufferView named by its file (8-bit sRGB PNG, its
        range as ``extras.scale``), the bake's reflection probe as OpenEXR, and
        the record stays on the ``data_export`` node as it stands. A native GLB and an
        FBX-built one so carry the same layout. The files are found where the
        scene's records say (:meth:`LightmapRecords.lightmap_dependencies`'
        locations first, then :meth:`LightmapRecords.search_dirs`). No light
        is drawn into the probe: the record holds none (``lightmaps`` version
        4), and the export hands the pass none (``apply_glb_lightmaps``'
        ``lights``). The file's own lights stay as they are: a reader that
        lights the file by its lightmaps leaves them off over the bake (the
        web viewer does). A file with no record, or a path that is not there,
        is left as found; a second run adds nothing.

        Parameters:
            glb_path: The GLB the native export wrote (modified in place).
            objects: The export's objects, which scope where the maps are
                looked for (``None``: the file's).
            percentile: See :meth:`encode_for_web` (default: the peak).

        Returns:
            ``apply_glb_lightmaps``' bindings (one per object the record lights
            here); ``[]`` for nothing carried.
        """
        if not glb_path or not os.path.isfile(glb_path):
            return []
        dirs: List[str] = []
        for dep in LightmapRecords.lightmap_dependencies(objects):
            folder = os.path.dirname(dep["path"]) if dep.get("path") else None
            if folder and folder not in dirs:
                dirs.append(folder)
        for folder in LightmapRecords.search_dirs(objects):
            if folder and folder not in dirs:
                dirs.append(folder)
        return ptk.MeshConvert.apply_glb_lightmaps(
            glb_path, search_dirs=dirs, percentile=percentile, hdr_codec=type(self)
        )

    def _downsize_images(self, max_size: Optional[int]) -> List[Any]:
        """Scale every source image whose longest edge exceeds *max_size*; return those touched.

        An image with no file backing is left alone: the scale is destructive in-memory
        and disk is the only way back (see the ``reload`` in :meth:`export_glb`), so a
        generated image would be permanently altered for the rest of the session. The
        lightmaps are never among them: they ride as the record's media, not as images
        of the export.
        """
        import bpy

        if not max_size:
            return []
        touched = []
        for image in bpy.data.images:
            size = tuple(image.size)
            width, height = size if len(size) == 2 else (0, 0)
            if not width or not height or max(width, height) <= max_size:
                continue
            if not image.filepath:  # no file to reload from — never scale destructively
                continue
            image.scale(*ptk.ImgUtils.fit_within((width, height), max_size))
            touched.append(image)
            self.logger.info(
                "Downsized %s %dx%d -> %dx%d for the web deliverable.",
                image.name,
                width,
                height,
                *tuple(image.size),
            )
        return touched

    # ------------------------------------------------------------------ committed-state export

    @contextmanager
    def wired_for_export(
        self,
        objects=None,
        *,
        percentile: Optional[float] = None,
        glb_path: Optional[str] = None,
        animated: bool = True,
    ) -> Iterator[Optional[Dict[str, Any]]]:
        """The scene's COMMITTED lightmaps, stated for a native glTF export.

        The Blender-native counterpart of ``ptk.MeshConvert.fbx_to_glb``'s lightmap
        pass: yields the scene's ``lightmaps`` record (:meth:`native_record`), and states it
        in *glb_path*, which the block writes with :meth:`export_glb` or
        ``bpy.ops.export_scene.gltf(export_extras=True)``. Nothing in the scene is wired,
        stamped or copied: the record and the UV maps are all a native export needs.

        A scene with no committed bake yields ``None``: it is safe to wrap around *every*
        GLB export, which needs no knowledge of whether, or how, the scene was baked.

        *glb_path* is the GLB the block writes, and on a clean exit that file is always
        stated as every deliverable states itself (``ptk.MeshConvert.finish_glb``: its
        records on its ``data_export`` node, the handoff its carrier's record implies, no
        record on another node), each light it holds its statement (:meth:`_state_lights`)
        -- baked or not: an unbaked scene's records ride its carrier too. Baked, the files the record names then ride it (:meth:`embed_media`).
        :meth:`export_glb` does this for its own file; a caller exporting directly must
        pass *glb_path*: the record states the finished file's units (:meth:`_state_units`
        puts the written file in them), so a file left as the writer wrote it disagrees
        with its record wherever the scene's unit is not a meter. An export that raises
        inside the block leaves the file that was there.

        Parameters:
            objects: Scope the record to these objects (``None``: the file).
            percentile: See :meth:`encode_for_web` (default: the peak).
            glb_path: The GLB the block's export writes, finished on a clean exit.
            animated: Whether it ships animation: the block then stands at rest
                (``XformUtils.at_rest``), as for every file that does.
        """
        from blendertk.env_utils.fbx_utils import FbxUtils

        with FbxUtils._native_glb_write(objects, glb_path, animated) as records:
            record = ptk.SceneRecords.LIGHTMAPS.stored_in(records or {})
            yield record
            # Reached only on a clean exit: a raising export ends the generator at the yield.
            if glb_path and os.path.isfile(glb_path):
                self._finish_file(glb_path, objects, percentile, media=record is not None, records=records)
