# !/usr/bin/python
# coding=utf-8
"""UI utilities — opening Blender editors (the analog of Maya's editor-window mel commands).

Blender has no floating editor windows per se: an editor is an *area* ``ui_type`` inside a
window. ``open_editor`` opens a new OS window (``wm.window_new``) and switches its area to the
requested editor — the closest Blender-idiomatic match to "open the X editor". **GUI-only**
(``--background`` has no windows), so these are exercised by the GUI harnesses, not headless.

``import bpy`` is deferred into the call bodies (no import side effects).
"""

from typing import Callable, Dict

from blendertk.core_utils._core_utils import CoreUtils

# Friendly editor name -> Area.ui_type enum.
EDITOR_TYPES = {
    "3D Viewport": "VIEW_3D",
    "Image Editor": "IMAGE_EDITOR",
    "UV Editor": "UV",
    "Shader Editor": "ShaderNodeTree",
    "Compositor": "CompositorNodeTree",
    "Geometry Nodes": "GeometryNodeTree",
    "Video Sequencer": "SEQUENCE_EDITOR",
    "Movie Clip Editor": "CLIP_EDITOR",
    "Dope Sheet": "DOPESHEET",
    "Timeline": "TIMELINE",
    "Graph Editor": "FCURVES",
    "Drivers": "DRIVERS",
    "NLA Editor": "NLA_EDITOR",
    "Text Editor": "TEXT_EDITOR",
    "Python Console": "CONSOLE",
    "Info Log": "INFO",
    "Outliner": "OUTLINER",
    "Properties": "PROPERTIES",
    "File Browser": "FILES",
    "Asset Browser": "ASSETS",
    "Spreadsheet": "SPREADSHEET",
    "Preferences": "PREFERENCES",
    # mayatk's names (the reference) for the editors Blender serves with its own,
    # so a panel shared by both hosts opens either by one name.
    "Attribute Editor": "PROPERTIES",
    "Tool Settings": "PROPERTIES",
    "Channel Box": "PROPERTIES",
    "Layer Editor": "OUTLINER",
    "Node Editor": "ShaderNodeTree",
    "Hypershade": "ShaderNodeTree",
    "Command Line": "CONSOLE",
    # mayatk's rendering editors: Properties tabs (UiUtils._PROPERTIES_TABS).
    "Render Settings": "PROPERTIES",
    "Render Setup": "PROPERTIES",
    "Rendering Flags": "PROPERTIES",
}


class _UiUtilsInternal(object):
    """Internal helpers for UiUtils."""

    @staticmethod
    def _close_window(window):
        """Close ``window`` via ``wm.window_close``; True if closed.

        Private (YAGNI): only :func:`open_editor`'s failure path unwinds a window it opened — the
        ``close_area`` / ``close_editor`` pair is the public surface for closing *areas*. Runs under
        an explicit override for the same reason ``open_editor`` does (``window_close``'s poll reads
        ``context.window``, which is ``None`` under tentacle's Qt event-pump timer).
        """
        import bpy

        if window is None:
            return False
        try:
            with bpy.context.temp_override(window=window):
                res = bpy.ops.wm.window_close()
        except (RuntimeError, TypeError, ReferenceError):
            return False
        return res == {"FINISHED"}

    @staticmethod
    def _window_region(area):
        """The ``WINDOW`` (content) region of ``area`` — the region an area-op override needs."""
        return next((r for r in area.regions if r.type == "WINDOW"), None)

    @staticmethod
    def _window_bars_hidden(window):
        """True when ``window``'s tiled areas reach its very top — i.e. the topbar row is gone.

        The topbar/statusbar *global areas* have no RNA presence at all (not in ``screen.areas``,
        no Space type, no ``show_topbar`` flag — probed on 5.1.2), so their visibility can only be
        read back geometrically: with the topbar visible the topmost area stops one header-height
        (~26 px at 1× UI scale) short of ``window.height``; hidden, it reaches within a pixel or
        two of it. The 4 px threshold is safely inside both regimes at any UI scale.
        """
        top = max((a.y + a.height for a in window.screen.areas), default=0)
        return window.height - top <= 4

    @staticmethod
    def _biggest_area(win):
        """``win``'s largest area — the one a fullscreen toggle acts on by default."""
        return max(win.screen.areas, key=lambda a: a.width * a.height)

    @staticmethod
    def _region_flags(area):
        """Every ``show_region_*`` flag of ``area``'s active space, as a plain dict. The set is
        per-space-type (a VIEW_3D has ``toolbar``/``tool_header``/``asset_shelf``, an OUTLINER only
        ``header``), so it's read off the RNA rather than hardcoded."""
        space = area.spaces.active
        return {
            p.identifier: getattr(space, p.identifier)
            for p in space.bl_rna.properties
            if p.identifier.startswith("show_region_")
        }

    @staticmethod
    def _apply_region_flags(area, flags):
        """Restore a :func:`_region_flags` snapshot onto ``area``'s active space.

        Assigns **only the flags that actually differ**, for two measured reasons: every assignment
        fires ``ED_region_visibility_change_update`` → ``ED_area_init`` (a full area re-init), and
        re-writing an already-correct flag was an observed way to knock a *different* region's
        state loose — restoring a snapshot verbatim flipped an untouched ``show_region_ui`` on.

        Assigned **bare**, deliberately not under a ``temp_override``: the ``show_region_*`` setters
        silently no-op inside one on 5.1 (measured — the value reads back unchanged from within the
        override), so an override here would turn the restore into a no-op and hand the caller a
        side effect it explicitly promises not to have.

        **Precondition: a context window must exist** (callers check) — the ``ED_area_init`` above
        dereferences ``CTX_wm_window``, and with none it is a hard crash, the landmine
        ``QtDock._apply_area_header`` documents.
        """
        space = area.spaces.active
        if space is None:
            return
        stale = {
            name: value
            for name, value in flags.items()
            if getattr(space, name, value) != value
        }
        for name, value in stale.items():
            try:
                setattr(space, name, value)
            except (AttributeError, TypeError):  # flag gone in this Blender version
                pass

    @staticmethod
    def _fullscreen_toggle(win, hide_panels, area=None):
        """Invoke ``screen.screen_full_area`` on ``area`` (default: ``win``'s biggest area) and
        return the operator result. Used both to enter and for the state-matched exit."""
        import bpy

        if area is None:
            area = _UiUtilsInternal._biggest_area(win)
        with bpy.context.temp_override(
            window=win,
            screen=win.screen,
            area=area,
            region=_UiUtilsInternal._window_region(area),
        ):
            return bpy.ops.screen.screen_full_area(use_hide_panels=hide_panels)

    @staticmethod
    def _raise_native_window(title_fragment):
        """Best-effort: lift this process's visible GHOST window whose title holds
        *title_fragment* to the top, and to the foreground where Windows allows it
        (always same-process; denied cross-process, where the lift still applies).
        An operator can open a window invisibly while another process holds the
        foreground (the user came from Maya straight to a Qt panel). Windows-only and
        English-UI titles; a no-op elsewhere or with no match."""
        import sys

        if sys.platform != "win32":
            return
        import ctypes
        import os
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        pid = os.getpid()
        found = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def _enum(hwnd, _lparam):
            owner = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
            if owner.value == pid and user32.IsWindowVisible(hwnd):
                class_name = ctypes.create_unicode_buffer(64)
                user32.GetClassNameW(hwnd, class_name, 64)
                if class_name.value == "GHOST_WindowClass":
                    title = ctypes.create_unicode_buffer(128)
                    user32.GetWindowTextW(hwnd, title, 128)
                    if title_fragment in title.value:
                        found.append(hwnd)
            return True

        user32.EnumWindows(_enum, 0)
        if found:
            hwnd_top, swp_nomove, swp_nosize = 0, 0x2, 0x1
            user32.SetWindowPos(found[0], hwnd_top, 0, 0, 0, 0, swp_nomove | swp_nosize)
            user32.SetForegroundWindow(found[0])


class UiUtils(_UiUtilsInternal):
    """Namespace mirror (helpers also exposed module-level)."""

    @staticmethod
    def get_editor_types():
        """The friendly-name → ``Area.ui_type`` map understood by :func:`open_editor`."""
        return dict(EDITOR_TYPES)

    #: Category -> the editors a browsing UI lists under it: Blender's own editor
    #: set, never mayatk's alias names. Every name is a key of
    #: :data:`EDITOR_TYPES`. Mirror of mayatk's ``UiUtils._EDITOR_CATEGORIES``.
    _EDITOR_CATEGORIES = {
        "General Editors": (
            "Outliner",
            "Properties",
            "Preferences",
            "Spreadsheet",
            "Text Editor",
            "Python Console",
            "Info Log",
            "File Browser",
            "Asset Browser",
            "3D Viewport",
        ),
        "Modeling Editors": ("UV Editor", "Image Editor"),
        "Animation Editors": (
            "Timeline",
            "Dope Sheet",
            "Graph Editor",
            "Drivers",
            "NLA Editor",
        ),
        "Rendering Editors": (
            "Shader Editor",
            "Compositor",
            "Geometry Nodes",
            "Video Sequencer",
            "Movie Clip Editor",
        ),
    }

    @classmethod
    def get_editor_categories(cls):
        """``{category: [editor name, ...]}``: the editors a browsing UI lists, each
        opening with :func:`open_editor`. Mirror of mayatk's
        ``UiUtils.get_editor_categories``. A copy: editing it changes nothing."""
        return {
            category: [name for name in names if name in EDITOR_TYPES]
            for category, names in cls._EDITOR_CATEGORIES.items()
        }

    #: mayatk's editor name -> the Properties tab that serves it: the render
    #: settings, Render Setup's render layers (View Layers) and the per-object
    #: Rendering Flags (the Object tab's ray Visibility).
    _PROPERTIES_TABS = {
        "Render Settings": "RENDER",
        "Render Setup": "VIEW_LAYER",
        "Rendering Flags": "OBJECT",
    }

    @staticmethod
    def open_editor(editor, properties_context=None):
        """Open ``editor`` (a friendly name from :data:`EDITOR_TYPES` or a raw ``ui_type``)
        in a new window. Returns the new window, or None when it could not be opened.

        Preferences routes through ``screen.userpref_show`` (Blender's own dedicated path);
        everything else duplicates the current window and switches its area's ``ui_type``.
        ``properties_context`` (only when opening the Properties editor — e.g. ``"VIEW_LAYER"``,
        ``"OBJECT"``, ``"RENDER"``) selects which Properties tab is shown.

        Both window ops run under :func:`window_context_override`: their poll reads ``context.window``,
        which is ``None`` when tentacle drives a slot from its Qt event-pump timer (``window_new.poll()
        failed, context is incorrect``). Neither branch trusts ``windows[-1]`` to be what it opened —
        an op that opened nothing leaves ``[-1]`` pointing at an unrelated window (the *main* one, in
        the common single-window case), so the returned window is identified positively instead: by
        pointer diff, or by carrying the editor. Callers branch on the ``None`` (e.g. the channels
        slots' "could not open" message), so a wrong window is worse than no window — and an unknown
        ``ui_type`` takes the window we just opened back down with it, rather than stranding a
        duplicate viewport on screen behind a "could not open" message.
        """
        import bpy

        ui_type = EDITOR_TYPES.get(editor, editor)
        properties_context = properties_context or UiUtils._PROPERTIES_TABS.get(editor)
        if ui_type == "PREFERENCES":
            try:
                with CoreUtils.window_context_override():
                    bpy.ops.screen.userpref_show()
            except RuntimeError:
                return None
            # userpref_show re-focuses an ALREADY-open Preferences window rather than appending a
            # new one, so match on the editor, not on position.
            return next(
                (
                    w
                    for w in reversed(list(bpy.context.window_manager.windows))
                    if any(a.ui_type == "PREFERENCES" for a in w.screen.areas)
                ),
                None,
            )
        before = {w.as_pointer() for w in bpy.context.window_manager.windows}
        try:
            with CoreUtils.window_context_override():
                bpy.ops.wm.window_new()
        except (
            RuntimeError
        ):  # poll refused (no window at all, fullscreen screen, --background)
            return None
        new = [
            w
            for w in bpy.context.window_manager.windows
            if w.as_pointer() not in before
        ]
        if not new:
            return None
        window = new[0]
        area = window.screen.areas[0]
        try:
            area.ui_type = ui_type
        except TypeError:  # unknown enum for this Blender version / a typo'd name
            _UiUtilsInternal._close_window(
                window
            )  # we opened it; don't strand a duplicate viewport
            return None
        if properties_context and ui_type == "PROPERTIES":
            try:
                area.spaces.active.context = properties_context
            except (TypeError, AttributeError):
                pass  # tab not available in this Blender version
        return window

    #: Preferences section (mayatk's names) -> the Preferences editor tab it shows.
    #: Mirror of mayatk's ``UiUtils._PREFERENCE_SECTIONS`` (Maya's own windows).
    _PREFERENCE_SECTIONS = {
        "general": "INTERFACE",
        "colors": "THEMES",
        "hotkeys": "KEYMAP",
        "plugins": "ADDONS",
    }

    @classmethod
    def open_preferences(cls, section=None):
        """Open Blender's Preferences editor on *section*'s tab: ``"general"`` (the
        default) Interface, ``"colors"`` Themes, ``"hotkeys"`` Keymap, ``"plugins"``
        Add-ons. Mirror of mayatk's ``UiUtils.open_preferences`` (Maya's own windows).

        ``screen.userpref_show`` runs under :func:`window_context_override` (its poll
        reads ``context.window``, None from tentacle's Qt event pump), and the window
        is lifted afterwards (:func:`_raise_native_window`): with another process
        holding the foreground it can open fully obscured.

        Returns:
            str: The tab shown.

        Raises:
            ValueError: An unknown *section*.
            RuntimeError: Blender refused to open it (its words).
        """
        import bpy

        tab = cls._PREFERENCE_SECTIONS.get(section or "general")
        if tab is None:
            raise ValueError(
                f"Unknown preferences section {section!r}; use one of "
                f"{sorted(cls._PREFERENCE_SECTIONS)}."
            )
        try:
            bpy.context.preferences.active_section = tab
        except (TypeError, AttributeError):
            pass  # a tab this Blender lacks: the editor opens on its last one
        try:
            with CoreUtils.window_context_override():
                bpy.ops.screen.userpref_show()
        except Exception as error:  # noqa: BLE001 - a poll refusal or no window
            raise RuntimeError(str(error)) from error
        _UiUtilsInternal._raise_native_window("Preferences")
        return tab

    @staticmethod
    def reveal_in_outliner(objects):
        """Select *objects* (names or Objects) and scroll the Outliner to the active one.

        Mirror of mayatk's ``UiUtils.reveal_in_outliner``: the selection is the
        primary action and always happens; scrolling an Outliner to it is the
        best-effort half (``outliner.show_active`` under a temp override of the
        first open Outliner area) — a layout without one degrades to a plain
        select instead of raising half-way through. The selection is read and
        written through the view layer, not the screen context: from tentacle's
        Qt event pump ``bpy.context.window`` is None and ``selected_objects``
        reads empty, which left the prior selection in place.
        """
        import bpy

        if not objects:
            return
        view_layer = CoreUtils._active_view_layer()
        if view_layer is None:
            return
        for o in CoreUtils.selected_objects():
            o.select_set(False, view_layer=view_layer)
        active = None
        for item in objects:
            obj = bpy.data.objects.get(item) if isinstance(item, str) else item
            if obj is not None and obj.name in view_layer.objects:
                obj.select_set(True, view_layer=view_layer)
                active = obj
        if active is None:
            return
        view_layer.objects.active = active
        for window, area in UiUtils.find_editor("OUTLINER")[:1]:
            region = _UiUtilsInternal._window_region(area)
            try:
                with bpy.context.temp_override(window=window, area=area, region=region):
                    bpy.ops.outliner.show_active()
            except Exception:
                pass  # area died between query and use / op poll failed

    @staticmethod
    def main_window():
        """The main Blender window (the first; ``wm.window_new`` appends, so ``[0]`` stays main)."""
        import bpy

        wins = bpy.context.window_manager.windows
        return wins[0] if wins else None

    @staticmethod
    def browse_directory(start="", caption="Select Folder", ok_caption="Select"):
        """Pick a directory in the platform's folder dialog (Qt); ``""`` when
        dismissed. Mirror of mayatk's ``UiUtils.browse_directory`` (Maya's own
        ``fileDialog2`` there). *ok_caption* is taken for that signature; the
        platform dialog keeps its own button label. GUI-only (modal)."""
        from qtpy import QtWidgets

        return QtWidgets.QFileDialog.getExistingDirectory(None, caption, start or "") or ""

    @staticmethod
    def find_editor(editor, window=None):
        """Open areas showing ``editor`` (friendly name or raw ``ui_type``) as ``(window, area)`` pairs.

        Matches on ``area.ui_type``, NOT ``area.type`` — a Timeline and a Dope Sheet share
        ``area.type == "DOPESHEET_EDITOR"`` and are told apart only by ``ui_type`` (``"TIMELINE"``
        vs ``"DOPESHEET"``). Scans the main window by default (where the dockable strips live); pass
        ``window`` to scope elsewhere.
        """
        ui_type = EDITOR_TYPES.get(editor, editor)
        win = window or UiUtils.main_window()
        if win is None:
            return []
        return [(win, a) for a in win.screen.areas if a.ui_type == ui_type]

    @staticmethod
    def close_area(window, area):
        """Close exactly ``area`` in ``window`` via ``screen.area_close``; True if closed.

        The single-area primitive behind :func:`close_editor` (which closes every area of a
        ui_type) — used directly by callers that track ONE specific area of their own (e.g. the
        Script Output console's docked anchor) and must not take out an unrelated same-typed area
        a caller didn't create (a user's own manually-opened Info Log area, say). Never closes a
        window's only area.

        **Side effect (measured, 5.1):** once the override exits, the context window is NULL
        for the rest of the calling callback — ``bpy.context.window`` reads None — so any
        ``show_region_*`` assignment after this call is the ``ED_area_init`` hard crash. Do
        region-flag work *before* closing areas, or in a later tick.

        **GUI-only:** under ``--background`` ``screen.area_close`` overflows the C stack
        (5.1, any area; the process dies with no Python frame to catch), so this returns
        False there without running it.
        """
        import bpy

        if area is None or window is None or bpy.app.background:
            return False
        try:
            if len(window.screen.areas) <= 1:
                return False
            with bpy.context.temp_override(
                window=window,
                screen=window.screen,
                area=area,
                region=_UiUtilsInternal._window_region(area),
            ):
                res = bpy.ops.screen.area_close()
        except (RuntimeError, TypeError, ReferenceError):
            return False
        return res == {"FINISHED"}

    @staticmethod
    def close_editor(editor, window=None):
        """Close every open area showing ``editor`` in the (main) window; returns the count closed.

        The stateless "hide" half of :func:`toggle_editor` — repeatedly finds a match and closes it
        via :func:`close_area` (re-querying between closes, since an ``area_close`` invalidates the
        other area pointers). Prefer :func:`close_area` directly when you're tracking one specific
        area of your own — this closes EVERY area of that type, which can take out an unrelated one.
        """
        closed = 0
        for _ in range(16):  # safety cap; normally exactly one docked strip
            matches = UiUtils.find_editor(editor, window=window)
            if not matches:
                break
            win, area = matches[0]
            if not UiUtils.close_area(win, area):
                break
            closed += 1
        return closed

    @staticmethod
    def dock_editor(editor, edge_size=70, window=None):
        """Dock ``editor`` as a strip along the bottom of the main 3D viewport — the Blender analog
        of Maya docking its Time Slider at the bottom of the main window.

        Splits the tallest ``VIEW_3D`` in the (main) ``window`` horizontally and switches the new
        bottom strip to ``editor``. Stateless: the strip is re-created at a fixed bottom edge each
        time (Maya's time slider is likewise always at the bottom), so nothing has to be remembered
        across toggles. Returns the docked area, or ``None`` when there's no viewport to dock into /
        the split failed — callers may fall back to :func:`open_editor` (a separate window).
        """
        import bpy

        ui_type = EDITOR_TYPES.get(editor, editor)
        win = window or UiUtils.main_window()
        if win is None:
            return None
        view3ds = [a for a in win.screen.areas if a.type == "VIEW_3D"]
        if not view3ds:
            return None
        target = max(view3ds, key=lambda a: a.height)
        if target.height <= edge_size:
            return None
        factor = max(0.05, min(0.9, edge_size / target.height))
        before = {a.as_pointer() for a in win.screen.areas}
        try:
            with bpy.context.temp_override(
                window=win,
                screen=win.screen,
                area=target,
                region=_UiUtilsInternal._window_region(target),
            ):
                res = bpy.ops.screen.area_split(direction="HORIZONTAL", factor=factor)
        except (RuntimeError, TypeError):
            return None
        if res != {"FINISHED"}:
            return None
        # Both halves inherit VIEW_3D; the bottom one (min y) becomes the docked strip, leaving the
        # viewport on top — robust to which half Blender treats as "new".
        halves = [a for a in win.screen.areas if a.as_pointer() not in before] + [
            target
        ]
        bottom = min(halves, key=lambda a: a.y)
        try:
            bottom.ui_type = ui_type
        except TypeError:
            return None
        return bottom

    @staticmethod
    def toggle_editor(editor, edge_size=70, window=None):
        """Maya-style *docked* toggle for ``editor`` (backs the editors-menu Time & Range button).

        If ``editor`` is open in the main window, close it in place; otherwise dock it as a bottom
        strip (:func:`dock_editor`). Mirrors the feel of Maya's ``ToggleTimeSlider`` /
        ``ToggleRangeSlider`` — the docked editor toggles in place and never spawns a floating
        window. Returns ``True`` if now shown, ``False`` if now hidden.

        Why this lives in blendertk while mayatk has no ``toggle_editor``: Maya toggles main-window
        *chrome* with a single ``mel.eval("ToggleTimeSlider")``; Blender editors are tiled *areas*
        with no "hidden" state, so the same result takes several ``bpy.ops.screen`` steps — exactly
        the reason :func:`open_editor` exists as a helper too. Falls back to a separate
        :func:`open_editor` window only when there's no viewport to dock into.
        """
        win = window or UiUtils.main_window()
        if UiUtils.find_editor(editor, window=win):
            UiUtils.close_editor(editor, window=win)
            return False
        if UiUtils.dock_editor(editor, edge_size=edge_size, window=win) is None:
            # open_editor returns None on poll refusal (windowless Qt-timer
            # context, --background, fullscreen screen) — report THAT, not a
            # blanket True, or the caller's UI state desyncs from reality.
            return UiUtils.open_editor(editor) is not None
        return True

    @staticmethod
    def toggle_fullscreen_area(editor=None, hide_panels=True, window=None):
        """Toggle fullscreen-area mode — one editor fills the window (Ctrl+Alt+Space).

        If the (main) ``window`` is tiled, focus ``editor`` (friendly name or raw ``ui_type``;
        default = the largest area, normally the 3D viewport) — with ``hide_panels`` (default) the
        area covers the ENTIRE window, topbar and statusbar included; ``hide_panels=False`` is the
        Ctrl+Space "maximize" variant (the global bars stay). If already fullscreen, restore the
        previous tiled layout. The exit call must re-pass the props of the state being exited
        (``screen_full_area`` toggles per-state; a mismatched call is a no-op — probed on 5.1.2,
        both directions), and the state is only *guessable* geometrically (a maximize entered with
        the bars hidden covers the full window, same as ``SCREENFULL``) — so the restore branch
        tries the measured guess first and, because a mismatch is a no-op, safely retries with the
        other prop if the window is still fullscreen. Returns True if now fullscreen, False if now
        tiled (or nothing to do). **GUI-only** like :func:`call_native_menu` (``--background`` has
        no window chrome); returns False headless.

        To hide the bars WITHOUT giving up the tiled layout, see :func:`toggle_window_bars`.
        """
        import bpy

        if bpy.app.background:
            return False
        win = window or UiUtils.main_window()
        if win is None:
            return False
        scr = win.screen
        if scr.show_fullscreen:
            guess = _UiUtilsInternal._window_bars_hidden(win)
            for hide in (guess, not guess):
                try:
                    _UiUtilsInternal._fullscreen_toggle(win, hide_panels=hide)
                except (RuntimeError, TypeError):
                    pass
                if not win.screen.show_fullscreen:
                    break
            return win.screen.show_fullscreen
        areas = list(scr.areas)
        if editor is not None:
            ui_type = EDITOR_TYPES.get(editor, editor)
            areas = [a for a in areas if a.ui_type == ui_type]
        if not areas:
            return False
        target = max(areas, key=lambda a: a.width * a.height)
        try:
            res = _UiUtilsInternal._fullscreen_toggle(win, hide_panels, area=target)
        except (RuntimeError, TypeError):
            return False
        return res == {"FINISHED"}

    @staticmethod
    def toggle_window_bars(visible=None, window=None):
        """Show/hide the main window's topbar (File/Edit/Render… menus + workspace tabs) and
        statusbar while KEEPING the tiled editor layout — the areas expand into the space.

        Blender exposes no switch for the topbar (it's a *global area*: not in ``screen.areas``,
        no Space type, no ``show_topbar`` flag), so this drives the one native path that reaches
        it, round-tripping through fullscreen-area mode without an intervening redraw (no visible
        flash): entering ``SCREENFULL`` hides the global bars, and exiting via
        ``screen.back_to_previous`` restores the tiled layout while LEAVING them hidden, whereas
        exiting via ``screen.screen_full_area`` (the state-matched toggle) un-hides them — both
        exits verified on 5.1.2 (``fullscreen_area_gui_check.py`` pins the behavior per Blender
        version). The hidden state is stable across workspace switches, and the two bars ride
        together — the statusbar's own ``screen.show_statusbar`` flag cannot resurrect it while
        the topbar is hidden (probed).

        Only the bars move: ``use_hide_panels`` also hides the *fullscreened area's own* header
        and toolbar, and the ``back_to_previous`` exit — unlike the state-matched one — does not
        put them back (probed), so the round-trip would otherwise leave the viewport's panels
        collapsed as a side effect. The area's ``show_region_*`` flags are therefore snapshotted
        and restored around it, keeping this strictly a bars-only operation.

        ``visible``: True shows, False hides, None (default) toggles. Returns whether the bars
        are now visible (measured back, so a future Blender changing the ``back_to_previous``
        behavior degrades to a truthful no-op) — or None when there is nothing to drive
        (headless; no window; the window is in fullscreen-area mode, which manages the bars
        itself; or there is no **context** window, see below).
        """
        import bpy

        if bpy.app.background:
            return None
        win = window or UiUtils.main_window()
        if win is None or win.screen.show_fullscreen:
            return None
        # All-or-nothing: undoing the round-trip's panel side effect needs a context window (the
        # restore assigns bare — see _apply_region_flags), and without one the bars would hide
        # while the viewport's header/toolbar stayed collapsed — measured, and reported as a clean
        # success. A caller with no context window (the Qt event-pump timer this package's macros
        # can run in) gets an honest "not drivable" instead of a half-applied UI.
        if bpy.context.window is None:
            return None
        hidden = _UiUtilsInternal._window_bars_hidden(win)
        visible = hidden if visible is None else bool(visible)
        if visible == (not hidden):
            return visible
        # The layout restores byte-exact, so the biggest area before the round-trip is the same
        # one after — the area whose panels use_hide_panels collapses.
        saved = _UiUtilsInternal._region_flags(_UiUtilsInternal._biggest_area(win))
        try:
            _UiUtilsInternal._fullscreen_toggle(
                win, hide_panels=True
            )  # enter SCREENFULL (hides the bars)
            if visible:
                _UiUtilsInternal._fullscreen_toggle(
                    win, hide_panels=True
                )  # state-matched exit: bars come back
            else:
                with bpy.context.temp_override(window=win, screen=win.screen):
                    bpy.ops.screen.back_to_previous()  # exit that KEEPS the bars hidden
        except (RuntimeError, TypeError):
            pass
        finally:
            if win.screen.show_fullscreen:  # never strand the window in fullscreen mode
                try:
                    _UiUtilsInternal._fullscreen_toggle(win, hide_panels=True)
                except (RuntimeError, TypeError):
                    pass
            if not win.screen.show_fullscreen:
                _UiUtilsInternal._apply_region_flags(
                    _UiUtilsInternal._biggest_area(win), saved
                )
        return not _UiUtilsInternal._window_bars_hidden(win)

    @staticmethod
    def menu_exists(menu_idname):
        """True if ``menu_idname`` (e.g. ``"VIEW3D_MT_add"``) is a registered Blender menu.

        Cheap, runtime-only validity check backing the no-dead-links guard on the both-button menu —
        the analog of validating an editor name against :func:`get_editor_types`.
        """
        import bpy

        return hasattr(bpy.types, menu_idname)

    @staticmethod
    def get_operator(idname):
        """The ``bpy.ops`` callable for a dotted operator id (``"wm.link"``), or None
        when no such operator is registered in this Blender (an add-on's that is off,
        one a newer Blender removed). The operator analog of
        :func:`menu_exists`.

        ``bpy.ops.<group>.<name>`` resolves for ANY name -- the callable fails only
        when called -- so registration is proven by the operator's RNA type, which
        an unregistered one lacks.
        """
        import bpy

        group, _, name = idname.partition(".")
        if not (group and name):
            return None
        try:
            op = getattr(getattr(bpy.ops, group), name)
            op.get_rna_type()  # raises for an unregistered operator
        except Exception:  # noqa: BLE001 - KeyError / RuntimeError / AttributeError by version
            return None
        return op

    @classmethod
    def invoke_operator_dialog(cls, idname, **props):
        """Invoke an operator by dotted id as a menu click does (``INVOKE_DEFAULT``):
        its file browser or properties popup opens, an operator without one runs.

        Runs under :func:`window_context_override`: an invoked dialog attaches to
        ``context.window`` and the operator reads its targets from screen context,
        both dead in the Qt-pump state, where a bare invoke raised or opened nothing.
        Unlike ``MenuHarvest.invoke_operator`` it runs now, not on the next timer
        tick, and raises rather than popping the error.

        Returns:
            The operator's result set (``{"RUNNING_MODAL"}``, ``{"FINISHED"}`` ...),
            or None when it is not registered (:meth:`get_operator`) -- the caller
            words that message.

        Raises:
            RuntimeError: The operator refused the context (its poll) or failed.
        """
        op = cls.get_operator(idname)
        if op is None:
            return None
        with CoreUtils.window_context_override():
            return op("INVOKE_DEFAULT", **props)

    #: Friendly tool name -> ``(workspace tool idname, the Object.type whose Edit
    #: Mode it needs, or None)``: the registry behind :meth:`get_tool_types` /
    #: :meth:`set_tool`, named as the shared ``.ui`` names the tools. Mirror of
    #: mayatk's ``UiUtils._TOOLS`` (MEL there). Per-mode availability verified on
    #: Blender 5.1: knife / loop_cut / poly_build exist only in mesh Edit Mode, pen /
    #: draw only in curve Edit Mode; measure / annotate / select_* in every mode.
    _TOOLS = {
        "Multi-Cut": ("builtin.knife", "MESH"),
        "Insert Edgeloop": ("builtin.loop_cut", "MESH"),
        "Quad Draw": ("builtin.poly_build", "MESH"),
        "Edit Curve Tool": ("builtin.pen", "CURVE"),
        "Add Points Tool": ("builtin.draw", "CURVE"),
        "Measure": ("builtin.measure", None),
        "Annotation": ("builtin.annotate", None),
        "Marquee Select": ("builtin.select_box", None),
        "Lasso Select": ("builtin.select_lasso", None),
        "Paint Select": ("builtin.select_circle", None),
    }

    @classmethod
    def get_tool_types(cls):
        """The friendly-name -> ``(tool idname, object type)`` map understood by
        :meth:`set_tool` (mirror of mayatk's ``UiUtils.get_tool_types``, MEL there).
        A copy: editing it changes nothing."""
        return dict(cls._TOOLS)

    @classmethod
    def set_tool(cls, tool):
        """Activate a viewport tool: a friendly name from :meth:`get_tool_types`, or a
        workspace tool idname (``"builtin.knife"``). Mirror of mayatk's
        ``UiUtils.set_tool``, the call a panel shared by both hosts makes.

        A tool that exists only in an object type's Edit Mode (registered with that
        type; a raw idname of a registered tool keeps it) enters the mode first
        (:func:`ensure_component_mode`), the way Maya's tools enter component mode on
        their own: Blender resolves a tool by (space, *mode*), and from Object Mode it
        only logs "Tool ... not found" -- a warning, not an error -- while nothing
        changes. The tool is set under a VIEW_3D override (bare, ``wm.tool_set_by_id``
        targets the active space, which is not the viewport when a Qt panel calls it,
        and reports success having changed nothing), and the viewports are tagged for
        redraw, since a scripted change does not refresh the toolbar.

        Returns:
            str: The tool idname that was set.

        Raises:
            RuntimeError: No 3D viewport is open, or Blender refused the tool.
            ValueError: The tool needs Edit Mode on an object type none of the
                active or selected objects is.
        """
        import bpy

        idname, object_type = cls._TOOLS.get(tool, (tool, None))
        if object_type is None:
            object_type = next(
                (kind for known, kind in cls._TOOLS.values() if known == idname), None
            )
        ctx = CoreUtils.get_view3d_context()
        if not ctx:
            raise RuntimeError(
                "No 3D viewport available \u2014 open a 3D view to use this tool."
            )
        if object_type and not CoreUtils.ensure_component_mode(object_type):
            raise ValueError(
                f"{tool} needs an active or selected {object_type.lower()} object."
            )
        # ``get_view3d_context`` may give ``region=None``; setting a tool needs none.
        ctx = {k: v for k, v in ctx.items() if v is not None}
        try:
            with bpy.context.temp_override(**ctx):
                bpy.ops.wm.tool_set_by_id(name=idname)
        except Exception as error:  # noqa: BLE001 - a poll failure or bad context
            raise RuntimeError(str(error)) from error
        CoreUtils.tag_redraw("VIEW_3D")
        return idname

    @classmethod
    def current_tool(cls):
        """The 3D viewport's active tool: its friendly name from :meth:`get_tool_types`,
        else its idname; None without a workspace. Mirror of mayatk's
        ``UiUtils.current_tool``. Blender keeps one active tool per workspace and
        mode, so the answer follows the mode the active object is in. Read under
        :func:`window_context_override` (``context.workspace`` is the window's).
        """
        import bpy

        with CoreUtils.window_context_override():
            workspace = getattr(bpy.context, "workspace", None)
            if workspace is None:
                return None
            tool = workspace.tools.from_space_view3d_mode(bpy.context.mode, create=False)
        idname = getattr(tool, "idname", None)
        if not idname:
            return None
        return next(
            (name for name, (known, _) in cls._TOOLS.items() if known == idname), idname
        )

    #: Link action -> ``handler(params, logger) -> bool``: what a part above
    #: these utilities adds to :meth:`dispatch_log_link`, registered by the
    #: composition root (BlenderUiHandler: the WebXR preview's ``preview``), so
    #: they name none of those parts.
    _LINK_ACTIONS: Dict[str, Callable] = {}

    @staticmethod
    def register_link_action(action: str, handler: Callable) -> None:
        """Have :meth:`dispatch_log_link` hand ``action://<action>`` links to *handler*.

        Parameters:
            action: The link's verb (its host part).
            handler: ``handler(params, logger) -> bool``; *params* is the
                link's query, parsed (``urllib.parse.parse_qs``). Replaces
                any handler registered for the action before.
        """
        UiUtils._LINK_ACTIONS[action] = handler

    @staticmethod
    def dispatch_log_link(url, logger=None) -> bool:
        """Handle ``action://`` links emitted by ``logger.log_link()`` in a QTextBrowser.

        Blender port of mayatk's ``UiUtils.dispatch_log_link`` — the log panel of a Switchboard tool
        (e.g. Telescope Rig) renders object names as clickable links; clicking one dispatches here.

        Supported actions:
            ``open``   — open *path* (file or directory) in the OS shell.
                         Accepts ``?path=`` (canonical) or ``?filepath=`` (legacy).
            ``<added>`` — each action :meth:`register_link_action` added
                         (``preview``: the WebXR preview's, wired by the UI
                         handler).
            ``select`` — select *node* (an object name, or a hierarchy path such as
                         ``Grp|Child`` -- mayatk's DAG-path form -- whose leaf is one) in
                         the viewport, making it active.
            ``reveal`` — select *node* and frame it in the 3D viewport (Blender has no scripted
                         Outliner "reveal" like Maya's ``showSelected``; framing the viewport is the
                         closest visible feedback).
            ``graph``  — open *node* (a MATERIAL name) in the Shader Editor. The Blender analog
                         of mayatk's "select the shader node in the Hypershade" link, which is what
                         a material-building tool (Game Shader) wants its result link to do.

        Parameters:
            url:    A ``QUrl`` from ``QTextBrowser.anchorClicked``.
            logger: Optional logger for debug/warning messages.

        Returns:
            True if the link was handled, False otherwise.
        """
        from urllib.parse import parse_qs

        if url.scheme() != "action":
            return False

        action = url.host()
        params = parse_qs(url.query())

        # Non-node actions -------------------------------------------------
        if action == "open":
            # Accept ``path`` (canonical) and ``filepath`` as a back-compat fallback.
            filepath = params.get("path", [""])[0] or params.get("filepath", [""])[0]
            if not filepath:
                return False
            import pythontk as ptk

            # Use pythontk's cross-platform opener: a bare ``os.startfile`` is Windows-only
            # and raises an ``AttributeError`` (not caught by ``except OSError``) on Linux/macOS.
            if not ptk.FileUtils.open_explorer(filepath, logger=logger):
                return False
            return True

        handler = UiUtils._LINK_ACTIONS.get(action)
        if handler is not None:
            return bool(handler(params, logger))

        # Node-based actions need bpy; defer the import so the ``open`` branch above stays usable
        # in non-Blender contexts.
        import bpy

        # One ``node=`` per item (``ptk.ReportDoc.action(..., node=[...])``): a link may
        # name every reader of a map. ``graph`` takes the first.
        named = [n for n in params.get("node", []) if n]
        if not named:
            return False
        node = named[0]

        # ``graph`` names a MATERIAL, not an object — resolve it against bpy.data.materials
        # before the object lookup below (which would fail and swallow the link).
        if action == "graph":
            import blendertk as btk

            material = bpy.data.materials.get(node)
            if material is None:
                if logger:
                    logger.warning(f"Material not found: {node}")
                return False
            btk.graph_materials(material)
            return True

        # bpy.data.objects.get(name) is ambiguous when a linked library object shares the exact same
        # name string as a local one (object names are only unique per-library, not globally) — a
        # "select"/"reveal" link always means the CURRENT scene's object, so prefer a local match
        # (e.g. Hierarchy Sync's diff log links, where a linked reference object commonly shares
        # a name with the local object it's being diffed against).
        def local(name):
            return next(
                (o for o in bpy.data.objects if o.name == name and o.library is None),
                None,
            ) or bpy.data.objects.get(name)

        # A node named by its hierarchy path (``Grp|Child``: the DAG-path form mayatk's
        # links carry, which the shared Hierarchy Sync panel's diff log emits for both
        # hosts) is the object its leaf names.
        named = [n.rsplit("|", 1)[-1] for n in named]
        objs = [o for o in map(local, named) if o is not None]
        if len(objs) != len(named) and logger:
            found = {o.name for o in objs}
            gone = [n for n in named if n not in found]
            logger.warning(f"Object not found: {', '.join(gone)}")
        if not objs:
            return False

        if action in ("select", "reveal"):
            # the window's view layer: windowless, select_all / select_set / the active
            # write address the scene's default layer, not the one the window shows
            with CoreUtils.window_context_override():
                bpy.ops.object.select_all(action="DESELECT")
                for obj in objs:
                    obj.select_set(True)
                bpy.context.view_layer.objects.active = objs[0]
            if action == "reveal":
                import blendertk as btk

                ctx = btk.get_view3d_context()
                if ctx and ctx.get("region"):
                    try:
                        with bpy.context.temp_override(**ctx):
                            bpy.ops.view3d.view_selected()
                    except RuntimeError:
                        pass
            return True

        if logger:
            logger.debug(f"Unknown log link action: {action}")
        return False

    @staticmethod
    def call_native_menu(menu_idname):
        """Pop Blender's own native menu ``menu_idname`` (e.g. ``"VIEW3D_MT_add"``) at the cursor.

        Invokes Blender's **real** menu via ``bpy.ops.wm.call_menu`` under a VIEW_3D override —
        the popup manages its own lifetime (click / Esc dismisses). The both-button chord menu no
        longer routes through this (it hosts a *harvested Qt clone* in a pinnable window instead —
        see ``ui_utils.menu_harvest``); this stays the one-liner for popping a transient native
        menu at the cursor. **GUI-only** (``--background`` has no window to pop into). Returns the
        operator result set, or ``None`` for an unknown menu / no 3D viewport.
        """
        import bpy
        import blendertk as btk

        # GUI-only: there is no window to pop a menu into headless, and ``wm.call_menu`` faults
        # natively under ``--background`` (EXCEPTION_ACCESS_VIOLATION) — guard before touching it.
        if bpy.app.background:
            return None
        if not hasattr(bpy.types, menu_idname):
            return None
        ctx = btk.get_view3d_context()
        if not ctx or not ctx.get("region"):
            return None
        with bpy.context.temp_override(**ctx):
            return bpy.ops.wm.call_menu("INVOKE_DEFAULT", name=menu_idname)

    @staticmethod
    def popup_message(text, title="Info", icon="INFO"):
        """Show a small native Blender info popup at the cursor (multi-line ``text`` supported).

        The transient, Blender-idiomatic way to tell the user why an action was skipped — e.g. the
        chord menu popping a hint instead of a mode-gated native menu. **GUI-only** like
        :func:`call_native_menu`; headless it logs to the console instead. Runs under a VIEW_3D
        override when the calling context has no window (``bpy.app.timers`` callbacks).
        """
        import bpy
        import blendertk as btk

        if not bpy.app.background:
            lines = [ln for ln in str(text).splitlines() if ln.strip()]

            def _draw(popup, _context):
                for ln in lines:
                    popup.layout.label(text=ln)

            wm = bpy.context.window_manager
            if bpy.context.window is not None:
                return wm.popup_menu(_draw, title=title, icon=icon)
            ctx = btk.get_view3d_context()
            if ctx and ctx.get("window"):
                with bpy.context.temp_override(**ctx):
                    return wm.popup_menu(_draw, title=title, icon=icon)
        # Headless, or no window to pop into — degrade to the console.
        print(f"{title}: {text}")
        return None

    @classmethod
    def annotate(cls):
        """Activate Blender's Annotate tool (freehand notes over the viewport).
        Mirror of mayatk's ``UiUtils.annotate`` (Maya's Create > Annotation there:
        a text label on the selected object).

        Returns:
            str: ``"Annotation"``, the tool now active (:meth:`set_tool`'s name).

        Raises:
            RuntimeError: No 3D viewport is open, or Blender refused the tool.
        """
        cls.set_tool("Annotation")
        return "Annotation"

    @staticmethod
    @CoreUtils.undoable
    def open_pencil():
        """Add an empty Grease Pencil object to draw into: Blender's pencil is an
        object. Mirror of mayatk's ``UiUtils.open_pencil`` (Blue Pencil there, 2D
        strokes over the viewport). Object Mode first, where Blender's own Add
        menu offers it; runs under :func:`window_context_override` (the operator
        reads screen context, dead in the Qt-pump state). One undo step.

        Returns:
            The new object.

        Raises:
            RuntimeError: Blender refused it.
        """
        import bpy

        CoreUtils.ensure_object_mode()
        with CoreUtils.window_context_override():
            bpy.ops.object.grease_pencil_add(type="EMPTY")
        return CoreUtils.active_object()
