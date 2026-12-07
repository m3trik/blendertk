# !/usr/bin/python
# coding=utf-8
"""Maya bridge engine -- export the Blender selection and run a chosen import template in Maya.

The Blender half of the Maya<->Blender object hand-off (``btk.MayaBridge`` <-> ``mtk.BlenderBridge``).
A thin :class:`pythontk.ScriptLaunchBridge` subclass: the shared ``send()`` skeleton, the template
discovery / ``BRIDGE_MODES`` / ``__KEY__`` substitution machinery, and the
render-script-then-launch-a-fresh-app deliverer all live upstream in
:mod:`pythontk.core_utils.handoff.app_handoff`. The Blender-side selection + FBX export come from
:class:`blendertk.env_utils.handoff_export.BlenderExportMixin` (shared with the Unity bridge). This
file owns only the Maya-specific bits, declared as a :class:`pythontk.ScriptLaunchSpec` dataclass
(executable discovery + the ``-command`` MEL wrapper that exec's the rendered Python template) plus
the parameter bindings.

Two delivery *modes* ride the one export pipeline (:attr:`spec` / :attr:`run_spec`, dispatched by
``HandoffBridge.deliverers``): ``send_to`` launches an interactive Maya on the ``import`` template,
and ``save_as`` (:meth:`~pythontk.ScriptLaunchBridge.save_as`) runs ``mayapy`` headlessly on
``templates/_save_scene.py`` and returns a written ``.ma`` -- same FBX, same material manifest, no
second export path.

Its panel is tentacle's DCC Bridge (the Maya Bridge in Blender, ``slots/tools/dcc_bridge.py``),
which reads :meth:`MayaBridge.params_registry` and :attr:`MayaBridge.TEMPLATE_DIR` off this
engine. ``import bpy`` and the Qt-only ``parameters`` import are deferred so the engine surface
resolves under headless ``blender --background`` (no Qt).
Windows-focused (Maya install layout).
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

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
    "CARRIER": "fbx",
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

    Two ways out::

        bridge.send(objects)                  # -> a fresh interactive Maya
        bridge.save_as("C:/out/asset.ma")     # -> a .ma on disk (blocking, headless mayapy)

    ``save_as`` is Blender's "export to Maya's native format": no Maya window, no manual import
    step, and ``objects=None`` means the whole scene rather than the selection.
    """

    spec = _SPEC
    run_spec = _RUN_SPEC
    #: The template folder (``templates/*.py``, both specs' ``template_dir``): what
    #: tentacle's Maya Bridge lists, reads each template's rows from, and opens.
    TEMPLATE_DIR = _TEMPLATE_DIR
    # Both carriers: Maya reads USD natively through mayaUsd (the receiving
    # templates route on the payload's extension). FBX first -- the shipped
    # default; USD is the opt-in parallel, refused for linked duplicates (the
    # mixin's ``usd_flattens_instances`` stays False: this is a scene hand-off).
    carriers = ("fbx", "usd")
    # ``save_as`` writes Maya's native scene format; a bare path gets ".ma" (ascii is
    # diffable, greppable, and survives a version bump -- ``.mb`` only on request).
    save_extensions = (".ma", ".mb")
    # One whole take, never a per-shot split: Maya's importer plays one take,
    # and the shots cross as manifest data (the ``shots`` section) that mayatk
    # lands in the Shot Sequencer.
    split_takes = False
    # The sent lights cross, each stated in the manifest's ``lights`` section.
    include_lights = DEFAULTS["INCLUDE_LIGHTS"]
    # Both scenes are on this machine: Maya's materials name this scene's own
    # files, and a file node cannot read an image out of an FBX.
    embed_textures = False
    #: Blender's ``file_format`` values Maya's file node opens as 0 x 0
    #: (measured on 2025): a stored image in one is sent as a PNG.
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
        # Mirror of mtk.BlenderBridge: the launched child must be able to import
        # the toolkit or the material rebuild silently degrades to "mayatk
        # unavailable". Maya honors PYTHONPATH where Blender does not, so this leg
        # happened to work wherever mayatk was already on it -- by environment
        # luck, not by construction. Only the two roots the template needs are
        # passed, never Blender's whole sys.path (its 3.13 stdlib must not shadow
        # Maya's 3.11).
        context["EXTRA_SYS_PATH"] = repr(self.import_roots("mayatk", "pythontk"))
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
    def _produce(self, objects, request):
        """Export the FBX (via the mixin), then put the manifest in it.

        Blender's FBX exporter only carries images wired (almost) directly into
        Principled sockets -- packed ORM/MSAO through SeparateColor, AO multiplies
        and node-group plumbing export as NOTHING, so real production materials
        arrived in Maya gray (live report). The manifest carries each textured
        material's ORIGINAL image files (one stored in the .blend, with none on
        disk, written out beside the payload for the Maya side to keep:
        :meth:`_sent_image`); the Maya-side ``import`` template replays
        it through mayatk's existing ``BlenderSceneImport`` applier -- the same
        manifest contract the pull direction has always used. It also carries the
        exported Empties (name + display type), which the Maya side reads to
        restore each one as the CORRECT node type -- group vs locator -- so the
        section is written even for a materials-off send. Best-effort: a
        manifest failure must never cost the user the send itself.

        The walk covers ``Payload.extras["export_set"]`` -- the mixin's
        hierarchy closure -- not the caller's seed list: a group-Empty send
        must manifest its DESCENDANT meshes' materials.
        """
        payload = super()._produce(objects, request)
        export_set = payload.extras.get("export_set") or objects
        try:
            self._write_manifest(
                export_set,
                payload.primary,
                include_materials=bool(request.params.get("INCLUDE_MATERIALS", True)),
                include_scene_data=bool(
                    request.params.get(
                        "INCLUDE_SCENE_DATA", DEFAULTS["INCLUDE_SCENE_DATA"]
                    )
                ),
                include_lights=self._includes_lights(request.params),
            )
        except Exception:  # noqa: BLE001
            self.logger.warning(
                "No manifest written; Maya keeps the FBX-carried materials "
                "and falls back to the children-based Empty repair.",
                exc_info=True,
            )
        return payload

    def _write_manifest(
        self,
        objects,
        fbx_path: str,
        include_materials: bool = True,
        include_scene_data: bool = True,
        include_lights: bool = False,
    ) -> None:
        """Write the payload's manifest for *objects* (no-op when there is nothing to say).

        *include_lights* adds the ``lights`` section (:meth:`_manifest_lights`):
        each sent light's statement, keyed to its node as the carrier spells it.

        Same schema as the pull direction's collector in
        ``mayatk/env_utils/blender_bridge/templates/_import_scene.py`` (kept in
        step by hand -- that copy is dependency-free by template contract and runs
        the whole scene; this one is in-process and scoped to the exported set):
        one entry per material with its resolved image files, plus
        ``scene_materials`` naming EVERY material on the set so the Maya side's
        rename-on-clash matching can't claim an untextured sibling, plus
        ``empties`` (see :meth:`_manifest_empties`) and ``instances`` (see
        :meth:`_manifest_instances`).

        *include_scene_data* adds the scene's portable records
        (``DataNodes.transfer_sections``): the shots under ``shots`` and every
        other one keyed under ``records``, memberships and ledger claims
        scoped to the export set -- neither carrier has a place for them, and
        mayatk's ``BlenderSceneImport`` lands them through the same engine.
        Names are recorded as Blender spells them; the Maya side respells
        through its importer (``FBXASC`` off an FBX, the sanitized prim off a
        USD), as it does for every other section.  Written atomically
        (``ptk.HandoffManifest``): a send that died mid-write must not leave a
        truncated manifest the consumer would read as "nothing to say".
        """
        import bpy

        from blendertk.node_utils.data_nodes import DataNodes

        empties = self._manifest_empties(objects)
        instances = self._manifest_instances(objects)
        lights = self._manifest_lights(objects, fbx_path) if include_lights else []
        scene_data = (
            DataNodes.transfer_sections(
                objects=[o if isinstance(o, str) else o.name for o in objects]
            )
            if include_scene_data
            else {}
        )
        def sent(image):
            return self._sent_image(image, fbx_path)

        entries: List[Dict[str, Any]] = []
        by_material: Dict[str, Dict[str, Any]] = {}
        scene_materials: List[str] = []
        for obj in objects if include_materials else ():
            obj = bpy.data.objects.get(obj) if isinstance(obj, str) else obj
            if obj is None or obj.type != "MESH":
                continue
            for slot in obj.material_slots:
                mat = slot.material
                if mat is None:
                    continue
                if mat.name not in scene_materials:
                    scene_materials.append(mat.name)
                if mat.name in by_material:
                    entry = by_material[mat.name]
                    if obj.name not in entry["objects"]:
                        entry["objects"].append(obj.name)
                    continue
                files, image_nodes = self._material_files(mat, sent)
                entry = self._material_entry(
                    mat, [obj.name], files, images=image_nodes, sent=sent
                )
                if image_nodes == 0 and not entry.get("props"):
                    # Nothing to state (no image, and no Principled BSDF to
                    # read a value from): the carrier's material stands. A
                    # material of values alone is an entry of them.
                    continue
                by_material[mat.name] = entry
                # File-less entries are written too: a textured material whose
                # image paths never resolved (a broken link, a generated image)
                # must surface as a NAMED warning Maya-side, never as gray
                # geometry.
                entries.append(entry)
        if not entries and not empties and not instances and not scene_data and not lights:
            return
        manifest_cls = ptk.HandoffManifest
        manifest_cls.build(
            **{
                manifest_cls.VERSION_KEY: manifest_cls.VERSION,
                manifest_cls.MATERIALS: entries,
                manifest_cls.SCENE_MATERIALS: scene_materials,
                manifest_cls.EMPTIES: empties,
                # Absent = no light sent.
                manifest_cls.LIGHTS: lights or None,
                # Absent = no linked duplicate in the set; the consumer gates
                # its replay, and the spelling check, on the section.
                **(
                    {
                        manifest_cls.INSTANCES: instances,
                        manifest_cls.FORMAT_KEY: manifest_cls.FORMAT_NAMES,
                    }
                    if instances
                    else {}
                ),
                **scene_data,
            }
        ).write(fbx_path)
        carried = [k for k in scene_data if k != manifest_cls.RECORDS] + sorted(
            scene_data.get(manifest_cls.RECORDS) or {}
        )
        self.logger.info(
            f"Manifest: {len(entries)} material(s), "
            f"{len(empties)} Empty(ies), "
            f"{len(lights)} light(s), "
            f"{len(instances)} linked-duplicate set(s)"
            + (f", scene data ({', '.join(carried)})" if carried else "")
            + " carried."
        )

    def _manifest_lights(self, objects, payload_path: str) -> List[Dict[str, Any]]:
        """The ``lights`` section for the lights among *objects*
        (``btk.LightStatements.entries``), each keyed to its node as the
        carrier's exporter spells it: on FBX the object names (Blender's FBX
        writer keeps a name as it is; Maya's importer escapes what Maya cannot
        hold, and the Maya side respells), with the light's aim, since the
        carrier reconciles a light's axis; on USD the light's prim as Blender's
        USD writer wrote it into the payload (``UsdUtils.light_prim_path``: an
        animated send writes it beneath its object's), else the object's
        (``UsdUtils.export_prim_path``, no root prim). What a light's read
        reported is logged by name."""
        import bpy

        from blendertk.env_utils.usd import UsdUtils
        from blendertk.light_utils.light_statements import LightStatements

        found = []
        for obj in objects:
            obj = bpy.data.objects.get(obj) if isinstance(obj, str) else obj
            if obj is not None and obj.type == "LIGHT":
                found.append(obj)
        if not found:
            return []
        if self.carrier_of(payload_path) == "usd":
            from pxr import Usd

            stage = Usd.Stage.Open(payload_path) if os.path.isfile(payload_path) else None

            def prim(o):  # the light's own prim where the payload holds one
                path = stage and UsdUtils.light_prim_path(o, stage)
                return (path or UsdUtils.export_prim_path(o)).strip("/").split("/")

            lights, notices = LightStatements.entries(found, path=prim)
        else:
            lights, notices = LightStatements.entries(found, aim=True)
        for notice in notices:
            self.logger.warning(notice)
        return lights

    @staticmethod
    def _manifest_empties(objects) -> List[Dict[str, str]]:
        """``[{name, display_type}, ...]`` for every EMPTY in the export set.

        FBX cannot say what an Empty *was*: every null becomes a Maya locator on
        import, and the old children-based repair then demoted EVERY parent to a
        plain group -- including locators that legitimately parent geometry
        (snap points, rig handles). The display type carries the author's
        intent: ``PLAIN_AXES`` (Blender's default) reads as "structure" -- a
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
            if obj is None or obj.type != "EMPTY":
                continue
            entry = {"name": obj.name, "display_type": obj.empty_display_type}
            node_type = obj.get(NodeUtils.MAYA_NODE_TYPE_PROP)
            if node_type:
                entry[ptk.HandoffManifest.NODE_TYPE_KEY] = str(node_type)
            empties.append(entry)
        return empties

    @staticmethod
    def _has_active_modifier(ob) -> bool:
        """Whether *ob* carries an active modifier, which leaves it out of its
        linked duplicates' instance set. One that reshapes it (an Array, a Mirror)
        makes the exporter write it a mesh of its own; an Armature deforms it per
        object, and one shared Maya shape carries one deformation under every
        instance. mayatk's pull templates carry a copy, held to this by a test."""
        return any(mod.show_viewport or mod.show_render for mod in ob.modifiers)

    @staticmethod
    def _manifest_instances(objects) -> List[List[str]]:
        """``[[names sharing one mesh], ...]``: the export set's linked duplicates.

        Maya's FBX importer honors most of the sharing a payload carries and
        breaks the rest, and duplicates whose material slots are linked to the
        object land as separate shapes (measured): mayatk's
        ``BlenderSceneImport`` rebuilds the instances from this section, as it
        does from the pull's. An object with an active modifier is left out
        (:meth:`_has_active_modifier`). Names as Blender spells them, as in every
        other section; each group sorted, and the groups, so one scene sent
        twice writes one manifest.
        """
        import bpy

        by_mesh: Dict[int, List[str]] = {}
        for obj in objects:
            obj = bpy.data.objects.get(obj) if isinstance(obj, str) else obj
            if obj is None or obj.type != "MESH" or obj.data is None:
                continue
            if MayaBridge._has_active_modifier(obj):
                continue
            names = by_mesh.setdefault(obj.data.as_pointer(), [])
            if obj.name not in names:
                names.append(obj.name)
        return sorted(sorted(names) for names in by_mesh.values() if len(names) > 1)

    @staticmethod
    def _node_tree(mat):
        """The tree *mat* renders through (``MatUtils.get_node_tree``).

        A seam: mayatk's pull templates carry a dependency-free copy of
        :meth:`_material_files` with this gate inlined, and their drift guard
        runs that method lifted from this source against a stub that supplies
        it -- so the method itself imports nothing.
        """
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
    def _sent_image(cls, image, payload_path: str) -> str:
        """*image*'s file as the send of *payload_path* names it: its own, or,
        for one stored in the .blend with none on disk, a copy written under
        ``<payload>.media`` (one Maya cannot open as a PNG). The Maya side
        copies those into its project and removes them with the payload
        (``BlenderSceneImport.import_payload``'s ``media_home``)."""
        from blendertk.mat_utils._mat_utils import _MatUtilsInternal

        return _MatUtilsInternal._stored_image_file(
            image,
            store=os.path.splitext(payload_path)[0] + ".media",
            refuse=cls.MAYA_UNREADABLE_FORMATS,
        )

    @staticmethod
    def _file_on_disk(path: Optional[str]) -> Optional[str]:
        """*path* as a file that is on disk, or None.

        UDIM/UVTILE sets flatten to their lowest existing tile -- neither FBX nor
        the manifest's per-file classification has a tiling concept, and one real
        tile beats an unresolvable token (mirror of the pull collector's rule).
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

    @staticmethod
    def list_templates() -> List[Path]:
        """User-visible templates in ``templates/`` (skips underscore-prefixed)."""
        return ptk.ScriptTemplate.list_templates(_TEMPLATE_DIR, ".py")

    #: Modes a user-visible template may declare — DERIVED from the specs that serve
    #: them, never restated. The helpers filter declarations against this and silently
    #: fall back to the first entry for anything outside it, so a mode a spec delivers
    #: but this list forgot mislabels that template as an interactive send, which then
    #: routes through ``send()`` and launches a GUI Maya on a script that never populates
    #: ``__OUT_FILE__``. ``_SPEC`` stays first so the fallback is still ``send_to``.
    #: (The staticmethods below need this without an instance, hence not
    #: ``HandoffBridge.modes``.)
    template_modes_allowed: Tuple[str, ...] = tuple(_SPEC.modes) + tuple(
        _RUN_SPEC.modes
    )

    @classmethod
    def template_modes(cls, template_path: Path) -> Tuple[str, ...]:
        """Modes a template declares via ``BRIDGE_MODES``; ``("send_to",)`` fallback."""
        return ptk.ScriptTemplate.template_modes(
            template_path, cls.template_modes_allowed
        )

    @classmethod
    def list_template_modes(cls) -> List[Tuple[str, str]]:
        """``[(stem, mode), ...]`` for every (template, mode) pairing."""
        return ptk.ScriptTemplate.list_template_modes(
            _TEMPLATE_DIR, ".py", cls.template_modes_allowed
        )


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
