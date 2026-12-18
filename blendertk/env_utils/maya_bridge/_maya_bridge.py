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
and ``save_as`` (:meth:`~pythontk.ScriptLaunchBridge.save_as`) runs ``mayapy`` headlessly on
``templates/_save_scene.py`` and returns a written ``.ma`` -- the same file, read the same way.

Its panel is tentacle's DCC Bridge (the Maya Bridge in Blender, ``slots/tools/dcc_bridge.py``),
which reads :meth:`MayaBridge.params_registry` and :attr:`MayaBridge.TEMPLATE_DIR` off this
engine. ``import bpy`` and the Qt-only ``parameters`` import are deferred so the engine surface
resolves under headless ``blender --background`` (no Qt).
Windows-focused (Maya install layout).
"""

from __future__ import annotations

import contextlib
import os
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Mapping, Optional, Tuple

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
    "INCLUDE_MATERIALS": True,
    "INCLUDE_SCENE_DATA": True,
    # The sent lights, each with its statement in the manifest (mirror of mayatk's).
    "INCLUDE_LIGHTS": True,
    # Which Maya shader the rebuild targets: each material's own (mayatk's
    # MatManifest.shader_for), so every one reads this scene's own image files. A
    # Maya without shaderFX degrades to standardSurface with a named warning.
    "SHADER_TYPE": "auto",
    "APPLY_UNIT_SCALE": True,
    "INCLUDE_ANIMATION": False,
    "TRIANGULATE": False,
    "CLEAR_SCENE": False,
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
        bridge.save_as("C:/out/asset.ma")     # -> a .ma on disk (blocking, headless mayapy)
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
        "the scene opens in Maya with its rigs, lights, materials and keys, and leaves its "
        "shots, its sounds and what only Arnold reads of a light behind"
    )
    # Maya's own scene text.
    carriers = ("ma",)
    # ``save_as`` writes Maya's native scene format; a bare path gets ".ma" (ascii is
    # diffable, greppable, and survives a version bump -- ``.mb`` only on request).
    save_extensions = (".ma", ".mb")
    #: A whole scene crosses with its motion, whatever the panel's row was left at.
    scene_params = {"INCLUDE_ANIMATION": True}
    #: Blender's ``file_format`` values Maya's file node opens as 0 x 0
    #: (measured on 2025): an image in one, on disk or stored, is sent as a PNG.
    MAYA_UNREADABLE_FORMATS = ("WEBP",)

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

    def save_as(self, out_path: str, objects: Optional[List[Any]] = None, **asked: Any) -> Optional[Dict[str, Any]]:
        """:meth:`~pythontk.ScriptLaunchBridge.save_as`, and with no Maya on this
        machine a ``.ma`` all the same: what Maya would be handed is a scene it opens.
        What Maya finishes in it waits, and the log says so."""
        out = self.resolve_save_path(out_path)
        if self.headless_app_path or not out.lower().endswith(".ma"):
            return super().save_as(out, objects, **asked)
        kept = {name: value for name, value in asked.items() if name not in ("template", "timeout")}  # Maya's run's alone
        written = self.write_transfer(out, objects, **kept)
        if not written:
            return None
        self.logger.warning(
            f"No Maya on this machine: {os.path.basename(written)} is written without it. It opens with its rigs, "
            "lights, materials and keys; its shots and sounds land when mayatk imports it."
        )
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
        try:
            registry = self.params_registry()
        except ImportError:  # no Qt -- see DEFAULTS
            return dict(DEFAULTS)
        return registry.defaults()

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
        its own. It replaces what the session holds, so never call it in a person's.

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

        bpy.ops.wm.open_mainfile(filepath=os.path.abspath(str(scene_path)), load_ui=False)
        kept = {"media_dir": media_dir} if media_dir else {}
        return self.write_transfer(out_path, params=params, **kept)

    @staticmethod
    @contextlib.contextmanager
    def _maya_names(objects) -> Iterator[Dict[str, str]]:
        """*objects* and the materials they wear under names Maya can hold, for the
        write alone: yields ``{was: is}`` of the objects, and puts every name back.

        Maya reads no node whose name holds anything but letters, digits and
        underscores (``CABINET.001``), a namespace's ``:`` aside (``ptk.MaText.spelled``).
        A spelling already taken gets a number; a linked library's name is not this
        file's to change, and stays."""
        import bpy

        sent = set(objects)
        worn = {slot.material for o in objects for slot in o.material_slots if slot.material}
        names: Dict[str, str] = {}
        changed: List[Tuple[Any, str]] = []
        try:
            for block, renamed in ((bpy.data.objects, sent), (bpy.data.materials, worn)):
                taken = {item.name for item in block}
                # A list first: the collection is ordered by name, so it reorders
                # under a rename.
                for item in [item for item in block if item in renamed]:
                    was = name = item.name
                    if item.library is None:
                        name = safe = ptk.MaText.spelled(was)
                        index = 1
                        while name != was and name in taken:
                            name, index = f"{safe}_{index}", index + 1
                    if name != was:
                        taken.add(name)
                        changed.append((item, was))
                        item.name = name
                    if renamed is sent:
                        names[was] = item.name
            yield names
        finally:
            for item, was in changed:
                item.name = was

    def _produce(self, objects, request):
        """State *objects* as a ``.ma`` (:meth:`_state`), and beside them what that has no
        place for, which the Maya side lands (mayatk's ``BlenderSceneImport.import_payload``).

        The scene is a person's, open in front of them, so everything the write needs
        changed is put back: the names Maya cannot hold (:meth:`_maya_names`) and what is
        hidden (Blender evaluates no hidden object: it would be written at the world's
        origin). Animation is written only where something reads time.

        ``Payload.extras["export_set"]`` is what was written: the hierarchy closure of
        *objects*.
        """
        from blendertk.anim_utils._anim_utils import AnimUtils
        from blendertk.anim_utils.shots.shot_sequencer.sequencer_host import SequencerHost

        params = {**DEFAULTS, **request.params}
        rig_mode = params.get("RIG_MODE") or "auto"
        if rig_mode not in ptk.RIG_MODES:
            raise ValueError(f"RIG_MODE must be one of {ptk.RIG_MODES}, not {rig_mode!r}")
        # A scene nothing reads time in holds one pose, whatever constraints and
        # drivers it holds and however long its range: it crosses as a still.
        params["INCLUDE_ANIMATION"] = (
            self._includes_animation(params) and AnimUtils.scene_reads_time()
        )
        objects = self.scope_closure(self._settled(objects), params)
        if not params["INCLUDE_LIGHTS"]:
            # One that holds something stays, as the group it is then.
            objects = [obj for obj in objects if obj.type != "LIGHT" or obj.children]
        path = request.get("payload_path") or self._make_payload_path(
            self.payload_extension(request)
        )
        with SequencerHost.transient_edit(), self._maya_names(objects) as names:
            stating = self._stating(objects, params, names)
            sections = self._manifest_sections(
                objects,
                path,
                params,
                rig=rig_mode == "rig",
                names=names,
                media_dir=request.get("media_dir"),
                told=stating.told,
            )
            self._state(stating, objects, path, sections)
        return ptk.Payload(primary=path, extras={"export_set": objects})

    def _stating(self, objects: List[Any], params: Dict[str, Any], names: Mapping[str, str]) -> Any:
        """What writes *objects* as a ``.ma`` (``MaStating``), told what a person knows
        each by where the write renamed it (*names*, :meth:`_maya_names`)."""
        import bpy

        from blendertk.env_utils.ma_file.ma_stating import MaStating

        scene = bpy.context.scene
        return MaStating(
            objects,
            (scene.frame_start, scene.frame_end) if params["INCLUDE_ANIMATION"] else None,
            self.logger,
            units=bool(params["APPLY_UNIT_SCALE"]),
            triangulate=bool(params["TRIANGULATE"]),
            materials=bool(params["INCLUDE_MATERIALS"]),
            up=params.get("UP_AXIS") or "y",
            known={is_: was for was, is_ in names.items() if is_ != was},
        )

    def _state(self, stating: Any, objects: List[Any], path: str, sections: Dict[str, Any]) -> None:
        """Write *objects* as the ``.ma`` at *path* (*stating*, :meth:`_stating`): their
        geometry, places and motion, and each of *sections* the file can state; what is left
        of them goes with it."""
        from blendertk.anim_utils._anim_utils import AnimUtils

        with AnimUtils.evaluable_override(objects):
            stating.write(path, sections)
        for notice in stating.notices:
            self.logger.warning(notice)
        self._put_manifest(stating.left, path)

    def _read(self, what: str, section: Callable[[], Any]) -> Any:
        """*section*'s answer; one that cannot be read is left out and said, and the
        rest still crosses."""
        try:
            return section()
        except Exception:  # noqa: BLE001
            self.logger.warning(f"{what} could not be read: sent without.", exc_info=True)
            return None

    def _manifest_sections(
        self,
        objects,
        path: str,
        params: Mapping[str, Any],
        rig: bool = False,
        names: Optional[Mapping[str, str]] = None,
        media_dir: Optional[str] = None,
        told: Optional[Callable[[str], str]] = None,
    ) -> Dict[str, Any]:
        """What is said of *objects* beside their geometry, each section that has something
        to say. One that cannot be read is left out and said.

        Parameters:
            objects: What is written: the hierarchy closure, each as it is named in the file.
            path: The file they are said of.
            params: What the send asks for, a panel's rows.
            rig: Say the scene's rig, for the file to hold where it can.
            names: ``{was: is}`` of the objects renamed for the write
                (:meth:`_maya_names`): a record holds the names a person knows.
            media_dir: Where an image with no file of its own is written
                (:meth:`_sent_image`); ``<path>.media`` by default.
            told: What the file holds an object written as a name by
                (``MaStating.told``): a record names each node so, a path where two
                share a name.
        """
        from blendertk.env_utils._env_utils import EnvUtils
        from blendertk.node_utils.data_nodes import DataNodes

        names = dict(names or {})
        known_as = {is_: was for was, is_ in names.items()}

        def spell(name: str) -> str:
            # A record may name what is not in the set, or gone: spelled alike.
            written = names.get(name) or (ptk.MaText.spelled(name) if names else name)
            return told(written) if told else written

        # By the name a record knows each by, and by the one it is found under now.
        known = list(dict.fromkeys(name for o in objects for name in (known_as.get(o.name, o.name), o.name)))
        store = media_dir or os.path.splitext(path)[0] + ".media"
        said = ptk.HandoffManifest
        rows = (
            (said.EMPTIES, True, "Empties", lambda: self._manifest_empties(objects)),
            (said.VISIBILITY, True, "What the screen hides", lambda: self._manifest_visibility(objects)),
            (said.SCENE, True, "The time setup", EnvUtils.scene_settings),
            (said.LIGHTS, params["INCLUDE_LIGHTS"], "Lights", lambda: self._manifest_lights(objects)),
            (said.KEYS, params["INCLUDE_ANIMATION"], "The keys set by hand", lambda: self.key_curves(objects, told)),
            (said.RIG, rig, "The rig", lambda: self._manifest_rig(params)),
            # Sections of their own: the shots' and the other records', the materials' and their names.
            (None, params["INCLUDE_SCENE_DATA"], "Scene records", lambda: DataNodes.transfer_sections(spell=spell, objects=known)),
            (None, params["INCLUDE_MATERIALS"], "Materials", lambda: self._manifest_materials(objects, store)),
        )
        sections: Dict[str, Any] = {}
        for name, wanted, what, read in rows:
            got = self._read(what, read) if wanted else None
            sections.update({name: got} if name else got or {})
        return {name: section for name, section in sections.items() if section}

    def _put_manifest(self, said: Dict[str, Any], path: str) -> None:
        """Put the sections *said* in the file at *path*, and say what they carry."""
        manifest_cls = ptk.HandoffManifest
        if not said:
            return
        manifest_cls.build(**{manifest_cls.VERSION_KEY: manifest_cls.VERSION, **said}).write(path)

        def count(name: str) -> int:
            return len(said.get(name) or ())

        records = [manifest_cls.SHOTS] * (manifest_cls.SHOTS in said) + sorted(
            said.get(manifest_cls.RECORDS) or {}
        )
        carried = [
            f"{count(manifest_cls.MATERIALS)} material(s)",
            f"{count(manifest_cls.LIGHTS)} light(s)",
            records and f"scene data ({', '.join(records)})",
        ]
        self.logger.info(f"For the Maya side to finish: {', '.join(part for part in carried if part)}.")

    def _manifest_materials(self, objects, media_dir: str) -> Dict[str, Any]:
        """The ``materials`` section of *objects*, and ``scene_materials``, every one
        they wear; ``{}`` where none states anything.

        One entry per material (:meth:`_material_entry`), naming its own image files
        (one stored in the .blend, with none on disk, or in a format Maya cannot open,
        written out under *media_dir*: :meth:`_sent_image`). An entry whose images
        never resolved (a broken link, a generated image) is written too: it must
        surface as a named warning in Maya, never as gray geometry."""

        def sent(image):
            return self._sent_image(image, media_dir)

        worn: Dict[Any, List[str]] = {}
        for obj in objects:
            if obj.type == "MESH":
                for mat in dict.fromkeys(slot.material for slot in obj.material_slots if slot.material):
                    worn.setdefault(mat, []).append(obj.name)
        entries: List[Dict[str, Any]] = []
        for mat, wearers in worn.items():
            files, image_nodes = self._material_files(mat, sent)
            entry = self._material_entry(mat, wearers, files, images=image_nodes, sent=sent)
            # With no image, and no Principled BSDF to read a value from, it is
            # its viewport color.
            if image_nodes or entry.get("props"):
                entries.append(entry)
        if not entries:  # the names only tell the entries' materials from the rest
            return {}
        return {
            ptk.HandoffManifest.MATERIALS: entries,
            ptk.HandoffManifest.SCENE_MATERIALS: [mat.name for mat in worn],
        }

    @staticmethod
    def _manifest_visibility(objects) -> Dict[str, Any]:
        """The ``visibility`` section: ``{name: [[frame, 1|0], ...]}`` for an object
        whose show/hide is keyed, in Maya's sense (1 shows), and ``{name: 0}`` for
        one the screen does not show.

        Each says itself (:meth:`_shown`). What an ancestor's keys
        already say is left out: Maya inherits visibility and Blender does not, so
        an import into Blender keys an ancestor's show/hide onto each descendant,
        and sent back as they stand they would go one level deeper every round trip
        (65 -> 85 animated objects in one, measured). An object hidden by its keys
        is not stated hidden as well, which would pin it, and neither are the scene's
        data nodes, which every toolkit hides for itself."""
        from blendertk.node_utils.data_nodes import DataNodes

        shown = {obj: MayaBridge._shown(obj) for obj in objects}
        tracks = {obj: keys for obj, keys in shown.items() if isinstance(keys, list) and keys}
        out: Dict[str, Any] = {}
        for obj, keys in tracks.items():
            above = obj.parent
            while above is not None and above not in tracks:
                above = above.parent
            if above is None or tracks[above] != keys:
                out[obj.name] = keys
        for obj, state in shown.items():
            if state == 0 and not DataNodes.is_carrier(obj.name):
                out[obj.name] = 0
        return out

    #: What a key hides an object by, the one a person sees first.
    _HIDES = ("hide_viewport", "hide_render")

    @classmethod
    def _shown(cls, obj: Any) -> Any:
        """How the screen shows *obj*, in Maya's sense: 1 shown, 0 hidden, or the
        keys that say (``[[frame, 1 | 0], ...]``; ``hide_viewport``'s before
        ``hide_render``'s: the way to Blender lands both from one Maya channel, and
        it is the one a person sees)."""
        from blendertk.anim_utils._anim_utils import AnimUtils
        from blendertk.env_utils.usd import UsdUtils

        curves = {fc.data_path: fc for fc in AnimUtils.get_fcurves([obj])}
        for path in cls._HIDES:
            if path in curves:
                return sorted([float(k.co[0]), 0.0 if k.co[1] else 1.0] for k in curves[path].keyframe_points)
        return 0 if UsdUtils.hidden_objects([obj]) else 1

    def _rig_frames(self, params: Dict[str, Any]) -> List[float]:
        """The frames a send's rig is sampled at for its check: the ends and the middle
        of the range an animated write bakes, else the frame a static one is written at."""
        import bpy

        scene = bpy.context.scene
        if self._includes_animation(params):
            start, end = scene.frame_start, scene.frame_end
            return [float(frame) for frame in sorted({start, (start + end) // 2, end})]
        return [float(scene.frame_current)]

    def has_rig_logic(self, objects) -> bool:
        """Whether rig logic moves what a send of *objects* ships
        (``RigGraphExtractor.has_rig_logic``): the question a panel asks before it
        offers ``RIG_MODE`` ``"rig"``. Twin of mayatk's ``BlenderBridge.has_rig_logic``."""
        from blendertk.rig_utils.rig_graph_extract import RigGraphExtractor

        return RigGraphExtractor().has_rig_logic(scope=self._hierarchy_closure(objects))

    def _manifest_rig(self, params: Mapping[str, Any]) -> Dict[str, Any]:
        """The ``rig`` section: the scene's rig (``RigGraphExtractor.section``), which the
        file holds as Maya's own nodes where it can; the rest arrives as its keys."""
        from blendertk.rig_utils.rig_graph_extract import RigGraphExtractor

        section = RigGraphExtractor().section(self._rig_frames(params)) or {}
        records = (section.get("graph") or {}).get("records") or []
        if not records:
            return {}
        self.logger.info(
            f"Rig: {len(records)} record(s) to build for Maya, "
            f"{section['coverage'].get('unaccounted', 0)} driver(s) unaccounted."
        )
        return section

    def _manifest_lights(self, objects) -> List[Dict[str, Any]]:
        """The ``lights`` section for the lights among *objects*
        (``btk.LightStatements.entries``), each keyed to its node by the object
        names, with the light's aim. What a light's read reported is logged by name."""
        import bpy

        from blendertk.light_utils.light_statements import LightStatements

        found = []
        for obj in objects:
            obj = bpy.data.objects.get(obj) if isinstance(obj, str) else obj
            if obj is not None and obj.type == "LIGHT":
                found.append(obj)
        if not found:
            return []
        lights, notices = LightStatements.entries(found)
        for notice in notices:
            self.logger.warning(notice)
        return lights

    @staticmethod
    def _manifest_empties(objects) -> List[Dict[str, str]]:
        """``[{name, display_type}, ...]`` for every EMPTY in the export set.

        Maya tells a group from a locator, and an Empty is either. The display type
        carries the author's intent: ``PLAIN_AXES`` (Blender's default) reads as "structure" -- a
        parent becomes a Maya group, a leaf a locator -- while any OTHER
        display type is a deliberate marker and stays a locator even with
        children. A ``maya_node_type`` custom property
        (``NodeUtils.MAYA_NODE_TYPE_PROP``: stamped by the pull direction on
        round-tripped scenes, and by blendertk's own builders -- locator rigs,
        locators, groups) overrides both.
        """
        import bpy

        from blendertk.node_utils._node_utils import NodeUtils

        empties = []
        for obj in objects:
            obj = bpy.data.objects.get(obj) if isinstance(obj, str) else obj
            if obj is None or obj.type not in ("EMPTY", "CURVES"):
                continue  # hair (CURVES) has no shape in the file: a node like an Empty's
            entry = {"name": obj.name, "display_type": getattr(obj, "empty_display_type", "PLAIN_AXES")}
            node_type = obj.get(NodeUtils.MAYA_NODE_TYPE_PROP)
            if node_type:
                entry[ptk.HandoffManifest.NODE_TYPE_KEY] = str(node_type)
            empties.append(entry)
        return empties

    #: Each transform data path -> its ``ptk.HandoffManifest.KEY_FAMILIES``
    #: family (a turn stated as an axis and angle crosses as its samples).
    KEYED_PATHS = {
        "location": "translate",
        "rotation_euler": "rotate",
        "scale": "scale",
        "rotation_quaternion": "quaternion",
    }

    @staticmethod
    def key_curves(
        objects: Optional[List[Any]] = None, told: Optional[Callable[..., str]] = None
    ) -> Dict[str, Dict[str, Dict[str, Any]]]:
        """The hand-off manifest's ``keys`` (``ptk.HandoffManifest.KEYS``):
        ``{node: {channel: curve}}``, each hand-set transform fcurve whole, an
        object's and each of its pose bones' (under the bone's name).

        What moves a node is stated as samples, one a frame where a curve is not
        plain; these go in the samples' place, so an author's keys, tangents and steps
        arrive as they were set (``ptk.KeyCurve.land``). *channel* is ``ptk.HandoffManifest``'s
        vocabulary (:attr:`KEYED_PATHS`); *curve* is ``ptk.KeyCurve.to_dict``
        data in Blender's units (``AnimUtils.get_key_curves``). A curve keyed
        on every frame is a bake, whose samples say all its keys do: left out.
        The transfer's alone: no delivery reads it.

        Parameters:
            objects: The objects to read; ``None`` -- every one in the scene.
            told: What a file holds each node by (``MaStating.told``: ``told(object)``,
                ``told(armature, bone)``); the section then names each so, the bones of
                two armatures that share a name apart.

        Returns:
            The section, ``{}`` when nothing listed is keyed by hand.
        """
        import bpy

        from blendertk.anim_utils._anim_utils import AnimUtils

        objects = list(bpy.context.scene.objects) if objects is None else list(objects)
        prefix = 'pose.bones["'
        out: Dict[str, Dict[str, Dict[str, Any]]] = {}
        for obj in objects:
            for fc in AnimUtils.get_fcurves([obj]):
                owner, path = obj.name, fc.data_path
                if path.startswith(prefix):
                    owner, _, path = path[len(prefix) :].partition('"].')
                    owner = told(obj.name, owner) if told else owner
                elif told:
                    owner = told(owner)
                family = MayaBridge.KEYED_PATHS.get(path)
                axes = ptk.HandoffManifest.KEY_FAMILIES.get(family or "", "")
                if fc.array_index >= len(axes):
                    continue
                for curve in AnimUtils.get_key_curves([fc]):
                    if not ptk.MathUtils.keyed_every_frame(curve.times(), [k.value for k in curve.keys]):
                        out.setdefault(owner, {})[family + axes[fc.array_index]] = curve.to_dict()
        return out

    @staticmethod
    def _node_tree(mat):
        """The tree *mat* renders through (``MatUtils.get_node_tree``)."""
        from blendertk.mat_utils._mat_utils import MatUtils

        return MatUtils.get_node_tree(mat)

    @classmethod
    def _material_files(cls, mat, sent=None) -> Tuple[List[str], int]:
        """``(files, image_node_count)`` -- every image-texture file feeding *mat*,
        each image's file by *sent* (``image -> path``; default: its own).

        Free-form walk of the whole node tree (node groups included): the manifest
        carries EVERYTHING; classification into map types happens Maya-side via the
        shared ``ptk.MapFactory`` filename taxonomy.
        """
        if sent is None:
            sent = cls._image_path
        files: List[str] = []
        node_count = 0

        def walk(tree, seen):
            nonlocal node_count
            if tree is None or tree in seen:
                return
            seen.add(tree)
            for node in tree.nodes:
                if node.bl_idname == "ShaderNodeTexImage":
                    if node.image is not None:
                        node_count += 1
                    path = cls._file_on_disk(sent(node.image)) if node.image is not None else None
                    if path and path not in files:
                        files.append(path)
                elif node.bl_idname == "ShaderNodeGroup":
                    walk(node.node_tree, seen)

        walk(cls._node_tree(mat), set())
        return files, node_count

    @classmethod
    def _material_entry(
        cls, mat, objects=(), files=None, images=None, sent=False
    ) -> Dict[str, Any]:
        """*mat*'s manifest entry: its reading (``MatManifest.reading``: one
        walk of the graph, shared with the delivery) and what binds it
        (``ptk.MaterialReading.entry``).

        Each map is stated by the channel it drives and how it reaches it (the
        output read, an inversion), so the Maya side builds a file whose name
        says no map type, or says another, as the graph has it; a channel two
        images are mixed into states nothing. Each file is spelled as Maya
        opens it: on disk as :meth:`_material_files` spells one (a tile set by
        its first tile), and through the SYSTEM ANSI code page (an image in a
        folder that page cannot hold -- Cyrillic on cp1252 -- became a file
        node reading "???" with outSize 0, so it gets the 8.3 form; a name the
        page holds, which the filename classification reads, is kept). A map
        whose image is not on disk names it as this scene does; *sent*
        (``image -> path``) states one its own way (:meth:`_sent_image`).
        *files* (every image file of the material; read where not given) no
        map states are the entry's ``files``, placed Maya-side by name; images
        the entry states none of (*images*, the count of its image nodes) are
        said there too.
        """
        from blendertk.mat_utils.mat_manifest import MatManifest

        maya_path = ptk.AppLauncher.ansi_safe_path

        def spell(file):
            path = cls._file_on_disk(file)
            return maya_path(path) if path else None

        if files is None:
            files = cls._material_files(mat)[0]
        return ptk.MaterialReading.entry(
            MatManifest.reading(mat, stored=sent),
            files=[maya_path(path) for path in files],
            spell=spell,
            objects=objects,
            shader_type="principled_bsdf",
            images=images,
        )

    @staticmethod
    def _image_path(image) -> str:
        """*image*'s own file as a path of this machine, on disk or not."""
        from blendertk.mat_utils._mat_utils import _MatUtilsInternal

        return _MatUtilsInternal._abspath(image)

    @classmethod
    def _sent_image(cls, image, media_dir: str) -> str:
        """*image*'s file as a payload names it: its own, or a copy written under
        *media_dir* of one stored in the .blend with
        none on disk, and as a PNG of one in a format Maya cannot open
        (:attr:`MAYA_UNREADABLE_FORMATS`), on disk or stored. The Maya side
        copies those into its project and removes them with the payload
        (``BlenderSceneImport.import_payload``'s ``media_home``)."""
        from blendertk.mat_utils._mat_utils import _MatUtilsInternal

        return _MatUtilsInternal._stored_image_file(
            image,
            store=media_dir,
            refuse=cls.MAYA_UNREADABLE_FORMATS,
        )

    @staticmethod
    def _file_on_disk(path: Optional[str]) -> Optional[str]:
        """*path* as a file that is on disk, or None.

        UDIM/UVTILE sets flatten to their lowest existing tile: a material's entry
        names one file a slot, and one real tile beats an unresolvable token.
        """
        if not path:
            return None
        path = os.path.abspath(path)
        if ptk.TiledPath.has_token(path):
            tiles = ptk.TiledPath.tiles(path)
            return os.path.normpath(tiles[0]) if tiles else None
        return path if os.path.isfile(path) else None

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


# -----------------------------------------------------------------------------

if __name__ == "__main__":
    bridge = MayaBridge()
    # bridge.send()                                       # additive import
    # bridge.send(params={"CLEAR_SCENE": True})           # clean-slate / new scene
    # bridge.send(params={"FRAME_VIEW": True})            # import + frame in view
    # bridge.send(params={"INCLUDE_MATERIALS": False})    # geometry only
    # bridge.save_as("C:/out/asset.ma")                   # whole scene -> .ma (blocking)
    # bridge.save_as("C:/out/asset.mb", objects)          # just these objects, binary
    bridge.send()
