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
``BlenderMacroHost.ensure_operator``). Bindings are applied from the active preset: tentacle's ``Tcl.build`` calls
``Macros.apply_saved_macros()`` on construction (the counterpart of Maya's
``userSetup.py`` applying the mayatk macros at startup).

    from blendertk.edit_utils import macros
    macros.Macros.set_macros("m_frame, key=f, cat=Display")
"""

import os
from contextlib import nullcontext
from typing import Any, Dict, Iterable, Optional

try:
    import bpy
except (
    ImportError
):  # surface must resolve headless (btk.Macros) — bpy used only at runtime
    bpy = None
import pythontk as ptk

# Both load without Qt, which a background Blender lacks.
from uitk.managers.macro_manager import MacroManagerBase
from uitk.widgets.editors.shortcut_editor import MacroEditorMixin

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
        """(window, area, space) of the 3D viewport in use
        (:meth:`CoreUtils.get_view3d_context`: the one the macro fired in, else
        the first), else (None, None, None). Headless-safe."""
        view = CoreUtils.get_view3d_context()
        if view is None:
            return None, None, None
        return view["window"], view["area"], view["area"].spaces.active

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
        """Cycle the wireframe-on-shaded overlay: Off -> Full -> Reduced.

        Mirrors Maya's ``wireframeOnShadedActive`` none/full/reduced. Switching the actual
        shading mode is '4' (m_shading)."""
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
        """Cycle Solid-mode viewport lighting: Studio -> MatCap -> Flat.

        Maya's displayLights cycle. Lighting only applies in Solid, so switch to Solid first if
        in another mode (without resetting the light) rather than yanking the light state every
        press."""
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
        """Cycle the viewport background: theme, gradient, black, grays and white.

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
        """Toggle the floor grid and its X/Y axis lines.

        Together they are Blender's equivalent of Maya's single grid.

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
        """Cycle the selected objects' draw type: Textured -> Wireframe -> Bounds.

        A reversible draw cycle rather than Maya's Visible/XRay/Templated/Hidden: actually hiding
        an object would drop it from the selection and break the cycle (use H/Alt-H to hide). All
        selected objects follow the first's next state."""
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
        objs = CoreUtils._editable(objs, "m_smooth_preview")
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
        """Merge vertices by distance.

        On the active mesh in Edit Mode, or across every selected mesh in Object Mode (mirrors
        Maya's component- and object-mode merge): the hotkey for
        ``EditUtils.merge_vertices``."""
        EditUtils.merge_vertices(None, tolerance=tolerance)

    @staticmethod
    def m_group():
        """Group the selected objects under an Empty at the selection's center.

        They keep their world transforms (Maya's group + center-pivot)."""
        sel = CoreUtils.selected_objects()
        if not sel:
            return
        EditUtils._group_under_empty(sel, "group", center=True)

    @staticmethod
    def m_ungroup():
        """Ungroup the selected group Empties.

        Their children keep their world transforms (Maya's ungroup). The inverse of `m_group`;
        non-Empty selections are skipped."""
        return EditUtils.ungroup_objects()


class SelectionMacros(_ViewportMixin):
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

    @classmethod
    def m_invert_selection(cls):
        """Invert the current selection of objects or components.

        In Local View, within what it shows."""
        obj = CoreUtils.active_object()
        if obj and obj.type == "MESH" and obj.mode == "EDIT":
            bpy.ops.mesh.select_all(action="INVERT")
        else:
            # The operator knows Local View by the viewport in context, which a
            # call from outside the keymap lacks.
            with cls._view3d_override() or nullcontext():
                bpy.ops.object.select_all(action="INVERT")

    @staticmethod
    def m_toggle_UV_select_type():
        """Toggle UV select mode between Vertex and Face.

        Blender's ``uv_select_mode`` enum is VERTEX/EDGE/FACE: there is no Maya-style UV-shell
        mode, and Face is the closest 'whole element' analog."""
        ts = bpy.context.scene.tool_settings
        ts.uv_select_mode = "FACE" if ts.uv_select_mode != "FACE" else "VERTEX"


class UiMacros(_ViewportMixin):
    """ """

    @classmethod
    def m_toggle_panels(cls, toggle_menu: bool = True, toggle_panels: bool = True):
        """Toggle the main window's bars and the 3D viewport's regions together.

        The bars are the topbar and the statusbar; the regions the header, tool and side (N)
        ones. The Blender mirror of mayatk's "toolbars and menu bar in sync".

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
class BlenderMacroHost:
    """Blender's hotkeys for :class:`MacroManager` (uitk's ``MacroHost``).

    A macro is a keymap item of the add-on keyconfig that runs the ``btk.macro`` operator.
    That keyconfig lives as long as the process and nothing in Blender lists the macros in
    it, so what is bound is read back from the items made here (:attr:`items`). A keymap
    item has no category of its own; the operator's ``category`` property carries it.
    """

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

    #: Keymaps each macro is bound into. The generic ``3D View`` (space) keymap is evaluated
    #: *after* the mode keymaps, so a default bound in ``Object Mode`` / ``Mesh`` (e.g. ``1``,
    #: ``f``, ``ctl+m``, ``g``) shadows a ``3D View`` item — the macro would never fire. Adding the
    #: item to those mode keymaps in the **addon** keyconfig overrides the default for that key
    #: (addon items win over the default config for the same keymap). ``3D View`` is kept so the
    #: macro also covers other modes and beats the global ``Screen`` keymap.
    KEYMAP_TARGETS = (
        ("3D View", "VIEW_3D"),
        ("Object Mode", "EMPTY"),
        ("Mesh", "EMPTY"),
    )

    def __init__(self):
        #: ``(keymap, keymap item)`` for every item made here.
        self.items = []

    def live(self, names: Iterable[str]) -> Dict[str, dict]:
        """The key and the category of each macro bound here, read from its keymap item."""
        bindings = {}
        for _km, kmi in self.items:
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
            token = self._REV_DIGITS.get(kmi.type) or self._REV_SPECIAL.get(kmi.type)
            if token is None:
                token = kmi.type.lower() if len(kmi.type) == 1 else kmi.type
            cat = getattr(kmi.properties, "category", "") or ""
            bindings[name] = {"key": "+".join(mods + [token]), "cat": cat}
        return bindings

    def holds(self, name: str, key: str) -> bool:
        """Never: a keymap item replaces the macro's last one at no cost."""
        return False

    def bind(
        self,
        owner: type,
        name: str,
        key: Optional[str],
        cat: Optional[str] = None,
        ann: Optional[str] = None,
        **options: Any,
    ) -> None:
        """Bind the macro *name* to *key* in each of :attr:`KEYMAP_TARGETS`, in place of
        any key it is on, so that a rebind leaves nothing behind. An unknown macro, or no
        key, binds nothing; *ann*, and the *options* of another application, have no place
        in a keymap item."""
        if not key or not hasattr(Macros, name):
            return
        # An item whose operator is not registered exists but does NOTHING on keypress.
        self.ensure_operator()
        self.release(name)
        ctl, alt, sht, key_token = ptk.HotkeyUtils.parse_key(key)
        mods = {"ctrl": ctl, "alt": alt, "shift": sht}
        key_type = self.key_type(key_token)

        kc = bpy.context.window_manager.keyconfigs.addon
        if kc is None:  # headless / no addon keyconfig
            return
        for km_name, space in self.KEYMAP_TARGETS:
            km = kc.keymaps.new(name=km_name, space_type=space)
            kmi = km.keymap_items.new("btk.macro", type=key_type, value="PRESS", **mods)
            kmi.properties.macro = name
            kmi.properties.category = cat or ""
            self.items.append((km, kmi))

    def release(self, name: Optional[str] = None, key: Optional[str] = None) -> None:
        """Remove the macro *name*'s item from every keymap, whatever its key; with no
        *name*, every macro's (clean teardown / reload)."""
        keep = []
        for km, kmi in self.items:
            try:
                if name is not None and kmi.properties.macro != name:
                    keep.append((km, kmi))
                    continue
                km.keymap_items.remove(kmi)
            except (RuntimeError, ReferenceError):
                pass  # gone already
        self.items = keep

    def persist(self) -> None:
        """Nothing to save: the keyconfig ends with the process, and the active preset is
        applied again at the next launch."""

    def key_type(self, token: str) -> str:
        """Translate a single Maya key token to a Blender keymap ``type``."""
        token = token.strip()
        if token in self._DIGITS:
            return self._DIGITS[token]
        low = token.lower()
        if low in self._SPECIAL:
            return self._SPECIAL[low]
        return token.upper()  # 'f' -> 'F', 'q' -> 'Q', 'F1' -> 'F1'

    def key_id(self, key: str) -> str:
        """The keymap ``type`` *key* is registered as: ``"f3"`` and ``"F3"``, or
        ``"enter"`` and ``"return"``, are one key there."""
        return self.key_type(key).lower()

    @staticmethod
    def ensure_operator() -> None:
        """Register the dispatcher operator once per process (idempotent)."""
        if hasattr(bpy.types, "BTK_OT_macro"):
            return

        class BTK_OT_macro(bpy.types.Operator):
            """Run a blendertk macro by name (the keymap target for every macro hotkey)."""

            bl_idname = "btk.macro"
            bl_label = "blendertk Macro"
            bl_options = {"REGISTER", "UNDO"}
            macro: bpy.props.StringProperty(name="Macro", default="")
            # Data carrier only — never read by execute(); see the BlenderMacroHost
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


class MacroManager(MacroManagerBase, MacroEditorMixin):
    """The hotkeys of the macros in Blender: uitk's ``MacroManagerBase`` over
    :class:`BlenderMacroHost`, mirror of mayatk's.

    What there is, what is bound, the presets and the editor are the shared class's, the
    same in every application. Blender forgets the bindings as it closes, so the active
    preset, applied as tentacle launches (``apply_saved_macros``), is what makes them last.
    """

    HOST = BlenderMacroHost()
    PRESET_PACKAGE = "blendertk"
    PRESETS_DIR = os.path.join(os.path.dirname(__file__), "presets")
    EDITOR_NAMESPACE = "macro_editor_blender"

    @classmethod
    def set_macros(cls, *args):
        """Register a macro per spec string (``"m_name, key=1, cat=Display"``). Idempotent —
        existing macro keymaps are cleared first so a Reload Scripts doesn't duplicate them."""
        cls.remove_macros()
        for spec in args:
            cls.call_with_input(cls.set_macro, spec)

    @classmethod
    def remove_macros(cls):
        """Remove every keymap item this manager added (clean teardown / reload)."""
        cls.HOST.release()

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
