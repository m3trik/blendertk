# !/usr/bin/python
# coding=utf-8
"""Camera utilities — clip-plane adjustment (mirror of mayatk's ``cam_utils``) plus interactive
Maya-style viewport navigation (Tumble / Track / Dolly / Roll via ``navigate_view``).

Clip adjustment operates on camera object ``.data`` (no VIEW_3D context) → **headless-testable**,
as is the pure mouse-delta→view math backing the nav tools (``_orbit_rotation`` etc.); only the
modal nav *invoke* needs an interactive VIEW_3D. ``import bpy`` / ``mathutils`` are deferred into
the call bodies (no import side effects).

The viewport-state trio (``get_view_state`` / ``set_view_state`` / ``fit_camera_clipping``) backs
framing tools and works on the **RegionView3D / SpaceView3D** instead — the view the user actually
orbits — so those need a 3D viewport (present, though not interactive, in ``--background``).
"""

from typing import List, Optional

import pythontk as ptk

from blendertk.core_utils._core_utils import CoreUtils

# Blender camera clip defaults.
_NEAR_DEFAULT = 0.1
_FAR_DEFAULT = 1000.0


# --------------------------------------------------------------------------- interactive view nav
# Maya-style viewport navigation (Tumble / Track / Dolly + Roll). Maya *arms a drag tool*
# (``setToolTo tumbleContext``/``trackContext``/``dollyContext``); Blender's native nav is always
# on via the mouse but not armable from a menu — so we roll our own: a modal operator that drags
# the RegionView3D exactly like Maya. The per-mode delta->view math below is pure (``mathutils``
# only) and headless-testable; only the modal *invoke* needs an interactive VIEW_3D.
_ORBIT_SENS = 0.005  # rad / pixel  (~0.29°/px; a 15° tumble ≈ 52 px)
_ROLL_SENS = 0.005  # rad / pixel
_DOLLY_SENS = 0.01  # fraction of view_distance / pixel
_TRACK_SENS = 0.001  # (fraction of view_distance) / pixel


_MODE_CURSOR = {
    "ORBIT": "SCROLL_XY",
    "DOLLY": "MOVE_Y",
    "TRACK": "SCROLL_XY",
    "ROLL": "SCROLL_X",
}


class _CamUtilsInternal(object):
    """Internal helpers for CamUtils."""

    @staticmethod
    def _resolve_cameras(camera):
        """Coerce ``camera`` (object / list / None) to a list of camera *objects*. ``None`` ->
        the scene's active (render) camera — Blender's closest analog to the viewport camera."""
        import bpy

        if not camera:
            cam = bpy.context.scene.camera
            return [cam] if cam else []
        return [
            o for o in ptk.make_iterable(camera) if getattr(o, "type", None) == "CAMERA"
        ]

    @staticmethod
    def _scene_bbox_corners():
        """The 8 world-space corners of the combined bbox of visible mesh objects (or all meshes)."""
        import bpy
        import blendertk as btk

        geo = btk.get_visible_geometry()
        if not geo:
            # Fall back to every mesh in the current scene (not bpy.data.objects — that would also
            # sweep in objects belonging to other scenes / unlinked orphans).
            geo = [o for o in bpy.context.scene.objects if o.type == "MESH"]
        return _CamUtilsInternal._object_bbox_corners(geo)

    @staticmethod
    def _active_view3d(space=None):
        """``(space, region_3d)`` of the 3D viewport to act on — the one in use
        (:meth:`CoreUtils.get_view3d_context`). Pass an explicit ``space`` to pin a
        specific viewport. ``(None, None)`` when there is no 3D view."""
        if space is None:
            view = CoreUtils.get_view3d_context()
            space = view and view["area"].spaces.active
        if space is None:
            return None, None
        return space, getattr(space, "region_3d", None)

    @staticmethod
    def _view_eye(rv3d):
        """``(eye, forward)`` in world space for the view ``rv3d`` currently shows.

        Built from ``view_location``/``view_rotation``/``view_distance`` (the state the viewport
        *stores*, and what the nav math here drives) — not ``view_matrix``, which is only refreshed
        at draw time. While locked to a camera those fields describe the last free view, so the
        scene camera's own transform is used instead.
        """
        import bpy
        from mathutils import Vector

        camera = bpy.context.scene.camera
        if rv3d.view_perspective == "CAMERA" and camera is not None:
            matrix = camera.matrix_world
            return matrix.translation.copy(), (
                matrix.to_quaternion() @ Vector((0.0, 0.0, -1.0))
            )
        forward = rv3d.view_rotation @ Vector((0.0, 0.0, -1.0))
        return rv3d.view_location - forward * rv3d.view_distance, forward

    @staticmethod
    def _object_bbox_corners(objects):
        """The 8 world-space corners of the combined bbox of ``objects`` (or None when empty)."""
        from mathutils import Vector
        import blendertk as btk

        boxes = [btk.get_world_bbox(o) for o in objects if hasattr(o, "matrix_world")]
        if not boxes:
            return None
        mn = Vector(tuple(min(b[0][i] for b in boxes) for i in range(3)))
        mx = Vector(tuple(max(b[1][i] for b in boxes) for i in range(3)))
        return [
            Vector((x, y, z))
            for x in (mn.x, mx.x)
            for y in (mn.y, mx.y)
            for z in (mn.z, mx.z)
        ]

    @staticmethod
    def _widened_clip(current_start, current_end, start_target, end_target):
        """``(start, end)`` widened to contain the targets, or None if they already do.

        The relative tolerance matters: clip planes are stored as 32-bit floats, so comparing a
        freshly computed double against the read-back value exactly would "change" them forever.
        """
        new_start = min(current_start, start_target)
        new_end = max(current_end, end_target)
        if ptk.are_similar(
            new_start, current_start, max(1e-6, abs(current_start) * 1e-5)
        ) and ptk.are_similar(new_end, current_end, max(1e-6, abs(current_end) * 1e-5)):
            return None
        return new_start, new_end

    @staticmethod
    def _resolve_clip(value, max_dist, *, near):
        """Resolve a near/far clip directive to a float (or ``None`` to leave unchanged).

        ``'reset'`` -> Blender default; ``'auto'`` -> from ``max_dist`` (far = dist*1.2, near =
        far/3000 floored at 0.1, matching mtk's Z-precision ratio); a number -> itself.
        """
        if value == "reset":
            return _NEAR_DEFAULT if near else _FAR_DEFAULT
        if value == "auto":
            if max_dist <= 0:
                return _NEAR_DEFAULT if near else _FAR_DEFAULT
            far = max_dist * 1.2
            return max(far / 3000.0, _NEAR_DEFAULT) if near else far
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
        return None

    @staticmethod
    def _orbit_rotation(view_rotation, dx, dy, sens=_ORBIT_SENS):
        """Turntable orbit (Maya Tumble): ``dx`` orbits around world-Z (azimuth), ``dy`` around the
        view's right axis (elevation). Returns the new view quaternion; the pivot (``view_location``)
        is unchanged, so the eye orbits around it."""
        from mathutils import Quaternion, Vector

        right = view_rotation @ Vector((1.0, 0.0, 0.0))
        azimuth = Quaternion((0.0, 0.0, 1.0), -dx * sens)
        elevation = Quaternion(
            right, dy * sens
        )  # +dy: drag up tilts the view up (Maya tumble feel)
        return azimuth @ elevation @ view_rotation

    @staticmethod
    def _roll_rotation(view_rotation, dx, sens=_ROLL_SENS):
        """Roll around the view (forward) axis — the interactive analog of Maya's discrete
        ``cmds.roll`` (Maya has no roll *tool*, so a drag roll is the natural interactive form)."""
        from mathutils import Quaternion, Vector

        forward = view_rotation @ Vector((0.0, 0.0, -1.0))
        return Quaternion(forward, dx * sens) @ view_rotation

    @staticmethod
    def _dolly_distance(view_distance, dy, sens=_DOLLY_SENS, min_dist=1e-4):
        """Dolly (Maya Dolly): drag up (``dy`` > 0) moves the eye toward the pivot (smaller
        ``view_distance``). Multiplicative so it feels constant at any zoom; floored so the eye never
        crosses the pivot."""
        return max(min_dist, view_distance * (1.0 - dy * sens))

    @staticmethod
    def _track_location(
        view_location, view_rotation, view_distance, dx, dy, sens=_TRACK_SENS
    ):
        """Track / pan (Maya Track): slide the pivot *opposite* the drag on the view's right/up axes,
        scaled by ``view_distance`` so the scene follows the cursor (grab-and-drag) on BOTH axes at any
        zoom. Returns the new pivot location. (Moving the pivot translates the whole camera rig, so
        ``-right``/``-up`` move the camera against the drag, shifting the scene *with* it.)"""
        from mathutils import Vector

        right = view_rotation @ Vector((1.0, 0.0, 0.0))
        up = view_rotation @ Vector((0.0, 1.0, 0.0))
        scale = sens * view_distance
        return view_location - right * (dx * scale) - up * (dy * scale)

    @staticmethod
    def _apply_view_nav(rv3d, mode, dx, dy):
        """Apply one mouse-delta step to a ``RegionView3D`` for the given nav ``mode``."""
        if mode == "ORBIT":
            rv3d.view_rotation = _CamUtilsInternal._orbit_rotation(
                rv3d.view_rotation, dx, dy
            )
        elif mode == "ROLL":
            rv3d.view_rotation = _CamUtilsInternal._roll_rotation(
                rv3d.view_rotation, dx
            )
        elif mode == "DOLLY":
            rv3d.view_distance = _CamUtilsInternal._dolly_distance(
                rv3d.view_distance, dy
            )
        elif mode == "TRACK":
            rv3d.view_location = _CamUtilsInternal._track_location(
                rv3d.view_location, rv3d.view_rotation, rv3d.view_distance, dx, dy
            )

    @staticmethod
    def _view_nav_invoke(op, context, event):
        rv3d = getattr(context, "region_data", None)
        if context.area is None or context.area.type != "VIEW_3D" or rv3d is None:
            op.report({"WARNING"}, "Viewport navigation requires a 3D viewport.")
            return {"CANCELLED"}
        op._rv3d = rv3d
        op._dragging = False
        op._last = (event.mouse_region_x, event.mouse_region_y)
        # Snapshot for Esc-cancel (copy — these are live references that mutate as we navigate).
        op._start = (
            rv3d.view_rotation.copy(),
            rv3d.view_location.copy(),
            rv3d.view_distance,
        )
        context.window.cursor_modal_set(_MODE_CURSOR.get(op.mode, "SCROLL_XY"))
        if context.workspace is not None:
            context.workspace.status_text_set(
                f"{op.mode.title()}  |  LMB-drag: navigate  |  RMB / Enter: finish  |  Esc: cancel"
            )
        context.window_manager.modal_handler_add(op)
        return {"RUNNING_MODAL"}

    @staticmethod
    def _view_nav_finish(op, context, result):
        if context.window is not None:
            context.window.cursor_modal_restore()
        if context.workspace is not None:
            context.workspace.status_text_set(None)
        if context.area is not None:
            context.area.tag_redraw()
        return result

    @staticmethod
    def _view_nav_modal(op, context, event):
        # Pass Maya-style Alt+drag native nav through untouched — consuming Alt breaks the
        # Industry-Compatible / emulated-3-button orbit/pan/dolly (see the modal-tool recipe).
        if event.alt:
            # Keep the drag anchor current while native nav owns the mouse:
            # without this, the first post-Alt MOUSEMOVE during an active drag
            # applies the whole Alt-period cursor travel as one large jump.
            op._last = (event.mouse_region_x, event.mouse_region_y)
            return {"PASS_THROUGH"}
        et, ev = event.type, event.value
        if et == "LEFTMOUSE":
            op._dragging = ev == "PRESS"
            op._last = (event.mouse_region_x, event.mouse_region_y)
            return {"RUNNING_MODAL"}
        if et == "MOUSEMOVE":
            if op._dragging:
                x, y = event.mouse_region_x, event.mouse_region_y
                _CamUtilsInternal._apply_view_nav(
                    op._rv3d, op.mode, x - op._last[0], y - op._last[1]
                )
                op._last = (x, y)
                if context.area is not None:
                    context.area.tag_redraw()
            return {"RUNNING_MODAL"}
        if et == "ESC" and ev == "PRESS":
            rot, loc, dist = op._start  # restore the view we snapshotted at invoke
            op._rv3d.view_rotation, op._rv3d.view_location, op._rv3d.view_distance = (
                rot,
                loc,
                dist,
            )
            return _CamUtilsInternal._view_nav_finish(op, context, {"CANCELLED"})
        if et in {"RIGHTMOUSE", "RET", "NUMPAD_ENTER"} and ev == "PRESS":
            return _CamUtilsInternal._view_nav_finish(op, context, {"FINISHED"})
        return {"RUNNING_MODAL"}

    @staticmethod
    def _ensure_view_nav_operator():
        """Register the modal nav operator once per process (idempotent)."""
        import bpy

        if hasattr(bpy.types, "BTK_OT_view_nav"):
            return

        class BTK_OT_view_nav(bpy.types.Operator):
            """Interactive Maya-style viewport navigation (Orbit / Dolly / Track / Roll)."""

            bl_idname = "btk.view_nav"
            bl_label = "Viewport Navigate"
            bl_options = {"REGISTER"}
            mode: bpy.props.EnumProperty(
                name="Mode",
                items=[
                    (m, m.title(), m.title())
                    for m in ("ORBIT", "DOLLY", "TRACK", "ROLL")
                ],
                default="ORBIT",
            )

            def invoke(self, context, event):
                return _CamUtilsInternal._view_nav_invoke(self, context, event)

            def modal(self, context, event):
                return _CamUtilsInternal._view_nav_modal(self, context, event)

        bpy.utils.register_class(BTK_OT_view_nav)


class CamUtils(_CamUtilsInternal):
    """Namespace mirror of mayatk's ``CamUtils`` (helper also exposed module-level)."""

    @staticmethod
    def adjust_camera_clipping(camera=None, near_clip=None, far_clip=None):
        """Adjust near/far clip planes of camera object(s) — mirror of ``mtk.adjust_camera_clipping``.

        ``camera=None`` targets the scene's active camera. ``near_clip``/``far_clip``: ``None``
        leaves unchanged, ``'auto'`` derives from the scene bbox vs. the camera position, ``'reset'``
        restores Blender defaults (0.1 / 1000.0), or pass a float.
        """
        cams = _CamUtilsInternal._resolve_cameras(camera)
        if not cams:
            return
        needs_auto = near_clip == "auto" or far_clip == "auto"
        corners = _CamUtilsInternal._scene_bbox_corners() if needs_auto else None
        for cam in cams:
            data = cam.data
            max_dist = 0.0
            if needs_auto and corners:
                cam_pos = cam.matrix_world.translation
                max_dist = max((c - cam_pos).length for c in corners)
            if near_clip is not None:
                val = _CamUtilsInternal._resolve_clip(near_clip, max_dist, near=True)
                if val is not None:
                    data.clip_start = val
            if far_clip is not None:
                val = _CamUtilsInternal._resolve_clip(far_clip, max_dist, near=False)
                if val is not None:
                    data.clip_end = val

    @staticmethod
    def stated(camera):
        """``{a property of the camera data *camera*, by its path: (the word ``UsdGeomCamera``
        has for it, what its number is times there)}`` of each that is that word's alone, an
        aperture in millimeters and a length in meters: what a rig graph calls it
        (``ptk.RigNode.STATED``), so that what drives it drives another app's. An aperture is
        no such number where the view is shifted, by a part of it."""
        import bpy

        from blendertk.core_utils.units import Units

        meters, image = Units.metres_per("internal"), bpy.context.scene.render
        held = {"lens": ("focalLength", 1.0), "dof.aperture_fstop": ("fStop", 1.0), "dof.focus_distance": ("focusDistance", meters)}
        held.update(clip_start=("clippingRange.x", meters), clip_end=("clippingRange.y", meters))
        if not (camera.shift_x or camera.shift_y):  # one fitted to the longer side stands with an upright image
            upright = camera.sensor_fit == "AUTO" and image.resolution_x * image.pixel_aspect_x < image.resolution_y * image.pixel_aspect_y
            wide, high = ("sensor_height", "sensor_width") if upright else ("sensor_width", "sensor_height")
            held.update({wide: ("horizontalAperture", 1.0), high: ("verticalAperture", 1.0)})
        if camera.type == "ORTHO":
            held["ortho_scale"] = "orthographicWidth", meters
        return held

    @staticmethod
    def get_view_state(space=None):
        """Snapshot the 3D viewport's placement and clipping, for a later restore.

        The counterpart of :meth:`set_view_state` — together they let a framing tool return the
        user to exactly the view they had before it moved them. Mirror of ``mtk.get_view_state``
        (Maya snapshots the camera transform; Blender the RegionView3D the viewport orbits with).

        Parameters:
            space: An explicit ``SpaceView3D``. None -> the active 3D viewport.

        Returns:
            dict or None: Opaque state, or None when there is no 3D viewport.
        """
        import bpy

        space, rv3d = _CamUtilsInternal._active_view3d(space)
        if rv3d is None:
            return None
        state = {
            "space": space,
            "view_location": rv3d.view_location.copy(),
            "view_rotation": rv3d.view_rotation.copy(),
            "view_distance": rv3d.view_distance,
            "view_perspective": rv3d.view_perspective,
            "clip_start": space.clip_start,
            "clip_end": space.clip_end,
        }
        # In camera view the *camera's* lens does the clipping, so fit_camera_clipping widens that
        # too — carry it in the snapshot or the widening would outlive the view it was made for.
        camera = bpy.context.scene.camera
        if camera is not None and camera.type == "CAMERA":
            state["camera"] = camera
            state["camera_clip_start"] = camera.data.clip_start
            state["camera_clip_end"] = camera.data.clip_end
        return state

    @staticmethod
    def set_view_state(state):
        """Restore a snapshot taken by :meth:`get_view_state`.

        Parameters:
            state (dict): A :meth:`get_view_state` result.

        Returns:
            bool: True when the view was restored (False if the viewport is gone).
        """
        if not state:
            return False
        space = state.get("space")
        try:  # the viewport may have been closed since the snapshot
            rv3d = getattr(space, "region_3d", None)
        except ReferenceError:
            return False
        if rv3d is None:
            return False
        rv3d.view_perspective = state["view_perspective"]
        rv3d.view_location = state["view_location"]
        rv3d.view_rotation = state["view_rotation"]
        rv3d.view_distance = state["view_distance"]
        space.clip_start = state["clip_start"]
        space.clip_end = state["clip_end"]

        camera = state.get("camera")
        if camera is not None:
            try:
                camera.data.clip_start = state["camera_clip_start"]
                camera.data.clip_end = state["camera_clip_end"]
            except ReferenceError:  # camera deleted since the snapshot
                pass
        return True

    @staticmethod
    def fit_camera_clipping(objects=None, space=None, buffer=0.25):
        """Widen the clip planes the view uses until ``objects`` can't be clipped by them.

        Where :meth:`adjust_camera_clipping` sets a *camera's* planes from the whole scene, this
        fits what the user is actually looking through — the viewport's own planes, or the scene
        camera's lens while the view is locked to it — to what is being framed, and only ever
        *widens*, so it is safe to call on every framing. Mirror of ``mtk.fit_camera_clipping``.

        Parameters:
            objects: What must stay unclipped. None -> the current selection, else visible geometry.
            space: An explicit ``SpaceView3D``. None -> the active 3D viewport.
            buffer (float): Slack either side, as a fraction of the objects' bounding-box diagonal —
                headroom to dolly / orbit around them before anything clips.

        Returns:
            tuple or None: The applied ``(start, end)``, or None when nothing needed changing (or no
            viewport / geometry resolved).
        """
        import bpy
        import blendertk as btk

        space, rv3d = _CamUtilsInternal._active_view3d(space)
        if rv3d is None:
            return None

        if objects is None:
            objects = btk.selected_objects() or btk.get_visible_geometry()
        corners = _CamUtilsInternal._object_bbox_corners(ptk.make_iterable(objects))
        if not corners:
            return None

        # Depth of every bbox corner along the view axis. Derived from view_location /
        # view_rotation / view_distance rather than rv3d.view_matrix: the matrix is only
        # recomputed at draw time, so right after a framing op (or a scripted view move) it is
        # still the *previous* view and the fit would be measured from the wrong eye.
        eye, forward = _CamUtilsInternal._view_eye(rv3d)
        depths = [(c - eye).dot(forward) for c in corners]
        diagonal = (corners[-1] - corners[0]).length
        # Slack scales with the objects' size, floored against how far away they are so a small
        # or degenerate selection still gets usable headroom at any zoom.
        pad = max(diagonal, max(depths) * 0.1, 1e-4) * buffer

        end_target = max(depths) + pad
        # Floor the near plane to keep depth-buffer precision usable even when the view sits inside
        # the bounding box (negative near depth).
        start_target = max(min(depths) - pad, end_target / 1e5, 1e-5)

        # Widen whichever surface actually clips, against ITS own current planes: locked to a
        # camera that is the lens, otherwise the viewport's own planes. (Measuring the camera
        # against the viewport's values would drag an unrelated default onto the lens.)
        camera = bpy.context.scene.camera if rv3d.view_perspective == "CAMERA" else None
        in_lens = camera is not None and camera.type == "CAMERA"
        target = camera.data if in_lens else space
        widened = _CamUtilsInternal._widened_clip(
            target.clip_start, target.clip_end, start_target, end_target
        )
        if widened is None:
            return None
        target.clip_start, target.clip_end = widened
        return widened

    @staticmethod
    def navigate_view(mode="ORBIT"):
        """Arm an interactive Maya-style viewport-navigation tool: **LMB-drag** to Orbit/Dolly/Track/
        Roll the 3D view — Blender's analog of Maya's ``setToolTo tumbleContext``/``dollyContext``/
        ``trackContext`` (and, for Roll, its discrete ``cmds.roll`` given as a drag for consistency).

        Deferred one timer tick so the Qt click that launched it unwinds first, then invoked
        ``INVOKE_DEFAULT`` under a VIEW_3D override (the Qt event-pump has no active viewport) — the
        proven pattern from ``target_weld``.

        Parameters:
            mode: ``"ORBIT"`` | ``"DOLLY"`` | ``"TRACK"`` | ``"ROLL"``.

        Returns:
            bool: True once the tool is scheduled.

        Raises:
            RuntimeError: in ``--background`` — a modal invoke there CANCELs silently, so refuse it
                deterministically instead.
        """
        import bpy

        from blendertk.core_utils._core_utils import CoreUtils

        _CamUtilsInternal._ensure_view_nav_operator()
        if bpy.app.background:
            raise RuntimeError(
                "Viewport navigation requires an interactive Blender session with a 3D viewport."
            )

        def _run():
            ctx = CoreUtils.get_view3d_context()
            if ctx and ctx.get("region"):
                with bpy.context.temp_override(**ctx):
                    bpy.ops.btk.view_nav("INVOKE_DEFAULT", mode=mode)
            return None  # one-shot

        bpy.app.timers.register(_run, first_interval=0.01)
        return True

    #: mayatk's view names -> ``view3d.view_axis`` types (``"side"`` is Maya's
    #: right view); :meth:`switch_viewport_camera` handles ``"persp"`` itself.
    _VIEW_AXES = {
        "top": "TOP",
        "bottom": "BOTTOM",
        "front": "FRONT",
        "back": "BACK",
        "side": "RIGHT",
        "right": "RIGHT",
        "left": "LEFT",
    }

    @staticmethod
    def get_cameras(default=False):
        """The names of the scene's camera objects: what a camera picker lists.
        Mirror of mayatk's ``CamUtils.get_cameras``, whose *default* asks for
        Maya's startup and view cameras instead: none here, a view is no camera."""
        import bpy

        if default:
            return []
        with CoreUtils.window_context_override():
            scene = bpy.context.scene
        return [o.name for o in scene.objects if o.type == "CAMERA"]

    #: The direction a capture looks from when no camera is named: front-right
    #: and above the objects, as Maya's default persp camera does (Z up here).
    CAPTURE_FROM = (1.0, -1.0, 0.75)

    @staticmethod
    def capture_view(
        objects: Optional[List[str]] = None,
        camera: Optional[str] = None,
        width: int = 960,
        height: int = 540,
    ) -> str:
        """An image of the scene: a Workbench render to a PNG in pythontk's
        temp root, with the scene left as it was (its camera, render settings
        and objects). It needs no viewport, so it works in ``--background``.
        Twin of mayatk's ``CamUtils.capture_view`` (a playblast there).

        A Workbench render, not ``PlayblastExporter``'s capture: that one is
        the OpenGL viewport render (``render.opengl``), which needs a
        viewport, and ``--background`` has none (CODE_STANDARD section 15).

        Parameters:
            objects: The objects to frame, by name (default: every visible
                mesh). Ignored with *camera*.
            camera: A camera object to look through, by name, instead of a
                view from the front-right above that frames *objects*.
            width: The image's width, in pixels.
            height: The image's height, in pixels.

        Returns:
            The PNG's path (the temp root sweeps it by age).

        Raises:
            ValueError: *camera* names no camera object, or *objects* a name no
                object has.
        """
        import math

        import bpy
        from mathutils import Vector

        scene = bpy.context.scene
        render = scene.render
        if camera is not None:
            shot = bpy.data.objects.get(camera)
            if shot is None or shot.type != "CAMERA":
                raise ValueError(f"No camera named {camera!r}.")
        targets = CoreUtils.get_objects(objects) if objects else None
        if objects and len(targets) != len(list(ptk.make_iterable(objects))):
            found = {o.name for o in targets}
            missing = [
                n
                for n in ptk.make_iterable(objects)
                if isinstance(n, str) and n not in found
            ]
            raise ValueError(f"No object named {', '.join(map(repr, missing))}.")
        path = ptk.TempArtifacts("view_capture", max_age_days=1).path(extension=".png")
        settings = render.image_settings
        saved = (
            scene.camera,
            render.engine,
            render.resolution_x,
            render.resolution_y,
            render.resolution_percentage,
            render.filepath,
            settings.file_format,
            settings.color_mode,
            settings.color_depth,
        )
        temp = None
        try:
            if camera is None:
                layer = CoreUtils.active_view_layer()  # the layer the operators act on
                if layer is not None:
                    layer.update()  # matrices current after a script moved things
                targets = targets or [
                    o
                    for o in scene.objects
                    if o.type == "MESH" and o.visible_get(view_layer=layer)
                ]
                corners = [
                    o.matrix_world @ Vector(c) for o in targets for c in o.bound_box
                ]
                if corners:
                    low = Vector(tuple(min(c[i] for c in corners) for i in range(3)))
                    high = Vector(tuple(max(c[i] for c in corners) for i in range(3)))
                    center = (low + high) / 2
                    radius = max(max((c - center).length for c in corners), 1e-3)
                else:
                    center, radius = Vector((0.0, 0.0, 0.0)), 1.0
                data = bpy.data.cameras.new("view_capture")
                temp = bpy.data.objects.new("view_capture", data)
                scene.collection.objects.link(temp)
                aspect = width / float(height)
                # The angle spans the image's longer side; the shorter one must hold the objects.
                half = math.tan(data.angle / 2)
                fov = 2 * math.atan(half / aspect if aspect >= 1 else half * aspect)
                distance = radius / math.sin(fov / 2) * 1.05
                facing = Vector(CamUtils.CAPTURE_FROM).normalized()
                temp.location = center + facing * distance
                temp.rotation_euler = (-facing).to_track_quat("-Z", "Y").to_euler()
                data.clip_start = max(distance - radius * 2, distance * 1e-3)
                data.clip_end = distance + radius * 2
                shot = temp
            scene.camera = shot
            render.engine = "BLENDER_WORKBENCH"
            render.resolution_x, render.resolution_y = int(width), int(height)
            render.resolution_percentage = 100
            render.image_settings.file_format = "PNG"
            render.filepath = path
            bpy.ops.render.render(write_still=True)
        finally:
            (
                scene.camera,
                render.engine,
                render.resolution_x,
                render.resolution_y,
                render.resolution_percentage,
                render.filepath,
                settings.file_format,
                settings.color_mode,
                settings.color_depth,
            ) = saved
            if temp is not None:
                data = temp.data
                bpy.data.objects.remove(temp, do_unlink=True)
                bpy.data.cameras.remove(data)
        return path

    @staticmethod
    @CoreUtils.undoable
    def create_camera(focal_length=35.0):
        """Add a camera at the 3D cursor with *focal_length* (mm), selected and
        active: Blender's Add > Camera. Mirror of mayatk's
        ``CamUtils.create_camera``. Object Mode first (the Add menu offers a
        camera only there). One undo step.

        Returns:
            The new camera object.

        Raises:
            RuntimeError: Blender refused to add it.
        """
        import bpy

        CoreUtils.ensure_object_mode()
        with CoreUtils.window_context_override():
            bpy.ops.object.camera_add()
        camera = CoreUtils.active_object()
        if camera is None or camera.type != "CAMERA":
            raise RuntimeError("Camera creation failed: the new object is not a camera.")
        camera.data.lens = float(focal_length)
        return camera

    @staticmethod
    @CoreUtils.undoable
    def look_through(camera, select=False):
        """Look through *camera*: make it the scene camera and put the 3D viewport
        in camera view, selecting it (and making it active) first when *select*.
        Mirror of mayatk's ``CamUtils.look_through`` (``lookThru``).

        Parameters:
            camera: A camera object, or its name.
            select (bool): Select it, replacing the selection, first.

        Returns:
            The camera object.

        Raises:
            ValueError: No such camera.
        """
        import bpy

        obj = bpy.data.objects.get(camera) if isinstance(camera, str) else camera
        if obj is None or getattr(obj, "type", None) != "CAMERA":
            raise ValueError(f"No camera named {getattr(camera, 'name', camera)!r}.")
        if select:
            CoreUtils.select([obj])
        with CoreUtils.window_context_override():
            bpy.context.scene.camera = obj
        ctx = CoreUtils.get_view3d_context()
        rv3d = getattr(ctx.get("region"), "data", None) if ctx else None
        if rv3d is not None:
            rv3d.view_perspective = "CAMERA"
            CoreUtils.tag_redraw("VIEW_3D")  # a write from the Qt pump repaints nothing
        return obj

    @staticmethod
    def switch_viewport_camera(camera_name):
        """Switch the 3D viewport to a standard view, by mayatk's names:
        ``"top"``, ``"bottom"``, ``"front"``, ``"back"``, ``"side"`` (Maya's right
        view; ``"right"`` too) and ``"left"`` align it (``view3d.view_axis``);
        ``"persp"`` leaves camera view, or orthographic, for perspective. Mirror
        of mayatk's ``CamUtils.switch_viewport_camera`` (Maya looks through a
        camera per view). Run under a VIEW_3D override: from the Qt pump the
        active area is not the viewport.

        Returns:
            str: *camera_name*, once switched.

        Raises:
            ValueError: An unknown view name.
            RuntimeError: No 3D viewport, or Blender refused the view.
        """
        import bpy

        axis = CamUtils._VIEW_AXES.get(camera_name)
        if axis is None and camera_name != "persp":
            raise ValueError(
                f"Unknown view {camera_name!r}: persp, "
                f"{', '.join(CamUtils._VIEW_AXES)}."
            )
        ctx = CoreUtils.get_view3d_context()
        if not ctx or not ctx.get("region"):
            raise RuntimeError("No 3D viewport available for view switching.")
        rv3d = ctx["region"].data
        with bpy.context.temp_override(**ctx):
            if axis is not None:
                bpy.ops.view3d.view_axis(type=axis)
            elif rv3d is not None and rv3d.view_perspective == "CAMERA":
                # Leave camera view: view_persportho only toggles PERSP <-> ORTHO.
                rv3d.view_perspective = "PERSP"
            elif rv3d is not None and rv3d.view_perspective == "ORTHO":
                bpy.ops.view3d.view_persportho()
        return camera_name

    @staticmethod
    def align_view_to_selection():
        """Look along the active element's normal (a face in Edit Mode) and frame
        the selection: Blender's Align View to Active, then View Selected. Mirror
        of mayatk's ``CamUtils.align_view_to_selection`` (``AlignCameraToPolygon``
        through an orthographic ``alignToPoly`` camera there).

        Returns:
            list: The selection it aligned to; ``[]`` with nothing selected.

        Raises:
            RuntimeError: No 3D viewport, or Blender refused the view.
        """
        import bpy

        selection = CoreUtils.selected_objects()
        if not selection:
            return []
        ctx = CoreUtils.get_view3d_context()
        if not ctx or not ctx.get("region"):
            raise RuntimeError("No 3D viewport available to align the view.")
        with bpy.context.temp_override(**ctx):
            bpy.ops.view3d.view_axis(type="TOP", align_active=True)
            bpy.ops.view3d.view_selected()
        return selection
