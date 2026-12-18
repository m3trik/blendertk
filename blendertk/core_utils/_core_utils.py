# !/usr/bin/python
# coding=utf-8
"""Core blendertk utilities — the cross-cutting decorators and context helpers.

Mirrors the mayatk ``CoreUtils`` public surface (``btk.undoable`` ↔ ``mtk.undoable``) so the
shared tentacle slots stay branch-free; the environment info is ``EnvUtils.get_env_info``, as
mayatk's is.

``import bpy`` is deferred into the call bodies so importing this module (and resolving
the package surface) never requires a running Blender — matching the ecosystem's
no-import-side-effects rule.
"""

import inspect
import os
import re
from contextlib import contextmanager
from functools import wraps
from typing import Any, Callable, List

import pythontk as ptk

_DUP_SUFFIX_RE = re.compile(r"\.\d{3,}$")


# NOTE: ``export_selection_fbx`` moved to ``env_utils/fbx_utils.py`` (consolidated into
# ``FbxUtils`` with ``import_fbx``, mirroring mayatk's FBX home). Reached as
# ``btk.FbxUtils.export_selection_fbx`` (class-only — a generic ``export`` would collide flat).


class _CoreUtilsInternal(object):
    """Internal helpers for CoreUtils."""

    #: ``{import_name: module}`` that PROVES an ensured package imports, for a package
    #: whose top level imports fine while its compiled core does not. Pillow's
    #: ``PIL/__init__`` is pure Python and ``PIL.Image`` loads ``_imaging``: a wheel
    #: built for another CPython (a 4.x profile carried to 5.1 by *Load Previous
    #: Settings*) imports ``PIL`` and fails ``PIL.Image``. Every other name is proven
    #: by importing it: ``cv2`` / ``numpy`` load their binaries in ``__init__``.
    _IMPORT_PROBES = {"PIL": "PIL.Image"}

    #: Environment variable naming the on-demand install dir in place of the
    #: profile's ``scripts/addons/modules`` (:meth:`_engine_install_dirs`).
    PACKAGES_DIR_ENV = "BLENDERTK_PACKAGES_DIR"

    #: Set once :meth:`CoreUtils.undo_push` has warned that a push failed (once per session).
    _undo_push_warned = False

    @staticmethod
    def _slot_fcurves(action, slot=None):
        """The fcurves of ``action`` (slot-aware): the kernel's, so every layer
        reads an action the one way (``AnimUtils`` builds on it).

        Blender 4.4+ actions are *slotted/layered* — 5.x drops the legacy flat ``action.fcurves``
        entirely, so keys live in per-slot channelbags (``layers → strips → channelbag(slot)``).
        The layers are read first: on 4.4-5.0 ``action.fcurves`` survives only as a proxy
        for the FIRST slot, so read first it handed every slot of a multi-slot action the
        first slot's curves. The legacy accessor serves an action with no layers (pre-4.4).
        """
        layers = getattr(action, "layers", None)
        if not layers:
            legacy = getattr(action, "fcurves", None)
            return list(legacy) if legacy is not None else []
        out = []
        for layer in layers:
            for strip in layer.strips:
                if slot is not None:
                    cb = strip.channelbag(slot)
                    if cb is not None:
                        out.extend(cb.fcurves)
                else:
                    out.extend(fc for cb in strip.channelbags for fc in cb.fcurves)
        return out

    @staticmethod
    def _remove_fcurve(action, slot, fc):
        """Remove ``fc`` from ``action`` (slot-aware — legacy flat list or per-slot
        channelbag): the kernel's remover, beside its reader (``AnimUtils`` builds on it).

        Returns ``True`` when the curve was found and removed, ``False`` when it was
        not there: a caller reporting "did anything change" has to tell those apart,
        and a bare ``return`` cannot. Layers first, as :meth:`_slot_fcurves` reads
        them (4.4-5.0's ``action.fcurves`` is a first-slot proxy).
        """
        layers = getattr(action, "layers", None)
        if not layers:
            legacy = getattr(action, "fcurves", None)
            if legacy is None or fc not in list(legacy):
                return False
            legacy.remove(fc)
            return True
        for layer in layers:
            for strip in layer.strips:
                bags = [strip.channelbag(slot)] if slot is not None else list(strip.channelbags)
                for cb in bags:
                    if cb is not None and fc in list(cb.fcurves):
                        cb.fcurves.remove(fc)
                        return True
        return False

    @staticmethod
    def _animating(ad):
        """``(action, slot)`` that animates the ID owning *ad*, or ``(None, None)``.

        A slotted action (Blender 4.4+) animates an ID only through the slot
        assigned to it. Assigning an action whose slots all belong to other
        IDs leaves the new holder with NO slot, and Blender does not animate
        it -- so reading "no slot" as "every channelbag" (what
        :meth:`_slot_fcurves` does for an action-wide read) reached other
        IDs' channels: key edits through the holder moved the owner's keys.
        A legacy action has no slots and animates as before.
        """
        action = getattr(ad, "action", None) if ad is not None else None
        if action is None:
            return None, None
        slot = getattr(ad, "action_slot", None)
        if slot is None and len(getattr(action, "slots", None) or ()):
            return None, None
        return action, slot

    @staticmethod
    def _recompile_drivers(objects=None):
        """Force-recompile the drivers on *objects* (default: every object carrying one).

        A script-built driver caches a stale compile until its expression is re-assigned in a
        step separate from its creation, after the depsgraph has settled its relations -- and
        an undo push re-stales it. The one definition behind ``RigUtils.refresh_drivers`` and
        :meth:`CoreUtils.undo_checkpoint`.
        """
        import bpy

        if objects is None:
            objects = [o for o in bpy.data.objects if o.animation_data]
        # A target's evaluated copy holds what it had at its last update, and
        # a custom property set from Python tags nothing: a driver reading one
        # a rig just added read it as missing, divided by zero and stayed
        # invalid (measured: a wheel rig's height). Tagged, the update below
        # brings each target's copy current.
        for obj in objects:
            ad = getattr(obj, "animation_data", None)
            for d in ad.drivers if ad else ():
                for var in d.driver.variables:
                    for target in var.targets:
                        if target.id is not None:
                            target.id.update_tag()
        bpy.context.view_layer.update()  # settle new drivers + relations first
        for obj in objects:
            ad = getattr(obj, "animation_data", None)
            for d in ad.drivers if ad else ():
                d.driver.expression = d.driver.expression  # re-assign -> recompile

    @staticmethod
    def _object_mode(fn):
        """Run ``fn`` in OBJECT mode, restoring the caller's prior mode afterward.

        Blender's object operators (``transform_apply``, ``origin_set``, ``modifier_apply``) require
        OBJECT mode and raise from a component/edit context. This guard makes the helpers that wrap
        them safe to call from anywhere. Shared by ``xform_utils`` and ``edit_utils``.

        The whole body runs under :func:`window_context_override`: the guarded helpers (and the
        ``mode_set`` calls here) invoke operators whose poll/exec read *screen-context* members
        (``edit_object``, ``selected_editable_objects``), which are dead when tentacle drives a slot
        from its Qt event-pump timer (``bpy.context.window`` is ``None``) — the mode switch itself
        poll-failed from Edit Mode in exactly that state. The override is a no-op when a window is
        already active, so decorated helpers stay headless-safe.
        """

        @wraps(fn)
        def wrapper(*args, **kwargs):
            import bpy

            with CoreUtils.window_context_override():
                view_layer = bpy.context.view_layer
                active = view_layer.objects.active
                prior = getattr(active, "mode", "OBJECT")
                if prior != "OBJECT":
                    bpy.ops.object.mode_set(mode="OBJECT")
                try:
                    return fn(*args, **kwargs)
                finally:
                    if prior != "OBJECT" and active is not None:
                        # fn may have re-activated one of its targets (the helpers select what they
                        # operate on); mode_set acts on the ACTIVE object, so restore the caller's
                        # active first or the wrong object ends up in edit mode.
                        try:
                            view_layer.objects.active = active
                            bpy.ops.object.mode_set(mode=prior)
                        except (RuntimeError, ReferenceError):
                            pass  # active was deleted by fn, or the mode no longer applies

        return wrapper

    @staticmethod
    def _blender_python_exe():
        """Blender's *bundled* Python interpreter (``sys.executable`` is the Blender binary, not a
        python — so it can't be driven with ``-m pip``). Looks in ``<sys.prefix>/bin`` for the
        python launcher; falls back to ``sys.executable``. The one copy: the Qt bootstrap
        (``QtBootstrap`` / ``QtRuntime``) and ``EnvUtils.python_executable`` call it."""
        import sys

        for name in ("python.exe", "python3.exe", "python", "python3"):
            exe = os.path.join(sys.prefix, "bin", name)
            if os.path.isfile(exe):
                return exe
        return sys.executable

    @staticmethod
    def _engine_install_dirs():
        """(target, legacy) provisioning dirs for on-demand installs, from ``bpy``.

        *target* is ``<user scripts>/addons/modules`` — Blender puts it on
        ``sys.path`` natively (even before it exists) **after** the bundled
        site-packages, so nothing provisioned there can ever shadow a dist
        Blender ships (probed 2026-08-24: idx 11 vs bundled idx 9). *legacy* is
        the old ``<user scripts>/modules`` target — that one sits at ``sys.path``
        index 0, AHEAD of the bundled site-packages, which is exactly the
        shadowing hazard the move exists to close.

        ``BLENDERTK_PACKAGES_DIR`` names *target* instead (created): a test run
        (``tests/run_tests.py``) points it into its temp root, so provisioning
        under test never writes the user's profile -- what the profile already
        holds stays on ``sys.path``, read-only.

        Raises whatever ``bpy`` raises outside Blender — callers gate on that.
        """
        import os
        import bpy

        legacy = os.path.join(bpy.utils.user_resource("SCRIPTS"), "modules")
        pinned = os.environ.get(_CoreUtilsInternal.PACKAGES_DIR_ENV)
        if pinned:
            os.makedirs(pinned, exist_ok=True)
            return os.path.normpath(pinned), os.path.normpath(legacy)
        target = bpy.utils.user_resource("SCRIPTS", path="addons/modules", create=True)
        return os.path.normpath(target), os.path.normpath(legacy)

    @staticmethod
    def _ensure_packages(pkgs, add_to_path=True):
        """Install any of ``{pip_spec: import_name}`` that is not importable.

        Blender's provisioning policy, package-agnostic: resolver-aware install
        into the per-version ``addons/modules`` dir (natively on ``sys.path`` at
        TAIL precedence — see :meth:`_engine_install_dirs`), driven against
        Blender's **bundled** interpreter via
        :meth:`pythontk.PackageManager.install_targeted` — pip's own resolver
        plans against the bundled site-packages, so a dep Blender already ships
        (numpy) is never re-downloaded or duplicated the way a raw
        ``pip install --target`` would. Then re-resolve importability.
        Backs both :meth:`CoreUtils.ensure_packages` and the Pillow-specific
        :meth:`CoreUtils.ensure_image_deps`.
        """
        import os
        import re
        import sys
        import shutil
        import logging
        import importlib
        import importlib.util

        def _importable(imp):
            # Proven by IMPORTING, not ``find_spec``: a package can be found and still
            # not import (see ``_IMPORT_PROBES``), which read as available and so was
            # never provisioned.
            try:
                importlib.import_module(_CoreUtilsInternal._IMPORT_PROBES.get(imp, imp))
                return True
            except Exception:
                return False

        def _available():
            return [imp for imp in pkgs.values() if _importable(imp)]

        def _found_at(imp):
            """Where the top-level package is found, or None."""
            try:
                spec = importlib.util.find_spec(imp.split(".")[0])
            except (ImportError, ValueError):
                return None
            if spec is None:
                return None
            return spec.origin or next(
                iter(spec.submodule_search_locations or []), None
            )

        available = _available()
        missing = [spec for spec, imp in pkgs.items() if imp not in available]
        if not missing:
            return available

        try:
            install_dir, legacy_dir = _CoreUtilsInternal._engine_install_dirs()
        except Exception:
            # Not in Blender — the caller's interpreter must supply these.
            return available

        log = logging.getLogger(__name__)
        try:
            if any(n.endswith(".dist-info") for n in os.listdir(legacy_dir)):
                # Installs from the pre-2026-08 policy: they sit AHEAD of the
                # bundled site-packages and can shadow dists Blender ships.
                log.warning(
                    f"[ensure_packages] pip-installed content found in the legacy "
                    f"top-precedence dir {legacy_dir!r}; it can shadow Blender's "
                    f"bundled packages — consider moving it to {install_dir!r}."
                )
        except OSError:
            pass

        # Found but not importable: while its dist-info sits in the install dir, pip's
        # plan reads it as satisfied and installs nothing. Drop that dist-info so the
        # plan installs this interpreter's build, whose --upgrade apply replaces the
        # package folder. Only in OUR dir: a copy elsewhere is reported, not touched.
        broken = {}
        root = os.path.normcase(os.path.normpath(install_dir))
        for spec, imp in pkgs.items():
            where = _found_at(imp) if spec in missing else None
            if not where:
                continue
            broken[spec] = imp
            if not os.path.normcase(os.path.normpath(where)).startswith(root + os.sep):
                log.warning(
                    f"[ensure_packages] {imp!r} is found at {where!r} but does not "
                    "import (built for another Python?); it lies outside "
                    f"{install_dir!r}, so it is left for you to remove."
                )
                continue
            dist = re.sub(
                r"[-_.]+", "_", re.match(r"\s*([\w.-]+)", spec).group(1)
            ).lower()
            try:
                entries = os.listdir(install_dir)
            except OSError:
                entries = []
            for entry in entries:
                name = entry[: -len(".dist-info")].rpartition("-")[0]
                if (
                    entry.endswith(".dist-info")
                    and re.sub(r"[-_.]+", "_", name).lower() == dist
                ):
                    log.info(
                        f"[ensure_packages] {imp!r} does not import; reinstalling "
                        f"({entry} dropped)."
                    )
                    shutil.rmtree(os.path.join(install_dir, entry), ignore_errors=True)

        pm = ptk.PackageManager(python_path=_CoreUtilsInternal._blender_python_exe())
        try:
            pm.install_targeted(missing, install_dir)
        except Exception as error:
            # The actual install is reported by the importability re-check
            # below, so a pip-layer complaint is debug-level.
            log.debug(f"[ensure_packages] pip note for {missing!r}: {error}")

        # Trust the import, not the exit code: make the dir importable and re-resolve.
        # APPEND, never insert(0): the bundled site-packages must keep import
        # precedence over anything provisioned here.
        # normcase as well as normpath: Windows paths differing only in case are the
        # same dir, and appending a second spelling would shadow-by-duplicate.
        if add_to_path:
            seen = {os.path.normcase(os.path.normpath(q)) for q in sys.path}
            if os.path.normcase(install_dir) not in seen:
                sys.path.append(install_dir)
        # The failed import left the broken package half-imported; a stale module
        # (its version stamp, say) would fail the fresh build's own checks.
        for top in {imp.split(".")[0] for imp in broken.values()}:
            for name in [n for n in sys.modules if n == top or n.startswith(top + ".")]:
                del sys.modules[name]
        importlib.invalidate_caches()
        return _available()

    @staticmethod
    def _rebind_pil_globals():
        """Re-bind PIL globals in pythontk's already-imported image modules.

        pythontk's image modules do ``try: from PIL import Image …; except: Image = None`` *at import
        time*. In Blender ``import pythontk`` runs at startup — before :func:`ensure_image_deps` can
        provision Pillow — so those modules cache ``Image = None`` and the already-loaded
        ``ImgUtils`` / ``MapFactory`` classes keep seeing "no PIL" even once it's installed and on
        ``sys.path``. Patch the un-provisioned names in place (never clobbering a working binding) —
        surgical, and avoids a fragile module reload that would desync the cached ``ptk.MapFactory``
        reference.

        Two passes, because there are two un-provisioned states:

        * **``None``** — the guard created the name. Repaired across *every* loaded ``pythontk``
          module, not a hand-listed few: six modules carry such a guard today (``_img_utils``,
          ``_map_factory``, ``processor``, ``map_optimizer``, ``mask_generator``,
          ``ktx2_encoder``) and a list would go stale the next time one is added. Only a name the
          module itself set to ``None`` is touched, so this can't reach anything it shouldn't.
        * **absent** — the guard imported the name but never bound it (a pre-2026-08-21 pythontk
          assigns only ``Image = None`` for a six-name import). An undefined name is a ``NameError``
          at its call site that the ``None`` pass can never reach — it is what stopped the Material
          Converter packing Metallic/Smoothness *with Pillow installed*. pythontk binds them all now;
          blendertk runs against whatever pythontk the user has, so repair it here too, for the
          modules known to have carried that shape.
        """
        import sys

        try:
            from PIL import (
                Image,
                ImageOps,
                ImageEnhance,
                ImageFilter,
                ImageChops,
                ImageDraw,
                ImageMode,
            )
        except Exception:
            return
        names = {
            "Image": Image,
            "PILImage": Image,
            "ImageOps": ImageOps,
            "ImageEnhance": ImageEnhance,
            "ImageFilter": ImageFilter,
            "ImageChops": ImageChops,
            "ImageDraw": ImageDraw,
            "ImageMode": ImageMode,
        }
        # Both passes read ``mod.__dict__`` rather than ``getattr``: that is the exact
        # question being asked (did this module itself bind the name?), and it cannot be
        # answered by a lazy ``__getattr__`` — which pythontk's package roots DO install
        # (``bootstrap_package(allow_getattr=True)``), so a getattr sweep would run their
        # resolver once per miss per module, and this helper promises never to raise.
        # Pass 1 — every loaded pythontk module, None-valued names only.
        for modname, mod in list(sys.modules.items()):
            if mod is None or not (
                modname == "pythontk" or modname.startswith("pythontk.")
            ):
                continue
            globals_ = mod.__dict__
            for name, obj in names.items():
                # Bound BY THIS MODULE and bound to None -- an absent name is pass
                # 2's case, and binding it here would inject PIL names into modules
                # that never imported them.
                if name in globals_ and globals_[name] is None:
                    setattr(mod, name, obj)
        # Pass 2 — the multi-name guards, whose unbound names pass 1 cannot see.
        for modname in (
            "pythontk.img_utils._img_utils",
            "pythontk.core_utils.engines.textures.map_factory._map_factory",
            "pythontk.core_utils.engines.textures.map_factory.processor",
        ):
            mod = sys.modules.get(modname)
            if mod is None:
                continue
            for name, obj in names.items():
                if name not in mod.__dict__:
                    setattr(mod, name, obj)

    @staticmethod
    def _layer_objects(vl) -> list:
        """*vl*'s objects, resynced and free of ``None``.

        Reading the active object resyncs the layer; iterating ``objects`` does not.
        Measured: an object whose collection links changed (visible_override's temporary
        master link) was missing from the iteration, and after ``bpy.data.objects.remove``
        a stale entry read ``None``.
        """
        if vl is None:
            return []
        _ = vl.objects.active  # the resync
        return [o for o in vl.objects if o is not None]

    @staticmethod
    def _active_view_layer():
        """The active view layer, resolved **without** depending on a context *window*.

        ``bpy.context.selected_objects`` / ``active_object`` are *screen-context* members: they are
        populated only when ``bpy.context.window`` is non-``None``. tentacle drives the Blender slots
        from Qt events delivered inside a ``bpy.app.timers`` callback (see
        ``QtRuntime.start_pump``) — a context whose ``window`` is frequently ``None`` (proven:
        with ``window=None`` those members return ``[]`` / ``None`` while a cube is selected). The view
        layer is window-independent, so reading selection through ``view_layer.objects`` is correct from
        that context. Falls back to the scene's first view layer if even ``context.view_layer`` is unset.

        Resolved under :func:`CoreUtils.window_context_override`, so it is BY CONSTRUCTION the layer
        every operator run under that override acts on. Without a window, ``context.view_layer`` is
        the scene's *default* layer, not the one the window shows (measured: a two-layer scene read
        the default layer's selection while the override's operators acted on the window's). The
        override is a no-op when a window is in context, so this is ``context.view_layer`` there.
        """
        import bpy

        with CoreUtils.window_context_override():
            vl = getattr(bpy.context, "view_layer", None)
        if vl is not None:
            return vl
        scene = getattr(bpy.context, "scene", None)
        view_layers = getattr(scene, "view_layers", None) if scene else None
        return view_layers[0] if view_layers else None

    @staticmethod
    def _evaluated_depsgraph():
        """The evaluated depsgraph of the view layer the window shows (see
        :func:`_active_view_layer`).

        Windowless, ``bpy.context.evaluated_depsgraph_get()`` is the scene's DEFAULT
        layer's depsgraph, and a collection excluded there is never evaluated in it:
        ``evaluated_get`` then returns the ORIGINAL object, so a modifier stack reads as
        its base mesh (measured: a subdivided cube counted 12 triangles, not 48). Taken
        under :func:`CoreUtils.window_context_override`, the same override every
        operator runs under; the depsgraph outlives the override (the scene owns it).
        """
        import bpy

        with CoreUtils.window_context_override():
            return bpy.context.evaluated_depsgraph_get()

    @staticmethod
    def _mesh_face_counts(mesh) -> tuple[int, int]:
        """Fan-triangle and ngon counts for one mesh datablock, in a single C-level fetch.

        The naive form (``sum(max(len(p.vertices) - 2, 0) for p in me.polygons)``) pays a
        Python-level RNA property read per polygon and was reimplemented at five call sites.
        ``polygons.foreach_get("loop_total", buf)`` pulls every per-face corner count in ONE
        call, so the arithmetic vectorizes: measured 6-12x faster on 10k-100k-poly meshes
        (see the fan-count parity test in ``tests/test_core_utils.py``).

        The counts are exactly those of the loop form: a polygon fan-triangulates into
        ``n - 2`` triangles, and a face with more than four corners is an ngon.

        Parameters:
            mesh: A ``bpy.types.Mesh`` datablock (``obj.data``). ``None``, an object with no
                ``polygons``, or an empty mesh yields ``(0, 0)``. A non-bpy sequence (test
                double) falls back to the per-face read.

        Returns:
            ``(triangles, ngons)``.
        """
        polys = getattr(mesh, "polygons", None)
        if polys is None:
            return 0, 0
        count = len(polys)
        if not count:
            return 0, 0
        foreach_get = getattr(polys, "foreach_get", None)
        if foreach_get is None:  # mock/test double -- no RNA buffer protocol
            totals = [len(getattr(p, "vertices", ())) for p in polys]
            return sum(max(n - 2, 0) for n in totals), sum(1 for n in totals if n > 4)

        import numpy as np

        totals = np.empty(count, dtype=np.int32)
        foreach_get("loop_total", totals)
        return int(np.maximum(totals - 2, 0).sum()), int((totals > 4).sum())


class _UndoChunkHandle:
    """What :meth:`CoreUtils.undo_chunk` yields: ``cancel()`` skips the step's push."""

    __slots__ = ("cancelled",)

    def __init__(self):
        self.cancelled = False

    def cancel(self) -> None:
        """Push no undo step for this chunk (its body changed nothing)."""
        self.cancelled = True


class CoreUtils(ptk.CoreUtils, _CoreUtilsInternal):
    """Blender ``CoreUtils`` — extends pythontk's DCC-agnostic ``CoreUtils`` (mirrors
    ``mayatk.CoreUtils(ptk.CoreUtils, ...)``), inheriting the shared helpers and adding the
    Blender-specific ones rather than duplicating logic (SSoT).

    The Blender helpers are also exposed module-level (``btk.undoable``) so slots can call
    either form, matching mayatk.
    """

    @staticmethod
    def strip_dup_suffix(name: str) -> str:
        """Strip Blender's ``.NNN`` name-collision suffix (``Cube.001`` -> ``Cube``).

        Blender appends ``.001``/``.002``/… when a new datablock's name collides with an existing
        one (``.1000`` past ``.999``, measured on 5.1); this returns the base name. The single
        SSoT for that convention across blendertk (used by the scene exporter's duplicate-name
        guard and the hierarchy sync's pull matching).
        """
        return _DUP_SUFFIX_RE.sub("", name)

    @staticmethod
    def animating_fcurves(owner) -> list:
        """The fcurves animating *owner* (an object, a node tree, any ID with
        ``animation_data``): its action's, through the slot assigned to it
        (Blender 4.4+), a legacy action's own; empty when nothing animates it.
        The kernel's reader, for a part below ``anim_utils`` (``AnimUtils.get_fcurves``
        reads many owners and passes fcurves through)."""
        action, slot = _CoreUtilsInternal._animating(getattr(owner, "animation_data", None))
        return _CoreUtilsInternal._slot_fcurves(action, slot) if action is not None else []

    @staticmethod
    def remove_animating_fcurve(owner, fc) -> bool:
        """Remove *fc* from the action animating *owner*, through the slot
        assigned to it (as :meth:`animating_fcurves` reads it). The kernel's
        remover, for a part below ``anim_utils``.

        Returns:
            True when the curve was there and is gone, False when it was not
            (or nothing animates *owner*).
        """
        action, slot = _CoreUtilsInternal._animating(getattr(owner, "animation_data", None))
        return action is not None and _CoreUtilsInternal._remove_fcurve(action, slot, fc)

    @staticmethod
    def all_ids(library=None) -> list:
        """Every datablock in the file, across every ID collection -- or only
        those still linked from *library* when given (``make_library_local``
        empties it pass by pass; the scene-data read removes what it linked).
        """
        import bpy

        found = []
        for attr in dir(bpy.data):
            coll = getattr(bpy.data, attr, None)
            if getattr(coll, "rna_type", None) is None or not hasattr(coll, "__iter__"):
                continue
            try:
                items = list(coll)
            except TypeError:
                continue
            found.extend(
                db
                for db in items
                if hasattr(db, "session_uid")
                and (library is None or getattr(db, "library", None) == library)
            )
        return found

    @staticmethod
    @contextmanager
    def suspended_refresh():
        """Hold the viewport still for a bulk operation (mirror of mayatk's
        ``CoreUtils.suspended_refresh``). Blender never redraws mid-script -- a Python call
        holds the UI until it returns -- so there is nothing to suspend: the block runs as it
        is, and a caller shared with Maya wraps it unchanged."""
        yield

    @staticmethod
    @contextmanager
    def undo_chunk(name: str = ""):
        """Collapse every change made inside the block into ONE Blender undo step.

        Context-manager mirror of mayatk's ``CoreUtils.undo_chunk`` (name + behavior,
        not mechanism) so the shared tentacle slots — and controllers ported from
        mayatk — can wrap a mutation sequence with ``with undo_chunk():`` unchanged.

        Blender exposes no Python-callable "begin/end undo group" bracket (``bpy.ops.ed``
        has ``undo``/``undo_history``/``undo_push``/``undo_redo`` only — verified live).
        The documented technique for collapsing a mixed raw-``bpy.data`` + operator-call
        sequence into one step is to toggle ``bpy.context.preferences.edit.use_global_undo``
        off for the duration (which suppresses the steps nested operators would each push,
        without disabling the operators) and push exactly one consolidated step on exit.
        A no-op outside Blender (headless import / no ``bpy``).

        Yields a handle whose ``cancel()`` skips that push -- the twin of Maya discarding an
        EMPTY chunk, which Blender never does on its own: an edit that turns out to have
        changed nothing calls it so no empty step lands in the user's history.  Only for
        a body that really changed nothing; anything it did change would ride into the
        next step instead.  ``with undo_chunk():`` callers that ignore the handle are
        unaffected.
        """
        handle = _UndoChunkHandle()
        try:
            import bpy
        except Exception:
            bpy = None
        prefs = None
        prior_global_undo = None
        if bpy is not None:
            try:
                prefs = bpy.context.preferences.edit
                prior_global_undo = prefs.use_global_undo
                prefs.use_global_undo = False
            except Exception:
                prefs = None
        try:
            yield handle
        finally:
            if prefs is not None:
                try:
                    prefs.use_global_undo = prior_global_undo
                except Exception:
                    pass
            if bpy is not None and not handle.cancelled:
                CoreUtils.undo_push(name)

    @staticmethod
    def undo_push(message: str = "") -> bool:
        """Push ONE Blender undo step from whatever context the caller runs in.

        The one push every blendertk undo goes through (:meth:`undo_chunk`, :meth:`undoable`,
        :meth:`undo_checkpoint` and the panels). ``ed.undo_push`` polls for a window, and a Qt
        panel's slot runs inside GHOST's native message dispatch -- the way Qt input reaches
        it -- where ``bpy.context.window`` and ``screen`` are ``None``. The push failed its
        poll there, every caller swallowed it, and the edit took no step: one Ctrl+Z reverted
        the user's previous operation along with it and Redo dropped the edit (measured, GUI
        Blender 5.1). Pushing under :meth:`window_context_override` lands the step; a context
        that already has a window is left as it is.

        Parameters:
            message (str): The step's name in Edit > Undo History.

        Returns:
            bool: ``True`` if the step was pushed. A push that still fails (no window at all,
            undo unavailable) warns once per session rather than passing silently.
        """
        try:
            import bpy
        except ImportError:
            return False
        try:
            with CoreUtils.window_context_override():
                bpy.ops.ed.undo_push(message=message or "blendertk op")
            return True
        except Exception as error:  # RuntimeError: poll failed, no window at all
            if not _CoreUtilsInternal._undo_push_warned:
                _CoreUtilsInternal._undo_push_warned = True
                import logging

                logging.getLogger(__name__).warning(
                    f"Undo step {message!r} was not recorded ({error}); edits made "
                    "outside a window context may not be undoable this session."
                )
            return False

    @staticmethod
    @contextmanager
    def visible_override(objects):
        """Yield with *objects* temporarily visible, selectable and renderable.

        Hiding is not a property an object-processing operator should have an
        opinion about, but Blender makes it one: ``bpy.ops.object.mode_set``
        refuses a hidden object outright (``poll() ... Cannot edit hidden
        object``), and ``bpy.ops.object.bake`` silently returns an empty image
        for one carrying ``hide_render``. So a single hidden mesh anywhere in a
        batch either kills the whole run or -- worse -- ships a black map for
        itself. Both are wrong: a mesh hidden for authoring convenience (or by
        the visibility manifest the Maya bridge replays, where hiding may be
        *animated* and the object is on screen at some other frame) is still
        part of the export set and still needs its unwrap and its lightmap.

        Scoped deliberately narrow -- the caller reveals ONE object for the
        duration of that object's own operation. Revealing a whole batch would
        let geometry the scene hides start occluding and bouncing light into
        every other object's bake, which is a lighting change, not a fix.

        A collection's own hide flags override the object's, so clearing the
        object's alone is not enough (measured: with the parent collection
        hidden, an object whose every own flag is clear stays out of the
        depsgraph entirely). The remedy is NOT to clear the collection's flags
        -- measured too, and it reveals every OTHER member of that collection,
        which is the contamination this scoping exists to prevent. Instead the
        object is temporarily linked into the scene's master collection, which
        reveals it and nothing else, and unlinked again on the way out.

        Restores every flag it cleared and every link it added, and tolerates
        an object removed inside the block.

        Parameters:
            objects: Object refs (or a single object) to reveal.

        Example:
            >>> with CoreUtils.visible_override(obj):
            ...     bpy.ops.object.mode_set(mode="EDIT")
        """
        import bpy

        restore = []
        linked = []
        # The eye is per VIEW LAYER, and the caller's operator may evaluate either of
        # two: windowless, ``context.view_layer`` is the scene's default layer while
        # an operator run under window_context_override evaluates the window's. So
        # both are cleared (one layer when they coincide, as they do with a window).
        view_layers = []
        for layer in (
            getattr(bpy.context, "view_layer", None),
            _CoreUtilsInternal._active_view_layer(),
        ):
            if layer is not None and layer not in view_layers:
                view_layers.append(layer)
        master = getattr(getattr(bpy.context, "scene", None), "collection", None)
        for obj in ptk.make_iterable(objects):
            if obj is None:
                continue
            for flag in ("hide_viewport", "hide_render", "hide_select"):
                if getattr(obj, flag, False):
                    restore.append((obj, flag, None))
                    setattr(obj, flag, False)
            # A visible path to the object, without touching what else its
            # collections hold. Unconditional rather than conditional on a
            # visibility probe, because no cheap probe covers every case:
            # `visible_get` answers for the VIEWPORT, so a collection carrying
            # only `hide_render` excludes the object from the bake while
            # reading as visible -- and `users_collection` names only the DIRECT
            # parents, so a hidden grandparent would be missed either way. A
            # link/unlink pair is nothing beside a Cycles bake.
            if master is not None and obj.name not in master.objects:
                try:
                    master.objects.link(obj)
                    linked.append(obj)
                except (RuntimeError, ReferenceError):
                    pass
            # The view-layer "eye" is a separate axis from hide_viewport and is
            # the one FBX/USD imports usually set. Cleared AFTER the link, so it
            # also covers the layer-collection entry the link just created.
            for layer in view_layers:
                try:
                    if obj.hide_get(view_layer=layer):
                        restore.append((obj, "hide_get", layer))
                        obj.hide_set(False, view_layer=layer)
                except (RuntimeError, ReferenceError):
                    pass
        try:
            yield
        finally:
            for obj in linked:
                try:
                    master.objects.unlink(obj)
                except (RuntimeError, ReferenceError):
                    pass
            for holder, flag, layer in reversed(restore):
                try:
                    if flag == "hide_get":
                        holder.hide_set(True, view_layer=layer)
                    else:
                        setattr(holder, flag, True)
                except (RuntimeError, ReferenceError, AttributeError):
                    pass

    @staticmethod
    def undoable(fn=None, *, name: str = ""):
        """Wrap ``fn`` so its changes collapse into a single Blender undo step.

        Decorator form of :func:`undo_chunk` — an operator, or an explicit
        ``bpy.ops.ed.undo_push``, marks a restore point; a raw ``bpy.data``/``bmesh``
        edit pushes nothing on its own, but a nested ``bpy.ops`` call (e.g. ``nla.bake``,
        ``bl_options={'REGISTER', 'UNDO'}``) pushes its OWN step the moment it finishes.
        So ``fn`` mixing raw edits with operator calls would otherwise leave several
        separate undo-stack entries instead of one.  Delegates to :func:`undo_chunk`
        so the toggle-and-push technique has a single definition.

        The step is named *name* -- what Edit > Undo History reads, the phrase
        mayatk's twin gives Maya's Edit menu (``@CoreUtils.undoable(name="Bake
        Lightmaps")``) -- else for ``fn``.
        """

        def decorate(func):
            @wraps(func)
            def wrapper(*args, **kwargs):
                with CoreUtils.undo_chunk(
                    name or getattr(func, "__name__", "blendertk op")
                ):
                    return func(*args, **kwargs)

            return wrapper

        return decorate(fn) if fn is not None else decorate

    @staticmethod
    def undo_checkpoint(fn):
        """Like :func:`undoable` -- ``fn`` is ONE undo step -- for a body that builds **drivers**.

        A script-built driver only compiles correctly once its expression is re-assigned as
        the *last* driver op (see ``RigUtils.refresh_drivers``), and an undo push re-stales it
        (measured: refresh-then-push reads 0, push-then-refresh works). So the step is pushed
        after ``fn`` -- nested steps folding into it, as in :func:`undo_chunk` -- and the
        drivers are recompiled after the push.

        The push used to come BEFORE ``fn``, so no step held the build. One Undo then re-read
        only the datablocks that differed between two steps, and a tube rig's bind -- the
        parent and Armature modifier ``parent_set`` put on the EXISTING mesh -- survived it
        while the armature it pointed at was freed (measured 2026-10-17: the tube parented
        to a freed object; a later pass crashed Blender). Redo could not bring a build back
        either.
        """

        @wraps(fn)
        def wrapper(*args, **kwargs):
            with CoreUtils.undo_chunk(getattr(fn, "__name__", "blendertk op")):
                result = fn(*args, **kwargs)
            try:
                CoreUtils._recompile_drivers()
            except ImportError:  # no Blender: nothing was built
                pass
            return result

        return wrapper

    @staticmethod
    def ensure_packages(packages, add_to_path=True):
        """Make arbitrary pip packages importable in Blender's Python.

        The general form of :meth:`ensure_image_deps` — same provisioning policy
        (install into Blender's per-version *user-modules* dir, which is already
        on ``sys.path``, driven against Blender's **bundled** interpreter), with
        no assumption about what is being installed. Used for any optional
        distribution a panel needs in-session.

        Args:
            packages: ``{pip_spec: import_name}`` to ensure.
            add_to_path: Prepend the install dir to ``sys.path`` (default True).

        Returns:
            list[str]: the import names importable after the call.

        Idempotent and Blender-gated: a no-op outside Blender, or when
        everything already imports. Never raises.
        """
        return _CoreUtilsInternal._ensure_packages(packages, add_to_path)

    @staticmethod
    def ensure_image_deps(packages=None, add_to_path=True):
        """Make image-processing libraries importable in Blender's Python (default: Pillow → ``PIL``).

        Blender bundles numpy but **not** Pillow/cv2, which the shared pythontk texture factory
        (:class:`pythontk.ImgUtils` / :class:`pythontk.MapFactory`) needs for the material/texture
        tools (Material Converter, Map Converter/Packer, bridge map-staging). This pip-installs the
        missing wheels into Blender's per-version *user-modules* dir (already on ``sys.path``) via
        :class:`pythontk.PackageManager`, driven against Blender's **bundled** interpreter — the same
        on-demand model ``QtBootstrap`` uses for Qt, owned here so the provisioning *policy* lives in
        the Blender library layer (blendertk), not the entry point.

        Args:
            packages: ``{pip_spec: import_name}`` to ensure. Defaults to ``{"Pillow": "PIL"}``.
                (e.g. add ``{"opencv-python-headless": "cv2"}`` for EXR/float ops.)
            add_to_path: Prepend the install dir to ``sys.path`` after installing (default True).

        Returns:
            list[str]: the import names importable after the call (a subset of ``packages`` values).

        Idempotent and Blender-gated: a no-op outside Blender, or when everything already imports.
        Never raises — a failed install logs a warning and the caller falls back to its own handling.
        """
        pkgs = dict(packages) if packages is not None else {"Pillow": "PIL"}
        result = _CoreUtilsInternal._ensure_packages(pkgs, add_to_path)
        if "PIL" in result:  # make sure pythontk's globals saw the new import
            _CoreUtilsInternal._rebind_pil_globals()
        return result

    @staticmethod
    def user_config_path(filename, base=None):
        """Absolute path of ``filename`` in Blender's user ``CONFIG`` dir (where Blender keeps
        ``userpref.blend`` / ``recent-files.txt`` — the home of every blendertk sidecar that
        must outlive a session), or None when it cannot be resolved (no ``bpy``, no config
        dir). ``base`` overrides the dir (tests sandbox their sidecars with it).
        """
        if base is None:
            try:
                import bpy

                base = bpy.utils.user_resource("CONFIG")
            except Exception:
                return None
        return os.path.join(base, filename) if base else None

    @staticmethod
    def get_scene_info(objects=None):
        """Scene audit record — the Blender analog of Maya's Get Scene Info (a focused
        object/poly/material summary, not Maya's adaptive game-ready tri-budget profiler).

        ``objects`` defaults to every object in the current scene. Returns a dict with object
        counts by type and aggregate mesh stats (verts/edges/faces/triangles/ngons), plus
        material/image/light/camera counts. Pair with :func:`format_scene_info_html`.
        """
        import bpy

        pool = (
            ptk.make_iterable(objects)
            if objects is not None
            else list(bpy.context.scene.objects)
        )
        by_type = {}
        verts = edges = faces = tris = ngons = 0
        meshes = 0
        no_material = 0
        for o in pool:
            by_type[o.type] = by_type.get(o.type, 0) + 1
            if o.type != "MESH":
                continue
            meshes += 1
            me = o.data
            verts += len(me.vertices)
            edges += len(me.edges)
            faces += len(me.polygons)
            t, g = _CoreUtilsInternal._mesh_face_counts(me)
            tris += t
            ngons += g
            if not any(s.material for s in o.material_slots):
                no_material += 1
        return {
            "objects": len(pool),
            "byType": dict(sorted(by_type.items())),
            "meshes": meshes,
            "vertices": verts,
            "edges": edges,
            "faces": faces,
            "triangles": tris,
            "ngons": ngons,
            "meshesWithoutMaterial": no_material,
            "materials": len(bpy.data.materials),
            "images": len([i for i in bpy.data.images if i.source == "FILE"]),
            "lights": by_type.get("LIGHT", 0),
            "cameras": by_type.get("CAMERA", 0),
        }

    @staticmethod
    def format_scene_info_html(info):
        """Render a :func:`get_scene_info` record as an HTML report for the text-view dialog."""
        if not info:
            return ""
        rows = [
            ("Objects", f"{info['objects']:,}"),
            ("Meshes", f"{info['meshes']:,}"),
            ("Vertices", f"{info['vertices']:,}"),
            ("Edges", f"{info['edges']:,}"),
            ("Faces", f"{info['faces']:,}"),
            ("Triangles", f"{info['triangles']:,}"),
            ("N-gons (5+ sides)", f"{info['ngons']:,}"),
            ("Meshes without material", f"{info['meshesWithoutMaterial']:,}"),
            ("Materials", f"{info['materials']:,}"),
            ("Image textures", f"{info['images']:,}"),
            ("Lights", f"{info['lights']:,}"),
            ("Cameras", f"{info['cameras']:,}"),
        ]
        summary = "".join(
            f"<tr><td>{label}</td><td align='right'>&nbsp;{value}</td></tr>"
            for label, value in rows
        )
        by_type = "".join(
            f"<tr><td>{t.title()}</td><td align='right'>&nbsp;{n:,}</td></tr>"
            for t, n in info["byType"].items()
        )
        return (
            "<h3>Scene Info</h3>"
            f"<table cellspacing='6'>{summary}</table>"
            "<h4>Objects by type</h4>"
            f"<table cellspacing='6'>{by_type}</table>"
        )

    @staticmethod
    def analyze_scene(objects=None, adaptive=True, sections=None):
        """Game-readiness scene report -- the sectioned audit behind Get Scene Info.

        Delegates to :class:`~blendertk.core_utils.diagnostics.scene_audit.SceneAnalyzer`
        (the mirror of ``mtk.SceneAnalyzer``), whose sections and look match mayatk's:
        returns ``{"_header": html, section_key: html}`` for the requested ``sections``
        (default all, canonical order). ``adaptive`` picks the triangle-budget profile
        (mayatk's: Adaptive scales the budget with each mesh's world-space size; Generic
        is flat). ``objects`` defaults to the whole scene. Headless-safe (pure bpy queries).
        """
        from blendertk.core_utils.diagnostics.scene_audit import SceneAnalyzer

        return SceneAnalyzer.format_audit_html(
            adaptive=adaptive,
            objects=objects,
            sections=sections,
            scope="all" if objects is None else None,
        )

    @staticmethod
    def purge_unused_data(recursive=True, linked=True):
        """Purge the data-blocks nothing uses -- meshes, materials, images and the
        rest -- with Blender's own ``bpy.data.orphans_purge`` (File > Clean Up >
        Purge Unused Data); local ones always: what Scene Cleanup and Optimize both
        run. No undo step: Blender's undo does not hold purged data-blocks.

        Parameters:
            recursive (bool): Also purge what only the purged data-blocks used.
            linked (bool): Also purge unused data-blocks linked from libraries.

        Returns:
            int: How many data-blocks were removed.
        """
        import bpy

        return bpy.data.orphans_purge(
            do_local_ids=True, do_linked_ids=linked, do_recursive=recursive
        )

    @staticmethod
    def selected(func: Callable) -> Callable:
        """Pass the selection (:meth:`selected_objects`) to *func*'s target parameter
        when it is ``None``; with nothing selected, return ``[]`` without calling it.

        The target is the first *non-receiver* parameter: index 0 for static
        methods, index 1 for instance / class methods. The receiver is detected by
        introspecting the wrapped callable's signature (``functools.wraps`` exposes
        ``__wrapped__``, so the real parameter names are visible even through an
        inner wrapper) rather than guessing from the runtime type of the first
        argument, which misidentifies a data-bearing first positional argument as
        ``self``. A target given by keyword is found by name.
        """
        # Resolved once, at decoration: the wrapped callable's signature never changes.
        try:
            params = list(inspect.signature(func).parameters.values())
            has_receiver = bool(params) and params[0].name in ("self", "cls")
        except (TypeError, ValueError):
            params, has_receiver = [], False
        target = 1 if has_receiver else 0
        name = params[target].name if len(params) > target else None

        @wraps(func)
        def wrapped(*args, **kwargs) -> Any:
            if name in kwargs:
                if kwargs[name] is None:
                    selection = CoreUtils.selected_objects()
                    if not selection:
                        return []
                    kwargs = {**kwargs, name: selection}
            elif len(args) <= target or args[target] is None:
                selection = CoreUtils.selected_objects()
                if not selection:
                    return []
                args = args[:target] + (selection,) + args[target + 1 :]
            return func(*args, **kwargs)

        return wrapped

    @staticmethod
    def active_view_layer():
        """The active view layer, resolved without depending on a context window
        (``bpy.context.window`` is ``None`` where tentacle's Qt pump runs the
        slots); ``None`` when there is none. Selection read and written through
        it agrees with the operators run under :func:`window_context_override`.
        """
        return _CoreUtilsInternal._active_view_layer()

    @staticmethod
    def get_objects(objects) -> list:
        """The objects *objects* holds, each an Object or its name, in order: a name no
        object has is left out, and anything that is not a name (an Object, an fcurve)
        comes back as given. What a function that takes names resolves them through --
        an operation's arguments arrive as JSON, so as names.

        Parameters:
            objects: An object, a name, or an iterable of them; ``None`` is none.
        """
        import bpy

        found = []
        for item in ptk.make_iterable(objects):
            if isinstance(item, str):
                item = bpy.data.objects.get(item)
            if item is not None:
                found.append(item)
        return found

    @staticmethod
    def leaf_name(node) -> str:
        """*node*'s name as shown (mirror of mayatk's ``CoreUtils.leaf_name``, a DAG path's
        leaf there): Blender's names are flat, so an object, bone or datablock gives its
        ``name`` and a string comes back as it is -- a Maya-style ``|`` path handed in is
        cut to its leaf. A removed object raises ``ReferenceError``, as reading it does."""
        name = node if isinstance(node, str) else getattr(node, "name", None)
        return str(node if name is None else name).rsplit("|", 1)[-1]

    @staticmethod
    def selected_objects():
        """The current object selection, filtered of ``None`` (mirror of Maya's
        ``cmds.ls(selection=True)`` idiom that the slots use).

        Read from ``view_layer.objects.selected`` rather than ``bpy.context.selected_objects``: the
        latter is empty whenever ``bpy.context.window`` is ``None`` — exactly the state the Qt event-pump
        timer runs the slots in, which surfaced as "many operations report *nothing selected* although an
        object is selected". See :func:`_active_view_layer`.

        What tentacle's shared tool Slots read through ``self.tk`` (curtain / mirror /
        duplicate …), so blendertk answers the selection without any dependency on tentacle.
        """
        vl = _CoreUtilsInternal._active_view_layer()
        if vl is None:
            return []
        return [o for o in vl.objects.selected if o]

    @staticmethod
    def select(objects, mode: str = "replace") -> list:
        """Set the object selection (Blender's counterpart of ``cmds.select``).

        On the window's view layer (:func:`_active_view_layer`), whatever the context, by
        ``Object.select_set`` -- which works in any mode, where ``object.select_all``
        poll-fails outside Object Mode. Objects the layer can't select (another scene, an
        excluded collection) are skipped, not raised on.

        Parameters:
            objects (iterable): The objects; ``None`` entries are skipped.
            mode (str): ``"replace"`` (the default), ``"add"`` or ``"remove"``. Replace and add
                make the first selected object active; replace with nothing selectable
                clears the active object too.

        Returns:
            (list): The objects whose selection state was set (a hidden or
                select-disabled object takes no select and is left out).
        """
        if mode not in ("replace", "add", "remove"):
            raise ValueError(f"mode must be 'replace', 'add' or 'remove', not {mode!r}")
        vl = _CoreUtilsInternal._active_view_layer()
        if vl is None:
            return []
        objs = [o for o in objects if o is not None]
        if mode == "replace":
            for o in _CoreUtilsInternal._layer_objects(vl):
                o.select_set(False, view_layer=vl)
        done = []
        for o in objs:
            try:
                o.select_set(mode != "remove", view_layer=vl)
            except RuntimeError:  # not in this view layer
                continue
            # an unselectable object (hidden, select-disabled) takes no select
            if o.select_get(view_layer=vl) == (mode != "remove"):
                done.append(o)
        if mode != "remove" and (done or mode == "replace"):
            vl.objects.active = done[0] if done else None
        return done

    @staticmethod
    def active_object():
        """The active object, resolved window-independently (``view_layer.objects.active``).

        The Blender companion to :func:`selected_objects`: ``bpy.context.active_object`` is a
        screen-context member that returns ``None`` when ``bpy.context.window`` is ``None`` (the Qt
        event-pump timer context), so the slots read the active object through the view layer instead.
        Returns ``None`` when nothing is active.
        """
        vl = _CoreUtilsInternal._active_view_layer()
        return vl.objects.active if vl is not None else None

    @staticmethod
    def ensure_component_mode(object_type="mesh", component=None):
        """Put an object of *object_type* into Edit Mode -- Maya's component mode --
        optionally setting the mesh component mask. Mirror of mayatk's
        ``CoreUtils.ensure_component_mode``: what a tool calls before it works on
        components. The mode stays (:func:`edit_mode` is the bracket that restores).

        The active object is preferred; else the first selected object of the type
        becomes active, since Maya's component tools act on the *selection* (a curve
        tool must work on a selected curve that is not the active one;
        ``TargetWeld.activate`` falls back the same way). ``mode_set`` then enters
        every selected object of that type, as Maya edits every hilited one. Runs
        under :func:`window_context_override`: ``mode_set``'s poll reads the active
        object from screen context, dead in the Qt-pump state, and windowless
        ``context.view_layer`` is the scene's default layer, not the window's.

        Parameters:
            object_type (str): ``"mesh"`` or ``"curve"`` -- any ``Object.type``,
                case-insensitive (``"MESH"``).
            component (str, optional): ``"vertex"``, ``"edge"`` or ``"face"``
                (Blender's ``"VERT"`` / ``"EDGE"`` / ``"FACE"`` too): the mesh
                select mode to set.

        Returns:
            The object in Edit Mode, or None when no active or selected object is
            of the type, or it cannot enter Edit Mode (hidden, linked). The message
            is the caller's: the useful wording differs per tool.
        """
        import bpy

        kind = object_type.upper()
        obj = CoreUtils.active_object()
        if obj is None or obj.type != kind:
            # selected_objects reads the window's view layer, which is what makes the
            # ``active`` assignment below safe (an object outside it raises).
            candidates = [o for o in CoreUtils.selected_objects() if o.type == kind]
            if not candidates:
                return None
            obj = candidates[0]
        select_mode = None
        if component:
            select_mode = {"vertex": "VERT"}.get(component.lower(), component.upper())
        with CoreUtils.window_context_override():
            bpy.context.view_layer.objects.active = obj  # no-op when already active
            if obj.mode != "EDIT":
                try:
                    bpy.ops.object.mode_set(mode="EDIT")
                except RuntimeError:  # hidden / linked: not editable
                    return None
            if select_mode:
                bpy.ops.mesh.select_mode(type=select_mode)
        return obj

    @staticmethod
    def ensure_object_mode():
        """Leave Edit (or any other) Mode for Object Mode -- Maya's object mode.
        Mirror of mayatk's ``CoreUtils.ensure_object_mode``: what object-level work
        calls first (data-block reassignment, ``transform_apply`` and ``origin_set``
        reject or poll-fail on an object in Edit Mode, and a panel is reachable
        mid-edit). Unlike ``_object_mode`` the prior mode is not restored; a no-op
        in Object Mode. ``mode_set`` runs under :func:`window_context_override`
        (its poll reads screen context, dead in the Qt-pump state).

        Returns:
            bool: ``True``, in Object Mode.

        Raises:
            RuntimeError: Blender refused to leave the mode (its report).
        """
        import bpy

        active = CoreUtils.active_object()
        if active is not None and active.mode != "OBJECT":
            with CoreUtils.window_context_override():
                bpy.ops.object.mode_set(mode="OBJECT")
        return True

    @staticmethod
    @contextmanager
    def preserved_selection():
        """Restore the viewport selection after a scene-mutating block — mirror of
        ``mtk.CoreUtils.preserved_selection``.

        Selecting what an operator acts on (``join``, an exporter's ``use_selection``,
        ``data_transfer``) or creating objects leaves the block's objects selected, so a
        tool that runs it mid-operation hands the user's next action the wrong scope.
        Blender keeps an ACTIVE object apart from the selection, and it comes back too.
        Objects the block removed are dropped from the restore; an empty selection comes
        back empty. Captured and restored on the window's view layer
        (:func:`_active_view_layer`), whatever the context of the block. The restore is
        guarded -- logged, never raised (``ptk.CoreUtils.teardown_guard``): it runs in a
        ``finally``, where a raise would mask the body's own result.

        Yields:
            (list): The captured selection.

        Example:
            >>> with CoreUtils.preserved_selection():
            ...     bpy.ops.object.join()
        """
        import logging

        layer_objects = _CoreUtilsInternal._layer_objects

        def alive(obj):
            try:
                return obj is not None and obj.name is not None
            except ReferenceError:  # removed by the block
                return False

        vl = _CoreUtilsInternal._active_view_layer()
        selection = [o for o in layer_objects(vl) if o.select_get(view_layer=vl)]
        active = vl.objects.active if vl else None
        try:
            yield selection
        finally:
            with ptk.CoreUtils.teardown_guard(logging.getLogger(__name__), "selection"):
                keep = {o.as_pointer() for o in selection if alive(o)}
                for obj in layer_objects(vl):
                    try:
                        obj.select_set(obj.as_pointer() in keep, view_layer=vl)
                    except RuntimeError:  # no longer selectable in the layer
                        continue
                if vl is not None and (active is None or alive(active)):
                    try:
                        vl.objects.active = active
                    except RuntimeError:  # left the layer inside the block
                        pass

    @staticmethod
    def frame_step(note: Callable[[Any], None]) -> bool:
        """Step the scene one frame and back, handing *note* the dependency graph Blender
        evaluates the step with (``frame_change_post``; ``None`` where it gives none), so it
        can read what changed with the frame alone. The step starts from the current frame
        made current again, so a pending edit is no change of the frame's.

        Returns:
            bool: Whether *note* was handed anything: a graph that cannot be asked was not.
        """
        import bpy

        scene = bpy.context.scene
        here, part = scene.frame_current, scene.frame_subframe
        called: List[bool] = []

        def handler(_scene, depsgraph=None):
            called.append(True)
            note(depsgraph)

        scene.frame_set(here, subframe=part)  # current before the step that is measured
        bpy.app.handlers.frame_change_post.append(handler)
        try:
            scene.frame_set(here + 1, subframe=part)
        finally:
            bpy.app.handlers.frame_change_post.remove(handler)
            scene.frame_set(here, subframe=part)
        return bool(called)

    @staticmethod
    @contextmanager
    def preserved_frame(scene=None):
        """Put the scene's current frame back after a block that walks the timeline --
        mirror of ``mtk.CoreUtils.preserved_frame``.

        Sampling over frames moves the playhead, and a tool that leaves it moved has changed
        the user's scene for nothing -- a block that raises part-way too, so the frame comes
        back from ``finally``, its subframe with it. It is set again only when the block left
        it elsewhere: every ``frame_set`` re-evaluates the scene. The restore is guarded --
        logged, never raised -- as :meth:`preserved_selection`'s is. Decorates a function too
        (``@CoreUtils.preserved_frame()``).

        Parameters:
            scene: The scene whose frame is kept (default: the context's).

        Yields:
            (int): The captured frame.

        Example:
            >>> with CoreUtils.preserved_frame():
            ...     for frame in frames:
            ...         bpy.context.scene.frame_set(frame)
        """
        import logging

        import bpy

        scene = scene if scene is not None else bpy.context.scene
        frame, subframe = scene.frame_current, scene.frame_subframe
        try:
            yield frame
        finally:
            with ptk.CoreUtils.teardown_guard(logging.getLogger(__name__), "frame"):
                if (scene.frame_current, scene.frame_subframe) != (frame, subframe):
                    scene.frame_set(frame, subframe=subframe)

    @staticmethod
    def reorder_objects(objects=None, method="name", reverse=False):
        """Reorder a set of objects by a sorting method — mirror of ``mtk.reorder_objects``
        (``name`` / ``hierarchy`` / ``x``/``y``/``z`` / ``distance`` / ``volume`` /
        ``vertex_count`` / ``random`` / ``creation_time``).

        ``creation_time`` sorts by ``Object.session_uid`` — Blender keeps no creation
        timestamp, but the session uid increases monotonically per created datablock, so
        within a session it IS creation order (documented divergence: it resets across
        sessions, where Maya reads persistent node order). Returns the sorted list; feed it
        to ``SelectionOrder.set_order`` to make the new order selection-visible.
        """
        import random as _random

        from mathutils import Vector

        objs = [
            o
            for o in (
                ptk.make_iterable(objects)
                if objects is not None
                else CoreUtils.selected_objects()
            )
            if o is not None
        ]
        if not objs:
            return []

        def _depth(o):
            d, cur = 0, o.parent
            while cur is not None:
                d, cur = d + 1, cur.parent
            return d

        def _bb_volume(o):
            if getattr(o, "bound_box", None) is None:
                return 0.0
            cs = [o.matrix_world @ Vector(c) for c in o.bound_box]
            return (
                (max(c.x for c in cs) - min(c.x for c in cs))
                * (max(c.y for c in cs) - min(c.y for c in cs))
                * (max(c.z for c in cs) - min(c.z for c in cs))
            )

        def _vertex_count(o):
            data = getattr(o, "data", None)
            if data is None:
                return 0
            if hasattr(data, "vertices"):
                return len(data.vertices)
            if hasattr(data, "splines"):  # curves: control-point count
                return sum(
                    len(sp.points) or len(sp.bezier_points) for sp in data.splines
                )
            return 0

        keys = {
            "name": lambda o: o.name,
            "hierarchy": _depth,
            "x": lambda o: o.matrix_world.translation.x,
            "y": lambda o: o.matrix_world.translation.y,
            "z": lambda o: o.matrix_world.translation.z,
            "distance": lambda o: o.matrix_world.translation.length,
            "volume": _bb_volume,
            "vertex_count": _vertex_count,
            "creation_time": lambda o: o.session_uid,
        }
        if method == "random":
            objs = list(objs)
            _random.shuffle(objs)
            result = objs
        else:
            result = sorted(objs, key=keys.get(method, keys["name"]))
        return list(reversed(result)) if reverse else result

    @staticmethod
    def get_areas(area_type=None):
        """All areas of ``area_type`` (``"VIEW_3D"``, ``"IMAGE_EDITOR"``, …) across every open
        window, resolved through the window manager — NOT ``bpy.context.screen``, which is a
        screen-context member and ``None`` whenever ``bpy.context.window`` is ``None`` (the Qt
        event-pump timer state the tentacle slots run in; same family as :func:`selected_objects`).
        A ``context.screen.areas`` loop there crashes with ``AttributeError``; this reads every
        window's screen instead (a superset — multi-window setups stay in lockstep, matching the
        all-viewports convention the display toggles already document). Even ``--background`` keeps
        one window with the default screen, so the result is normally non-empty headless too.

        ``area_type=None`` returns every area regardless of type — what an editor-agnostic sweep
        (a theme restyle, a blanket repaint) needs.
        """
        import bpy

        return [
            area
            for win in bpy.context.window_manager.windows
            for area in win.screen.areas
            if area_type is None or area.type == area_type
        ]

    @classmethod
    def tag_redraw(cls, area_type=None) -> int:
        """Queue a redraw of every area of ``area_type`` (all areas when None); returns how many.

        A raw ``bpy.data`` write (``obj.color``, a space's shading knobs, a theme change …) made
        from the Qt event-pump timer the tentacle slots run in does not repaint on its own —
        Blender only redraws on its own event loop, so the change sits invisible until the user
        nudges the editor. Companion to :func:`get_areas` (same window-manager walk, so it is safe
        where ``bpy.context.screen`` is ``None``).

        Note this is the *panel* redraw path. Inside a **modal operator** the running
        ``context.area`` is the area being drawn into, and `context.area.tag_redraw()` is both
        correct and cheaper — don't broaden those to every window.
        """
        areas = cls.get_areas(area_type)
        for area in areas:
            area.tag_redraw()
        return len(areas)

    @staticmethod
    def get_view3d_context():
        """Context-override dict targeting the first VIEW_3D area/region, or ``None`` if there is no
        3D viewport.

        Region-centric viewport work — ``view3d.*`` ops, popping a native menu over the viewport with
        ``wm.call_menu`` — needs an explicit override when invoked from the Qt marking menu, because the
        active area isn't the 3D view. Shared home for the pattern that was duplicated across slots
        (``cameras``) and the ``call_native_menu`` helper. The dict carries window/screen/area/region/
        scene so it serves every such caller; ``region`` may be ``None`` (no WINDOW region) — callers
        guard on it.
        """
        import bpy

        wm = bpy.context.window_manager
        for win in getattr(wm, "windows", []) or []:
            screen = win.screen
            for area in screen.areas:
                if area.type == "VIEW_3D":
                    region = next((r for r in area.regions if r.type == "WINDOW"), None)
                    return {
                        "window": win,
                        "screen": screen,
                        "area": area,
                        "region": region,
                        "scene": bpy.context.scene,
                    }
        return None

    @staticmethod
    @contextmanager
    def window_context_override():
        """Yield with a valid ``window`` in context when ``bpy.context.window`` is ``None``.

        The window-only companion to :func:`get_view3d_context` (which targets a VIEW_3D *region*).
        Some ``bpy.ops`` don't need a viewport but still read *screen-context* members: e.g. Blender's
        ``io_scene_fbx`` exporter accesses ``context.selected_objects`` (raises ``AttributeError`` when
        ``context.window`` is ``None``). tentacle drives the slots from the Qt event-pump timer where
        ``context.window`` is ``None`` (see :func:`selected_objects`), so those ops fault. Wrapping them
        in ``with window_context_override():`` supplies the first open window so the operator's
        screen-context reads resolve.

        A no-op (plain ``yield``) when a window is already active — so it's harmless to wrap
        unconditionally — or when no window exists at all (leaves the caller to fail as it would have).

        It also switches the VIEW LAYER: windowless, ``context.view_layer`` is the scene's default
        layer; inside, it is the one the window shows. ``_active_view_layer`` (behind
        :func:`selected_objects` / :func:`active_object`) resolves through this override, so the
        readers and the operators agree on one layer. Raw ``context.view_layer`` access and
        ``select_set`` / ``select_get`` / ``hide_set`` (which default to the context's layer) belong
        inside it. Like any ``@contextmanager``, a call doubles as a decorator:
        ``@CoreUtils.window_context_override()`` runs a whole function under it.
        """
        import bpy

        if getattr(bpy.context, "window", None) is not None:
            yield
            return
        wm = getattr(bpy.context, "window_manager", None)
        windows = getattr(wm, "windows", None) or []
        if not windows:
            yield
            return
        with bpy.context.temp_override(window=windows[0]):
            yield

    @staticmethod
    @contextmanager
    def edit_mode(objects):
        """Yield with *objects* -- and only them -- in Edit Mode; restore on exit.

        The bracket a component-level operator needs where Maya's command acts on
        the object directly (``bpy.ops.uv.*``, ``bpy.ops.curve.*`` only poll inside
        Edit Mode). Since 2.8x ``mode_set(mode="EDIT")`` enters *every selected*
        object of the active one's type, so the scope is selected alone first and
        the (multi-object aware) operator runs ONCE across all of them -- a
        per-object loop would apply it N times to each (Reverse on two curves =
        double-reverse). On exit, Object Mode is restored first, then the prior
        selection, the prior active object and ITS prior mode (when it still
        exists: the body may have removed it). A restore failure never masks the
        body's own result.

        The whole block runs under :func:`window_context_override`: ``mode_set``
        and the operators a caller runs inside poll screen context, which is dead
        in the Qt event-pump state tentacle drives slots from.

        Parameters:
            objects (list): The objects to edit, all of one editable type; the
                first becomes the active object. ``None`` entries are dropped.

        Yields:
            (list): The objects in Edit Mode.

        Raises:
            RuntimeError: Edit Mode could not be entered (a hidden or linked
                object); the prior state is restored before it propagates.
        """
        import bpy

        objects = [o for o in objects if o is not None]
        with CoreUtils.window_context_override():
            # Captured INSIDE the override, as ``_object_mode`` does: without a
            # window the context's view layer is the scene's default, not the
            # window's the operators below act on -- so a multi-layer scene
            # edited the wrong objects and left one in Edit Mode.
            view_layer = bpy.context.view_layer
            prior_active = view_layer.objects.active
            prior_mode = getattr(prior_active, "mode", "OBJECT")
            prior_selection = [
                o for o in _CoreUtilsInternal._layer_objects(view_layer) if o.select_get()
            ]
            try:
                if prior_mode != "OBJECT":
                    bpy.ops.object.mode_set(mode="OBJECT")
                CoreUtils.select(objects)
                if objects:
                    bpy.ops.object.mode_set(mode="EDIT")
                yield objects
            finally:
                try:
                    if getattr(view_layer.objects.active, "mode", "OBJECT") != "OBJECT":
                        bpy.ops.object.mode_set(mode="OBJECT")
                    alive = set(_CoreUtilsInternal._layer_objects(view_layer))
                    CoreUtils.select(o for o in prior_selection if o in alive)
                    if prior_active is not None and prior_active in alive:
                        view_layer.objects.active = prior_active
                        if prior_mode != "OBJECT":
                            bpy.ops.object.mode_set(mode=prior_mode)
                except (RuntimeError, ReferenceError):
                    pass  # e.g. the body removed the prior active object
