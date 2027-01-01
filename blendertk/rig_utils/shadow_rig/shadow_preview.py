# !/usr/bin/python
# coding=utf-8
"""A live viewport preview of a horizon rig: the artist drags the light and
sees the outline morph, exactly as Unity and the WebXR viewer will show it.

Mirror of mayatk's ``rig_utils/shadow_rig/shadow_preview.py`` -- same name, same
behavior, a different mechanism. Maya gets a hardware *material* (a
``GLSLShader`` the viewport shades the plane with); Blender's EEVEE nodes have
no bitwise test and no integer texel fetch, so the map cannot be read in a
node graph at all. Here the preview is a ``gpu`` **overlay**: a
``SpaceView3D`` draw handler that draws the plane's quad in world space with a
shader built through ``gpu.shader.create_from_info`` -- the only route to a
custom shader in Blender, where ``GPUShader`` cannot be instantiated. The
real plane is hidden while the overlay stands in for it (viewport visibility
only; nothing in its material or data changes), and the effect does not appear
in renders.

The evaluation is not written here. It is ``pythontk/geo_utils/shadow_horizon.glsl``
-- the one text every engine and both DCCs run -- assembled at run time
through :meth:`pythontk.ShadowHorizon.shader_source` behind a Blender host
prologue: the interface block, the uniform buffer, and ``SH_Fetch``, the texel
hook that owns Blender's texture-row convention. Blender is a Python process
when it needs the shader, so it carries no mirror.

**The frame is the contact's LOCAL frame, not the record's.** The record's
``frame_a`` / ``frame_b`` are the exporter's axes (``HORIZON_FRAME``, with
Blender's local Y turned into the file's -Z), but the map was baked with
``up = 2`` in the contact's own frame: bearing zero along local X, increasing
toward local Y, up along local Z. The preview feeds those through the contact
empty's world matrix. Using the record's frame here would produce a
plausible, mirrored shadow.

**No file holds it.** The overlay touches no material, no image and no custom
prop the record reads, so the export record is the same with it on or off;
only the plane's viewport visibility is borrowed, which the plane itself says
(:attr:`ShadowPreview.HIDDEN_PROP`). The ``"shadow_preview"`` export stager
hands it back for a write, and :meth:`ShadowPreview.install` for a save: a
Blender with no blendertk draws no preview, so a plane left hidden is gone from
its view, and from an export that takes what is visible.

**Never headless.** ``--background`` has no GPU backend
(``SystemError: GPU functions for drawing are not available``), so the
overlay cannot be compiled or drawn in the test runner; ``enable`` reports
that as a refusal, and the windowed ``tests/shadow_preview_gui_check.py`` is
the only place the shader is proven.
"""

from __future__ import annotations

import math
from typing import List, Optional, Sequence, Tuple

import pythontk as ptk

__all__ = ["ShadowPreview"]

#: The uniform buffer the host fills per draw. Everything but the MVP travels
#: here: a push-constant block is capped at 128 bytes on the Vulkan backend,
#: and the frame alone is four vec4s. Layout is std140, so every member is a
#: vec4 and the scalars ride in the w lanes.
_PARAMS_STRUCT = """struct ShParams
{
    vec4 origin;      // xyz the contact origin (world), w the ground height in the frame
    vec4 axisA;       // xyz, w = footprint pixels per side (S)
    vec4 axisB;       // xyz, w = solid spans per column (K)
    vec4 axisUp;      // xyz, w = pyramid levels
    vec4 source;      // xyz world; w 1 = position, 0 = the direction it shines
    vec4 sourceSize;  // x diameter, y angular diameter, z height scale, w opacity (carries the intensity)
    vec4 bounds;      // the footprint in the frame: a0, a1, b0, b1
    vec4 rect;        // the tile block inside its image: sx, sy, ox, oy
};
"""

_VERTEX = """
void main()
{
    world = pos;
    gl_Position = ModelViewProjectionMatrix * vec4(pos, 1.0);
}
"""

# ``SH_ROWS_FROM_BOTTOM`` names the row assumption so the windowed check can
# refute it in one line. Blender's image buffer runs bottom-up and
# ``ShadowRig._save_image(flip=True)`` writes the map so the FILE's top row is
# the tile grid's row 0 -- which puts that row at the TOP of the buffer, i.e.
# at the highest texel row. Maya measured the other way (row 0 = the top).
_FRAGMENT_HEAD = """
#define SH_ROWS_FROM_BOTTOM {rows_from_bottom}

vec4 SH_Fetch(int tile, int xi, int yi)
{{
    ivec2 size = textureSize(horizonMap, 0);
    int S = int(params.axisA.w + 0.5);
    int px = int(params.rect.z * float(size.x) + 0.5) + tile * S + xi;
#if SH_ROWS_FROM_BOTTOM
    int py = int(params.rect.w * float(size.y) + 0.5) + (S - 1 - yi);
#else
    int py = int((1.0 - params.rect.w - params.rect.y) * float(size.y) + 0.5) + yi;
#endif
    return texelFetch(horizonMap, ivec2(px, py), 0);
}}
"""

_FRAGMENT_MAIN = """
void main()
{
    ShField g = ShMakeField(
        int(params.axisA.w + 0.5), int(params.axisB.w + 0.5), int(params.axisUp.w + 0.5),
        params.bounds, params.sourceSize.z, params.origin.w);
    float a = ShAlpha(g, world, params.origin.xyz, params.axisA.xyz, params.axisB.xyz,
                      params.axisUp.xyz, params.source, params.sourceSize.xy);
    fragColor = vec4(0.0, 0.0, 0.0, a * params.sourceSize.w);
}
"""


class _ShadowPreviewInternal:
    """The DCC-free half: the shader text and the frame math."""

    #: Blender's image buffer runs bottom-up (see ``_FRAGMENT_HEAD``).
    ROWS_FROM_BOTTOM = True
    #: The contact's LOCAL frame the map was baked in (``bake_horizon``:
    #: ``up = 2``, so ``horizontal_axes`` gives X then Y).
    LOCAL_A = (1.0, 0.0, 0.0)
    LOCAL_B = (0.0, 1.0, 0.0)
    LOCAL_UP = (0.0, 0.0, 1.0)

    @classmethod
    def fragment_source(cls) -> str:
        """The fragment shader: the texel hook, the shared body, ``main``."""
        head = _FRAGMENT_HEAD.format(rows_from_bottom=1 if cls.ROWS_FROM_BOTTOM else 0)
        return head + ptk.ShadowHorizon.shader_source("glsl") + _FRAGMENT_MAIN

    @staticmethod
    def vertex_source() -> str:
        return _VERTEX

    @staticmethod
    def params_struct() -> str:
        return _PARAMS_STRUCT

    @staticmethod
    def frame_params(
        contact_matrix, ground_height: float, local_a, local_b, local_up
    ) -> Tuple[List[float], List[float], List[float], List[float], float]:
        """``(origin, A, B, up, ground)`` in world space from the contact's
        4x4 world matrix (column-vector convention, ``M @ v``) and the world
        ground height along Z. Pure: what the windowed check pins headless."""
        import numpy as np

        m = np.asarray(contact_matrix, dtype=float).reshape(4, 4)
        origin = m[:3, 3]

        def axis(local):
            v = m[:3, :3] @ np.asarray(local, dtype=float)
            n = float(np.linalg.norm(v))
            return v / n if n > 1e-12 else v

        a, b, up = axis(local_a), axis(local_b), axis(local_up)
        # The ground plane's height along up: any point on it, minus the
        # origin, dotted with up. Blender's ground is a world Z height.
        ground = float(np.dot(np.array([0.0, 0.0, ground_height]) - origin, up))
        return origin.tolist(), a.tolist(), b.tolist(), up.tolist(), ground


class ShadowPreview(_ShadowPreviewInternal, ptk.LoggingMixin):
    """Enable / disable the live horizon overlay on shadow planes (module doc)."""

    #: Custom prop on the plane holding its viewport visibility before the
    #: overlay borrowed it (``hide_get``), so disable hands back what it took.
    HIDDEN_PROP = "horizonPreviewWasHidden"

    #: The owner of the file events :meth:`install` listens to.
    _OWNER = "shadow_preview"
    _handle = None
    _shader = None
    #: The names of the planes this session draws. That a preview stands on one
    #: is the plane's to say (:meth:`is_attached`).
    _planes: List[str] = []
    #: One uniform buffer per attached plane, updated in place each draw
    #: rather than allocated per frame.
    _blocks: dict = {}
    _disarming = False
    _state = "unknown"

    # ------------------------------------------------------------ availability
    @classmethod
    def refusal(cls) -> str:
        """Why the overlay cannot run in this session (empty when it can)."""
        import bpy

        if bpy.app.background:
            return (
                "The horizon preview draws with the GPU module, which has no "
                "backend in a background (headless) Blender."
            )
        return ""

    @classmethod
    def language(cls) -> Tuple[Optional[str], str]:
        """``(language, refusal)`` -- mirror of mayatk's: the shader language the overlay
        draws with (the GPU module's GLSL), or None with the message that says why not (a
        background Blender has no GPU backend; no Blender, nothing to draw in)."""
        try:
            refusal = cls.refusal()
        except ImportError:  # no Blender (a plain-Python panel load)
            return None, "The horizon preview needs a Blender session to draw in."
        return (None if refusal else "GLSL"), refusal

    @classmethod
    def is_enabled(cls) -> bool:
        return cls._handle is not None

    @classmethod
    def status(cls) -> str:
        """``"ok"``, or the reason the overlay stood down."""
        return cls._state

    # ------------------------------------------------------------------- state
    @classmethod
    def is_attached(cls, plane) -> bool:
        """Whether a preview stands on *plane*: its visibility borrowed, which
        the plane itself says, as mayatk's names its preview's shader. Not
        what this session draws, on purpose: the answer is the same with the
        overlay stood down, in a headless session, after an undo, and in a
        file saved with the plane hidden, whose preview no session draws."""
        return cls.HIDDEN_PROP in plane

    @classmethod
    def attached_planes(cls) -> List:
        import bpy

        return [o for o in bpy.data.objects if cls.is_attached(o)]

    # ------------------------------------------------------------ attach/detach
    @classmethod
    def attach(cls, plane) -> None:
        """Show the live preview on *plane* (a horizon rig's plane).

        Raises:
            ValueError: *plane* is not a horizon plane, has no map, or the
                session cannot draw (headless).
        """
        from blendertk.rig_utils.shadow_rig._shadow_rig import ShadowRig

        if ShadowRig.plane_type(plane) != "horizon":
            raise ValueError(f"{plane.name}: not a horizon rig plane.")
        path = ShadowRig._plane_horizon_path(plane)
        if not path or ShadowRig._loaded_image(path) is None:
            raise ValueError(f"{plane.name}: its horizon map image is missing.")
        refusal = cls.refusal()
        if refusal:
            raise ValueError(refusal)
        if not cls._enable():
            raise ValueError(f"The horizon preview could not start: {cls._state}")
        cls._borrow(plane)
        if plane.name not in cls._planes:
            cls._planes.append(plane.name)
        cls.install()
        cls._tag_views()
        cls.logger.info(f"{plane.name}: horizon preview on.")

    @classmethod
    def detach(cls, plane) -> bool:
        """Give the plane its visibility back; drop the overlay with the last
        plane. Returns whether anything was attached."""
        attached = cls.is_attached(plane)
        if plane.name in cls._planes:
            cls._planes.remove(plane.name)
        if attached:
            cls._give_back(plane)
        if not cls._planes:
            cls._disable()
        cls._tag_views()
        if attached:
            cls.logger.info(f"{plane.name}: horizon preview off.")
        return attached

    @classmethod
    def _borrow(cls, plane) -> None:
        """Hide *plane* behind its preview, stamped with the visibility it had.
        One stamped already keeps its stamp: a preview hid it, not the person,
        in a file saved so. Stamped only once hidden: a plane outside the
        active view layer raises. The eye is per view layer: the window's, the
        one on screen (windowless, the bare calls address the scene's default
        layer)."""
        from blendertk.core_utils._core_utils import CoreUtils

        vl = CoreUtils._active_view_layer()
        had = plane.get(cls.HIDDEN_PROP)
        if had is None:
            had = plane.hide_get(view_layer=vl)
        plane.hide_set(True, view_layer=vl)
        plane[cls.HIDDEN_PROP] = bool(had)

    @classmethod
    def _give_back(cls, plane) -> None:
        """The visibility :meth:`_borrow` took from *plane*, and the stamp gone."""
        from blendertk.core_utils._core_utils import CoreUtils

        try:
            plane.hide_set(
                bool(plane[cls.HIDDEN_PROP]), view_layer=CoreUtils._active_view_layer()
            )
        except RuntimeError:  # not in this view layer
            pass
        del plane[cls.HIDDEN_PROP]

    @classmethod
    def toggle(cls, planes: Sequence, on: bool) -> Tuple[List, List[str]]:
        """Attach (*on*) or detach the preview on *planes*; returns
        ``(done, failed)`` where *failed* carries ``"<plane>: <reason>"``."""
        done, failed = [], []
        for plane in planes:
            try:
                if on:
                    cls.attach(plane)
                else:
                    cls.detach(plane)
                done.append(plane)
            except Exception as error:  # noqa: BLE001 -- one plane never blocks the rest
                failed.append(f"{getattr(plane, 'name', plane)}: {error}")
        return done, failed

    @classmethod
    def detach_all(cls) -> List:
        planes = cls.attached_planes()
        for plane in planes:
            cls.detach(plane)
        # Planes whose objects are gone still hold the overlay open.
        cls._planes.clear()
        cls._disable()
        return planes

    # ------------------------------------------------------------------ files
    @classmethod
    def install(cls) -> bool:
        """Keep the previews of this session out of its files.

        A save, a copy included, writes each plane with its own visibility, and
        the open file has its previews back after it, a save that failed too. A
        file opened with a plane still hidden behind a preview no session draws
        (saved before 2026-12-24, or an autosave or a crash file, which run no
        save handler) shows it, and so does the one open now. The UI handler
        installs it at startup, and :meth:`attach` where none did. Idempotent.
        """
        from blendertk.core_utils.script_job_manager import ScriptJobManager

        mgr = ScriptJobManager.instance()
        mgr.unsubscribe_all(cls._OWNER)
        for event, callback in (
            ("SceneOpened", cls._after_open),
            ("SceneBeforeSave", cls._before_save),
            ("SceneSaved", cls._after_save),
            ("SceneSaveFailed", cls._after_save),
        ):
            mgr.subscribe(event, callback, owner=cls._OWNER)
        cls._show_undrawn()
        return True

    @classmethod
    def _show_undrawn(cls) -> None:
        """Give back the visibility of every plane hidden behind a preview this
        session does not draw."""
        for plane in cls.attached_planes():
            if plane.name not in cls._planes:
                cls._give_back(plane)

    @classmethod
    def _after_open(cls) -> None:
        """The planes drawn were the last file's."""
        cls._planes.clear()
        cls._held, cls._held_for_save = [], []
        cls._disable()
        cls._show_undrawn()

    @classmethod
    def _before_save(cls) -> None:
        cls._hold(cls._held_for_save)

    @classmethod
    def _after_save(cls) -> None:
        cls._put_back(cls._held_for_save)

    #: The planes a save took out from behind their previews, apart from
    #: :attr:`_held`: a save inside an export leaves the planes to the export.
    _held_for_save: List[str] = []

    @classmethod
    def _hold(cls, held: List[str]) -> None:
        """Give every plane behind a preview its visibility back, the overlay
        left standing. The names of those it draws join *held*, each before
        its plane changes: a cancel halfway leaves it to :meth:`_put_back`."""
        for plane in cls.attached_planes():
            if plane.name in cls._planes and plane.name not in held:
                held.append(plane.name)
            cls._give_back(plane)
        cls._tag_views()

    @classmethod
    def _put_back(cls, held: List[str]) -> None:
        """Hide the planes *held* names behind their previews again, each name
        gone from it once its plane is back, so a run a cancel stopped goes on
        where it was. One that is gone since is skipped, and one that cannot be
        hidden only warns: a preview is display state, and the file is
        written."""
        import bpy

        while held:
            plane = bpy.data.objects.get(held[0])
            try:
                if plane is not None:
                    cls._borrow(plane)
            except Exception as error:  # noqa: BLE001 -- one plane never blocks the rest
                cls.logger.warning(f"Preview not restored: {held[0]}: {error}")
            held.pop(0)
        cls._tag_views()

    # ----------------------------------------------------------------- export
    @classmethod
    def prepare_for_export(cls) -> None:
        """Stand every preview down, then republish the shadow record: every
        plane visible again before an exporter that honors visibility walks
        the file, and the metadata republished after it.

        A convenience for a hand-driven write.  What an export actually runs
        is the ``"shadow_preview"`` stager (:meth:`hold_previews` before any
        producer, :meth:`release_previews` after the write) and the
        ``ptk.SceneRecords.SHADOWS`` producer (``ShadowRig.export_record``), so
        the record is always produced with the previews down.
        """
        from blendertk.rig_utils.shadow_rig._shadow_rig import ShadowRig

        cls.detach_all()
        ShadowRig.refresh_export_metadata()

    #: Names of the planes an export took out from behind their previews.
    _held: List[str] = []

    @classmethod
    def hold_previews(cls) -> None:
        """The ``"shadow_preview"`` stager's prepare: every plane visible to the
        exporter, whichever session hid it (``FbxUtils.STAGERS``). Idempotent:
        a second stage finds none behind a preview."""
        cls._hold(cls._held)

    @classmethod
    def release_previews(cls) -> None:
        """The stager's finish: each plane this session draws a preview for goes
        behind it again. One hidden by a session before it stays in view: no
        preview stands in its place."""
        cls._put_back(cls._held)

    # ---------------------------------------------------------------- overlay
    @classmethod
    def _enable(cls) -> bool:
        """Register the draw handler (idempotent); False when refused."""
        import bpy

        if cls._handle is not None:
            return True
        try:
            cls._shader = cls._build_shader()
        except Exception as error:  # noqa: BLE001 -- a compile failure is a refusal
            cls._state = f"shader failed: {error!r}"
            cls.logger.warning(cls._state)
            return False
        try:
            cls._handle = bpy.types.SpaceView3D.draw_handler_add(
                cls._draw, (), "WINDOW", "POST_VIEW"
            )
        except Exception as error:  # noqa: BLE001 -- draw handlers refused
            cls._state = f"draw handler refused: {error!r}"
            cls.logger.warning(cls._state)
            return False
        cls._state = "ok"
        cls._disarming = False
        return True

    @classmethod
    def _disable(cls) -> None:
        import bpy

        cls._disarming = False
        if cls._handle is not None:
            try:
                bpy.types.SpaceView3D.draw_handler_remove(cls._handle, "WINDOW")
            except Exception:  # noqa: BLE001
                pass
            cls._handle = None
        cls._shader = None
        cls._blocks.clear()

    @classmethod
    def _stand_down(cls, reason: str) -> None:
        """Disable from INSIDE the draw callback -- on the next tick, since a
        handler must not be removed while Blender iterates its handler list.
        Guarded: the view may redraw several times before the timer runs."""
        import bpy

        cls._state = reason
        cls.logger.warning(f"horizon preview stood down: {reason}")
        if cls._disarming:
            return
        cls._disarming = True

        def _remove():
            for plane in cls.attached_planes():
                cls.detach(plane)
            cls._planes.clear()
            cls._disable()
            return None

        try:
            bpy.app.timers.register(_remove, first_interval=0.0)
        except Exception:  # noqa: BLE001 -- no timer: remove now
            _remove()

    @staticmethod
    def _tag_views() -> None:
        from blendertk.core_utils._core_utils import CoreUtils

        CoreUtils.tag_redraw("VIEW_3D")

    @classmethod
    def _build_shader(cls):
        """``gpu.shader.create_from_info`` over the shared body."""
        import gpu

        info = gpu.types.GPUShaderCreateInfo()
        info.typedef_source(cls.params_struct())
        info.push_constant("MAT4", "ModelViewProjectionMatrix")
        info.uniform_buf(0, "ShParams", "params")
        info.sampler(0, "FLOAT_2D", "horizonMap")
        info.vertex_in(0, "VEC3", "pos")
        interface = gpu.types.GPUStageInterfaceInfo("sh_interface")
        interface.smooth("VEC3", "world")
        info.vertex_out(interface)
        info.fragment_out(0, "VEC4", "fragColor")
        info.vertex_source(cls.vertex_source())
        info.fragment_source(cls.fragment_source())
        return gpu.shader.create_from_info(info)

    # ------------------------------------------------------------------ draw
    @classmethod
    def _draw(cls) -> None:
        """POST_VIEW callback. Wrapped whole and self-disabling: this runs
        inside Blender's draw loop, where a raised exception would spam the
        console every frame."""
        try:
            cls._draw_impl()
        except Exception as error:  # noqa: BLE001
            cls._stand_down(f"draw failed: {error!r}")

    @classmethod
    def _draw_impl(cls) -> None:
        import bpy
        import gpu
        from gpu_extras.batch import batch_for_shader

        shader = cls._shader
        if shader is None:
            return
        gpu.state.blend_set("ALPHA")
        gpu.state.depth_test_set("LESS_EQUAL")
        gpu.state.depth_mask_set(False)
        try:
            mvp = (
                gpu.matrix.get_projection_matrix() @ gpu.matrix.get_model_view_matrix()
            )
            shader.bind()
            shader.uniform_float("ModelViewProjectionMatrix", mvp)
            for name in list(cls._planes):
                plane = bpy.data.objects.get(name)
                if plane is None or not cls.is_attached(plane):
                    continue  # gone, or in view itself (a write, an undo)
                params, image = cls._plane_params(plane)
                if params is None:
                    continue
                # The map's GPU texture, re-fetched every draw: Recalculate
                # recreates the datablock on a resolution change, and a held
                # texture would then point at a freed image.
                texture = gpu.texture.from_image(image)
                # Both GPU objects must OUTLIVE the draw call: a GPUUniformBuf
                # or texture handed over as a temporary is freed by Python
                # before batch.draw reads it, and a freed block samples as
                # zeros (measured: a compiled, running overlay that drew
                # nothing at all). The block is kept per plane and refilled.
                block = cls._params_buffer(name, params)
                shader.uniform_sampler("horizonMap", texture)
                shader.uniform_block("params", block)
                corners = cls._plane_corners(plane)
                batch = batch_for_shader(
                    shader,
                    "TRIS",
                    {"pos": corners},
                    indices=[(0, 1, 2), (0, 2, 3)],
                )
                batch.draw(shader)
                del texture
        finally:
            gpu.state.depth_mask_set(True)
            gpu.state.depth_test_set("NONE")
            gpu.state.blend_set("NONE")

    @staticmethod
    def _plane_corners(plane) -> List[Tuple[float, float, float]]:
        """The plane's four vertices in world space, in quad order."""
        mw = plane.matrix_world
        verts = plane.data.vertices
        # The rig's plane is a single quad; a vertex order the two triangles
        # (0,1,2)(0,2,3) close correctly is the face's own loop order.
        face = plane.data.polygons[0] if plane.data.polygons else None
        order = list(face.vertices) if face is not None else [0, 1, 2, 3]
        return [tuple(mw @ verts[i].co) for i in order[:4]]

    @classmethod
    def _horizon_image(cls, plane):
        """The datablock of the plane's horizon map, or None: found by its
        path, since a linked plane's map may be called as a local one's is."""
        from blendertk.rig_utils.shadow_rig._shadow_rig import ShadowRig

        path = ShadowRig._plane_horizon_path(plane)
        return ShadowRig._image_at(path) if path else None

    @classmethod
    def _plane_params(cls, plane):
        """``(params, image)`` for one plane, ``(None, None)`` when the rig's
        pieces are gone: the frame off the contact's live matrix, the source
        off the light's, the layout off the record's horizon block."""
        from blendertk.rig_utils.shadow_rig._shadow_rig import ShadowRig

        image = cls._horizon_image(plane)
        contact = ShadowRig._plane_contact(plane)
        if image is None or contact is None:
            return None, None
        # This runs on every viewport redraw: the horizon block and a few
        # props, never the full export record (which also resolves texture
        # paths and rig links the shader has no use for).
        prop = ShadowRig.HOST.read
        horizon = ShadowRig._horizon_params(plane)
        origin, a, b, up, ground = cls.frame_params(
            contact.matrix_world,
            float(prop(plane, "groundHeight", 0.0) or 0.0),
            cls.LOCAL_A,
            cls.LOCAL_B,
            cls.LOCAL_UP,
        )
        _, source = ShadowRig._rig_links(plane)
        size = float(prop(plane, "sourceSize", 0.0) or 0.0)
        diameter, angle = size, 0.0
        if source is not None:
            mw = source.matrix_world
            if ShadowRig.source_is_directional(source):
                d = -(mw.col[2].xyz)
                d.normalize()
                src = [d.x, d.y, d.z, 0.0]
                diameter, angle = 0.0, size
            else:
                t = mw.translation
                src = [t.x, t.y, t.z, 1.0]
        else:
            src = [0.0, 0.0, -1.0, 0.0]  # no source: noon
        rect = horizon.get("rect") or [1.0, 1.0, 0.0, 0.0]
        bounds = horizon.get("bounds") or [-1.0, 1.0, -1.0, 1.0]
        # The material's drawn fade: the plane's authored opacity times the preview
        # fade, which carries the intensity dial (mirror of mayatk's).
        fade = ShadowRig.viewport_fade(plane)
        map_size = int(horizon.get("size", ptk.ShadowHorizon.DEFAULT_SIZE))
        params = [
            *origin,
            ground,
            *a,
            float(map_size),
            *b,
            float(horizon.get("spans", ptk.ShadowHorizon.DEFAULT_SPANS)),
            *up,
            # The pyramid's levels follow from the size, log2
            # (``ptk.HeightFieldMap.levels``): the record states the layout alone.
            float(round(math.log2(map_size))) if map_size > 0 else 0.0,
            *src,
            diameter,
            angle,
            # The map's own height scale, never anything of the plane's.
            float(horizon.get("height_scale", 1.0)),
            fade,
            *[float(v) for v in bounds],
            *[float(v) for v in rect],
        ]
        return params, image

    @classmethod
    def _params_buffer(cls, name: str, params: List[float]):
        """The plane's uniform block, refilled in place; created on first use."""
        import gpu

        data = gpu.types.Buffer("FLOAT", len(params), params)
        block = cls._blocks.get(name)
        if block is None:
            block = cls._blocks[name] = gpu.types.GPUUniformBuf(data)
        else:
            block.update(data)
        return block
