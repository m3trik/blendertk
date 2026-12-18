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
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple, Union

import pythontk as ptk

from blendertk.env_utils.maya_bridge._landed_names import _LandedNames
from blendertk.env_utils.maya_bridge._light_landing import _LightLanding
from blendertk.env_utils.maya_bridge._look_landing import _LookLanding
from blendertk.env_utils.maya_bridge._material_landing import _MaterialLanding
from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
from blendertk.env_utils.maya_bridge._apparatus_landing import _ApparatusLanding
from blendertk.env_utils.blender_connection import BlenderConnection
from blendertk.env_utils.scene_import import SceneImport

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

# Sources bake_scene turns into a linkable .blend. A .mb is converted first; the
# rest are baked as they are (_DIRECT_BAKE_EXTENSIONS).
BAKE_SOURCE_EXTENSIONS = tuple(dict.fromkeys(SUPPORTED_EXTENSIONS + _DIRECT_BAKE_EXTENSIONS))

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
    def land_channels(section: Mapping[str, Any], resolve: Callable[[str], Optional[str]]) -> int:
        from blendertk.anim_utils.shots._shots import ShotStore

        return ShotStore.land_channels(section, resolve=resolve)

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
        rig_mode: str = "auto",
        scene_settings: Union[bool, str] = "auto",
        reduce_keys: Union[bool, str, None] = REDUCE_KEYS_DEFAULT,
        scene_data: bool = True,
        progress: Optional[Callable[..., Optional[bool]]] = None,
        **script_opts: Any,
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
                (:data:`pythontk.RIG_MODES`). ``"auto"`` (default) and ``"bake"``
                bring the motion it makes, as keys, and drop its apparatus;
                ``"raw"`` keeps the apparatus, as objects; ``"rig"`` also brings the
                rig (the manifest's ``rig`` section), which :meth:`import_payload`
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
                -- see :meth:`import_payload`. ``"extremes"`` by default; a falsy
                value keeps every key.
            progress: ``progress(current, total, message) -> bool`` -- the shape
                uitk's ``progress_adapter`` gives a footer bar. Fed by
                :class:`pythontk.ProgressRelay` over every stage; returning
                ``False`` stops a conversion (the child is killed) or the import
                before its payload lands, with :class:`pythontk.OperationCancelled`;
                once it has landed, the import finishes and the request is logged
                (:meth:`import_payload`).
            **script_opts: ``include_animation`` (its motion, on by default).
        """
        self._rig_mode_opts(script_opts, rig_mode)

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
                reduce_keys=reduce_keys,
                scene_data=scene_data,
                progress=self._stage_progress(relay, 0, "Blender"),
                **{name: script_opts[name] for name in ("rig_mode", "include_animation") if ext == ".ma" and name in script_opts},
            )
            if ext == ".ma":  # the neutral importer says its own
                self.logger.info(f"Imported {len(imported)} object(s) from {src_path}.")
            return imported

        relay, by = ptk.ProgressRelay(progress, stages=2), self._by()
        got = self._cached_conversion(
            src,
            use_cache=use_cache,
            timeout=timeout,
            script_opts=script_opts,
            on_output=relay.reader(0, by),
        )
        imported = self._import_converted(
            got,
            relay,
            by=by,
            cleanup=cleanup,
            fbx_options=fbx_options,
            scene_settings=scene_settings,
            reduce_keys=reduce_keys,
            scene_data=scene_data,
            **script_opts,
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
        rig_mode: str = "auto",
        include_animation: bool = True,
        lights: bool = True,
        materials: bool = True,
        triangulate: bool = False,
        scale: float = 1.0,
    ) -> List[Any]:
        """Bring a Maya scene, or a file Blender reads itself, into the open scene.

        The ONE Blender-side consumer of a Maya scene: a ``.ma`` is read here
        (``ptk.MaReading``) and made here (:class:`MaMaking`), and what it says beside
        its nodes (``MaReading.manifest``, the sections of ``ptk.HandoffManifest``) is
        landed on them. An ``.fbx``, a USD or a glTF file is the neutral importer's
        whole (:class:`blendertk.SceneImport`): no document, no step of the transfer.
        :meth:`import_scene` runs it in this scene, the ``.blend`` bake template in a
        child Blender, and mayatk's receiving templates in the Blender they launch, so a
        scene lands the same way through every door. Of a ``.ma``:

        * ``transforms`` -- Maya group / locator identity on the Empties
          (``_LookLanding.tag``).
        * ``materials`` -- textures rebuilt natively (``_MaterialLanding.rebuild``).
        * ``visibility`` -- hides what Maya's screen does not show for another reason
          than its own switch, a display layer's say
          (``_LookLanding.hide``). A node's switch and its curves land
          with it.
        * ``lights`` -- each light's statement built on the node made of it
          (:meth:`build_lights`).
        * ``scene`` -- the source's clock, when *scene_settings* asks
          (:meth:`_apply_scene_manifest`), before the rig, which is built and
          checked on it. A scene that keeps its own has the whole file told at its
          rate.
        * ``shots`` -- its custom attributes' keys first, before the rig, which
          may read them (:meth:`_key_custom_attributes`).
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
            scale: The import's own scale, of a ``.ma``'s nodes.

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
        # "No content" is the scene the person had, not the one the import fills.
        adopt_scene = self._adopts(scene_settings)
        # A scene that keeps its clock has the file told in it: each time the same second.
        own_fps = None if adopt_scene else EnvUtils.scene_settings()["fps"]
        # Resolved first: an unknown level is a configuration error, and it must fail
        # before the import rather than after it.
        reduction = AnimUtils.resolve_optimize_level(reduce_keys)

        def told(text: str) -> None:
            if progress is not None and progress(0, 1, text) is False:
                raise ptk.OperationCancelled("Import stopped while reading the Maya scene.")

        told("Reading the Maya scene")
        reading = ptk.MaReading(src, animation=include_animation, fps=own_fps)
        reading.nodes.tick = lambda done, of: done % 10 or told(f"Working out its motion: {done} of {of} frames")
        reading.nodes.curves()
        told("Reading its rigs and materials")
        manifest = reading.manifest(rig_mode=rig_mode, lights=lights, materials=materials, records=scene_data)
        for said in reading.unread():
            self.logger.warning(said)
        fbx_opts = dict(FBX_IMPORT_OPTIONS, **(fbx_options or {}))
        # Which object each name of the document means: what the maker made of that node.
        names = _LandedNames(reading.spell)

        def scene(landing: Any) -> None:
            from blendertk.env_utils.ma_file.ma_making import MaMaking

            landing.objects = MaMaking.land(
                reading.nodes,
                # The shots' channels key the attributes themselves.
                noted=not (scene_data and manifest.carries(ptk.HandoffManifest.SHOTS)),
                align_bones=fbx_opts["automatic_bone_orientation"],
                scale=scale,
                triangulate=triangulate,
                made=names.made,
                logger=self.logger,
            )

        def lights(landing: Any) -> None:
            built, notices = self.build_lights(landing.manifest, landing.objects, names.paths())
            for notice in notices:
                self.logger.warning(notice)
            if built:
                self.logger.info(f"Built {len(built)} light(s) from their statements.")
            # An empty a light was built on is replaced by a light object, so the
            # list is re-read: dead references out, the new lights in.
            live = []
            for obj in landing.objects:
                try:
                    obj.name
                except ReferenceError:
                    continue
                live.append(obj)
            landing.objects = live + [obj for obj in built if obj not in live]

        def machinery(landing: Any) -> None:
            # Before the key reduction, which then has ~1100 fewer objects to walk.
            landing.objects = _ApparatusLanding(self.logger).strip(landing.manifest, landing.objects)

        # The landing: the steps, their order, their gates and what a failure costs are
        # ``ptk.SceneLanding.STEPS`` (mayatk's importer registers its parts on the same
        # rows); here is only what does each step in Blender.
        landing = ptk.SceneLanding(
            manifest,
            parts={
                "scene": scene,
                "types": lambda landing: _LookLanding(self.logger).tag(landing.manifest, landing.objects, names),
                "curves": lambda landing: _LookLanding(self.logger).draw(
                    landing.manifest, landing.objects, own_scene=adopt_scene, names=names
                ),
                "materials": lambda landing: _MaterialLanding(self.logger).rebuild(
                    landing.manifest, landing.objects, names=names
                ),
                "clock": lambda landing: self._apply_scene_manifest(landing.manifest),
                "visibility": lambda landing: _LookLanding(self.logger).hide(landing.manifest, landing.objects, names),
                "lights": lights,
                # In place of the file's own curves of them (``noted``, above).
                "channels": lambda landing: self._key_custom_attributes(
                    landing.manifest, landing.objects, names.resolve
                ),
                "rig": lambda landing: _ApparatusLanding(self.logger).build(
                    landing.manifest, landing.objects, names.made
                ),
                "machinery": machinery,
                "keys": lambda landing: SceneImport.thin_keys(landing.objects, reduce_keys, self.logger),
                # After the baked rig's controls went: a record names only what is left.
                "records": lambda landing: self._apply_scene_data(
                    landing.manifest, landing.objects, *names.standing(landing.objects)
                ),
            },
            options={
                "adopt_clock": adopt_scene,
                "scene_data": scene_data,
                "channels": scene_data
                and bool((manifest.get(ptk.HandoffManifest.SHOTS) or {}).get(ptk.ShotTransfer.CHANNELS_KEY)),
                "reduce_keys": reduction,
            },
            logger=self.logger,
        )
        SceneImport.land_as_one_step(landing, "Import Maya scene", progress)
        self.hide_relationship_lines()
        return landing.objects

    def land_still(self, payload_path: str, *, scale: float = 1.0, ambient_occlusion: bool = True) -> Dict[str, Any]:
        """Make the ``.ma`` at *payload_path* here as it stands, with no motion, and
        rebuild its materials: the scene a lightmap bake lights. The steps are
        :meth:`import_payload`'s own, and only the ones a still scene needs.

        Its lights and its world are the sender's word, read from the file's own
        document, and are left for the caller to build (:meth:`build_lights`,
        :meth:`apply_world`): a bake places them among its own.

        Parameters:
            payload_path: The Maya scene, a ``.ma``.
            scale: What each length is multiplied by as it lands.
            ambient_occlusion: Multiply a material's occlusion map into its color; a
                bake that traces occlusion passes False.

        Returns:
            ``{"objects", "manifest", "nodes"}``: what was made, what the file says of
            it (``ptk.HandoffManifest``, with the sender's ``lights``, ``world`` and
            ``lightmap`` sections), and ``{object name: the Maya node it was made
            of, by its long name there}``.
        """
        from blendertk.env_utils.ma_file.ma_making import MaMaking

        said = ptk.HandoffManifest
        reading = ptk.MaReading(payload_path, animation=False)
        for line in reading.unread():
            self.logger.warning(line)
        own = reading.manifest(rig_mode="raw", lights=False, records=False)
        sent = {name: reading.said[name] for name in (said.LIGHTS, said.WORLD, said.LIGHTMAP) if reading.said.carries(name)}
        manifest = said.build(**{**own, **sent})
        names = _LandedNames(reading.spell)

        def scene(landing: Any) -> None:
            landing.objects = MaMaking.land(reading.nodes, scale=scale, made=names.made, logger=self.logger)

        objects = ptk.SceneLanding(
            manifest,
            parts={
                "scene": scene,
                "types": lambda landing: _LookLanding(self.logger).tag(landing.manifest, landing.objects, names),
                "materials": lambda landing: _MaterialLanding(self.logger).rebuild(
                    landing.manifest, landing.objects, ambient_occlusion=ambient_occlusion, names=names
                ),
            },
            logger=self.logger,
        ).run(done_label=None)
        return {
            "objects": objects,
            "manifest": manifest,
            "nodes": names.paths(),
        }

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
        cls, manifest: Any, objects: Sequence[Any], nodes: Optional[Mapping[str, str]] = None
    ) -> Tuple[List[Any], List[str]]:
        """Build the manifest's ``lights`` on the nodes that arrived, each light once.

        Each statement (``ptk.LightTransfer``) meets the object made of the node on its
        path, and ``btk.LightStatements.build`` makes that object the light.

        The node is at unit scale then (``_LightLanding._unscale``). A ``hidden`` entry is built
        hidden in the viewport and the render: it contributes nothing, and a bake that
        skips it renders the same.

        Lives beside the other sections' appliers: both the bake round trip and the
        plain import need it, and the bake template calls it on what it imported.

        Parameters:
            manifest: A ``ptk.HandoffManifest``, its mapping, or the path of the
                payload that carries it.
            objects: The objects the import created.
            nodes: ``{an object's name: the path of the node it was made of}``, as
                :meth:`land_still` returns it; without it each object is the node of
                its own name, under its parents.

        Returns:
            tuple: ``(lights, notices)``: the light objects built, and a notice
            naming each statement not built (its node did not arrive, or the build
            refused it), each light that arrived with no statement, and what each
            build reported.
        """
        return _LightLanding.build(manifest, objects, nodes)

    @staticmethod
    def apply_world(
        manifest: Any, hdri: str = "", strength: float = 1.0
    ) -> Dict[str, str]:
        """Light the world: an explicit *hdri*, else the scene's sky dome, else ambient.

        The bake's world, beside :meth:`build_lights` for the same reason: the
        manifest's ``world`` record is this module's schema. The explicit HDRI wins
        because it is the artist's override of what the scene says -- the reverse
        would make it a control that silently does nothing whenever a dome is
        present. *strength* scales an explicit HDRI or the ambient; a dome brings
        its own, the level Arnold renders it at.

        The record states where the image's centre FACES (``center``, in the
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
        return _LightLanding.world(manifest, hdri=hdri, strength=strength)

    # ------------------------------------------------------------------ bake
    @property
    def blender_path(self) -> Optional[str]:
        """The Blender executable used for the bake — this host's own binary.

        Unlike :attr:`maya_path` (a foreign app, discovered through an ``AppSpec``), the
        bake runs the SAME Blender the panel runs in, so the binary is already known:
        ``bpy.app.binary_path``. With none around it (a command line), the one installed
        (``BlenderConnection.find_blender``).
        """
        if not self._blender_path:
            try:
                import bpy

                self._blender_path = bpy.app.binary_path or None
            except Exception:
                self._blender_path = None
            if not self._blender_path:
                self._blender_path = BlenderConnection.find_blender()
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
        reduce_keys: Union[bool, str, None] = None,
        info: Optional[Mapping[str, str]] = None,
        rig_mode: str = "auto",
        include_animation: bool = True,
    ) -> str:
        """Render the Blender-side script that bakes *src_path* to a .blend (exposed for
        tests/preview): a ``.ma``, read as *rig_mode* and *include_animation* say
        (:meth:`import_scene`), an FBX or a USD file. *reduce_keys* is resolved to its
        level's name here, so an unknown level fails in this process rather than minutes
        into the child.
        *info* is set on the bake's scene as custom properties
        (:data:`BAKE_INFO_SOURCE` / :data:`BAKE_INFO_KEY`) in its record
        (:data:`BAKE_INFO_TEXT`)."""
        from blendertk.anim_utils._anim_utils import AnimUtils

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
                "REDUCE_KEYS": repr(AnimUtils.normalize_optimize_level(reduce_keys)),
                "RIG_MODE": repr(rig_mode),
                "INCLUDE_ANIMATION": repr(bool(include_animation)),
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
