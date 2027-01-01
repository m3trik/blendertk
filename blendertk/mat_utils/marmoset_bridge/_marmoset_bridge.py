# !/usr/bin/python
# coding=utf-8
"""Blender-side glue for the Marmoset Toolbag engine -- mirror of mayatk's
``mat_utils.marmoset_bridge._marmoset_bridge``.

:class:`MarmosetBridge` is the Blender half of the split: a :class:`pythontk.HandoffBridge`
that exports the current selection to FBX with a :class:`blendertk.mat_utils.mat_manifest.
MatManifest` sidecar, and whose **deliverer** is the DCC-agnostic
:class:`._marmoset_engine.MarmosetEngine` (a :class:`pythontk.Deliverer`) that renders the
Toolbag template and launches / round-trips Toolbag. It runs any Toolbag script alike; what a
bake adds is the tool its script names (:class:`.marmoset_bake.MarmosetBake`).

Everything Marmoset-specific but DCC-agnostic (Toolbag discovery/launch, log handling, template
rendering, the in-Toolbag helpers, the RPC client) is vendored alongside this module in the
``marmoset_bridge`` subpackage -- an identical copy to mayatk's, per the established pattern
(extapps' ``marmoset_scripts`` keeps its own copy too, for its standalone Marmoset
Scripts panel, since none of the three can import each other). This module owns only what genuinely needs Blender.

``import bpy`` is deferred so the engine surface resolves headlessly.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import pythontk as ptk

from blendertk.mat_utils.marmoset_bridge.marmoset_rpc.installer import PLUGIN_SPEC as _RPC_PLUGIN
from blendertk.mat_utils.marmoset_bridge._marmoset_engine import (
    MarmosetEngine,
    ROUND_TRIP,
)

# Re-exported so the tests can ``from ._marmoset_bridge import SEND_TO, _TEMPLATE_DIR``
# (mirror of mayatk's _marmoset_bridge).
from blendertk.mat_utils.marmoset_bridge._marmoset_engine import (  # noqa: F401
    SEND_TO,
    _TEMPLATE_DIR,
)

from blendertk.env_utils.fbx_utils import FbxUtils
from blendertk.env_utils.handoff_export import BlenderExportMixin
from blendertk.env_utils.usd import UsdUtils
from blendertk.mat_utils.mat_manifest import MatManifest
from ._marmoset_engine import APP

logger = logging.getLogger(__name__)

# FBX options tuned for Marmoset Toolbag (Blender-native ``export_scene.fbx`` kwargs -- the
# idiomatic-per-DCC translation of mayatk's ``_DEFAULT_FBX_OPTIONS`` intent, not a literal
# flag-for-flag mirror; see CLAUDE.md "relax the mirror where concepts diverge").
_DEFAULT_FBX_OPTIONS: Dict[str, Any] = {
    "mesh_smooth_type": "FACE",
    "use_tspace": True,
    "use_triangles": False,
    "embed_textures": False,
    "path_mode": "AUTO",
    "object_types": {"MESH", "EMPTY"},
    "bake_anim": False,
}

# USD options tuned for Marmoset Toolbag (the USD carrier): the shared interchange
# set (UsdPreviewSurface is all Toolbag reads), geometry only like the FBX set.
# Mirror of mayatk's ``_DEFAULT_USD_OPTIONS`` intent in Blender's own kwargs.
_DEFAULT_USD_OPTIONS: Dict[str, Any] = dict(
    UsdUtils.INTERCHANGE_EXPORT_OPTIONS,
    export_armatures=False,
    export_shapekeys=False,
)


class MarmosetBridge(ptk.HandoffBridge):
    """Export the Blender selection to Marmoset Toolbag with templated automation.

    A :class:`pythontk.HandoffBridge` that exports the selection with a :class:`MatManifest`
    sidecar (:meth:`model_payload`), and whose deliverer is the DCC-agnostic
    :class:`MarmosetEngine` (renders the Toolbag template + launches / round-trips). A script
    that needs more of the scene, as the bake does, names its tool (:attr:`TOOLS`). Mirror of
    mayatk's ``MarmosetBridge``.

    Usage::

        MarmosetBridge().send(template="bake", mode="round_trip")
        MarmosetBridge().send(template="lookdev")  # mode defaults to send_to
    """

    #: The tools a script may name in its header (``# Tool:``), a person's own too:
    #: each shapes what its script is sent and takes what comes back
    #: (:class:`pythontk.ScriptTool`).
    TOOLS = {"bake": "blendertk.mat_utils.marmoset_bridge.marmoset_bake:MarmosetBake"}

    #: The plugin in Toolbag (``pythontk.RpcPluginSpec``): a panel over this
    #: bridge offers *Install in Toolbag* / *Uninstall from Toolbag* for it.
    RPC_PLUGIN = _RPC_PLUGIN

    #: Executable discovery for this bridge's target app (:class:`pythontk.AppSpec`),
    #: re-exposed from the engine module so callers reach it through the class
    #: namespace: a panel's ``*_init`` gates its launch button on
    #: ``<Bridge>.APP.available`` and shows ``APP.not_found_message`` when unmet.
    APP = APP

    #: Namespace for this bridge's temp payload + run scratch
    #: (``<temp>/blender_marmoset_bridge_*``), and the scope its stale-leftover
    #: sweep runs over.
    payload_prefix = "blender_marmoset_bridge"

    #: A ROUNDTRIP consumes what it stages: Toolbag runs BLOCKING and its only
    #: durable output -- the maps -- is relocated beside the .blend, so the FBX
    #: hand-off, the manifest, the bake-pairs sidecar, the rendered script and
    #: the saved ``.tbscene`` are all intermediates of the run itself and go to
    #: a scratch dir it then removes. A ``send_to`` launches a DETACHED Toolbag
    #: that reads those files after we return, so no delete is safe there.
    #: Mirror of mayatk. Panel-side twin: ``TRANSIENT_OUTPUT_MODES``.
    scoped_scratch_modes = (ROUND_TRIP,)

    def __init__(self, toolbag_path: Optional[str] = None):
        super().__init__()
        self.deliverer = MarmosetEngine(toolbag_path)
        # The panel redirects only the bridge's logger (`ParamPanelSlots`); route the engine's
        # delivery-phase output through the SAME logger so it reaches the log panel.
        self.deliverer.logger = self.logger

    @property
    def toolbag_path(self) -> Optional[str]:
        return self.deliverer.toolbag_path

    @toolbag_path.setter
    def toolbag_path(self, value: Optional[str]) -> None:
        self.deliverer.toolbag_path = value

    def _tool(self, request) -> ptk.ScriptTool:
        """The tool of :attr:`TOOLS` the script names (:meth:`MarmosetEngine.tool_name`)."""
        name = MarmosetEngine.tool_name(request.template)
        return ptk.ScriptTools.made(self.TOOLS, name, self, script=request.template)

    #: The bundled ``templates/`` folder: what a panel lists and describes.
    TEMPLATE_DIR = _TEMPLATE_DIR

    @classmethod
    def params_registry(cls):
        """The panel's parameter registry (``parameters.Parameters``, a
        ``uitk.bridge.ParamRegistry``): what tentacle's Marmoset Bridge builds its
        rows from, and :meth:`params_defaults` reads. Imported on use: the
        registry is uitk's, and the engine surface imports without it."""
        from . import parameters as _params

        return _params.Parameters

    @staticmethod
    def list_template_modes() -> List[Tuple[str, str]]:
        """``[(template, mode), ...]`` for every bundled template, off the class
        as a panel reads it (:meth:`MarmosetEngine.list_template_modes`)."""
        return MarmosetEngine.list_template_modes()

    @staticmethod
    def template_dirs() -> Tuple[Path, ...]:
        """Where a template name resolves, the person's own scripts first
        (:meth:`MarmosetEngine.template_dirs`): the folders a panel reads."""
        return MarmosetEngine.template_dirs()

    def params_defaults(self) -> Dict[str, Any]:
        return self.params_registry().defaults()

    def render_template(self, *args, **kwargs) -> Optional[str]:
        """Render a Toolbag script body (delegates to the engine deliverer)."""
        return self.deliverer.render_template(*args, **kwargs)

    # ------------------------------------------------------------------ hooks
    def _resolve_objects(self, objects):
        """Return the objects to export; ``None`` -> current selection."""
        import blendertk as btk

        if not objects:
            objects = btk.selected_objects()
        return objects or []

    #: The folder, under the file project's export rule (``data/``), where a
    #: roundtrip with no Output Dir saves its Toolbag scene.
    TOOLBAG_SCENE_SUBDIR = "marmoset"

    @classmethod
    def toolbag_scene_dir(cls) -> str:
        """``<file project>/data/marmoset`` -- where a roundtrip's ``.tbscene``
        goes when its hand-off is scratch (``ptk.Workspace.export_dir``).
        ``""`` without a project. Mirror of mayatk's."""
        from blendertk.node_utils.data_nodes import DataNodes

        ws = DataNodes.scene_workspace()
        if ws is None:
            return ""
        return os.path.join(ws.export_dir(), cls.TOOLBAG_SCENE_SUBDIR).replace(
            "\\", "/"
        )

    def _produce_scene_dir(self, request) -> None:
        """Point a roundtrip whose hand-off is scratch (no Output Dir named) at
        :meth:`toolbag_scene_dir` for its saved Toolbag scene -- the one
        artifact of the run a user opens again, which the scratch cleanup
        would otherwise take. A send_to saves no scene. Mirror of mayatk's."""
        if (
            request.mode == ROUND_TRIP
            and not request.get("output_dir")
            and not request.get("scene_dir")
        ):
            request.extras["scene_dir"] = self.toolbag_scene_dir() or None

    # Both carriers: Toolbag imports USD (UsdPreviewSurface) beside FBX. Flat is
    # fine here -- a bake wants every duplicate's own textures anyway, and
    # nothing comes back as geometry. Mirror of mayatk's.
    carriers = ("fbx", "usd")
    usd_flattens_instances = True

    def _model_writers(
        self,
    ) -> Dict[str, Callable[[str, Any, ptk.HandoffRequest], None]]:
        """``{carrier: writer(path, objects, request)}`` (mirror of mayatk's)."""
        return {"fbx": self._export_model_fbx, "usd": self._export_model_usd}

    def _export_model(self, path: str, objects, request: ptk.HandoffRequest) -> None:
        """Write *objects* to *path* in the carrier its extension names."""
        self._model_writers()[self.carrier_of(path)](path, objects, request)

    def _export_model_fbx(
        self, path: str, objects, request: ptk.HandoffRequest
    ) -> None:
        """The Toolbag-tuned kwargs plus the caller's ``fbx_options`` extra."""
        options = dict(_DEFAULT_FBX_OPTIONS)
        options.update(request.get("fbx_options") or {})
        FbxUtils.export_selection_fbx(filepath=path, objects=objects, **options)

    def _export_model_usd(
        self, path: str, objects, request: ptk.HandoffRequest
    ) -> None:
        """The Toolbag USD set plus the ``usd_options`` extra -- flat, with a
        warning when the set holds linked duplicates (each bakes as its own mesh)."""
        import bpy

        shared = {}
        for o in objects:
            obj = bpy.data.objects.get(o) if isinstance(o, str) else o
            data = getattr(obj, "data", None)
            if obj is not None and data is not None and obj.type == "MESH":
                shared.setdefault(data.name, []).append(obj.name)
        linked = {m: n for m, n in shared.items() if len(n) > 1}
        if linked:
            self.logger.warning(
                f"USD carrier: {len(linked)} shared mesh(es) are flattened for "
                "this hand-off (each duplicate bakes as its own mesh)."
            )
        options = dict(_DEFAULT_USD_OPTIONS)
        options.update(request.get("usd_options") or {})
        UsdUtils.export_selection_usd(filepath=path, objects=objects, **options)

    def _produce(self, objects, request) -> Optional[ptk.Payload]:
        """What a script that names no tool is sent: the model and its materials.

        What ships is the scope's hierarchy closure: a scoped group sends the subtree it
        names, as Maya's export-selection does, where Blender's FBX writes exactly the
        objects it is handed (a selected Empty shipped alone).
        """
        objects = BlenderExportMixin.scope_closure(objects, request.params)
        payload = self.model_payload(objects, request)
        return payload and self.write_manifest(payload, self.material_manifest(objects))

    def model_payload(self, objects, request) -> Optional[ptk.Payload]:
        """*objects* written as the run's model, ``None`` for a failure already said. With
        :meth:`material_manifest` and :meth:`write_manifest` it is all this bridge writes,
        which a script's tool shapes by what it passes (``ScriptTool.produce``)."""
        self._produce_scene_dir(request)
        return self._model_payload(
            request, self._scene_base_name(), lambda path: self._export_model(path, objects, request)
        )

    def material_manifest(self, objects) -> Dict[str, Any]:
        """The materials of *objects*, as a Toolbag script reads them."""
        self.logger.info("Building material manifest ...")
        return MatManifest.build(objects)

    def write_manifest(self, payload: ptk.Payload, manifest: Dict[str, Any]) -> ptk.Payload:
        """*payload* with *manifest* written beside its model."""
        return self._add_sidecar(payload, "manifest", ".materials.json", "Manifest", manifest)

    def _delivered_paths(self, result):
        """The maps, and the folder they were destined for.

        With the .blend unsaved a bake's texture folder is empty and the engine
        writes the maps into the run's own output dir -- which for a scratch
        run IS the scratch, so this is what stops the cleanup from taking the
        bake with it.
        """
        delivered = list((result or {}).get("outputs") or [])
        delivered.append((result or {}).get("texture_dir"))
        return delivered

    @staticmethod
    def _scene_base_name() -> str:
        """Return the current .blend's base name (no extension), or ``'untitled'``."""
        import bpy

        path = bpy.data.filepath
        if path:
            return os.path.splitext(os.path.basename(path))[0]
        return "untitled"


# -----------------------------------------------------------------------------

if __name__ == "__main__":
    bridge = MarmosetBridge()
    bridge.send(template="bake", mode=ROUND_TRIP)
