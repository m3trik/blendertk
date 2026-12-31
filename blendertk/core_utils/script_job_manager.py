# !/usr/bin/python
# coding=utf-8
"""Centralized Blender event-subscription manager — the Blender counterpart of mayatk's
``core_utils.script_job_manager.ScriptJobManager`` (``btk.ScriptJobManager`` ↔
``mtk.ScriptJobManager``), so the shared tentacle slots stay branch-free.

Maya unifies ``cmds.scriptJob`` events under one owner / unsubscribe / widget-destroy cleanup
path; this does the same over **``bpy.app.handlers``**. Maya event names map onto Blender
handlers (one ``@persistent`` master handler installed per handler list, multiplexed to any
number of subscriber callbacks):

==================  ==========================================================
Maya event          Blender backing
==================  ==========================================================
``SceneOpened``     ``bpy.app.handlers.load_post``
``NewSceneOpened``  ``bpy.app.handlers.load_post`` (Blender doesn't distinguish open vs. new)
``SceneBeforeSave`` ``bpy.app.handlers.save_pre`` (Maya: ``MSceneMessage.kBeforeSave`` OM callback)
``SceneSaved``      ``bpy.app.handlers.save_post``
``SceneSaveFailed`` ``bpy.app.handlers.save_post_fail`` (a ``SceneBeforeSave`` was no save; no Maya event)
``timeChanged``     ``bpy.app.handlers.frame_change_post``
``SelectionChanged``  ``bpy.app.handlers.depsgraph_update_post`` (filtered by a selection diff)
``DepsgraphUpdated``  ``bpy.app.handlers.depsgraph_update_post`` (every update; the callback
                      decides what changed -- Maya's analog is an OpenMaya attribute
                      callback through ``add_om_callback``)
``Undo`` / ``Redo``   ``bpy.app.handlers.undo_post`` / ``redo_post``
==================  ==========================================================

The master handlers are ``@persistent`` so they survive file loads (a non-persistent handler is
dropped on load and would never fire again). Mirrors mayatk's ephemeral behavior: an
``ephemeral=True`` subscription is pruned the next time a scene-change event fires.

Usage::

    from blendertk.core_utils.script_job_manager import ScriptJobManager  # or btk.ScriptJobManager

    mgr = ScriptJobManager.instance()
    mgr.subscribe("SceneOpened", self._on_scene, owner=self)
    mgr.subscribe("SelectionChanged", self._on_sel, owner=self, ephemeral=True)
    mgr.connect_cleanup(self.ui, owner=self)  # auto-unsubscribe on Qt widget destroy

    with mgr.suppressed(token):  # silence listeners while mutating the scene
        ...

Divergence from mayatk: there is no ``add_om_callback`` — its OpenMaya ``MMessage`` analog is
``bpy.msgbus``, which has its own survival-across-load semantics; add a ``subscribe_rna`` only
when a tool actually needs arbitrary RNA-property watching (YAGNI). ``import bpy`` is deferred
into the call bodies (no import side effects).
"""

from __future__ import annotations

import contextlib
import itertools
import logging
from typing import Any, Callable, Dict, FrozenSet, Iterator, List, Optional, Set, Tuple


logger = logging.getLogger(__name__)

# Maya event name -> bpy.app.handlers list name (one master handler installed per list).
_HANDLER_EVENTS: Dict[str, str] = {
    "SceneOpened": "load_post",
    "NewSceneOpened": "load_post",
    "SceneBeforeSave": "save_pre",
    "SceneSaved": "save_post",
    "SceneSaveFailed": "save_post_fail",
    "timeChanged": "frame_change_post",
    "SelectionChanged": "depsgraph_update_post",
    "DepsgraphUpdated": "depsgraph_update_post",
    "Undo": "undo_post",
    "Redo": "redo_post",
    "linearUnitChanged": "depsgraph_update_post",
    "timeUnitChanged": "depsgraph_update_post",
}
# Scene-change events that prune ephemeral subscriptions (mirror of mayatk).
_SCENE_CHANGE_EVENTS: FrozenSet[str] = frozenset({"SceneOpened", "NewSceneOpened"})
# Events dispatched only when the selection set actually changed (depsgraph fires constantly).
_SELECTION_EVENTS: FrozenSet[str] = frozenset({"SelectionChanged"})
# Maya events Blender has no handler for, dispatched from depsgraph updates only when
# the state they name changed: event -> the ScriptJobManager reader of that state.
_STATE_EVENTS: Dict[str, str] = {
    "linearUnitChanged": "_current_linear_unit",
    "timeUnitChanged": "_current_time_unit",
}


class _Subscription:
    """Internal subscription record for an event listener."""

    __slots__ = ("token", "event", "callback", "owner", "ephemeral")

    def __init__(self, token, event, callback, owner, ephemeral):
        self.token = token
        self.event = event
        self.callback = callback
        self.owner = owner
        self.ephemeral = ephemeral


class ScriptJobManager:
    """Centralized Blender event dispatcher (mirror of mayatk's ``ScriptJobManager``).

    Installs at most one ``@persistent`` master handler per ``bpy.app.handlers`` list and
    multiplexes it to any number of subscriber callbacks. Obtain the singleton via
    :meth:`instance`.
    """

    #: The events after which the session's workspace may have changed: what a
    #: workspace readout refreshes on. Blender has no workspace event, so a file
    #: open or save stands in (a session-pin change shows on the next one). Mirror
    #: of mayatk's ``ScriptJobManager.WORKSPACE_EVENTS`` (``workspaceChanged``).
    WORKSPACE_EVENTS = ("SceneOpened", "SceneSaved")

    #: The events after which what the 3D view shows may have changed (an object
    #: hidden or shown, Local View, a collection switched, a material assigned).
    #: Blender updates the scene for each, and many times a second while anything
    #: moves or plays: a listener only restarts a timer, and reads the scene once
    #: that runs out. Mirror of mayatk's ``ScriptJobManager.VIEW_EVENTS``.
    VIEW_EVENTS = ("DepsgraphUpdated",)

    _instance: Optional["ScriptJobManager"] = None

    @classmethod
    def instance(cls) -> "ScriptJobManager":
        """Return the module-wide singleton, creating it on first access."""
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    @classmethod
    def reset(cls) -> None:
        """Tear down the singleton and allow a fresh one to be created (tests / reload)."""
        if cls._instance is not None:
            cls._instance.teardown()
            cls._instance = None

    # ------------------------------------------------------------------ init
    def __init__(self):
        self._subs: Dict[int, _Subscription] = {}
        self._events: Dict[str, List[int]] = {}  # event -> [tokens]
        self._handlers: Dict[
            str, Callable
        ] = {}  # handler-list name -> installed master fn
        self._counter = itertools.count(1)
        # (id(widget), id(owner)) pairs — one cleanup connection per pair, so
        # several owners can share a widget without shadowing each other.
        self._cleanup_pairs: Set[Tuple[int, int]] = set()
        # token -> nested suppress count; counted so nested/overlapping
        # suppressed() blocks compose correctly (mirror of mayatk).
        self._suppressed: Dict[int, int] = {}
        self._last_selection: FrozenSet[str] = frozenset()
        self._last_states: Dict[str, Any] = {}  # _STATE_EVENTS event -> last state

    # -------------------------------------------------------------- public API
    def subscribe(
        self,
        event: str,
        callback: Callable,
        *,
        owner: Any = None,
        ephemeral: bool = False,
    ) -> int:
        """Register *callback* (called with no args) for a Maya-named *event*.

        Parameters
        ----------
        event : str
            One of the keys in :data:`_HANDLER_EVENTS` (``"SceneOpened"``,
            ``"SelectionChanged"``, ``"timeChanged"``, …).
        callback : callable
            Invoked with no arguments each time the event fires.
        owner : object, optional
            Grouping key for :meth:`unsubscribe_all` / :meth:`connect_cleanup`.
        ephemeral : bool
            If ``True``, pruned automatically the next time a scene-change event fires.

        Returns
        -------
        int
            Opaque token for :meth:`unsubscribe`.

        Raises
        ------
        ValueError
            If *event* has no Blender backing.
        """
        if event not in _HANDLER_EVENTS:
            raise ValueError(
                f"Unknown event {event!r}; supported: {sorted(_HANDLER_EVENTS)}"
            )
        token = next(self._counter)
        self._subs[token] = _Subscription(token, event, callback, owner, ephemeral)
        self._events.setdefault(event, []).append(token)
        self._ensure_handler(_HANDLER_EVENTS[event])
        if event in _STATE_EVENTS and event not in self._last_states:
            # The baseline, so the first depsgraph fire dispatches only a real change.
            self._last_states[event] = self._read_state(event)
        return token

    def unsubscribe(self, token: int) -> None:
        """Remove a single subscription by *token*."""
        self._suppressed.pop(token, None)
        sub = self._subs.pop(token, None)
        if sub is None:
            return
        tokens = self._events.get(sub.event)
        if tokens:
            try:
                tokens.remove(token)
            except ValueError:
                pass
            if not tokens:
                del self._events[sub.event]
        self._prune_handler(_HANDLER_EVENTS[sub.event])

    def unsubscribe_all(self, owner: Any) -> None:
        """Remove every subscription registered under *owner*."""
        for token in [t for t, s in self._subs.items() if s.owner is owner]:
            self.unsubscribe(token)

    def connect_cleanup(self, widget, owner: Any) -> None:
        """Connect *widget*.destroyed → :meth:`unsubscribe_all` for *owner* (Qt).

        Safe to call multiple times for the same *widget* / *owner* pair, and several
        owners may share one widget — each gets its own cleanup. The Qt signal is used
        directly (no import) so this stays headless-safe until a real widget is passed.
        """
        pair = (id(widget), id(owner))
        if pair in self._cleanup_pairs:
            return
        self._cleanup_pairs.add(pair)
        widget.destroyed.connect(lambda *_: self._on_widget_destroyed(pair, owner))

    def suppress(self, token: int) -> None:
        """Temporarily silence a subscription without removing it.

        Counted: each ``suppress`` needs a matching :meth:`resume`, so
        nested/overlapping suppressions compose (prefer :meth:`suppressed`).
        """
        if token in self._subs:
            self._suppressed[token] = self._suppressed.get(token, 0) + 1

    def resume(self, token: int) -> None:
        """Undo one :meth:`suppress`; the subscription re-enables at zero."""
        count = self._suppressed.get(token, 0)
        if count <= 1:
            self._suppressed.pop(token, None)
        else:
            self._suppressed[token] = count - 1

    @contextlib.contextmanager
    def suppressed(self, *tokens: Optional[int]) -> Iterator[None]:
        """Silence *tokens* for the duration of a ``with`` block (mirror of mayatk).

        Replaces the manual ``suppress`` / ``try``/``finally`` ``resume`` dance around
        scene-mutating code. ``None`` tokens are skipped, and tokens already suppressed
        on entry stay suppressed on exit — suppression is counted, so nested and
        overlapping blocks compose correctly.

        Divergence from mayatk: resume is immediate. Blender's ``bpy.app.handlers``
        fire synchronously inside the mutating call, so everything raised in the block
        has already been (silently) dispatched by exit — mayatk instead defers resume
        to idle because Maya queues scriptJob dispatch until then.
        """
        active = [t for t in tokens if t is not None]
        for token in active:
            self.suppress(token)
        try:
            yield
        finally:
            for token in active:
                self.resume(token)

    def status(self) -> Dict[str, Any]:
        """Snapshot of installed handlers and current subscriptions."""
        return {
            "installed_handlers": sorted(self._handlers),
            "subscriptions": [
                {
                    "token": s.token,
                    "event": s.event,
                    "owner": repr(s.owner),
                    "ephemeral": s.ephemeral,
                    "suppressed": s.token in self._suppressed,
                }
                for s in self._subs.values()
            ],
        }

    def print_status(self) -> None:
        """Pretty-print :meth:`status` for interactive debugging."""
        s = self.status()
        print("ScriptJobManager status")
        print(
            f"  installed handlers ({len(s['installed_handlers'])}): {s['installed_handlers']}"
        )
        print(f"  subscriptions ({len(s['subscriptions'])}):")
        for sub in s["subscriptions"]:
            flags = [
                f
                for f, on in (
                    ("ephemeral", sub["ephemeral"]),
                    ("suppressed", sub["suppressed"]),
                )
                if on
            ]
            tag = f" ({', '.join(flags)})" if flags else ""
            print(f"    #{sub['token']} {sub['event']} owner={sub['owner']}{tag}")

    def teardown(self) -> None:
        """Remove every installed master handler and drop all subscriptions."""
        for name in list(self._handlers):
            self._remove_handler(name)
        self._subs.clear()
        self._events.clear()
        self._suppressed.clear()
        self._cleanup_pairs.clear()

    # -------------------------------------------------------------- internals
    def _ensure_handler(self, name: str) -> None:
        """Install the ``@persistent`` master handler for the bpy handler list *name*."""
        if name in self._handlers:
            return
        try:
            import bpy
        except ImportError:
            # No Blender runtime (e.g. the Qt-only .venv harness loading panels
            # whose slots subscribe at init).  The subscription bookkeeping is
            # already recorded; ``name`` stays out of ``_handlers``, so the
            # next subscribe under a real runtime installs the master handler.
            return

        events = [e for e, h in _HANDLER_EVENTS.items() if h == name]

        @bpy.app.handlers.persistent
        def _master(*_args, _events=tuple(events)):
            for event in _events:
                if event in _SELECTION_EVENTS:
                    current = self._current_selection()
                    if current == self._last_selection:
                        continue
                    self._last_selection = current
                elif event in _STATE_EVENTS:
                    if not self._events.get(event):
                        continue  # nobody listens: no state read per depsgraph update
                    state = self._read_state(event)
                    if state == self._last_states.get(event):
                        continue
                    self._last_states[event] = state
                self._dispatch(event)

        getattr(bpy.app.handlers, name).append(_master)
        self._handlers[name] = _master
        if name == "depsgraph_update_post":
            # Seed the baseline so the first depsgraph fire dispatches SelectionChanged only on a
            # genuine change (not on the selection that already existed at subscribe time).
            self._last_selection = self._current_selection()

    def _prune_handler(self, name: str) -> None:
        """Remove the master handler for *name* once no event maps to a live subscription."""
        if any(_HANDLER_EVENTS[s.event] == name for s in self._subs.values()):
            return
        self._remove_handler(name)

    def _remove_handler(self, name: str) -> None:
        """Detach and forget the master handler for bpy handler list *name* (best effort)."""
        fn = self._handlers.pop(name, None)
        if fn is None:
            return
        try:
            import bpy

            handler_list = getattr(bpy.app.handlers, name)
            if fn in handler_list:
                handler_list.remove(fn)
        except Exception as exc:  # pragma: no cover - defensive
            logger.debug(
                "ScriptJobManager: failed to remove %r handler (%s)", name, exc
            )

    def _dispatch(self, event: str) -> None:
        """Dispatch *event* to its current subscribers, then prune ephemerals on scene change."""
        for token in list(self._events.get(event, [])):
            if token in self._suppressed:
                continue
            sub = self._subs.get(token)
            if sub is not None:
                try:
                    sub.callback()
                except Exception:
                    logger.warning(
                        "ScriptJobManager: %r listener error (owner=%r)",
                        event,
                        sub.owner,
                        exc_info=True,
                    )
        if event in _SCENE_CHANGE_EVENTS:
            self._prune_ephemerals()

    def _current_selection(self) -> FrozenSet[str]:
        """The selected-object name set (for SelectionChanged diffs), via the shared
        ``selected_objects`` reader so the selection idiom stays single-sourced."""
        from blendertk.core_utils._core_utils import CoreUtils

        try:
            return frozenset(o.name for o in CoreUtils.selected_objects())
        except Exception:
            return self._last_selection

    def _read_state(self, event: str) -> Any:
        """The state a :data:`_STATE_EVENTS` *event* watches; its last value when it
        cannot be read (no scene)."""
        try:
            return getattr(self, _STATE_EVENTS[event])()
        except Exception:  # noqa: BLE001 - a handler must never raise
            return self._last_states.get(event)

    @staticmethod
    def _current_linear_unit() -> Tuple:
        """The scene's unit system, length unit and scale (``linearUnitChanged``)."""
        import bpy

        units = bpy.context.scene.unit_settings
        return (units.system, units.length_unit, units.scale_length)

    @staticmethod
    def _current_time_unit() -> Tuple:
        """The scene's frame rate as ``(fps, fps_base)`` (``timeUnitChanged``)."""
        import bpy

        render = bpy.context.scene.render
        return (render.fps, render.fps_base)

    def _prune_ephemerals(self) -> None:
        """Remove every ephemeral subscription (scene changed)."""
        for token in [t for t, s in self._subs.items() if s.ephemeral]:
            self.unsubscribe(token)

    def _on_widget_destroyed(self, pair: Tuple[int, int], owner: Any) -> None:
        """Qt widget destroyed → clean up all of *owner*'s subscriptions."""
        self._cleanup_pairs.discard(pair)
        self.unsubscribe_all(owner)
