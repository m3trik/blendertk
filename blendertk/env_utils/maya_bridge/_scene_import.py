# !/usr/bin/python
# coding=utf-8
"""Import a Maya scene (.ma/.mb) into Blender via a headless-Maya round-trip
(FBX intermediate by default; USD per call via ``via="usd"``).

FBX is the default because its instancing is carried by the format itself on both
sides -- no manifest replay stands between a Maya instance set and Blender linked
duplicates. The USD route reaches parity by replaying a recorded grouping from the
conversion's manifest (sanitized prim PATHS), and that replay is
GUARANTEED-OR-FAIL: a failed replay removes everything it imported and raises, so
a USD pull either preserves the sharing exactly or fails loudly -- never a
silently flattened scene. Pick USD per call/panel for look-heavy scenes.

The pull-direction sibling of :class:`MayaBridge` (which pushes the Blender selection
to a fresh interactive Maya). A pull inverts the hand-off pipeline -- the input is a
*path*, the payload is produced *Maya-side*, and the caller needs the result -- so it
deliberately does NOT subclass :class:`pythontk.HandoffBridge`; the shared pieces are
the :class:`pythontk.AppSpec` discovery (borrowed from ``_maya_bridge._SPEC``), the
``__KEY__`` template renderer, and pythontk's blocking
:func:`~pythontk.run_script_to_artifact` runner.

Flow: render the per-route conversion template (``_TEMPLATES``) -> run it under
``mayapy`` (fresh process every time -- the ecosystem session-safety rule) -> the
script opens the scene and exports the USD/FBX intermediate -> imported natively
(``UsdUtils.import_usd`` / :meth:`blendertk.FbxUtils.import_fbx`) -> temp payload
removed on success, kept + logged on failure (``TempArtifacts`` scoped policy).

``import bpy`` stays deferred (inside ``FbxUtils``) so this surface resolves under
headless ``blender --background`` and in plain-venv tests. Requires a local Maya
install (the conversion checks out a Maya license for the duration of the run).
"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from collections.abc import Mapping
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, Union

import pythontk as ptk

from blendertk.env_utils.maya_bridge._maya_bridge import (
    _FAST_MAYA_ENV,
    _SPEC,
    _TEMPLATE_DIR,
    MayaBridge,
)
from blendertk.core_utils._core_utils import CoreUtils
from blendertk.node_utils._node_utils import NodeUtils

_IMPORT_TEMPLATE = _TEMPLATE_DIR / "_import_scene.py"
_IMPORT_TEMPLATE_USD = _TEMPLATE_DIR / "_import_scene_usd.py"
#: The texts both conversion templates share, by the placeholder each is placed
#: at when a script is rendered (``MayaSceneImport.render_script``): one text
#: in place of a copy per template. Mirror of mayatk's.
_SHARED_TEXTS = {
    "MATERIAL_READERS": _TEMPLATE_DIR / "_material_readers.py",
    "SCENE_READERS": _TEMPLATE_DIR / "_scene_readers.py",
}
_BAKE_TEMPLATE = _TEMPLATE_DIR / "_bake_scene.py"
#: What a bake makes of one source: BUMP it whenever the bake changes for the same
#: input -- this engine's import_payload (the bake template calls back into it), the
#: bake template, the key reduction (``AnimUtils``) or the conversion templates. A
#: bake's key is otherwise its SOURCE's identity, so a package upgrade that changes
#: nothing about bakes keeps every file's bake (the engine files' own mtimes, the key
#: before, re-baked every linked library on upgrade). Mirror of mayatk's.
_BAKE_FORMAT = 3
#: The project bake store's name: its slots are ``<project>/cache/bridge/
#: btk_bake_cache_<source stem>_<hash8>.blend`` (``CachedArtifact`` prefixes
#: ``<name>_cache_``), scratch under the temp root. mayatk's is ``mtk_bake``.
_BAKE_STORE = "btk_bake"
#: The project cache kind bakes live in (``Workspace.cache_dir``: a
#: ``bridgeCache`` rule, else ``cache/bridge``), shared with mayatk.
BAKE_CACHE_KIND = "bridge"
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

# Conversion intermediates by route: "fbx" = classic material model + texture-
# manifest rebuilt via create_pbr_material; "usd" = native materials /
# animation / visibility through each DCC's USD runtime, with Maya's instance
# sets recorded in the manifest and rebuilt Blender-side as shared mesh data
# (USD's own instancing cannot express Blender linked duplicates — see the
# templates' docstrings).
_TEMPLATES = {"fbx": _IMPORT_TEMPLATE, "usd": _IMPORT_TEMPLATE_USD}

#: What the FBX template's whole-scene smart bake does per mode. ``rig`` bakes
#: ONLY what the plan says (a scoped pass inside ``_transfer_rig``), so the
#: whole-scene pass is off.
_RIG_MODE_TO_SMART_BAKE = {"auto": "auto", "bake": True, "raw": False, "rig": False}


# Maya scene formats cmds.file(open=...) accepts; FBX would be imported directly.
SUPPORTED_EXTENSIONS = (".ma", ".mb")

# USD sources short-circuit the whole pipeline: both DCCs speak USD natively,
# so there is no conversion (and no Maya install/license) involved at all.
USD_EXTENSIONS = ptk.USD_EXTENSIONS

# glTF containers Blender imports natively -- the mirror of mayatk's BlenderSceneImport,
# which has to convert them (Maya ships no glTF importer). No Maya, cache or manifest
# involved; a file whose textures REQUIRE KHR_texture_basisu imports from a KTX2-decoded
# copy, since Blender's importer refuses it whole.
# Spelled out, not read off ``ptk.MeshConvert``: that loads the converter on import.
GLTF_EXTENSIONS = (".glb", ".gltf")

# Sources that ARE the bake's own input: an .fbx or a USD layer skips the headless-Maya
# hop (and the Maya license checkout) entirely -- the bake imports it directly.
_DIRECT_BAKE_EXTENSIONS = (".fbx", *USD_EXTENSIONS)

# Sources bake_scene turns into a linkable .blend. A .ma/.mb needs the headless-Maya
# conversion first; the rest are baked as they are (_DIRECT_BAKE_EXTENSIONS).
BAKE_SOURCE_EXTENSIONS = SUPPORTED_EXTENSIONS + _DIRECT_BAKE_EXTENSIONS

# The sidecar a bake made before 2026-10-13 carried beside it, naming the scene it came
# from (its own record does now: BAKE_INFO_TEXT). Read until the notice in
# ptk.BakeCache.source_of ends it, so a file that links an old temp bake still maps it
# back to its row (and re-homes it).
BAKE_SOURCE_SUFFIX = ".source.json"

# Child-process argv for the bake Blender: headless, factory settings (deterministic,
# and skips any startup toolkit the user's Blender autoloads), then our rendered script.
_BAKE_LAUNCH_ARGS = ("--background", "--factory-startup", "--python")

# The FBX importer options every Maya payload imports with (see
# ``MayaSceneImport.import_payload``): custom properties carry Maya's extra attributes,
# every joint arrives as a bone INCLUDING a chain's tip, and bone orientation is derived
# for Blender's bone model. The .blend bake always imported with these; the in-process
# import now does too, so an imported scene and a linked or opened bake of the same
# source cannot disagree.
#
# ``ignore_leaf_bones`` is OFF deliberately (2026-09-17). The option exists because
# many FBX writers append a synthetic ``<parent>_end`` bone per chain, which is noise
# -- but MAYA'S EXPORTER APPENDS NONE, so the leaf it would drop is a real tip joint.
# Dropping it cost: 7 of 217 rig records on the production module failed to resolve
# (`LookupError` on each chain's last joint) and demoted to the bake, where the USD
# route resolved all 217, and any skin weighted to a tip silently lost that influence.
# The tip's bone LENGTH is not the importer's extrapolation either:
# `_apply_bone_lengths` re-derives every length from the recorded joint hierarchy,
# and a joint with no children of its own takes its parent's length.
#
# ``anim_offset`` is pinned to 0.0 deliberately (2026-09-20). Blender's importer
# defaults it to 1.0, landing every imported key one frame LATE; the appliers below
# compensate by reading this same value (``_apply_scene_manifest`` shifts the adopted
# ranges, ``_apply_visibility_manifest`` the replayed keys), so the pull was internally
# consistent -- and one frame off Maya. Measured end to end on the production module:
# a source at ``playbackOptions -min 3845 -max 4738 -ast 0 -aet 4741`` came back from
# .ma -> .blend -> .ma at 3846/4739/1/4742, and a second round trip at 3847/4740/2/4743.
# The drift is linear and never converges, so it is fixed at the source rather than
# compensated: frames arrive as authored, and the appliers' offset resolves to zero.
# ``FbxUtils.import_fbx`` defaults it to 0.0 too now; the bridge keeps its own pin
# so its contract does not rest on another module's default (``test_scene_import``
# guards the coupling rather than either literal).
FBX_IMPORT_OPTIONS = {
    "use_custom_props": True,
    "ignore_leaf_bones": False,
    "automatic_bone_orientation": True,
    "anim_offset": 0.0,
}

# How a foreign-scene conversion reduces its baked keys unless told otherwise: an
# ``AnimUtils.OPTIMIZE_LEVELS`` key. Both carriers sample the evaluated scene, so every
# animated channel arrives with a key per frame; ``"extremes"`` keeps each smooth curve's
# shape-defining keys with refit handles (within ``MayaSceneImport.KEY_REDUCTION_MAX_ERROR``),
# which is what makes a converted scene editable again.
REDUCE_KEYS_DEFAULT = "extremes"

# Maya driver node types whose animation the plain FBX round trip would lose or
# mangle — the scene-scan mirror of the conversion template's Maya-side
# ``_detect_complex_anim`` probe (which can't be imported here: it lives in the
# dependency-free mayapy template). Kept in step with it by hand. Consumed two
# ways by :meth:`MayaSceneImport.scene_has_complex_animation`: as ``createNode``
# line types in a ``.ma``, and as byte tokens in a ``.mb`` (node type names are
# stored as plain strings in the binary IFF blocks).
_DRIVER_NODE_TYPES = frozenset(
    {
        "parentConstraint",
        "pointConstraint",
        "orientConstraint",
        "scaleConstraint",
        "aimConstraint",
        "poleVectorConstraint",
        "geometryConstraint",
        "normalConstraint",
        "tangentConstraint",
        "expression",
        "ikHandle",
        "motionPath",
        "animCurveUL",
        "animCurveUA",
        "animCurveUU",
        # The offsetParentMatrix idiom -- the LARGEST driver population on the
        # production module (196 multMatrix); a matrix-only rig must prompt too.
        "multMatrix",
        "blendMatrix",  # set-driven keys
    }
)

# The ``.mb`` byte-scan tokens: every driver type plus the auto-named
# ``<node>_visibility`` curve (keyed visibility — the ``.ma`` scan's
# ``animCurveTU`` signal, spelled as the curve NAME the binary also stores).
_MB_DRIVER_TOKENS = tuple(t.encode("ascii") for t in sorted(_DRIVER_NODE_TYPES)) + (
    b"_visibility",
)


def _mayatk_syspath(mayatk_path: Optional[str] = None) -> List[str]:
    """Package-parent dirs to add to the conversion mayapy's ``PYTHONPATH`` so the
    templates' optional mayatk pre-passes -- the skin flatten on both routes, the
    FBX route's smart bake -- can ``import mayatk`` (which itself needs
    ``pythontk``). Returns ``[]`` when mayatk can't be located -- each pre-pass then
    degrades with a printed line (a bare pipeline mayapy has only Maya's modules).

    Resolution order: an explicit *mayatk_path*; an importable ``mayatk`` (installed
    or already on ``sys.path``); else the monorepo sibling of ``pythontk``
    (``.../pythontk`` and ``.../mayatk`` share a parent). Each candidate is verified
    to actually contain the package before being returned.
    """
    import importlib.util

    def _holds_mayatk(parent: Optional[str]) -> bool:
        # A real package parent, not a namespace-package dir (the repo root
        # ``_scripts/mayatk`` has no ``__init__.py`` and must be rejected — putting
        # it on PYTHONPATH would NOT make ``import mayatk`` resolve).
        return bool(parent) and os.path.isfile(
            os.path.join(parent, "mayatk", "__init__.py")
        )

    dirs: List[str] = []
    pythontk_file = getattr(ptk, "__file__", None)
    if pythontk_file:  # SmartBake imports pythontk -> its parent must be on the path
        dirs.append(os.path.dirname(os.path.dirname(pythontk_file)))

    candidates: List[str] = []
    if mayatk_path:
        candidates.append(mayatk_path)
    else:
        spec = importlib.util.find_spec("mayatk")
        # ``spec.origin`` is the package __init__ for a REGULAR package and ``None``
        # for a namespace package — using it (not submodule_search_locations) skips
        # the namespace trap where a bare repo dir masquerades as ``mayatk``.
        if spec and spec.origin:
            candidates.append(os.path.dirname(os.path.dirname(spec.origin)))
    if pythontk_file:  # monorepo fallback: _scripts/{pythontk,mayatk} are siblings
        scripts_root = os.path.dirname(os.path.dirname(os.path.dirname(pythontk_file)))
        candidates.append(os.path.join(scripts_root, "mayatk"))

    for parent in candidates:
        if _holds_mayatk(parent):
            dirs.append(parent)
            return [d for d in dict.fromkeys(dirs) if d and os.path.isdir(d)]
    return []  # mayatk unresolvable -> no injection, plain bake in the child


class MayaSceneImport(ptk.LoggingMixin):
    """Engine: convert a Maya scene to FBX via headless Maya, then import it.

    Scriptable and synchronous; async affordances belong to the calling UI layer.
    """

    #: The scene files this engine converts (Maya's own): what an Import Maya Scene
    #: browser offers. Twin of mayatk's ``BlenderSceneImport.SCENE_EXTENSIONS``.
    SCENE_EXTENSIONS = SUPPORTED_EXTENSIONS

    #: The largest deviation an ``"extremes"`` key reduction may leave on any curve, in
    #: the curve's own units (metres, radians, scale factor). Absolute, not the level's
    #: default of 1% of each curve's amplitude: measured on a production conversion
    #: (3504 animated curves, 25.9 M baked keys), 1% kept 93.8 k keys and left one
    #: translation curve 0.125 off, while 1e-4 kept 106.7 k keys with every curve within
    #: 1e-4 -- visually lossless, and still about 240x fewer keys than the bake.
    KEY_REDUCTION_MAX_ERROR: float = 1e-4

    def __init__(
        self,
        maya_path: Optional[str] = None,
        log_level: str = "INFO",
        blender_path: Optional[str] = None,
        mayatk_path: Optional[str] = None,
    ):
        super().__init__()
        self.logger.setLevel(log_level)
        self._maya_path = maya_path
        # Host binary for the FBX -> .blend bake (see the blender_path property).
        self._blender_path = blender_path
        # Optional explicit mayatk location for the smart-bake pre-pass (else it is
        # auto-resolved; see _mayatk_syspath).
        self._mayatk_path = mayatk_path

    # ------------------------------------------------------------------ discovery
    @property
    def maya_path(self) -> Optional[str]:
        """The Maya GUI executable (explicit, or discovered via the bridge's AppSpec)."""
        if not self._maya_path:
            self._maya_path = _SPEC.app.resolve()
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
            raise FileNotFoundError(_SPEC.app.not_found_message)
        mayapy = MayaSceneImport.mayapy_from_maya_exe(maya_exe)
        if not mayapy:
            raise FileNotFoundError(f"mayapy not found beside {maya_exe}.")
        return mayapy

    # ------------------------------------------------------------------ conversion
    @staticmethod
    def _shared_texts() -> Dict[str, str]:
        """``{placeholder: text}`` for the texts both conversion templates share
        (:data:`_SHARED_TEXTS`): what a template's text needs placed in it to be
        the script it describes."""
        return {
            key: path.read_text(encoding="utf-8") for key, path in _SHARED_TEXTS.items()
        }

    @staticmethod
    def _template(via: str) -> Path:
        """The conversion template for *via*; raises on an unknown route."""
        try:
            return _TEMPLATES[via]
        except KeyError:
            raise ValueError(
                f"via must be one of {sorted(_TEMPLATES)}, got {via!r}"
            ) from None

    def render_script(
        self,
        src_path: str,
        out_path: str,
        *,
        via: str = "fbx",
        embed_textures: bool = False,
        include_animation: bool = True,
        rig_mode: str = "auto",
    ) -> str:
        """Render the Maya-side conversion script (exposed for tests/preview).

        The script is its route's template with the texts both routes share
        placed in it (:meth:`_shared_texts`) and this run's values filled in.

        *rig_mode* (:data:`pythontk.RIG_MODES`): how the rig logic travels, on
        BOTH routes. ``rig`` sends this consumer's capability manifest into the
        template as ``RIG_CAPABILITY`` so the Maya side plans against what
        Blender can build and bakes only the rest (schema 15.2); ``bake`` /
        ``auto`` / ``raw`` drive the FBX template's smart bake as before.
        """
        if rig_mode not in ptk.RIG_MODES:
            raise ValueError(
                f"rig_mode must be one of {ptk.RIG_MODES}, not {rig_mode!r}"
            )
        capability = ""
        if rig_mode == "rig":
            import json

            from blendertk.rig_utils.rig_graph_build import RigGraphBuilder

            capability = json.dumps(RigGraphBuilder.capability(), sort_keys=True)
        # child_path: forward slashes, and the 8.3 form of any folder the ANSI code
        # page cannot hold -- mayapy opens files through it ("File not found").
        context = {
            # First: a shared text holds no placeholder of its own.
            **self._shared_texts(),
            "SRC_PATH": ptk.ScriptTemplate.child_path(src_path),
            "INCLUDE_ANIMATION": repr(bool(include_animation)),
            # The root of THIS pythontk, for the walk the templates' material
            # readers share: the conversion's mayapy gets mayatk's roots on
            # PYTHONPATH only where mayatk is found (``convert``), and a reader
            # must not wait on that. Not part of the conversion's cache
            # identity: the same scene converts the same.
            "EXTRA_SYS_PATH": repr(ptk.HandoffBridge.import_roots("pythontk")),
            "RIG_MODE": repr(rig_mode),
            "RIG_CAPABILITY": repr(capability),
            # The manifest's version is pythontk's: no template states its own.
            "MANIFEST_VERSION": repr(ptk.HandoffManifest.VERSION),
        }
        if via == "usd":
            context["OUT_USD"] = ptk.ScriptTemplate.child_path(out_path)
            if embed_textures:
                self.logger.info(
                    "embed_textures has no USD-route equivalent (textures are "
                    "referenced on disk); ignored."
                )
        else:
            context["OUT_FBX"] = ptk.ScriptTemplate.child_path(out_path)
            context["EMBED_TEXTURES"] = repr(bool(embed_textures))
            context["SMART_BAKE"] = repr(_RIG_MODE_TO_SMART_BAKE[rig_mode])
        # Where the export is written before it is renamed to its artifact, last:
        # a mayapy that dies part way leaves no artifact (ScriptRunner.part_path).
        context["OUT_PART"] = ptk.ScriptTemplate.child_path(
            ptk.ScriptRunner.part_path(str(out_path))
        )
        return ptk.ScriptTemplate.render_template(self._template(via), context)

    def convert(
        self,
        src_path: str,
        out_path: str,
        *,
        via: str = "fbx",
        timeout: Optional[float] = None,
        on_output: Optional[Callable[[Optional[str]], Optional[bool]]] = None,
        **script_opts: Any,
    ) -> "ptk.ScriptRunResult":
        """Convert *src_path* to *out_path* in a fresh ``mayapy`` (blocking).

        *on_output* streams the child's output while it runs
        (:meth:`pythontk.ScriptRunner.run_script_to_artifact`): the conversion templates
        print :class:`pythontk.ProgressRelay` markers into it, and returning ``False``
        stops the run. *timeout* is unset by default: a production scene converts for
        minutes, and a fixed budget killed one that was still working -- a caller with a
        UI stops the run through *on_output* instead.
        """
        src = os.path.abspath(os.path.expanduser(os.path.expandvars(str(src_path))))
        if not os.path.isfile(src):
            raise FileNotFoundError(f"Maya scene not found: {src}")
        if not src.lower().endswith(SUPPORTED_EXTENSIONS):
            raise ValueError(
                f"Unsupported scene format: {src} (expected {SUPPORTED_EXTENSIONS})"
            )
        mayapy = self.require_mayapy()
        self.logger.info(f"Converting {os.path.basename(src)} via {mayapy} ...")
        # The conversion mayapy is launched FROM Blender, so it inherits Blender's
        # OCIO -- a 2.5-profile config Maya 2025's OCIO 2.3 cannot load, failing
        # color-management init on every conversion. Same hand-off hazard the send
        # path already handles; reuse MayaBridge's helper rather than a second copy
        # (a studio config outside Blender's tree passes through untouched).
        env = dict(MayaBridge._launch_env() or os.environ)
        env.update(_FAST_MAYA_ENV)
        # The templates' optional mayatk pre-passes (the skin flatten on both routes,
        # the FBX route's smart bake) need mayatk (+ pythontk) importable in the child
        # mayapy -- inject their package parents on PYTHONPATH. Missing mayatk -> []
        # -> each guarded import degrades with a printed line.
        extra = _mayatk_syspath(self._mayatk_path)
        if extra:
            existing = env.get("PYTHONPATH", "")
            env["PYTHONPATH"] = os.pathsep.join(
                extra + ([existing] if existing else [])
            )
        elif via == "fbx" and script_opts.get("rig_mode", "auto") == "bake":
            self.logger.warning(
                "rig_mode='bake' but mayatk could not be located; the conversion "
                "will fall back to the plain FBX bake."
            )
        result = self._run_script(
            mayapy,
            self.render_script(
                src,
                out_path,
                via=via,
                **{
                    k: v for k, v in script_opts.items() if k not in self._KEY_ONLY_OPTS
                },
            ),
            artifact=out_path,
            timeout=timeout,
            env=env,
            on_output=on_output,
        )
        # A bare mayapy writes the manifest beside the payload: pythontk is optional there.
        ptk.HandoffManifest.fold(out_path)
        self.logger.info(
            f"Converted to {via.upper()} in {result.duration:.1f}s "
            f"({os.path.getsize(result.artifact) // 1024} KB)."
        )
        return result

    # Seam for tests (stub the mayapy run without patching pythontk internals).
    @staticmethod
    def _run_script(
        app_exe, script_text, *, artifact, timeout, env=None, on_output=None
    ):
        return ptk.ScriptRunner.run_script_to_artifact(
            app_exe,
            script_text,
            artifact=artifact,
            timeout=timeout,
            env=env,
            on_output=on_output,
        )

    @classmethod
    def _cache_key(cls, src: str, script_opts: Dict[str, Any], via: str = "usd") -> str:
        """Deterministic tag for the conversion cache: scene identity (path +
        mtime + size), the Maya-side options that shape the artifact, the
        conversion template's own identity (per *via*, with the texts it
        shares) -- a template fix must invalidate stale cached payloads, or a
        retry after an upgrade replays the old bug -- and pythontk's version:
        the walk, the readers and every other pythontk call the script makes
        are outside its file, and an upgrade can change what they write while
        the manifest keeps its shape."""
        return ptk.CachedArtifact.key(
            sorted(script_opts.items()),
            ptk.__version__,
            ptk.HandoffManifest.VERSION,
            files=[src, cls._template(via), *_SHARED_TEXTS.values()],
        )

    def _cached_conversion(
        self,
        src: str,
        *,
        via: str,
        use_cache: bool,
        timeout: Optional[float],
        script_opts: Dict[str, Any],
        on_output: Optional[Callable[[Optional[str]], Optional[bool]]] = None,
    ) -> "ptk.CachedArtifact.Result":
        """The cached FBX/USD conversion of *src*, produced on a miss.

        Shared by :meth:`import_scene` and :meth:`bake_scene`: both need the SAME
        intermediate, so a scene that was already imported bakes without a second Maya
        launch (and without a second license checkout). *on_output* only ever sees a
        miss -- a hit runs nothing.
        """
        ext = ".usd" if via == "usd" else ".fbx"
        self._template(via)  # validate the route before any work
        return ptk.CachedArtifact("maya_to_btk", extension=ext).get(
            self._cache_key(src, script_opts, via),
            lambda out: self.convert(
                src, out, via=via, timeout=timeout, on_output=on_output, **script_opts
            ),
            sidecars=(ptk.HandoffManifest.SUFFIX,),
            use_cache=use_cache and os.path.isfile(src),
        )

    # ------------------------------------------------------------------ import
    def import_scene(
        self,
        src_path: str,
        *,
        via: str = "fbx",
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

        Two stages: a fresh ``mayapy`` converts the scene to an FBX or USD intermediate
        (cached), then :meth:`import_payload` brings it into this scene and applies its
        manifest -- the same consumer the ``.blend`` bake and mayatk's send run.

        Parameters:
            src_path: A ``.ma`` / ``.mb`` file, a glTF container
                (``.glb``/``.gltf``) -- imported natively with Blender's own
                importer (KTX2-decoded first when its textures require it; every
                option below is inert for it) -- or an ``.fbx`` or USD file
                (``.usd``/``.usda``/``.usdc``/``.usdz``), which short-circuits
                the round-trip entirely: it IS a payload, so no headless Maya,
                license checkout, cache or conversion is involved, and
                :meth:`import_payload` imports it exactly as the ``.blend`` bake
                of the same file does (``via``/``cleanup``/``use_cache``/
                ``timeout``/``rig_mode`` are inert for these sources).
            via: Conversion intermediate for ``.ma``/``.mb`` sources.
                ``"fbx"`` (default) = the classic material model + texture-
                manifest rebuilt through ``create_pbr_material``;
                instancing is carried by the FBX format itself, so a Maya
                instance set arrives as linked duplicates with no replay in
                the path.
                ``"usd"`` = ``mayaUSDExport`` → ``wm.usd_import``:
                materials arrive as native UsdPreviewSurface→Principled
                conversions (metallic / roughness / normal textures included,
                no manifest), animated visibility survives, and ShaderFX game
                shaders are translated to standardSurface Maya-side (see the
                template docstrings). Maya instance sets are rebuilt as shared
                mesh datablocks via :meth:`_apply_instance_manifest` — the USD
                is written flattened (mayaUsd's instance path drops materials
                wholesale) and the relationship replayed from the conversion's
                REQUIRED manifest, GUARANTEED-OR-FAIL: a failed replay
                removes everything it imported and raises instead of leaving
                a silently flattened scene.
            cleanup: Remove the intermediate artifact on success (kept on
                failure either way, with its path logged, for debugging). Not
                applied to cached payloads -- persistence is the cache's point.
            use_cache: Reuse a prior conversion of the identical scene
                (path + mtime + size + options + per-``via`` template key) --
                a cache hit skips the mayapy launch (and its license checkout)
                entirely. Cached payloads live in the temp dir under the
                detached-policy lifecycle (stale-swept after ``max_age_days``).
                Texture edits flow through even on a hit: the payload
                references textures on disk (``embed_textures`` defaults off),
                so Blender always loads the current files.
            timeout: Max seconds for the Maya-side conversion; unset by default
                (see :meth:`convert`).
            fbx_options: ``bpy.ops.import_scene.fbx`` kwargs over
                :data:`FBX_IMPORT_OPTIONS` (``via="fbx"`` or an ``.fbx`` source).
            rig_mode: How the rig logic driving the scene travels, on either
                route (:data:`pythontk.RIG_MODES`). ``"auto"`` (default) bakes
                driven animation to keys via mayatk's ``SmartBake`` only when a
                cheap probe detects it; ``"bake"`` always; ``"raw"`` never;
                ``"rig"`` extracts a RigGraph, plans it against THIS importer's
                capability, bakes only what the plan cannot build and ships the
                graph in the manifest's ``rig`` section for :meth:`import_payload`
                to build (schema 15). Needs mayatk importable; degrades to the
                plain bake without it.
            scene_settings: Adopt the source scene's time setup — fps, playback
                + animation ranges, current frame (the manifest's ``scene``
                section, else what the intermediate itself carries; see
                :meth:`_apply_scene_manifest`). ``"auto"`` (default) adopts it
                only into a scene with no content of its own (a fresh file
                takes the source's clock; a populated scene keeps its own —
                retiming someone's existing animation is never implicit);
                ``True`` always, ``False`` never.
            reduce_keys: How the imported (baked, per-frame) animation is reduced
                -- see :meth:`import_payload`. ``"extremes"`` by default; a falsy
                value keeps every key.
            progress: ``progress(current, total, message) -> bool`` -- the shape
                uitk's ``progress_adapter`` gives a footer bar. Fed by
                :class:`pythontk.ProgressRelay` over both stages; returning
                ``False`` stops the conversion (the child is killed) or the import
                before its payload lands, with :class:`pythontk.OperationCancelled`;
                once it has landed, the import finishes and the request is logged
                (:meth:`import_payload`).
            **script_opts: Maya-side knobs (``embed_textures`` /
                ``include_animation``; ``embed_textures`` is FBX-route only).
        """
        from blendertk.env_utils._env_utils import EnvUtils

        # Decided BEFORE the import: "no content" must describe the scene the
        # user had, not the one the import just filled.
        adopt_scene = scene_settings is True or (
            scene_settings == "auto" and not EnvUtils.scene_has_content()
        )

        self._rig_mode_opts(script_opts, rig_mode)

        src = os.path.abspath(os.path.expanduser(os.path.expandvars(str(src_path))))
        ext = os.path.splitext(src)[1].lower()
        if ext in GLTF_EXTENSIONS:
            relay = ptk.ProgressRelay(progress, stages=1)
            relay.report(0, 0, 1, "Blender: Importing the glTF")
            imported = self._import_gltf(src)
            relay.report(0, 1, 1, "Blender: Imported")
            self.logger.info(f"Imported {len(imported)} object(s) from {src_path}.")
            return imported
        if ext in _DIRECT_BAKE_EXTENSIONS:
            # Fast path: a USD layer or an .fbx IS a payload -- import it in place,
            # no headless-Maya round trip, through the consumer the .blend bake runs,
            # so a row imported lands the scene the same row linked does. Measured
            # before .fbx took this path: Blender's stock FBX import combed a Maya
            # joint chain the bake orients along it, and kept 300 keys to its 27.
            kind = "FBX" if ext == ".fbx" else "USD"
            if not os.path.isfile(src):
                raise FileNotFoundError(f"{kind} file not found: {src}")
            self.logger.info(
                f"{kind} source — importing natively (no Maya conversion): {src}"
            )
            relay = ptk.ProgressRelay(progress, stages=1)
            imported = self.import_payload(
                src,
                fbx_options=fbx_options,
                scene_settings=adopt_scene,
                reduce_keys=reduce_keys,
                scene_data=scene_data,
                progress=self._stage_progress(relay, 0, "Blender"),
            )
            self.logger.info(f"Imported {len(imported)} object(s) from {src_path}.")
            return imported

        relay = ptk.ProgressRelay(progress, stages=2)
        got = self._cached_conversion(
            src,
            via=via,
            use_cache=use_cache,
            timeout=timeout,
            script_opts=script_opts,
            on_output=relay.reader(0, "Maya"),
        )
        out_path, tmp = got.path, got.scratch
        relay.report(
            0,
            1,
            1,
            "Maya: " + ("reused the cached conversion" if got.hit else "converted"),
        )

        if via == "usd" and not ptk.HandoffManifest.read(out_path).present:
            # The conversion ALWAYS writes it (empty groups included) and
            # withholds the USD when it can't -- a missing manifest means a
            # stale or hand-damaged payload, and importing it could silently
            # flatten the scene's instance sets. Refuse before touching the scene.
            raise RuntimeError(
                f"The USD conversion carries no manifest: {out_path}. Nothing was "
                "imported (a flat import could silently lose instancing); clear "
                "the conversion cache or re-pull via FBX."
            )
        try:
            imported = self.import_payload(
                out_path,
                fbx_options=fbx_options,
                scene_settings=adopt_scene,
                reduce_keys=reduce_keys,
                scene_data=scene_data,
                progress=self._stage_progress(relay, 1, "Blender"),
                stream_home=self.import_stream_home(src, out_path),
            )
        except Exception:
            if tmp is not None and os.path.isfile(out_path):
                self.logger.warning(
                    f"Keeping intermediate {via.upper()} for debugging: {out_path}"
                )
            raise
        if cleanup and tmp is not None:
            tmp.cleanup()
        self.logger.info(f"Imported {len(imported)} object(s) from {src_path}.")
        return imported

    def import_payload(
        self,
        payload_path: str,
        *,
        fbx_options: Optional[Dict[str, Any]] = None,
        usd_options: Optional[Dict[str, Any]] = None,
        scene_settings: bool = False,
        reduce_keys: Union[bool, str, None] = False,
        scene_data: bool = True,
        progress: Optional[Callable[[int, int, str], Optional[bool]]] = None,
        stream_home: Optional[str] = None,
    ) -> List[Any]:
        """Import a Maya hand-off payload into the open scene and apply its manifest.

        The ONE Blender-side consumer of a Maya payload -- an FBX or USD intermediate
        and the manifest it carries, whichever side produced them.
        :meth:`import_scene` runs it in this scene, the ``.blend`` bake template in a
        child Blender, and mayatk's receiving templates in the Blender they launch, so a
        manifest section replays the same way through every door. Before it existed
        those call sites each sequenced the appliers themselves, and they had drifted:
        the bake adopted the scene clock and the send never did, the send rebuilt
        lights and the pull never did.

        A section applies when the manifest carries it -- the producer decides what
        travels:

        * ``transforms`` -- Maya group / locator identity on the Empties
          (:meth:`_tag_maya_node_types`).
        * ``materials`` -- textures rebuilt natively (:meth:`_apply_texture_manifest`;
          on USD, after the shading-group rename, :meth:`_apply_usd_materials`).
        * ``instances`` (a USD manifest) -- shared mesh data rebuilt,
          GUARANTEED-OR-FAIL: a failed replay removes the whole import and raises
          (:meth:`_apply_instance_manifest`).
        * ``visibility`` (FBX) -- baked show / hide as ``hide_*`` keys, shifted by the
          importer's ``anim_offset`` (:meth:`_apply_visibility_manifest`).
        * ``lights`` -- each light's statement built on the node that arrived on
          its path, whatever the importer made of it (:meth:`build_lights`; on
          USD always, so an importer light no statement names is reported).
        * ``skins`` (FBX) -- each skinned mesh's skinning method, so a
          dual-quaternion skin gets its Armature modifier's Preserve Volume
          (:meth:`_apply_skinning_methods`; a USD payload authors the method itself).
        * ``bones`` -- the joint hierarchy the Maya-side skin pre-pass flattened
          away, so the bones are drawn at the chain's scale rather than the whole
          skeleton's (:meth:`_apply_bone_lengths`).
        * ``scene`` -- the source's clock, when *scene_settings* asks
          (:meth:`_apply_scene_manifest`, which falls back to the file's own).
        * ``shots`` / ``records`` -- the source's scene records (its shot store,
          its emissive groups), landed 1:1 in this scene's when *scene_data*
          allows (:meth:`_apply_scene_data`; last, because memberships and ledger
          claims name what every other step may replace, reduce or re-key).

        A USD payload's Transform Cache constraints are always baked into keys
        (:meth:`_own_usd_animation`): the payload is scratch, and a scene streaming
        from it loses its motion when the cache is swept. A prim declaring
        ``!resetXformStack!`` -- Maya's spelling for an ``offsetParentMatrix``-driven
        node, whose placement is authored independently of the DAG parent it sits
        under -- is freed from its ancestors BEFORE that bake
        (:meth:`_honor_reset_xform_stack`), because Blender's importer ignores the
        token and an animated parent otherwise drags the object out of position (and
        the bake would then key the displacement); a skeleton-bound mesh is left to
        its armature. Fidelity steps log and move on when they fail; the import
        itself and the instance replay raise.

        The import is one undo step (:meth:`CoreUtils.undo_chunk`), and never left
        half done: a stop is honored until the payload lands, and from then on the
        landing finishes, the request logged. Honored there, it left half an import
        that no single undo took out.

        Parameters:
            payload_path: The ``.fbx`` / ``.usd*`` intermediate.
            fbx_options: ``bpy.ops.import_scene.fbx`` kwargs over
                :data:`FBX_IMPORT_OPTIONS`.
            usd_options: Kwargs over ``UsdUtils.INTERCHANGE_IMPORT_OPTIONS``.
            scene_settings: Adopt the source scene's clock.
            reduce_keys: Reduce the imported animation afterwards -- an
                ``AnimUtils.OPTIMIZE_LEVELS`` key (``True`` = the default level, falsy
                = keep every key). A conversion's animation arrives with a key per
                frame on every animated channel; ``"extremes"`` keeps each smooth
                curve's shape within :attr:`KEY_REDUCTION_MAX_ERROR` and drops the rest.
                Scoped to the imported objects. An unknown level raises before
                anything is imported.
            scene_data: Land the source scene's records -- its shots, its emissive
                groups -- from the manifest's ``shots`` / ``records`` sections (on
                by default; the producer decides what travels). Was ``shots``.
            progress: ``progress(done, total, text) -> bool``, called before each step
                and once at the end; ``False`` asks to stop. Before the payload
                lands that raises :class:`pythontk.OperationCancelled` with nothing
                imported; once it has landed, the landing finishes and the request
                is logged.
            stream_home: Where a USD payload in temp is copied when deforming objects
                still stream their points from it (a Mesh Sequence Cache no key can
                own), the cache repointed there (:meth:`_rehome_stream`) -- a saved
                file must not name a file the temp sweep reclaims. ``None`` leaves it.

        Returns:
            The objects the import created (a stripped materials-scope Empty excluded,
            a rebuilt light included).

        Raises:
            FileNotFoundError: *payload_path* does not exist.
            RuntimeError: The manifest is of a version this reader does not read
                (``ptk.HandoffManifest.refused``, naming both numbers) or a USD's
                manifest is unreadable (nothing was imported either way), or a USD
                instance replay failed (the import was rolled back).
            pythontk.OperationCancelled: *progress* returned ``False`` before the
                payload landed; nothing was imported.
        """
        from blendertk.anim_utils._anim_utils import AnimUtils

        src = os.path.abspath(os.path.expanduser(os.path.expandvars(str(payload_path))))
        if not os.path.isfile(src):
            raise FileNotFoundError(f"Payload not found: {src}")
        # Resolved first: an unknown level is a configuration error, and it must fail
        # before the import rather than after it.
        reduction = AnimUtils.resolve_optimize_level(reduce_keys)
        is_usd = os.path.splitext(src)[1].lower() in USD_EXTENSIONS
        manifest = ptk.HandoffManifest.read(src)
        if manifest.refused:
            # A hand-off from a toolkit newer or older than this one (the refusal
            # names the side that updates): a setup to fix,
            # never a scene landed without what its manifest held.
            raise RuntimeError(manifest.refused)
        if is_usd and manifest.unreadable:
            # A USD flattens its instancing and the manifest replays it: a damaged
            # one is refused as a missing one is (mirror of mayatk's), never a
            # scene landed flat.
            raise RuntimeError(
                f"Unreadable USD manifest: {manifest.path}. Nothing was imported "
                "(a flat import could silently lose instancing); clear the "
                "conversion cache or re-pull via FBX."
            )
        if manifest.unreadable:
            # Not fatal -- the payload's geometry landed -- but every section the
            # producer meant to send is about to be skipped, so say so once.
            self.logger.warning(
                f"Unreadable manifest {manifest.path}; its sections are skipped."
            )
        fbx_opts = dict(FBX_IMPORT_OPTIONS, **(fbx_options or {}))
        # FBX-imported curves land anim_offset frames late, so the replayed visibility
        # keys and the adopted ranges follow them; USD time codes map 1:1 onto frames.
        # The fallback matches FbxUtils.import_fbx's own default, so a caller that
        # passes options WITHOUT the key gets the shift the importer really used.
        frame_offset = 0.0 if is_usd else float(fbx_opts.get("anim_offset", 0.0))
        # What the manifest replays from the source scene itself -- the baked
        # visibility (inherited, driven), the shot section's authored channel
        # keys -- the FBX's own curves (a per-frame bake of the same) must not
        # land as well; what it does not carry, they do.
        switches = manifest.get(manifest.VISIBILITY) or {}
        fbx_channels = tuple(
            family
            for family, carried in (
                # A plain 0 (an object the sender's screen hides) replays no key.
                ("visibility", any(isinstance(keys, (list, tuple)) for keys in switches.values())),
                ("properties", bool(scene_data) and manifest.carries(manifest.SHOTS)),
            )
            if not carried
        )
        imported: List[Any] = []
        landed = False

        def import_file():
            nonlocal imported, landed
            landed = True
            if is_usd:
                from blendertk.env_utils.usd import UsdUtils

                # Every prim, the invisible ones landing hidden, Maya's primary UV
                # set render-active.
                imported = UsdUtils.import_scene(src, **(usd_options or {}))
            else:
                from blendertk.env_utils.fbx_utils import FbxUtils

                imported = FbxUtils.import_fbx(src, channels=fbx_channels, **fbx_opts)

        def replay_instances():
            # A partially shared scene renders correctly and only betrays itself when
            # an artist edits one duplicate and its siblings don't follow, so a failed
            # replay takes the whole import back out.
            try:
                self._apply_instance_manifest(manifest, imported)
            except Exception:
                self._rollback_import(imported)
                raise

        def strip_scope():
            nonlocal imported
            imported = self._strip_materials_scope(imported, src)

        def strip_machinery():
            nonlocal imported
            imported = self._strip_rig_machinery(manifest, imported)

        def reduce():
            stats: Dict[str, Any] = {}
            kwargs = dict(reduction)
            if kwargs.get("value_tolerance", 0.0) < 0:
                kwargs["max_error"] = self.KEY_REDUCTION_MAX_ERROR
            AnimUtils.optimize_keys(imported, stats=stats, **kwargs)
            worst = stats.get("reduce_max_error")
            self.logger.info(
                f"Reduced baked keys: {stats.get('keys_before', 0)} -> "
                f"{stats.get('keys_after', 0)} on {stats.get('curves_after', 0)} curve(s)"
                + (f", largest deviation {worst:.2g}" if worst else "")
                + "."
            )

        def build_lights():
            nonlocal imported
            built, notices = self.build_lights(manifest, imported)
            for notice in notices:
                self.logger.warning(notice)
            if built:
                self.logger.info(f"Built {len(built)} light(s) from their statements.")
            # An empty a light was built on is replaced by a light object, so the
            # list is re-read: dead references out, the new lights in.
            live = []
            for obj in imported:
                try:
                    obj.name
                except ReferenceError:
                    continue
                live.append(obj)
            imported = live + [obj for obj in built if obj not in live]

        def size_skeletons():
            """Bone lengths, then placement -- each survives the other's failure."""
            self._best_effort(
                "Bone sizing", lambda: self._apply_bone_lengths(manifest, imported)
            )
            self._best_effort(
                "Skeleton root placement", lambda: self._place_skeleton_roots(imported)
            )

        # The replay, declared once. Each step names the section it rebuilds, the
        # gate that admits it and what its failure costs; the plan runs the
        # survivors in this order under one progress/cancel protocol. Adding a
        # section to the hand-off is a line here rather than another branch in a
        # hand-sequenced chain -- see ``pythontk.ManifestPlan``.
        plan = manifest.plan(
            on_error=self._section_failed, cancel_prefix="Import stopped before"
        )
        plan.add(None, "Importing the " + ("USD" if is_usd else "FBX"), import_file)
        # NOT best-effort: a partially shared scene renders correctly and only
        # betrays itself when an artist edits one duplicate and its siblings do
        # not follow, so a failed replay takes the whole import back out.
        plan.add(
            None,
            "Rebuilding instances",
            replay_instances,
            when=is_usd and manifest.INSTANCES in manifest,
        )
        plan.add(
            None,
            "Removing the materials scope",
            strip_scope,
            when=is_usd,
            best_effort=True,
        )
        plan.add(
            None,
            "Freeing parent-independent prims",
            lambda: self._honor_reset_xform_stack(src, imported),
            when=is_usd,
            best_effort=True,
        )
        # A reduction that follows removes what the clean would, in one pass.
        plan.add(
            None,
            "Keying the USD animation",
            lambda: self._own_usd_animation(
                src, imported, clean=not reduction, stream_home=stream_home
            ),
            when=is_usd,
            best_effort=True,
        )
        plan.add(
            None,
            "Rebuilding materials",
            lambda: self._apply_usd_materials(manifest, imported),
            when=is_usd and bool(manifest),
            best_effort=True,
        )
        plan.add(
            manifest.TRANSFORMS,
            "Tagging groups and locators",
            lambda: self._tag_maya_node_types(manifest, imported),
            when=not is_usd,
            best_effort=True,
        )
        plan.add(
            manifest.MATERIALS,
            "Rebuilding materials",
            lambda: self._apply_texture_manifest(manifest, imported),
            when=not is_usd,
            best_effort=True,
        )
        plan.add(
            manifest.VISIBILITY,
            "Replaying visibility",
            lambda: self._apply_visibility_manifest(
                manifest, imported, frame_offset=frame_offset
            ),
            best_effort=True,
        )
        # Neither carrier stores a bone length, and the flatten that makes a skin
        # exportable is what breaks the length both importers infer.
        plan.add(
            manifest.BONES, "Sizing the skeletons", size_skeletons, best_effort=True
        )
        # Both carriers bind a skin and deform it linearly whatever the file says:
        # a USD payload authors the method itself, an FBX one needs the section.
        plan.add(
            None,
            "Matching skinning methods",
            lambda: self._apply_skinning_methods(src, manifest, imported),
            when=is_usd or manifest.carries(manifest.SKINS),
            best_effort=True,
        )
        # After the skins: an IK builder targets bones the skin steps just sized.
        plan.add(
            manifest.RIG,
            "Building the rig",
            lambda: self._apply_rig_section(
                manifest, imported, is_usd, frame_offset=frame_offset
            ),
            best_effort=True,
        )
        # After the rig build (a BUILT record's nodes are not in the section) and
        # before the key reduction, which then has ~1100 fewer objects to walk.
        plan.add(
            manifest.MACHINERY,
            "Removing the baked rig",
            strip_machinery,
            best_effort=True,
        )
        plan.add(
            None,
            "Adopting the scene clock",
            lambda: self._apply_scene_manifest(
                manifest, src, frame_offset=frame_offset
            ),
            when=bool(scene_settings),
            best_effort=True,
        )
        # Before the reduction: a stepped key holds again, and the reducer
        # leaves a curve with one as it is (it refit the ramp as a bezier).
        plan.add(
            manifest.STEPPED_KEYS,
            "Restoring stepped keys",
            lambda: self._apply_stepped_keys(
                manifest, imported, frame_offset=frame_offset
            ),
            when=not is_usd,
            best_effort=True,
        )
        plan.add(
            None, "Reducing baked keys", reduce, when=bool(reduction), best_effort=True
        )
        # The light build replaces objects the steps above still hold. On USD it
        # runs whatever the manifest carries: the importer makes lights of its own,
        # and one no statement names is reported.
        plan.add(
            None,
            "Rebuilding lights",
            build_lights,
            when=is_usd or manifest.carries(manifest.LIGHTS),
            best_effort=True,
        )
        # Last of all: memberships and claims name the objects and curves every
        # step above may have replaced, reduced or re-keyed. Gated on either
        # section the records ride (``pythontk.RecordTransfer``).
        plan.add(
            None,
            "Landing the scene data",
            lambda: self._apply_scene_data(
                manifest, imported, frame_offset=frame_offset
            ),
            when=bool(scene_data)
            and (
                manifest.carries(manifest.SHOTS) or manifest.carries(manifest.RECORDS)
            ),
            best_effort=True,
        )
        stop_asked = False

        def report(done: int, total: int, text: str) -> Optional[bool]:
            nonlocal stop_asked
            answer = progress(done, total, text) if progress is not None else None
            if answer is not False or not landed:
                return answer
            if not stop_asked and done < total:  # the last tick has nothing left
                stop_asked = True
                self.logger.warning(
                    "Asked to stop after the payload landed; finishing the import "
                    "(a stop would leave half of it)."
                )
            return None

        with CoreUtils.undo_chunk("Import Maya scene") as undo:
            try:
                plan.run(progress=report, done_label="Imported")
            except ptk.OperationCancelled:
                if not landed:
                    undo.cancel()  # nothing changed: no empty step in the history
                raise
        self.hide_relationship_lines()
        return imported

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
    def _stage_progress(
        relay: "ptk.ProgressRelay", stage: int, label: str
    ) -> Callable[[int, int, str], bool]:
        """An :meth:`import_payload` *progress* reporting into *stage* of *relay*."""
        return lambda done, total, text: relay.report(
            stage, done, total, f"{label}: {text}"
        )

    def _import_gltf(self, src: str) -> List[Any]:
        """Import the glTF at *src* with Blender's own importer; return the new objects.

        A ``.glb`` whose textures reach their images only through
        ``KHR_texture_basisu`` is imported from a copy with those images decoded to
        PNG (:meth:`pythontk.MeshConvert.decode_glb_textures`): Blender's importer
        refuses such a file outright, and it is every KTX2 deliverable the pipeline
        ships. The importer packs every embedded image into the session, so the copy
        is gone the moment the import returns.
        """
        import bpy

        if not os.path.isfile(src):
            raise FileNotFoundError(f"glTF file not found: {src}")
        tmp = ptk.TempArtifacts("btk_gltf_import", policy="scoped")
        try:
            path = src
            if src.lower().endswith(".glb"):
                # A file this cannot parse goes to the importer as it is, which
                # says what is wrong with it; a missing ``ktx`` keeps its own error
                # (the fix is to install KTX-Software), never Blender's refusal.
                try:
                    path = (
                        ptk.MeshConvert.decode_glb_textures(
                            src, tmp.path(extension=".glb"), overwrite=True
                        )
                        or src
                    )
                except ValueError as e:
                    self.logger.warning(f"KTX2 textures not decoded: {e}")
                if path != src:
                    self.logger.info(
                        "KTX2 textures decoded to PNG for Blender's glTF importer."
                    )
            before = set(bpy.data.objects)
            # The importer reads context.window (it selects what it creates);
            # driven from tentacle's Qt timer there is none without the override.
            with CoreUtils.window_context_override():
                bpy.ops.import_scene.gltf(filepath=path)
            return [o for o in bpy.data.objects if o not in before]
        finally:
            tmp.cleanup()

    def _rig_mode_opts(self, script_opts: Dict[str, Any], rig_mode: str) -> None:
        """Surface *rig_mode* into the cache key and the render context on BOTH
        routes. Under ``rig`` the consumer's capability joins the conversion
        identity too: the Maya side planned against it, so a builder that gains
        an op must not replay a payload planned without it."""
        if rig_mode not in ptk.RIG_MODES:
            raise ValueError(
                f"rig_mode must be one of {ptk.RIG_MODES}, not {rig_mode!r}"
            )
        script_opts["rig_mode"] = rig_mode
        if rig_mode == "rig":
            from pythontk import RigTransfer

            from blendertk.rig_utils.rig_graph_build import RigGraphBuilder

            script_opts["rig_capability"] = RigTransfer.capability_key(
                RigGraphBuilder.capability()
            )

    def _apply_rig_section(
        self,
        manifest: Mapping[str, Any],
        imported: List[Any],
        is_usd: bool,
        frame_offset: float = 0.0,
    ) -> Optional[Dict[str, Any]]:
        """Build and verify the manifest's ``rig`` section (schema 15.3).

        The ORDER of operations, what counts as verified, which records survive
        and what the log says are one shared implementation
        (``pythontk.RigTransfer``); this side contributes only its builder, so
        the two importers cannot drift on what "transferred" means. Mirror of mayatk's.
        """
        from pythontk import RigTransfer

        from blendertk.rig_utils.rig_graph_build import RigGraphBuilder

        return RigTransfer.apply(
            manifest.get(self.RIG_SECTION),
            RigGraphBuilder(),
            imported,
            is_usd=is_usd,
            frame_offset=frame_offset,
            # What a graph that omits its own units was sampled in: Maya's
            # convention, because Maya is the producer on this leg.
            source_unit="cm",
            source_up_axis="y",
            logger=self.logger,
        )

    def _section_failed(self, what: str, error: BaseException) -> None:
        """Report a fidelity step's failure -- logged, never fatal.

        The ``on_error`` handed to :class:`~pythontk.ManifestPlan`, and the one
        place the wording lives, so a step reports the same way whether the plan
        ran it or :meth:`_best_effort` did.
        """
        self.logger.warning(f"{what} failed ({error}); skipped.")

    def _best_effort(self, what: str, step: Callable[[], Any]) -> Any:
        """Run a fidelity step whose failure must never cost the import (logged)."""
        try:
            return step()
        except Exception as e:  # noqa: BLE001 -- fidelity, never the import
            self._section_failed(what, e)
            return None

    def _honor_reset_xform_stack(self, usd_path: str, imported: List[Any]) -> int:
        """Stop prims that declare ``!resetXformStack!`` from being moved by their
        ancestors (:meth:`UsdUtils.honor_reset_xform_stack`, which leaves a
        skeleton-bound mesh to its armature); returns the count.

        Maya writes that token for ``offsetParentMatrix``-driven nodes -- a matrix
        constraint rig -- and Blender's importer ignores it, so an animated ancestor
        displaces them. Measured on a production pull: 7 wire looms 1.0-1.4 m out of
        place, matching Maya to 0.001 m once re-rooted. Runs BEFORE
        :meth:`_own_usd_animation`, whose bake samples world space.

        Best-effort like the other USD repairs: a failure logs and keeps the import.
        """
        from blendertk.env_utils.usd import UsdUtils

        try:
            rerooted = UsdUtils.honor_reset_xform_stack(usd_path, imported)
        except Exception as error:  # noqa: BLE001
            self.logger.warning(
                f"Reset-xform-stack repair failed ({error}); parent-independent "
                "prims keep the transforms their ancestors impose on them."
            )
            return 0
        if rerooted:
            self.logger.info(
                f"Freed {rerooted} parent-independent prim(s) so their ancestors "
                "no longer move them (!resetXformStack!)."
            )
        return rerooted

    def _own_usd_animation(
        self,
        usd_path: str,
        imported: List[Any],
        clean: bool = True,
        stream_home: Optional[str] = None,
    ) -> int:
        """Bake the USD importer's Transform Cache constraints into keyframes so the
        imported animation is owned data, not a by-path stream from *usd_path*.

        Measured: a Maya scene pulled via USD arrived with every animated object
        driven by a ``TRANSFORM_CACHE`` constraint pointing at the temp
        intermediate — the conversion cache the scoped store deletes right after
        an uncached run and the detached store sweeps by age — so the opened or
        linked scene lost its motion as soon as that file went. The bake range is
        the stage's authored time-code range (exactly the frames the conversion
        sampled), else the scene range. *clean* is
        :meth:`UsdUtils.bake_transform_caches`'s. Best-effort: a failed bake keeps
        the constraint (and logs), never the import.

        Deforming objects are reported, not fixed: one whose points are time-sampled
        (a deformer the exporter cannot write as a skin or blend shape -- a wire,
        lattice or nonlinear deformer, a skinned CURVE) arrives with a Mesh Sequence
        Cache modifier streaming its points from the same file, and no key can own
        that. A mesh skin arrives as an armature instead: the Maya-side conversion
        hands the exporter one root joint per skin (``SkinUtils.flatten_influences``)
        -- before it did, mayaUSDExport silently baked 14 production wire looms,
        each skinned to a chain plus an anchor joint under a second root, to points.
        With *stream_home*, a stream from a payload in temp is moved onto a project
        copy (:meth:`_rehome_stream`), so the motion survives the sweep.
        """
        from blendertk.env_utils.usd import UsdUtils

        try:
            stage = UsdUtils.scene_settings(usd_path)
            frame_range = (
                (stage["anim_start"], stage["anim_end"])
                if "anim_start" in stage and "anim_end" in stage
                else None
            )
            baked = UsdUtils.bake_transform_caches(imported, frame_range, clean=clean)
        except Exception as e:  # noqa: BLE001
            self.logger.warning(
                f"Transform-cache bake failed ({e}); animation still streams from {usd_path}."
            )
            return 0
        if baked:
            self.logger.info(
                f"Baked USD transform caches to keys on {baked} object(s)."
            )
        streaming = [
            obj.name
            for obj in imported
            if any(
                getattr(mod, "type", "") == "MESH_SEQUENCE_CACHE"
                for mod in getattr(obj, "modifiers", ())
            )
        ]
        if streaming:
            moved = None
            if stream_home:
                try:
                    moved = self._rehome_stream(usd_path, stream_home)
                except OSError as e:
                    self.logger.warning(f"Could not copy the point stream: {e}")
            if moved:
                self.logger.info(
                    f"{len(streaming)} deforming object(s) stream their points from "
                    f"the project copy {stream_home} (e.g. {streaming[0]}): a "
                    "deformer neither exporter writes as a skin."
                )
            else:
                self.logger.warning(
                    f"{len(streaming)} deforming object(s) still stream their points "
                    f"from {usd_path} (e.g. {streaming[0]}) and lose that motion when "
                    "it is swept: a deformer neither exporter writes as a skin (a "
                    "skinned curve, a wire or lattice deformer)."
                )
        return baked

    @staticmethod
    def release_payload(payload_path: str) -> bool:
        """Remove the hand-off at *payload_path* (its file and everything written
        beside it under its name) now that the open scene has it; did it go?

        Called by the script the sending app launched, the one reader that knows
        when it is done (``ptk.TempArtifacts.reclaim``). Kept whole where the
        scene still opens a file of it: a USD that deforming objects stream
        their points from (:meth:`_own_usd_animation`). Mirror of mayatk's
        ``BlenderSceneImport.release_payload``."""
        import bpy

        read = [c.filepath for c in bpy.data.cache_files]
        read += [i.filepath for i in bpy.data.images if i.packed_file is None]
        return ptk.TempArtifacts.reclaim(
            payload_path, still_read=[bpy.path.abspath(path) for path in read if path]
        )

    @staticmethod
    def _rehome_stream(usd_path: str, target: str) -> int:
        """Copy the USD *usd_path* that cache files stream from to *target* and
        repoint them; return how many moved (0 = none streams from it, or it is
        not in temp: a user's own layer stays where it is)."""
        import bpy

        if not ptk.TempArtifacts.contains(usd_path):
            return 0
        key = os.path.normcase(os.path.realpath(usd_path))
        caches = [
            cache
            for cache in bpy.data.cache_files
            if cache.filepath
            and os.path.normcase(os.path.realpath(bpy.path.abspath(cache.filepath)))
            == key
        ]
        if not caches:
            return 0
        os.makedirs(os.path.dirname(target), exist_ok=True)
        # The same version already there (an import of it again) may be open
        # in this session: reuse it rather than write over it.
        src_stat = os.stat(usd_path)
        try:
            dst_stat = os.stat(target)
            same = (dst_stat.st_size, int(dst_stat.st_mtime)) == (
                src_stat.st_size,
                int(src_stat.st_mtime),
            )
        except OSError:
            same = False
        if not same:
            shutil.copy2(usd_path, target)
        for cache in caches:
            cache.filepath = target
        return len(caches)

    @staticmethod
    def _seal_bake_streams(stream_home: Optional[str]) -> int:
        """Ready a bake's point streams for its save: one read from
        *stream_home* (beside the bake, :meth:`_stream_home`) is written
        ``//``-relative -- it moves with the bake; return how many.

        Raises:
            RuntimeError: A stream is still read from temp (its copy into the
                project failed): a bake saved so would point at a file swept
                right after -- the bake fails instead.
        """
        import bpy

        home = os.path.normcase(os.path.realpath(stream_home)) if stream_home else None
        sealed, stranded = 0, []
        for cache in bpy.data.cache_files:
            if not cache.filepath or cache.users == 0:
                continue  # not saved: nothing in the bake reads it
            path = bpy.path.abspath(cache.filepath)
            if home and os.path.normcase(os.path.realpath(path)) == home:
                cache.filepath = "//" + os.path.basename(stream_home)
                sealed += 1
            elif ptk.TempArtifacts.contains(path):
                stranded.append(path)
        if stranded:
            raise RuntimeError(
                f"The bake still streams points from temp ({stranded[0]}): the "
                "copy into the project failed, and a bake saved so would lose "
                "that motion when the file is swept."
            )
        return sealed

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

    # Manifest section carrying the source scene's time setup (see the Maya-side
    # templates' ``scene_settings`` and ``EnvUtils.SCENE_SETTINGS_KEYS``).
    SCENE_SECTION = ptk.HandoffManifest.SCENE
    # Manifest section carrying each skinned mesh's skinning method (the FBX
    # template's ``skinning_methods``; a USD payload authors it per prim).
    #: Script options that belong to the conversion's cache IDENTITY only and must
    #: not reach the template: the capability hash names what the payload was
    #: planned against, and the template gets the capability itself from
    #: ``rig_mode``. Found by the production run: ``convert`` forwards every
    #: script option into ``render_script``, which refused the unknown keyword.
    _KEY_ONLY_OPTS = ("rig_capability",)
    SKINS_SECTION = ptk.HandoffManifest.SKINS
    #: The rig-transfer section (``graph`` / ``plan`` / ``coverage`` /
    #: ``verify_samples``), written by the Maya side under ``rig_mode="rig"``.
    RIG_SECTION = ptk.HandoffManifest.RIG
    # Manifest section carrying the joint hierarchy the Maya-side skin pre-pass
    # flattened away (the templates' ``_export_ready_skins``).
    BONES_SECTION = ptk.HandoffManifest.BONES
    # Manifest section naming the rig apparatus a bake left inert (the Maya-side
    # templates' ``_classify_rig_machinery``).
    MACHINERY_SECTION = ptk.HandoffManifest.MACHINERY

    def _apply_scene_data(
        self,
        manifest: Any,
        imported: List[Any],
        frame_offset: float = 0.0,
    ) -> "ptk.TransferContext":
        """Land the source scene's records from the manifest -- the ``shots``
        section and the generic ``records`` one -- in this scene
        (``DataNodes.receive_sections`` over ``pythontk.RecordTransfer``);
        return the crossing's context, whose notes name what arrived renamed,
        re-slotted or not at all.

        Neither carrier has a place for a shot or an emissive group's
        membership, so they cross as data. Names resolve against the IMPORTED
        objects only -- exact, or modulo Blender's ``.001`` clash suffix, the
        convention every by-name section here uses -- so a pre-existing object
        of the same name is never claimed. Ledger claims land on the imported
        fcurves, and only where a key still sits (the reducer may have taken
        it). Every time is shifted by *frame_offset*, as the visibility
        replay's are. A scene that already has shots or groups keeps them and
        gains these beside them. Mirror of mayatk's
        ``BlenderSceneImport._apply_scene_data``.

        Parameters:
            manifest: The ``ptk.HandoffManifest`` (or its payload's path).
            imported: What the import created.
            frame_offset: The importer's frame shift.
        """
        from blendertk.node_utils.data_nodes import DataNodes

        manifest = ptk.HandoffManifest.of(manifest)
        by_name: Dict[str, Any] = {}
        by_short: Dict[str, List[str]] = {}
        for obj in imported:
            try:
                name = obj.name
            except ReferenceError:
                continue  # replaced by a later step (a light's placeholder empty)
            by_name[name] = obj
            by_short.setdefault(CoreUtils.strip_dup_suffix(name), []).append(name)

        def resolve(want: str) -> Optional[str]:
            if want in by_name:
                return want
            hits = by_short.get(want) or []
            return hits[0] if len(hits) == 1 else None

        def converted(name: str) -> bool:
            # Both importers apply the Y-up -> Z-up crossing to root objects
            # only; a child keeps its parent-space channels (measured on both
            # routes -- see ``ShotTransfer.UP_AXIS_SWAP``).
            obj = by_name.get(name)
            return obj is not None and getattr(obj, "parent", None) is None

        payload = manifest.payload_path or ""
        ctx = DataNodes.receive_sections(
            manifest,
            resolve=resolve,
            source=os.path.basename(payload),
            frame_offset=frame_offset,
            converted=converted,
        )
        self.logger.info(
            "Landed the source scene's data"
            + (f" ({len(ctx.notes)} note(s) above)." if ctx.notes else ".")
        )
        return ctx

    def _apply_skinning_methods(
        self, payload_path: str, manifest: Mapping[str, Any], imported: List[Any]
    ) -> int:
        """Give each imported skinned mesh the skinning method its Maya skinCluster
        used: a dual-quaternion skin gets its Armature modifier's Preserve Volume
        (Blender's own dual-quaternion skinning), a classic one stays linear.
        Returns the number of modifiers switched.

        Both importers bind a skin and deform it linearly regardless of what the
        file says. A USD payload authors the method per prim
        (``ptk.UsdLayers.skinning_methods``, keyed by prim path -- exact even under
        duplicate leaf names); FBX has no readable form, so the Maya-side template
        records it in the manifest's ``skins`` section by mesh name (the FBX
        sections' convention), tolerant of Blender's rename-on-collision suffix
        like the other name-keyed sections. Measured on the production wire looms:
        Maya's viewport (dual quaternion) differs from a linear skin of the same
        rig by up to 4.9 cm at peak bend.
        """
        if os.path.splitext(payload_path)[1].lower() in USD_EXTENSIONS:
            from blendertk.env_utils.usd import UsdUtils

            methods = ptk.UsdLayers.skinning_methods(payload_path)
            # A mesh whose object has children states its own a prim below it.
            for path, data in ptk.UsdObjects.pairs(payload_path, hidden=True).items():
                if data in methods:
                    methods[path] = methods.pop(data)
            key = UsdUtils.prim_path
        else:
            methods = manifest.get(self.SKINS_SECTION) or {}
            key = lambda obj: obj.name  # noqa: E731
        if not methods:
            return 0
        switched = 0
        for obj in imported:
            armature_mods = [
                mod
                for mod in getattr(obj, "modifiers", ())
                if getattr(mod, "type", "") == "ARMATURE"
            ]
            if not armature_mods:
                continue
            name = key(obj)
            method = methods.get(name) or methods.get(CoreUtils.strip_dup_suffix(name))
            if method is None:
                continue
            dual = method == "dualQuaternion"
            for mod in armature_mods:
                if mod.use_deform_preserve_volume != dual:
                    mod.use_deform_preserve_volume = dual
                    switched += 1
        if switched:
            self.logger.info(
                f"Matched the skinning method on {switched} armature modifier(s)."
            )
        return switched

    def _apply_bone_lengths(
        self, manifest: Mapping[str, Any], imported: List[Any]
    ) -> int:
        """Size each imported armature's bones from the manifest's ``bones`` section
        -- the joint hierarchy the Maya-side skin pre-pass flattened away. Returns
        the number of bones resized.

        Neither carrier stores a bone length, so both importers infer one: a bone
        gets the mean distance to its CHILDREN, and a childless one falls back to
        its parent's. That inference is what the flatten breaks. Every influence
        of a skin has to share one root joint for the skin to survive the trip,
        and a flat one keeps the joint transforms exact where a chain's would
        shear (measured on a production loom: 16.2 cm of drift by the end of a
        24-joint chain) -- but it leaves every influence a childless sibling, so
        the root is drawn at the skeleton's SPREAD and every other bone at a
        fraction of it. Measured on the same looms: 2.49 m and 0.62 m bones on
        joints sitting 0.89 cm apart, a skeleton the size of the room.

        So the lengths are re-derived here from the recorded hierarchy, applying
        the importers' own rule to it: the mean distance to a joint's original
        children, else its original parent's length, else (the synthetic root, an
        anchor joint that had no neighbours) the mean of the rest. Only the tail
        moves -- :meth:`RigUtils.set_bone_lengths` is deformation-invariant, so
        this cannot disturb what the exactness bought. Bones match by name,
        tolerant of Blender's rename-on-collision suffix like the other
        name-keyed sections, and of a namespace: FBX keeps the colon in the bone
        name (``ns:jnt``) where USD rewrites it (``ns_jnt``).
        """
        section: Dict[str, str] = manifest.get(self.BONES_SECTION) or {}
        if not section:
            return 0
        from blendertk.rig_utils._rig_utils import RigUtils

        # A referenced rig's joints are namespaced. The carriers disagree on the
        # colon -- FBX keeps it in the bone name, USD rewrites it -- so both
        # sides fold it to the underscore; a Maya joint name holds no other.
        def key(name: str) -> str:
            return CoreUtils.strip_dup_suffix(name).replace(":", "_")

        parents = {key(child): key(parent) for child, parent in section.items()}
        children: Dict[str, List[str]] = {}
        for child, parent in parents.items():
            children.setdefault(parent, []).append(child)

        resized = 0
        for arm in [o for o in imported if getattr(o, "type", "") == "ARMATURE"]:
            by_name: Dict[str, Any] = {}
            for bone in arm.data.bones:
                by_name.setdefault(key(bone.name), bone)
            lengths: Dict[str, float] = {}
            for short, bone in by_name.items():
                kids = [by_name[c] for c in children.get(short, ()) if c in by_name]
                if not kids:
                    continue
                mean = sum(
                    (kid.head_local - bone.head_local).length for kid in kids
                ) / len(kids)
                # A coincident child measures nothing; leave the bone to the
                # fallback rather than collapsing it (Blender deletes a
                # zero-length bone on leaving edit mode).
                if mean > 0.0:
                    lengths[bone.name] = mean
            # A joint with no children of its own takes its parent's bone length,
            # which is the rule the importer would have applied to the chain.
            for short, bone in by_name.items():
                if bone.name in lengths:
                    continue
                parent = by_name.get(parents.get(short, ""))
                if parent is not None and parent.name in lengths:
                    lengths[bone.name] = lengths[parent.name]
            sized = list(lengths.values())
            if sized:
                fallback = sum(sized) / len(sized)
                for bone in arm.data.bones:
                    lengths.setdefault(bone.name, fallback)
            resized += RigUtils.set_bone_lengths(arm, lengths)
        if resized:
            self.logger.info(
                f"Sized {resized} bone(s) from the recorded joint hierarchy."
            )
        return resized

    @staticmethod
    def _armature_users(objects: Sequence[Any]) -> Dict[str, List[Any]]:
        """``{armature name: [objects it deforms]}`` over *objects*.

        Two steps ask this of every object in a production pull -- which meshes a
        skeleton anchors (root placement) and whether an armature is load-bearing
        at all (the machinery strip) -- so the walk lives in one place. The caller
        narrows what it passes; this filters nothing.
        """
        users: Dict[str, List[Any]] = {}
        for obj in objects:
            for mod in getattr(obj, "modifiers", None) or ():
                if getattr(mod, "type", "") != "ARMATURE":
                    continue
                name = getattr(getattr(mod, "object", None), "name", None)
                if name:
                    users.setdefault(name, []).append(obj)
        return users

    def _place_skeleton_roots(self, imported: List[Any]) -> int:
        """Move each flattened skeleton's synthetic ROOT bone to the centre of the
        bones it anchors. Returns how many were moved.

        The Maya-side flatten parents every influence under one new root joint, which
        is what makes the skin exportable at all. That joint influences NOTHING, and
        mayaUsd derives a skeleton's ``bindTransforms`` from the skinCluster's
        ``bindPreMatrix`` -- so a joint with no bind goes out as IDENTITY and its bone
        arrives at the WORLD ORIGIN, reading as a stray joint metres from its own skin
        (2.5 m on a production module).

        It is fixed HERE, not by giving the joint a bind Maya-side, and the difference
        is measured: adding it to each skinCluster as a zero-weight influence is exactly
        deformation-neutral in Maya (0.000000 cm across 7 production looms) but makes
        mayaUsd write a skeleton whose joint list no longer matches the mesh's -- the
        zero-weight joint is pruned from the mesh's ``skel:joints`` but kept in the
        skeleton's -- and the pulled scene missed Maya by 380 mm. A bone nothing is
        weighted to has no effect on any deform, so placing it on THIS side cannot
        change the result; that is the whole reason to do it here. The weight check
        below is what keeps that guarantee honest.
        """
        from mathutils import Vector
        from blendertk.rig_utils._rig_utils import RigUtils

        # Armature name -> the MESHES it deforms, gathered ONCE: a production pull
        # carries ~50 armatures and thousands of objects, and this is the only
        # question asked of each of them.
        deformed = self._armature_users(
            [o for o in imported if getattr(o, "type", "") == "MESH"]
        )

        moved = 0
        for arm in [o for o in imported if getattr(o, "type", "") == "ARMATURE"]:
            skins = deformed.get(arm.name) or []
            if not skins:
                continue  # deforms nothing: not a skin's skeleton
            bones = list(arm.data.bones)
            # By NAME throughout: bpy hands out a FRESH RNA wrapper on every access,
            # so `bone.parent is root` is False even for the real parent -- the guard
            # below silently passes if you compare by identity.
            roots = [b for b in bones if b.parent is None]
            if len(roots) != 1 or len(bones) < 2:
                continue
            root = roots[0]
            others = [b for b in bones if b.name != root.name]
            # The flatten's signature: ONE root, every other bone a DIRECT child of
            # it. An authored chain (a rig's proxy joints arrive as a 27-bone
            # armature) is single-rooted and unweighted too, and must keep the shape
            # its author gave it.
            if any(b.parent.name != root.name for b in others):
                continue
            # Only ever move a bone NOTHING deforms from. A vertex group carrying the
            # name is enough to disqualify it -- weights may be zero today and not
            # tomorrow, and this edit must never be able to move a skin.
            if any(root.name in o.vertex_groups for o in skins):
                continue
            centre = sum((b.head_local for b in others), Vector()) / len(others)
            moved += RigUtils.set_bone_heads(arm, {root.name: centre})
        if moved:
            self.logger.info(
                f"Placed {moved} skeleton root bone(s) with the skin they anchor."
            )
        return moved

    _SCENE_FRAME_KEYS = (
        "frame_start",
        "frame_end",
        "anim_start",
        "anim_end",
        "frame_current",
    )

    def _apply_scene_manifest(
        self,
        manifest: Any = None,
        intermediate: Optional[str] = None,
        frame_offset: float = 0.0,
    ) -> Dict[str, Any]:
        """Adopt the source scene's time setup: the manifest's ``scene`` section,
        else what *intermediate* itself carries (``FbxUtils.scene_settings`` /
        ``UsdUtils.scene_settings`` — a raw ``.fbx`` row or a hand-fed USD has
        no manifest, and the formats do embed the fps and an animation span).
        Applied through ``EnvUtils.apply_scene_settings``; returns the record
        applied (``{}`` when nothing was found).

        Measured before this existed: the USD route dropped the fps (30 → 24,
        Blender's USD importer never reads ``timeCodesPerSecond``) and the FBX
        route dropped the range (1-250, the importer ignores ``TimeSpan``) — a
        Maya scene opened in Blender never kept its clock.

        *frame_offset* shifts every frame key (FBX route: the importer's
        ``anim_offset``, so the ranges track the curves it already shifted).
        Best-effort by contract — a bad record must never cost the import.
        """
        section = ptk.HandoffManifest.of(manifest).get(self.SCENE_SECTION)
        settings: Dict[str, Any] = dict(section) if isinstance(section, dict) else {}
        if not settings and intermediate and os.path.isfile(intermediate):
            ext = os.path.splitext(intermediate)[1].lower()
            try:
                if ext == ".fbx":
                    from blendertk.env_utils.fbx_utils import FbxUtils

                    settings = FbxUtils.scene_settings(intermediate)
                elif ext in USD_EXTENSIONS:
                    from blendertk.env_utils.usd import UsdUtils

                    settings = UsdUtils.scene_settings(intermediate)
            except Exception as e:  # noqa: BLE001 — a record, never a failed import
                self.logger.warning(
                    f"Could not read scene settings from {intermediate}: {e}"
                )
        if not settings:
            return {}
        if frame_offset:
            for key in self._SCENE_FRAME_KEYS:
                if settings.get(key) is not None:
                    settings[key] = float(settings[key]) + frame_offset
        try:
            from blendertk.env_utils._env_utils import EnvUtils

            applied = EnvUtils.apply_scene_settings(settings)
        except Exception as e:  # noqa: BLE001
            self.logger.warning(f"Scene settings not applied ({e}); skipped.")
            return {}
        self.logger.info(
            "Adopted scene settings: "
            + ", ".join(f"{k}={settings[k]}" for k in applied if k in settings)
        )
        return settings

    @staticmethod
    def _tag_maya_node_types(manifest: Any, imported: List[Any]) -> int:
        """Stamp ``maya_node_type`` custom props from the manifest's ``transforms``
        and give each Empty its Maya node type's LOOK.

        Maya groups (shapeless transforms) and locators travel as identical FBX
        nulls and arrive as look-alike Empties; the conversion records
        which was which (``scene_node_types`` in the conversion template). The
        custom property persists in the .blend, so the send direction's
        ``empties`` manifest can restore each one as the CORRECT Maya node
        type instead of guessing from the children heuristic, and blendertk
        reads it as the node type (``NodeUtils.get_maya_node_type``). The
        stamp and the look come from ``NodeUtils.set_maya_node_type``: a
        ``group`` is shrunk to Maya's invisible group transform instead of a
        full-size axes cross; a ``locator`` keeps the importer's display,
        since Maya draws those. Returns the number of Empties tagged. mayatk's
        Maya->Blender send reaches this through :meth:`import_payload`.
        """
        types = ptk.HandoffManifest.of(manifest).get(ptk.HandoffManifest.TRANSFORMS)
        if not types:
            return 0
        tagged = 0
        for obj in imported:
            if getattr(obj, "type", None) != "EMPTY":
                continue
            # Tolerate Blender's rename-on-collision suffix ("grp1.001").
            node_type = types.get(obj.name) or types.get(
                CoreUtils.strip_dup_suffix(obj.name)
            )
            if node_type:
                tagged += len(NodeUtils.set_maya_node_type(obj, str(node_type)))
        return tagged

    @classmethod
    def build_lights(
        cls, manifest: Any, objects: Sequence[Any]
    ) -> Tuple[List[Any], List[str]]:
        """Build the manifest's ``lights`` on the nodes that arrived, each light once.

        Each statement (``ptk.LightTransfer``) meets the node that arrived on its
        path -- the object names root to node, Blender's ``.NNN`` collision suffix
        stripped -- and ``btk.LightStatements.build`` makes that node the light,
        whatever the importer made of it: on the FBX route the null the carrier
        placed (Blender 5.1's FBX importer aborts on any light, so Maya sends a
        null), on the USD route the importer's own light (its energy 4 to 10,000
        times off, measured) or an Xform it left empty (an ``aiAreaLight``).

        Where the carrier lost the node's rotation (the FBX route), the entry's
        ``aim`` and ``right`` turn the node first, at unit scale (the plate size
        carries the size), its children kept where they stand. A ``hidden`` entry
        is built hidden in the viewport and the render: it contributes nothing,
        and a bake that skips it renders the same.

        Lives beside the other sections' appliers: both the bake round trip and the
        plain import need it, and the bake template calls it on what it imported.

        Parameters:
            manifest: A ``ptk.HandoffManifest``, its mapping, or the path of the
                payload that carries it.
            objects: The objects the import created.

        Returns:
            tuple: ``(lights, notices)``: the light objects built, and a notice
            naming each statement not built (its node did not arrive, or the build
            refused it), each light that arrived with no statement, and what each
            build reported.
        """
        import bpy

        from blendertk.light_utils.light_statements import LightStatements

        transfer = ptk.LightTransfer
        entries, notices = transfer.read(ptk.HandoffManifest.of(manifest))
        live = []
        for obj in objects:
            try:
                obj.name
            except ReferenceError:
                continue
            live.append(obj)
        # Keyed by name, unique in a file, so a notice names the object.
        arrived = {obj.name: cls._arrived_path(obj) for obj in live}
        lights = [obj.name for obj in live if obj.type == "LIGHT"]
        if not entries and not lights:
            return [], notices
        match = transfer.match(entries, arrived, lights)
        notices += match.notices
        built = []
        for name, entry in match.pairs:
            node = bpy.data.objects[name]
            if entry.get(transfer.AIM):
                cls._aim_light(node, entry)
            light, said = LightStatements.build(node, entry[transfer.LIGHT])
            notices += said
            if light.type != "LIGHT":
                continue  # not built: the build said why
            if entry.get(transfer.HIDDEN):
                light.hide_viewport = light.hide_render = True
            built.append(light)
        return built, notices

    @staticmethod
    def _arrived_path(obj) -> List[str]:
        """*obj*'s path as a manifest entry spells it: root to node, each name
        without Blender's ``.NNN`` collision suffix (the importer's rename)."""
        names = []
        while obj is not None:
            names.append(CoreUtils.strip_dup_suffix(obj.name))
            obj = obj.parent
        return names[::-1]

    @staticmethod
    def _aim_light(node, entry: Dict[str, Any]) -> None:
        """Turn *node* so its -Z runs down the entry's ``aim`` and its X along
        its ``right`` (the sender's world axes, ``axis_up`` up), at unit scale,
        its children kept where they stand.

        The FBX route places a light's null but not its turn: Maya's exporter
        reconciles a light's axis on the way out (measured: a spot aimed straight
        down arrived aiming sideways). With no ``right`` the node keeps its own
        roll, turned only as far as the aim needs. The node's scale is dropped:
        Blender scales an area plate by its object's scale, and the build sets
        the plate from the statement's world size.
        """
        from mathutils import Matrix, Vector

        from blendertk.xform_utils.matrices import Matrices

        transfer = ptk.LightTransfer
        y_up = str(entry.get(transfer.AXIS_UP, "Z")).upper() == "Y"

        def here(v):
            # Blender is Z-up: a Y-up sender's (x, y, z) is (x, -z, y) here.
            return Vector((v[0], -v[2], v[1]) if y_up else v)

        aim = here(entry[transfer.AIM])
        if aim.length <= 1e-9:
            return
        world = Matrices.authored_world(node)
        location, rotation, _scale = world.decompose()
        right = entry.get(transfer.RIGHT)
        if right and here(right).cross(aim).length > 1e-6:
            z = -aim.normalized()
            x = here(right)
            x = (x - z * x.dot(z)).normalized()
            basis = Matrix((x, z.cross(x), z)).transposed()
        else:
            current = rotation @ Vector((0.0, 0.0, -1.0))
            basis = (current.rotation_difference(aim) @ rotation).to_matrix()
        target = Matrix.Translation(location) @ basis.to_4x4()
        children = [(child, Matrices.authored_world(child)) for child in node.children]
        if node.parent is not None:
            space = Matrices.authored_world(node.parent) @ node.matrix_parent_inverse
        else:
            space = Matrix.Identity(4)
        node.matrix_basis = space.inverted_safe() @ target
        for child, child_world in children:
            child.matrix_basis = (
                target @ child.matrix_parent_inverse
            ).inverted_safe() @ child_world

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
        import math

        from blendertk.light_utils._light_utils import LightUtils

        if hdri:
            return {
                "description": LightUtils.set_world_environment(
                    hdri=hdri, strength=strength
                ),
                "hdri": os.path.basename(hdri),
                "sky_dome": "",
            }
        world = ptk.HandoffManifest.of(manifest).get(ptk.HandoffManifest.WORLD)
        if not world:
            return {
                "description": LightUtils.set_world_environment(strength=strength),
                "hdri": "",
                "sky_dome": "",
            }
        x, y, z = world.get("center") or (1.0, 0.0, 0.0)
        if str(world.get("axis_up", "Z")).upper() == "Y":
            y = -z  # Y-up (x, y, z) -> Z-up (x, -z, y)
        image = world.get("hdri") or None
        description = LightUtils.set_world_environment(
            hdri=image,
            strength=float(world.get("strength", 1.0)),
            color=world.get("color"),
            rotation=-math.degrees(math.atan2(y, x)),
        )
        name = world.get("name") or "sky dome"
        return {
            "description": description,
            "hdri": "",
            "sky_dome": f"{name} ({os.path.basename(image)})" if image else name,
        }

    def _apply_instance_manifest(self, manifest: Any, imported: List[Any]) -> int:
        """Rebuild Blender-native linked duplicates from Maya's instance sets.

        The USD export flattens instances -- that is what keeps materials intact
        (mayaUsd's instance path writes none) and what keeps every object
        editable. But flattening alone would hand Blender N independent meshes
        and wreck the scene's memory profile, so the *relationship* travels in
        the conversion's manifest and is replayed here: every transform that shared
        a shape in Maya is pointed at ONE mesh datablock, which is exactly
        Blender's linked-duplicate model (edit one, all follow).

        Per-object materials survive the sharing. Maya allows a different shader
        per instance, and Blender expresses that with an OBJECT-linked material
        slot; the group only stays DATA-linked when every member agreed, so the
        common case keeps the simpler wiring.

        The conversion records SANITIZED PRIM PATHS -- mayaUSDExport rewrites
        names the prim grammar forbids (probe-verified: ``ref:nsCube`` ->
        ``ref_nsCube``) -- and the matcher resolves each path against the
        imported objects' parent chains with Blender's ``.001`` collision
        suffixes stripped (a ``.NNN`` suffix can ONLY be a collision rename;
        prim names cannot contain dots). Prim paths are unique, so duplicate
        LEAF names (``/g1/wheel`` vs ``/g2/wheel``) stay unambiguous even after
        the importer renames one.

        GUARANTEED-OR-FAIL: any member the import can't account for raises.
        A partially-shared scene renders correctly and only betrays itself when
        an artist edits one duplicate and its siblings don't follow, so the
        conversion must fail loudly instead (callers roll the import back).

        Returns the number of objects re-linked.
        """
        manifest = ptk.HandoffManifest.of(manifest)
        # The SPELLING is the whole gate. `version` names the schema and says
        # nothing about how a group's members are written; a Maya producer spells
        # them as DAG paths, a Blender one as names, and replaying one as the
        # other silently matches nothing -- which is a flat scene that betrays
        # itself only when an artist edits one "instance".
        if manifest.format != manifest.FORMAT_PATHS:
            raise RuntimeError(
                f"The instance section spells its members {manifest.format!r}; this "
                f"replay reads {manifest.FORMAT_PATHS!r}. A manifest "
                "spelled any other way was written for the other direction "
                "of the hand-off and cannot be replayed here; re-pull this "
                "scene."
            )
        groups = manifest.get(manifest.INSTANCES) or []
        if not groups:
            return 0

        from blendertk.env_utils.usd import UsdUtils

        by_path: Dict[str, Any] = {}
        ambiguous: set = set()
        for o in imported:
            if getattr(o, "type", None) != "MESH":
                continue
            path = UsdUtils.prim_path(o)
            if path in by_path:
                ambiguous.add(path)
            else:
                by_path[path] = o

        wanted = [p for group in groups for p in group]
        problems = sorted({p for p in wanted if p in ambiguous})
        if problems:
            raise RuntimeError(
                "Instance paths are ambiguous in the import: "
                + ", ".join(problems)
            )
        problems = sorted({p for p in wanted if p not in by_path})
        if problems:
            raise RuntimeError(
                "Instance paths not found in the import: " + ", ".join(problems)
            )

        relinked = 0
        orphaned = []
        for group in groups:
            if len(group) < 2:
                raise RuntimeError(
                    f"Malformed instance group (needs >= 2 members): {group}"
                )
            objs = [by_path[p] for p in group]
            master, rest = objs[0], objs[1:]
            # Snapshot every member's material PER FACE before its data is swapped:
            # the face -> slot map lives on the MESH, so the swap hands a follower
            # the master's map. Comparing slot lists instead left a whole-Red
            # follower beside a Wood + Metal master half Red, half Metal, and one
            # with the two materials swapped took the master's split (measured).
            per_face = [self._face_materials(o) for o in objs]
            changed = False
            for obj in rest:
                if obj.data is master.data:
                    continue
                previous = obj.data
                obj.data = master.data
                orphaned.append(previous)
                relinked += 1
                changed = True
            if changed:
                self._share_face_materials(objs, per_face)
        # Drop the meshes the re-link displaced. Blender would not save a
        # 0-user datablock anyway, but leaving them costs the running session
        # the very memory the sharing exists to reclaim -- and the memory
        # profile is the whole point of instancing in a production scene.
        # Guarded on users_count so a datablock something else picked up
        # (a group whose members overlap) is never removed out from under it.
        import bpy

        purged = 0
        for mesh in orphaned:
            try:
                if mesh.users == 0:
                    bpy.data.meshes.remove(mesh)
                    purged += 1
            except (ReferenceError, RuntimeError):
                continue  # already gone; nothing to reclaim
        if relinked:
            self.logger.info(
                f"Instances rebuilt: {relinked} object(s) re-linked across "
                f"{len(groups)} Maya instance set(s); {purged} displaced mesh(es) freed."
            )
        return relinked

    @staticmethod
    def _face_materials(obj: Any) -> List[Any]:
        """*obj*'s material per face as it renders (an OBJECT-linked slot included)."""
        slots = [s.material for s in obj.material_slots]
        if not slots:
            return [None] * len(obj.data.polygons)
        last = len(slots) - 1
        return [slots[min(p.material_index, last)] for p in obj.data.polygons]

    @staticmethod
    def _share_face_materials(objs: List[Any], per_face: List[List[Any]]) -> None:
        """Dress linked duplicates so each renders its own *per_face* materials.

        *objs* share ``objs[0].data``; *per_face* is each one's
        :meth:`_face_materials` from before the share. Blender keeps the face ->
        slot map on the MESH and lets an object override only a slot's material
        (``link = "OBJECT"``, Blender's per-instance shader), so every slot has to
        cover faces each member shades alike. When one does not -- a member split
        differently from the master -- the shared mesh's slots are refined to the
        members' common partition first. The master renders as it did, a member
        that agrees keeps DATA linkage, and a face a member left without a
        material keeps the master's (topology that does not match keeps all of
        the master's).
        """
        mesh = objs[0].data
        base = per_face[0]
        count = len(mesh.polygons)
        rows = [base] + [
            [m if m is not None else b for m, b in zip(row, base)]
            if len(row) == count
            else base
            for row in per_face[1:]
        ]
        keys = list(zip(*rows))  # per face: every member's material
        if not any(m is not None for key in keys for m in key):
            return  # nothing anyone shades
        last = max(len(mesh.materials) - 1, 0)
        covers: Dict[int, set] = {}
        for poly, key in zip(mesh.polygons, keys):
            covers.setdefault(min(poly.material_index, last), set()).add(key)
        if not mesh.materials or any(len(k) > 1 for k in covers.values()):
            layout = list(dict.fromkeys(keys))
            mesh.materials.clear()
            for key in layout:
                mesh.materials.append(key[0])
            slot_of = {key: i for i, key in enumerate(layout)}
            for poly, key in zip(mesh.polygons, keys):
                poly.material_index = slot_of[key]
            slot_keys = layout
        else:
            slot_keys = [
                next(iter(covers[i])) if i in covers else None
                for i in range(len(mesh.materials))
            ]
        for j, obj in enumerate(objs):
            for i, (slot, key) in enumerate(zip(obj.material_slots, slot_keys)):
                if key is None:
                    continue  # a slot no face uses
                if key[j] == mesh.materials[i]:
                    if slot.link != "DATA":
                        slot.link = "DATA"
                    continue
                slot.link = "OBJECT"
                slot.material = key[j]

    def _rollback_import(self, imported: List[Any]) -> None:
        """Remove *imported* objects and the mesh data only they used.

        The failed-replay path must leave the scene as it was -- a
        half-imported scene that LOOKS correct is the outcome the
        guaranteed-or-fail contract exists to prevent. Non-mesh datablocks
        (materials the import created, lights, cameras) are left to Blender's
        0-user reclaim on save; meshes are purged eagerly because the memory
        profile is the point of the instancing work.
        """
        import bpy

        data_blocks = {o.data for o in imported if getattr(o, "data", None)}
        for o in imported:
            try:
                bpy.data.objects.remove(o, do_unlink=True)
            except (ReferenceError, RuntimeError):
                continue  # already gone
        for block in data_blocks:
            try:
                if isinstance(block, bpy.types.Mesh) and block.users == 0:
                    bpy.data.meshes.remove(block)
            except (ReferenceError, RuntimeError):
                continue

    #: Object types the machinery strip refuses to remove whatever the manifest
    #: says. The producer already proved nothing content sits under a node it
    #: named; this is the net under that proof, so a short-name collision costs
    #: an un-stripped Empty instead of a mesh.
    MACHINERY_NEVER = (
        "MESH",
        "CAMERA",
        "LIGHT",
        "SURFACE",
        "META",
        "VOLUME",
        "FONT",
        "LATTICE",
        "SPEAKER",
        "POINTCLOUD",
        "GPENCIL",
        "GREASEPENCIL",
    )

    def _strip_rig_machinery(
        self, manifest: Mapping[str, Any], imported: List[Any]
    ) -> List[Any]:
        """Drop the rig apparatus the bake left inert (manifest ``machinery``).

        A carrier ships every DAG node as an object, so a rig that could not
        travel arrives twice over: its motion, as keys on whatever renders, and
        the whole apparatus that used to produce it -- constraint nodes, IK
        handles, control curves, up-vector locators, the groups holding only
        those, and joints nothing is skinned to. Here it drives nothing; it just
        selects, draws and fills the outliner. On the production module that is
        ~1100 objects of the 2643 delivered, and it arrives identically in BAKE
        mode, because baking never removed it.

        The producer NAMES it -- deleting at the source would delete the motion
        the export was about to record -- and this drops it once the payload is
        in. What is Blender's here is only the facts: which objects arrived, what
        hangs under each, and which are load-bearing (anything renderable, an
        armature something is skinned to, and anything a rebuilt rig drives,
        POSE BONES included -- a rig builds onto a bone while the section names,
        and this deletes, the armature OBJECT around it). Which of them may go is
        ``ptk.RigMachinery.select``, the same rule that named them.

        A Maya name longer than Blender's 63-character object-name limit arrives
        truncated and matches nothing, so that apparatus stays -- the old
        behaviour, not a loss (0 of 924 on the production module; the longest
        is 57).

        Returns:
            list: *imported* without the removed objects.
        """
        import bpy

        section = manifest.get(self.MACHINERY_SECTION) if manifest else None
        if not isinstance(section, Mapping) or not section:
            return imported
        # Load-bearing, whatever the section calls it.
        protected = set(self._armature_users(bpy.data.objects))
        for obj in bpy.data.objects:
            if obj.type in self.MACHINERY_NEVER:
                protected.add(obj.name)
            pose = getattr(obj, "pose", None)
            holders = [obj] + list(getattr(pose, "bones", ()) or ())
            for holder in holders:
                for con in getattr(holder, "constraints", ()) or ():
                    protected.add(obj.name)
                    target = getattr(con, "target", None)
                    if target is not None:
                        protected.add(target.name)
        subtrees = {}
        for obj in imported:
            try:
                subtrees[obj.name] = [obj.name] + [
                    child.name
                    for child in (getattr(obj, "children_recursive", ()) or ())
                ]
            except ReferenceError:
                continue
        doomed, refused = ptk.RigMachinery.select(
            section,
            subtrees,
            protected=protected,
            # A MAYA producer wrote these paths; the return leg's consumer, whose
            # producer is Blender, passes "/". Guessing matches nothing at all.
            separator="|",
        )
        if not doomed:
            return imported
        removed, failed = 0, 0
        # Order does not matter: removing a parent orphans children that are
        # themselves on the list, and an orphan's transform is read by nobody.
        for name in sorted(doomed):
            obj = bpy.data.objects.get(name)
            if obj is None:
                continue
            try:
                bpy.data.objects.remove(obj, do_unlink=True)
                removed += 1
            except (ReferenceError, RuntimeError):
                failed += 1
        self.logger.info(
            f"Removed {removed} object(s) of the baked rig's apparatus "
            f"(by kind: {ptk.RigMachinery.tally(doomed)}); their motion is "
            "already keyed on what renders."
        )
        if refused:
            self.logger.warning(
                f"Kept {len(refused)} object(s) the manifest called rig "
                "apparatus: something renderable, skinned or rig-driven sits "
                f"under them ({', '.join(refused[:4])})."
            )
        if failed:
            self.logger.warning(f"{failed} rig-apparatus object(s) refused removal.")
        live = []
        for obj in imported:
            try:
                if obj.name not in doomed:
                    live.append(obj)
            except ReferenceError:
                continue
        return live

    def _strip_materials_scope(self, imported: List[Any], usd_path: str) -> List[Any]:
        """Drop the Empty Blender materializes for a pure-materials Scope prim
        (mayaUSDExport's ``mtl``) and return the surviving imported objects.

        PRIM-PATH KEYED, never name-keyed: only a ``Scope`` prim whose whole
        subtree is material machinery qualifies, so a user object that happens
        to be named ``mtl`` (not in *imported*), or a real Xform/Mesh prim named
        ``mtl``, is untouched. Any depth: a whole-scene export puts the scope at
        the root, a selection export (the send direction) nests it under the
        first exported root. Each candidate Empty is matched by its own prim
        path -- the parent chain with Blender's ``.001`` collision suffixes
        stripped, since the Empty may arrive renamed when the open scene already
        holds that name.

        Cosmetic by contract: any failure logs and keeps everything --
        structural fidelity is the replay's job, not this sweep's.
        """
        from blendertk.env_utils.usd import UsdUtils

        try:
            from pxr import Usd

            stage = Usd.Stage.Open(usd_path)
        except Exception as e:  # noqa: BLE001 -- cosmetic; never fail the import
            self.logger.warning(f"Materials-scope strip skipped ({e}).")
            return imported
        if not stage:
            return imported
        material_types = {"Scope", "Material", "Shader", "NodeGraph"}
        scope_paths = set()
        for prim in Usd.PrimRange(stage.GetPseudoRoot()):
            if prim.GetTypeName() != "Scope":
                continue
            # An EMPTY scope qualifies too: a scene with only default shading
            # still gets an ``mtl`` Scope from mayaUSDExport (measured), and
            # nothing under it is ever user data.
            descendants = list(Usd.PrimRange(prim))[1:]
            if all(p.GetTypeName() in material_types for p in descendants):
                scope_paths.add(str(prim.GetPath()))
        if not scope_paths:
            return imported

        import bpy

        kept, removed = [], 0
        for o in imported:
            if (
                getattr(o, "type", None) == "EMPTY"
                and not o.children
                and UsdUtils.prim_path(o) in scope_paths
            ):
                try:
                    bpy.data.objects.remove(o, do_unlink=True)
                    removed += 1
                    continue
                except (ReferenceError, RuntimeError):
                    pass
            kept.append(o)
        if removed:
            self.logger.info(
                f"Removed {removed} materials-scope Empty(ies) "
                f"({', '.join(sorted(scope_paths))})."
            )
        return kept

    @staticmethod
    def _usd_material_key(name: str, mapping: Mapping[str, Any]) -> str:
        """The manifest's ``shading_groups`` key for an imported material *name*.

        Two spellings have to be undone before the lookup. Blender's own clash
        suffix (``wall_matSG.001``) is the ordinary one. The other is an upstream
        defect in Blender's USD importer: for a UV-map-specific binding it appends
        the primvar name, and it appends it again to the ALREADY-suffixed name for
        the next mesh, so one shading group arrives as ``<SG>``, ``<SG>_map1``,
        ``<SG>_map1_map1``, ``<SG>_map1_map1_map1``... Measured on a production
        module: 7 of 15 materials were such variants, one with 45 repetitions, and
        539 of 1505 meshes wore one -- unrebuilt, because none of them matched the
        manifest. A bare ``wm.usd_import`` reproduces it with nothing of ours
        running, and neither ``mtl_name_collision_mode`` helps (``MAKE_UNIQUE``
        gives 15 materials, ``REFERENCE_EXISTING`` 119).

        Trailing ``_<segment>`` groups are therefore stripped one at a time until
        the result is a key the manifest actually carries. That membership test is
        the whole guard: an over-strip cannot happen, because a name that trims to
        something the producer never wrote simply keeps its own. Everything the
        USD route legitimately imports IS in the mapping -- ``mayaUSDExport`` names
        every Material prim after a shading engine -- so what does not match is
        exactly the junk. Once they share a key, the merge below folds them onto
        one material, which is what it already does for a Maya material feeding
        several shading groups.
        """
        import re

        base = re.sub(r"\.\d+$", "", name)
        if base in mapping:
            return base
        trimmed = base.rstrip("_")
        while "_" in trimmed:
            trimmed = trimmed.rsplit("_", 1)[0]
            if trimmed in mapping:
                return trimmed
        return base

    def _rename_usd_materials(self, manifest: Any, imported: List[Any]) -> int:
        """Rename the imported materials from their SHADING GROUP to their shader,
        merging the per-shading-group duplicates of one Maya material.

        ``mayaUSDExport`` names a Material prim after the shading engine, so off
        a USD layer every Blender material arrives as ``wall_matSG`` -- and a Maya
        material feeding several shading groups (per-object splits, merged
        imports) arrives as one Blender material PER GROUP. The manifest's
        ``shading_groups`` section (``{prim-spelled SG: shader short name}``)
        gives each its real name back; the second and later groups of one shader
        are folded onto the first (every slot re-pointed, the duplicate removed),
        which is Blender's one-datablock model and the FBX route's ONE-per-source
        rule. Only materials on *imported* objects are touched; a name held by a
        material some scene object wears is left alone (logged), a leftover no
        object wears is purged out of the way. Returns the rename + merge count.
        """
        mapping = ptk.HandoffManifest.of(manifest).get(
            ptk.HandoffManifest.SHADING_GROUPS
        )
        if not mapping:
            return 0
        import bpy

        materials = {}
        for obj in imported:
            for slot in getattr(obj, "material_slots", []):
                if slot.material is not None:
                    materials[slot.material.name] = slot.material
        wants = {
            name: mapping.get(self._usd_material_key(name, mapping))
            for name in materials
        }
        # shader name -> the material that owns it now; one already bearing its
        # name owns it whatever its slot order, so its twins fold onto it.
        owners: Dict[str, Any] = {
            want: materials[name] for name, want in wants.items() if want == name
        }
        changed = 0
        for name, material in materials.items():
            want = wants[name]
            if not want or want == name:
                continue
            owner = owners.get(want)
            if owner is not None and owner is not material:
                # A second shading group of the same Maya material: fold it in.
                for obj in imported:
                    for slot in getattr(obj, "material_slots", []):
                        if slot.material is material:
                            slot.material = owner
                bpy.data.materials.remove(material)
                changed += 1
                continue
            taken = bpy.data.materials.get(want)
            if taken is not None and taken is not material:
                # A leftover no scene object wears (an earlier import's orphan --
                # deleted objects keep their mesh datablocks, and those keep the
                # material's user count up until the orphan purge) must not hold
                # the name; a material a scene object actually wears does.
                worn = any(
                    slot.material is taken
                    for obj in bpy.context.scene.objects
                    for slot in getattr(obj, "material_slots", [])
                )
                if not worn:
                    bpy.data.materials.remove(taken)
                else:
                    self.logger.info(
                        f"Material {name} keeps its shading-group name: {want} is "
                        "in use by another material."
                    )
                    continue
            material.name = want
            owners[want] = material
            changed += 1
        return changed

    def _apply_usd_materials(self, manifest: Any, imported: List[Any]) -> None:
        """The USD branch's material step: rename, then replay the texture manifest.

        Both halves are non-fatal -- the native USD materials already landed, so
        a bad manifest costs fidelity, never the import.
        """
        manifest = ptk.HandoffManifest.of(manifest)
        try:
            self._rename_usd_materials(manifest, imported)
        except Exception as e:  # noqa: BLE001
            self.logger.warning(
                f"Material rename from the manifest failed ({e}); skipped."
            )
        if not manifest.carries(manifest.MATERIALS):
            return
        try:
            # The USD already bound every object to its material by prim path;
            # the rebuild swaps materials by IDENTITY only. The FBX route's
            # whole-object fallback matches by short name, and a scene that
            # carries one leaf name under two hierarchies (a module beside
            # its hidden bake-source set, 2026-08-22) would land the wrong
            # set's textures on both.
            self._apply_texture_manifest(manifest, imported, object_fallback=False)
        except Exception as e:  # noqa: BLE001
            self.logger.warning(
                f"Texture-manifest rebuild failed ({e}); keeping the USD materials."
            )

    def _apply_texture_manifest(
        self,
        manifest: Any,
        imported: List[Any],
        object_fallback: bool = True,
        ambient_occlusion: bool = True,
    ) -> None:
        """Rebuild translated materials natively from the conversion's manifest.

        The FBX carries only the classic-model approximation (color / normal /
        emissive); the manifest carries each translated material as its source
        read it (a ``ptk.MaterialReading`` and what binds it,
        ``MaterialReading.entry``; an older manifest is refused whole):
        its maps, and the values its shader holds beside them (``props``),
        which are set on the rebuilt Principled BSDF wherever no map placed
        here feeds the socket (``MatManifest.set_values``). A material of
        values alone is rebuilt from them.
        Each map goes one of two ways (``MaterialReading.placement``). A map
        the Principled BSDF takes through nodes (``MatManifest.builds``) is
        built as stated, from its image where it lives (``MatManifest.wire``:
        the component read, an inversion), whatever its file is named: what
        else a name says of a file, which nothing states, is not read (a
        glTF's roughness and metal image is named ``ORM``, and its red is no
        occlusion). A file whose NAME tells a component its stated read hides
        (a game shader's metal input names its packed ``MSAO`` or
        ``Metallic_Smoothness`` whole) goes to the game-shader engine
        (:func:`blendertk.create_pbr_material`) by name, with what the engine
        makes of the rest of it; a stated map then takes its channel from it,
        an occlusion too. The entry's unstated ``files`` are
        classified by name, as a folder of textures is. An image that is not
        on disk is named all the same, where the source's material names it
        (said in one warning), so a person relinks the one path. What cannot be
        placed is logged by material: what the source's reader could not read, a
        file left unwired, a map the Principled BSDF has no input for. An entry
        that places nothing and states no value keeps its FBX material
        (logged); one whose images could not be placed is built from its
        values, and warned of by name. Per-entry failures degrade, never
        abort the import.

        *object_fallback*: when no slot carries the entry's material, assign it
        whole-object to the entry's ``objects`` by SHORT name -- the FBX
        route's rescue for a material the importer renamed. Off for a carrier
        whose bindings are already exact (USD: by prim path), where a short
        name is ambiguous across hierarchies.

        *ambient_occlusion*: ``False`` builds for a path-traced bake (mayatk's
        bridge bake template): without the AO multiply, and without the images
        that are not on disk, whose magenta would light the bake.
        """
        from blendertk.mat_utils._mat_utils import MatUtils
        from blendertk.mat_utils.mat_manifest import MatManifest

        manifest = ptk.HandoffManifest.of(manifest)
        if manifest.unreadable or manifest.refused:
            why = manifest.refused or f"Texture manifest unreadable ({manifest.path})."
            self.logger.warning(f"{why} Keeping the carrier's materials.")
            return

        # Fallback matching only (see below): objects by SHORT name.
        by_short = {}
        for obj in imported:
            by_short.setdefault(CoreUtils.strip_dup_suffix(obj.name), []).append(obj)

        for entry in manifest.get(ptk.HandoffManifest.MATERIALS) or []:
            if not isinstance(entry, dict):
                continue
            name = entry.get("name") or "?"
            try:
                for line in entry.get("unread") or ():
                    self.logger.info(f"{name}: not read at its source: {line}")
                placed = ptk.MaterialReading.placement(
                    entry,
                    built=lambda stated: MatManifest.builds(
                        "ShaderNodeBsdfPrincipled", stated
                    ),
                )
                listed = list(placed["named"]) + [m["file"] for m in placed["stated"]]
                missing = [f for f in dict.fromkeys(listed) if not os.path.isfile(f)]
                files = [f for f in placed["named"] if f not in missing]
                # The engine opens what it is given: a lost image a name alone
                # places is built as that name tells it.
                driven = {m["channel"] for m in placed["stated"]}
                maps = list(placed["stated"]) + [
                    m
                    for m in ptk.MaterialReading.named_maps(placed["named"])
                    if m["file"] in missing and m["channel"] not in driven
                ]
                if not ambient_occlusion:  # a lost image bakes as Blender's magenta
                    maps = [
                        m for m in maps
                        if m["channel"] != "ambientOcclusion" and m["file"] not in missing
                    ]
                occluded = any(m["channel"] == "ambientOcclusion" for m in maps)
                for file in placed["left"]:
                    self.logger.info(
                        f"{name}: {file} is left unwired: it is named for a "
                        "channel a stated map drives."
                    )
                props = entry.get("props") or {}
                if not files and not maps:
                    # Never silent: pink materials with no explanation cost a
                    # debugging session (live production report). A material
                    # that never had an image is its values, and warns of
                    # nothing.
                    stays = "is built from its values alone" if props else "stays untextured"
                    unread = list(entry.get("unread") or ())
                    if missing:
                        self.logger.warning(
                            f"{name}: manifest texture file(s) missing on disk, "
                            f"e.g. {missing[0]} -- material {stays}."
                        )
                    elif not props:
                        self.logger.warning(
                            f"{name}: no texture paths resolved during conversion "
                            "-- the scene's Maya project may be missing "
                            "(workspace.mel not found above the scene) or the "
                            "textures need relinking. Material stays untextured."
                        )
                    elif unread:
                        self.logger.warning(
                            f"{name}: none of its images could be placed "
                            f"({len(unread)} not read at its source, e.g. "
                            f"{unread[0]}) -- material {stays}."
                        )
                    if not props:
                        continue
                else:
                    kept = {m["file"] for m in maps}
                    for said, lost in (
                        ("the material names it all the same", [f for f in missing if f in kept]),
                        ("left out", [f for f in missing if f not in kept]),
                    ):
                        if lost:
                            self.logger.warning(
                                f"{name}: {len(lost)} texture file(s) not on disk, "
                                f"e.g. {lost[0]} -- {said}."
                            )
                material = (
                    MatUtils.create_pbr_material(
                        files,
                        name=name,
                        # The sender's images: named where they live, never written beside.
                        plan=MatUtils.resolve_pbr_plan(files, extract_missing=False),
                        # Multiplied in, not linked: a stated one takes its place.
                        ambient_occlusion=ambient_occlusion and not occluded,
                    )
                    if files
                    else None
                )
                if material is None and (maps or props):
                    # No file was placed by name, but the manifest states where
                    # these images belong, or what the shader holds: a bare
                    # material takes them.
                    material = MatUtils.create_mat(name=name)
                if material is None:  # nothing placed -- keep the FBX phong
                    self.logger.warning(
                        f"{name}: no texture classified by filename and no map "
                        "stated in the manifest; keeping the FBX-carried material."
                    )
                    continue
                # Over whatever a named file put on that channel: the reading
                # is what the source held.
                for why in MatManifest.wire(material, maps) if maps else ():
                    self.logger.warning(f"{name}: {why}")
                if props:
                    # After the maps: a value is the shader's wherever none of
                    # them feeds its socket.
                    MatManifest.set_values(material, props)
                count = len(files) + len({m["file"] for m in maps})
                # What it was rebuilt from, for the log.
                built = " and ".join(
                    part
                    for part in (f"{count} file(s)" if count else "", "its values" if props else "")
                    if part
                )

                # Primary: swap at the SLOT level, keyed by the translated
                # phong's name (unique per shading group; the importer may
                # suffix ``.001``). Preserves multi-material/per-face layouts
                # — assign_mat would clobber every slot on the mesh — and is
                # immune to duplicate object leaf names. The carrier's name
                # for the material is its own where the entry states no other.
                fbx_name = entry.get("carrier_material") or entry.get("name") or ""
                replaced, swapped = [], 0
                if fbx_name:
                    for obj in imported:
                        for slot in getattr(obj, "material_slots", []):
                            old = slot.material
                            if old is not None and old.name.split(".")[0] == fbx_name:
                                slot.material = material
                                swapped += 1
                                if old not in replaced:
                                    replaced.append(old)
                if swapped:
                    # Purge FIRST: the source name is only free once the
                    # FBX-carried material holding it is gone.
                    self._purge_orphans(replaced)
                    self._claim_material_name(material, name)
                    self.logger.info(
                        f"Rebuilt material {material.name} from {built} "
                        f"into {swapped} slot(s)."
                    )
                    continue

                # Fallback (importer renamed the material): whole-object assign.
                targets = (
                    [
                        obj
                        for member in entry.get("objects", [])
                        for obj in by_short.get(member, [])
                    ]
                    if object_fallback
                    else []
                )
                if not targets:
                    self._purge_orphans([material])  # nothing to attach it to
                    self.logger.warning(f"{name}: no matching slot or object found.")
                    continue
                MatUtils.assign_mat(targets, material)
                self._claim_material_name(material, name)
                self.logger.info(
                    f"Rebuilt material {material.name} from {built} "
                    f"on {len(targets)} object(s) (object-level fallback)."
                )
            except Exception as e:
                self.logger.warning(f"Manifest entry {name} skipped: {e}")

    def _apply_visibility_manifest(
        self, manifest: Any, imported: List[Any], frame_offset: float = 0.0
    ) -> None:
        """Replay the manifest's ``visibility`` section (smart-bake output) as
        ``hide_render`` / ``hide_viewport`` keyframes on the imported objects, and
        hide each object it states a plain 0 for: one Maya's screen does not show
        for a reason the payload does not hold (a display layer, a live send's).

        FBX carries a visibility curve but Blender's FBX importer silently drops it
        (verified empirically), so baked visibility — chiefly *inherited* visibility,
        which Maya's own FBX exporter never writes for the child at all — reaches
        Blender through the conversion's manifest (one document, shared
        with the texture section) instead of the FBX stream. Shared by the direct
        import path and the ``.blend`` bake template, exactly like
        :meth:`_apply_texture_manifest`, so there is one copy of the logic.

        *frame_offset* MUST match the FBX importer's ``anim_offset`` (0.0 since
        2026-09-20, at both the bridge's option table and ``FbxUtils.import_fbx``):
        Blender shifts every FBX-imported curve by that many frames (Maya frame N
        lands on Blender frame N + anim_offset — verified), but these visibility
        values arrive as raw Maya frames, so the same shift is applied here to keep
        the show/hide aligned with the transform animation. The default is the
        importers' own, 0.0.

        Best-effort by contract: a failed replay must never break an import whose
        geometry + transform animation already landed, and what it skips is named in
        one warning. Objects match by SHORT name (the importer may suffix ``.001``),
        the same convention the texture manifest uses. Values are Maya
        ``.visibility`` (``0`` = hidden), landed by
        ``AnimUtils.replay_visibility`` -- the landing a plain ``FbxUtils.import_fbx``
        gives an FBX's own ``Visibility`` curves, so both doors key the same
        channels, stepped (visibility is boolean — Bezier would ramp it)."""
        manifest = ptk.HandoffManifest.of(manifest)
        if manifest.unreadable:
            self.logger.warning("Visibility manifest unreadable; skipped.")
        vis = manifest.get(manifest.VISIBILITY)
        if not vis:
            return
        try:
            import bpy  # noqa: F401
        except ImportError:
            return  # no Blender (the .venv degradation path) -> nothing to key
        from blendertk.anim_utils._anim_utils import AnimUtils

        by_short: Dict[str, List[Any]] = {}
        for obj in imported:
            by_short.setdefault(CoreUtils.strip_dup_suffix(obj.name), []).append(obj)

        keyed = hidden = 0
        skipped: List[str] = []
        for short, keys in vis.items():
            objs = by_short.get(short)
            if not objs:
                skipped.append(f"{short} (no imported object matches)")
                continue
            if isinstance(keys, (int, float)):
                for obj in objs if not keys else ():
                    obj.hide_viewport = obj.hide_render = True
                    hidden += 1
                continue
            for obj in objs:
                try:
                    AnimUtils.replay_visibility(obj, keys, frame_offset=frame_offset)
                    keyed += 1
                except Exception as e:  # noqa: BLE001
                    skipped.append(f"{obj.name} ({e})")
        if keyed:
            self.logger.info(
                "Replayed baked visibility onto "
                f"{ptk.StrUtils.counted(keyed, 'object')} (hide_render / hide_viewport)."
            )
        if hidden:
            self.logger.info(f"Hid {ptk.StrUtils.counted(hidden, 'object')} the sender's screen does not show.")
        if skipped:
            self.logger.warning(
                "Visibility not replayed for "
                f"{ptk.StrUtils.counted(len(skipped), 'object')}: "
                f"{ptk.StrUtils.listed(skipped)}."
            )

    #: A Maya transform family (``HandoffManifest.STEPPED_KEYS``) -> the data
    #: paths its channels land on; any other channel is a custom property.
    _STEP_FAMILY_PATHS = {
        "translate": ("location",),
        "rotate": ("rotation_euler", "rotation_quaternion", "rotation_axis_angle"),
        "scale": ("scale",),
    }

    def _apply_stepped_keys(
        self, manifest: Any, imported: List[Any], frame_offset: float = 0.0
    ) -> int:
        """Make the keys the source stepped CONSTANT again -- the manifest's
        ``stepped_keys`` (``HandoffManifest.STEPPED_KEYS``, written by the
        conversion off the authored curves).

        Blender's FBX importer makes every key LINEAR, so a Maya hold arrived
        as a ramp to the next key: a production scene's SCREWDRIVER steps at
        12 and holds to 731, and pulled it moved the whole way (then the key
        reduction refit the ramp as a bezier).  Runs before the reduction,
        which leaves a curve with a stepped key as it is.  Only a key whose
        next key is more than a frame away is stepped: a curve the conversion
        baked already holds frame by frame, and stays reducible.  Objects match
        by SHORT name, as the other sections' replays do; *frame_offset* is the
        importer's ``anim_offset``.

        Returns:
            How many keys were stepped.
        """
        section = manifest.get(manifest.STEPPED_KEYS) or {}
        if not section:
            return 0
        from blendertk.anim_utils._anim_utils import AnimUtils

        by_short: Dict[str, List[Any]] = {}
        for obj in imported:
            by_short.setdefault(CoreUtils.strip_dup_suffix(obj.name), []).append(obj)
        stepped = 0
        for short, channels in section.items():
            for obj in by_short.get(short, []):
                fcurves = AnimUtils.get_fcurves([obj])
                for channel, frames in (channels or {}).items():
                    paths = self._STEP_FAMILY_PATHS.get(channel, (f'["{channel}"]',))
                    wanted = [float(f) + frame_offset for f in frames]
                    for fc in fcurves:
                        if fc.data_path not in paths:
                            continue
                        # The frames looked up in the bulk-read times: a
                        # baked curve holds thousands of keys, the section a
                        # few frames.
                        times = AnimUtils.key_times(fc)
                        hits = set()
                        for f in wanted:
                            i0, i1 = AnimUtils.window_indices(times, f - 1e-3, f + 1e-3)
                            if i1 <= i0 or i0 + 1 >= len(times):
                                continue  # not keyed there, or the last key
                            if times[i0 + 1] - times[i0] <= 1.0 + 1e-6:
                                continue  # baked: the samples hold already
                            hits.add(i0)
                        if hits:
                            points = fc.keyframe_points
                            for i in hits:
                                points[i].interpolation = "CONSTANT"
                            fc.update()
                            stepped += len(hits)
        if stepped:
            self.logger.info(f"Restored {stepped} stepped key(s) (CONSTANT).")
        return stepped

    def _claim_material_name(self, material: Any, desired: str) -> None:
        """Rename *material* to *desired* once that name is free.

        The rebuild is necessarily created while the FBX-carried material still
        owns the name, so Blender hands it the clash spelling ("M_x.001"); the
        FBX one is purged moments later and the name falls free. Reclaiming it
        keeps the hand-off non-destructive -- downstream (a game engine, a
        material library, the next round-trip) binds by material NAME, and the
        suffix compounds on every re-import.

        Yields silently whenever the name is still taken: the object-level
        fallback runs exactly when the FBX material was never matched, so it may
        still be in use and keeps its claim. Cosmetic and best-effort; the
        material is already correctly assigned either way. Mirror of the
        Maya-side ``BlenderSceneImport._claim_material_name``.
        """
        try:
            import bpy
        except ImportError:
            return
        if not desired or material is None or material.name == desired:
            return
        try:
            if desired in bpy.data.materials:
                return
            material.name = desired
        except Exception as e:  # noqa: BLE001
            self.logger.debug(f"Name reclaim skipped: {e}")

    def _purge_orphans(self, materials: List[Any]) -> None:
        """Remove replaced materials (and their now-exclusive images) once unused.

        Hygiene only -- every step is best-effort and must never break the
        import (headless/no-bpy contexts simply no-op).
        """
        try:
            import bpy
        except ImportError:
            return
        for mat in materials:
            try:
                if mat.users:
                    continue
                images = [
                    n.image
                    for n in (mat.node_tree.nodes if mat.node_tree else [])
                    if getattr(n, "image", None) is not None
                ]
                bpy.data.materials.remove(mat)
                for img in images:
                    if img.users == 0:
                        bpy.data.images.remove(img)
            except Exception as e:  # noqa: BLE001
                self.logger.debug(f"Orphan purge skipped: {e}")

    # ------------------------------------------------------------------ bake (FBX -> .blend)
    @property
    def blender_path(self) -> Optional[str]:
        """The Blender executable used for the bake — this host's own binary.

        Unlike :attr:`maya_path` (a foreign app, discovered through an ``AppSpec``), the
        bake runs the SAME Blender the panel runs in, so the binary is already known:
        ``bpy.app.binary_path``. Falls back to ``PATH`` for plain-venv/test contexts.
        """
        if not self._blender_path:
            try:
                import bpy

                self._blender_path = bpy.app.binary_path or None
            except Exception:
                self._blender_path = None
            if not self._blender_path:
                self._blender_path = shutil.which("blender")
        return self._blender_path

    @blender_path.setter
    def blender_path(self, value: Optional[str]) -> None:
        self._blender_path = value

    def require_blender(self) -> str:
        """Return :attr:`blender_path` or raise an error naming what's missing."""
        blender_exe = self.blender_path
        if not blender_exe:
            raise FileNotFoundError(
                "No Blender executable found for the bake (bpy.app.binary_path is empty "
                "and 'blender' is not on PATH). Set MayaSceneImport.blender_path."
            )
        return blender_exe

    def render_bake_script(
        self,
        src_path: str,
        out_path: str,
        reduce_keys: Union[bool, str, None] = None,
        info: Optional[Mapping[str, str]] = None,
        stream_home: Optional[str] = None,
    ) -> str:
        """Render the Blender-side intermediate->.blend bake script (exposed for
        tests/preview). *src_path* may be a USD or FBX intermediate -- the template
        dispatches on extension. *reduce_keys* is resolved to its level's name here, so
        an unknown level fails in this process rather than minutes into the child.
        *info* is set on the bake's scene as custom properties
        (:data:`BAKE_INFO_SOURCE` / :data:`BAKE_INFO_KEY`) in its record
        (:data:`BAKE_INFO_TEXT`); *stream_home* is where a USD the bake would
        stream points from in temp is copied (``import_payload``) -- a bake that
        still streams from temp fails (:meth:`_seal_bake_streams`)."""
        from blendertk.anim_utils._anim_utils import AnimUtils

        return ptk.ScriptTemplate.render_template(
            _BAKE_TEMPLATE,
            {
                "SRC_FILE": str(src_path).replace("\\", "/"),
                "OUT_BLEND": str(out_path).replace("\\", "/"),
                # The save's part, renamed to OUT_BLEND last (ScriptRunner.part_path).
                "OUT_PART": ptk.ScriptRunner.part_path(str(out_path)).replace("\\", "/"),
                "BAKE_INFO": repr(dict(info or {})),
                "STREAM_HOME": str(stream_home or "").replace("\\", "/"),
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
            },
        )

    def bake(
        self,
        src_path: str,
        out_path: str,
        *,
        timeout: Optional[float] = None,
        reduce_keys: Union[bool, str, None] = None,
        on_output: Optional[Callable[[Optional[str]], Optional[bool]]] = None,
        info: Optional[Mapping[str, str]] = None,
        stream_home: Optional[str] = None,
    ) -> Any:
        """Bake the USD/FBX intermediate *src_path* into the .blend at *out_path*
        in a fresh headless Blender (*reduce_keys* / *on_output* as :meth:`bake_scene`
        and :meth:`convert`; *info* / *stream_home* as :meth:`render_bake_script`)."""
        src = os.path.abspath(os.path.expanduser(os.path.expandvars(str(src_path))))
        if not os.path.isfile(src):
            raise FileNotFoundError(f"Bake source not found: {src}")
        blender_exe = self.require_blender()
        self.logger.info(
            f"Baking {os.path.basename(src)} to .blend via {blender_exe} ..."
        )
        result = self._run_bake_script(
            blender_exe,
            self.render_bake_script(
                src,
                out_path,
                reduce_keys=reduce_keys,
                info=info,
                stream_home=stream_home,
            ),
            artifact=out_path,
            timeout=timeout,
            on_output=on_output,
        )
        self.logger.info(
            f"Baked to .blend in {result.duration:.1f}s "
            f"({os.path.getsize(result.artifact) // 1024} KB)."
        )
        return result

    # Seam for tests (stub the Blender run without patching pythontk internals).
    @staticmethod
    def _run_bake_script(
        app_exe, script_text, *, artifact, timeout, env=None, on_output=None
    ):
        return ptk.ScriptRunner.run_script_to_artifact(
            app_exe,
            script_text,
            artifact=artifact,
            launch_args=lambda script_path: [*_BAKE_LAUNCH_ARGS, script_path],
            timeout=timeout,
            env=env,
            on_output=on_output,
        )

    def bake_scene(
        self,
        src_path: str,
        *,
        via: str = "fbx",
        use_cache: bool = True,
        timeout: Optional[float] = None,
        rig_mode: str = "auto",
        reduce_keys: Union[bool, str, None] = REDUCE_KEYS_DEFAULT,
        progress: Optional[Callable[..., Optional[bool]]] = None,
        project: Optional[str] = None,
        **script_opts: Any,
    ) -> str:
        """Bake *src_path* to a ``.blend`` in the project's bake cache and return its
        path — the link path.

        Blender can only link a ``.blend``, so a foreign row's reference toggle needs a
        native stand-in: ``.ma``/``.mb`` are converted to an FBX (default) or USD
        intermediate in a headless Maya (the cached intermediate :meth:`import_scene`
        already uses), then that intermediate is baked into a ``.blend`` in a headless
        Blender through :meth:`import_payload`. An ``.fbx`` or USD source skips
        straight to the bake — no Maya, no license.

        The bake is a permanent project file -- a saved scene links it -- in the
        host file's project (:meth:`bake_dir`: ``<project>/cache/bridge/``), never
        age-swept. ONE slot per source (:meth:`bake_slot`), so a re-bake replaces
        the old file instead of leaving it behind; the bake records which source
        it holds and that source's content key inside itself (a small Text,
        :meth:`bake_info`), which is how a current bake is told from
        a stale one without a conversion. The key is the source's identity (its
        size + mtime, a sidecar manifest's beside a direct source), the options that
        shape the bake (the route, the rig mode, the key reduction and its bound)
        and :data:`_BAKE_FORMAT` -- not the engine's files, so an upgrade that
        changes nothing about bakes keeps them. A USD source's identity is its
        ROOT layer's: an edit that lands only in a sublayer or payload it
        composes is not seen until the root changes too (``use_cache=False``
        re-bakes).

        Parameters:
            src_path: A ``.ma`` / ``.mb`` / ``.fbx`` or USD
                (``.usd``/``.usda``/``.usdc``/``.usdz``) file.
            via: Conversion intermediate for ``.ma``/``.mb`` sources — ``"fbx"``
                (default: format-native instancing + classic model / manifest
                replay) or ``"usd"`` (native materials / animation / visibility,
                instances rebuilt guaranteed-or-fail from the conversion's
                required manifest; see :meth:`import_scene`).
            use_cache: Reuse the project's bake of the identical source version
                (and the conversion of it); ``False`` bakes again into the slot.
            timeout: Max seconds for EACH headless stage; unset by default (see
                :meth:`convert`).
            rig_mode: How the source's rig logic travels (see
                :meth:`import_scene`); inert for an ``.fbx`` or USD source (no
                Maya stage to bake in).
            reduce_keys: How the bake's per-frame keys are reduced before the save
                (:meth:`import_payload`); ``"extremes"`` by default, falsy keeps them.
            progress: ``progress(current, total, message) -> bool`` over both stages
                (see :meth:`import_scene`); ``False`` kills the running child and
                raises :class:`pythontk.OperationCancelled`.
            project: The project root whose bake cache holds it; default the
                open file's (``DataNodes.scene_project_root``).
            **script_opts: Maya-side conversion knobs (``embed_textures`` /
                ``include_animation``); inert for an ``.fbx`` or USD source.

        Returns:
            str: Path to the bake — pass it to :func:`blendertk.link_blend_file`
            (``relative=True``).

        Raises:
            RuntimeError: No project resolves (nothing is written to temp instead).
        """
        from blendertk.anim_utils import _anim_utils

        src = os.path.abspath(os.path.expanduser(os.path.expandvars(str(src_path))))
        ext = os.path.splitext(src)[1].lower()
        if ext not in BAKE_SOURCE_EXTENSIONS:
            raise ValueError(
                f"Unsupported bake source: {src} (expected {BAKE_SOURCE_EXTENSIONS})"
            )
        if not os.path.isfile(src):
            raise FileNotFoundError(f"Scene not found: {src}")
        # Resolved here: an unknown level must fail before minutes of Maya, not after.
        level = _anim_utils.AnimUtils.normalize_optimize_level(reduce_keys)
        direct = ext in _DIRECT_BAKE_EXTENSIONS
        if not direct:
            self._rig_mode_opts(script_opts, rig_mode)
        root = self._bake_project(project)
        bakes = self._bakes()
        key = self._bake_key(src, via, script_opts, level, self.KEY_REDUCTION_MAX_ERROR)
        stages = 1 if direct else 2
        relay = ptk.ProgressRelay(progress, stages=stages)
        bake_stage = stages - 1
        if use_cache:
            current = bakes.current(src, root, key)
            if current is not None:
                relay.report(bake_stage, 1, 1, "Blender: reused the project's bake")
                self.logger.info(f"Reused the bake of {src_path}: {current}")
                return current

        if direct:
            inter_path, conversion = src, None
        else:
            conversion = self._cached_conversion(
                src,
                via=via,
                use_cache=use_cache,
                timeout=timeout,
                script_opts=script_opts,
                on_output=relay.reader(0, "Maya"),
            )
            inter_path = conversion.path
            relay.report(
                0,
                1,
                1,
                "Maya: "
                + ("reused the cached conversion" if conversion.hit else "converted"),
            )
        if (
            not direct
            and via == "usd"
            and not ptk.HandoffManifest.read(inter_path).present
        ):
            # The conversion always writes it; without it the bake could
            # silently cache a flattened .blend.
            raise RuntimeError(
                f"The USD conversion carries no manifest: {inter_path}. "
                "Refusing to bake (a flat bake could silently lose "
                "instancing); clear the conversion cache or bake via FBX."
            )

        # Produced into scratch under the temp root and only then moved into the
        # slot (a killed bake never leaves a partial slot), carrying the record
        # of the source it holds (BakeCache.write).
        try:
            slot = bakes.write(
                src,
                root,
                lambda out, info: self.bake(
                    inter_path,
                    out,
                    timeout=timeout,
                    reduce_keys=level,
                    on_output=relay.reader(bake_stage, "Blender"),
                    info=info,
                    stream_home=self._stream_home(src, root),
                ),
                key=key,
            )
        finally:
            # The intermediate scratch is consumed once the bake has read it.
            if conversion is not None and conversion.scratch is not None:
                conversion.scratch.cleanup()
        self._bake_infos.pop(os.path.normcase(slot), None)
        relay.report(bake_stage, 1, 1, "Blender: baked")
        self.logger.info(f"Baked {src_path} -> {slot}")
        return slot

    @staticmethod
    def _bake_project(project: Optional[str] = None) -> str:
        """The project root a bake belongs to: *project*, else the open file's.

        Raises:
            RuntimeError: Neither resolves -- a bake a saved file links must
                not be written to temp.
        """
        if not project:
            from blendertk.node_utils.data_nodes import DataNodes

            project = DataNodes.scene_project_root()
        if not project or not os.path.isdir(project):
            raise RuntimeError(
                "No project to keep the bake in: save the file or pick a "
                "workspace first (a linked bake is a project file, never a temp one)."
            )
        return os.path.abspath(project)

    @classmethod
    def bake_dir(
        cls, project: Optional[str] = None, create: bool = False
    ) -> Optional[str]:
        """Where the bakes of *project* (default: the open file's) live: its
        ``bridgeCache`` rule, else ``<project>/cache/bridge`` -- shared with
        mayatk's bakes. ``None`` when no project resolves. Mirror of mayatk's.

        Parameters:
            project: The project root.
            create: Create the folder.

        Returns:
            The folder (absolute), or ``None``.
        """
        if not project:
            from blendertk.node_utils.data_nodes import DataNodes

            project = DataNodes.scene_project_root()
        if not project:
            return None
        return cls._bakes().cache_dir(project, create=create)

    @classmethod
    def _bakes(cls) -> "ptk.BakeCache":
        """The project bake store (``ptk.BakeCache``: one never-aged slot per
        source), its record read from a bake's record Text
        (:meth:`bake_info`). Mirror of mayatk's."""
        return ptk.BakeCache(
            _BAKE_STORE,
            ".blend",
            read_info=cls.bake_info,
            source_field=BAKE_INFO_SOURCE,
            key_field=BAKE_INFO_KEY,
            kind=BAKE_CACHE_KIND,
            legacy_suffix=BAKE_SOURCE_SUFFIX,
        )

    @staticmethod
    def _bake_key(
        src: str,
        via: str = "fbx",
        script_opts: Mapping = (),
        level: Any = None,
        max_error: Any = None,
    ) -> str:
        """The content key of a bake of *src* as it is now: :data:`_BAKE_FORMAT`,
        the source's size + mtime (and, for a direct source, a sidecar manifest's:
        a payload can land before its sidecar on a synced drive), the key
        reduction and, for a Maya scene, the options that shape its conversion.
        No path: a moved project keeps it (``ptk.BakeCache.source_key``).
        Mirror of mayatk's."""
        direct = os.path.splitext(src)[1].lower() in _DIRECT_BAKE_EXTENSIONS
        opts = () if direct else (via, sorted(dict(script_opts).items()))
        companions = [ptk.HandoffManifest.path_for(src)] if direct else []
        return ptk.BakeCache.source_key(
            src,
            _BAKE_FORMAT,
            opts,
            ("reduce_keys", level, max_error),
            companions=companions,
        )

    @classmethod
    def _stream_home(cls, src: str, project: str, version: Optional[str] = None) -> str:
        """Where a point stream an import of *src* reads from temp is copied: in
        the project's bake cache, named for *src*'s slot, so it sits -- and is
        purged -- with the bake of the same source. The bake's is
        ``<slot>.usd`` (it replaces its bake's); an import's is
        ``<slot>.<version>.usd`` (*version*: its payload's), so no later
        write lands on a stream an open scene still reads."""
        stem = os.path.splitext(cls._bakes().slot(src, project))[0]
        return stem + (f".{version}" if version else "") + ".usd"

    @classmethod
    def import_stream_home(cls, src: str, payload_path: str) -> Optional[str]:
        """Where an import of *src* into the open file keeps the points a USD
        *payload_path* streams (:meth:`import_payload`'s ``stream_home``), the
        payload being scratch: in the open file's project, named for the source
        like its bake; ``None`` without a project.

        Per payload version: the bake of the source (and a later import) writes
        its own, never over the file this scene goes on reading."""
        from blendertk.node_utils.data_nodes import DataNodes

        project = DataNodes.scene_project_root()
        if not project:
            return None
        version = ptk.CachedArtifact.key("stream", files=[payload_path], length=8)
        return cls._stream_home(src, project, version=version)

    @classmethod
    def bake_slot(cls, src_path: str, project: Optional[str] = None) -> Optional[str]:
        """Where *project*'s (default: the open file's) bake of *src_path* lives
        -- there or not; ``None`` without a project. One per source: every
        version of it is baked into this one file. Mirror of mayatk's."""
        src = os.path.abspath(os.path.expanduser(os.path.expandvars(str(src_path))))
        try:
            root = cls._bake_project(project)
        except RuntimeError:
            return None
        return cls._bakes().slot(src, root)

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

    @classmethod
    def bake_source(cls, baked_path: str) -> Optional[str]:
        """The foreign scene *baked_path* was baked from, or None if it is not a bake.

        The inverse of :meth:`bake_scene` — lets a browser map a linked library back to
        the source row the user actually sees. Read from the bake's own record
        (:meth:`bake_info`); a bake made before 2026-10-13 from its
        ``.source.json`` sidecar (:data:`BAKE_SOURCE_SUFFIX`).
        """
        # Only a file named as a bake is read: a refresh asks this of every
        # linked library, and a user's .blend is not a bake.
        return cls._bakes().source_of(baked_path)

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

    def purge_unused_bakes(
        self, project: Optional[str] = None, dry_run: bool = False
    ) -> List[str]:
        """Remove the bakes in *project*'s bake cache that no file references.

        A bake is a project file a saved file links, so nothing ages it out; a
        source unlinked from every file leaves its bake behind until this runs.
        Every ``.blend`` in the project is scanned for the bake file names (its
        bytes, decompressed -- no file is opened in Blender), and so are the
        open file's libraries; a bake any of them names stays, with anything
        named for it. A file that cannot be scanned stops the purge (a bake it
        links would otherwise go; ``ptk.BakeCache.purge``). Mirror of mayatk's.

        Parameters:
            project: The project root (default: the open file's).
            dry_run: Report what would go without removing it.

        Returns:
            The paths removed (or that would be).
        """
        root = self._bake_project(project)
        try:
            import bpy

            # The streams the open scene reads count with its libraries: a
            # file not saved since an import names its stream nowhere else.
            live = [
                bpy.path.abspath(block.filepath)
                for block in (*bpy.data.libraries, *bpy.data.cache_files)
                if block.filepath
            ]
        except ImportError:  # headless .venv -- no open file
            live = []
        return self._bakes().purge(root, (".blend",), live=live, dry_run=dry_run)

    @staticmethod
    def mayapy_from_maya_exe(maya_exe: str) -> Optional[str]:
        """Return the ``mayapy`` interpreter beside *maya_exe*, or ``None`` if absent.

        Owned by :meth:`MayaBridge.mayapy_from_maya_exe` (with the rest of the Maya
        discovery config, which both directions share); kept here so the pull
        direction's callers have one obvious entry point.
        """
        return MayaBridge.mayapy_from_maya_exe(maya_exe)

    # ------------------------------------------------------------------ discovery (browser API)
    @staticmethod
    def scene_has_complex_animation(src_path: str) -> bool:
        """Cheap pre-conversion probe: does the scene declare *driven* animation the
        plain FBX round trip would lose (constraints, set-driven keys, expressions,
        IK, motion paths, or keyed visibility)? Lets a browser prompt bake-vs-raw
        WITHOUT launching Maya.

        A ``.ma`` gets a ``createNode``-line scan mirroring the node-type signals
        of the conversion template's Maya-side :func:`_detect_complex_anim` (the
        authoritative check, run during the actual bake); a ``.mb`` gets a chunked
        byte scan for the same type names (stored as plain strings in the binary
        IFF blocks) — a heuristic whose rare false positive (the token appearing
        in string data) only costs an unnecessary bake attempt, never a wrong
        result, because the Maya-side probe re-decides authoritatively under
        ``"auto"``. Both early-exit on the first hit. Returns ``False`` for
        ``.fbx`` and USD (already baked — no Maya drivers)."""
        ext = os.path.splitext(str(src_path))[1].lower()
        if ext not in SUPPORTED_EXTENSIONS or not os.path.isfile(src_path):
            return False
        if ext == ".mb":
            return MayaSceneImport._mb_declares_drivers(src_path)
        try:
            with open(src_path, "r", encoding="utf-8", errors="ignore") as fh:
                for line in fh:
                    if not line.startswith("createNode "):
                        continue
                    parts = line.split(None, 2)
                    if len(parts) < 2:
                        continue
                    node_type = parts[1]
                    if node_type in _DRIVER_NODE_TYPES:
                        return True
                    # Keyed visibility: Maya auto-names the curve ``<node>_visibility``.
                    if node_type == "animCurveTU" and '_visibility"' in line:
                        return True
        except OSError:
            return False
        return False

    @staticmethod
    def _mb_declares_drivers(src_path: str, chunk_size: int = 1 << 20) -> bool:
        """Chunked byte scan of a ``.mb`` for :data:`_MB_DRIVER_TOKENS`.

        Overlapping reads so a token straddling a chunk boundary still matches;
        early-exits on the first hit, so the common driven scene reads only its
        head. Bounded memory on multi-GB scenes."""
        overlap = max(len(t) for t in _MB_DRIVER_TOKENS) - 1
        try:
            with open(src_path, "rb") as fh:
                tail = b""
                while True:
                    chunk = fh.read(chunk_size)
                    if not chunk:
                        return False
                    window = tail + chunk
                    if any(token in window for token in _MB_DRIVER_TOKENS):
                        return True
                    tail = window[-overlap:]
        except OSError:
            return False

    @staticmethod
    def find_scenes(
        root_dir: str,
        recursive: bool = False,
        extensions: Optional[Sequence[str]] = None,
    ) -> List[str]:
        """Every importable Maya scene (``.ma`` / ``.mb``) under *root_dir* — sorted abs paths.

        The discovery half of the import: pairs with :meth:`import_scene` so a browser can
        list convertible Maya scenes with one call, using the SAME extension set the importer
        accepts. USD sources are import-capable too but are not *Maya scenes*, so the
        default leaves them out.

        *extensions* narrows or widens that default — a browser listing *bakeable* rows
        passes :data:`BAKE_SOURCE_EXTENSIONS` (which adds ``.fbx`` and every USD
        spelling), or the subset the user has enabled (the Reference Manager's Include
        Types row).
        """
        if not (root_dir and os.path.isdir(root_dir)):
            return []
        inc = [f"*{ext}" for ext in (extensions or SUPPORTED_EXTENSIONS)]
        found = ptk.FileUtils.get_dir_contents(
            root_dir, content="filepath", recursive=recursive, inc_files=inc
        )
        return sorted(os.path.normpath(p) for p in found)


__all__ = ["MayaSceneImport"]
