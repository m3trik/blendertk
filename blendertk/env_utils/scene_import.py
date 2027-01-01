# !/usr/bin/python
# coding=utf-8
"""A file Blender reads itself, brought into the open scene: an FBX, a USD, a glTF.

The neutral importer. Each format has ONE reader, which holds every correction of how
Blender reads it (``FbxUtils.import_fbx``, ``UsdUtils.import_scene``,
:meth:`SceneImport.import_gltf`); :class:`SceneImport` picks the reader by the file's
extension and adds what every import shares: the scene's clock, baked keys thinned when asked,
progress and one undo step. It names no other application and reads no hand-off document.
Another application's scene is the bridge's (``maya_bridge.MayaSceneImport``), which
stands on this for the files it does not convert.
"""
from __future__ import annotations

import os
from contextlib import ExitStack
from typing import Any, Callable, ContextManager, Dict, List, Optional, Tuple, Union

import pythontk as ptk

from blendertk.core_utils._core_utils import CoreUtils


class SceneImport(ptk.LoggingMixin):
    """Import a file this application reads itself. Mirror of mayatk's ``SceneImport``."""

    FBX_EXTENSIONS: Tuple[str, ...] = (".fbx",)
    USD_EXTENSIONS: Tuple[str, ...] = tuple(ptk.USD_EXTENSIONS)
    # Spelled out, not read off ``ptk.MeshConvert``: that loads the converter on import.
    GLTF_EXTENSIONS: Tuple[str, ...] = (".glb", ".gltf")
    #: Every file :meth:`import_scene` takes.
    EXTENSIONS: Tuple[str, ...] = FBX_EXTENSIONS + USD_EXTENSIONS + GLTF_EXTENSIONS

    #: The FBX importer options an ``.fbx`` imports with, here and in a ``.blend`` bake of
    #: it: custom properties carry the sender's extra attributes, and bone orientation is
    #: derived for Blender's bone model.
    #:
    #: ``ignore_leaf_bones`` is OFF deliberately. The option exists because many FBX
    #: writers append a synthetic ``<parent>_end`` bone per chain, which is noise -- but
    #: Maya's exporter appends none, so the leaf it would drop is a real tip joint, and a
    #: skin weighted to it would silently lose that influence.
    #:
    #: ``anim_offset`` is pinned to 0.0 deliberately. Blender's own default, 1.0, lands
    #: every imported key one frame LATE, and a scene that goes there and back drifts a
    #: frame each time. ``FbxUtils.import_fbx`` defaults it to 0.0 too; the pin keeps this
    #: contract off another module's default.
    FBX_IMPORT_OPTIONS: Dict[str, Any] = {
        "use_custom_props": True,
        "ignore_leaf_bones": False,
        "automatic_bone_orientation": True,
        "anim_offset": 0.0,
    }

    #: How imported, per-frame animation is thinned before it is a person's to edit, and
    #: how far a thinned curve may stand from the one it replaces.
    REDUCE_KEYS_DEFAULT: Optional[str] = ptk.ForeignSceneImport.REDUCE_KEYS_DEFAULT
    KEY_REDUCTION_MAX_ERROR: float = ptk.ForeignSceneImport.KEY_REDUCTION_MAX_ERROR

    def __init__(self, log_level: Union[str, int] = "INFO"):
        super().__init__()
        self.logger.setLevel(log_level)

    @classmethod
    def reads(cls, path: str) -> bool:
        """Whether the file at *path* is one this application reads itself."""
        return os.path.splitext(str(path))[1].lower() in cls.EXTENSIONS

    def import_scene(
        self,
        src_path: str,
        *,
        scene_settings: Union[bool, str] = "auto",
        reduce_keys: Union[bool, str, None] = REDUCE_KEYS_DEFAULT,
        progress: Optional[Callable[[int, int, str], Optional[bool]]] = None,
        fbx_options: Optional[Dict[str, Any]] = None,
        usd_options: Optional[Dict[str, Any]] = None,
    ) -> List[Any]:
        """Import the file at *src_path* into the open scene; return the objects created.

        Parameters:
            src_path: An ``.fbx``, a USD layer or package, or a glTF container.
            scene_settings: Adopt the file's time setup (frame rate, ranges, current
                frame). ``"auto"`` (default) only into a scene that holds nothing, which
                takes the file's clock; a scene that holds work keeps its own, and the
                motion that comes in keeps its speed. ``True`` always, ``False`` never.
            reduce_keys: How imported per-frame animation is thinned: an
                ``AnimUtils.OPTIMIZE_LEVELS`` key (``True`` the default level, falsy keeps
                every key). An unknown level raises before anything is imported. Keys a
                person set stay as they were set.
            progress: ``progress(current, total, message) -> bool``; False before the file
                lands stops the import (``ptk.OperationCancelled``).
            fbx_options: ``FbxUtils.import_fbx`` options over :attr:`FBX_IMPORT_OPTIONS`.
            usd_options: ``UsdUtils.import_scene`` options.

        Raises:
            ValueError: A file of a kind this does not read.
            FileNotFoundError: No file at *src_path*.
        """
        from blendertk.anim_utils._anim_utils import AnimUtils
        from blendertk.env_utils._env_utils import EnvUtils

        src = os.path.abspath(os.path.expanduser(os.path.expandvars(str(src_path))))
        ext = os.path.splitext(src)[1].lower()
        if ext not in self.EXTENSIONS:
            raise ValueError(f"Unsupported file: {src} (this reads {', '.join(self.EXTENSIONS)})")
        if not os.path.isfile(src):
            raise FileNotFoundError(f"File not found: {src}")
        # Resolved first: an unknown level is a setup to fix, before anything is imported.
        reduction = AnimUtils.resolve_optimize_level(reduce_keys)
        adopt = ptk.SceneLanding.adopts(scene_settings, EnvUtils.scene_has_content)
        fbx_opts = dict(self.FBX_IMPORT_OPTIONS, **(fbx_options or {}))
        kind = "FBX" if ext in self.FBX_EXTENSIONS else "USD" if ext in self.USD_EXTENSIONS else "glTF"
        timed = ext not in self.GLTF_EXTENSIONS  # a glTF's clock and keys are its reader's
        offset = float(fbx_opts["anim_offset"]) if ext in self.FBX_EXTENSIONS else 0.0

        def scene(landing: "ptk.SceneLanding") -> None:
            if ext in self.FBX_EXTENSIONS:
                from blendertk.env_utils.fbx_utils import FbxUtils

                landing.objects = FbxUtils.import_fbx(src, **{"adopt_rate": adopt, **fbx_opts})
            elif ext in self.USD_EXTENSIONS:
                from blendertk.env_utils.usd import UsdUtils

                # A caller that thins the keys leaves the bake's own cleanup to it.
                landing.objects = UsdUtils.import_scene(
                    src, **{"adopt_rate": adopt, "clean_keys": not reduction, **(usd_options or {})}
                )
            else:
                landing.objects = self.import_gltf(src, logger=self.logger)

        # The steps and their order are every importer's (``ptk.SceneLanding.STEPS``);
        # these are the parts a file Blender reads itself has.
        landing = ptk.SceneLanding(
            parts={
                "scene": scene,
                "clock": lambda landing: self.adopt_clock(src, frame_offset=offset),
                "keys": lambda landing: self.thin_keys(landing.objects, reduce_keys, self.logger),
            },
            options={"adopt_clock": adopt and timed, "reduce_keys": reduction and timed},
            logger=self.logger,
            labels={"scene": f"Importing the {kind}"},
        )
        imported = self.land_as_one_step(landing, "Import scene", progress)
        self.logger.info(f"Imported {len(imported)} object(s) from {src_path}.")
        return imported

    @staticmethod
    def land_as_one_step(
        landing: "ptk.SceneLanding",
        name: str,
        progress: Optional[Callable[[int, int, str], bool]] = None,
        within: Optional[ContextManager[Any]] = None,
    ) -> List[Any]:
        """Run *landing* as one undo step called *name*; return what it made. Every
        importer here lands through it.

        *within* is held from the first change to the last, inside that step: what it does
        of the scene as it is left (``RigRoot.home`` names a collection then) is undone and
        redone with what landed.

        A stop before the scene lands changed nothing, so it leaves no empty step in
        the history (Blender pushes one for a chunk whatever it held).

        Raises:
            pythontk.OperationCancelled: *progress* asked to stop before the scene landed.
        """
        lands = landing.parts[landing.SCENE]
        with ptk.CoreUtils.deep_calls(), CoreUtils.undo_chunk(name, may_cancel=True) as undo, ExitStack() as held:  # a hierarchy is as deep as it is

            def land(landing: "ptk.SceneLanding") -> Any:
                undo.begin()
                if within is not None:
                    held.enter_context(within)
                return lands(landing)

            landing.parts[landing.SCENE] = land
            try:
                return landing.run(progress)
            except ptk.OperationCancelled:
                if not landing.landed:
                    undo.cancel()
                raise

    @classmethod
    def stated_settings(cls, path: str) -> Dict[str, Any]:
        """The time setup the file at *path* states (``EnvUtils.scene_settings``' keys),
        ``{}`` for one that states none. A ``.ma``'s is read of the file with no Maya
        (``ptk.MaFile.clock``), as mayatk's twin reads it."""
        ext = os.path.splitext(str(path))[1].lower()
        if ext == ".ma":
            return dict(ptk.MaFile.clock(path))
        if ext in cls.FBX_EXTENSIONS:
            from blendertk.env_utils.fbx_utils import FbxUtils

            return FbxUtils.scene_settings(path)
        if ext in cls.USD_EXTENSIONS:
            from blendertk.env_utils.usd import UsdUtils

            return UsdUtils.scene_settings(path)
        return {}

    def adopt_clock(self, path: str, frame_offset: float = 0.0) -> Dict[str, Any]:
        """Give the scene the time setup the file at *path* states, each frame moved by
        *frame_offset*; return what was applied."""
        from blendertk.env_utils._env_utils import EnvUtils

        settings = dict(self.stated_settings(path) or {})
        if not settings:
            return {}
        if frame_offset:
            for key in ("frame_start", "frame_end", "anim_start", "anim_end", "frame_current"):
                if settings.get(key) is not None:
                    settings[key] = float(settings[key]) + frame_offset
        applied = EnvUtils.apply_scene_settings(settings)
        self.logger.info("Adopted scene settings: " + ", ".join(f"{k}={settings[k]}" for k in applied if k in settings))
        return settings

    @classmethod
    def thin_keys(cls, objects: List[Any], reduction: Union[bool, str, None], logger: Any = None) -> None:
        """Thin the baked keys of *objects* at the level *reduction*, an
        ``AnimUtils.OPTIMIZE_LEVELS`` key (``True`` the default level, falsy keeps
        every key); ``"extremes"`` within :attr:`KEY_REDUCTION_MAX_ERROR`. Only a curve
        keyed on every frame is a bake: an author's keys stay as set. Mirror of
        mayatk's ``SceneImport.thin_keys``."""
        from blendertk.anim_utils._anim_utils import AnimUtils

        options = AnimUtils.resolve_optimize_level(reduction)
        if not options:
            return
        stats: Dict[str, Any] = {}
        kwargs = dict(options)
        if kwargs.get("value_tolerance", 0.0) < 0:
            kwargs["max_error"] = cls.KEY_REDUCTION_MAX_ERROR
        AnimUtils.optimize_keys(objects, stats=stats, baked_only=True, **kwargs)
        if logger is not None:
            worst = stats.get("reduce_max_error")
            logger.info(
                f"Reduced baked keys: {stats.get('keys_before', 0)} -> "
                f"{stats.get('keys_after', 0)} on {stats.get('curves_after', 0)} curve(s)"
                + (f", largest deviation {worst:.2g}" if worst else "")
                + "."
            )

    @staticmethod
    def import_gltf(src: str, logger: Any = None) -> List[Any]:
        """Import the glTF container at *src* natively; return the objects created.

        A ``.glb`` whose textures need ``KHR_texture_basisu`` imports from a copy with
        them decoded to PNG (:meth:`pythontk.MeshConvert.decode_glb_textures`): Blender's
        importer refuses such a file whole (5.1.2). One that reads it (5.3.1) is given the
        copy too, so a scene's images are the same on every version.
        """
        import bpy

        from blendertk.node_utils.data_nodes import DataNodes

        if not os.path.isfile(src):
            raise FileNotFoundError(f"glTF file not found: {src}")
        tmp = ptk.TempArtifacts("btk_gltf_import", policy="scoped")
        try:
            path = src
            if src.lower().endswith(".glb"):
                try:
                    path = ptk.MeshConvert.decode_glb_textures(src, tmp.path(extension=".glb"), overwrite=True) or src
                except ValueError as error:
                    if logger is not None:
                        logger.warning(f"KTX2 textures not decoded: {error}")
                if path != src and logger is not None:
                    logger.info("KTX2 textures decoded to PNG for Blender's glTF importer.")
            before = set(bpy.data.objects)
            with CoreUtils.window_context_override():
                bpy.ops.import_scene.gltf(filepath=path)
            created = [o for o in bpy.data.objects if o not in before]
            DataNodes.note_nodes(brought=created)
            return created
        finally:
            tmp.cleanup()


__all__ = ["SceneImport"]
