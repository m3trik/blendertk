# !/usr/bin/python
# coding=utf-8
"""Maya bridge engine -- write the Blender selection as a Maya scene and open it in Maya.

The Blender half of the Maya<->Blender object hand-off (``btk.MayaBridge`` <-> ``mtk.BlenderBridge``).
A thin :class:`pythontk.ScriptLaunchBridge` subclass: the shared ``send()`` skeleton, the template
discovery / a script's header / ``__KEY__`` substitution machinery, and the
render-script-then-launch-a-fresh-app deliverer all live upstream in
:mod:`pythontk.core_utils.handoff`. The Blender-side selection comes from
:class:`blendertk.env_utils.handoff_export.BlenderExportMixin` (shared with the Unity bridge), the file
from :class:`~blendertk.env_utils.ma_file.ma_stating.MaStating`: a ``.ma``, Maya's own scene text. This
file owns only the Maya-specific bits, declared as a :class:`pythontk.ScriptLaunchSpec` dataclass
(executable discovery + the ``-command`` MEL wrapper that exec's the rendered Python template) plus
the parameter bindings.

Two delivery *modes* ride the one export pipeline (:attr:`spec` / :attr:`run_spec`, dispatched by
``HandoffBridge.deliverers``): ``send_to`` launches an interactive Maya on the ``import`` template,
and :meth:`MayaBridge.save_as` writes the ``.ma`` itself, running ``mayapy`` headlessly on
``templates/_save_scene.py`` only for what Maya alone makes (a ``.mb``).

Its panel is tentacle's DCC Bridge (the Maya Bridge in Blender, ``slots/tools/dcc_bridge.py``),
which reads :meth:`MayaBridge.params_registry` and :attr:`MayaBridge.TEMPLATE_DIR` off this
engine. ``import bpy`` and the Qt-only ``parameters`` import are deferred so the engine surface
resolves under headless ``blender --background`` (no Qt).
Windows-focused (Maya install layout).
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

import pythontk as ptk
from pythontk import SAVE_AS, SEND_TO

from blendertk.env_utils.handoff_export import BlenderExportMixin


_PKG_DIR = Path(__file__).resolve().parent
_TEMPLATE_DIR = _PKG_DIR / "templates"


# Parameter defaults, declared HERE (Qt-free) rather than inside the widget specs:
# ``parameters.py`` reads them for its ``AttributeSpec`` defaults, so there is one source
# of truth, and the engine can still answer ``params_defaults()`` where the panel's Qt
# stack is unavailable -- a headless ``blender --background`` calling ``save_as`` must not
# need a UI toolkit to know that materials default to on. Mirror of mayatk's.
DEFAULTS: Dict[str, Any] = {
    "SCOPE": "selected",
    # What a transfer offers, whichever door it goes through. No row for how rigs travel and
    # how the keys baked are thinned: a panel asks where the send has rig logic.
    **ptk.TransferOptions.params(),
    # A selection is sent as it stands, and with its motion where that is asked for.
    "INCLUDE_ANIMATION": False,
    # A send opens an app of its own: what it starts with is no scene of the person's.
    "CLEAR_SCENE": True,
    "FRAME_VIEW": False,
}


# Declarative Maya hand-off config (target discovery + the ``-command`` launch args). Launches a
# FRESH Maya that exec's the rendered Python template (session-safety rule).
_SPEC = ptk.ScriptLaunchSpec(
    # ``$MAYA_EXE`` -> ``$MAYA_LOCATION/bin/maya[.exe]`` -> ``AppLauncher.find_app`` -> a
    # scan of every OS's install root -- Program Files, /usr/autodesk (Linux),
    # /Applications -- highest version wins.
    app=ptk.AppSpec(
        name="Maya",
        env_vars=("MAYA_EXE",),
        location_env_vars=(("MAYA_LOCATION", ("bin", "maya{exe}")),),
        app_names=("maya",),
        scan_globs=(
            r"{program_files}\Autodesk\Maya*\bin\maya.exe",
            "/usr/autodesk/maya*/bin/maya",
            "/Applications/Autodesk/maya*/Maya.app/Contents/bin/maya",
        ),
        not_found_msg=(
            "Maya executable not found. Install Maya or set $MAYA_EXE / $MAYA_LOCATION / "
            "MayaBridge.maya_path."
        ),
    ),
    template_dir=_TEMPLATE_DIR,
    # The MEL names no path: the deliverer carries it in the child env (see
    # ``MayaBridge._build_mel_command``).
    launch_args=lambda _script_path: ["-command", MayaBridge._build_mel_command()],
    # The spec default, stated because it is load-bearing rather than incidental:
    # ``template_modes_allowed`` derives from it, and its FIRST entry is what an
    # unrecognized declaration falls back to.
    modes=(SEND_TO,),
    payload_prefix="btk_to_maya",
    # The launched Maya inherits Blender's whole environment; an OCIO var pointing
    # inside Blender's own install (its bundled v2.5 config) fails Maya's
    # color-management init on every send. Strip exactly that case at launch time.
    launch_env=lambda: MayaBridge._launch_env(),
)


# Child-process env for a headless one-shot Maya: skip the startup baggage it never
# needs. userSetup.py is the big one on pipeline machines (it can bootstrap a whole
# toolkit); the CIP/CER/CLIC analytics trio adds network round-trips. Scene REQUIREMENTS
# (Arnold, USD, module plugins) are untouched. Shared with the pull-direction conversion
# (``_scene_import`` imports it from here -- one definition, both directions).
_FAST_MAYA_ENV = {
    "MAYA_SKIP_USERSETUP_PY": "1",
    "MAYA_DISABLE_CIP": "1",
    "MAYA_DISABLE_CER": "1",
    "MAYA_DISABLE_CLIC_IPM": "1",
}


# The BLOCKING route (``save_as``): a DIFFERENT binary from the interactive spec --
# ``mayapy`` is the ecosystem's headless Maya, and the bridge resolves it from whatever
# ``maya.exe`` discovery (or the user) produced, so one path setting drives both.
_RUN_SPEC = ptk.ScriptLaunchSpec(
    app=ptk.AppSpec(
        name="mayapy",
        env_vars=("MAYAPY_EXE",),
        location_env_vars=(("MAYA_LOCATION", ("bin", "mayapy{exe}")),),
        app_names=("mayapy",),
        scan_globs=(
            r"{program_files}\Autodesk\Maya*\bin\mayapy.exe",
            "/usr/autodesk/maya*/bin/mayapy",
            "/Applications/Autodesk/maya*/Maya.app/Contents/bin/mayapy",
        ),
        not_found_msg=(
            "mayapy interpreter not found. Install Maya or set $MAYAPY_EXE / "
            "$MAYA_LOCATION / MayaBridge.maya_path."
        ),
    ),
    template_dir=_TEMPLATE_DIR,
    # No launch_args: mayapy is a Python interpreter, so the runner's default runs the
    # script with its path in the env -- never on mayapy's ANSI-decoded command line.
    modes=(SAVE_AS,),
    launch_env=lambda: MayaBridge._headless_env(),
)


# Module-level template discovery -- kept so the slots (and tests) can list templates without a
# live engine. Thin wrappers over the shared :mod:`pythontk.core_utils.handoff.script_template` helpers.


class MayaBridge(BlenderExportMixin, ptk.ScriptLaunchBridge):
    """Export the Blender selection and run a chosen Maya import template.

    Named after its target app (``MayaBridge``), mirroring ``BlenderBridge``; the Maya-side
    counterpart is ``mayatk.BlenderBridge``. All Maya-specific config is the :data:`_SPEC` /
    :data:`_RUN_SPEC` dataclasses; this class adds only the Blender parameter bindings.

    Three ways out::

        bridge.send(objects)                  # -> a fresh interactive Maya
        bridge.save_as("C:/out/asset.ma")     # -> a .ma on disk, written here
        bridge.write_transfer("C:/out/asset.ma")  # -> what both hand Maya, as one file

    ``save_as`` is Blender's "export to Maya's native format": no Maya window, no manual import
    step, and ``objects=None`` means the whole scene rather than the selection; so it does to
    ``write_transfer``, which needs no Maya and is read by ``mayatk.BlenderSceneImport``.
    """

    spec = _SPEC
    run_spec = _RUN_SPEC
    #: The template folder (``templates/*.py``, both specs' ``template_dir``): what
    #: tentacle's Maya Bridge lists, reads each template's rows from, and opens.
    TEMPLATE_DIR = _TEMPLATE_DIR
    target_package = "mayatk"
    target_without = (
        "the scene opens in Maya whole, its shots and sounds as Maya's own nodes, and leaves "
        "what only Arnold reads of a light behind"
    )
    # Maya's own scene text.
    carriers = ("ma",)
    # ``save_as`` writes Maya's native scene format; a bare path gets ".ma" (ascii is
    # diffable, greppable, and survives a version bump -- ``.mb`` only on request).
    save_extensions = (".ma", ".mb")
    #: The parameters a running Maya alone acts on in a file, each as the log says it.
    MAYA_MAKES = {option.param: option.made for option in ptk.TransferOptions.taken(ptk.TransferOptions.made())}
    #: A whole scene crosses with its motion, whatever the panel's row was left at.
    scene_params = {"INCLUDE_ANIMATION": True}

    def __init__(self, maya_path: Optional[str] = None):
        super().__init__(app_path=maya_path)

    # Back-compat alias: existing callers / tests use ``.maya_path``.
    @property
    def maya_path(self) -> Optional[str]:
        return self.app_path

    @maya_path.setter
    def maya_path(self, value: Optional[str]) -> None:
        self.app_path = value

    @property
    def headless_app_path(self) -> Optional[str]:
        """The ``mayapy`` interpreter for the blocking ``save_as`` run.

        Derivation from :attr:`maya_path` WINS, so an explicit user path (or
        ``$MAYA_EXE``) drives both routes -- picking Maya 2024 for the send and 2025 for
        the save would be a silent version mismatch, and version consistency is worth
        more here than honoring a second, separately-set variable. The headless
        AppSpec's own discovery (``$MAYAPY_EXE`` / ``$MAYA_LOCATION`` / PATH / install
        scan) is the fallback, reached when the GUI binary is unresolvable OR when no
        ``mayapy`` sits beside it.
        """
        maya_exe = self.app_path
        derived = MayaBridge.mayapy_from_maya_exe(maya_exe) if maya_exe else None
        return derived or self.run_spec.app.resolve()

    @staticmethod
    def mayapy_from_maya_exe(maya_exe: str) -> Optional[str]:
        """Return the ``mayapy`` interpreter beside *maya_exe*, or ``None`` if absent.

        The bridge's :class:`pythontk.AppSpec` discovers the GUI binary
        (``.../bin/maya.exe``); the headless interpreter ships in the same ``bin`` dir.
        Lives here, with the rest of the Maya discovery config; ``MayaSceneImport``
        re-exports it for the pull direction.
        """
        exe = Path(maya_exe)
        # The install scan can return 'maya.EXE' -- the suffix check must be case-insensitive.
        candidate = exe.with_name(
            "mayapy.exe" if exe.suffix.lower() == ".exe" else "mayapy"
        )
        return str(candidate) if candidate.is_file() else None

    def save_app(self, out_path: str) -> Optional[str]:
        """:meth:`~pythontk.ScriptLaunchBridge.save_app`; none for a ``.ma``, written here."""
        return None if self.resolve_save_path(out_path).lower().endswith(".ma") else super().save_app(out_path)

    def save_as(self, out_path: str, objects: Optional[List[Any]] = None, **asked: Any) -> Optional[Dict[str, Any]]:
        """Write the scene, or *objects*, as a Maya scene. A ``.ma`` is written here, the
        same file with Maya on a machine or without it. A headless Maya
        (:meth:`~pythontk.ScriptLaunchBridge.save_as`, here or where :attr:`run_on` says)
        runs for what only Maya makes: a ``.mb``, a *template* asked for, and what
        :attr:`MAYA_MAKES` names, set otherwise than by default. With no Maya those are
        left as the file states them, and the log says so."""
        out, params = self.resolve_save_path(out_path), asked.get("params") or {}
        wanted = [word for name, word in self.MAYA_MAKES.items() if params.get(name, DEFAULTS[name]) != DEFAULTS[name]]
        if not out.lower().endswith(".ma") or super().save_app(out) and (wanted or asked.get("template")):
            return super().save_as(out_path, objects, **asked)
        kept = {name: value for name, value in asked.items() if name not in ("template", "timeout")}  # Maya's run's alone
        home = ptk.Workspace.for_path(out)
        if home is not None:  # where a scene's own media goes, whichever app wrote it
            kept.setdefault("media_dir", home.media_dir(out))
        written = self.write_transfer(out, objects, **kept)
        if not written:
            return None
        if wanted:
            self.logger.warning(ptk.TransferOptions.unmade("Maya", wanted, os.path.basename(written)))
        return {"output": written}

    # ------------------------------------------------------------------ parameter bindings
    @classmethod
    def params_registry(cls):
        """The parameter registry (``parameters.Parameters``, a
        ``uitk.bridge.ParamRegistry``): what tentacle's Maya Bridge builds its rows
        from, and :meth:`params_defaults` / :meth:`render_context` read. Imported on
        use: the registry is uitk's, and headless ``blender --background`` ships no
        Qt, so both readers fall back without it. Mirror of mayatk's
        ``BlenderBridge.params_registry``."""
        from blendertk.env_utils.maya_bridge import parameters as _params

        return _params.Parameters

    def params_defaults(self) -> Dict[str, Any]:
        # DEFAULTS and the tools' own (``super()``) are what every script is rendered
        # with; the widget specs are the PANEL SUBSET of them. A value with no widget
        # (``RIG_MODE``, ``REDUCE_KEYS``) is stated there alone, so it still
        # substitutes into every template (mirror of mayatk's BlenderBridge).
        stated = ptk.ScriptTools.defaults(self.TOOLS, beside=DEFAULTS)
        try:
            registry = self.params_registry()
        except ImportError:  # no Qt -- see DEFAULTS
            return stated
        return {**stated, **registry.defaults()}

    def render_context(self, params: Dict[str, Any]) -> Dict[str, str]:
        try:
            context = self.params_registry().render_context(params)
        except ImportError:  # no Qt -- pythontk's plain Python-literal formatting
            context = super().render_context(params)
        context.update(self.toolkit_context(_TEMPLATE_DIR / "_landing.py"))
        # What the Maya side names the media after that has no file of its own
        # (``<sourceimages>/<this scene's name>``).
        from blendertk.node_utils.data_nodes import DataNodes

        try:
            scene = DataNodes.scene_path()
        except ImportError:  # rendered outside Blender: no scene is open
            scene = ""
        context["SOURCE_SCENE"] = ptk.ScriptTemplate.child_path(scene or "untitled.blend")
        return context

    # ------------------------------------------------------------------ payload
    def convert_scene(
        self,
        scene_path: str,
        out_path: str,
        *,
        params: Optional[Dict[str, Any]] = None,
        media_dir: Optional[str] = None,
    ) -> Optional[str]:
        """Open the ``.blend`` at *scene_path* in THIS session and write it as a
        ``.ma`` (:meth:`write_transfer`): what a pull into Maya runs in a Blender of
        its own, on another machine too, where the files the scene names were sent beside
        it. It replaces what the session holds, so never call it in a person's.

        Parameters:
            scene_path: The scene.
            out_path: The ``.ma``.
            params: As :meth:`write_transfer`.
            media_dir: Where an image stored in the .blend, with no file of its
                own, is written; beside the ``.ma`` by default.

        Returns:
            Its path, or ``None`` on a handled, already-logged failure.
        """
        import bpy

        from blendertk.env_utils._env_utils import EnvUtils

        bpy.ops.wm.open_mainfile(filepath=os.path.abspath(str(scene_path)), load_ui=False)
        paths = ptk.RemotePaths.of_run()
        if paths.pairs:
            EnvUtils.open_sent_files(paths)
        kept = {"media_dir": media_dir} if media_dir else {}
        return self.write_transfer(out_path, params=params, **kept)

    def _produce(self, objects, request):
        """Write *objects* as the ``.ma`` the request names (``MaStating.save``, which leaves
        the scene as it was).

        ``Payload.extras["export_set"]`` is what was written: the hierarchy closure of
        *objects*. Animation is written only where the send asks for it.
        """
        from blendertk.env_utils.ma_file.ma_stating import MaStating

        params = {**DEFAULTS, **request.params}
        rig_mode = params.get("RIG_MODE") or "rig"
        if rig_mode not in ptk.RIG_MODES:
            raise ValueError(f"RIG_MODE must be one of {ptk.RIG_MODES}, not {rig_mode!r}")
        path = request.get("payload_path") or self._make_payload_path(self.payload_extension(request))
        stating = MaStating.save(
            path,
            self.scope_closure(objects, params),
            animation=self._includes_animation(params),
            rig=rig_mode == "rig",
            lights=params["INCLUDE_LIGHTS"],
            materials=params["INCLUDE_MATERIALS"],
            records=params["INCLUDE_SCENE_DATA"],
            units=bool(params["APPLY_UNIT_SCALE"]),
            triangulate=bool(params["TRIANGULATE"]),
            up=params.get("UP_AXIS") or "y",
            media=request.get("media_dir") or "",
            logger=self.logger,
        )
        return ptk.Payload(primary=path, extras={"export_set": stating.sent})

    @staticmethod
    def importer():
        """The engine CLASS that pulls a file of the other app into this scene:
        :class:`MayaSceneImport`. Mirror of mayatk's ``BlenderBridge.importer``.

        Its ``import_scene(src)`` reads a .ma, an .fbx, a USD and a glTF (KTX2 decoded
        first) as they are, and has a headless mayapy write a .mb as a .ma first;
        ``SCENE_EXTENSIONS`` are the scene files it converts.
        """
        from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport

        return MayaSceneImport

    def has_rig_logic(self, objects) -> bool:
        """Whether rig logic moves what a send of *objects* ships
        (``RigGraphExtractor.has_rig_logic``): the question a panel asks before it
        offers ``RIG_MODE`` ``"rig"``. Twin of mayatk's ``BlenderBridge.has_rig_logic``."""
        from blendertk.rig_utils.rig_graph_extract import RigGraphExtractor

        return RigGraphExtractor().has_rig_logic(scope=self._hierarchy_closure(objects))

    #: The way back of :meth:`check_trip`, run in a Blender the tooling starts.
    _TRIP_BACK = (
        "import json\n"
        "import bpy\n"
        "from blendertk import MayaSceneImport, SceneCensus\n"
        "bpy.ops.wm.read_factory_settings(use_empty=True)\n"
        "MayaSceneImport().import_scene({ma!r}, rig_mode={rig_mode!r}, use_cache=False, reduce_keys=False)\n"
        "bpy.context.scene.frame_set({frame!r})\n"
        "with open({out!r}, 'w', encoding='utf-8') as fh:\n"
        "    json.dump(SceneCensus.of_scene().to_dict(), fh)\n"
    )

    def check_trip(self, objects: Optional[Sequence[Any]] = None, rig_mode: str = "rig") -> List["ptk.CensusDifference"]:
        """Send *objects* (the scene where None) to Maya and back, and say how what
        returns differs from what left (``ptk.SceneCensus.differences``; none: intact).

        Maya opens and saves the send where it is installed (:meth:`save_as`); the way
        back lands in a Blender the tooling starts (``BlenderSceneFiles``), never in this
        scene, which the check leaves as it was. Twin of mayatk's ``BlenderBridge.check_trip``.

        Raises:
            RuntimeError: The send or the way back failed (the log says why).
        """
        import json

        import bpy

        from blendertk.env_utils.blender_scene_files import BlenderSceneFiles
        from blendertk.env_utils.scene_census import SceneCensus

        frame = bpy.context.scene.frame_current
        before = SceneCensus.of_scene(objects)
        with ptk.TempArtifacts.scoped("trip_check") as tmp:
            ma, out = tmp.path(extension=".ma"), tmp.path(extension=".json")
            sent = self.save_as(ma, None if objects is None else list(objects), params={"RIG_MODE": rig_mode, "INCLUDE_ANIMATION": True})
            if not sent or not os.path.exists(ma):
                raise RuntimeError("The send to Maya failed: its log says why.")
            code = self._TRIP_BACK.format(ma=ma, rig_mode=rig_mode, frame=frame, out=out)
            catalog = ptk.OperationCatalog.discover(["blendertk.operations"], hosts={"blender": BlenderSceneFiles.operation_host()})
            back = catalog.run("blender.python.exec", {"code": code}, apply=True)
            if not back.ok or not os.path.exists(out):
                raise RuntimeError(f"The way back from Maya failed: {back.error}")
            with open(out, encoding="utf-8") as fh:
                after = SceneCensus.from_dict(json.load(fh))
        return after.differences(before)

    # ------------------------------------------------------------------ launch env
    @staticmethod
    def _launch_env():
        """Child env for the launched Maya (see the spec comment); None = inherit.

        Import-safe outside Blender (tests, headless surface resolution): no bpy
        -> nothing to strip.
        """
        try:
            import bpy

            root = os.path.dirname(bpy.app.binary_path or "")
        except Exception:
            return None
        return ptk.AppLauncher.handoff_env(root or None)

    @staticmethod
    def _headless_env():
        """Child env for the ``save_as`` mayapy: :meth:`_launch_env` + the fast-start vars.

        Always a concrete dict (never ``None``): the fast-start vars have to be ADDED,
        and there is nothing to add them to unless the inherited env is materialized.
        """
        env = dict(MayaBridge._launch_env() or os.environ)
        env.update(_FAST_MAYA_ENV)
        return env

    @staticmethod
    def _build_mel_command() -> str:
        """Return the MEL passed to ``maya -command`` that exec's the rendered import script.

        ``-command`` runs MEL on startup; have it exec our rendered Python template in
        Maya's ``__main__``. It names no path: maya.exe decodes its command line in the
        ANSI code page (measured on Maya 2025: Cyrillic arrived as "???"), and the script
        sits beside the payload under %TEMP%, which holds the user's name. The deliverer
        always carries the path in the child env (``ptk.AppLauncher.PYTHON_ARGV_VAR``,
        item 0), and the MEL reads it from there. The file is compiled from BYTES:
        ``open().read()`` decoded it with Maya's locale (cp1252), which turned a UTF-8
        payload path inside the script into a different path. Only ``'`` inside the
        MEL ``"..."`` and no backslash -> nothing to escape.
        """
        var = ptk.AppLauncher.PYTHON_ARGV_VAR
        path = f"__import__('json').loads(__import__('os').environ.pop('{var}'))[0]"
        run = "(lambda p: exec(compile(open(p, 'rb').read(), p, 'exec'), globals()))"
        return f'python("{run}({path})")'


#: The bridge to the other app, by the one name both toolkits give theirs: a panel
#: that serves both hosts asks the toolkit for it (mayatk's is its BlenderBridge).
ForeignSceneBridge = MayaBridge

# -----------------------------------------------------------------------------

if __name__ == "__main__":
    bridge = MayaBridge()
    # bridge.send()                                       # into an empty scene
    # bridge.send(params={"CLEAR_SCENE": False})          # into the scene Maya starts with
    # bridge.send(params={"FRAME_VIEW": True})            # import + frame in view
    # bridge.send(params={"INCLUDE_MATERIALS": False})    # geometry only
    # bridge.save_as("C:/out/asset.ma")                   # whole scene -> .ma (blocking)
    # bridge.save_as("C:/out/asset.mb", objects)          # just these objects, binary
    bridge.send()
