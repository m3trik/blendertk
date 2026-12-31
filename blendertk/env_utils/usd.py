# !/usr/bin/python
# coding=utf-8
"""USD import / export helpers — the Blender counterpart of mayatk's ``env_utils.usd``
(``btk.UsdUtils`` ↔ ``mtk.UsdUtils``).

Mirrors the module + class name and the export/import surface over Blender's native
USD runtime (``bpy.ops.wm.usd_export`` / ``wm.usd_import``), which already converts
Principled BSDF ↔ ``UsdPreviewSurface``, keeps instancing (``use_instancing``), and
round-trips custom properties. One intentional divergence from mayatk: **no
plugin/namespace layer.** Maya needs ``load_plugin`` (mayaUsdPlugin) and
active-namespace isolation; Blender's USD ops are built in and Blender has no
namespaces — imported objects are simply returned (datablock diff), matching
``FbxUtils.import_fbx``'s contract.

``.usdz`` goes through the shared packager, as on the Maya side. Blender can package
``.usdz`` itself, but pxr refuses to SAVE into a package and
:meth:`UsdUtils.export`'s post-passes edit the layer, so a ``.usdz`` export writes a
scratch text layer, runs every pass on it and packages it with
``pythontk.UsdzPackager``. The zero-dep floor (sniffing/packaging) lives in
``pythontk.file_utils.usd``.

Option names drift across Blender versions, so kwargs are filtered against the
operator's live RNA properties — an option this Blender doesn't know is dropped with a
log line instead of faulting the export (the same resilience contract as
``fbx_utils._translate_fbx_options``).

``import bpy`` is deferred into the call bodies so resolving the package surface
never requires a running Blender.
"""

from typing import Any, Dict, List, Optional, Tuple
import contextlib
import os
import re
import math

import pythontk as ptk

# Window-independent selection reader + window-supplying override for the Qt
# event-pump timer context (see ``fbx_utils`` — same contract: the USD io
# handlers read ``context`` internally, so a window must be in context).
from blendertk.core_utils._core_utils import CoreUtils

#: Extensions the USD runtime reads/writes (shared SSoT with pythontk).
USD_EXTENSIONS = ptk.USD_EXTENSIONS

# Interchange-quality export defaults (mirror of mayatk's intent: materials as
# preview surface, textures alongside, instancing preserved, no animation).
_EXPORT_DEFAULTS = {
    "selected_objects_only": True,
    "export_materials": True,
    "generate_preview_surface": True,
    "export_textures_mode": "NEW",
    "relative_paths": True,
    "use_instancing": True,
    "export_animation": False,
}

# Blender is Z-up; every hand-off target is Y-up, and mayaUsd 0.30 reads a layer
# WITHOUT converting (probed: `upAxis` is inert on import) -- a Z-up stage lands
# in Maya rotated +90 about X (production report 2026-08-22). The exporter bakes
# the conversion onto the root prims (rotateXYZ -90 X beside the unit scale),
# exactly where the FBX exporter's axis conversion lands; a Y-up stage is also
# what a consumer that DOES honor `upAxis` reads without any work.
_Y_UP_EXPORT_OPTIONS = {
    "convert_orientation": True,
    "export_global_forward_selection": "NEGATIVE_Z",
    "export_global_up_selection": "Y",
}
_EXPORT_DEFAULTS.update(_Y_UP_EXPORT_OPTIONS)


class _UsdUtilsInternal(object):
    """Internal helpers for UsdUtils."""

    @staticmethod
    def _left_out():
        """What no USD write ships: ``(objects, private)``, the objects the
        selection leaves out and, among them, the Empties an older file or an
        import keeps private records on. A ``data_export`` carrier goes with
        what is under it (a USD stage states the records in its own layer); a
        private one alone, what a person grouped under it being theirs: it
        ships under the Empty, whose properties are then taken out of the
        file, as ``ptk.FbxMedia.drop_private`` takes them out of an FBX."""
        import bpy

        from blendertk.node_utils.data_nodes import DataNodes

        private = [
            o for o in bpy.data.objects if DataNodes.is_carrier(o.name, ptk.Scope.PRIVATE)
        ]
        carriers = {o for c in DataNodes.get_export_nodes() for o in [c, *c.children_recursive]}
        return carriers.union(private), private

    @staticmethod
    def _uv_orders(objects):
        """The order of each mesh of *objects*' UV maps as Blender's writer
        names them: the render-active first, which it names ``st``."""
        for data in {o.data for o in objects if o.type == "MESH"}:
            layers = sorted(data.uv_layers, key=lambda uv: not uv.active_render)
            if len(layers) > 1:
                yield ["st", *(ptk.UsdLayers.spelled(uv.name) for uv in layers[1:])]

    #: Each ``convert_scene_units`` item of Blender's USD writer and the meters
    #: per unit it writes the stage in (its own table, exact); ``CUSTOM``
    #: writes ``meters_per_unit``, a float32.
    WRITER_UNITS = {
        "METERS": 1.0,
        "KILOMETERS": 1000.0,
        "CENTIMETERS": 0.01,
        "MILLIMETERS": 0.001,
        "INCHES": 0.0254,
        "FEET": 0.3048,
        "YARDS": 0.9144,
    }

    @staticmethod
    def _unit_options(scene_meters, stage_meters):
        """``wm.usd_export``'s unit options that write a scene whose Blender
        unit is *scene_meters* meters into a stage of *stage_meters* meters per
        unit. Blender's writer reads one BU as one meter whatever the scene's
        ``scale_length`` (measured on 5.1: a 1 BU = 1 cm scene's meter wrote
        10000 under ``CENTIMETERS``, the stage saying 0.01), so it is asked
        for the ratio: the item that writes it, else ``CUSTOM``. Both are
        taken to 7 digits: ``scale_length`` is a float32 (0.01 reads
        0.0099999998)."""
        ratio = float(f"{stage_meters:.7g}") / float(f"{scene_meters:.7g}")
        for item, meters in _UsdUtilsInternal.WRITER_UNITS.items():
            if abs(ratio - meters) <= 1e-9 * meters:
                return {"convert_scene_units": item}
        return {"convert_scene_units": "CUSTOM", "meters_per_unit": ratio}

    @staticmethod
    def _state_lights(filepath, objects, root_prim_path, frame_range):
        """:meth:`UsdUtils.state_lights` on the layer :meth:`UsdUtils.export`
        just wrote, what it reports logged once for the file. A pass that
        fails is logged and leaves the lights as the writer wrote them: the
        export stands."""
        import logging

        log = logging.getLogger(__name__)
        try:
            notices = UsdUtils.state_lights(filepath, objects, root_prim_path, frame_range)
        except Exception as error:  # the export stands; its lights as the writer wrote them
            log.error(f"The lights of {filepath} were left as Blender wrote them: {error}")
            return
        if notices:
            log.warning(f"The lights of {filepath}:\n  " + "\n  ".join(notices))

    @staticmethod
    def _light_samples(objects, frame_range):
        """``{object pointer: samples}`` for each light of *objects* whose
        statement may change over *frame_range*: its data animated (an action,
        a driver), or an area light that moves (``XformUtils.moving``: keys,
        drivers or constraints on it or on what it hangs under), whose sizes
        are its plate under its world scale. Its statement is read at each
        frame of *frame_range* (``ptk.UsdLightPass.samples_of``), the scene's
        frame put back after. A light whose statement holds still has none."""
        from blendertk.light_utils.light_statements import LightStatements
        from blendertk.xform_utils._xform_utils import XformUtils

        animated = LightStatements._animated
        plates = [o for o in objects if o.data.type == "AREA" and not animated(o)]
        moving = set(XformUtils.moving(plates)) if plates else set()
        objects = [o for o in objects if animated(o) or o.name in moving]
        if not objects:
            return {}
        at = {o.as_pointer(): {} for o in objects}
        with CoreUtils.preserved_frame():
            go = CoreUtils.frame_player()
            for frame in range(int(frame_range[0]), int(frame_range[1]) + 1):
                go(frame)
                for obj, statement in LightStatements.read(objects)[0]:
                    at[obj.as_pointer()][float(frame)] = statement
        return {key: ptk.UsdLightPass.samples_of(by) for key, by in at.items() if by}

    @staticmethod
    def _reveal(objects):
        """Clear every hide flag on *objects* for an export; return the state
        to restore. All three: the exporter skips an object by ``hide_render``
        in its default RENDER evaluation and by ``hide_viewport`` / the eye in
        VIEWPORT evaluation (probed on 5.1), so only a fully revealed object
        is certain to reach the layer."""
        state = []
        for o in objects:
            try:
                eye = o.hide_get()
            except RuntimeError:  # not in the view layer
                eye = None
            if not (o.hide_viewport or o.hide_render or eye):
                continue
            state.append((o, o.hide_viewport, o.hide_render, eye))
            CoreUtils.reveal(o)
            o.hide_render = False
            if eye:
                o.hide_set(False)
        return state

    @staticmethod
    def _hides_whole(hidden, written=None):
        """Those of *hidden* that hold nothing the screen shows among *written*
        (default: every object). Blender shows a mesh whose parent is hidden, where
        USD hides a prim with all beneath it."""
        hides, within = set(hidden), None if written is None else set(written)
        return [
            obj
            for obj in hidden
            if not any(
                part not in hides and (within is None or part in within)
                for part in obj.children_recursive
            )
        ]

    @staticmethod
    def _restore_hidden(state):
        for o, monitor, render, eye in state:
            try:
                o.hide_viewport = monitor
                o.hide_render = render
                if eye:
                    o.hide_set(True)
            except (ReferenceError, RuntimeError):
                continue

    @staticmethod
    def _as_perspective(objects):
        """Flip every ORTHO camera among *objects* to PERSP for an export; return
        the camera objects flipped, for :meth:`UsdUtils.mark_orthographic` and
        :meth:`_restore_orthographic`.

        Blender's USD camera writer supports perspective only (probed on 5.1: an
        ORTHO camera leaves a bare Xform and no Camera prim), so the camera goes
        out as a perspective one and is re-authored orthographic in the layer.
        Collected before anything flips: a datablock shared by two objects would
        otherwise read PERSP for the second and leave it out."""
        cameras = [
            o
            for o in objects
            if getattr(o, "type", None) == "CAMERA" and o.data.type == "ORTHO"
        ]
        for data in {o.data for o in cameras}:
            data.type = "PERSP"
        return cameras

    @staticmethod
    def _restore_orthographic(cameras):
        for o in cameras:
            try:
                o.data.type = "ORTHO"
            except (ReferenceError, AttributeError):
                continue

    @staticmethod
    def _name_data_apart(objects):
        """Rename the data of each of *objects* that one of its children bears the
        name of, for an export; return ``[(data, its name)]``, for the caller to
        put back. Blender's USD writer gives both the one path and writes one of
        the two meshes there, silently (measured on 5.1)."""
        renamed = []
        for obj in objects:
            data = getattr(obj, "data", None)
            if data is None or getattr(data, "library", None):
                continue
            beside = {ptk.UsdLayers.spelled(child.name) for child in obj.children}
            name, n = data.name, 0
            while ptk.UsdLayers.spelled(data.name) in beside:
                n += 1
                data.name = f"{name}_data{n}"
            if n:
                renamed.append((data, name))
        return renamed

    @staticmethod
    def _carried_parts(objects, root_prim_path):
        """``{skeleton prim: {part prim: its bone's joint}}`` of the armatures that
        *objects* are parented to bones of, as Blender's exporter writes them."""
        carried = {}
        for obj in objects:
            armature = obj.parent if obj.parent_type == "BONE" else None
            if armature is not None and armature.type == "ARMATURE":
                skeleton = UsdUtils.export_prim_path(armature, root_prim_path)
                skeleton += "/" + UsdUtils.sanitize_prim_name(armature.data.name)
                part = UsdUtils.export_prim_path(obj, root_prim_path)
                carried.setdefault(skeleton, {})[part] = UsdUtils.sanitize_prim_name(obj.parent_bone)
        return carried

    @staticmethod
    def _places(filepath: str, bones: bool = False) -> Dict[str, str]:
        """``{prim path: where its object stands}`` (``DataNodes.places``) of the layer
        at *filepath*, by the name the writer states each prim's object by; with *bones*,
        ``{skeleton path/joint: where its bone stands}`` instead. An object of a name a
        linked one shares is known by what is above it, the object it is parented to or
        an Empty that shows its collection; where that tells none, as where two bones of
        one parent are one joint path, it is left out."""
        import bpy
        from pxr import Usd

        from blendertk.node_utils.data_nodes import DataNodes

        here = set(CoreUtils.active_view_layer().objects)  # the rest only an Empty shows
        named: Dict[str, List[Any]] = {}
        for obj in bpy.data.objects:
            named.setdefault(obj.name, []).append(obj)
        stage = Usd.Stage.Open(filepath)
        of: Dict[Any, Any] = {}  # each prim's object, else that of the prim above; False: which, none can tell
        found: Dict[str, str] = {}
        for prim in stage.TraverseAll():
            path, above = prim.GetPath(), of.get(prim.GetPath().GetParentPath())
            of[path] = above
            name = prim.GetAttribute("userProperties:blender:object_name")
            if name:
                ones = named.get(name.Get(), [])
                if len(ones) > 1:
                    shown = above.instance_collection.all_objects[:] if above and above.instance_collection else ()
                    ones = [o for o in ones if (not o.parent if o in shown else o.parent == above and (above or o in here))]
                    ones = ones if above is not False else []
                of[path] = ones[0] if len(ones) == 1 else False
                if of[path] and not bones:
                    found[str(path)] = DataNodes.places(of[path])[0]
            rig = of[path]  # this prim's own where the writer made one prim of an armature and its bones
            if bones and prim.GetTypeName() == "Skeleton" and rig and rig.type == "ARMATURE":
                joints: Dict[str, List[Any]] = {}
                for bone in rig.data.bones:
                    chain = [bone, *bone.parent_recursive]
                    joint = "/".join(UsdUtils.sanitize_prim_name(b.name) for b in reversed(chain))
                    joints.setdefault(f"{path}/{joint}", []).append(bone)
                found.update((at, DataNodes.places(rig, own[0])[0]) for at, own in joints.items() if len(own) == 1)
        return found

    @staticmethod
    def _strip_materials_scope(imported: List[Any], usd_path: str, log: Any) -> List[Any]:
        """Drop the Empty Blender materializes for a pure-materials Scope prim
        (mayaUSDExport's ``mtl``) and return the surviving imported objects.

        PRIM-PATH KEYED, never name-keyed: only a ``Scope`` prim whose whole
        subtree is material machinery qualifies, so a user object that happens
        to be named ``mtl`` (not in *imported*), or a real Xform/Mesh prim named
        ``mtl``, is untouched. Any depth: a whole-scene export puts the scope at
        the root, a selection export nests it under the
        first exported root. Each candidate Empty is matched by its own prim
        path -- the parent chain with Blender's ``.001`` collision suffixes
        stripped, since the Empty may arrive renamed when the open scene already
        holds that name.

        Cosmetic by contract: any failure logs and keeps everything --
        structural fidelity is the replay's job, not this sweep's.
        """
        try:
            from pxr import Usd

            stage = Usd.Stage.Open(usd_path)
        except Exception as e:  # noqa: BLE001 -- cosmetic; never fail the import
            log.warning(f"Materials-scope strip skipped ({e}).")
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
            log.info(
                f"Removed {removed} materials-scope Empty(ies) "
                f"({', '.join(sorted(scope_paths))})."
            )
        return kept

    @staticmethod
    def _free_reset_prims(usd_path: str, imported: List[Any], log: Any) -> int:
        """Stop prims that declare ``!resetXformStack!`` from being moved by their
        ancestors (:meth:`UsdUtils.honor_reset_xform_stack`, which leaves a
        skeleton-bound mesh to its armature); returns the count.

        Maya writes that token for ``offsetParentMatrix``-driven nodes -- a matrix
        constraint rig -- and Blender's importer ignores it, so an animated ancestor
        displaces them. Measured on a production pull: 7 wire looms 1.0-1.4 m out of
        place, matching Maya to 0.001 m once re-rooted. Runs BEFORE
        :meth:`_own_animation`, whose bake samples world space.

        Best-effort like the other USD repairs: a failure logs and keeps the import.
        """
        try:
            rerooted = UsdUtils.honor_reset_xform_stack(usd_path, imported)
        except Exception as error:  # noqa: BLE001
            log.warning(
                f"Reset-xform-stack repair failed ({error}); parent-independent "
                "prims keep the transforms their ancestors impose on them."
            )
            return 0
        if rerooted:
            log.info(
                f"Freed {rerooted} parent-independent prim(s) so their ancestors "
                "no longer move them (!resetXformStack!)."
            )
        return rerooted

    @staticmethod
    def _own_animation(usd_path: str, imported: List[Any], log: Any, clean: bool = True, read: Optional[str] = None) -> int:
        """Bake the USD importer's Transform Cache constraints into keyframes so the
        imported animation is owned data, not a by-path stream from *usd_path*.

        The bake range is the authored time-code range of *read* (the file told at
        the scene's rate: ``ptk.UsdLayers.paced``; default the file), else the scene
        range. *clean* is :meth:`UsdUtils.bake_transform_caches`'s. Best-effort: a
        failed bake keeps the constraint (and logs), never the import.

        Deforming objects are reported, not fixed: one whose points are time-sampled
        (a deformer its exporter could not write as a skin or blend shape) arrives
        with a Mesh Sequence Cache modifier streaming its points from the file, and
        no key can own that: the file stays part of the scene.
        """
        try:
            stage = UsdUtils.scene_settings(read or usd_path)
            frame_range = (
                (stage["anim_start"], stage["anim_end"])
                if "anim_start" in stage and "anim_end" in stage
                else None
            )
            baked = UsdUtils.bake_transform_caches(imported, frame_range, clean=clean)
        except Exception as e:  # noqa: BLE001
            log.warning(
                f"Transform-cache bake failed ({e}); animation still streams from {usd_path}."
            )
            return 0
        if baked:
            log.info(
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
            log.warning(
                f"{len(streaming)} deforming object(s) stream their points from "
                f"{usd_path} (e.g. {streaming[0]}): keep that file with the scene."
            )
        return baked

    @staticmethod
    def _own_properties(objects):
        """Give each of *objects* the custom properties its data came with: of an
        object and its data in one prim, Blender's USD importer puts them all on
        the data (measured on 5.1), where its FBX importer, and whoever asks an
        object, finds them on the object."""
        for obj in objects:
            data = getattr(obj, "data", None)
            for key, value in list(data.items()) if data is not None else ():
                if key not in obj:
                    obj[key] = value

    @staticmethod
    def _land_skinning(filepath, objects) -> int:
        """Deform each skin of *objects*, imported from the layer at *filepath*,
        by the method its prim states (``ptk.UsdLayers.skinning_methods``);
        return how many that changed. Blender's USD importer binds a skin and
        reads no method. Matched by prim (:meth:`UsdUtils.prim_paths`), so a
        leaf name two prims share stays told apart."""
        from blendertk.rig_utils._rig_utils import RigUtils

        methods = ptk.UsdLayers.skinning_methods(filepath)
        if not methods:
            return 0
        # A mesh whose object has children states its own a prim below it.
        for path, data in ptk.UsdObjects.pairs(filepath, hidden=True).items():
            if data in methods:
                methods[path] = methods.pop(data)
        stated = {o: methods.get(path) for o, path in UsdUtils.prim_paths(filepath, objects).items()}
        return RigUtils.apply_skinning_methods({o: m for o, m in stated.items() if m})

    @staticmethod
    def _by_points(filepath, objects, prims) -> List[str]:
        """The one of *prims*, meshes of the layer at *filepath*, each of *objects* was imported
        from, by its points. Of several with the same points any is given, once."""
        import numpy as np
        from pxr import Usd, UsdGeom

        stage = Usd.Stage.Open(str(filepath))
        stated = {
            prim: np.array(UsdGeom.Mesh(stage.GetPrimAtPath(prim)).GetPointsAttr().Get(Usd.TimeCode.EarliestTime()) or [])
            for prim in prims
        }
        told: List[str] = []
        for obj in objects:
            own = np.empty(len(obj.data.vertices) * 3, np.float32)
            obj.data.vertices.foreach_get("co", own)
            off = {
                prim: np.abs(points.ravel() - own).max(initial=0.0) if points.size == own.size else np.inf
                for prim, points in stated.items()
                if prim not in told
            }
            if off:
                told.append(min(off, key=off.get))
        return told

    @staticmethod
    def _land_lights(filepath, objects) -> List[Any]:
        """Make each light of *objects*, imported from the layer at *filepath*,
        the light its prim states (``ptk.UsdLightPass.statements``), what the
        builds report logged once for the file; return *objects*, an empty a
        light was built on replaced by it. Blender's USD importer reads an
        intensity its own way (measured on 5.1: a sun 4 times too bright, any
        other light 10,000 times on a centimeter stage). Matched by prim path.
        """
        import logging

        from blendertk.light_utils.light_statements import LightStatements

        stated = ptk.UsdLightPass.statements(filepath)
        if not stated:
            return objects
        paths = {obj: UsdUtils.prim_path(obj) for obj in objects}
        out, notices = [], []
        for obj in objects:
            if paths[obj] in stated:
                try:
                    obj, said = LightStatements.build(obj, stated[paths[obj]])
                except Exception as error:  # one light never costs the import
                    said = [f"The light {paths[obj]} was left as imported: {error}"]
                notices += said
            out.append(obj)
        if notices:
            logging.getLogger(__name__).info(
                f"The lights of {filepath}:\n  " + "\n  ".join(notices)
            )
        return out

    @staticmethod
    def _caches_reading(filepath):
        """The cache files that stream from the layer at *filepath*."""
        import bpy

        there = os.path.normcase(os.path.abspath(filepath))
        return [
            c
            for c in bpy.data.cache_files
            if os.path.normcase(os.path.abspath(bpy.path.abspath(c.filepath))) == there
        ]

    @staticmethod
    def _cloud_files_named(filepath, scratch):
        """``(the layer to import, {stand-in: file})``: *filepath*, or a layer over
        it that reads each cloud-only file it names from an empty one of that name
        in *scratch* (``ptk.UsdLayers.redirected``). Blender's importer opens every
        file a material names, and opening a cloud-only one downloads it; it is
        compiled, so no wrapper reaches the open (measured on 5.1)."""
        named = {}

        def stand_in(path):
            if not ptk.FileUtils.is_cloud_placeholder(path):
                return None
            # An image bears its file's name, in a folder each (``dir_path``
            # mints one a call): two files may share a name.
            here = os.path.join(scratch.dir_path(), os.path.basename(path))
            open(here, "wb").close()
            named[os.path.normcase(os.path.normpath(here))] = os.path.normpath(path)
            return here

        read = ptk.UsdLayers.redirected(filepath, stand_in, dst=scratch.path(extension=".usda"))
        return read or filepath, named

    @staticmethod
    def _name_files(named):
        """Point each image the import made of a stand-in of *named*
        (:meth:`_cloud_files_named`) at its own file, unread: it is read when
        something shows it."""
        import bpy

        for image in bpy.data.images if named else ():
            file = named.get(os.path.normcase(os.path.normpath(bpy.path.abspath(image.filepath))))
            if file:
                image.filepath = file

    @staticmethod
    def _stream_from(filepath, joined, objects, layer=None, pace=1.0):
        """Have *objects*, imported from *joined* (a layer read over the file:
        ``ptk.UsdObjects.joined`` of *layer*, default the file), stream what they
        read as they play from *filepath* itself: a keyed transform or a deforming
        mesh arrives as a cache read from the file it came from, and *joined* is
        gone with the session. *pace* is the frames of the file a frame of the
        scene is: a cache reads the file by its frame number, so one at another
        rate is led by a driver (measured on 5.1)."""
        from blendertk.rig_utils._rig_utils import RigUtils

        data = ptk.UsdObjects.pairs(layer or filepath, hidden=True)
        caches = _UsdUtilsInternal._caches_reading(joined)
        for obj in objects:
            for modifier in getattr(obj, "modifiers", ()):
                if modifier.type == "MESH_SEQUENCE_CACHE" and modifier.cache_file in caches:
                    modifier.object_path = data.get(modifier.object_path, modifier.object_path)
        for cache in caches:
            cache.filepath = os.path.abspath(filepath)
            if abs(pace - 1.0) > 1e-6:
                cache.override_frame = True
                RigUtils._driver_add(cache, "frame").driver.expression = f"frame*{pace!r}"

    @staticmethod
    def _mute_visibility_curves(objects):
        """Mute every ``hide_*`` fcurve on *objects*; return the curves muted, for
        the caller to unmute.

        A hidden object is not evaluated AT ALL -- its constraints included
        (probed on 5.1: a constrained object with ``hide_viewport`` on reports the
        same matrix at every frame), so anything that samples a transform per
        frame reads a stale one and writes a FLAT curve. Clearing the flags is not
        enough on its own: a keyed object re-hides itself at the next frame."""
        from blendertk.anim_utils._anim_utils import AnimUtils

        muted = []
        for fc in AnimUtils.get_fcurves(objects):
            if AnimUtils._is_visibility_fcurve(fc) and not fc.mute:
                fc.mute = True
                muted.append(fc)
        return muted

    @staticmethod
    @contextlib.contextmanager
    def _import_hook(on_import):
        """Run *on_import* on what each USD import made of its stage
        (``bpy.types.USDHook``: the stage, and the data each prim became) while open."""
        import bpy

        hook = type(
            "BLENDERTK_USDHook_import",
            (bpy.types.USDHook,),
            {
                "bl_idname": "blendertk_usd_import",
                "bl_label": "blendertk USD import",
                "on_import": staticmethod(on_import),
            },
        )
        bpy.utils.register_class(hook)
        try:
            yield
        finally:
            bpy.utils.unregister_class(hook)

    @staticmethod
    def _show_coverage(context) -> bool:
        """Show each imported surface's opacity as Alpha where it says it is coverage
        (UsdPreviewSurface's ``opacityMode`` of ``presence``), which the importer takes
        for glass (``upstream_patches.USD_COVERAGE``)."""
        from pxr import UsdShade

        stage = context.get_stage()
        for path, made in context.get_prim_map().items():
            material = UsdShade.Material(stage.GetPrimAtPath(path))
            surface = material.ComputeSurfaceSource()[0] if material else None
            mode = surface.GetInput("opacityMode") if surface else None
            if not mode or mode.Get() != "presence":
                continue
            for one in made:
                tree = getattr(one, "node_tree", None)
                shaders = [n for n in tree.nodes if n.type == "BSDF_PRINCIPLED"] if tree else ()
                for shader in shaders:
                    alpha, glass = (shader.inputs[n] for n in ("Alpha", "Transmission Weight"))
                    if glass.is_linked:  # 1 - the map; wired any other way, it is left as it is
                        less = glass.links[0].from_node
                        if less.type != "MATH" or less.operation != "SUBTRACT" or not less.inputs[1].is_linked:
                            continue
                        tree.links.new(less.inputs[1].links[0].from_socket, alpha)
                        tree.nodes.remove(less)
                    elif glass.default_value:
                        alpha.default_value = 1.0 - glass.default_value
                    glass.default_value = 0.0
        return True

    @staticmethod
    def _filter_op_options(op, options):
        """*options* restricted to kwargs *op* actually declares, a new dict.

        Blender renames USD operator options between versions; a stale name must
        degrade to a logged drop, not fault the whole export (mirror of the FBX
        option-translation contract). Never filters out ``filepath``.
        """
        known = {p.identifier for p in op.get_rna_type().properties}
        kept = {key: value for key, value in options.items() if key in known}
        dropped = [key for key in options if key not in known]
        if dropped:
            import logging

            logging.getLogger(__name__).warning(
                "USD option(s) unknown to this Blender dropped: %s", ", ".join(dropped)
            )
        return kept


class UsdUtils(_UsdUtilsInternal):
    """USD import / export over ``bpy.ops`` (mirror of mayatk's ``UsdUtils``)."""

    EXTENSIONS = USD_EXTENSIONS

    #: The hand-off set every USD carrier composes from -- the Blender->Maya pull
    #: route's live-verified ``wm.usd_export`` kwargs, measured reason by reason in
    #: its conversion template: materials as ``UsdPreviewSurface``, the ORIGINAL
    #: texture files referenced rather than copied (a scratch payload's copied
    #: ``textures/`` dir would be swept under the consumer), absolute paths (a
    #: deliverable beside its scene overrides to relative), one prim per object and
    #: no ``/root`` wrapper (flat parity with the FBX route's structure on the Maya
    #: side), instancing flattened. Mirror of mayatk's
    #: ``UsdUtils.INTERCHANGE_EXPORT_OPTIONS`` in Blender's own names. Compose,
    #: never mutate: ``dict(UsdUtils.INTERCHANGE_EXPORT_OPTIONS, relative_paths=True)``.
    INTERCHANGE_EXPORT_OPTIONS = {
        "export_materials": True,
        "generate_preview_surface": True,
        "export_textures_mode": "KEEP",
        "relative_paths": False,
        "use_instancing": False,
        "export_animation": False,
        "merge_parent_xform": True,
        "root_prim_path": "",
        **_Y_UP_EXPORT_OPTIONS,
    }

    #: The interchange set for a deliverable beside its scene: texture files
    #: referenced relative to the layer, and each mesh's UV sets named by their
    #: place (``st``, ``st1``), as USD's readers know them (:meth:`export`'s
    #: *number_uv_sets*), and an armature that only carries parts the hierarchy
    #: its bones are (*bones_as_transforms*). The Scene Exporter's USD format and
    #: Export Scene's. Mirror of mayatk's.
    DELIVERABLE_EXPORT_OPTIONS = dict(
        INTERCHANGE_EXPORT_OPTIONS, relative_paths=True, number_uv_sets=True, bones_as_transforms=True
    )

    #: ``wm.usd_import`` kwargs every hand-off importer starts from: EVERY prim
    #: (the importer's default skips invisible ones outright -- a Maya-hidden
    #: bake-source set vanished from a production pull, 2026-08-22; they arrive
    #: hidden through :meth:`apply_visibility` instead), the UsdPreviewSurface
    #: networks as Principled BSDFs, and the hierarchy as authored: the
    #: importer's ``merge_parent_xform`` default folds a single-child Xform
    #: into its child, so a Maya group holding one mesh lost its group (and
    #: the mesh its prim path -- the instance replay keys on it). Compose,
    #: never mutate.
    INTERCHANGE_IMPORT_OPTIONS = {
        "import_visible_only": False,
        "import_usd_preview": True,
        "merge_parent_xform": False,
    }

    #: The time codes a second of a stage that states no rate: USD's own rule.
    DEFAULT_RATE = 24.0

    #: The ``customData`` mayaUsd reads to make no joint of a ``Skeleton`` prim
    #: (``ptk.UsdJoints.mark_containers``), which its own exporter stamps on each
    #: it writes. Blender writes an armature's data as one under the object's
    #: ``Xform``, so each armature landed in Maya with a joint of its own between
    #: its transform and its root joint, which a bone's path then named: the rig
    #: transfer verified against it, 2.4-2.6 m off on a production module.
    CONTAINER_KEY = "Maya:generated"

    @staticmethod
    def is_usd_file(filepath) -> bool:
        """True when *filepath* is a USD layer/package (delegates to pythontk)."""
        return ptk.UsdFile.is_usd_file(filepath)

    @staticmethod
    @CoreUtils.preserved_unkeyed()
    def export(
        filepath=None,
        objects=None,
        selection_only=True,
        frame_range=None,
        include_hidden=True,
        single_root=False,
        apply_unit_scale=True,
        number_uv_sets=False,
        bones_as_transforms=False,
        places: Optional[Dict[str, str]] = None,
        **usd_opts,
    ):
        """Export to a USD file — the counterpart of mayatk's ``UsdUtils.export``.

        No ``data_export`` carrier ships, given, selected or in the scene: it
        and its subtree are left out of the write. A USD delivery holds one
        ``data_export`` prim, stated over the layer by the package's one
        writer for both hosts (``ptk.UsdDelivery``, from the Scene Exporter);
        a bare layer holds none, its records riding the FBX hand-off. A
        whole-scene write of a scene holding one is the write of every other
        object in the view layer, which the exporter writes the same. Each
        light is then written as its ``LightStatement`` states it, in UsdLux's
        terms (:meth:`state_lights`), after the stage's unit.

        Args:
            filepath: output path (``.usd`` appended when no USD extension is
                given; parent dirs created). A ``.usdz`` path produces a
                packaged archive: the export and its post-passes run into a
                scratch text layer (pxr cannot save into a package), which
                ``ptk.UsdzPackager.from_layer`` packages, refusing a file of
                a type a package does not take (``ValueError``, naming it).
                Defaults to
                ``<blend-stem>_bridge.usd`` in a fresh ``ptk.TempArtifacts``
                folder (``btk_bridge``), the textures the writer exports
                beside it in that folder.
            objects: objects (datablocks or names) to export; ``None`` exports the
                current selection. When given, they are selected first and the prior
                selection is restored afterward.
            selection_only: ``True`` exports the selection
                (``selected_objects_only``); ``False`` exports the whole scene.
            frame_range: ``(start, end)`` to sample when ``export_animation`` is
                on. Blender's exporter reads ``scene.frame_start/end`` rather
                than taking a range, so the scene range is set for the call and
                RESTORED afterwards -- the artist's playback range is theirs
                (see :meth:`sampling_frame_range` for why narrowing matters).
            include_hidden: ``True`` (default) carries viewport-hidden objects
                (``hide_viewport`` / the view layer's eye) as INVISIBLE prims,
                the way FBX carries them. Blender's exporter has no such mode
                -- it skips a hidden object outright in every evaluation mode
                (probed on 5.1) -- so the hidden set is revealed for the call,
                restored afterwards, and their prims stamped
                ``visibility = invisible`` (:meth:`mark_invisible`). ``False``
                is the exporter's own behavior: hidden objects are left out.
                Object flags only: an object hidden through its COLLECTION
                (excluded or hidden in the view layer) is not revealed.
            single_root: ``True`` writes everything under ONE root prim named
                after the file (:meth:`sanitize_prim_name`), the layer's default
                prim, so a stage that references the file receives all of it. A
                reference takes the default prim alone, and the flat layout
                (``root_prim_path=""``: each root object at the top, every
                material in a root ``/_materials`` scope) lost objects and all
                materials through one (measured 2026-11-13: 2 of 3 meshes, none
                bound). It is the exporter's own ``root_prim_path``, set here so
                it wins over the flat one the hand-off sets carry. For a
                deliverable; a bridge payload keeps its flat layout. Mirror of
                mayatk's, which has no such option that keeps its sampled export
                and moves the roots afterwards (``UsdUtils.single_root``).
            apply_unit_scale: ``True`` (default) takes the scene's unit into
                account, as the FBX writer's ``apply_unit_scale`` does: the
                stage is in the unit ``convert_scene_units`` names (``CUSTOM``:
                ``meters_per_unit``), unnamed the scene's own, its values
                converted from the meters one Blender unit is
                (``scale_length``; 1 under a unit system of None), which the
                writer ignores, and its ``metersPerUnit`` stating it
                (:meth:`_UsdUtilsInternal._unit_options`,
                ``ptk.UsdLayers.state_unit``). ``False`` writes
                one BU as one meter, the writer's own.
            number_uv_sets: ``True`` names each mesh's UV sets by their place,
                the render-active first: ``st``, ``st1``, ``st2``
                (``ptk.UsdLayers.number_uv_sets``). The writer names the
                render-active one ``st`` and leaves the rest their own, which a
                reader that knows the sets by number finds none of. For a
                deliverable; a hand-off keeps the scene's names. mayatk's
                writer has it as an option (``preserveUVSetNames`` off).
            bones_as_transforms: ``True`` writes an armature that skins nothing
                and has objects parented to its bones (a rigid prop's) as the
                hierarchy it is, as its FBX and GLB have it: each bone a
                transform, its parts under it (``ptk.UsdJoints.unfold``). The
                writer makes a ``Skeleton`` of the bones and sets the parts
                beside it, each moving on its own, and a reader that makes
                nodes of a skin's joints alone (Unity's) has no bone to find.
                For a deliverable; a hand-off keeps the armature an armature.
                mayatk's writes such joints so in every file.
            places: Filled with which object of the scene each prim is, a bone by
                its ``Skeleton``'s path and its joint's: what a delivery's records
                point by (``ptk.UsdDelivery.package``, *places*). mayatk's too.
            **usd_opts: overrides merged over the defaults, forwarded to
                ``bpy.ops.wm.usd_export`` (unknown-to-this-Blender names are
                dropped with a log line).

        Returns:
            str: the written USD path. Raises ``RuntimeError`` when
            ``selection_only`` and nothing is selected to export.
        """
        import bpy

        from blendertk.rig_utils._node_switches import NodeSwitches

        if not filepath:
            stem = (
                os.path.splitext(os.path.basename(bpy.data.filepath))[0] or "untitled"
            )
            folder = ptk.TempArtifacts("btk_bridge").dir_path()
            filepath = os.path.join(folder, f"{stem}_bridge.usd")
        if os.path.splitext(filepath)[1].lower() not in USD_EXTENSIONS:
            filepath += ".usd"
        os.makedirs(os.path.dirname(os.path.abspath(filepath)), exist_ok=True)
        if os.path.splitext(filepath)[1].lower() == ".usdz":
            # pxr refuses to SAVE into a package and every post-pass below edits
            # the layer: a hidden object raised inside mark_invisible and left an
            # unstamped package behind. So the writer AND the passes run into a
            # scratch text layer, and the shared packager builds the package from
            # it, pulling the texture references in as Blender's own usdz writer
            # does -- mayatk's export composes it the same way. A scratch
            # DIRECTORY, not a file: the writer puts the textures beside the layer.
            with ptk.TempArtifacts("btk_usdz_export", policy="scoped") as store:
                stem = os.path.splitext(os.path.basename(filepath))[0]
                layer = os.path.join(store.dir_path(), stem + ".usda")
                UsdUtils.export(
                    filepath=layer,
                    objects=objects,
                    selection_only=selection_only,
                    frame_range=frame_range,
                    include_hidden=include_hidden,
                    single_root=single_root,  # the scratch layer bears the package's stem
                    apply_unit_scale=apply_unit_scale,
                    number_uv_sets=number_uv_sets,
                    bones_as_transforms=bones_as_transforms,
                    places=places,
                    **usd_opts,
                )
                return ptk.UsdzPackager.from_layer(layer, filepath)

        opts = dict(_EXPORT_DEFAULTS)
        opts["selected_objects_only"] = selection_only
        opts.update(usd_opts)
        if single_root:
            stem = os.path.splitext(os.path.basename(filepath))[0]
            opts["root_prim_path"] = "/" + UsdUtils.sanitize_prim_name(stem)
        # Blender 5.1 drops an animated object's Mesh when merge_parent_xform and
        # export_animation are both on (a keyed cube is a bare Xform; probed): an
        # animated export runs unmerged and is folded to the merged shape after.
        fold = bool(opts.get("export_animation")) and bool(
            opts.get("merge_parent_xform")
        )
        if fold:
            opts["merge_parent_xform"] = False
        # Where the exporter puts the prims: its own default (``/root``) when
        # the caller did not say -- the invisible stamp matches by full path.
        root_prim_path = opts.get(
            "root_prim_path",
            bpy.ops.wm.usd_export.get_rna_type().properties["root_prim_path"].default,
        )
        stage_unit = None  # the writer's own: one BU as one meter
        if apply_unit_scale:
            from blendertk.core_utils.units import Units

            scene_unit = Units.metres_per("internal")
            named = opts.get("convert_scene_units")
            if named not in (None, "CUSTOM", *_UsdUtilsInternal.WRITER_UNITS):
                raise ValueError(
                    f"Unknown convert_scene_units {named!r}: one of CUSTOM, "
                    + ", ".join(_UsdUtilsInternal.WRITER_UNITS)
                )
            stage_unit = (
                scene_unit
                if named is None
                else float(opts.get("meters_per_unit", 1.0))
                if named == "CUSTOM"
                else _UsdUtilsInternal.WRITER_UNITS[named]
            )
            opts.pop("meters_per_unit", None)
            opts.update(_UsdUtilsInternal._unit_options(scene_unit, stage_unit))
        opts = _UsdUtilsInternal._filter_op_options(bpy.ops.wm.usd_export, opts)

        wanted = None
        if objects is not None:
            wanted = [
                bpy.data.objects.get(o) if isinstance(o, str) else o
                for o in ptk.make_iterable(objects)
            ]
            wanted = [o for o in wanted if o is not None]
        dropped, private = _UsdUtilsInternal._left_out()
        whole_scene = not selection_only
        if dropped:
            # The exporter has no exclusion but its selection: the write is of
            # the objects meant, those left out.
            if wanted is None:
                wanted = list(
                    CoreUtils.selected_objects()
                    if selection_only
                    else CoreUtils.active_view_layer().objects
                )
            wanted = [o for o in wanted if o not in dropped]
            selection_only = True
            opts["selected_objects_only"] = True
        scene = bpy.context.scene
        prior_range = (scene.frame_start, scene.frame_end)
        # preserved_selection: the caller's selection (and active object) come back
        # after a write that selected *objects* (mayatk's export takes the same scope)
        with CoreUtils.window_context_override(), CoreUtils.preserved_selection():
            # The hidden set travels: every hide flag on the export pool cleared
            # for the exporter (which would otherwise skip the object), the
            # viewport-hidden ones stamped invisible in the layer afterwards,
            # the flags restored regardless. Inside the override: the eye
            # (``hide_get``/``hide_set``) is per VIEW LAYER, and the exporter
            # reads the window's -- read and cleared windowless, the scene
            # default layer's eye was revealed and the window's re-hidden.
            hidden, revealed, pool = [], [], wanted
            if include_hidden:
                if pool is None:  # the selection (hidden objects cannot be in it)
                    pool = CoreUtils.selected_objects() if selection_only else None
                hidden = UsdUtils.hidden_objects(pool)
                revealed = _UsdUtilsInternal._reveal(
                    bpy.data.objects if pool is None else pool
                )
                # One a hidden collection alone hides is not revealed, so not written.
                flagged = {o for o, monitor, _render, eye in revealed if monitor or eye}
                hidden = [o for o in hidden if o in flagged]
            if wanted is not None:
                # Each object of the layer, carriers too: select_all's DESELECT
                # skips one in a hidden collection, which the write then carried.
                for obj in CoreUtils.active_view_layer().objects:
                    try:
                        obj.select_set(False)
                    except RuntimeError:  # one Blender will not change is not written
                        pass
                for obj in wanted:
                    obj.select_set(True)
            ortho, renamed = [], []
            try:
                if not whole_scene and not CoreUtils.selected_objects():
                    raise RuntimeError("Nothing selected to export.")
                # Orthographic cameras travel: flipped to perspective for the
                # writer (the only projection it supports), re-authored after.
                ortho = _UsdUtilsInternal._as_perspective(
                    CoreUtils.selected_objects() if selection_only else bpy.data.objects
                )
                if frame_range:
                    scene.frame_start, scene.frame_end = (
                        int(frame_range[0]),
                        int(frame_range[1]),
                    )
                # The objects the write carries, read before it (as mayatk's).
                shipped = list(
                    CoreUtils.selected_objects()
                    if selection_only
                    else CoreUtils.active_view_layer().objects
                )
                renamed = _UsdUtilsInternal._name_data_apart(shipped)
                # What hides them by keys would put the flag back at the first frame.
                keys = NodeSwitches.lifted(hidden, NodeSwitches.FLAGS)
                with keys, CoreUtils.frames_settled(scene, apart=True):  # each frame it samples is that frame
                    bpy.ops.wm.usd_export(filepath=filepath, **opts)
                if stage_unit is not None:  # first: the passes below read it
                    ptk.UsdLayers.state_unit(filepath, stage_unit)
                if fold:
                    ptk.UsdObjects.fold(filepath)
                # After the fold: it RENAMES prims, and these passes address
                # them by path. Unconditional -- each is a no-op on a layer
                # without the defect it repairs.
                if private:  # an unselected parent is written, its properties too
                    ptk.UsdLayers.drop_user_properties(
                        filepath,
                        [UsdUtils.export_prim_path(o, root_prim_path) for o in private],
                        keep=("blender:",),  # what Blender's writer says of the prim itself
                    )
                ptk.UsdObjects.mark(filepath, UsdUtils.data_prim_paths(shipped, root_prim_path))
                ptk.UsdLayers.pin_primvar_indices(filepath)
                if number_uv_sets:
                    ptk.UsdLayers.number_uv_sets(filepath, _UsdUtilsInternal._uv_orders(shipped))
                if opts.get("export_animation"):
                    ptk.UsdLayers.collapse_static_xforms(filepath)
                # A linked object's marker holds the folder an older bake kept on it.
                ptk.UsdLayers.restate_property(
                    filepath, ptk.LightmapRecord.MARKER, ptk.LightmapRecord.folderless_marker
                )
                UsdUtils.mark_skinning_methods(filepath, wanted, root_prim_path)
                ptk.UsdJoints.mark_containers(filepath, UsdUtils.CONTAINER_KEY)
                if hidden:
                    whole = _UsdUtilsInternal._hides_whole(hidden, pool)
                    # One that holds something shown hides its data alone; an
                    # Empty that does draws nothing itself.
                    part = [o for o in hidden if o not in whole and o.type not in ("EMPTY", "ARMATURE")]
                    stamped = UsdUtils.mark_invisible(filepath, whole, root_prim_path)
                    stamped += UsdUtils.mark_invisible(filepath, part, root_prim_path, data=True)
                    late = len(whole) + len(part) - stamped
                    if late:
                        import logging

                        logging.getLogger(__name__).warning(
                            f"{late} hidden object(s) arrive VISIBLE: no prim at "
                            f"the expected path under {root_prim_path!r}."
                        )
                if ortho:
                    UsdUtils.mark_orthographic(filepath, ortho, root_prim_path)
                if opts.get("export_lights", True):  # after the unit: the pass reads it
                    _UsdUtilsInternal._state_lights(
                        filepath,
                        shipped,
                        root_prim_path,
                        (scene.frame_start, scene.frame_end)
                        if opts.get("export_animation")
                        else None,
                    )
                bones = _UsdUtilsInternal._places(filepath, bones=True) if places is not None else {}
                moved = {}
                if bones_as_transforms:  # last: it moves prims the passes above name
                    carried = _UsdUtilsInternal._carried_parts(shipped, root_prim_path)
                    if carried:
                        moved = ptk.UsdJoints.unfold(filepath, carried)
                if places is not None:
                    places.update({moved.get(at, at): place for at, place in bones.items()})
                    places.update(_UsdUtilsInternal._places(filepath))
            finally:
                # Each restore guarded (logged, never raised): one that raises
                # skipped the rest and hid the export's own error.
                import logging

                log = logging.getLogger(__name__)
                with ptk.CoreUtils.teardown_guard(log, "orthographic cameras"):
                    _UsdUtilsInternal._restore_orthographic(ortho)
                with ptk.CoreUtils.teardown_guard(log, "data names"):
                    for data, name in renamed:
                        data.name = name
                with ptk.CoreUtils.teardown_guard(log, "hidden objects"):
                    _UsdUtilsInternal._restore_hidden(revealed)
                if frame_range:
                    with ptk.CoreUtils.teardown_guard(log, "frame range"):
                        scene.frame_start, scene.frame_end = prior_range
        return filepath

    @staticmethod
    def sampling_frame_range(
        objects: Optional[List[Any]] = None,
        takes: Optional[List[Dict[str, Any]]] = None,
    ) -> Optional[Tuple[float, float]]:
        """The frames a USD export is worth sampling, or ``None`` for a static one.

        USD has no animation *curves* -- ``export_animation`` writes a time sample
        per frame for every prim, so the range is a direct multiplier on export
        cost (the Maya-side mirror measured 234s -> 1.8s on a static 755-object
        module). So sample only what moves:

        * nothing animated -> ``None`` (static export)
        * constraints / drivers / NLA present -> the scene's full range: motion
          with no keys of its own, so no narrower range can be read off
        * actions only -> their ``frame_range`` union, clamped to the scene range
          (a stray far-out key must not multiply the sample count)

        The scene range is the scene's own, widened to cover *takes*.

        Args:
            objects: scope the question to these objects (a selection send);
                ``None`` asks the whole current scene.
            takes: The declared takes the delivery states
                (``{"name", "start", "end"}`` in frames:
                ``FbxUtils.declared_takes``): the scene's range widens to cover
                them, as the FBX's bake range does, so a shot running past it
                ships whole. ``None`` widens nothing.
        """
        import bpy

        scene = bpy.context.scene
        first, last = scene.frame_start, scene.frame_end
        for take in takes or ():
            first = min(first, math.floor(take["start"]))
            last = max(last, math.ceil(take["end"]))
        objects = list(objects) if objects is not None else list(scene.objects)
        lo = hi = None
        for ob in objects:
            ob = bpy.data.objects.get(ob) if isinstance(ob, str) else ob
            if ob is None:
                continue
            if ob.constraints:
                return (first, last)
            data = getattr(ob, "data", None)
            owners = (ob, data, getattr(data, "shape_keys", None))
            for ad in [getattr(o, "animation_data", None) for o in owners if o]:
                if ad is None:
                    continue
                if ad.nla_tracks or ad.drivers:
                    return (first, last)
                if ad.action:
                    a, b = ad.action.frame_range
                    lo = a if lo is None else min(lo, a)
                    hi = b if hi is None else max(hi, b)
        if lo is None:
            return None
        # floor/ceil, not int(): int() truncates toward zero, which would clip a
        # key at 20.5 down to 20 (losing motion) and mis-round negative frames.
        start = max(first, math.floor(lo))
        end = min(last, math.ceil(hi))
        if end < start:  # keys live entirely outside the scene's own time
            return None
        return (start, end)

    @staticmethod
    def sanitize_prim_name(name: str) -> str:
        """*name* as Blender's USD exporter spells the prim (probe-verified on 5.1:
        ``Chair.001`` -> ``Chair_001``; a leading digit is PREFIXED, ``1digit`` ->
        ``_1digit``): every char outside ``[A-Za-z0-9_]`` becomes ``_``. The
        mirror of mayatk's ``UsdUtils.sanitize_prim_name``; the pull templates
        carry dependency-free copies kept in step by hand."""
        return ptk.UsdLayers.spelled(name or "")

    @staticmethod
    def hidden_objects(objects: Optional[List[Any]] = None) -> List[Any]:
        """The objects among *objects* (default: every object in the file) the
        screen does not show: the monitor toggle (``hide_viewport``), the view
        layer's eye (``hide_get``) or a collection that is hidden. What Maya's
        ``visibility`` off means; ``hide_render`` alone is a render setting, not a
        hidden object."""
        import bpy

        out = []
        for o in bpy.data.objects if objects is None else objects:
            try:
                hidden = o.hide_viewport or o.hide_get() or not o.visible_get()
            except RuntimeError:  # not in the view layer: only the toggle is its own
                hidden = o.hide_viewport
            if hidden:
                out.append(o)
        return out

    @staticmethod
    def export_prim_path(obj, root_prim_path: str = "") -> str:
        """The prim path Blender's exporter writes for *obj* (one prim per
        object, ``merge_parent_xform``): its parent chain, each name spelled
        through :meth:`sanitize_prim_name`, under *root_prim_path*."""
        parts, cur = [], obj
        while cur is not None:
            parts.append(UsdUtils.sanitize_prim_name(cur.name))
            cur = cur.parent
        return (root_prim_path or "").rstrip("/") + "/" + "/".join(reversed(parts))

    @staticmethod
    def data_prim_paths(objects: List[Any], root_prim_path: str = "") -> List[str]:
        """Where Blender's exporter writes the data of each of *objects* when it is
        a prim of its own, beneath the object's (:meth:`export_prim_path`) and
        named after the data: in an unmerged export, and of an object with
        children in every one. An armature's is a ``Skeleton``, which no object is
        read from."""
        return [
            UsdUtils.export_prim_path(o, root_prim_path) + "/" + UsdUtils.sanitize_prim_name(o.data.name)
            for o in objects
            if getattr(o, "data", None) is not None and o.type != "ARMATURE"
        ]

    @staticmethod
    def light_prim_path(obj, stage, root_prim_path: str = "") -> Optional[str]:
        """The path of the light prim Blender's exporter wrote for the light
        object *obj* in *stage*, or None where it wrote none: beneath the
        object's prim (:meth:`export_prim_path`), named after the light data,
        when the write did not merge it (no ``merge_parent_xform``, as in
        every animated export), else the object's prim itself."""
        from pxr import UsdLux

        path = UsdUtils.export_prim_path(obj, root_prim_path)
        for candidate in (path + "/" + UsdUtils.sanitize_prim_name(obj.data.name), path):
            prim = stage.GetPrimAtPath(candidate)
            if prim and prim.HasAPI(UsdLux.LightAPI):
                return candidate
        return None

    @staticmethod
    def state_lights(
        filepath: str,
        objects: Optional[List[Any]] = None,
        root_prim_path: str = "",
        frame_range: Optional[Tuple[float, float]] = None,
    ) -> List[str]:
        """Make each light of the USD layer at *filepath*, as Blender's writer
        wrote it, the light its ``LightStatement`` states (``ptk.UsdLightPass``),
        in place; return what the read and the pass report. :meth:`export` runs
        it on every layer it writes.

        The writer converts a light its own way (a point's watts over pi, a
        sun's strength over four, sizes in Blender units: measured on 5.1), so
        each light object of *objects* whose light the layer holds
        (:meth:`light_prim_path`) is read by ``LightStatements.read`` and its
        prim set from the statement. A light whose data is animated, or an
        area light whose world scale may animate (it, or what it hangs under,
        is keyed, driven or constrained), carries its statement at each frame
        of *frame_range* as samples: the pass writes a plate's sizes at each.

        Weighed and not adopted: Blender's USD export hook
        (``bpy.types.USDHook``), since one pass over the written file, not a
        hook per host, keeps one writer for both hosts (``mtk.UsdUtils.
        state_lights`` runs the same pass); and turning the writer's lights
        off (``export_lights``), since the light's node, its transform
        included, stays the exporter's: switching maya-usd's light writer off
        removes the light's transform too (measured there).

        Parameters:
            filepath: The layer (not a ``.usdz``: pxr cannot save into a package).
            objects: The objects written; default every object of the scene.
            root_prim_path: The writer's ``root_prim_path``.
            frame_range: ``(start, end)`` of an animated write; None for a still one.

        Returns:
            list: A sentence per light not stated, or stated with something to say.
        """
        import bpy
        from pxr import Sdf, Usd

        from blendertk.light_utils.light_statements import LightStatements

        layer = Sdf.Layer.Find(filepath)
        if layer is not None:
            layer.Reload(True)  # forced: an unforced reload trusts the time stamp
        else:
            layer = Sdf.Layer.FindOrOpen(filepath)
        if layer is None:
            raise FileNotFoundError(f"no USD layer at {filepath}")
        stage = Usd.Stage.Open(layer)
        written = {}
        for obj in bpy.context.scene.objects if objects is None else objects:
            if getattr(obj, "type", None) == "LIGHT":
                path = UsdUtils.light_prim_path(obj, stage, root_prim_path)
                if path:
                    written[obj.as_pointer()] = (obj, path)
        pairs, notices = LightStatements.read([obj for obj, _ in written.values()])
        samples = (
            _UsdUtilsInternal._light_samples([obj for obj, _ in pairs], frame_range)
            if frame_range
            else {}
        )
        entries = [
            ptk.LightTransfer.entry(
                written[obj.as_pointer()][1].strip("/").split("/"),
                statement,
                samples=samples.get(obj.as_pointer()),
            )
            for obj, statement in pairs
        ]
        notices += ptk.UsdLightPass.author(stage, entries)
        if layer.dirty:
            layer.Save()
        return notices

    @staticmethod
    def prim_path(obj) -> str:
        """The prim path an IMPORTED *obj* came from: its parent chain with the
        importer's ``.NNN`` collision suffixes stripped (a ``.NNN`` suffix can
        ONLY be a collision rename; prim names cannot contain dots). Prim paths
        are unique, so duplicate LEAF names (``/g1/wheel`` vs ``/g2/wheel``)
        stay unambiguous even after the importer renames one."""
        parts, cur = [], obj
        while cur is not None:
            parts.append(re.sub(r"\.\d+$", "", cur.name))
            cur = cur.parent
        return "/" + "/".join(reversed(parts))

    @staticmethod
    def prim_paths(filepath: str, objects) -> Dict[Any, str]:
        """``{object: its prim's path}`` of *objects*, imported from the layer at *filepath*.

        :meth:`prim_path`, but for a skinned mesh, which may hang where its prim does not:
        Blender's importer hangs every one under its armature (measured on 5.3.1), or, before
        that, one whose group it merged under nothing (5.1.2). Such a mesh is told by its name
        among the prims the layer binds to a skeleton (``ptk.UsdJoints.skins``), several of one
        name by their points: the importer numbers those in no order of the layer's.
        """
        paths = {obj: UsdUtils.prim_path(obj) for obj in objects}
        skinned = [o for o in paths if any(m.type == "ARMATURE" for m in getattr(o, "modifiers", ()))]
        if not skinned:
            return paths
        # An object whose data is a prim below it is told by its own.
        data_of = ptk.UsdObjects.pairs(filepath, hidden=True)
        object_of = {data: obj for obj, data in data_of.items()}
        skins = [object_of.get(prim, prim) for prim in ptk.UsdJoints.skins(filepath)]
        astray: Dict[str, List[Any]] = {}
        for obj in skinned:
            if paths[obj] not in skins:
                astray.setdefault(re.sub(r"\.\d+$", "", obj.name), []).append(obj)
        left = [prim for prim in skins if prim not in paths.values()]
        for name, group in astray.items():
            named = [prim for prim in left if prim.rpartition("/")[2] == name]
            if len(named) > 1:
                meshes = _UsdUtilsInternal._by_points(filepath, group, [data_of.get(prim, prim) for prim in named])
                named = [object_of.get(prim, prim) for prim in meshes]
            paths.update(zip(group, named))
        return paths

    @staticmethod
    def mark_skinning_methods(
        filepath: str, objects: Optional[List[Any]] = None, root_prim_path: str = ""
    ) -> int:
        """Stamp each skinned mesh's SKINNING METHOD into the layer, read from its
        Armature modifier's Preserve Volume. Returns the count; saved in place.

        UsdSkel carries the method as ``skinningMethod`` on ``UsdSkelBindingAPI``
        and ``ptk.UsdLayers.skinning_methods`` already reads it on the way IN -- but
        Blender's exporter authors it for nothing, so a skin that reached Blender
        as dual-quaternion (Preserve Volume being Blender's own DQS) went back out
        as the default ``classicLinear``. Measured on a production module: 7 of 7
        skins, costing 4.03 mm of SHAPE against 0.22 mm of placement -- worst
        where the rig bends and vanishing where it is straight, which is what
        distinguishes a skinning-algorithm loss from a transform error.

        Writing the STANDARD attribute rather than a sidecar means one spelling
        serves both directions and every other UsdSkel consumer; it is also what
        mayaUsd itself writes for a dual-quaternion skinCluster, so a Maya scene
        that makes the round trip comes home spelled the way it left.
        """
        import bpy

        methods = {}
        for obj in bpy.data.objects if objects is None else objects:
            if getattr(obj, "type", "") != "MESH":
                continue
            skins = [m for m in getattr(obj, "modifiers", None) or () if m.type == "ARMATURE"]
            if skins:  # stated either way: an absent attribute is only a default
                volume = any(m.use_deform_preserve_volume for m in skins)
                path = UsdUtils.export_prim_path(obj, root_prim_path)
                methods[path] = "dualQuaternion" if volume else "classicLinear"
        return ptk.UsdObjects.set_skinning_methods(filepath, methods) if methods else 0

    @staticmethod
    def mark_invisible(
        filepath: str, objects: List[Any], root_prim_path: str = "", data: bool = False
    ) -> int:
        """Stamp ``visibility = invisible`` on the prims *objects* exported to
        (matched through :meth:`export_prim_path`); return the count. The layer
        is saved in place. An object whose prim is not in the layer is skipped. USD
        hides a prim with all beneath it, so an object that holds one Blender shows
        (:meth:`_UsdUtilsInternal._hides_whole`) is stamped with *data*: on its
        data's prim alone (:meth:`data_prim_paths`)."""
        from pxr import Sdf, Usd, UsdGeom

        layer = Sdf.Layer.FindOrOpen(filepath)
        if layer is None:
            raise FileNotFoundError(f"USD layer not found: {filepath}")
        stage = Usd.Stage.Open(layer)
        count = 0
        for path in (
            UsdUtils.data_prim_paths(objects, root_prim_path)
            if data
            else [UsdUtils.export_prim_path(o, root_prim_path) for o in objects]
        ):
            prim = stage.GetPrimAtPath(path)
            if not prim or not prim.IsValid():
                continue
            UsdGeom.Imageable(prim).CreateVisibilityAttr().Set(UsdGeom.Tokens.invisible)
            count += 1
        if count:
            layer.Save()
        return count

    @staticmethod
    def mark_orthographic(
        filepath: str, cameras: List[Any], root_prim_path: str = ""
    ) -> int:
        """Author each of *cameras* -- ORTHO camera objects, exported as perspective
        because that is all Blender's USD writer knows -- as an orthographic Camera
        prim; return the count. The layer is saved in place.

        The width goes in as BOTH apertures, ``ortho_scale`` unconverted: the
        inverse of Blender's own USD camera reader, which sets ``ortho_scale`` to
        the aperture as written (measured on 5.1: a mayaUsd layer's 668.92 arrived
        as 668.92), so a layer this writes reads back in Blender unchanged. mayaUsd
        reads ``orthographicWidth`` as the horizontal aperture / 10, so a Maya
        camera round-trips exactly (66.892 cm -> 668.92 -> 66.892, measured on a
        production module). Static by design: an animated ortho width travels as
        its current value.

        An object whose prim is not in the layer is skipped."""
        return ptk.UsdObjects.set_orthographic(
            filepath,
            {UsdUtils.export_prim_path(o, root_prim_path): o.data.ortho_scale for o in cameras},
        )

    @staticmethod
    def apply_visibility(filepath: str, objects: List[Any]) -> int:
        """Reproduce the layer's visibility on *objects* -- ``hide_viewport`` +
        ``hide_render``, KEYED where the layer animates it. Returns the number of
        objects touched.

        Blender's USD importer reads visibility for nothing: probed on 5.1, a
        statically invisible prim and an animated one both arrive fully visible
        with no fcurves, whatever ``import_visible_only`` says. Visibility is
        COMPUTED per prim rather than read off it, because USD inherits it down
        the subtree while Blender does not hide a child with its parent -- so
        every descendant of an invisible group needs its own answer, as in Maya.
        Of an object the layer states in two prims (``ptk.UsdObjects``) its data's
        is read: hidden alone, it leaves the object's children shown.

        An animated prim is keyed at the authored sample times of its own
        visibility and of every ancestor's (an ancestor's switch is the child's
        too), CONSTANT, one key per actual CHANGE. Measured on a production pull:
        8 animated prims whose subtrees otherwise stayed on screen for all 4741
        frames -- among them a RenderOpacity fade, which is authored as the GAP
        between two opposite visibility keys and so travels as visibility or not
        at all."""
        from pxr import Usd, UsdGeom

        stage = Usd.Stage.Open(filepath)
        if stage is None:
            raise FileNotFoundError(f"USD layer not found: {filepath}")
        invisible = set()
        tracks: Dict[str, List[Tuple[float, bool]]] = {}
        for prim in stage.Traverse():
            img = UsdGeom.Imageable(prim)
            if not img:
                continue
            path = str(prim.GetPath())
            times = UsdUtils._visibility_sample_times(prim)
            track = [
                (t, img.ComputeVisibility(t) == UsdGeom.Tokens.invisible) for t in times
            ]
            states = {hidden for _, hidden in track}
            if len(states) > 1:
                tracks[path] = track
                continue
            # Static: either nothing on the chain animates, or something does and
            # this prim's computed value never switches anyway (an ancestor hidden
            # throughout). A flag, not an action on every object of the subtree.
            hidden = (
                states.pop()
                if states
                else img.ComputeVisibility() == UsdGeom.Tokens.invisible
            )
            if hidden:
                invisible.add(path)
        count = 0
        data = ptk.UsdObjects.pairs(filepath, hidden=True)
        for obj, path in UsdUtils.prim_paths(filepath, objects).items():
            path = data.get(path, path)
            if path in invisible:
                obj.hide_viewport = True
                obj.hide_render = True
                count += 1
            elif UsdUtils._key_visibility(obj, tracks.get(path) or ()):
                count += 1
        return count

    @staticmethod
    def _visibility_sample_times(prim) -> List[float]:
        """Sorted union of the authored ``visibility`` sample times on *prim* and on
        every ancestor; empty when nothing on that chain is time-varying. The CHAIN
        decides, not the prim: USD inherits visibility, so an ancestor's switch is a
        change in this prim's computed value even when its own attribute is static."""
        from pxr import UsdGeom

        times = set()
        node = prim
        while node and node.IsValid():
            img = UsdGeom.Imageable(node)
            attr = img.GetVisibilityAttr() if img else None
            if attr and attr.ValueMightBeTimeVarying():
                times.update(attr.GetTimeSamples())
            node = node.GetParent()
        return sorted(times)

    @staticmethod
    def _key_visibility(obj, track) -> bool:
        """Key *obj*'s ``hide_viewport`` / ``hide_render`` from a ``[(time, hidden)]``
        track, one key per CHANGE -- a sample repeating the current state is not a
        key -- stepped, through the landing every carrier shares
        (``AnimUtils.replay_visibility``). False when nothing was keyed (an empty
        track). The caller decides which prims get here: a track whose value never
        switches is static, not animation."""
        from blendertk.anim_utils._anim_utils import AnimUtils

        changes, previous = [], None
        for time, hidden in track:
            if hidden != previous:
                changes.append((time, not hidden))
                previous = hidden
        return AnimUtils.replay_visibility(obj, changes) > 0

    @staticmethod
    def activate_uv_map(objects: List[Any], name: str = "map1") -> int:
        """Make the UV map *name* the active and render UV map on every mesh in
        *objects* that has one; return the count. USD stores primvars
        alphabetically, so the importer's "first" UV map is whichever sorts
        first (``lightmap`` before ``map1``); Maya's primary set travels by
        NAME (``map1``, kept by ``preserveUVSetNames``) and every texture node
        without an explicit UV Map input samples the render-active map."""
        count = 0
        for obj in objects:
            layers = getattr(getattr(obj, "data", None), "uv_layers", None)
            if not layers:
                continue
            uv = layers.get(name)
            if uv is None:
                continue
            layers.active = uv
            uv.active_render = True
            count += 1
        return count

    @staticmethod
    def import_scene(
        filepath: str,
        adopt_rate: Optional[bool] = None,
        own_animation: bool = True,
        clean_keys: bool = True,
        **usd_opts,
    ) -> List[Any]:
        """Import a USD layer, as every caller of it does: EVERY prim
        (:attr:`INTERCHANGE_IMPORT_OPTIONS`, *usd_opts* on top), the invisible
        ones landing HIDDEN (:meth:`apply_visibility`), a skin deforming by the
        method the layer states (:meth:`_land_skinning`), each light the one its
        prim states (:meth:`_land_lights`), Maya's primary UV set
        render-active (:meth:`activate_uv_map`) and a mesh with shape keys one
        object, no armature (``ptk.UsdJoints.blend_shapes_alone``), then what a reader says of
        the file (``ptk.UsdDelivery.report``), as the FBX import says it. The
        mirror of mayatk's ``UsdUtils.import_scene``; returns the objects
        created.

        *adopt_rate* plays the scene at the stage's frame rate. By default only a
        scene that holds nothing does (``EnvUtils.scene_has_content``); another
        keeps its own, its range too, and the motion its speed: each key lands at
        the second it had, as ``FbxUtils.import_fbx`` has it.

        Three more corrections of how Blender reads a layer, each logged and never
        the import's failure: the Empty made for a scope that holds materials alone
        is removed (:meth:`_strip_materials_scope`), a prim that resets its
        transform stack is freed of its ancestors (:meth:`honor_reset_xform_stack`),
        and with *own_animation* the animation read as Transform Cache constraints
        is keyed, so the scene owns it (:meth:`bake_transform_caches`; *clean_keys*
        is its ``clean``, off for a caller that thins the keys itself)."""
        import logging

        from blendertk.env_utils._env_utils import EnvUtils
        from blendertk.env_utils._node_landing import _NodeLanding

        opts = dict(UsdUtils.INTERCHANGE_IMPORT_OPTIONS)
        opts.update(usd_opts)
        given, log = filepath, logging.getLogger(__name__)
        clock = UsdUtils.scene_settings(filepath)
        if adopt_rate is None:
            adopt_rate = not EnvUtils.scene_has_content()
        if not adopt_rate:
            opts.setdefault("set_frame_range", False)
        own = clock.get("fps", UsdUtils.DEFAULT_RATE)
        fps = own if adopt_rate and "fps" in clock else EnvUtils.scene_settings()["fps"]
        # A layer stating LOD groups as variant sets (Unreal's, the Scene
        # Exporter's) imports one variant alone; expand them so every level
        # arrives (mirror of mayatk's). An object stated in two prims, as one
        # with children is, is read as the one it is.
        source = ptk.UsdLayers.expand_lod_variants(filepath) or filepath
        # A mesh's shape keys come with no skeleton USD carries them on, and as
        # Blender's reader takes them with no SkelRoot either, the object a
        # SkelRoot was written as is read as one, as below.
        # The importer keeps a stage's frame numbers, so one at another rate is
        # read told at the scene's.
        told = ptk.UsdLayers.paced(source, fps) or source
        read = ptk.UsdJoints.blend_shapes_alone(told, plain_roots=True) or told
        joined = ptk.UsdObjects.joined(read, hidden=True)
        imported = UsdUtils.import_usd(joined or read, **opts)
        _NodeLanding.keep_time(fps, own, log if "anim_start" in clock else None)  # once it is here: a layer that cannot be read changes nothing
        if joined or read != source:
            _UsdUtilsInternal._stream_from(source, joined or read, imported, read, own / fps)
        _UsdUtilsInternal._own_properties(imported)
        if not opts.get("import_visible_only"):
            UsdUtils.apply_visibility(read, imported)
        _UsdUtilsInternal._land_skinning(read, imported)
        if opts.get("import_lights", True):
            imported = _UsdUtilsInternal._land_lights(joined or read, imported)
        UsdUtils.activate_uv_map(imported)
        from blendertk.node_utils.data_nodes import DataNodes

        DataNodes.conceal(imported)
        imported = _UsdUtilsInternal._strip_materials_scope(imported, given, log)
        _UsdUtilsInternal._free_reset_prims(told, imported, log)
        if own_animation:
            _UsdUtilsInternal._own_animation(given, imported, log, clean=clean_keys, read=told)
        DataNodes.note_nodes(brought=imported)
        ptk.HandoffRecord.say(
            lambda: ptk.UsdDelivery.report(given),
            log,
            f"USD {os.path.basename(given)}",
        )
        return imported

    @staticmethod
    def import_usd(filepath, **usd_opts):
        """Import a USD file (wrapper over ``bpy.ops.wm.usd_import``).

        A stage lands at the size it states in this scene's unit: with
        ``apply_unit_conversion_scale`` on (the importer's default), Blender's
        importer scales by the stage's ``metersPerUnit`` as if one Blender unit
        were one meter whatever the scene's ``scale_length`` (measured on 5.1:
        a 1 m box landed 1 cm in a 1 BU = 1 cm scene), so the meters one BU
        is are divided into its ``scale``, as Blender's FBX importer does.

        A surface that states its opacity as coverage shows it as Alpha
        (:meth:`_show_coverage`); Blender's importer takes it for glass. A
        cloud-only texture is named and not opened, which would download it
        (:meth:`_cloud_files_named`).

        Args:
            filepath: the USD layer/package to import (``$VARS`` expanded).
                Raises ``FileNotFoundError`` if absent.
            **usd_opts: forwarded to ``bpy.ops.wm.usd_import`` (unknown names
                dropped with a log line).

        Returns:
            list: the objects created by the import (those newly added to
            ``bpy.data.objects``).
        """
        import bpy

        filepath = os.path.abspath(os.path.expandvars(filepath))
        if not os.path.isfile(filepath):
            raise FileNotFoundError(f"USD file not found: {filepath}")
        opts = _UsdUtilsInternal._filter_op_options(bpy.ops.wm.usd_import, usd_opts)
        props = bpy.ops.wm.usd_import.get_rna_type().properties
        converts = opts.get(
            "apply_unit_conversion_scale",
            "apply_unit_conversion_scale" in props
            and props["apply_unit_conversion_scale"].default,
        )
        if converts and "scale" in props:
            from blendertk.core_utils.units import Units

            scene = Units.metres_per("internal")
            opts["scale"] = float(opts.get("scale", props["scale"].default)) / scene
        before = set(bpy.data.objects)
        shown = _UsdUtilsInternal._import_hook(_UsdUtilsInternal._show_coverage)
        with ptk.TempArtifacts.scoped("btk_usd_cloud") as scratch:
            read, named = _UsdUtilsInternal._cloud_files_named(filepath, scratch)
            with CoreUtils.window_context_override(), shown:
                bpy.ops.wm.usd_import(filepath=read, **opts)
            _UsdUtilsInternal._name_files(named)
            for cache in _UsdUtilsInternal._caches_reading(read) if named else ():
                cache.filepath = filepath
        return [o for o in bpy.data.objects if o not in before]

    @staticmethod
    def bake_transform_caches(
        objects: Optional[List[Any]] = None,
        frame_range: Optional[Tuple[float, float]] = None,
        clean: bool = True,
    ) -> int:
        """Bake every ``TRANSFORM_CACHE`` constraint on *objects* (default: all) into
        real keyframes and drop the constraint + its orphaned cache file. Returns
        the number of objects baked. Meant for freshly USD-imported objects: the
        bake clears EVERY constraint on an object it bakes (the Bake Action
        engine's clear), and the importer only ever adds the cache one.

        Blender's USD importer does not import animated transforms as keys: each
        animated prim gets a Transform Cache constraint that streams from the USD
        file **on disk, by path** — so a scene imported from a temp intermediate
        (a cached conversion, swept by age) loses its animation the
        moment that file goes, and a linked/opened bake carries a dependency on a
        path nobody else has. Keys are owned data; a cache path is not.

        *frame_range* defaults to the scene range (the importer's ``set_frame_range``
        has just set it to the stage's authored range). The bake is the Bake Action
        operator's own engine (``bpy_extras.anim_utils.bake_action_objects``) with
        visual keying, called directly so it needs no window/selection context
        (headless bakes run it too).

        *clean* removes what the per-frame bake writes redundantly: a curve that never
        changes goes (its value moves onto the property), and so do the interior keys
        of a hold, through :meth:`blendertk.AnimUtils.optimize_keys` at ``1e-4`` (the
        operator's own threshold). It is NOT the operator's ``do_clean``, which deletes
        keys one at a time from the front of each curve -- quadratic in the curve's
        length. Measured on a production pull (205 animated prims over 4742 frames,
        8.75 M keys): the bake took 70 s and that clean was still running minutes after
        the conversion's 600 s budget expired, which is what failed the pull. Pass
        ``clean=False`` when a key reduction follows anyway.
        """
        import bpy
        from bpy_extras import anim_utils

        objects = list(objects) if objects is not None else list(bpy.data.objects)
        cached = [
            o
            for o in objects
            if any(c.type == "TRANSFORM_CACHE" for c in o.constraints)
        ]
        if not cached:
            return 0
        scene = bpy.context.scene
        start, end = frame_range or (scene.frame_start, scene.frame_end)
        previous_frame = scene.frame_current
        options = anim_utils.BakeOptions(
            only_selected=False,
            do_pose=False,
            do_object=True,
            do_visual_keying=True,
            do_constraint_clear=True,
            do_parents_clear=False,
            do_clean=False,
            do_location=True,
            do_rotation=True,
            do_scale=True,
            do_bbone=False,
            do_custom_props=False,
        )
        # Visible for the duration, or the bake reads a stale matrix: a hidden
        # object is not evaluated, constraints included (see
        # :meth:`_mute_visibility_curves`). The payload's invisible prims arrive
        # hidden and its animated ones keyed (:meth:`apply_visibility`), so on a
        # pull this is the common case, not the corner.
        revealed = _UsdUtilsInternal._reveal(cached)
        muted = _UsdUtilsInternal._mute_visibility_curves(cached)
        try:
            # Bake INTO the action each object already has: with ``None`` the engine
            # creates a new one and ASSIGNS it, discarding whatever was there
            # (measured) -- and that visibility is exactly what would be lost.
            with CoreUtils.frames_settled(scene):
                anim_utils.bake_action_objects(
                    [
                        (o, getattr(getattr(o, "animation_data", None), "action", None))
                        for o in cached
                    ],
                    frames=range(int(start), int(end) + 1),
                    bake_options=options,
                )
        finally:
            # Each restore guarded (logged, never raised): one that raises
            # skipped the rest and hid the bake's own error.
            import logging

            log = logging.getLogger(__name__)
            with ptk.CoreUtils.teardown_guard(log, "visibility curves"):
                for fc in muted:
                    fc.mute = False
            with ptk.CoreUtils.teardown_guard(log, "hidden objects"):
                _UsdUtilsInternal._restore_hidden(revealed)
            # The user's frame, after a bake that raised too: the engine puts it
            # back only when it ends. Set even when unmoved, so the restored
            # visibility evaluates.
            with ptk.CoreUtils.teardown_guard(log, "frame"):
                CoreUtils.frame_player(scene)(previous_frame)
        if clean:
            from blendertk.anim_utils._anim_utils import AnimUtils

            AnimUtils.optimize_keys(
                cached,
                value_tolerance=1e-4,
                remove_static_curves=True,
                remove_flat_keys=True,
            )
        # ``bpy.data.cache_files`` has no ``remove`` — the generic batch remover is
        # the API for this collection.
        orphans = [c for c in bpy.data.cache_files if c.users == 0]
        if orphans:
            bpy.data.batch_remove(ids=orphans)
        return len(cached)

    @staticmethod
    def honor_reset_xform_stack(
        usd_path: str, objects: Optional[List[Any]] = None
    ) -> int:
        """Stop imported objects whose prim declares ``!resetXformStack!`` from
        inheriting their ancestors' transforms. Returns the number re-rooted.

        ``!resetXformStack!`` is the USD opinion "my local transform IS my world
        transform -- ignore every ancestor". Maya's exporter writes it for a node
        driven by ``offsetParentMatrix`` (a matrix-constraint rig), whose world
        placement is authored independently of whatever DAG parent it sits under.
        **Blender's USD importer ignores the token** (measured, 5.1): it parents the
        object normally, so an ANIMATED ancestor drags it away from where the prim
        says it is -- silently, since nothing errors and the scene looks plausible.

        Measured on a production pull (14 declaring prims: 7
        dual-quaternion skinned wire looms, which the exporter could not write as
        UsdSkel and so baked to time-sampled points, plus their 7 rig IK curves).
        The looms arrived 1.0-1.4 m from where Maya has them and collapsed onto
        roughly one spot, because they share the ancestor chain that displaced them.
        With this repair each matches a fresh-mayapy reading of the source scene to
        within 0.001 m.

        The object keeps its own local transform, its parent is CLEARED, and its
        world is set to ``conversion x local`` -- the stage's own
        ``ComputeLocalToWorldTransform`` for a reset-stack prim, unit scale and
        up-axis included. The conversion is taken from a top-level imported object
        rather than reimplementing the importer's convention (meters-per-unit and
        up-axis), which is Blender's to change: the importer applies it to the ROOT
        object's transform, so that root's world is the conversion times its own
        prim ops, and dividing those ops back out leaves the conversion alone. The
        ops come from the stage, because a top-level object's ``matrix_basis`` IS
        its world (no parent, identity parent-inverse) and so cannot supply them --
        measured the hard way: dividing by ``matrix_basis`` yields the identity
        every time, which left a production pull sitting at its raw centimeter,
        Y-up coordinates, 190 m out. It is frame-independent because both factors
        move together when the root itself is animated.

        Parenting is cleared rather than re-pointed at the root because no STATIC
        parent-inverse can cancel an ANIMATED ancestor -- exactly the case this
        repair exists for. (Re-pointing looks right whenever the top of the chain
        happens to be static, and silently does nothing when it is not.) The object
        keeps its collection, so it stays where the outliner filters find it.

        Call it BEFORE any visual-keying bake (:meth:`bake_transform_caches`), which
        samples world space and would otherwise bake the displacement into keys.

        A mesh the importer bound to a skeleton (an Armature modifier) is left alone
        even when its prim declares the token: UsdSkel places skinned points through
        the skeleton, and Blender's Armature modifier deforms RELATIVE to its
        armature object, so such a mesh must keep riding the parent its armature
        rides. Freed, it lands the parent's motion away from its bones -- measured
        0.55-1.27 m on a fixture whose module moves 1 m. (The production looms above
        were point caches at the time; the Maya-side conversion now hands the
        exporter one root joint per skin, so they arrive skeleton-bound.)
        """
        import bpy
        from mathutils import Matrix
        from pxr import Usd, UsdGeom

        stage = Usd.Stage.Open(str(usd_path))
        if stage is None:
            return 0

        def _root_ops(root_obj):
            """*root_obj*'s OWN prim transform, as a Blender matrix (identity when it
            has none -- the common case, a transform-less asset root)."""
            prim = stage.GetPrimAtPath(UsdUtils.prim_path(root_obj))
            xform = UsdGeom.Xformable(prim) if prim else None
            if not xform:
                return Matrix.Identity(4)
            gf = xform.GetLocalTransformation(
                Usd.TimeCode(float(bpy.context.scene.frame_current))
            )
            # Gf is row-vector/row-major, mathutils column-vector: transpose.
            return Matrix([[gf[col][row] for col in range(4)] for row in range(4)])

        reset = set()
        for prim in stage.Traverse():
            attr = prim.GetAttribute("xformOpOrder")
            order = attr.Get() if attr else None
            if order and any("!resetXformStack!" in str(token) for token in order):
                reset.add(str(prim.GetPath()))
        if not reset:
            return 0

        objects = list(objects) if objects is not None else list(bpy.data.objects)
        # A top-level object inherits nothing, so the token is already honored
        # there; a skeleton-bound mesh is placed by its armature (docstring).
        targets = [
            obj
            for obj in objects
            if obj.parent is not None
            and UsdUtils.prim_path(obj) in reset
            and not any(
                getattr(mod, "type", "") == "ARMATURE"
                for mod in getattr(obj, "modifiers", ())
            )
        ]
        if not targets:
            return 0
        # The step before this one removes objects (the materials scope), which leaves
        # the depsgraph stale; matrix_world below must read the CURRENT evaluation.
        bpy.context.view_layer.update()
        # Resolve every target's final world BEFORE detaching any of them. Both halves
        # of this read the hierarchy -- ``prim_path`` walks the parent chain, and the
        # conversion is read off the top of it -- so freeing an ancestor that ALSO
        # declares the token would truncate its descendant's prim path (silently
        # leaving it displaced) and resolve the conversion against a detached root.
        plans = []
        for obj in targets:
            top = obj.parent
            while top.parent is not None:
                top = top.parent
            conversion = top.matrix_world @ _root_ops(top).inverted_safe()
            plans.append((obj, conversion @ obj.matrix_basis))
        for obj, world in plans:
            obj.parent = None
            obj.matrix_world = world
        return len(plans)

    @staticmethod
    def scene_settings(filepath: str) -> Dict[str, Any]:
        """The time setup a USD stage itself carries, as a (partial) ``scene`` record
        (see ``EnvUtils.SCENE_SETTINGS_KEYS``): ``fps`` from ``timeCodesPerSecond``
        and the animation range from ``startTimeCode`` / ``endTimeCode``. The
        fallback for a source with no conversion manifest — Blender's importer
        applies the range (``set_frame_range``) but never the fps. The one reading
        every application shares (``ptk.UsdLayers.clock``, through the ``pxr`` bindings
        Blender bundles), its range rounded to the whole frames a Blender scene has;
        keys the stage doesn't author are omitted and ``{}`` is returned when the stage
        can't be opened.
        """
        stated: Dict[str, Any] = dict(ptk.UsdLayers.clock(os.path.abspath(os.path.expandvars(filepath))))
        for key in ("anim_start", "anim_end"):
            if key in stated:
                stated[key] = int(round(stated[key]))
        return stated

    @staticmethod
    def export_selection_usd(filepath=None, objects=None, **usd_opts):
        """Export the selection (or *objects*) to a USD file for an external-app hand-off.

        Thin selection-only alias for :meth:`UsdUtils.export` (the USD counterpart of
        :meth:`FbxUtils.export_selection_fbx`). Reached as ``btk.UsdUtils.export_selection_usd``
        — the module is scoped class-only (a generic ``export`` would collide flat with
        ``FbxUtils.export`` under a wildcard scan).
        """
        return UsdUtils.export(
            filepath=filepath, objects=objects, selection_only=True, **usd_opts
        )
