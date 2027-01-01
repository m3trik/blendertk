# !/usr/bin/python
# coding=utf-8
"""Import a Maya scene (.ma/.mb) into Blender, a ``.ma`` with no Maya installed.

A ``.ma`` is text: it is read here (``ptk.MaReading``) and its objects are made here
(:class:`~blendertk.env_utils.ma_file.ma_making.MaMaking`), with no other program and no
file between. Only Maya opens a ``.mb``, which it saves as a ``.ma``. An ``.fbx`` or a USD
file is a source like any other, imported as it is.

The pull-direction sibling of :class:`MayaBridge` (which pushes the Blender selection
to a fresh interactive Maya). A pull inverts the hand-off pipeline -- the input is a
*path*, the payload is produced *Maya-side*, and the caller needs the result -- so it
deliberately does NOT subclass :class:`pythontk.HandoffBridge`; the shared pieces are
the :class:`pythontk.AppSpec` discovery (borrowed from ``MayaBridge.spec``), the
``__KEY__`` template renderer, and pythontk's blocking
:func:`~pythontk.run_script_to_artifact` runner.

A ``.mb``'s conversion template (``_import_scene.py``) runs under ``mayapy`` (fresh
process every time -- the ecosystem session-safety rule); the ``.ma`` it saves is read as
any other, removed on success, kept + logged on failure (``TempArtifacts`` scoped policy).

``import bpy`` stays deferred (inside ``FbxUtils``) so this surface resolves under
headless ``blender --background`` and in plain-venv tests. Only a ``.mb`` requires a
local Maya install (its conversion checks out a Maya license for the run).
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from contextlib import contextmanager, nullcontext
from typing import Any, Callable, Dict, Iterable, Iterator, List, Optional, Sequence, Set, Tuple, Union

import pythontk as ptk

from blendertk.core_utils._core_utils import CoreUtils
from blendertk.core_utils.units import Units
from blendertk.env_utils.ma_file._markers import Markers
from blendertk.env_utils.ma_file._settings import Settings
from blendertk.env_utils.maya_bridge._landed_names import _LandedNames
from blendertk.env_utils.maya_bridge._light_landing import _LightLanding
from blendertk.env_utils.maya_bridge._material_landing import _MaterialLanding
from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
from blendertk.env_utils.maya_bridge._apparatus_landing import _ApparatusLanding
from blendertk.env_utils.blender_scene_files import BlenderSceneFiles
from blendertk.env_utils.scene_import import SceneImport
from blendertk.rig_utils._rig_root import RigRoot

_IMPORT_TEMPLATE = MayaBridge.TEMPLATE_DIR / "_import_scene.py"
_BAKE_TEMPLATE = MayaBridge.TEMPLATE_DIR / "_bake_scene.py"
#: The bake record's fields (:meth:`MayaSceneImport.bake_info`): the source it
#: was baked from (relative to the bake's folder when inside the project) and the
#: content key of the source version it holds.
BAKE_INFO_SOURCE = "btk_bake_source"
BAKE_INFO_KEY = "btk_bake_key"
#: The Text datablock every bake carries its record in (JSON of the fields above):
#: the one small ID a reader links -- a whole Scene was linked before -- and data
#: no exporter writes (glTF ``extras`` carry custom properties, never a Text). The
#: leading dot keeps it out of Blender's ID lists.
BAKE_INFO_TEXT = ".btk_bake_info"

# Maya scene formats cmds.file(open=...) accepts; FBX would be imported directly.
SUPPORTED_EXTENSIONS = (".ma", ".mb")

# What Blender reads itself is the neutral importer's (``SceneImport``): a USD and an FBX
# as they are, a glTF natively. No Maya, cache or document is involved.
USD_EXTENSIONS = SceneImport.USD_EXTENSIONS
GLTF_EXTENSIONS = SceneImport.GLTF_EXTENSIONS

# Sources that ARE the bake's own input: a .ma, an .fbx or a USD layer needs no conversion
# -- the bake reads it itself.
_DIRECT_BAKE_EXTENSIONS = (".ma", ".fbx", *USD_EXTENSIONS)

# The FBX importer options, the neutral importer's: a ``.ma``'s bones are oriented as an
# ``.fbx``'s are (``automatic_bone_orientation``).
FBX_IMPORT_OPTIONS = SceneImport.FBX_IMPORT_OPTIONS

# As a default argument below, which a class attribute cannot be in a subclass.
REDUCE_KEYS_DEFAULT = ptk.ForeignSceneImport.REDUCE_KEYS_DEFAULT


class _SceneHost(ptk.PureForeignSceneHost):
    """The open Blender scene, as ``ptk.ForeignSceneHost`` asks of it: the binding of
    ``MayaSceneImport.SCENE_HOST``."""

    @staticmethod
    def normalize_optimize_level(level: Any) -> Any:
        from blendertk.anim_utils._anim_utils import AnimUtils

        return AnimUtils.normalize_optimize_level(level)

    @staticmethod
    def scene_has_content() -> bool:
        from blendertk.env_utils._env_utils import EnvUtils

        return EnvUtils.scene_has_content()

    @staticmethod
    def apply_scene_settings(settings: Mapping[str, Any]) -> Iterable[str]:
        from blendertk.env_utils._env_utils import EnvUtils

        return EnvUtils.apply_scene_settings(settings)

    @staticmethod
    def scene_project_root() -> Optional[str]:
        from blendertk.node_utils.data_nodes import DataNodes

        return DataNodes.scene_project_root()

    @staticmethod
    def receive_sections(manifest: Any, **adapters: Any) -> Any:
        from blendertk.node_utils.data_nodes import DataNodes

        return DataNodes.receive_sections(manifest, **adapters)

    @staticmethod
    def _named(imported: List[Any]) -> Dict[str, Any]:
        """The imported objects by name. Which of them a name of the document means is
        the landing's to say (``_LandedNames``, from what the maker made of each node);
        asked of this alone, a name is the imported object that has it."""
        by_name: Dict[str, Any] = {}
        for obj in imported:
            try:
                by_name[obj.name] = obj
            except ReferenceError:
                continue  # replaced by a later step (a light's placeholder empty)
        return by_name

    @classmethod
    def resolver(cls, imported: List[Any]) -> Callable[[str], Optional[str]]:
        by_name = cls._named(imported)
        return lambda want: want if want in by_name else None

    @classmethod
    def is_root(cls, imported: List[Any]) -> Callable[[str], bool]:
        by_name = cls._named(imported)

        def root(name: str) -> bool:
            obj = by_name.get(name)
            return obj is not None and getattr(obj, "parent", None) is None

        return root

    @classmethod
    def stand_in(cls, imported: List[Any]) -> Optional[Callable[[str], Optional[str]]]:
        """The armature a joint is a bone of."""
        holds: Dict[str, Set[str]] = {}
        for obj in cls._named(imported).values():
            for bone in getattr(getattr(obj, "data", None), "bones", None) or ():
                holds.setdefault(bone.name, set()).add(obj.name)
        return lambda name: next(iter(holds[name])) if len(holds.get(name, ())) == 1 else None

    @staticmethod
    def open_files() -> List[str]:
        """The open file's libraries, and the point streams it reads: a bake or
        import made over USD (before 2026-12-15) keeps its own stream beside it."""
        try:
            import bpy
        except ImportError:  # headless .venv -- no open file
            return []
        blocks = (*bpy.data.libraries, *bpy.data.cache_files)
        return [bpy.path.abspath(block.filepath) for block in blocks if block.filepath]


class MayaSceneImport(ptk.ForeignSceneImport):
    """Engine: bring a Maya scene in from its own text: a ``.ma``, or the one Maya saves of
    a ``.mb``.

    The conversion, its cache, the bakes and the sections every host lands alike are
    ``ptk.ForeignSceneImport``'s; here is what Blender does its own way. Blender can
    only link a ``.blend``, so every foreign row's reference is a bake; a ``.ma``, an
    ``.fbx`` or a USD goes straight to it, with no Maya and no license.
    """

    HOST, APP = "Blender", "Maya"
    SCENE_HOST = _SceneHost()
    HOST_PACKAGE, APP_PACKAGE = "blendertk", "mayatk"
    # Headless, factory settings (deterministic, and no startup toolkit the user's
    # Blender autoloads).
    HOST_ARGS = ("--background", "--factory-startup", "--python")
    SCENE_EXTENSIONS = SUPPORTED_EXTENSIONS
    DIRECT_EXTENSIONS = _DIRECT_BAKE_EXTENSIONS
    IMPORT_TEMPLATE = _IMPORT_TEMPLATE
    BAKE_TEMPLATE = _BAKE_TEMPLATE
    READER_SHAPES = True
    #: Every choice but those of a scene this one writes.
    OPTIONS = tuple(name for name in ptk.TransferOptions.names() if name not in ("shader_type", "unit_scale"))
    CONVERSION_STORE = "maya_to_btk"
    BAKE_EXTENSION = ".blend"
    #: Its slots are ``<project>/cache/bridge/btk_bake_cache_<source stem>_<hash8>.blend``.
    BAKE_STORE = "btk_bake"
    BAKE_INFO_SOURCE, BAKE_INFO_KEY = BAKE_INFO_SOURCE, BAKE_INFO_KEY
    BAKE_USER_EXTENSIONS = (".blend",)

    def __init__(
        self,
        maya_path: Optional[str] = None,
        log_level: str = "INFO",
        blender_path: Optional[str] = None,
        mayatk_path: Optional[str] = None,
    ):
        super().__init__(log_level=log_level, toolkit_path=mayatk_path)
        self._maya_path = maya_path
        # Host binary for the .blend bake (see the blender_path property).
        self._blender_path = blender_path

    # ------------------------------------------------- what the shared half asks
    def _app_executable(self) -> str:
        return self.require_mayapy()

    def _host_executable(self) -> str:
        return self.require_blender()

    def _app_env(self) -> Dict[str, str]:
        """Blender's environment without its OCIO, a config Maya's cannot load
        (a studio config outside Blender's tree passes through), and without what a
        headless Maya's start can skip: the environment the bridge's own blocking runs
        declare (``MayaBridge.run_spec``)."""
        return MayaBridge.run_spec.launch_env()

    # ------------------------------------------------------------------ discovery
    @property
    def maya_path(self) -> Optional[str]:
        """The Maya GUI executable (explicit, or discovered via the bridge's AppSpec)."""
        if not self._maya_path:
            self._maya_path = MayaBridge.spec.app.resolve()
        return self._maya_path

    @maya_path.setter
    def maya_path(self, value: Optional[str]) -> None:
        self._maya_path = value

    @property
    def mayapy_path(self) -> Optional[str]:
        """The headless ``mayapy`` interpreter derived from :attr:`maya_path`."""
        maya_exe = self.maya_path
        return MayaSceneImport.mayapy_from_maya_exe(maya_exe) if maya_exe else None

    def require_mayapy(self) -> str:
        """Return :attr:`mayapy_path` or raise an error naming what's missing."""
        maya_exe = self.maya_path
        if not maya_exe:
            raise FileNotFoundError(f"{MayaBridge.spec.app.not_found_message} Only a .mb needs it: a .ma opens without.")
        mayapy = MayaSceneImport.mayapy_from_maya_exe(maya_exe)
        if not mayapy:
            raise FileNotFoundError(f"mayapy not found beside {maya_exe}.")
        return mayapy

    # ------------------------------------------------------------------ import
    def import_scene(
        self,
        src_path: str,
        *,
        cleanup: bool = True,
        use_cache: bool = True,
        timeout: Optional[float] = None,
        fbx_options: Optional[Dict[str, Any]] = None,
        rig_mode: str = "rig",
        scene_settings: Union[bool, str] = "auto",
        reduce_keys: Union[bool, str, None] = REDUCE_KEYS_DEFAULT,
        scene_data: bool = True,
        progress: Optional[Callable[..., Optional[bool]]] = None,
        **options: Any,
    ) -> List[Any]:
        """Import the Maya scene at *src_path*; return the objects created.

        :meth:`import_payload` brings it in, the same consumer the ``.blend`` bake and
        mayatk's send run: a ``.ma`` as it is, a ``.mb`` once a fresh ``mayapy`` has
        converted it (cached).

        Parameters:
            src_path: A ``.ma`` / ``.mb`` file, a glTF container
                (``.glb``/``.gltf``) -- imported natively with Blender's own
                importer (KTX2-decoded first when its textures require it; every
                option below is inert for it) -- or an ``.fbx`` or USD file
                (``.usd``/``.usda``/``.usdc``/``.usdz``), imported exactly as the
                ``.blend`` bake of the same file does (``rig_mode`` is inert for
                these two). ``cleanup``/``use_cache``/``timeout`` are a ``.mb``'s.
            cleanup: Remove the intermediate artifact on success (kept on
                failure either way, with its path logged, for debugging). Not
                applied to cached payloads -- persistence is the cache's point.
            use_cache: Reuse a prior conversion of the identical scene
                (path + mtime + size + options + the code that converts it) --
                a cache hit skips the conversion entirely. Cached payloads live in the temp dir under the
                detached-policy lifecycle (stale-swept after ``max_age_days``).
                Texture edits flow through even on a hit: the payload
                names the textures on disk, so Blender always loads the current files.
            timeout: Max seconds for the conversion; unset by default
                (see :meth:`convert`).
            fbx_options: :meth:`FbxUtils.import_fbx` options over
                :data:`FBX_IMPORT_OPTIONS`.
            rig_mode: How the rig logic driving the scene travels
                (:data:`pythontk.RIG_MODES`). ``"bake"`` brings the motion it makes,
                as keys, and drops its apparatus; ``"raw"`` keeps the apparatus, as
                objects; ``"rig"`` (default) also brings the rig (``ptk.MaReading.apparatus``), which :meth:`import_payload`
                builds as Blender's own constraints and drivers, each checked
                against the source's motion and left to its keys on a miss.
            scene_settings: Adopt the source scene's time setup — fps, playback
                + animation ranges, current frame (the manifest's ``scene``
                section, :meth:`_apply_scene_manifest`; a file Blender reads itself
                states its own, ``SceneImport.adopt_clock``). ``"auto"`` (default) adopts it
                only into a scene with no content of its own (a fresh file
                takes the source's clock; a populated scene keeps its own —
                retiming someone's existing animation is never implicit — and
                what comes in keeps its speed, each key at the second it had);
                ``True`` always, ``False`` never.
            reduce_keys: How the imported (baked, per-frame) animation is reduced
                -- see :meth:`import_payload`. A falsy value, the default, keeps
                every key.
            progress: ``progress(current, total, message) -> bool`` -- the shape
                uitk's ``progress_adapter`` gives a footer bar. Fed by
                :class:`pythontk.ProgressRelay` over every stage; returning
                ``False`` stops a conversion (the child is killed) or the import
                before its payload lands, with :class:`pythontk.OperationCancelled`;
                once it has landed, the import finishes and the request is logged
                (:meth:`import_payload`).
            **options: Any other of the transfer's (:attr:`OPTIONS`, ``ptk.TransferOptions``),
                of a ``.ma`` / ``.mb``: ``include_animation``, ``materials``, ``lights``,
                ``triangulate``. One there is not raises before anything runs.
        """
        options = self._options(rig_mode=rig_mode, reduce_keys=reduce_keys, scene_data=scene_data, **options)

        src = self._absolute(src_path)
        ext = os.path.splitext(src)[1].lower()
        if ext in GLTF_EXTENSIONS:
            relay = ptk.ProgressRelay(progress, stages=1)
            return SceneImport(log_level=self.logger.level).import_scene(
                src,
                scene_settings=scene_settings,
                reduce_keys=reduce_keys,
                progress=self._stage_progress(relay, 0, "Blender"),
            )
        if ext in _DIRECT_BAKE_EXTENSIONS:
            # What Blender's side reads itself, through the consumer the .blend bake
            # runs, so a row imported lands the scene the same row linked does.
            kind = {".ma": "Maya scene", ".fbx": "FBX file"}.get(ext, "USD file")
            if not os.path.isfile(src):
                raise FileNotFoundError(f"{kind} not found: {src}")
            self.logger.info(f"Reading the {kind} itself, no Maya run: {src}")
            relay = ptk.ProgressRelay(progress, stages=1)
            imported = self.import_payload(
                src,
                fbx_options=fbx_options,
                scene_settings=scene_settings,
                progress=self._stage_progress(relay, 0, "Blender"),
                **options,
            )
            if ext == ".ma":  # the neutral importer says its own
                self.logger.info(f"Imported {len(imported)} object(s) from {src_path}.")
            return imported

        relay, by = ptk.ProgressRelay(progress, stages=2), self._by()
        got = self._cached_conversion(
            src,
            use_cache=use_cache,
            timeout=timeout,
            options=options,
            on_output=relay.reader(0, by),
        )
        imported = self._import_converted(
            got,
            relay,
            by=by,
            cleanup=cleanup,
            fbx_options=fbx_options,
            scene_settings=scene_settings,
            **options,
        )
        self.logger.info(f"Imported {len(imported)} object(s) from {src_path}.")
        return imported

    def import_payload(
        self,
        payload_path: str,
        *,
        fbx_options: Optional[Dict[str, Any]] = None,
        usd_options: Optional[Dict[str, Any]] = None,
        scene_settings: Union[bool, str] = "auto",
        reduce_keys: Union[bool, str, None] = REDUCE_KEYS_DEFAULT,
        scene_data: bool = True,
        progress: Optional[Callable[[int, int, str], Optional[bool]]] = None,
        rig_mode: str = "rig",
        include_animation: bool = True,
        lights: bool = True,
        materials: bool = True,
        triangulate: bool = False,
        scale: float = 1.0,
        name: Optional[str] = None,
    ) -> List[Any]:
        """Bring a Maya scene, or a file Blender reads itself, into the open scene.

        The ONE Blender-side consumer of a Maya scene: a ``.ma`` is read here
        (``ptk.MaReading``) and each node made whole of it here (:class:`MaMaking`: what
        it is, how it is drawn, what the screen shows of it), its rig built or its baked
        apparatus removed as the file states it (``MaReading.apparatus``), and what the
        transfer's document says beside its nodes (``MaReading.manifest``) is landed on
        them. An ``.fbx``, a USD or a glTF file is the neutral importer's
        whole (:class:`blendertk.SceneImport`): no document, no step of the transfer.
        :meth:`import_scene` runs it in this scene, the ``.blend`` bake template in a
        child Blender, and mayatk's receiving templates in the Blender they launch, so a
        scene lands the same way through every door. Of a ``.ma``:

        * ``materials`` -- textures rebuilt natively (``_MaterialLanding.rebuild``).
        * ``lights`` -- each light's statement built on the node made of it
          (:meth:`build_lights`).
        * ``scene`` -- the source's clock, when *scene_settings* asks
          (:meth:`_apply_scene_manifest`), before the rig, which is built and
          checked on it. A scene that keeps its own has the whole file told at its
          rate.
        * ``shots`` / ``records`` -- the source's scene records (its shot store,
          its emissive groups), landed 1:1 in this scene's when *scene_data*
          allows (:meth:`_apply_scene_data`; after every other step, because
          memberships and ledger claims name what each may replace, reduce or
          re-key).

        Fidelity steps log and move on when they fail; the import itself raises.

        The import is one undo step (:meth:`CoreUtils.undo_chunk`), and never left
        half done: a stop is honored until the payload lands, and from then on the
        landing finishes, the request logged. Honored there, it left half an import
        that no single undo took out.

        Parameters:
            payload_path: A ``.ma``, or a file :class:`blendertk.SceneImport` reads.
            fbx_options: :meth:`FbxUtils.import_fbx` options over
                :data:`FBX_IMPORT_OPTIONS`.
            usd_options: ``UsdUtils.import_scene`` options.
            scene_settings: Adopt the source scene's clock, as :meth:`import_scene`.
            reduce_keys: Reduce the imported animation afterwards -- an
                ``AnimUtils.OPTIMIZE_LEVELS`` key (``True`` = the default level, falsy
                = keep every key); an author's keys stay as they were set. What is
                baked has a key per frame on every animated channel; ``"extremes"``
                keeps each smooth curve's shape within :attr:`KEY_REDUCTION_MAX_ERROR`
                and drops the rest.
                Scoped to the imported objects. An unknown level raises before
                anything is imported.
            scene_data: Land a ``.ma``'s records: its shots, its emissive groups (on by
                default). Was ``shots``.
            progress: ``progress(done, total, text) -> bool``, called before each step
                and once at the end; ``False`` asks to stop. Before the payload
                lands that raises :class:`pythontk.OperationCancelled` with nothing
                imported; once it has landed, the landing finishes and the request
                is logged.
            rig_mode, include_animation: How a ``.ma``'s rigs travel, and whether its
                motion does, as :meth:`import_scene`.
            lights: Build a ``.ma``'s lights; without, each node of one is an Empty.
            materials: Rebuild a ``.ma``'s materials with their maps; without, each is its
                plain colors.
            triangulate: Cut a ``.ma``'s faces into triangles.
            scale: What each length of a ``.ma`` is multiplied by as it lands: its nodes', its
                lights' and its rig's alike.
            name: What a ``.ma``'s landing is called, its collection and its root: the
                file's own name by default. A sender whose file is scratch gives its scene's.

        Returns:
            The objects the import created (a rebuilt light included).

        Raises:
            FileNotFoundError: *payload_path* does not exist.
            pythontk.OperationCancelled: *progress* returned ``False`` before the
                payload landed; nothing was imported.
        """
        from blendertk.anim_utils._anim_utils import AnimUtils
        from blendertk.env_utils._env_utils import EnvUtils

        src = os.path.abspath(os.path.expanduser(os.path.expandvars(str(payload_path))))
        if not os.path.isfile(src):
            raise FileNotFoundError(f"Payload not found: {src}")
        if os.path.splitext(src)[1].lower() != ".ma":
            # A file Blender reads itself is the neutral importer's, whole: no document and
            # no step of the transfer, so it lands as any other caller's import of it.
            return SceneImport(log_level=self.logger.level).import_scene(
                src,
                scene_settings=scene_settings,
                reduce_keys=reduce_keys,
                progress=progress,
                fbx_options=fbx_options,
                usd_options=usd_options,
            )
        from blendertk.env_utils.ma_file._clips import LandedClips
        from blendertk.env_utils.ma_file.ma_making import MaMaking

        # "No content" is the scene the person had, not the one the import fills.
        import bpy

        adopt_scene, its_place = self._adopts(scene_settings), self._takes_place(scene_settings)
        # A scene that keeps its clock has the file told in it: each time the same second.
        own_fps = None if adopt_scene else EnvUtils.scene_settings()["fps"]
        # Resolved first: an unknown level is a configuration error, and it must fail
        # before the import rather than after it.
        reduction = AnimUtils.resolve_optimize_level(reduce_keys)

        def told(text: str) -> None:
            if progress is not None and progress(0, 1, text) is False:
                raise ptk.OperationCancelled("Import stopped while reading the Maya scene.")

        def working(tell: Callable[[str], None]) -> Callable[[int, int], Any]:
            return lambda done, of: done % 10 or tell(f"Working out its motion: {done} of {of} frames")

        told("Reading the Maya scene")
        reading = ptk.MaReading(src, animation=include_animation, fps=own_fps)
        # The World is the scene's own, as its clock is: a scene that keeps one keeps both.
        own_world = None if adopt_scene else bpy.context.scene.world
        sky = reading.sky() if lights and own_world is None else None
        dome = reading.world() if lights and own_world is not None else {}
        if dome and not dome.get("hidden"):
            self.logger.warning(f"The sky dome {dome['name']} lights nothing here: the scene keeps its own World, {own_world.name}.")
        reading.nodes.tick = working(told)
        told("Reading its rigs and materials")
        manifest = reading.manifest(lights=lights, materials=materials, records=scene_data)
        if scene_data and include_animation:
            reading.nodes.parked = reading.parked()
        said_clips = reading.clips() if include_animation else {}  # what waits of them, as takes
        replays = reading.replays(lights=lights, materials=materials)
        rig, apparatus = reading.apparatus(rig_mode)
        for said in reading.unread():
            self.logger.warning(said)
        fbx_opts = dict(FBX_IMPORT_OPTIONS, **(fbx_options or {}))
        # Which object each name of the document means: what the maker made of that node.
        names = _LandedNames(reading.spell)

        rests: List[Any] = []  # each constrained node's own channels, given once its rig is built
        solves: List[Any] = []  # what keys the nodes a rig plays, where that is not built
        parked: Dict[str, Dict[str, Any]] = {}  # each clip's keys, by its take
        layers: List[Callable[[], Any]] = []  # tells what each animation layer gives a channel
        limits: List[Callable[[], Any]] = []  # holds each node within its limits, and the switches nothing plays, once nothing keys it anew
        resting: List[Any] = []  # the armatures the file leaves at rest, posed until all has landed
        turns: List[Any] = []  # what is keyed by no angles, turned so once its rig is built on them
        waiting: Dict[str, Dict[Any, Any]] = {}  # the keys of each clip that waits, by its take
        tops: List[str] = []  # what stands at the top of the file and holds its up axis and unit itself
        lamps: List[Callable[..., None]] = []  # gives each light, once it is built, what its shape holds
        landed_clips = LandedClips()

        def scene(landing: Any) -> None:
            owed: List[Any] = []
            # What a record took in stands as what the record is built as (15.32).
            taken = {
                node.id
                for record in _ApparatusLanding.records(rig)
                for name in ptk.MaReading.taken_in(record)
                for node in reading.text.find(name)
            }
            landing.objects = MaMaking.land(
                reading.nodes,
                align_bones=fbx_opts["automatic_bone_orientation"],
                triangulate=triangulate,
                made=names.made,
                logger=self.logger,
                # A node lands as the kind it is; only a rig built here that reads a node
                # while it moves what holds it is one armature's bones (RIG_GRAPH_SCHEMA 15.26).
                rigged=reading.rigs(carried=True) if rig else (),
                owed=owed,
                taken=taken,
                rests=rests,
                solves=solves,
                parked=parked,
                layers=layers,
                resting=resting,
                shaders=names.shaders,
                turns=turns,
                clips=waiting,
                tops=tops,
                lights=lamps,
                limits=limits,
            )
            # A link to a node that became no object waits for the step that makes
            # something of it (the materials, the rig), under the name the reading
            # tells that node by (RIG_GRAPH_SCHEMA 15.32).
            names.owed.extend((reading.name_of(node), point) for node, point in owed)

        def clock(landing: Any) -> None:
            import bpy

            self._apply_scene_manifest(landing.manifest)
            Markers.land(bpy.context.scene, reading.bookmarks(), lambda node: bpy.data.objects.get(names.landed(reading.name_of(node))[0]))
            # Maya renders every camera that is Renderable, Blender the scene's one.
            seen = [names.landed(reading.name_of(node))[0] for node in reading.cameras()]
            if len(seen) == 1:
                bpy.context.scene.camera = bpy.data.objects.get(seen[0])
            elif seen:
                self.logger.info(f"Maya renders {len(seen)} cameras ({', '.join(seen)}): the scene has none of them as its own yet.")

        def lights(landing: Any) -> None:
            built, notices = _LightLanding.build(
                landing.manifest, landing.objects, names.paths(), replays.get(ptk.HandoffManifest.LIGHTS), whole=True
            )
            if built:
                self.logger.info(f"Built {len(built)} light(s) from their statements.")
            # An empty a light was built on is replaced by a light object.
            landing.objects = self._living(landing.objects, built)
            found = {uid: bpy.data.objects.get(names.made[held.path][0]) for uid, held in reading.nodes.nodes.items() if held.light is not None and held.path in names.made}
            found = {uid: obj for uid, obj in found.items() if obj in built}
            alone = {obj for uid, obj in found.items() if reading.nodes.sizes_itself(uid)}
            for notice in (*notices, *_LightLanding.even(found.values(), alone.__contains__)):
                self.logger.warning(notice)
            for name, uids in reading.nodes.shared().items():  # first: what is one plays, and is driven, once
                Settings.share(name, [found[uid] for uid in uids if uid in found])
            areas: Dict[Any, List[int]] = {}
            for uid, obj in found.items():
                if obj.data.type == "AREA":
                    areas.setdefault(obj.data, []).append(uid)
            for uids in areas.values():
                if all(reading.nodes.sizes_alone(uid) for uid in uids):
                    _LightLanding.plate([found[uid] for uid in uids])
            for give in lamps:
                give(found)

        def lit(landing: Any) -> None:
            from blendertk.env_utils.ma_file._skies import Skies

            seat = names.landed(reading.name_of(sky.seat)) if sky.seat else ("", "")
            world = Skies.land(sky, reading.values.up, *seat)
            self.logger.info(f"The sky dome {sky.said['name']} lights the scene as its World {world.name}.")

        def records(landing: Any) -> None:
            resolve, stand_in = names.standing(landing.objects)
            ctx = self._apply_scene_data(landing.manifest, landing.objects, resolve, stand_in, place=its_place)
            landing.kept["shots"] = ctx.remaps.get("shot_id") or {}

        def park(landing: Any) -> None:
            # After the shots landed: a clip follows the one it was parked from.
            self._park(reading.nodes.parked, parked, landing.kept.get("shots") or {})

        def layer(landing: Any) -> None:
            landing.kept["layers"] = MaMaking.layer(reading.nodes, layers)

        def clips(landing: Any) -> None:
            for said in landed_clips.land(reading, lambda name: names.landed(name)[0], landing.objects, said_clips, waiting, landing.kept.get("layers") or {}):
                self.logger.warning(said)

        def rigged(landing: Any) -> None:
            import bpy

            # A curve the rig makes anew takes the place of the one that landed, and its name.
            was = [obj.name for obj in landing.objects]
            _ApparatusLanding(self.logger).build(rig, landing.objects, names.made, names=names, rests=rests, solves=solves)
            landing.objects = self._living(landing.objects, map(bpy.data.objects.get, was))

        def machinery(landing: Any) -> None:
            # Before the key reduction, which then has ~1100 fewer objects to walk.
            landing.objects = _ApparatusLanding(self.logger).strip(apparatus, landing.objects, names.made)

        # What stands for the file's world (``RigRoot``): a rig's, or a top's that counts from a frame of its own.
        rooted = bool(_ApparatusLanding.records(rig)) or any(held.within is not None and held.parent is None and not held.is_joint for held in reading.nodes.nodes.values())
        # The landing: the steps, their order, their gates and what a failure costs are
        # ``ptk.SceneLanding.STEPS`` (mayatk's importer registers its parts on the same
        # rows); here is only what does each step in Blender.
        landing = ptk.SceneLanding(
            manifest,
            parts={
                "scene": scene,
                "materials": lambda landing: _MaterialLanding(self.logger).rebuild(
                    landing.manifest, landing.objects, names=names, replays=replays.get(ptk.HandoffManifest.MATERIALS)
                ),
                "clock": clock,
                "lights": lights,
                "sky": lit,
                "rig": rigged,
                "machinery": machinery,
                **({"root": lambda landing: _ApparatusLanding.hang(home, landing.objects, tops, name)} if rooted else {}),
                "keys": lambda landing: SceneImport.thin_keys(landing.objects, reduce_keys, self.logger),
                "turns": lambda landing: MaMaking.turn([one for turned in turns for one in turned()]),
                # After the baked rig's controls went: a record names only what is left.
                "records": records,
                "parked": park,
                "layers": layer,
                "limits": lambda landing: [hold() for hold in limits],
                "clips": clips,
                **({"settle": lambda landing: MaMaking.rest(resting)} if MaMaking.rests(reading.nodes) else {}),
            },
            options={
                "adopt_clock": adopt_scene,
                "sky": sky is not None,
                "scene_data": scene_data,
                "parked": bool(reading.nodes.parked),
                "layers": include_animation and bool(reading.nodes.anim_layers.held),
                "turns": any(reading.nodes.turn_mode(uid) for uid in reading.nodes.nodes),
                "limits": any(reading.nodes.limits(uid) or reading.nodes.still(uid) != (None, None) for uid in reading.nodes.nodes),
                "clips": include_animation and bool(reading.nodes.span or reading.nodes.clips),
                "reduce_keys": reduction,
                "rig": bool(rig),
                "machinery": bool(apparatus),
            },
            labels={"settle": "Settling the rigs"},
            logger=self.logger,
        )
        reading.nodes.tick = working(landing.tell)  # a step asks for motion too: whether a stop is obeyed is the landing's to say
        name = name or os.path.splitext(os.path.basename(src))[0]
        home = None

        @contextmanager
        def housed() -> Iterator[None]:
            """What lands selects nothing, so a person who edits goes on in the mode they were in;
            what stands for the file's world gets a collection of its own. What landed hidden, which Blender
            works out only once it is shown, stands where the file has it."""
            nonlocal home
            with CoreUtils._in_object_mode(), RigRoot.home(name) if rooted else nullcontext() as home, CoreUtils.drivers_kept():
                yield
                hidden = [obj for obj in self._living(landing.objects, ()) if not obj.visible_get()]
                if hidden:
                    CoreUtils.evaluate(hidden)

        with Units.at_scale(scale):
            SceneImport.land_as_one_step(landing, "Import Maya scene", progress, within=housed())
        left = sorted({name for name, _point in names.owed})
        if left:  # a link to a node no step made anything of (a controller tag, Maya's own)
            self.logger.info(f"{len(names.owed)} link(s) left out, to what became nothing here: {', '.join(left[:8])}{' ...' if len(left) > 8 else ''}")
        self.hide_relationship_lines()
        return landing.objects

    def land_still(self, payload_path: str, *, scale: float = 1.0, ambient_occlusion: bool = True) -> Dict[str, Any]:
        """Make the ``.ma`` at *payload_path* here as it stands, with no motion, and
        rebuild its materials: the scene a lightmap bake lights. The steps are
        :meth:`import_payload`'s own, and only the ones a still scene needs.

        Its lights and its sky dome's world are read as every scene's are, and are left
        for the caller to build (:meth:`build_lights`, :meth:`apply_world`): a bake
        places them among its own.

        Parameters:
            payload_path: The Maya scene, a ``.ma``.
            scale: What each length is multiplied by as it lands: what :meth:`build_lights`
                is then given too.
            ambient_occlusion: Multiply a material's occlusion map into its color; a
                bake that traces occlusion passes False.

        Returns:
            ``{"objects", "manifest", "world", "nodes", "notices"}``: what was made,
            what the file says of it (``ptk.HandoffManifest``, its ``lights``
            included), its sky dome as the world it lights (``ptk.MaReading.world``),
            ``{object name: the Maya node it was made of, by its long name there}``,
            and what of its lights and its world could not be read, a sentence each
            (``ptk.MaReading.notices``), for a caller that says them again.
        """
        from blendertk.env_utils.ma_file.ma_making import MaMaking

        reading = ptk.MaReading(payload_path, animation=False)
        for line in reading.unread():
            self.logger.warning(line)
        manifest = reading.manifest(records=False)
        names = _LandedNames(reading.spell)

        def scene(landing: Any) -> None:
            landing.objects = MaMaking.land(reading.nodes, made=names.made, shaders=names.shaders, logger=self.logger)

        landing = ptk.SceneLanding(
            manifest,
            parts={
                "scene": scene,
                "materials": lambda landing: _MaterialLanding(self.logger).rebuild(
                    landing.manifest, landing.objects, ambient_occlusion=ambient_occlusion, names=names
                ),
            },
            logger=self.logger,
        )
        with Units.at_scale(scale):
            objects = landing.run(done_label=None)
        return {
            "objects": objects,
            "manifest": manifest,
            "world": reading.world(),
            "nodes": names.paths(),
            "notices": list(reading.notices),
        }

    @staticmethod
    def _living(objects: Iterable[Any], made: Iterable[Any]) -> List[Any]:
        """*objects* without those a step removed, and with what it *made* in their place."""
        live = []
        for obj in objects:
            try:
                obj.name
            except ReferenceError:
                continue
            live.append(obj)
        held = set(live)
        return live + [obj for obj in made if obj is not None and obj not in held]

    def _park(self, clips: Mapping[str, Any], keyed: Mapping[str, Mapping[str, Any]], shots: Mapping[int, int]) -> None:
        """Keep each of *clips*, by its take, in this scene's Key Stash, as the file's keeps
        it: *keyed*, the actions that hold its keys by the name of what they move; *shots*,
        what each of the file's shots is numbered here."""
        import bpy

        from blendertk.anim_utils.key_stash._key_stash import KeyStash

        store = KeyStash.active()
        for take, clip in clips.items():
            actions = keyed.get(take) or {}
            here = {bpy.data.objects[name]: action for name, action in actions.items() if name in bpy.data.objects}
            for name in actions.keys() - {obj.name for obj in here}:  # removed since (a baked rig's control)
                bpy.data.actions.remove(actions[name])
            shot = shots.get(clip.source_shot_id)
            if here and store.park(here, clip.label, dict(clip.metadata), clip.created, shot) is not None:
                self.logger.info(f"Parked the keys of {clip.label!r} in this scene's Key Stash.")

    @classmethod
    def hide_relationship_lines(cls) -> bool:
        """Turn off the viewports' Relationship Lines overlay for the loaded file; True when
        it is off now, False when it waits for ``UiState``'s pending re-apply.

        A Maya scene is a deep DAG -- the production module this was measured on
        parents ~1,600 of its 1,635 objects up to 8 levels deep -- and Blender draws a
        dashed line from every parented object's origin to its parent's: a screen of
        lines Maya never shows. The overlay has no per-object switch, so a converted
        scene turns it off wherever it lands (an import, the bake a link or an open
        reads, the scene opened); Overlays > Relationship Lines brings it back.

        Held through ``UiState.after_restore``: the user's saved overlays come back a
        tick after a load (the Open; a link that closed the open scene first) and in
        each other workspace on its first visit, and turned the lines back on.
        """
        from blendertk.ui_utils.ui_state import UiState

        return UiState.after_restore(cls._hide_relationship_lines_now)

    @staticmethod
    def _hide_relationship_lines_now() -> int:
        """:meth:`hide_relationship_lines`' overlay change (one callable, held once)."""
        from blendertk.display_utils._display_utils import DisplayUtils

        return DisplayUtils.set_viewport_overlay(show_relationship_lines=False)

    @staticmethod
    def release_payload(payload_path: str) -> bool:
        """Remove the hand-off at *payload_path* (its file and everything written
        beside it under its name) now that the open scene has it; did it go?

        Called by the script the sending app launched, the one reader that knows
        when it is done (``ptk.TempArtifacts.reclaim``). Kept whole where the
        scene still opens a file of it: an image written out beside it. Mirror of
        mayatk's ``BlenderSceneImport.release_payload``."""
        import bpy

        read = [i.filepath for i in bpy.data.images if i.packed_file is None]
        return ptk.TempArtifacts.reclaim(
            payload_path, still_read=[bpy.path.abspath(path) for path in read if path]
        )

    @staticmethod
    def _write_bake_record(info: Mapping[str, str]):
        """Write *info* as the open file's bake record (:data:`BAKE_INFO_TEXT`,
        JSON) and return the Text -- what :meth:`bake_info` reads back."""
        import bpy

        text = bpy.data.texts.get(BAKE_INFO_TEXT) or bpy.data.texts.new(BAKE_INFO_TEXT)
        text.clear()
        text.write(json.dumps(dict(info), sort_keys=True))
        text.use_fake_user = True  # a Text no one uses must still be saved
        return text

    @staticmethod
    def _strip_bake_record() -> bool:
        """Remove the open file's bake record (:data:`BAKE_INFO_TEXT`): a copy
        of a bake opened as a document of its own is no bake. True when one
        was there."""
        import bpy

        text = bpy.data.texts.get(BAKE_INFO_TEXT)
        if text is None or text.library is not None:
            return False
        bpy.data.texts.remove(text)
        return True

    @classmethod
    def build_lights(
        cls, manifest: Any, objects: Sequence[Any], nodes: Optional[Mapping[str, str]] = None, scale: float = 1.0
    ) -> Tuple[List[Any], List[str]]:
        """Build the manifest's ``lights`` on the nodes that arrived, each light once.

        Each statement (``ptk.LightTransfer``) meets the object made of the node on its
        path, and ``btk.LightStatements.build`` makes that object the light.

        A ``hidden`` entry is built hidden in the viewport and the render: it contributes
        nothing, and a bake that skips it renders the same.

        Lives beside the other sections' appliers: both the bake round trip and the
        plain import need it, and the bake template calls it on what it imported.

        Parameters:
            manifest: A ``ptk.HandoffManifest``, its mapping, or the path of the
                payload that carries it.
            objects: The objects the import created.
            nodes: ``{an object's name: the path of the node it was made of}``, as
                :meth:`land_still` returns it; without it each object is the node of
                its own name, under its parents.
            scale: The scale the objects were landed at (:meth:`land_still`'s).

        Returns:
            tuple: ``(lights, notices)``: the light objects built, and a notice
            naming each statement not built (its node did not arrive, or the build
            refused it), each light that arrived with no statement, and what each
            build reported.
        """
        with Units.at_scale(scale):
            return _LightLanding.build(manifest, objects, nodes)

    @staticmethod
    def apply_world(
        world: Optional[Mapping[str, Any]], hdri: str = "", strength: float = 1.0, include_hidden: bool = False
    ) -> Dict[str, str]:
        """Light the world: an explicit *hdri*, else the scene's sky dome, else ambient.

        The bake's world, beside :meth:`build_lights`: *world* is the scene's sky dome as
        its file states it (``ptk.MaReading.world``, :meth:`land_still`'s ``world``). The explicit HDRI wins
        because it is the artist's override of what the scene says -- the reverse
        would make it a control that silently does nothing whenever a dome is
        present. *strength* scales an explicit HDRI or the ambient; a dome brings
        its own, the level Arnold renders it at. A dome hidden in the scene lights
        nothing there, and here only with *include_hidden* (a bake's Include
        Hidden Lights).

        *world* states where the image's center FACES (``center``, in the
        sender's axes per ``axis_up``) rather than a renderer's rotation, so each
        side converts with the convention it owns. Blender's equirect centre faces
        +X and a positive world Z rotation turns it clockwise seen from above
        (measured in Cycles against a u-ramp), so the rotation is the negated
        azimuth of that direction.

        Returns:
            ``{"description", "hdri", "sky_dome"}`` -- what
            :meth:`blendertk.LightUtils.set_world_environment` applied, the explicit
            HDRI's file name, and the dome that lit the world (with its image when
            it had one); ``""`` for a source that did not apply.
        """
        return _LightLanding.world(world, hdri=hdri, strength=strength, include_hidden=include_hidden)

    # ------------------------------------------------------------------ bake
    @property
    def blender_path(self) -> Optional[str]:
        """The Blender executable used for the bake — this host's own binary.

        Unlike :attr:`maya_path` (a foreign app, discovered through an ``AppSpec``), the
        bake runs the SAME Blender the panel runs in, so the binary is already known:
        ``bpy.app.binary_path``. With none around it (a command line), the one installed
        (``BlenderSceneFiles.find_blender``).
        """
        if not self._blender_path:
            try:
                import bpy

                self._blender_path = bpy.app.binary_path or None
            except Exception:
                self._blender_path = None
            if not self._blender_path:
                self._blender_path = BlenderSceneFiles.find_blender()
        return self._blender_path

    @blender_path.setter
    def blender_path(self, value: Optional[str]) -> None:
        self._blender_path = value

    def require_blender(self) -> str:
        """Return :attr:`blender_path` or raise an error naming what's missing."""
        blender_exe = self.blender_path
        if not blender_exe:
            raise FileNotFoundError(
                "Blender executable not found, and a .blend is written by Blender. Install "
                "it, set $BLENDER_EXE or MayaSceneImport.blender_path."
            )
        return blender_exe

    def render_bake_script(
        self,
        src_path: str,
        out_path: str,
        info: Optional[Mapping[str, str]] = None,
        **options: Any,
    ) -> str:
        """Render the Blender-side script that bakes *src_path* to a .blend (exposed for
        tests/preview): a ``.ma``, read as *options* say (:attr:`OPTIONS`), an FBX or a USD
        file. A key reduction is resolved to its level's name here, so an unknown level fails
        in this process rather than minutes into the child.
        *info* is set on the bake's scene as custom properties
        (:data:`BAKE_INFO_SOURCE` / :data:`BAKE_INFO_KEY`) in its record
        (:data:`BAKE_INFO_TEXT`)."""
        return ptk.ScriptTemplate.render_template(
            _BAKE_TEMPLATE,
            {
                "SRC_FILE": str(src_path).replace("\\", "/"),
                "OUT_BLEND": str(out_path).replace("\\", "/"),
                # The save's part, renamed to OUT_BLEND last (ScriptRunner.part_path).
                "OUT_PART": ptk.ScriptRunner.part_path(str(out_path)).replace("\\", "/"),
                "BAKE_INFO": repr(dict(info or {})),
                # The child is the same Blender build, so the parent's importable set
                # is valid there -- this is what makes the shared manifest replay
                # (blendertk in the child) reliable rather than best-effort.
                #
                # Minus the parent's OWN interpreter directories: that assumption
                # holds only while the parent IS this app, and driven from a
                # workspace venv the parent's stdlib would land AHEAD of the
                # child's (measured: a bake dying on `ModuleNotFoundError:
                # _sha512`). Dropping them is inert in production -- the child has
                # its own copies -- so one call serves both cases.
                # Roots FIRST, then the rest of the parent's set: the parent may
                # only be able to import blendertk through its own site-packages
                # (an editable install contributing to a namespace package), which
                # the filter below drops -- so the roots are named explicitly.
                "EXTRA_SYS_PATH": repr(
                    ptk.HandoffBridge.import_roots("blendertk", "pythontk")
                    + ptk.HandoffBridge.child_sys_path()
                ),
                "OPTIONS": repr(self._options(**options)),
            },
        )

    #: ``(path key) -> ((size, mtime_ns), info)``: a bake's record is read by
    #: linking its record Text into a throwaway main, once per version of the file.
    _bake_infos: Dict[str, Any] = {}

    @classmethod
    def bake_info(cls, baked_path: str) -> Dict[str, str]:
        """The bake record of the ``.blend`` at *baked_path* --
        :data:`BAKE_INFO_SOURCE` / :data:`BAKE_INFO_KEY` -- or ``{}`` (no bpy,
        unreadable, not a bake).

        Read without opening the file: its record Text (:data:`BAKE_INFO_TEXT`)
        alone is linked into a throwaway main (``bpy.data.temp_data``), never
        into the open one; remembered per version of the file.
        """
        if os.path.splitext(str(baked_path))[1].lower() != ".blend":
            return {}
        try:
            stat = os.stat(baked_path)
        except OSError:
            return {}
        stamp = (stat.st_size, stat.st_mtime_ns)
        cache_key = os.path.normcase(os.path.abspath(baked_path))
        cached = cls._bake_infos.get(cache_key)
        if cached and cached[0] == stamp:
            return dict(cached[1])
        try:
            import bpy
        except ImportError:  # headless .venv -- no bpy, nothing to read with
            return {}
        info: Dict[str, str] = {}
        try:
            with bpy.data.temp_data() as main:
                with main.libraries.load(baked_path, link=True) as (src, dst):
                    dst.texts = [n for n in src.texts if n == BAKE_INFO_TEXT]
                text = dst.texts[0] if dst.texts else None
                record = json.loads(text.as_string() or "{}") if text else {}
            if isinstance(record, dict):
                for name in (BAKE_INFO_SOURCE, BAKE_INFO_KEY):
                    value = record.get(name)
                    if isinstance(value, str) and value:
                        info[name] = value
        except Exception:  # noqa: BLE001 - an unreadable file is not a bake
            return {}
        cls._bake_infos[cache_key] = (stamp, dict(info))
        return info

    def rehome_bake(
        self, baked_path: str, project: Optional[str] = None
    ) -> Optional[str]:
        """The project bake standing in for the bake *baked_path* that lives in
        temp (a bake made before 2026-10-13), or None when it has no source.

        The project's slot for its source when that already holds a bake, else
        *baked_path* re-saved into the slot by a headless Blender with its
        source recorded in it (no key: the next bake of the source replaces
        it). The caller relinks its library there. Mirror of mayatk's.
        """
        # Absolute: the child runs in a scratch working directory (ScriptRunner).
        baked_path = os.path.abspath(baked_path)
        if not self.bake_source(baked_path) or not os.path.isfile(baked_path):
            return None
        # Self-contained (the child imports no blendertk): the record written
        # as _write_bake_record writes it. Saved to its part and renamed last
        # (ScriptRunner.part_path): a Blender that dies part way leaves no bake.
        script = (
            "import bpy, json, os\n"
            "t = bpy.data.texts.get({text!r}) or bpy.data.texts.new({text!r})\n"
            "t.clear()\n"
            "t.write(json.dumps({{info}}, sort_keys=True))\n"
            "t.use_fake_user = True\n"
            "bpy.ops.wm.save_as_mainfile(filepath=r'''{{part}}''', check_existing=False,"
            " relative_remap=False, compress=True)\n"
            "os.replace(r'''{{part}}''', r'''{{out}}''')\n"
        ).format(text=BAKE_INFO_TEXT)

        def _resave(baked: str, out: str, info: Dict[str, str]) -> None:
            ptk.ScriptRunner.run_script_to_artifact(
                self.require_blender(),
                script.format(
                    info=repr(dict(info)), out=out, part=ptk.ScriptRunner.part_path(out)
                ),
                artifact=out,
                launch_args=lambda path: [
                    "--background",
                    "--factory-startup",
                    baked,
                    "--python",
                    path,
                ],
                timeout=None,
            )

        return self._bakes().rehome(baked_path, self._bake_project(project), _resave)

    @staticmethod
    def mayapy_from_maya_exe(maya_exe: str) -> Optional[str]:
        """Return the ``mayapy`` interpreter beside *maya_exe*, or ``None`` if absent.

        Owned by :meth:`MayaBridge.mayapy_from_maya_exe` (with the rest of the Maya
        discovery config, which both directions share); kept here so the pull
        direction's callers have one obvious entry point.
        """
        return MayaBridge.mayapy_from_maya_exe(maya_exe)

    @staticmethod
    def scene_has_complex_animation(src_path: str) -> bool:
        """Cheap probe: does the scene declare rig logic (constraints, set-driven keys,
        expressions, IK, motion paths, a matrix network)? Lets a browser ask how it
        travels WITHOUT launching Maya.

        Read from the file itself (``ptk.MaFile.has_rig_logic``): a ``.ma`` by its
        ``createNode`` lines, a ``.mb`` by a byte scan for the same type names, whose
        rare false positive costs one needless question. Returns ``False`` for
        ``.fbx`` and USD (already baked — no Maya drivers)."""
        return ptk.MaFile.has_rig_logic(src_path)


__all__ = ["MayaSceneImport"]
