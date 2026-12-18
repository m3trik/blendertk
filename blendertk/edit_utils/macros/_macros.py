# !/usr/bin/python
# coding=utf-8
"""Hotkey macros — the Blender counterpart of ``mayatk.edit_utils.macros``.

Mirrors mayatk's macro system **name + behavior** so the same muscle memory transfers between
DCCs: a ``Macros`` class of ``m_*`` viewport/edit/selection/animation toggles, plus a
``MacroManager`` whose ``set_macros("m_name, key=1, cat=Display", ...)`` accepts the **identical
string spec** the Maya ``userSetup.py`` uses — only here it registers Blender **keymap items**
(bound to a single dispatcher operator) instead of Maya runtime commands.

Runtime-only macros: the ``m_*`` methods touch ``bpy.ops`` / keyconfigs, so they only do
anything inside a running Blender. ``Macros`` IS in ``DEFAULT_INCLUDE`` (so ``btk.Macros``
mirrors ``mtk.Macros``), so the ``bpy`` import is **guarded** (``bpy = None`` when absent) —
exactly like mayatk's ``macros`` guards ``maya.cmds`` — so resolving the package surface never
requires Blender (no module-level ``bpy`` use; the operator class is built inside
``_ensure_operator``). Bindings are applied from the active preset: tentacle's ``Tcl.build`` calls
``Macros.apply_saved_macros()`` on construction (the counterpart of Maya's
``userSetup.py`` applying the mayatk macros at startup).

    from blendertk.edit_utils import macros
    macros.Macros.set_macros("m_frame, key=f, cat=Display")
"""

import inspect
import os
from collections import defaultdict
from typing import Dict, List, Optional, Tuple

try:
    import bpy
except (
    ImportError
):  # surface must resolve headless (btk.Macros) — bpy used only at runtime
    bpy = None
import pythontk as ptk

from blendertk.edit_utils._edit_utils import EditUtils

# Viewport view-state snapshot/restore + clip fitting behind m_frame's step cycle.
from blendertk.cam_utils._cam_utils import CamUtils

# Read selection/active through the view-layer (window-independent): the macros run from the Qt
# event-pump timer context where bpy.context.selected_objects / active_object are empty (their
# screen-context requires bpy.context.window, which is None there). See _core_utils.selected_objects.
from blendertk.core_utils._core_utils import CoreUtils

# The topbar/statusbar driver behind m_toggle_panels' menu-bar half (Qt-free + bpy-deferred,
# so this stays a safe module-level import — ui_utils only reaches back into btk lazily).
from blendertk.ui_utils._ui_utils import UiUtils


# ====================================================================================
# Macro functions (Blender-idiomatic equivalents of the mayatk macros)
# ====================================================================================
class _ViewportMixin:
    """Shared viewport helpers."""

    @staticmethod
    def _find_view3d():
        """(window, area, space) of the **active** 3D viewport — the one the macro fired in
        (``context.area``, like Maya's focused panel) — else the first 3D viewport found, else
        (None, None, None). Headless-safe."""
        ctx = bpy.context
        area = getattr(ctx, "area", None)
        if area and area.type == "VIEW_3D":
            return ctx.window, area, area.spaces.active
        for win in ctx.window_manager.windows:
            for a in win.screen.areas:
                if a.type == "VIEW_3D":
                    return win, a, a.spaces.active
        return None, None, None

    @classmethod
    def _view3d(cls):
        """(area, space) of the active 3D viewport, or (None, None)."""
        _win, area, space = cls._find_view3d()
        return area, space

    @classmethod
    def _view3d_override(cls):
        """A ``temp_override`` targeting the active 3D viewport (window/area/region), or None."""
        win, area, _space = cls._find_view3d()
        if not area:
            return None
        region = next((r for r in area.regions if r.type == "WINDOW"), None)
        if not region:
            return None
        return bpy.context.temp_override(window=win, area=area, region=region)


class DisplayMacros(_ViewportMixin):
    """ """

    @classmethod
    def m_back_face_culling(cls):
        """Toggle Back-Face Culling in the viewport."""
        _area, space = cls._view3d()
        if space:
            space.shading.show_backface_culling = (
                not space.shading.show_backface_culling
            )

    @classmethod
    def m_isolate_selected(cls):
        """Isolate the current selection (toggle Local View)."""
        ov = cls._view3d_override()
        if ov is None:
            return
        with ov:
            bpy.ops.view3d.localview()

    @classmethod
    def m_wireframe(cls):
        """Cycle the wireframe-on-shaded overlay: Off -> Full -> Reduced (mirrors Maya's
        ``wireframeOnShadedActive`` none/full/reduced). Switching the actual shading mode is '4'
        (m_shading)."""
        _area, space = cls._view3d()
        if not space:
            return
        ov = space.overlay
        if not ov.show_wireframes:  # Off -> Full
            ov.show_wireframes = True
            ov.wireframe_threshold = 1.0
        elif ov.wireframe_threshold >= 1.0:  # Full -> Reduced
            ov.wireframe_threshold = 0.5
        else:  # Reduced -> Off
            ov.show_wireframes = False

    @classmethod
    def m_shading(cls):
        """Cycle viewport shading: Wireframe -> Solid -> Material Preview."""
        _area, space = cls._view3d()
        if not space:
            return
        order = ["WIREFRAME", "SOLID", "MATERIAL"]
        current = space.shading.type
        space.shading.type = (
            order[(order.index(current) + 1) % len(order)]
            if current in order
            else "SOLID"
        )

    @classmethod
    def m_lighting(cls):
        """Cycle Solid-mode viewport lighting Studio -> MatCap -> Flat (Maya's displayLights
        cycle). Lighting only applies in Solid, so switch to Solid first if in another mode
        (without resetting the light) rather than yanking the light state every press."""
        _area, space = cls._view3d()
        if not space:
            return
        if space.shading.type != "SOLID":
            space.shading.type = "SOLID"
            return
        order = ["STUDIO", "MATCAP", "FLAT"]
        current = space.shading.light
        space.shading.light = (
            order[(order.index(current) + 1) % len(order)]
            if current in order
            else "STUDIO"
        )

    # The viewport-background cycle, in display (sRGB) values — mtk's
    # ``DisplayMacros.BACKGROUND_CYCLE`` step for step, so the same key gives the same
    # look in both DCCs. Step 0's ``None`` means "whatever the app itself shows by
    # default" (Maya: its gradient; Blender: the user's theme background). A step's
    # color is one triple for a solid background, or a (top, bottom) pair of triples
    # for a gradient.
    BACKGROUND_CYCLE = (
        ("Theme", None),
        ("Gray Gradient", ((0.618, 0.618, 0.618), (0.052, 0.052, 0.052))),
        ("Black", (0.0, 0.0, 0.0)),
        ("Dark Gray", (0.36, 0.36, 0.36)),
        ("Mid Gray", (0.5, 0.5, 0.5)),
        ("Light Gray", (0.631, 0.631, 0.631)),
        ("White", (1.0, 1.0, 1.0)),
    )

    # A Blender viewport draws no gradient of its own: a draw handler before the
    # scene is painted over by the background, one at the far plane paints over the
    # grid (both measured, 5.1.2). The only gradient is the theme's 3D View
    # background, a saved preference, so a gradient step borrows it: the theme's own
    # (type, top, bottom) is kept here while a cycle gradient shows, and given back
    # when the cycle leaves it and from ``exit_pre``, which runs before Blender
    # autosaves its preferences on quit (measured). Writing it never marks the
    # preferences changed, so the borrow alone causes no save.
    _theme_stash = None
    # The factory 3D View background (Blender Dark, read from a fresh 5.1.2 config):
    # what the theme gets back when a cycle gradient shows with nothing kept, i.e.
    # when the preferences were saved by hand while it showed.
    FACTORY_THEME_BACKGROUND = ("SINGLE_COLOR", (61 / 255,) * 3, (48 / 255,) * 3)

    @staticmethod
    def _is_gradient(color) -> bool:
        """True for a :attr:`BACKGROUND_CYCLE` color that is a (top, bottom) pair of
        triples, False for one solid triple."""
        return len(color) == 2

    @staticmethod
    def _theme_gradients():
        import bpy

        return bpy.context.preferences.themes[0].view_3d.space.gradients

    @classmethod
    def _theme_step(cls, gradients):
        """Index of the cycle gradient the theme shows, or None for the user's own
        theme background. The theme stores 8-bit colors, so a match allows 1/255."""
        if gradients.background_type != "LINEAR":
            return None
        shown = tuple(gradients.high_gradient) + tuple(gradients.gradient)
        for i, (_, color) in enumerate(cls.BACKGROUND_CYCLE):
            if color is None or not cls._is_gradient(color):
                continue
            if all(abs(a - b) <= 1 / 255 for a, b in zip(color[0] + color[1], shown)):
                return i
        return None

    @staticmethod
    def _write_theme(gradients, background):
        """Write a (type, top, bottom) theme background, leaving the preferences'
        unsaved-changes flag as it was."""
        import bpy

        prefs = bpy.context.preferences
        dirty = prefs.is_dirty
        gradients.background_type, gradients.high_gradient, gradients.gradient = (
            background
        )
        prefs.is_dirty = dirty

    @classmethod
    def _borrow_theme(cls, top, bottom):
        """Show a cycle gradient through the theme, keeping the theme's own first.

        The kept background lives on :class:`DisplayMacros` itself, never on a
        subclass the call came through, so the ``exit_pre`` handler finds it.
        """
        import bpy

        gradients = cls._theme_gradients()
        if cls._theme_step(gradients) is None:
            DisplayMacros._theme_stash = (
                gradients.background_type,
                tuple(gradients.high_gradient),
                tuple(gradients.gradient),
            )
        guard = DisplayMacros._return_theme_on_exit
        if guard not in bpy.app.handlers.exit_pre:
            bpy.app.handlers.exit_pre.append(bpy.app.handlers.persistent(guard))
        cls._write_theme(gradients, ("LINEAR", top, bottom))

    @classmethod
    def _return_theme(cls):
        """Give the theme its own background back, if a cycle gradient borrowed it."""
        gradients = cls._theme_gradients()
        if cls._theme_step(gradients) is not None:
            cls._write_theme(
                gradients, DisplayMacros._theme_stash or cls.FACTORY_THEME_BACKGROUND
            )
        DisplayMacros._theme_stash = None

    @staticmethod
    def _return_theme_on_exit(_user_exit=True):
        """``exit_pre`` handler: the theme goes back before the preferences autosave."""
        DisplayMacros._return_theme()

    @staticmethod
    def _scene_linear(rgb):
        """A display (sRGB) triple as scene-linear — what ``background_color`` stores.

        ``View3DShading.background_color`` is an RNA ``COLOR`` (scene-linear) property,
        not ``COLOR_GAMMA``, so writing Maya's display values into it raw would show a
        markedly lighter gray than Maya does. Converted through Blender's own transform
        so the working color space is honored rather than assumed.
        """
        from mathutils import Color

        return tuple(Color(rgb).from_srgb_to_scene_linear())

    @staticmethod
    def _display_value(rgb):
        """Mean display (sRGB) value of a scene-linear triple — :meth:`_scene_linear`
        backwards, so a stored color can be matched against the cycle table."""
        from mathutils import Color

        srgb = Color(rgb[:3]).from_scene_linear_to_srgb()
        return sum(srgb) / 3.0

    @classmethod
    def _background_index(cls, shading) -> int:
        """Index into :attr:`BACKGROUND_CYCLE` of the background currently shown.

        The theme is step 0, the app default, unless it shows a cycle gradient (then
        that step); a world/HDRI background is step 0 too. A viewport color resolves
        to the nearest solid step by value, so a background set by something else
        (``btk.StyleSetter``, a hand-picked color) still lands on the cycle and the
        next press advances from there instead of restarting it.
        """
        if shading.background_type == "THEME":
            step = cls._theme_step(cls._theme_gradients())
            return 0 if step is None else step
        if shading.background_type != "VIEWPORT":
            return 0
        value = cls._display_value(shading.background_color)
        cycle = cls.BACKGROUND_CYCLE
        solid = [
            i
            for i, (_, c) in enumerate(cycle)
            if c is not None and not cls._is_gradient(c)
        ]
        return min(solid, key=lambda i: abs(sum(cycle[i][1]) / 3.0 - value))

    @classmethod
    def m_cycle_background(cls):
        """Cycle the viewport background: theme -> gray gradient -> black ->
        dark/mid/light gray -> white.

        Blender has no background cycle of its own; this is mayatk's — itself Maya's
        Alt+B cycle (gradient / black / 0.36 / 0.631) extended with a gray gradient, a
        value-neutral mid gray and a white backdrop for reading silhouettes — so the
        same chord gives the same look in both DCCs. Solid shading only: Material
        Preview and Rendered draw the world, which this deliberately leaves alone.

        The gray gradient is drawn by the theme (see :attr:`_theme_stash`), so like
        Maya's it shows in every viewport on the theme background; the theme's own
        background comes back when the cycle moves on, and before Blender quits.

        Returns:
            The label of the background that was applied, or ``""`` when there is no 3D
            viewport to apply it to.
        """
        area, space = cls._view3d()
        if not space:
            return ""

        shading = space.shading
        index = (cls._background_index(shading) + 1) % len(cls.BACKGROUND_CYCLE)
        label, color = cls.BACKGROUND_CYCLE[index]
        if color is not None and cls._is_gradient(color):
            cls._borrow_theme(*color)
            shading.background_type = "THEME"
        else:
            cls._return_theme()
            if color is None:
                shading.background_type = "THEME"
            else:
                shading.background_color = cls._scene_linear(color)
                shading.background_type = "VIEWPORT"
        if area:
            area.tag_redraw()
        return label

    @classmethod
    def m_grid(cls):
        """Toggle the floor grid (with its X/Y axis lines — together they ARE Blender's
        equivalent of Maya's single grid).

        Returns:
            The applied visibility, or None when there is no 3D viewport — this is what
            lets :meth:`m_grid_and_image_planes` follow the grid instead of re-deriving
            the state (and drifting from it).
        """
        _area, space = cls._view3d()
        if not space:
            return None
        new_state = not space.overlay.show_floor
        space.overlay.show_floor = new_state
        space.overlay.show_axis_x = new_state
        space.overlay.show_axis_y = new_state
        return new_state

    @classmethod
    def m_grid_and_image_planes(cls):
        """Toggle the floor grid and reference image-empties together (the grid leads)."""
        new_state = cls.m_grid()
        if new_state is None:  # no 3D viewport — nothing to follow
            return
        for obj in bpy.data.objects:
            if obj.type == "EMPTY" and obj.empty_display_type == "IMAGE":
                obj.hide_viewport = not new_state

    _DISPLAY_CYCLE = ["TEXTURED", "WIRE", "BOUNDS"]

    @classmethod
    def m_cycle_display_state(cls):
        """Cycle the selected objects' draw type: Textured -> Wireframe -> Bounds (driven by the
        first object). A reversible draw cycle rather than Maya's Visible/XRay/Templated/Hidden:
        actually hiding an object would drop it from the selection and break the cycle (use H/Alt-H
        to hide). All selected objects follow the first's next state."""
        sel = CoreUtils.selected_objects()
        if not sel:
            return
        cycle = cls._DISPLAY_CYCLE
        current = sel[0].display_type
        nxt = (
            cycle[(cycle.index(current) + 1) % len(cycle)]
            if current in cycle
            else cycle[1]
        )
        for o in sel:
            o.display_type = nxt

    @classmethod
    def m_smooth_preview(cls):
        """Toggle a live Subdivision-Surface preview on the selected meshes."""
        objs = [o for o in CoreUtils.selected_objects() if o.type == "MESH"]
        if not objs:
            return
        has_subsurf = any(
            m.type == "SUBSURF" and m.show_viewport for m in objs[0].modifiers
        )
        if has_subsurf:
            for o in objs:
                for m in [m for m in o.modifiers if m.type == "SUBSURF"]:
                    o.modifiers.remove(m)
        else:
            EditUtils.set_subdivision(objs, viewport_levels=1)

    FRAME_STEP_TIMEOUT = 2.0  # seconds a deeper framing step stays reachable

    @classmethod
    def m_frame(cls, steps: int = 2, adjust_clipping: bool = True) -> None:
        """Frame the selection at the ideal working distance; press again to step in.

        The first press frames the selection the way you'd want it to work on it (components while
        in Edit Mode); with nothing selected it frames the whole scene. Each further press within
        ``FRAME_STEP_TIMEOUT`` seconds steps *into* the selection, and the press after the last step
        returns the view exactly where it started.

        Pausing forgets the cycle: after the timer lapses the next press simply frames again — the
        key behaves like a plain frame key however long you've worked, and never teleports you back
        to a view you left minutes ago (that "back" step is only ever the last press of a rapid
        cycle). Selecting something else restarts the cycle instead of stepping deeper.

        Parameters:
            steps (int): Framing steps before the cycle returns home, i.e. the toggle has
                ``steps + 1`` states. ``1`` gives frame / restore; the default ``2`` adds a closer
                step.
            adjust_clipping (bool): Widen the viewport's clip planes as needed so the framed
                selection is never drawn clipped (with slack to orbit and pan around it). The
                original planes come back with the view on the final press.
        """
        _win, _area, space = cls._find_view3d()
        ov = cls._view3d_override()  # None when there is no viewport / no WINDOW region
        if space is None or ov is None:
            return

        objects = CoreUtils.selected_objects()
        active = CoreUtils.active_object()
        in_edit = active is not None and active.mode == "EDIT"
        framing_selection = bool(objects) or in_edit

        toggle = ptk.StepToggle.get("btk_m_frame")
        # A cheap selection signature: framing something else restarts the cycle rather than
        # stepping deeper into what the user just left.
        context = (
            in_edit,
            len(objects),
            objects[0].name if objects else "",
            active.name if active is not None else "",
        )
        state = toggle.advance(
            steps=steps,
            context=context,
            timeout=cls.FRAME_STEP_TIMEOUT,
            stale="restart",  # a stale press frames again, it never restores
        )

        if state == 0:  # cycle complete -> back where the user started
            CamUtils.set_view_state(toggle.payload)
            toggle.payload = None
            return

        if toggle.began_cycle:  # remember the view to come back to
            toggle.payload = CamUtils.get_view_state(space)

        # Suppress smooth view for the framing op: it animates the view over the following
        # ~200 ms, so the step dolly below would read (and then fight) a half-way distance.
        prefs = bpy.context.preferences
        smooth_view, was_dirty = prefs.view.smooth_view, prefs.is_dirty
        prefs.view.smooth_view = 0
        try:
            with ov:
                if framing_selection:
                    bpy.ops.view3d.view_selected()
                else:
                    bpy.ops.view3d.view_all()
        finally:
            prefs.view.smooth_view = smooth_view
            try:  # don't leave the prefs flagged for auto-save over a transient tweak
                prefs.is_dirty = was_dirty
            except AttributeError:
                pass

        # The framing op lands on the ideal distance (mayatk's per-element fit factor); the step
        # ramp then dollies in — the first step is the ideal itself, each further one closer.
        rv3d = getattr(space, "region_3d", None)
        scale = ptk.StepToggle.scales(steps)[state - 1]
        if rv3d is not None and scale != 1.0:
            rv3d.view_distance = max(rv3d.view_distance / scale, 1e-4)

        if adjust_clipping:
            CamUtils.fit_camera_clipping(objects or None, space=space)


class EditMacros(_ViewportMixin):
    """ """

    @staticmethod
    def m_multi_component():
        """Multi-component selection — enable vertex+edge+face select together (edit mode)."""
        obj = CoreUtils.active_object()
        if obj and obj.type == "MESH" and obj.mode == "EDIT":
            bpy.context.tool_settings.mesh_select_mode = (True, True, True)

    @classmethod
    def m_paste_and_rename(cls):
        """Paste objects (Blender's paste adds no 'pasted__' prefix, so no rename needed)."""
        ov = cls._view3d_override()
        if ov is None:
            return
        with ov:
            bpy.ops.view3d.pastebuffer()

    @staticmethod
    def m_merge_vertices(tolerance=0.0001):
        """Merge vertices by distance — on the active mesh in Edit Mode, or across every selected
        mesh in Object Mode (mirrors Maya's component- and object-mode merge): the hotkey
        for ``EditUtils.merge_vertices``."""
        EditUtils.merge_vertices(None, tolerance=tolerance)

    @staticmethod
    def m_group():
        """Group the selected objects under an Empty at the selection's center, keeping their
        world transforms (Maya's group + center-pivot)."""
        sel = CoreUtils.selected_objects()
        if not sel:
            return
        EditUtils._group_under_empty(sel, "group", center=True)

    @staticmethod
    def m_ungroup():
        """Ungroup the selected group Empties — children keep their world transforms
        (Maya's ungroup). The inverse of `m_group`; non-Empty selections are skipped."""
        return EditUtils.ungroup_objects()


class SelectionMacros:
    """ """

    @staticmethod
    def m_object_selection():
        """Object selection mask — leave edit mode (object mode)."""
        obj = CoreUtils.active_object()
        if obj and obj.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")

    @staticmethod
    def _enter_edit_mesh_mode(select_mode):
        obj = CoreUtils.active_object()
        if not (obj and obj.type == "MESH"):
            return False
        if obj.mode != "EDIT":
            bpy.ops.object.mode_set(mode="EDIT")
        bpy.context.tool_settings.mesh_select_mode = select_mode
        return True

    @classmethod
    def m_vertex_selection(cls):
        """Vertex selection mask (edit mode)."""
        cls._enter_edit_mesh_mode((True, False, False))

    @classmethod
    def m_edge_selection(cls):
        """Edge selection mask (edit mode)."""
        cls._enter_edit_mesh_mode((False, True, False))

    @classmethod
    def m_face_selection(cls):
        """Face selection mask (edit mode)."""
        cls._enter_edit_mesh_mode((False, False, True))

    @staticmethod
    def m_invert_selection():
        """Invert the current selection (component-aware)."""
        obj = CoreUtils.active_object()
        if obj and obj.type == "MESH" and obj.mode == "EDIT":
            bpy.ops.mesh.select_all(action="INVERT")
        else:
            bpy.ops.object.select_all(action="INVERT")

    @staticmethod
    def m_toggle_UV_select_type():
        """Toggle UV select mode between Vertex and Face (Blender's ``uv_select_mode`` enum is
        VERTEX/EDGE/FACE — there is no Maya-style UV-shell mode; Face is the closest 'whole
        element' analog)."""
        ts = bpy.context.scene.tool_settings
        ts.uv_select_mode = "FACE" if ts.uv_select_mode != "FACE" else "VERTEX"


class UiMacros(_ViewportMixin):
    """ """

    @classmethod
    def m_toggle_panels(cls, toggle_menu: bool = True, toggle_panels: bool = True):
        """Toggle the main window's bars (topbar + statusbar) and the 3D viewport's header,
        tool, and side (N) regions together — the Blender mirror of mayatk's "toolbars and
        menu bar in sync".

        Maya's counterpart both toggles its main **menu bar** and reads it as the shared state;
        Blender's topbar is that bar's analog, so it leads here too (via
        :func:`~blendertk.ui_utils._ui_utils.toggle_window_bars`, whose return value IS the
        applied state) and the viewport regions follow it. Bars hidden independently of the
        macro are therefore absorbed on the next press rather than fought.

        The topbar is a *global area* with no RNA presence, drivable only where a window and a
        tiled layout exist — headless and in fullscreen-area mode (which owns the bars itself)
        it sits out and the regions lead themselves, as they did before the bars were wired in.
        ``toggle_menu`` covers the bars, ``toggle_panels`` the viewport regions.
        """
        new_state = UiUtils.toggle_window_bars() if toggle_menu else None
        if not toggle_panels:
            return
        # Resolve the viewport AFTER the bars: their round-trip rebuilds the screen, which
        # leaves an earlier ``space`` reference stale — writes through it silently go nowhere.
        _area, space = cls._view3d()
        if not space:
            return
        if new_state is None:  # bars not drivable — regions fall back to leading
            new_state = not space.show_region_header
        # Assigned bare, NOT under cls._view3d_override(): the show_region_* setters silently
        # no-op inside a temp_override on 5.1 (measured — the value reads back unchanged from
        # within the override), so wrapping them would quietly stop the macro working. Bare,
        # they fire ED_area_init, which dereferences the context window — with none that is a
        # hard crash (QtDock._apply_area_header documents it), and a crash costs the user their
        # unsaved scene, so sit out instead. A keymap-invoked macro always has one.
        if bpy.context.window is None:
            return
        space.show_region_header = new_state
        space.show_region_toolbar = new_state
        space.show_region_ui = new_state


class AnimationMacros:
    """ """

    _CHANNELS = ("location", "rotation_euler", "scale")

    @classmethod
    def m_set_selected_keys(cls):
        """Set keys on the selected objects' transform channels at the current frame."""
        for obj in CoreUtils.selected_objects():
            for path in cls._CHANNELS:
                obj.keyframe_insert(data_path=path)

    @classmethod
    def m_unset_selected_keys(cls):
        """Remove keys on the selected objects' transform channels at the current frame."""
        for obj in CoreUtils.selected_objects():
            for path in cls._CHANNELS:
                try:
                    obj.keyframe_delete(data_path=path)
                except RuntimeError:
                    pass  # no key on this channel at the current frame


# ====================================================================================
# Macro manager — parses the Maya-format spec and registers Blender keymap items
# ====================================================================================
class MacroManager:
    """Register ``m_*`` macros to Blender hotkeys from the same string spec Maya uses.

    Also the management API behind the unified shortcut editor
    (:meth:`Macros.show_editor`; the bespoke ``macro_manager`` panel was
    retired) — mirror of mayatk's ``MacroManager`` management surface
    (:meth:`list_available_macros`, :meth:`macro_category`,
    :meth:`get_current_bindings`, preset persistence, …), fully usable
    without any UI, same as upstream.

    Divergence from mayatk (by design): Maya's ``cmds.runTimeCommand`` /
    ``cmds.hotkey`` is a DCC-side registry that Maya itself persists across
    sessions, so :meth:`get_current_bindings` reads it live. Blender's addon
    keyconfig is **process-lifetime only** — it is wiped on restart and rebuilt
    by ``tentacle_startup.py`` calling :meth:`set_macros` again (see the module
    docstring), so here "live" bindings are read back from :attr:`_KEYMAPS`,
    the bookkeeping list every :meth:`set_macro` call populates, rather than by
    re-querying a DCC-side registry. Likewise a Blender keymap item has no
    first-class ``category`` slot the way ``runTimeCommand`` does, so
    :class:`BTK_OT_macro` carries a second ``category`` ``StringProperty`` as a
    pure data carrier (never read by :meth:`BTK_OT_macro.execute`) — the direct
    analog of Maya's runtime-command category attribute.
    """

    _KEYMAPS = []  # (keymap, keymap_item) pairs we added, for clean removal

    MACRO_PREFIX = "m_"
    PRESET_NAME = "macro_manager"
    PRESET_PACKAGE = "blendertk"
    DEFAULT_PRESET = "default"

    # Source tokens that should keep a fixed casing in the humanized label
    # (e.g. ``m_toggle_UV_select_type`` -> "Toggle UV Select Type"). Tokens
    # already upper-case in the method name (``UV``) are preserved as-is.
    _LABEL_ACRONYMS = {"uv": "UV", "uvs": "UVs", "id": "ID", "ui": "UI", "3d": "3D"}

    # Modifier-order + Qt-modifier-name mapping are the ecosystem's shared, DCC-agnostic
    # hotkey-token convention (mirrored by mayatk's own macros.py) -- sourced from
    # ``ptk.HotkeyUtils`` (the SSoT) rather than duplicated here, so a fix to the
    # conversion logic (e.g. the meta/cmd modifier mapping) can't drift between copies.
    _MOD_ORDER = ptk.HotkeyUtils.MOD_ORDER
    _QT_MOD_MAP = ptk.HotkeyUtils.QT_MOD_MAP

    # Maya key token -> Blender keymap ``type`` enum.
    _DIGITS = {
        "0": "ZERO",
        "1": "ONE",
        "2": "TWO",
        "3": "THREE",
        "4": "FOUR",
        "5": "FIVE",
        "6": "SIX",
        "7": "SEVEN",
        "8": "EIGHT",
        "9": "NINE",
    }
    _SPECIAL = {
        "up": "UP_ARROW",
        "down": "DOWN_ARROW",
        "left": "LEFT_ARROW",
        "right": "RIGHT_ARROW",
        "home": "HOME",
        "end": "END",
        "page_up": "PAGE_UP",
        "page_down": "PAGE_DOWN",
        "insert": "INSERT",
        "return": "RET",
        "enter": "RET",
        "space": "SPACE",
        "tab": "TAB",
        "delete": "DEL",
        "backspace": "BACK_SPACE",
    }
    # Reverse of the above — Blender keymap ``type`` -> Maya-style key token —
    # used to read a live keymap item back into a "ctl+sht+i"-style string.
    _REV_DIGITS = {v: k for k, v in _DIGITS.items()}
    _REV_SPECIAL = {v: k for k, v in _SPECIAL.items()}
    # Maya modifier token -> keymap_items.new kwarg.
    _MODIFIERS = {"ctl": "ctrl", "alt": "alt", "sht": "shift"}

    # Keymaps each macro is bound into. The generic ``3D View`` (space) keymap is evaluated
    # *after* the mode keymaps, so a default bound in ``Object Mode`` / ``Mesh`` (e.g. ``1``,
    # ``f``, ``ctl+m``, ``g``) shadows a ``3D View`` item — the macro would never fire. Adding the
    # item to those mode keymaps in the **addon** keyconfig overrides the default for that key
    # (addon items win over the default config for the same keymap). ``3D View`` is kept so the
    # macro also covers other modes and beats the global ``Screen`` keymap.
    _KEYMAP_TARGETS = (
        ("3D View", "VIEW_3D"),
        ("Object Mode", "EMPTY"),
        ("Mesh", "EMPTY"),
    )

    @classmethod
    def set_macros(cls, *args):
        """Register a macro per spec string (``"m_name, key=1, cat=Display"``). Idempotent —
        existing macro keymaps are cleared first so a Reload Scripts doesn't duplicate them."""
        cls.remove_macros()
        cls._ensure_operator()
        for spec in args:
            cls.call_with_input(cls.set_macro, spec)

    @staticmethod
    def call_with_input(func, input_string):
        """Parse ``"arg, key=val, ..."`` into positional/keyword args and call ``func``."""
        args, kwargs = [], {}
        for token in input_string.split(","):
            try:
                key, value = token.split("=")
                kwargs[key.strip()] = value.strip()
            except ValueError:
                args.append(token.strip())
        return func(*args, **kwargs)

    @classmethod
    def _blender_key(cls, token):
        """Translate a single Maya key token to a Blender keymap ``type``."""
        token = token.strip()
        if token in cls._DIGITS:
            return cls._DIGITS[token]
        low = token.lower()
        if low in cls._SPECIAL:
            return cls._SPECIAL[low]
        return token.upper()  # 'f' -> 'F', 'q' -> 'Q', 'F1' -> 'F1'

    @classmethod
    def set_macro(cls, name, key=None, cat=None, ann=None):
        """Bind macro ``name`` to ``key`` (e.g. ``"ctl+sht+i"``) across the target keymaps so it
        overrides the mode-specific defaults that would otherwise shadow it. ``cat`` is stashed on
        the keymap item's own ``category`` property (see the class docstring) so it round-trips
        through :meth:`get_current_bindings` without a separate side-store.

        Idempotent per-macro: any keymap item(s) already registered for ``name`` are cleared
        first (mirrors mayatk's ``set_macro`` ``delete_existing=True`` guard), so re-binding the
        same macro — to the same chord or a different one — can never duplicate or leave a ghost
        keymap item behind."""
        if not key or not hasattr(Macros, name):
            return
        # The keymap items below target the ``btk.macro`` operator — if it was
        # never registered they exist but do NOTHING on keypress. ``set_macros``
        # registers it, but the preset path (``apply_bindings`` → here) doesn't
        # go through ``set_macros``, so ensure it per-call (idempotent).
        cls._ensure_operator()
        cls.clear_hotkey(name)
        ctl, alt, sht, key_token = cls._parse_key(key)
        mods = {"ctrl": ctl, "alt": alt, "shift": sht}
        key_type = cls._blender_key(key_token)

        kc = bpy.context.window_manager.keyconfigs.addon
        if kc is None:  # headless / no addon keyconfig
            return
        for km_name, space in cls._KEYMAP_TARGETS:
            km = kc.keymaps.new(name=km_name, space_type=space)
            kmi = km.keymap_items.new("btk.macro", type=key_type, value="PRESS", **mods)
            kmi.properties.macro = name
            kmi.properties.category = cat or ""
            cls._KEYMAPS.append((km, kmi))

    @classmethod
    def remove_macros(cls):
        """Remove every keymap item this manager added (clean teardown / reload)."""
        for km, kmi in cls._KEYMAPS:
            try:
                km.keymap_items.remove(kmi)
            except (RuntimeError, ReferenceError):
                pass
        cls._KEYMAPS.clear()

    # ------------------------------------------------------------------
    # Management API (UI-agnostic — fully functional without the panel)
    # ------------------------------------------------------------------
    # Mirror of mayatk's ``MacroManager`` management surface: the single source of
    # truth for discovering, querying, applying, clearing, and persisting macro
    # bindings. Both the unified shortcut editor (``Macros.show_editor``) and
    # tentacle's launch path (``Tcl.build`` applies the active preset
    # on construction) are thin consumers; nothing here imports Qt. A *binding* is a
    # ``{"key": <maya-style token>, "cat": <category>}`` dict; a *binding set* maps
    # macro name -> binding and is exactly what a preset file stores.

    @classmethod
    def list_available_macros(cls) -> Dict[str, str]:
        """Discover every ``m_*`` macro callable, mapped to its annotation.

        Returns:
            ``{macro_name: first_docstring_line}`` sorted by name. Pure class
            introspection (no ``bpy``), so the panel can populate its table
            without a live Blender.
        """
        macros = {}
        for name in dir(cls):
            if not name.startswith(cls.MACRO_PREFIX):
                continue
            try:
                attr = inspect.getattr_static(cls, name)
            except AttributeError:
                continue
            func = (
                attr.__func__ if isinstance(attr, (staticmethod, classmethod)) else attr
            )
            if not callable(func):
                continue
            doc = (getattr(func, "__doc__", "") or "").strip()
            macros[name] = doc.split("\n")[0].strip() if doc else ""
        return dict(sorted(macros.items()))

    @classmethod
    def macro_label(cls, name: str) -> str:
        """Humanize a macro name for display, e.g. ``m_back_face_culling`` ->
        "Back Face Culling" (acronyms like ``UV`` / ``ID`` are preserved)."""
        return ptk.HotkeyUtils.humanize_label(
            name, prefix=cls.MACRO_PREFIX, acronyms=cls._LABEL_ACRONYMS
        )

    @classmethod
    def macro_category(cls, name: str) -> str:
        """Default category for a macro, derived from the ``*Macros`` mixin that
        defines it (e.g. a method on :class:`DisplayMacros` -> ``"Display"``).

        The defining mixin is the single source of truth for a macro's category,
        so every discoverable macro has a sensible default with no per-macro
        annotation to maintain. Returns ``""`` when *name* isn't defined on a
        ``*Macros`` mixin.
        """
        for klass in cls.__mro__:
            kname = klass.__name__
            if kname.endswith("Macros") and kname != "Macros" and name in vars(klass):
                stem = kname[: -len("Macros")]
                return cls._LABEL_ACRONYMS.get(stem.lower(), stem)
        return ""

    @classmethod
    def list_categories(cls) -> List[str]:
        """Sorted distinct default categories across all discoverable macros.

        Derived from the ``*Macros`` mixins (via :meth:`macro_category`) so the
        category set never drifts from the code organization — adding a new
        ``<Domain>Macros`` mixin contributes its category automatically.
        """
        cats = {cls.macro_category(name) for name in cls.list_available_macros()}
        cats.discard("")
        return sorted(cats)

    @classmethod
    def macro_help(cls, name: str) -> str:
        """Return a macro's full (dedented) docstring — the single source of
        truth for its UI tooltip. Empty string when the macro has no docstring."""
        try:
            attr = inspect.getattr_static(cls, name)
        except AttributeError:
            return ""
        func = attr.__func__ if isinstance(attr, (staticmethod, classmethod)) else attr
        return (inspect.getdoc(func) or "").strip()

    @classmethod
    def _live_keymap_bindings(cls) -> Dict[str, dict]:
        """``{macro_name: {"key", "cat"}}`` read back from :attr:`_KEYMAPS` — the
        keymap items THIS session has actually registered (see the class
        docstring for why that, not a DCC-side registry, is "live" here)."""
        bindings = {}
        for km, kmi in cls._KEYMAPS:
            try:
                name = kmi.properties.macro
            except ReferenceError:
                continue
            if not name or name in bindings:
                continue  # a macro is bound identically into every target keymap
            mods = []
            if kmi.ctrl:
                mods.append("ctl")
            if kmi.alt:
                mods.append("alt")
            if kmi.shift:
                mods.append("sht")
            token = cls._REV_DIGITS.get(kmi.type) or cls._REV_SPECIAL.get(kmi.type)
            if token is None:
                token = kmi.type.lower() if len(kmi.type) == 1 else kmi.type
            cat = getattr(kmi.properties, "category", "") or ""
            bindings[name] = {"key": "+".join(mods + [token]), "cat": cat}
        return bindings

    @classmethod
    def get_current_bindings(cls) -> Dict[str, dict]:
        """Return the *live* key + category for every available macro.

        Unbound macros report an empty ``key``; ``cat`` falls back to the
        mixin-derived default (:meth:`macro_category`) so it is never empty.
        """
        live = cls._live_keymap_bindings()
        bindings = {}
        for name in cls.list_available_macros():
            spec = live.get(name, {})
            bindings[name] = {
                "key": spec.get("key", ""),
                "cat": spec.get("cat") or cls.macro_category(name),
            }
        return bindings

    @classmethod
    def apply_bindings(cls, bindings: Dict[str, dict]) -> None:
        """Apply a binding set ``{name: {"key", "cat"}}``.

        An entry with a falsy ``key`` clears that macro's hotkey instead of
        setting one. :meth:`set_macro` remains the single low-level applier.
        Resilient per entry (mirrors mayatk) — one bad chord logs and
        continues rather than aborting the rest of the preset.
        """
        for name, spec in (bindings or {}).items():
            if not isinstance(spec, dict):
                continue
            key = spec.get("key")
            cat = spec.get("cat")
            try:
                if not key:
                    cls.clear_hotkey(name)
                    continue
                cls.set_macro(name, key=key, cat=cat)
            except Exception as error:  # one bad chord must not abort the set
                print(f"# Error: {__file__}: apply_bindings({name}): {error} #")

    @classmethod
    def clear_hotkey(cls, name: str, key: Optional[str] = None) -> None:
        """Unbind ``name``'s hotkey across every keymap it was registered into
        (``key`` is accepted for signature parity with mayatk but unused —
        Blender's keymap items are found and removed by macro name, not key)."""
        keep = []
        for km, kmi in cls._KEYMAPS:
            try:
                match = kmi.properties.macro == name
            except ReferenceError:
                continue
            if match:
                try:
                    km.keymap_items.remove(kmi)
                except (RuntimeError, ReferenceError):
                    pass
            else:
                keep.append((km, kmi))
        cls._KEYMAPS = keep

    @classmethod
    def find_conflicts(cls, bindings: Dict[str, dict]) -> Dict[str, List[str]]:
        """Return ``{normalized_key: [macro, ...]}`` for keys bound more than once."""
        by_key = defaultdict(list)
        for name, spec in (bindings or {}).items():
            key = spec.get("key") if isinstance(spec, dict) else None
            if key:
                by_key[cls._normalize_key(key)].append(name)
        return {k: v for k, v in by_key.items() if len(v) > 1}

    # --- key-format helpers (pure string, bpy-free -- delegate to the shared,
    # DCC-agnostic ptk.HotkeyUtils SSoT rather than reimplementing) -------

    @staticmethod
    def _parse_key(key: str) -> Tuple[bool, bool, bool, str]:
        """Split a Maya-style key token into ``(ctl, alt, sht, key)``.

        Modifiers (``ctl``/``alt``/``sht``) are matched case-insensitively; the
        remaining token is the key itself (e.g. ``"i"``, ``"F3"``).
        """
        return ptk.HotkeyUtils.parse_key(key)

    @classmethod
    def _normalize_key(cls, key: str) -> str:
        """Canonical form of a key token (sorted modifiers, key folded through the
        same case-normalization :meth:`_blender_key` applies at registration).

        Folding through :meth:`_blender_key` (rather than only lowercasing
        single-character tokens) keeps this comparison in lockstep with what
        actually collides in the Blender keymap: two tokens that differ only in
        case — including multi-character ones like ``"f3"``/``"F3"`` or
        ``"up"``/``"UP"`` — resolve to the identical Blender ``type`` enum at
        registration, so they must also normalize identically here or
        :meth:`find_conflicts` misses a real hotkey collision."""
        ctl, alt, sht, k = cls._parse_key(key)
        present = {"ctl": ctl, "alt": alt, "sht": sht}
        mods = [m for m in cls._MOD_ORDER if present[m]]
        k = cls._blender_key(k).lower() if k else k
        return "+".join(mods + [k])

    @classmethod
    def qt_sequence_to_maya_key(cls, sequence: str) -> str:
        """Convert a Qt key-sequence string (``"Ctrl+Shift+I"``) to the
        Maya-style token :meth:`set_macro` accepts.

        Returns ``""`` when *sequence* carries no non-modifier key.
        """
        return ptk.HotkeyUtils.qt_sequence_to_key(sequence)

    @classmethod
    def maya_key_to_qt_sequence(cls, key: str) -> str:
        """Convert a Maya-style key token (``"ctl+sht+i"``) to a Qt key-sequence
        string for display (``"Ctrl+Shift+I"``)."""
        return ptk.HotkeyUtils.key_to_qt_sequence(key)

    # --- preset persistence (PresetStore-backed, bpy-free) -------------

    @classmethod
    def _builtin_presets_dir(cls) -> str:
        """The shipped read-only preset tier — single source for both the
        headless :meth:`_preset_store` and the editor's preset row."""
        return os.path.join(os.path.dirname(__file__), "presets")

    @classmethod
    def _preset_store(cls) -> ptk.PresetStore:
        """Two-tier store: shipped ``presets/`` + a writable user tier.

        Resolves to the same files the Macro Manager editor's
        ``uitk.PresetManager`` uses (relative
        ``preset_dir="blendertk/macro_manager"``), so headless and
        editor-driven usage share one source of truth.
        """
        return ptk.PresetStore(
            cls.PRESET_NAME,
            package=cls.PRESET_PACKAGE,
            builtin_dir=cls._builtin_presets_dir(),
        )

    @classmethod
    def list_presets(cls) -> List[str]:
        """Return all preset names (built-in + user, user shadows built-in)."""
        return cls._preset_store().list()

    @classmethod
    def load_preset(cls, name: str) -> Dict[str, dict]:
        """Return the binding set stored under *name* (``_meta`` stripped)."""
        data = cls._preset_store().load(name)
        return {k: v for k, v in data.items() if k != "_meta"}

    @classmethod
    def save_preset(cls, name: str, bindings: Optional[Dict[str, dict]] = None) -> str:
        """Save *bindings* (default: the current bindings) as user preset *name*.

        Sets *name* as the active preset and returns the written path (as str).
        """
        if bindings is None:
            bindings = cls.get_current_bindings()
        data = {"_meta": {"version": 1}}
        data.update(bindings)
        store = cls._preset_store()
        path = store.save(name, data)
        store.active = name
        return str(path)

    @classmethod
    def delete_preset(cls, name: str) -> bool:
        """Delete a *user* preset (built-ins are read-only). Returns success."""
        return cls._preset_store().delete(name)

    @classmethod
    def get_active_preset(cls) -> Optional[str]:
        """The last-selected/applied preset name, or ``None``."""
        return cls._preset_store().active

    @classmethod
    def set_active_preset(cls, name: Optional[str]) -> None:
        """Set (or clear, with ``None``) the active-preset pointer."""
        cls._preset_store().active = name

    @classmethod
    def apply_saved_macros(cls, name: Optional[str] = None) -> None:
        """Apply a saved preset/template's bindings on demand.

        Resolution order: explicit *name* -> the persisted active preset ->
        the shipped ``default`` template. A stale active pointer falls back to
        ``default``. Loading an explicit *name* makes it active. tentacle's
        launcher (``Tcl.build``) calls this on launch, for Blender exactly as
        for Maya — Blender's
        keymap edits don't outlive the process on their own (see the class
        docstring), so this call is what makes bindings "stick" across sessions
        rather than the keyconfig itself.
        """
        store = cls._preset_store()
        target = name or store.active or cls.DEFAULT_PRESET
        try:
            bindings = cls.load_preset(target)
        except (KeyError, ValueError, OSError):
            if target == cls.DEFAULT_PRESET:
                return
            try:
                bindings = cls.load_preset(cls.DEFAULT_PRESET)
            except (KeyError, ValueError, OSError):
                return
        cls.apply_bindings(bindings)
        if name:
            store.active = name

    # ------------------------------------------------------------------
    # Shortcut-editor glue (the unified uitk ShortcutEditor)
    # ------------------------------------------------------------------
    # Mirror of mayatk's editor glue: the Macro Manager UI is the shared uitk
    # ``ShortcutEditor`` launched over this controller through a
    # ``RegistrySwitchboardFacade`` — categories render as the editor's group
    # combobox and its header-menu preset row fronts the same ``PresetStore``
    # that ``apply_saved_macros`` applies at startup. The methods below are the
    # facade's provider callables (plain data, no Qt); only :meth:`show_editor`
    # imports uitk (lazily), so the module surface stays Qt-free. Replaces the
    # retired bespoke ``macro_manager`` panel; categories are code-defined
    # (the ``*Macros`` mixin is their SSoT), no longer editable per-row.

    _editor = None  # cached ShortcutEditor window (rebuilt if Qt-destroyed)
    _default_bindings_cache = None  # shipped 'default' preset (static/session)

    @classmethod
    def _default_bindings(cls) -> Dict[str, dict]:
        """The shipped ``default`` preset's binding set (cached — the built-in
        tier is static for the session). Empty when the preset is absent."""
        if cls._default_bindings_cache is None:
            try:
                cls._default_bindings_cache = cls.load_preset(cls.DEFAULT_PRESET)
            except (KeyError, ValueError, OSError):
                cls._default_bindings_cache = {}
        return cls._default_bindings_cache

    @classmethod
    def editor_categories(cls) -> List[str]:
        """Mixin-derived categories plus any custom category carried by the
        live bindings — the editor's group list (its "UI" dimension)."""
        cats = set(cls.list_categories())
        for spec in cls.get_current_bindings().values():
            if spec.get("cat"):
                cats.add(spec["cat"])
        return sorted(cats)

    @classmethod
    def get_editor_registry(cls, category: str) -> List[dict]:
        """Editor-shaped entries for every macro in *category*.

        The dict shape of ``Switchboard.get_shortcut_registry`` (what
        ``ShortcutEditor._build_row`` consumes), with keys converted to Qt
        sequences. Native keymap items fire DCC-wide, so every entry reports a
        fixed ``application`` scope — which also makes the editor's built-in
        collision checker treat same-key macros in *different* categories as
        the genuine conflicts they are. ``default`` comes from the shipped
        ``default`` preset (usually unbound), so the editor's modified
        coloring and per-row reset reproduce the old panel's
        reset-to-default behavior.
        """
        bindings = cls.get_current_bindings()
        defaults = cls._default_bindings()
        entries = []
        for name, summary in cls.list_available_macros().items():
            spec = bindings.get(name, {})
            if (spec.get("cat") or cls.macro_category(name)) != category:
                continue
            default_key = (defaults.get(name) or {}).get("key", "")
            entries.append(
                {
                    "method": name,
                    "name": cls.macro_label(name),
                    "doc": summary,
                    "current": cls.maya_key_to_qt_sequence(spec.get("key", "")),
                    "default": cls.maya_key_to_qt_sequence(default_key),
                    "current_scope": "application",
                    "default_scope": "application",
                    "scope_editable": False,
                }
            )
        return sorted(entries, key=lambda e: e["name"].lower())

    @classmethod
    def apply_editor_binding(cls, name: str, sequence: str) -> None:
        """Apply a Qt key sequence captured in the editor (``""`` clears).

        ``set_macro`` is idempotent per macro here (it removes the macro's own
        keymap items before re-adding — see its docstring), so a rebind needs
        no separate release step; the macro keeps its current category."""
        new_key = cls.qt_sequence_to_maya_key(sequence)
        if new_key:
            current = cls.get_current_bindings().get(name, {})
            cls.set_macro(name, key=new_key, cat=current.get("cat") or None)
        else:
            cls.clear_hotkey(name)

    @classmethod
    def export_bindings(cls) -> Dict[str, dict]:
        """The persist-worthy subset of the live bindings — every macro with a
        hotkey, plus any whose category differs from its mixin-derived default
        (so a re-categorization survives save/load even while unbound). The
        preset ``value_provider``; exactly the shape a preset file stores.
        """
        out: Dict[str, dict] = {}
        for name, spec in cls.get_current_bindings().items():
            key = spec.get("key", "")
            cat = spec.get("cat", "")
            if key or (cat and cat != cls.macro_category(name)):
                out[name] = {"key": key, "cat": cat}
        return out

    @classmethod
    def import_bindings(cls, data: Optional[Dict[str, dict]]) -> int:
        """Apply a loaded binding set (the preset ``value_applier``): release
        any live key the set doesn't cover, then apply the rest."""
        data = data or {}
        for name, spec in cls.get_current_bindings().items():
            if spec.get("key") and name not in data:
                cls.clear_hotkey(name)
        cls.apply_bindings(data)
        return len(data)

    @classmethod
    def _editor_preset_config(cls) -> Dict[str, object]:
        """The editor preset row's config — the same store ``apply_saved_macros``
        applies at startup, so a preset saved from the editor is what the next
        session restores."""
        return {
            "dir_name": cls.PRESET_NAME,
            "package": cls.PRESET_PACKAGE,
            "builtin_dir": cls._builtin_presets_dir(),
            "value_provider": cls.export_bindings,
            "value_applier": cls.import_bindings,
        }

    @classmethod
    def show_editor(cls, parent=None):
        """Open the Macro Manager — the unified uitk ``ShortcutEditor`` over
        this controller (mirror of ``mtk.Macros.show_editor``).

        Opens on the flat all-categories view (the category combobox filters);
        double-click a Shortcut cell to capture a chord. The header-menu
        preset row reads/writes the same store ``apply_saved_macros`` applies
        at startup (essential on Blender — the addon keyconfig doesn't outlive
        the process). Qt/uitk are imported here, on demand, so the module
        stays Qt-free for headless Blender.
        """
        from uitk.widgets.editors.shortcut_editor import (
            RegistrySwitchboardFacade,
            ShortcutEditor,
        )

        # Native macro keymap items are DCC-global — a per-row scope toggle
        # would render as all-inert badges, so the column is dropped outright.
        cls._editor = ShortcutEditor.open_over_facade(
            lambda: RegistrySwitchboardFacade(
                groups=cls.editor_categories,
                get_entries=cls.get_editor_registry,
                apply_binding=lambda _group, method, sequence, _scope=None: (
                    cls.apply_editor_binding(method, sequence)
                ),
                settings_namespace="macro_editor_blender",
                logger_name="blendertk.macro_editor",
                editor_title="Macro Manager",
                editor_status_text="Assign hotkeys to blendertk macros.",
                ui_column_label="Category",
                ui_combo_prefix="Category:  ",
                default_show_all=True,
                preset_config=cls._editor_preset_config(),
            ),
            existing=cls._editor,
            parent=parent,
            hide_columns=ShortcutEditor.COL_SCOPE,
        )
        return cls._editor

    @staticmethod
    def _ensure_operator():
        """Register the dispatcher operator once per process (idempotent)."""
        if hasattr(bpy.types, "BTK_OT_macro"):
            return

        class BTK_OT_macro(bpy.types.Operator):
            """Run a blendertk macro by name (the keymap target for every macro hotkey)."""

            bl_idname = "btk.macro"
            bl_label = "blendertk Macro"
            bl_options = {"REGISTER", "UNDO"}
            macro: bpy.props.StringProperty(name="Macro", default="")
            # Data carrier only — never read by execute(); see the MacroManager
            # class docstring (the Blender analog of runTimeCommand's category).
            category: bpy.props.StringProperty(name="Category", default="")

            def execute(self, context):
                func = getattr(Macros, self.macro, None)
                if func is None:
                    self.report({"WARNING"}, f"Unknown macro: {self.macro}")
                    return {"CANCELLED"}
                try:
                    func()
                except Exception as error:  # a bad macro must not break the keymap
                    self.report({"ERROR"}, f"{self.macro}: {error}")
                    return {"CANCELLED"}
                return {"FINISHED"}

        bpy.utils.register_class(BTK_OT_macro)


# ====================================================================================
class Macros(
    MacroManager,
    DisplayMacros,
    EditMacros,
    SelectionMacros,
    AnimationMacros,
    UiMacros,
):
    """Concrete macro holder — combines every macro mixin with the manager (mirror of mayatk)."""


# --------------------------------------------------------------------------------------------
# Notes
# --------------------------------------------------------------------------------------------
