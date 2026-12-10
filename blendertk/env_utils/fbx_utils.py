# !/usr/bin/python
# coding=utf-8
"""FBX import / export helpers — the Blender counterpart of mayatk's ``env_utils.fbx_utils``
(``btk.FbxUtils`` ↔ ``mtk.FbxUtils``).

Mirrors the module + class name and the **portable export/import** surface over
``bpy.ops.export_scene.fbx`` / ``import_scene.fbx``, including the animation-takes trio
``apply_takes`` / ``apply_takes_from_node`` / ``reset_takes`` (one AnimStack = one Unity
AnimationClip per declared take). Two intentional divergences from mayatk:

* **Takes are realized by post-processing the written file, not by exporter options.**
  Maya arms sticky global exporter state (MEL ``FBXExportSplitAnimationIntoTakes`` +
  bake-complex) that the next write consumes. Blender's exporter has no take-splitting
  concept at all — its only multi-stack modes (``bake_anim_use_nla_strips`` /
  ``bake_anim_use_all_actions``) null every object's active action and emit one stack *per
  strip/action*, so they cannot express a multi-object scene-time window (see
  ``export_fbx_bin.fbx_animations``). ``apply_takes`` therefore arms a pending-takes list
  (the Blender analog of Maya's armed exporter state), and :meth:`FbxUtils.export`
  consumes it right after the ``bpy.ops`` write by replacing the file's single scene-range
  AnimStack with one windowed AnimStack per take -- one take per shot and no whole-timeline
  take, the form Maya's write takes once its ``Take 001`` is dropped
  (``_split_animation_takes``, built on the FBX addon's own ``parse_fbx`` /
  ``encode_bin``; the same pass writes the keyed visibility the exporter cannot -- see
  ``_add_visibility_curves``). Like Maya's, the armed state applies to
  every export until ``reset_takes`` — the Scene Exporter's ``apply_declared_takes`` task
  stages that reset. What has **no** Blender analog is the kBeforeExport auto-export hook:
  ``bpy.app.handlers`` has no before-FBX-export event (the same reason ``ScriptJobManager``
  has no ``add_om_callback``), so producers publish at authoring time and the Scene
  Exporter's tasks are the pre-write refresh/arming point.
* **No MEL plugin/preset/option layer.** Maya needs ``load_plugin`` / ``set_fbx_options`` /
  ``load_preset`` because its FBX options are set out-of-band via MEL; Blender's exporter takes its
  options as direct ``bpy.ops`` keyword args, so callers just pass ``**fbx_opts``.

``import bpy`` is deferred into the call bodies so resolving the package
surface never requires a running Blender. ``export_selection_fbx`` stays exported (module-level)
as the selection-only convenience used by the Substance / Marmoset / RizomUV bridges.
"""

import os
import math
import logging
import contextlib
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

import pythontk as ptk

logger = logging.getLogger(__name__)

# Window-independent selection reader + window-supplying override for the Qt event-pump timer
# context (``bpy.context.window`` is ``None`` there — see ``_core_utils.selected_objects``). Both
# import Qt-free / bpy-deferred, so importing this module never needs a running Blender.
from blendertk.core_utils._core_utils import CoreUtils

# Blender's own defects we correct, declared once beside the probe that retires
# each. Import-safe: nothing is applied until a ``with`` block asks for it.
from blendertk.env_utils.upstream_patches import (
    KEY_INTERPOLATION,
    LIGHT_SHADOWS,
    NODE_OFFSETS,
    NODE_SETTINGS,
    PROPERTY_REPRS,
    SIBLING_ARMATURES,
    TURNED_PARENTS,
)

# Bridge/export defaults: geometry + hierarchy, modifiers applied, selection-only — the safe
# hand-off set (the same defaults the bridges relied on when this lived in ``core_utils``).
# ``EMPTY`` is load-bearing, NOT decoration: Blender's FBX exporter drops every object whose
# type is excluded and RE-ROOTS its children, so a mesh-only set silently flattens the whole
# scene graph (Blender Empties are Maya's groups) — verified live, a grp>sub>mesh chain arrives
# in Maya/Unity as two parentless meshes. Bridges that want less (Substance / Marmoset) narrow
# this explicitly; DCC hand-offs widen it (see ``BlenderExportMixin._fbx_options``).
_EXPORT_DEFAULTS = {
    "use_selection": True,
    "object_types": {"MESH", "EMPTY"},
    "use_mesh_modifiers": True,
    "mesh_smooth_type": "FACE",
    "bake_anim": False,
    # Exact baked keys, as Maya's bake: the exporter's default 1.0 thins them,
    # and the thinned curve played back drifts (a 0-5 m ease-out was 1.47e-3 m
    # off at frame 98). Not 0.0: that KEYS every channel of every shipped object,
    # static ones included (``fbx_animations_do``: ``force_key = simplify_fac ==
    # 0.0``), where this tolerance (1e-9 relative, under float32's own) keeps
    # every sample that moves and drops the channels that never do. A caller's
    # (or a preset's) own value wins.
    "bake_anim_simplify_factor": 1e-6,
    "path_mode": "AUTO",
}


class _FbxUtilsInternal(object):
    """Internal helpers for FbxUtils."""

    @staticmethod
    def _as_object_types(value):
        """Coerce an ``object_types`` value to the set ``bpy.ops`` requires.

        The enum-flag is a set to Blender, but JSON-backed option presets
        (scene_exporter's PresetStore tier) can only store a list, and a hand-edited
        preset may hold a bare string. ``set("MESH")`` would explode that into
        characters and produce a baffling enum error, so a string wraps as one item.

        Shared with :meth:`BlenderExportMixin._export_fbx`, which unions ``EMPTY`` in
        when it appends the ``data_export`` carrier — same coercion, so the two cannot
        disagree about what a caller's ``object_types`` meant.
        """
        if isinstance(value, set):
            return value
        return {value} if isinstance(value, str) else set(value or ())

    @staticmethod
    def _translate_fbx_options(options):
        """Translate Maya MEL FBX option names (``FBXExport*``) in *options* to ``export_scene.fbx``
        kwargs, returning a new dict.

        The Substance/Marmoset bridge templates are vendored verbatim from mayatk, where ``FBX_OPTIONS``
        drives ``mel.eval`` ``FBXExport*`` commands (``FbxUtils.set_fbx_options``). Those names are
        meaningless to Blender's ``bpy.ops.export_scene.fbx`` — passing one raises
        ``keyword "FBXExport…" unrecognized``. This is the Blender side of the "engine does the
        idiomatic-per-DCC translation" contract the bridges' ``_DEFAULT_FBX_OPTIONS`` documents.

        Known Maya names map to their Blender equivalent; an unmapped ``FBXExport*`` name is a Maya-only
        concept and is dropped. Every non-Maya key passes through unchanged, so Blender still validates
        real ``export_scene.fbx`` kwargs (a typo'd Blender kwarg still errors loudly). Maya translations
        are applied last so their intent wins over the Blender-native defaults regardless of dict order.
        """
        passthrough, maya = {}, {}
        for key, value in options.items():
            (maya if key.startswith("FBXExport") else passthrough)[key] = value
        for key, value in maya.items():
            if key == "FBXExportEmbeddedTextures":
                passthrough["embed_textures"] = bool(value)
                if value:  # Blender only embeds textures when the paths are copied in
                    passthrough["path_mode"] = "COPY"
            elif key == "FBXExportTangents":
                # Without a TANGENT attribute a normal-mapped glTF leaves its
                # tangent basis for the consumer to invent, and consumers
                # disagree — three.js swaps in a screen-space derivative basis
                # and flips green to compensate. Blender needs the UV map that
                # feeds it, which is what ``use_tspace`` asserts.
                passthrough["use_tspace"] = bool(value)
            # else: Maya MEL option with no Blender analog — intentionally dropped.
        return passthrough

    # ------------------------------------------------------------------
    # The deliverable's own nodes: shipped, and shipped readable
    # ------------------------------------------------------------------

    @staticmethod
    def _resolved_objects(objects) -> List[Any]:
        """*objects* as Blender objects: names resolved, the unresolvable
        dropped (:meth:`FbxUtils.export`'s tolerance), order kept, each once."""
        found, seen = [], set()
        for o in ptk.make_iterable(objects) if objects is not None else ():
            if isinstance(o, str):
                import bpy

                o = bpy.data.objects.get(o)
            if o is None:
                continue
            try:
                key = o.as_pointer()
            except (AttributeError, ReferenceError):
                continue
            if key not in seen:
                seen.add(key)
                found.append(o)
        return found

    @staticmethod
    def _is_transport_node(obj) -> bool:
        """Is *obj* a node whose payload is its CUSTOM PROPERTIES -- a
        ``data_export`` carrier (``DataNodes.is_carrier``, the record
        contract's test)?"""
        from blendertk.node_utils.data_nodes import DataNodes

        try:
            return DataNodes.is_carrier(obj.name)
        except (AttributeError, ReferenceError):
            return False

    @staticmethod
    def _force_carrier_readability(objects, options: dict) -> List[str]:
        """Force the options a shipped transport node needs to be READ.

        The ``data_export`` carrier carries its payload as custom properties,
        which Blender's exporter drops by default, on an Empty, which an ``object_types`` without ``EMPTY`` drops outright --
        either way the node arrives holding nothing, or not at all, and nothing
        says so: the failure that looks most like success. Shipping the node
        and shipping what makes it readable are one decision, so no option set
        separates them. The one shared step the Scene Exporter (before its
        settings report), the hand-off bridges and :meth:`FbxUtils.export`
        itself take, whatever its caller ran.

        Parameters:
            objects: What the write ships (objects or names).
            options: ``export_scene.fbx`` kwargs, repaired in place. An absent
                ``object_types`` is the operator's default, which admits Empties.

        Returns:
            The repairs made (``"use_custom_props=True"``,
            ``"object_types+=EMPTY"``); empty when none was needed.
        """
        nodes = _FbxUtilsInternal._resolved_objects(objects)
        if not any(_FbxUtilsInternal._is_transport_node(o) for o in nodes):
            return []
        repaired = []
        if not options.get("use_custom_props"):
            options["use_custom_props"] = True
            repaired.append("use_custom_props=True")
        if "object_types" in options:
            types = _FbxUtilsInternal._as_object_types(options["object_types"])
            if "EMPTY" not in types:
                options["object_types"] = types | {"EMPTY"}
                repaired.append("object_types+=EMPTY")
        return repaired

    @staticmethod
    def _force_rig_readability(objects, options: dict) -> List[str]:
        """Force the options a shipped articulated rig needs to be READ.

        The ``articulation`` record names each joint by its deform bone and binds
        every grabbed part under its joint (``ArticulatedRig``). An
        ``object_types`` without ``ARMATURE`` drops the armature -- the joints
        go and the parts re-root, so nothing binds -- and the exporter's default
        ``add_leaf_bones`` hangs an ``_end`` bone under every leaf joint, a node
        no record names and mayatk never writes. The step :meth:`FbxUtils.export`
        takes for every write, whatever its caller ran.

        Parameters:
            objects: What the write ships (objects or names).
            options: ``export_scene.fbx`` kwargs, repaired in place.

        Returns:
            The repairs made (``"object_types+=ARMATURE"``,
            ``"add_leaf_bones=False"``); empty when none was needed.
        """
        from blendertk.rig_utils.articulated_rig._articulated_rig import (
            ArticulatedRig,
        )

        nodes = _FbxUtilsInternal._resolved_objects(objects)
        if not any(
            getattr(o, "type", None) == "ARMATURE"
            and ArticulatedRig.DATA_ATTR in o.keys()
            for o in nodes
        ):
            return []
        repaired = []
        if "object_types" in options:
            types = _FbxUtilsInternal._as_object_types(options["object_types"])
            if "ARMATURE" not in types:
                options["object_types"] = types | {"ARMATURE"}
                repaired.append("object_types+=ARMATURE")
        if options.get("add_leaf_bones", True):
            options["add_leaf_bones"] = False
            repaired.append("add_leaf_bones=False")
        return repaired

    @staticmethod
    @contextlib.contextmanager
    def _carriers_shippable(objects):
        """Make every local ``data_export`` carrier among *objects* selectable
        for the block -- a write -- and put it back out of sight after it (one
        saved visible by an older version too).

        A selection-based write ships only what it can select, and the carrier
        is a metadata node kept out of the viewport (``DataNodes.conceal``):
        hidden (``hide_viewport``, the view layer's eye, ``hide_select``) it
        would be dropped, and in a hidden or excluded collection it cannot be selected
        at all (``select_set`` raises). So its flags are cleared and, where
        that is not enough, it is linked to the scene's root collection for the
        block. Lifted from the Scene Exporter's carrier task (2026-10-05), so
        every writer ships the carrier the same way. Any other hidden object
        stays the caller's to decide (:meth:`FbxUtils.export` drops it, and
        says so).
        """
        from blendertk.node_utils.data_nodes import DataNodes

        view_layer = CoreUtils._active_view_layer()
        undo = []
        try:
            for obj in _FbxUtilsInternal._resolved_objects(objects):
                # A linked carrier is not this file's to edit.
                if not DataNodes.is_carrier(obj.name) or getattr(obj, "library", None):
                    continue
                undo.append(_FbxUtilsInternal._reveal_carrier(obj, view_layer))
            yield
        finally:
            for restore in reversed(undo):
                restore()

    @staticmethod
    def _reveal_carrier(carrier, view_layer) -> Callable[[], None]:
        """Clear whatever hides *carrier* in *view_layer*; return the undo.

        The eye is per view layer -- the window's, the one the write selects in
        (windowless, the bare calls read the scene's default layer).
        """
        import bpy

        try:
            layer_hidden = carrier.hide_get(view_layer=view_layer)
        except RuntimeError:  # not in the layer
            layer_hidden = False
        state = (carrier.hide_select, carrier.hide_viewport, layer_hidden)
        carrier.hide_select = False
        carrier.hide_viewport = False
        try:
            if not carrier.visible_get(view_layer=view_layer):
                carrier.hide_set(False, view_layer=view_layer)
        except RuntimeError:  # not in the layer
            pass
        linked = None
        try:
            hidden = not carrier.visible_get(view_layer=view_layer)
        except RuntimeError:  # not in the layer at all
            hidden = True
        scene = view_layer.id_data if view_layer is not None else bpy.context.scene
        if hidden and carrier.name not in scene.collection.objects:
            # Its collection is hidden or excluded, which no object flag
            # overrides: link it to the root collection for the write.
            linked = scene.collection
            linked.objects.link(carrier)
            if view_layer is not None:
                view_layer.update()  # visible_get / select_set read the evaluated layer
            try:
                carrier.hide_set(False, view_layer=view_layer)
            except RuntimeError:
                pass
        if any(state) or linked is not None:
            logger.debug("%s is hidden: shown for the write.", carrier.name)

        def undo():
            try:
                if linked is not None:
                    linked.objects.unlink(carrier)
            except (RuntimeError, ReferenceError):
                pass
            try:
                # Off whatever it was: a carrier stays out of sight, and one an older
                # version left shown is put so by its first write.
                carrier.hide_select, carrier.hide_viewport = state[0], True
                if state[2]:
                    carrier.hide_set(True, view_layer=view_layer)
            except (RuntimeError, ReferenceError):
                pass  # unlinked from the layer since, or freed

        return undo

    @staticmethod
    def _shadow_source_names() -> Set[str]:
        """The sources the stored shadow record (``ptk.SceneRecords.SHADOWS``)
        has its planes follow."""
        from blendertk.node_utils.data_nodes import DataNodes

        try:
            record = ptk.SceneRecords.SHADOWS.load(DataNodes) or {}
        except Exception:  # noqa: BLE001 -- a probe must not fail a write
            return set()
        planes = record.get("planes") if isinstance(record, dict) else None
        return {
            str(plane["source"])
            for plane in planes or ()
            if isinstance(plane, dict) and plane.get("source")
        }

    @staticmethod
    def _admit_shadow_sources(objects, options: dict) -> List[Any]:
        """Let the shadow sources among *objects* through a type filter that
        excludes ``LIGHT``; return the other lights, which stay out.

        The shadow record names the source each plane follows, and a reader
        finds it by that name -- but the exporter drops every object whose type the
        filter excludes, so a SUN source never shipped and follow-source fell
        back to the baked keys. ``LIGHT`` joins the filter for the sources the
        record names; any other light in the set is left unselected, out as
        the filter left it before.

        Returns:
            The lights to leave out of the write (empty when nothing changed).
        """
        types = options.get("object_types")
        if types is None:
            return []  # the operator's default admits every light
        types = _FbxUtilsInternal._as_object_types(types)
        if "LIGHT" in types:
            return []
        lights = [o for o in objects if getattr(o, "type", None) == "LIGHT"]
        if not lights:
            return []
        sources = _FbxUtilsInternal._shadow_source_names()
        admitted = [o for o in lights if o.name in sources]
        if not admitted:
            return []
        options["object_types"] = types | {"LIGHT"}
        logger.info(
            "FBX export: the shadow source light(s) %s ship for the engine to "
            "follow (LIGHT admitted for them alone).",
            ", ".join(o.name for o in admitted),
        )
        return [o for o in lights if o.name not in sources]

    @staticmethod
    @contextlib.contextmanager
    def _range_covering(scene, takes):
        """Widen *scene*'s frame range to cover every one of *takes* for the
        block -- a write -- and give the scene its own range back after.

        Blender bakes over the scene range, and the split clamps a take to the
        span it baked, so a shot past the range shipped cut short. The Scene
        Exporter's takes task widens the range up front; a hand-off arms the
        same takes and did not, so the write guarantees it itself -- as Maya's
        ``apply_takes`` sets its bake range to cover the takes. Widened, never
        narrowed (:meth:`FbxUtils.bake_range`, the range the records describe).
        """
        original = (scene.frame_start, scene.frame_end)
        start, end = original
        for _name, take_start, take_end in FbxUtils._declared_take_bounds(takes):
            start = min(start, int(math.floor(take_start)))
            end = max(end, int(math.ceil(take_end)))
        if (start, end) == original:
            yield
            return
        scene.frame_start, scene.frame_end = start, end
        try:
            yield
        finally:
            scene.frame_start, scene.frame_end = original

    # ------------------------------------------------------------------
    # Animation-takes splitting (post-write AnimStack surgery)
    # ------------------------------------------------------------------
    #
    # Everything below operates on the parsed element tree of a just-written
    # binary FBX, using the FBX addon's own reader/writer (``parse_fbx`` /
    # ``encode_bin`` — the modules the importer and exporter themselves are
    # built on), so the machinery only exists inside a Blender runtime.

    # parse_fbx property-type byte → encode_bin.FBXElem add-method name.
    _FBX_PROP_ENCODERS = {
        ord("Z"): "add_int8",
        ord("Y"): "add_int16",
        ord("B"): "add_bool",
        ord("C"): "add_char",
        ord("I"): "add_int32",
        ord("F"): "add_float32",
        ord("D"): "add_float64",
        ord("L"): "add_int64",
        ord("R"): "add_bytes",
        ord("S"): "add_string",
        ord("b"): "add_bool_array",
        ord("c"): "add_byte_array",
        ord("i"): "add_int32_array",
        ord("l"): "add_int64_array",
        ord("f"): "add_float32_array",
        ord("d"): "add_float64_array",
    }

    @staticmethod
    def _parsed_to_encode(elem, encode_mod):
        """Rebuild a ``parse_fbx.FBXElem`` (namedtuple) as an ``encode_bin.FBXElem``.

        The two modules share the FBX property-type grammar but not an element
        class, so a parse → transform → encode round-trip needs this one walk.
        Property values come back from the parser in exactly the Python types
        the encoder's ``add_*`` methods assert on (bools, ints, floats, raw
        bytes, ``array.array`` with the matching typecode), so the dispatch is
        a straight type-code table.
        """
        out = encode_mod.FBXElem(elem.id)
        for ptype, val in zip(elem.props_type, elem.props):
            getattr(out, _FbxUtilsInternal._FBX_PROP_ENCODERS[ptype])(val)
        for child in elem.elems:
            out.elems.append(_FbxUtilsInternal._parsed_to_encode(child, encode_mod))
        return out

    @staticmethod
    def _find_elems(parent, elem_id):
        """All direct children of *parent* with id *elem_id* (parsed tree)."""
        return [e for e in parent.elems if e.id == elem_id]

    @staticmethod
    def _find_elem(parent, elem_id):
        """First direct child of *parent* with id *elem_id*, or ``None``."""
        for e in parent.elems:
            if e.id == elem_id:
                return e
        return None

    @staticmethod
    def _make_parsed(parse_mod, elem_id, props=(), props_type=b"", elems=()):
        """Construct a ``parse_fbx.FBXElem`` namedtuple from plain values."""
        return parse_mod.FBXElem(
            elem_id, list(props), bytearray(props_type), list(elems)
        )

    @staticmethod
    def _clone_parsed(parse_mod, elem):
        """Deep-copy a parsed element (prop values are immutable or replaced
        wholesale by the callers, so the prop list is copied shallow)."""
        return parse_mod.FBXElem(
            elem.id,
            list(elem.props),
            bytearray(elem.props_type),
            [_FbxUtilsInternal._clone_parsed(parse_mod, c) for c in elem.elems],
        )

    @staticmethod
    def _timestamp_props(parse_mod, entries):
        """A ``Properties70`` element holding one ``P`` timestamp per (name, ktime).

        Written explicitly (never template-relative) so a consumer needs no
        ``Definitions`` template lookup to see the take window.
        """
        ps = [
            _FbxUtilsInternal._make_parsed(
                parse_mod,
                b"P",
                [name, b"KTime", b"Time", b"", int(value)],
                b"SSSSL",
            )
            for name, value in entries
        ]
        return _FbxUtilsInternal._make_parsed(parse_mod, b"Properties70", elems=ps)

    @staticmethod
    def _sliced_curve(parse_mod, curve_elem, t0, t1, ktime_per_frame):
        """Clone *curve_elem* with its keys windowed to ktime span [t0, t1].

        The source curve is the baked scene-range take's (dense per-frame keys,
        linear interpolation, then simplified — so a long-constant span may hold
        keys only at its ends). Keys inside the window are kept; when no key
        lands on a window edge, the edge value is linearly interpolated from
        the surrounding keys and a boundary key is synthesized — exact, because
        the exporter writes these curves with linear tangents. A stepped curve
        (the Visibility curves :meth:`_add_visibility_curves` writes) holds its
        last key across the edge instead: interpolating it would invent a
        half-visible frame.
        """
        import numpy as np

        from io_scene_fbx import data_types

        clone = _FbxUtilsInternal._clone_parsed(parse_mod, curve_elem)
        kt_el = _FbxUtilsInternal._find_elem(clone, b"KeyTime")
        kv_el = _FbxUtilsInternal._find_elem(clone, b"KeyValueFloat")
        refcount_el = _FbxUtilsInternal._find_elem(clone, b"KeyAttrRefCount")
        if kt_el is None or kv_el is None:
            return clone  # degenerate curve — nothing to window

        kt = np.asarray(kt_el.props[0], dtype=np.int64)
        kv = np.asarray(kv_el.props[0], dtype=np.float64)
        flags_el = _FbxUtilsInternal._find_elem(clone, b"KeyAttrFlags")
        stepped = (
            flags_el is not None
            and len(flags_el.props[0])
            and all(
                (int(f) & _FbxUtilsInternal._KEY_INTERPOLATION_BITS)
                == _FbxUtilsInternal._KEY_CONSTANT
                for f in flags_el.props[0]
            )
        )

        def value_at(t):
            if stepped:
                return float(kv[max(int(np.searchsorted(kt, t, side="right")) - 1, 0)])
            return float(np.interp(t, kt, kv))

        eps = int(ktime_per_frame * 1e-3)  # sub-millframe tolerance
        mask = (kt >= t0 - eps) & (kt <= t1 + eps)
        new_t = list(kt[mask])
        new_v = list(kv[mask])
        # np.interp clamps outside the key range — correct here: the take
        # window is clamped to the baked span by the caller, and a constant
        # tail extends at its held value.
        if not new_t or new_t[0] > t0 + eps:
            new_t.insert(0, t0)
            new_v.insert(0, value_at(t0))
        if new_t[-1] < t1 - eps:
            new_t.append(t1)
            new_v.append(value_at(t1))

        import array as _array

        # Typecodes MUST come from the addon's data_types: encode_bin asserts
        # on them, and they are platform-dependent (Windows resolves
        # ARRAY_INT32 to 'l', Linux to 'i').
        kt_el.props[0] = _array.array(data_types.ARRAY_INT64, [int(t) for t in new_t])
        kv_el.props[0] = _array.array(
            data_types.ARRAY_FLOAT32, [float(v) for v in new_v]
        )
        if refcount_el is not None:
            refcount_el.props[0] = _array.array(data_types.ARRAY_INT32, [len(new_t)])
        return clone

    @staticmethod
    def _ktime_for(version, header_version=None, tc_definition=None):
        """ktime units per second for a file of *version* whose header is
        *header_version* and pins *tc_definition* -- exactly as the FBX
        importer resolves it. A header of version 1004+ may pin the rate
        explicitly (FBX 7700's TCDefinition opt-in): mirror the importer, or a
        pinned file gets mis-timed takes."""
        try:
            from io_scene_fbx.fbx_utils import (
                FBX_KTIME_V7,
                FBX_KTIME_V8,
                FBX_TIMECODE_DEFINITION_TO_KTIME_PER_SECOND,
            )

            ktime = FBX_KTIME_V8 if version >= 8000 else FBX_KTIME_V7
            if (
                header_version is not None
                and header_version >= 1004
                and tc_definition is not None
            ):
                ktime = FBX_TIMECODE_DEFINITION_TO_KTIME_PER_SECOND.get(
                    tc_definition, FBX_KTIME_V8
                )
        except ImportError:  # pre-4.2 addon: a single constant
            from io_scene_fbx.fbx_utils import FBX_KTIME as ktime
        return ktime

    @staticmethod
    def _file_ktime(root, version):
        """ktime units per second as the file defines them -- by file version,
        exactly as the FBX importer resolves it (:meth:`_ktime_for`)."""
        find = _FbxUtilsInternal._find_elem
        header = find(root, b"FBXHeaderExtension")
        hv = header and find(header, b"FBXHeaderVersion")
        flags = header and find(header, b"OtherFlags")
        tc = flags and find(flags, b"TCDefinition")
        return _FbxUtilsInternal._ktime_for(
            version,
            hv.props[0] if hv is not None and hv.props else None,
            tc.props[0] if tc is not None and tc.props else None,
        )

    @staticmethod
    def _read_ktime(fbx) -> float:
        """:meth:`_file_ktime` of a ``ptk.FbxFile`` -- the rate its stored key
        times count in, as the FBX importer reads them."""

        def child(record, name):
            for rec in (record or {}).get("children", ()):
                if rec["name"] == name:
                    return rec
            return None

        header = fbx.section("FBXHeaderExtension")
        hv = child(header, "FBXHeaderVersion")
        tc = child(child(header, "OtherFlags"), "TCDefinition")
        return _FbxUtilsInternal._ktime_for(
            fbx.version,
            hv["props"][0] if hv and hv["props"] else None,
            tc["props"][0] if tc and tc["props"] else None,
        )

    @staticmethod
    def _file_frame_scale(root, version):
        """(fps, ktime_per_second) as the file itself defines them.

        fps comes from the ``GlobalSettings`` ``CustomFrameRate`` property the
        exporter always writes; the ktime rate follows the file version
        (:meth:`_file_ktime`).
        """
        ktime = _FbxUtilsInternal._file_ktime(root, version)
        fps = None
        gs = _FbxUtilsInternal._find_elem(root, b"GlobalSettings")
        props = gs and _FbxUtilsInternal._find_elem(gs, b"Properties70")
        for p in props.elems if props else ():
            if p.id == b"P" and p.props and p.props[0] == b"CustomFrameRate":
                fps = float(p.props[-1])
                break
        if not fps or fps <= 0:
            import bpy

            r = bpy.context.scene.render
            fps = r.fps / r.fps_base
        return fps, ktime

    # ---- shared tree edits ---------------------------------------------------

    @staticmethod
    def _uid_allocator(objects_el):
        """A ``new_uid()`` handing out uids no object of *objects_el* holds."""
        existing = {
            e.props[0]
            for e in objects_el.elems
            if e.props and isinstance(e.props[0], int)
        }
        counter = [max(existing) if existing else 1]

        def new_uid():
            while True:
                counter[0] += 1
                if counter[0] >= 2**63 - 1:
                    counter[0] = 1
                if counter[0] not in existing:
                    break
            existing.add(counter[0])
            return counter[0]

        return new_uid

    @staticmethod
    def _connection(parse_mod, kind, child_uid, parent_uid, prop=None):
        """A ``Connections`` ``C`` element: ``OO``, or ``OP`` onto *prop*."""
        props = [kind, child_uid, parent_uid]
        if prop is not None:
            props.append(prop)
        return _FbxUtilsInternal._make_parsed(
            parse_mod, b"C", props, b"SLLS" if prop is not None else b"SLL"
        )

    @staticmethod
    def _take_element(parse_mod, name_b, t0, t1):
        """A ``Takes`` entry for the stack *name_b* over ktime ``[t0, t1]``."""
        make = _FbxUtilsInternal._make_parsed
        return make(
            parse_mod,
            b"Take",
            [name_b],
            b"S",
            [
                make(parse_mod, b"FileName", [name_b + b".tak"], b"S"),
                make(parse_mod, b"LocalTime", [t0, t1], b"LL"),
                make(parse_mod, b"ReferenceTime", [t0, t1], b"LL"),
            ],
        )

    #: What the exporter declares in ``Definitions`` for each animation object
    #: type -- its property template as ``(type codes, values)`` rows, copied
    #: from a Blender 5.1 write -- for a file it wrote with nothing animated,
    #: where a stack added after the write has to be declared as the exporter
    #: would have declared it.
    _ANIM_TEMPLATES = {
        b"AnimationStack": (
            b"FbxAnimStack",
            (
                (b"SSSSS", (b"Description", b"KString", b"", b"", b"")),
                (b"SSSSL", (b"LocalStart", b"KTime", b"Time", b"", 0)),
                (b"SSSSL", (b"LocalStop", b"KTime", b"Time", b"", 0)),
                (b"SSSSL", (b"ReferenceStart", b"KTime", b"Time", b"", 0)),
                (b"SSSSL", (b"ReferenceStop", b"KTime", b"Time", b"", 0)),
            ),
        ),
        b"AnimationLayer": (
            b"FbxAnimLayer",
            (
                (b"SSSSD", (b"Weight", b"Number", b"", b"A", 100.0)),
                (b"SSSSI", (b"Mute", b"bool", b"", b"", 0)),
                (b"SSSSI", (b"Solo", b"bool", b"", b"", 0)),
                (b"SSSSI", (b"Lock", b"bool", b"", b"", 0)),
                (b"SSSSDDD", (b"Color", b"ColorRGB", b"Color", b"", 0.8, 0.8, 0.8)),
                (b"SSSSI", (b"BlendMode", b"enum", b"", b"", 0)),
                (b"SSSSI", (b"RotationAccumulationMode", b"enum", b"", b"", 0)),
                (b"SSSSI", (b"ScaleAccumulationMode", b"enum", b"", b"", 0)),
                (b"SSSSL", (b"BlendModeBypass", b"ULongLong", b"", b"", 0)),
            ),
        ),
        b"AnimationCurveNode": (
            b"FbxAnimCurveNode",
            ((b"SSSS", (b"d", b"Compound", b"", b"")),),
        ),
        b"AnimationCurve": (None, ()),
    }

    @staticmethod
    def _count_definitions(parse_mod, root, added) -> None:
        """Keep ``Definitions`` honest after objects were added: each type's
        ``Count`` and the total grow by *added* (``{object type: n}``), and a
        type the file did not declare is declared with the exporter's
        template (:attr:`_ANIM_TEMPLATES`)."""
        find, make = _FbxUtilsInternal._find_elem, _FbxUtilsInternal._make_parsed
        defs = find(root, b"Definitions")
        if defs is None:
            return
        declared = {
            ot.props[0]: ot
            for ot in _FbxUtilsInternal._find_elems(defs, b"ObjectType")
            if ot.props
        }
        total = 0
        for kind, n in added.items():
            if not n:
                continue
            total += n
            ot = declared.get(kind)
            if ot is not None:
                count = find(ot, b"Count")
                if count is not None:
                    count.props[0] += n
                continue
            template, rows = _FbxUtilsInternal._ANIM_TEMPLATES.get(kind, (None, ()))
            elems = [make(parse_mod, b"Count", [n], b"I")]
            if template is not None:
                props = [
                    make(parse_mod, b"P", list(values), codes) for codes, values in rows
                ]
                elems.append(
                    make(
                        parse_mod,
                        b"PropertyTemplate",
                        [template],
                        b"S",
                        [make(parse_mod, b"Properties70", elems=props)],
                    )
                )
            defs.elems.append(make(parse_mod, b"ObjectType", [kind], b"S", elems))
        total_el = find(defs, b"Count")
        if total_el is not None:
            total_el.props[0] += total

    @staticmethod
    def _rewrite_animation(
        filepath, takes=None, visibility=None, frame_range=None, scene_name=None
    ) -> int:
        """Rewrite *filepath* in place: the keyed visibility added
        (:meth:`_add_visibility_curves`), then the armed takes split out
        (:meth:`_split_animation_takes`) -- in that order, so every take
        carries its window of the visibility -- through ONE parse and ONE
        encode of the FBX addon's own ``parse_fbx`` / ``encode_bin``.

        Returns:
            The number of takes written (0: none armed, or nothing to split).
        """
        from io_scene_fbx import parse_fbx, encode_bin

        root, version = parse_fbx.parse(filepath)
        changed = False
        if visibility:
            changed = bool(
                _FbxUtilsInternal._add_visibility_curves(
                    parse_fbx, root, version, visibility, frame_range, scene_name
                )
            )
        split = 0
        if takes:
            split = _FbxUtilsInternal._split_animation_takes(
                parse_fbx, root, version, takes, os.path.basename(filepath)
            )
        if changed or split:
            enc_root = encode_bin.FBXElem(b"")
            for child in root.elems:
                enc_root.elems.append(
                    _FbxUtilsInternal._parsed_to_encode(child, encode_bin)
                )
            encode_bin.write(filepath, enc_root, version)
        return split

    # ---- keyed visibility: the FBX's own Visibility channel ------------------
    #
    # Blender's exporter bakes transforms, shape keys and camera lenses and
    # writes NO visibility animation, so a keyed ``hide_render`` never left
    # the file: the GLB rebuilds it from the ``render_effects`` record, but
    # Unity -- which imports a node's animated FBX ``Visibility`` as its
    # Renderer's ``m_Enabled``, the curve Maya's exporter writes -- got
    # nothing for an object with no opacity channel to carry it.

    #: ``KeyAttrFlags`` of a stepped key: interpolation-mode bit 1
    #: (``eInterpolationConstant``; linear is bit 2, cubic bit 3).
    _KEY_CONSTANT = 1 << 1
    #: The interpolation-mode bits of ``KeyAttrFlags``.
    _KEY_INTERPOLATION_BITS = 0x0E
    #: The per-key data words the exporter writes beside its flags
    #: (``export_fbx_bin``): FBX expects four, whatever the mode reads.
    _KEY_ATTR_DATA = (0.0, 0.0, 9.419963346924634e-30, 0.0)

    @staticmethod
    def _visibility_curves(objects, start, end) -> Dict[str, list]:
        """``{FBX model name: [(frame, visible), ...]}`` for each of *objects*
        whose render visibility is keyed.

        ``hide_render`` is the channel -- the one the ``render_effects``
        record publishes and :class:`RenderEffects` mirrors an opacity onto --
        read off the object's own action, sampled on every frame of
        ``[start, end]`` (the frames the write baked) and reduced to the first
        frame, each step and the last frame. 1.0 is visible, as FBX's
        ``Visibility`` reads. Model names are the exporter's own
        (``io_scene_fbx.fbx_utils.get_bid_name``).
        """
        from io_scene_fbx.fbx_utils import get_bid_name

        from blendertk.anim_utils._anim_utils import AnimUtils

        start, end = int(start), int(end)
        curves: Dict[str, list] = {}
        for obj in objects:
            try:
                fc = next(
                    (
                        f
                        for f in AnimUtils.get_fcurves([obj])
                        if f.data_path == "hide_render"
                        and not f.mute
                        and len(f.keyframe_points)
                    ),
                    None,
                )
                name = get_bid_name(obj)
            except (AttributeError, ReferenceError):
                continue  # not an object, or removed since
            if fc is None:
                continue
            keys = []
            for frame in range(start, end + 1):
                visible = 0.0 if fc.evaluate(frame) >= 0.5 else 1.0
                if not keys or keys[-1][1] != visible:
                    keys.append((frame, visible))
            if keys and keys[-1][0] != end:
                keys.append((end, keys[-1][1]))
            if keys:
                curves[name] = keys
        return curves

    @staticmethod
    def _scene_range_layer(parse_mod, root, frame_range, scene_name, per_frame):
        """The layer of the file's one scene-range stack, or ``None``.

        A write with nothing else animated holds no stack at all (the
        exporter writes none), so one is added over *frame_range* -- named
        *scene_name*, as the exporter names its own -- with its layer, its
        ``Takes`` entry and its ``Definitions``. Several stacks (the
        multi-stack modes :meth:`FbxUtils.scene_range_take` turns off) is not a
        shape this extends.
        """
        find, finds = _FbxUtilsInternal._find_elem, _FbxUtilsInternal._find_elems
        make = _FbxUtilsInternal._make_parsed
        objects_el = find(root, b"Objects")
        conns_el = find(root, b"Connections")
        if objects_el is None or conns_el is None:
            return None
        stacks = finds(objects_el, b"AnimationStack")
        if len(stacks) > 1:
            return None
        if stacks:
            layers = {
                e.props[0] for e in finds(objects_el, b"AnimationLayer") if e.props
            }
            stack_uid = stacks[0].props[0]
            return next(
                (
                    c.props[1]
                    for c in conns_el.elems
                    if c.id == b"C"
                    and len(c.props) > 2
                    and c.props[0] == b"OO"
                    and c.props[2] == stack_uid
                    and c.props[1] in layers
                ),
                None,
            )
        if frame_range is None or not scene_name:
            return None
        new_uid = _FbxUtilsInternal._uid_allocator(objects_el)
        t0 = int(round(frame_range[0] * per_frame))
        t1 = int(round(frame_range[1] * per_frame))
        name_b = str(scene_name).encode("utf-8")
        stack_uid, layer_uid = new_uid(), new_uid()
        objects_el.elems.append(
            make(
                parse_mod,
                b"AnimationStack",
                [stack_uid, name_b + b"\x00\x01AnimStack", b""],
                b"LSS",
                [
                    _FbxUtilsInternal._timestamp_props(
                        parse_mod,
                        [
                            (b"LocalStart", t0),
                            (b"LocalStop", t1),
                            (b"ReferenceStart", t0),
                            (b"ReferenceStop", t1),
                        ],
                    )
                ],
            )
        )
        objects_el.elems.append(
            make(
                parse_mod,
                b"AnimationLayer",
                [layer_uid, name_b + b"\x00\x01AnimLayer", b""],
                b"LSS",
            )
        )
        conns_el.elems.append(
            _FbxUtilsInternal._connection(parse_mod, b"OO", layer_uid, stack_uid)
        )
        takes_el = find(root, b"Takes")
        if takes_el is not None:
            takes_el.elems.append(
                _FbxUtilsInternal._take_element(parse_mod, name_b, t0, t1)
            )
        _FbxUtilsInternal._count_definitions(
            parse_mod, root, {b"AnimationStack": 1, b"AnimationLayer": 1}
        )
        return layer_uid

    @staticmethod
    def _add_visibility_curves(
        parse_mod, root, version, curves, frame_range=None, scene_name=None
    ) -> int:
        """Animate each named Model's ``Visibility`` in the scene-range stack.

        *curves* is :meth:`_visibility_curves`' ``{model name: [(frame,
        visible), ...]}``. Each becomes one ``AnimationCurveNode`` and one
        stepped ``AnimationCurve`` on the stack's layer -- the shape Maya's
        exporter writes, so a take split clones and windows it like any other
        curve (:meth:`_sliced_curve` holds a stepped one across a window edge)
        -- and the Model's ``Visibility`` property is flagged animated.
        Names the file carries no Model for (a type the filter dropped) are
        skipped.

        Returns:
            The number of curves written.
        """
        import array

        from io_scene_fbx import data_types
        from io_scene_fbx.fbx_utils import FBX_ANIM_KEY_VERSION

        find, finds = _FbxUtilsInternal._find_elem, _FbxUtilsInternal._find_elems
        make = _FbxUtilsInternal._make_parsed
        objects_el = find(root, b"Objects")
        conns_el = find(root, b"Connections")
        if objects_el is None or conns_el is None:
            return 0
        models = {}
        for e in finds(objects_el, b"Model"):
            if len(e.props) > 1 and isinstance(e.props[1], bytes):
                label = e.props[1].split(b"\x00\x01")[0].decode("utf-8", "replace")
                models.setdefault(label, e)
        wanted = [
            (models[name], keys) for name, keys in curves.items() if name in models
        ]
        if not wanted:
            return 0

        fps, ktime = _FbxUtilsInternal._file_frame_scale(root, version)
        per_frame = ktime / fps
        layer_uid = _FbxUtilsInternal._scene_range_layer(
            parse_mod, root, frame_range, scene_name, per_frame
        )
        if layer_uid is None:
            logger.warning(
                "Keyed visibility not written: the FBX holds no single "
                "scene-range AnimStack to carry it."
            )
            return 0

        new_uid = _FbxUtilsInternal._uid_allocator(objects_el)
        conn = _FbxUtilsInternal._connection
        for model, keys in wanted:
            first = float(keys[0][1])
            node_uid, curve_uid = new_uid(), new_uid()
            objects_el.elems.append(
                make(
                    parse_mod,
                    b"AnimationCurveNode",
                    [node_uid, b"Visibility\x00\x01AnimCurveNode", b""],
                    b"LSS",
                    [
                        make(
                            parse_mod,
                            b"Properties70",
                            elems=[
                                make(
                                    parse_mod,
                                    b"P",
                                    [b"d|Visibility", b"Number", b"", b"A", first],
                                    b"SSSSD",
                                )
                            ],
                        )
                    ],
                )
            )
            # Typecodes from the addon's data_types: encode_bin asserts on
            # them, and they are platform-dependent (see _sliced_curve).
            objects_el.elems.append(
                make(
                    parse_mod,
                    b"AnimationCurve",
                    [curve_uid, b"\x00\x01AnimCurve", b""],
                    b"LSS",
                    [
                        make(parse_mod, b"Default", [first], b"D"),
                        make(parse_mod, b"KeyVer", [FBX_ANIM_KEY_VERSION], b"I"),
                        make(
                            parse_mod,
                            b"KeyTime",
                            [
                                array.array(
                                    data_types.ARRAY_INT64,
                                    [int(round(f * per_frame)) for f, _v in keys],
                                )
                            ],
                            b"l",
                        ),
                        make(
                            parse_mod,
                            b"KeyValueFloat",
                            [
                                array.array(
                                    data_types.ARRAY_FLOAT32,
                                    [float(v) for _f, v in keys],
                                )
                            ],
                            b"f",
                        ),
                        make(
                            parse_mod,
                            b"KeyAttrFlags",
                            [
                                array.array(
                                    data_types.ARRAY_INT32,
                                    [_FbxUtilsInternal._KEY_CONSTANT],
                                )
                            ],
                            b"i",
                        ),
                        make(
                            parse_mod,
                            b"KeyAttrDataFloat",
                            [
                                array.array(
                                    data_types.ARRAY_FLOAT32,
                                    _FbxUtilsInternal._KEY_ATTR_DATA,
                                )
                            ],
                            b"f",
                        ),
                        make(
                            parse_mod,
                            b"KeyAttrRefCount",
                            [array.array(data_types.ARRAY_INT32, [len(keys)])],
                            b"i",
                        ),
                    ],
                )
            )
            model_uid = model.props[0]
            # extend, never +=: the element is a namedtuple, and += rebinds it.
            conns_el.elems.extend(
                [
                    conn(parse_mod, b"OO", node_uid, layer_uid),
                    conn(parse_mod, b"OP", node_uid, model_uid, b"Visibility"),
                    conn(parse_mod, b"OP", curve_uid, node_uid, b"d|Visibility"),
                ]
            )
            # Flag the property animated ("A+", what the exporter writes for
            # the transforms it animates), at the value the curve opens on.
            props70 = find(model, b"Properties70")
            if props70 is None:
                props70 = make(parse_mod, b"Properties70")
                model.elems.append(props70)
            vis = next(
                (
                    p
                    for p in props70.elems
                    if p.id == b"P" and p.props and p.props[0] == b"Visibility"
                ),
                None,
            )
            if vis is None:
                props70.elems.append(
                    make(
                        parse_mod,
                        b"P",
                        [b"Visibility", b"Visibility", b"", b"A+", first],
                        b"SSSSD",
                    )
                )
            else:
                vis.props[3] = b"A+"
                if len(vis.props) > 4 and vis.props_type[4] == ord("D"):
                    vis.props[4] = first
        _FbxUtilsInternal._count_definitions(
            parse_mod,
            root,
            {b"AnimationCurveNode": len(wanted), b"AnimationCurve": len(wanted)},
        )
        logger.info(
            "Keyed visibility written as the FBX Visibility channel: "
            + ", ".join(
                model.props[1].split(b"\x00\x01")[0].decode("utf-8", "replace")
                for model, _keys in wanted
            )
        )
        return len(wanted)

    # ---- the take split ------------------------------------------------------

    @staticmethod
    def _split_animation_takes(parse_mod, root, version, takes, label="") -> int:
        """Replace the scene-range AnimStack with one windowed stack per take.

        The parsed file carries the exporter's single baked scene-range
        AnimStack (the ``_force_scene_range_take`` invariant). For each
        ``(name, start, end)`` take the stack graph — stack, layer(s), curve
        nodes, curves — is cloned with fresh uids, the curves' keys windowed to
        the take's span (kept in absolute scene time, as Maya's split takes
        are, so a take keeps its shot's place on the timeline), and a
        ``Takes`` entry added.

        The scene-range stack then GOES, with its graph and its ``Takes``
        entry: a file of shots carries one take per shot and no whole-timeline
        take (2026-11-05, the one form both DCCs write -- Maya drops its
        ``Take 001`` after the write, ``ship_declared_takes``). The GLB built
        from the file converts each take as one clip, and Unity imports one
        clip per take.

        Take windows are clamped to the baked span — content beyond
        it cannot exist in the source curves; the Scene Exporter's
        ``apply_declared_takes`` task widens the scene range up front so
        clamping never bites on that path.

        Returns the number of takes written; 0 (tree untouched) when the file
        holds no single baked AnimStack to split -- none at all where nothing
        moves, whose takes ``ptk.FbxMedia.hold_takes`` adds after.
        """
        find, finds = _FbxUtilsInternal._find_elem, _FbxUtilsInternal._find_elems
        objects_el = find(root, b"Objects")
        conns_el = find(root, b"Connections")
        takes_el = find(root, b"Takes")
        stacks = finds(objects_el, b"AnimationStack") if objects_el else []
        if conns_el is not None and not stacks:
            return 0  # nothing moves: the takes are added after (FbxMedia.hold_takes)
        if conns_el is None or len(stacks) != 1:
            logger.warning(
                f"Cannot split animation takes: expected one baked AnimStack in "
                f"{label or 'the FBX'}, found {len(stacks)} "
                "(was the write made with bake_anim enabled?). File left as written."
            )
            return 0

        fps, ktime = _FbxUtilsInternal._file_frame_scale(root, version)
        ktime_per_frame = ktime / fps

        # ---- index the existing stack graph off the Connections table ----
        stack = stacks[0]
        stack_uid = stack.props[0]
        oo, op = {}, {}  # child uid → [conn elem] by connection kind
        for c in conns_el.elems:
            if c.id != b"C" or not c.props:
                continue
            (oo if c.props[0] == b"OO" else op).setdefault(c.props[1], []).append(c)

        def children_of(parent_uid, pool):
            return [
                uid
                for uid, conns in pool.items()
                if any(c.props[2] == parent_uid for c in conns)
            ]

        def conn(kind, child_uid, parent_uid, prop=None):
            return _FbxUtilsInternal._connection(
                parse_mod, kind, child_uid, parent_uid, prop
            )

        layer_uids = [
            e.props[0]
            for e in finds(objects_el, b"AnimationLayer")
            if e.props[0] in children_of(stack_uid, oo)
        ]
        by_uid = {e.props[0]: e for e in objects_el.elems if e.props}
        cn_uids = [
            uid
            for luid in layer_uids
            for uid in children_of(luid, oo)
            if by_uid.get(uid) is not None and by_uid[uid].id == b"AnimationCurveNode"
        ]
        curve_uids = [
            uid
            for cnuid in cn_uids
            for uid in children_of(cnuid, op)
            if by_uid.get(uid) is not None and by_uid[uid].id == b"AnimationCurve"
        ]

        # Baked span (for window clamping) off the stack's own key data: the
        # union of every curve's first/last key time.
        span_lo = span_hi = None
        for u in curve_uids:
            kt_el = find(by_uid[u], b"KeyTime")
            if kt_el is None or not len(kt_el.props[0]):
                continue
            lo, hi = int(kt_el.props[0][0]), int(kt_el.props[0][-1])
            span_lo = lo if span_lo is None else min(span_lo, lo)
            span_hi = hi if span_hi is None else max(span_hi, hi)

        new_uid = _FbxUtilsInternal._uid_allocator(objects_el)

        # ---- build the per-take clones ----
        new_objects, new_conns, new_takes = [], [], []
        clamped = []
        for name, start, end in takes:
            c_start, c_end = float(start), float(end)
            if span_lo is not None:
                c_start = max(c_start, span_lo / ktime_per_frame)
                c_end = max(min(c_end, span_hi / ktime_per_frame), c_start)
            if (c_start, c_end) != (float(start), float(end)):
                clamped.append(name)
            t0 = int(round(c_start * ktime_per_frame))
            t1 = int(round(c_end * ktime_per_frame))
            name_b = name.encode("utf-8")

            s_uid = new_uid()
            new_objects.append(
                _FbxUtilsInternal._make_parsed(
                    parse_mod,
                    b"AnimationStack",
                    [s_uid, name_b + b"\x00\x01AnimStack", b""],
                    b"LSS",
                    [
                        _FbxUtilsInternal._timestamp_props(
                            parse_mod,
                            [
                                (b"LocalStart", t0),
                                (b"LocalStop", t1),
                                (b"ReferenceStart", t0),
                                (b"ReferenceStop", t1),
                            ],
                        )
                    ],
                )
            )
            for luid in layer_uids:
                l_uid = new_uid()
                layer_clone = _FbxUtilsInternal._clone_parsed(parse_mod, by_uid[luid])
                layer_clone.props[0] = l_uid
                layer_clone.props[1] = name_b + b"\x00\x01AnimLayer"
                new_objects.append(layer_clone)
                new_conns.append(conn(b"OO", l_uid, s_uid))
                for cnuid in children_of(luid, oo):
                    if cnuid not in cn_uids:
                        continue
                    cn_uid = new_uid()
                    cn_clone = _FbxUtilsInternal._clone_parsed(parse_mod, by_uid[cnuid])
                    cn_clone.props[0] = cn_uid
                    new_objects.append(cn_clone)
                    new_conns.append(conn(b"OO", cn_uid, l_uid))
                    # Replicate the node → animated-property links.
                    for c in op.get(cnuid, []):
                        new_conns.append(conn(b"OP", cn_uid, c.props[2], c.props[3]))
                    for cuid in children_of(cnuid, op):
                        if cuid not in curve_uids:
                            continue
                        curve_clone = _FbxUtilsInternal._sliced_curve(
                            parse_mod, by_uid[cuid], t0, t1, ktime_per_frame
                        )
                        c_uid = new_uid()
                        curve_clone.props[0] = c_uid
                        new_objects.append(curve_clone)
                        for c in op[cuid]:
                            if c.props[2] != cnuid:
                                continue
                            new_conns.append(conn(b"OP", c_uid, cn_uid, c.props[3]))

            new_takes.append(_FbxUtilsInternal._take_element(parse_mod, name_b, t0, t1))

        if clamped:
            logger.warning(
                f"{len(clamped)} take window(s) extended past the baked "
                f"animation span and were clamped to it: {', '.join(clamped)}"
            )

        # ---- the scene-range stack graph goes, the take clones take its place ----
        stack_name = stack.props[1].split(b"\x00\x01")[0]
        gone = {stack_uid, *layer_uids, *cn_uids, *curve_uids}
        objects_el.elems[:] = [
            e for e in objects_el.elems if not (e.props and e.props[0] in gone)
        ]
        conns_el.elems[:] = [
            c
            for c in conns_el.elems
            if not (
                c.id == b"C"
                and len(c.props) >= 3
                and (c.props[1] in gone or c.props[2] in gone)
            )
        ]
        objects_el.elems.extend(new_objects)
        conns_el.elems.extend(new_conns)
        if takes_el is not None:
            takes_el.elems[:] = [
                take
                for take in takes_el.elems
                if not (take.id == b"Take" and take.props and take.props[0] == stack_name)
            ]
            takes_el.elems.extend(new_takes)
            current = find(takes_el, b"Current")
            if current is not None and current.props and new_takes:
                if current.props[0] == stack_name:
                    current.props[0] = new_takes[0].props[0]
        n = len(takes)
        _FbxUtilsInternal._count_definitions(
            parse_mod,
            root,
            {
                b"AnimationStack": n - 1,
                b"AnimationLayer": (n - 1) * len(layer_uids),
                b"AnimationCurveNode": (n - 1) * len(cn_uids),
                b"AnimationCurve": (n - 1) * len(curve_uids),
            },
        )
        logger.info(
            f"Split animation into {n} take(s), the ones the shots hold, in place "
            "of the whole timeline: " + ", ".join(name for name, _s, _e in takes)
        )
        return n

    # ---- import: every take's animation -----------------------------------

    #: The ID collection behind each ``ActionSlot.target_id_type`` the FBX
    #: importer animates (objects; shape keys, cameras and materials on data).
    _ANIMATED_ID_COLLECTIONS = {
        "OBJECT": "objects",
        "KEY": "shape_keys",
        "CAMERA": "cameras",
        "MATERIAL": "materials",
    }

    @staticmethod
    @contextlib.contextmanager
    def _cloud_images_named():
        """The importer names a cloud-only texture without opening it: Blender reads a
        file it loads, which downloads it, and a transfer needs only its path.

        While it runs, each such image is of an empty file of its name (a stand-in),
        so what the importer asks of one opens nothing: a transparency map's channels,
        read to wire it, and a diffuse map's depth, read to take its alpha (measured
        on 5.1.2 by access times: both opened their files). It reads no data there, as
        from a file it cannot read: the map's color is wired and no alpha taken. Then
        each image of a stand-in, a copy the importer made included, names its file,
        read when something shows it (the USD pull's way, ``ptk.UsdLayers.redirected``).
        """
        import bpy
        from bpy_extras import image_utils

        load = image_utils.load_image
        with ptk.TempArtifacts("btk_fbx_cloud", policy="scoped") as scratch:
            named = {}

            def stand_in(imagepath, *args, **kwargs):
                if not ptk.FileUtils.is_cloud_placeholder(imagepath):
                    return load(imagepath, *args, **kwargs)
                # A folder each (``dir_path`` mints one a call): two maps may share a name.
                here = os.path.join(scratch.dir_path(), os.path.basename(imagepath))
                open(here, "wb").close()
                named[os.path.normcase(here)] = os.path.normpath(imagepath)
                return bpy.data.images.load(here)

            image_utils.load_image = stand_in
            try:
                yield
            finally:
                image_utils.load_image = load
                for image in bpy.data.images if named else ():
                    file = named.get(os.path.normcase(os.path.normpath(bpy.path.abspath(image.filepath))))
                    if file:
                        image.filepath = file

    @staticmethod
    def _take_layout(filepath: str, log: logging.Logger) -> Tuple[Any, Any]:
        """``(ptk.FbxFile, its take_layout())`` of *filepath*, its curve arrays
        read once -- the channels the importer drops are read off the same
        file (:meth:`_land_channels`). ``(None, None)`` where the reader cannot
        read it -- an ASCII or damaged file reaches the importer as it is, and
        the importer reports it.  Whatever the read trips on (a parser error
        on an odd file, not only the reader's ``ValueError``): the layout only
        refines the import, so the importer's own take rule runs, as before
        the layout was read (mayatk's ``_take_layout``)."""
        if not ptk.FbxFile.is_fbx(filepath):
            return None, None
        try:
            fbx = ptk.FbxFile.load(
                filepath, decode_arrays=ptk.FbxFile.CURVE_ARRAYS, raw_payloads=False
            )
            return fbx, fbx.take_layout()
        except Exception as error:  # noqa: BLE001 - only refines the import
            log.warning(
                f"FBX {os.path.basename(filepath)}: its takes cannot be read "
                f"({error}); it imports as written.",
                exc_info=not isinstance(error, ValueError),
            )
            return None, None

    @staticmethod
    def _take_source(
        filepath: str,
        layout: Dict[str, Any],
        parked: List[str],
        scratch: Callable[[], str],
    ) -> Tuple[str, Optional[str]]:
        """``(file the importer reads, the take that plays in it)``.

        That file holds exactly the takes that matter: the live ones as ONE
        (``ptk.FbxMedia.merge_takes`` where the file splits them), then each
        *parked* take whole as its own stack (``keep=``). Anything else -- a
        covering take's slices, an empty take, a take left out -- is dropped
        from a *scratch* copy (``drop_takes``), so the importer builds no action
        only to have it thrown away. The file itself when nothing is to go.
        """
        live = list(layout["live"])
        if not live:
            return filepath, None
        if len(live) > 1:
            name = ptk.FbxMedia.MERGED_TAKE
            if name in parked:  # a parked take already bears it
                name = None
            report = ptk.FbxMedia.merge_takes(
                filepath, scratch(), takes=live, name=name, keep=parked
            )
            return report["path"], report["take"]
        drop = [
            row["name"]
            for row in layout["takes"]
            if row["name"] not in live and row["name"] not in parked
        ]
        if not drop:
            return filepath, live[0]
        path = scratch()
        ptk.FbxMedia.drop_takes(filepath, path, names=drop)
        return path, live[0]

    @classmethod
    def _take_actions(
        cls, actions: Iterable[Any], takes: Iterable[str]
    ) -> Tuple[Dict[str, List[Tuple[Any, Any]]], List[Any]]:
        """``({take: [(id, action)]}, unmatched)`` for actions the importer made.

        It names each ``<id>|<take>`` (``<id>|<take>|<layer>`` where the layer
        is named otherwise; Blender suffixes ``.001`` on a clash) and gives it
        one slot of the animated ID's type -- which names the collection the
        prefix resolves in, so an object and its mesh sharing a name never mix.
        """
        import re
        import bpy

        takes = sorted(set(takes), key=len, reverse=True)
        found: Dict[str, List[Tuple[Any, Any]]] = {take: [] for take in takes}
        unmatched: List[Any] = []
        for action in actions:
            slots = getattr(action, "slots", None)
            id_type = slots[0].target_id_type if slots and len(slots) else "OBJECT"
            pool = getattr(
                bpy.data, cls._ANIMATED_ID_COLLECTIONS.get(id_type, ""), None
            )
            hit = None
            for name in dict.fromkeys(
                (action.name, re.sub(r"\.\d+$", "", action.name))
            ):
                for take in takes if pool is not None else ():
                    marker = f"|{take}"
                    at = name.find(marker)
                    while at > 0 and hit is None:
                        rest = name[at + len(marker) :]
                        owner = pool.get(name[:at])
                        if owner is not None and (not rest or rest.startswith("|")):
                            hit = (take, owner)
                        at = name.find(marker, at + 1)
                    if hit:
                        break
                if hit:
                    break
            if hit:
                found[hit[0]].append((hit[1], action))
            else:
                unmatched.append(action)
        return found, unmatched

    @classmethod
    def _settle_takes(
        cls,
        filepath: str,
        new_actions: List[Any],
        play: Optional[str],
        parked: List[str],
        log: logging.Logger,
    ) -> List[str]:
        """After the import: every animated ID plays *play*'s action, and each
        *parked* take is stashed WHOLE into Key Stash, its actions removed.

        The importer assigned each ID the first stack (in file order) keying it
        -- a parked take where it precedes the live one. Returns the parked
        takes Key Stash took (one clip each).
        """
        by_take, unmatched = cls._take_actions(new_actions, [play] + parked)
        # IDs hash by their pointer; a wrapper is fresh on every access, so
        # never compare them by identity.
        live = {owner for owner, _a in by_take.get(play, ())}
        for owner, action in by_take.get(play, ()):
            ad = owner.animation_data or owner.animation_data_create()
            ad.action = action
            ad.action_slot = action.slots[0]
        for take in parked:  # keyed ONLY by a parked take: plays nothing
            for owner, action in by_take[take]:
                ad = owner.animation_data
                if owner not in live and ad is not None and ad.action == action:
                    ad.action = None

        import bpy

        stashed: List[str] = []
        active = FbxUtils.hook("take_stash") if parked else None
        if parked and active is None:
            log.warning(
                f"Key Stash is unavailable: {', '.join(map(repr, parked))} left out "
                "of the import."
            )
        store = active() if active else None
        for take in parked:
            if store is None:
                for _owner, action in by_take[take]:
                    bpy.data.actions.remove(action)
                continue
            pairs = [
                (o, a) for o, a in by_take[take] if isinstance(o, bpy.types.Object)
            ]
            others = [
                o.name for o, _a in by_take[take] if not isinstance(o, bpy.types.Object)
            ]
            if others:
                log.warning(
                    f"FBX {os.path.basename(filepath)}: take {take!r} also keys "
                    f"{', '.join(sorted(others))}; Key Stash parks object "
                    "animation only, so those keys are not imported."
                )
            held = []
            for obj, action in pairs:
                ad = obj.animation_data or obj.animation_data_create()
                held.append((obj, ad.action, ad.action_slot))
                ad.action = action
                ad.action_slot = action.slots[0]
            try:
                clip = (
                    store.stash(
                        targets=[(o, None, *a.frame_range) for o, a in pairs],
                        label=take,
                        metadata={
                            "source": "fbx",
                            "path": os.path.basename(filepath),
                            "take": take,
                        },
                    )
                    if pairs
                    else None
                )
            finally:
                for obj, action, slot in held:
                    obj.animation_data.action = action
                    if action is not None and slot is not None:
                        obj.animation_data.action_slot = slot
            if clip is not None:
                stashed.append(take)
            for _owner, action in by_take[take]:
                bpy.data.actions.remove(action)
        if unmatched:
            log.warning(
                f"FBX {os.path.basename(filepath)}: action(s) "
                f"{', '.join(sorted(a.name for a in unmatched))} match no take "
                "and are left as the importer made them."
            )
        return stashed

    @staticmethod
    def _log_takes(
        filepath: str,
        layout: Dict[str, Any],
        play: Optional[str],
        stashed: List[str],
        left_out: List[str],
        log: logging.Logger,
    ) -> None:
        """One INFO line per import: the layout, what plays, what was parked
        (and why); a WARNING naming what a ``stash=False`` import left out."""
        base = os.path.basename(filepath)
        live = layout["live"]
        conflicts = layout.get("conflicts") or {}

        def why(names):
            return ", ".join(f"{t} ({conflicts.get(t, 'conflicts')})" for t in names)

        if len(live) > 1:
            plays = f"{', '.join(live)} play as one take, {play!r}"
        elif live:
            plays = f"{live[0]!r} plays"
        else:
            plays = "no take keys anything"
        parts = [f"FBX {base}: {layout['kind']} -- {plays}"]
        if layout.get("redundant"):
            parts.append(
                f"left out as covered or empty: {', '.join(layout['redundant'])}"
            )
        if stashed:
            parts.append(f"stashed in Key Stash: {why(stashed)}")
        log.info("; ".join(parts))
        if left_out:
            log.warning(
                f"FBX {base}: takes left out of this import, nothing parked "
                f"(stash=False): {why(left_out)}"
            )

    # ---- import: the channels the importer drops ---------------------------
    #
    # Blender's FBX importer animates node transforms, shape keys and camera
    # lenses and nothing else (``blen_read_animations``): a node's Visibility
    # curve and every user-property curve -- Maya's extra attributes, the
    # render effects' ``opacity`` / ``highlight`` among them -- were read and
    # thrown away. They land where the Maya bridge's pull lands the same
    # channels from its manifest, so a scene reads the same whichever door it
    # came in by.

    @staticmethod
    def _dropped_channels(fbx, channels, filepath: str, log: logging.Logger):
        """``(take keys, ktime per second)`` of the *channels* families
        (:attr:`FbxUtils.IMPORT_CHANNELS`) *fbx* keys -- read before the
        import, so the parsed file need not outlive it -- or ``None`` (nothing
        asked, nothing keyed, or a read that trips: the import goes on,
        warned)."""
        families = set(channels or ())
        if fbx is None or not families:
            return None
        try:
            keys = fbx.take_keys(
                ("Visibility",) if "visibility" in families else (),
                user="properties" in families,
            )
            if not any(keys.values()):
                return None
            return keys, _FbxUtilsInternal._read_ktime(fbx)
        except Exception as error:  # noqa: BLE001 - never refuse the import
            log.warning(
                f"FBX {os.path.basename(filepath)}: its visibility and "
                f"custom-property curves cannot be read ({error}); they are "
                "not imported.",
                exc_info=not isinstance(error, ValueError),
            )
            return None

    @staticmethod
    def _channel_owners(objects) -> Callable[[str], Optional[Any]]:
        """``owner(target) -> object`` for ``ptk.FbxFile.take_keys`` targets
        among *objects* (what the import created): the object of that name,
        else the one object bearing it with Blender's ``.001`` clash suffix.
        ``None`` for a name the file repeats (``name#uid`` -- no keys beats
        wrong keys), several objects could take, or none does (a bone)."""
        import re

        named: Dict[str, Any] = {}
        based: Dict[str, List[Any]] = {}
        for obj in objects:
            try:
                name = obj.name
            except ReferenceError:
                continue
            named[name] = obj
            based.setdefault(CoreUtils.strip_dup_suffix(name), []).append(obj)

        def owner(target: str) -> Optional[Any]:
            if target in named:
                return named[target]
            if re.search(r"#\d+$", target):
                return None
            hits = based.get(target, ())
            return hits[0] if len(hits) == 1 else None

        return owner

    @staticmethod
    def _channel_label(prop: str, component: str) -> str:
        """The transfer label ``RenderEffects.apply_channel_records`` lands one
        user-property curve by: the property for a scalar, the property and
        its axis for a vector's component (``highlightColorR``)."""
        from blendertk.mat_utils.render_opacity.render_effects import RenderEffects

        leaf = component[2:] if component.startswith("d|") else component
        for axes in ("XYZ", "RGB"):
            if len(leaf) == 1 and leaf in axes:
                letters = (
                    "RGB" if prop in RenderEffects.HIGHLIGHT_COLOR_STOPS.keys else "XYZ"
                )
                return prop + letters[axes.index(leaf)]
        return prop

    @staticmethod
    def _visibility_steps(keys) -> List[Tuple[float, bool]]:
        """``[(frame, visible)]`` reduced to what plays stepped: the first key,
        each change and the last key (the curve's extent) -- a baked curve
        keys every frame. A frame keyed twice holds the later value (a seam
        between two takes, kept once as the merged file keeps it)."""
        by_frame: Dict[float, bool] = {}
        for frame, visible in keys:
            by_frame[float(frame)] = bool(visible)
        frames = sorted(by_frame)
        steps: List[Tuple[float, bool]] = []
        for frame in frames:
            if not steps or steps[-1][1] != by_frame[frame]:
                steps.append((frame, by_frame[frame]))
        if frames and steps[-1][0] != frames[-1]:
            steps.append((frames[-1], by_frame[frames[-1]]))
        return steps

    @staticmethod
    def _inherited_visibility(own, objects) -> Dict[Any, List[Tuple[float, bool]]]:
        """``{object: steps}`` for each of *objects* with no visibility curve of
        its own under one or more ancestors with one (*own*, ``{object:
        steps}``): visible while every such ancestor is.

        Maya -- and FBX -- hide a node's whole subtree with it; Blender hides
        no child with its parent, so a group's curve alone would leave every
        mesh under it on screen. The bridge's Maya-side bake keys exactly
        these objects (``_inherited_visibility_targets``: unkeyed, under a
        keyed ancestor) and leaves an object's own curve as authored, as here.
        """
        import bisect

        frames = {obj: [f for f, _v in steps] for obj, steps in own.items()}
        inherited: Dict[Any, List[Tuple[float, bool]]] = {}
        for obj in objects:
            if obj in own:
                continue
            chain = []
            parent = obj.parent
            while parent is not None:
                if parent in own:
                    chain.append(parent)
                parent = parent.parent
            if not chain:
                continue
            track = []
            for time in sorted({f for p in chain for f in frames[p]}):
                visible = all(
                    own[p][max(bisect.bisect_right(frames[p], time) - 1, 0)][1]
                    for p in chain
                )
                track.append((time, visible))
            inherited[obj] = _FbxUtilsInternal._visibility_steps(track)
        return inherited

    @classmethod
    def _take_channels(
        cls,
        maps,
        owner: Callable[[str], Optional[Any]],
        per_tick: float,
        frame_offset: float,
        unresolved: Set[str],
        static: Dict[Any, Dict[str, Any]],
    ) -> Tuple[Dict[Any, list], Dict[Any, Dict[str, Dict[str, list]]]]:
        """``({object: visibility steps}, {object: channel records})`` of one
        take, from the ``take_keys`` *maps* it unites (each live take's, in
        file order: a frame two of them key holds the later one's key). Keys
        land on scene frames (*per_tick*, *frame_offset*); a target no object
        takes joins *unresolved*; each keyed property's value as imported
        joins *static*, to be put back once every take is keyed."""
        visibility: Dict[Any, list] = {}
        properties: Dict[Any, Dict[str, Dict[str, list]]] = {}
        for chans in maps:
            for (target, prop, component), rows in chans.items():
                obj = owner(target)
                if obj is None:
                    unresolved.add(target)
                    continue
                if prop == "Visibility":
                    visibility.setdefault(obj, []).extend(
                        (t * per_tick + frame_offset, v) for t, v, _m in rows
                    )
                    continue
                if isinstance(obj.get(prop), str):
                    # An enum the importer made a string (its default): no
                    # channel. Keyed as a float, the static value put back
                    # below would leave the curve on a string property.
                    continue
                snapshot = static.setdefault(obj, {})
                if prop in obj.keys() and prop not in snapshot:
                    value = obj[prop]
                    snapshot[prop] = (
                        value.to_list() if hasattr(value, "to_list") else value
                    )
                label = cls._channel_label(prop, component)
                record = properties.setdefault(obj, {}).setdefault(label, {"keys": []})
                record["keys"].extend(
                    [t * per_tick + frame_offset, v, m] for t, v, m in rows
                )
        steps = {o: cls._visibility_steps(k) for o, k in visibility.items()}
        return steps, properties

    @classmethod
    def _land_channels(
        cls,
        dropped,
        layout: Dict[str, Any],
        play: Optional[str],
        parked: List[str],
        created: List[Any],
        new_actions: List[Any],
        frame_offset: float,
        filepath: str,
        log: logging.Logger,
    ) -> None:
        """Land :meth:`_dropped_channels` on what the import created, in the
        take structure it made: what plays -- the union of the live takes, as
        the merged file holds them (``ptk.FbxMedia.merge_takes`` keeps every
        key at its time, a seam once) -- into each object's playing action,
        and each *parked* take into its own ``<object>|<take>`` action before
        :meth:`_settle_takes` stashes it, so a take keying none of them gains
        none. An object the importer gave no action in a take (nothing else
        keyed it there) gets one, named as the importer names its own.

        * ``Visibility`` -- stepped ``hide_viewport`` / ``hide_render`` keys
          (``AnimUtils.replay_visibility``: the bridge's manifest replay),
          inherited by every descendant without a curve of its own
          (:meth:`_inherited_visibility`).
        * a user property -- its custom property's fcurve, through
          ``RenderEffects.apply_channel_records``: the landing the bridge
          gives the same channels from its shot section (``opacity`` /
          ``highlight`` as render-effect channels, any other as a float).

        Static values are left as imported: keying writes each property it
        keys, and a value only a parked take keys must not change the scene.
        """
        if not dropped or (play is None and not parked):
            return
        import bpy

        from blendertk.anim_utils._anim_utils import AnimUtils
        from blendertk.mat_utils.render_opacity.render_effects import RenderEffects

        keys, ktime = dropped
        takes: Dict[str, List[Dict[Any, Any]]] = {}
        if play is not None:
            takes[play] = [keys.get(t) or {} for t in layout["live"]]
        for take in parked:
            takes[take] = [keys.get(take) or {}]
        owner = cls._channel_owners(created)
        # The importer's own conversion (``_convert_fbx_time_to_blender_time``):
        # the scene's integer rate it set from the file, the importer's offset.
        per_tick = bpy.context.scene.render.fps / ktime
        by_take, _unmatched = cls._take_actions(new_actions, list(takes))
        static: Dict[Any, Dict[str, Any]] = {}
        unresolved: Set[str] = set()
        shown: Set[str] = set()
        inheriting: Set[str] = set()
        curves = 0
        try:
            for take, maps in takes.items():
                visibility, properties = cls._take_channels(
                    maps, owner, per_tick, frame_offset, unresolved, static
                )
                inherited = cls._inherited_visibility(visibility, created)
                actions = {
                    o: a
                    for o, a in by_take.get(take, ())
                    if isinstance(o, bpy.types.Object)
                }
                for obj in dict.fromkeys([*visibility, *inherited, *properties]):
                    snapshot = static.setdefault(obj, {})
                    for path in ("hide_viewport", "hide_render"):
                        snapshot.setdefault(path, getattr(obj, path))
                    action = actions.get(obj)
                    if action is None:
                        action = bpy.data.actions.new(f"{obj.name}|{take}")
                        action.use_fake_user = True  # as the importer makes its own
                        action.slots.new("OBJECT", "Slot")
                    ad = obj.animation_data or obj.animation_data_create()
                    held = (ad.action, ad.action_slot)
                    ad.action = action
                    ad.action_slot = action.slots[0]
                    try:
                        track = visibility.get(obj) or inherited.get(obj)
                        if track:
                            AnimUtils.replay_visibility(obj, track)
                            (shown if obj in visibility else inheriting).add(obj.name)
                        if obj in properties:
                            curves += RenderEffects.apply_channel_records(
                                obj, properties[obj]
                            )
                    finally:
                        if take != play:  # a parked take plays nothing
                            ad.action = held[0]
                            if held[0] is not None and held[1] is not None:
                                ad.action_slot = held[1]
        finally:
            for obj, snapshot in static.items():
                for name, value in snapshot.items():
                    if name in ("hide_viewport", "hide_render"):
                        setattr(obj, name, value)
                    else:
                        obj[name] = value
        parts = []
        if shown:
            parts.append(
                f"Visibility on {len(shown)} object(s)"
                + (f", inherited by {len(inheriting)} more" if inheriting else "")
            )
        if curves:
            parts.append(f"{curves} custom-property curve(s)")
        if unresolved:
            names = sorted(unresolved)
            parts.append(
                f"{len(names)} target(s) no object here takes (a bone, or a name "
                "repeated in the file): "
                + ", ".join(names[:8])
                + (", ..." if len(names) > 8 else "")
            )
        if parts:
            log.info(
                f"FBX {os.path.basename(filepath)}: landed what Blender's importer "
                "drops -- " + "; ".join(parts)
            )


    @staticmethod
    def _drop_format_settings(filepath, written) -> int:
        """Take FBX's own node settings, held by *written* as custom properties
        (``ptk.FbxFile.own_properties``), out of the file just written; return how
        many went.

        A scene that imported a file stating them as a person's properties, before
        :meth:`import_fbx` left them out, holds them still, and the exporter writes
        each beside the node's real one: Maya then reads the copy and the part lands
        at the world's origin. The scene is not touched. A name another object
        holds as a property of its own stays.
        """
        own, kept = set(), set()
        for obj in written:
            names = set(obj.keys())
            found = ptk.FbxFile.own_properties(names)
            own |= found
            kept |= names - found
        if not own - kept:
            return 0
        dropped = ptk.FbxMedia.drop_redundant_properties(filepath, markers=sorted(own - kept))["markers"]
        logger.info(
            "FBX export: %s of FBX's own node settings, held as custom properties, left out of the file.",
            dropped,
        )
        return dropped

    @staticmethod
    def _hide_below(created) -> int:
        """Hide what hangs under each hidden node of *created*, and keep all of it
        out of a render; return how many objects that changed.

        A node's ``Visibility`` off hides its whole subtree in FBX, as in the
        programs that write it; Blender's importer switches off the one object, in
        the viewport alone, so what a hidden group holds was shown. A show/hide
        curve is inherited the same way (:meth:`_inherited_visibility`).
        """
        arrived = set(created)
        changed = 0
        for obj in created:
            if not obj.hide_viewport:
                continue
            for part in (obj, *obj.children_recursive):
                if part in arrived and not (part.hide_viewport and part.hide_render):
                    part.hide_viewport = part.hide_render = True
                    changed += 1
        return changed


class FbxUtils(_FbxUtilsInternal):
    """FBX import / export over ``bpy.ops`` (mirror of mayatk's ``FbxUtils`` export surface)."""

    # ------------------------------------------------------------------
    # Export metadata: producers, stagers and the bracket (mirror of mayatk)
    # ------------------------------------------------------------------
    #
    # A PRODUCER computes one scene record from live scene state and RETURNS
    # it; it never writes.  ``ptk.ExportSnapshot`` orders the producers by
    # the records' declared dependencies, hands each the ``ptk.ExportContext``
    # (the exporter's decisions as input, plus every record produced before
    # it) and commits the carrier ONCE, handoff block included.  A STAGER
    # mutates the scene for the write and undoes it after; it produces no
    # record.  Mirror of ``mtk.FbxUtils`` minus the session hook: bpy has no
    # before-export event, so the Scene Exporter's ``export_data_node`` task
    # is the one publish of an export, producers also publish at authoring
    # time (what a non-exporter write ships), and ``enable_export_producer``
    # records the opt-in for parity.

    #: The host a tool outside this library registers its producers, stagers
    #: and record owners under (``ptk.SceneRecords.registered_hooks``): an
    #: installed one joins :attr:`PRODUCERS` and :attr:`STAGERS` unimported.
    HOST = "blender"

    #: The tool code this module reaches, one ``(module, class, method)`` row
    #: per role, resolved lazily (:meth:`hook`): a tool that moves out of this
    #: library takes its row with it and registers it as an entry point
    #: (``ptk.SceneRecords.hook_row``), so these calls never import upward.
    HOOKS: Dict[str, Tuple[str, str, str]] = {
        "take_stash": ("blendertk.anim_utils.key_stash._key_stash", "KeyStash", "active"),
        "dependency_dirs": ("blendertk.light_utils.lightmap_baker.lightmap_records", "LightmapRecords", "search_dirs"),
        "withheld_records": ("blendertk.light_utils.lightmap_baker.lightmap_records", "LightmapRecords", "withheld"),
    }

    @classmethod
    def hook(cls, role: str) -> Optional[Callable]:
        """The callable :attr:`HOOKS` names for *role*, else the one an installed
        package registers for :attr:`HOST`; ``None`` when neither resolves (the
        caller then does without it, as for an unimportable producer)."""
        row = ptk.SceneRecords.hook_row(cls.HOOKS.get(role), cls.HOST, role)
        resolved = cls._resolve_row(f"Hook {role!r}", *row) if row else None
        return resolved[0] if resolved else None

    #: The records this DCC produces: ``ptk.SceneRecords`` spec -> (module,
    #: class, classmethod taking the ExportContext).  Add a producer HERE and
    #: declare its record THERE; an unregistered key fails
    #: ``SceneRecords.check_producers`` (pinned by test_fbx_utils).  Resolved
    #: lazily, so an uninstalled subsystem is skipped rather than blocking an
    #: export.  Order is irrelevant: the snapshot orders by the records'
    #: ``after``.
    PRODUCERS: Dict[Any, Tuple[str, str, str]] = {
        ptk.SceneRecords.SHOTS: (
            "blendertk.anim_utils.shots._shots",
            "ShotStore",
            "produce_export_records",
        ),
        # The sound strips (mayatk's row is its AudioClips; Blender's engine
        # lives on AudioUtils, which has no carrier to clip -- see its module).
        ptk.SceneRecords.AUDIO: (
            "blendertk.audio_utils._audio_utils",
            "AudioUtils",
            "export_record",
        ),
        ptk.SceneRecords.VISIBILITY: (
            "blendertk.mat_utils.render_opacity.render_effects",
            "RenderEffects",
            "export_record",
        ),
        ptk.SceneRecords.SHADOWS: (
            "blendertk.rig_utils.shadow_rig._shadow_rig",
            "ShadowRig",
            "export_record",
        ),
        ptk.SceneRecords.LIGHTMAPS: (
            "blendertk.light_utils.lightmap_baker.lightmap_records",
            "LightmapRecords",
            "export_record",
        ),
        ptk.SceneRecords.ARTICULATION: (
            "blendertk.rig_utils.articulated_rig._articulated_rig",
            "ArticulatedRig",
            "export_record",
        ),
        ptk.SceneRecords.LODS: (
            "blendertk.edit_utils.lods",
            "LodUtils",
            "export_record",
        ),
        ptk.SceneRecords.MATERIALS: (
            "blendertk.env_utils.material_records",
            "MaterialRecords",
            "export_record",
        ),
    }

    #: Export stagers: name -> (module, class, prepare, finish); a ``None``
    #: finish is a one-way stage; a stager registered for the session runs in
    #: every bracket (mirror of mayatk's). A stager mutates the scene for the
    #: write (a preview standing down, an old scene's migration) and undoes it
    #: after; it produces no record and stages no node.
    STAGERS: Dict[str, Tuple[str, str, str, Optional[str]]] = {
        # One-way, and before the render_effects record reads the keys (mirror
        # of mayatk's row): a shadow plane baked under shadows v2 keyed its
        # fade, which every v3 reader evaluates from the shadows record --
        # stripped, so an old file ships it once. On the planes the write
        # ships alone: a plane it leaves out is not touched.
        "shadow_v2_fade": (
            "blendertk.rig_utils.shadow_rig._shadow_rig",
            "ShadowRig",
            "stage_v2_fade",
            None,
        ),
        # One-way too (mirror of mayatk's row): a live shadow plane built before
        # its fade moved onto its material mirrored the preview into its own
        # opacity, which the write ships -- moved onto the material (on the
        # planes the write ships alone, as the row above).
        "shadow_preview_fade": (
            "blendertk.rig_utils.shadow_rig._shadow_rig",
            "ShadowRig",
            "stage_preview_fade",
            None,
        ),
        # One-way: a marker baked before 2026-09-23 still carries its map's
        # folder, and markers ride every FBX -- lifted into the private record
        # before the write, so an old file ships clean without a re-bake.
        "lightmap_folder_hints": (
            "blendertk.light_utils.lightmap_baker.lightmap_records",
            "LightmapRecords",
            "migrate_folder_hints",
            None,
        ),
    }

    #: Record keys opted into a before-export publish.  Kept for parity with
    #: mayatk's session hook, whose registry this is: bpy offers no such
    #: event, so the opt-in is recorded and nothing here reads it -- the
    #: Scene Exporter's publish runs every producer anyway.
    _session_producers: Set[str] = set()
    #: Session stagers: name -> (prepare, finish), either may be None.
    _session_stagers: Dict[str, Tuple[Optional[Callable], Optional[Callable]]] = {}
    #: Depth of open :meth:`export_prepared` brackets (a class attribute: no
    #: OpenMaya callback survives a reload here, so no process-wide copy).
    _export_depth: int = 0
    #: The stager table the open bracket staged, finished when it closes.
    _bracket_stagers: Optional[
        Dict[str, Tuple[Optional[Callable], Optional[Callable]]]
    ] = None
    #: What each publish inside the open bracket wrote for the write alone (a
    #: transient record, a narrowed one), put back when it closes -- the hand-off
    #: bridges publish from inside it (``_data_export_carrier``).
    _bracket_snapshots: List[ptk.ExportSnapshot] = []
    #: The context of the write in progress (:meth:`write_context`).
    _write_context: Optional[ptk.ExportContext] = None

    @staticmethod
    def _resolve_row(
        label: str, module_path: str, cls_name: str, *methods: Optional[str]
    ) -> Optional[Tuple[Optional[Callable], ...]]:
        """The callables a :attr:`PRODUCERS` / :attr:`STAGERS` row names
        (mirror of ``mtk.FbxUtils._resolve_row``).

        ``None`` when the row's module or class cannot be imported -- an
        uninstalled subsystem is fine, and only debug-logged.  A method the
        class does not have resolves to ``None`` with a WARNING: that is a
        misspelt row, and skipping it quietly would stop a record shipping (or
        a stager finishing) with no sign of why.  A column the row leaves
        ``None`` resolves to ``None`` quietly: a declared one-way stage. The
        rule is ``ptk.SceneRecords.resolve_row``, logged here.
        """
        return ptk.SceneRecords.resolve_row(
            label, module_path, cls_name, *methods, log=logger
        )

    @classmethod
    def producers(cls, only: Optional[Iterable[Any]] = None) -> Dict[Any, Callable]:
        """:attr:`PRODUCERS` resolved to callables, unimportable ones skipped;
        *only* (specs or keys) narrows the table."""
        return ptk.SceneRecords.resolved_producers(
            cls.PRODUCERS, cls.HOST, only, log=logger
        )

    @classmethod
    def export_context(
        cls,
        mode: str = ptk.ExportContext.PIPELINE,
        writer: str = "fbx",
        writer_options: Optional[Dict[str, Any]] = None,
        **decisions,
    ) -> ptk.ExportContext:
        """A context for this file: provenance filled in, *decisions*
        (``rendering``, ``scope``) as given.

        A *scope* names the objects the write ships as well (``nodes``: each
        object it names and all its descendants, :meth:`_shipped_nodes`),
        what the snapshot narrows each export-scoped record by (mirror of
        mayatk's). The *writer* (``"fbx"``, ``"gltf"``) and its
        *writer_options* (the exporter's keyword arguments:
        ``apply_unit_scale``, ``global_scale``) state the meters one Blender
        unit is in the file, which a producer turns its lengths into meters
        by (``unit_scale``: ``ptk.ExportContext.WRITER_UNITS``);
        ``writer=None`` states none, and a producer reads the scene's. The
        FBX writer's options also say whether it carries animation at all
        (``animated``: ``bake_anim``, which Blender's writer defaults on);
        ``None`` when no options are given. A write that ships a record as
        stored (a hand-off) is told which stored copies it must ship none of
        (``withheld``: the ``"withheld_records"`` hook; mirror of mayatk's).
        *omit* names objects under the scope the write leaves out (the Scene
        Exporter's Most Detailed Only levels), and *excluded* the records it
        ships none of, by key (its Exclude Audio, ``ExportRun.
        excluded_records``: ``ptk.ExportContext.excluded``, never produced)."""
        try:
            import bpy

            source = {
                "application": "blender",
                "version": bpy.app.version_string,
                "scene": os.path.basename(bpy.data.filepath or "") or None,
            }
        except ImportError:
            source = {"application": "blender"}
        omit = frozenset(decisions.pop("omit", None) or ())
        if decisions.get("scope") is not None and "nodes" not in decisions:
            decisions["nodes"] = cls._shipped_nodes(decisions["scope"])
        if omit and decisions.get("nodes") is not None:
            decisions["nodes"] = frozenset(decisions["nodes"]) - omit
        if "unit_scale" not in decisions:
            decisions["unit_scale"] = cls._writer_unit(writer, writer_options)
        if "animated" not in decisions:
            decisions["animated"] = cls._writer_animates(writer, writer_options)
        ctx = ptk.ExportContext(mode=mode, source=source, **decisions)
        if "withheld" not in decisions and ctx.ships_stored():
            ctx.withhold(cls.hook("withheld_records"))
        return ctx

    @staticmethod
    def _writer_animates(
        writer: Optional[str], options: Optional[Dict[str, Any]] = None
    ) -> Optional[bool]:
        """Whether Blender's *writer* writes animation with *options*
        (``ptk.ExportContext.animated``): the FBX writer's ``bake_anim``, on
        unless the options turn it off; ``None`` for another writer, or no
        options."""
        if writer != "fbx" or options is None:
            return None
        return bool(options.get("bake_anim", True))

    @classmethod
    def _writer_unit(
        cls, writer: Optional[str], options: Optional[Dict[str, Any]] = None
    ) -> Optional[float]:
        """The meters one Blender unit is in the file Blender's *writer*
        writes with *options* (``ptk.ExportContext.writer_unit``); ``None``
        for no writer, or outside Blender."""
        if writer is None:
            return None
        try:
            from blendertk.core_utils.units import Units

            scene = Units.metres_per("internal")
        except Exception:  # noqa: BLE001 - no scene: no unit to state
            return None
        return ptk.ExportContext.writer_unit(cls.HOST, writer, scene, options)

    @staticmethod
    def _shipped_nodes(roots: Iterable[Any]) -> frozenset:
        """The name of every node a write of *roots* (names or objects)
        ships: each root and all its descendants -- the export set a scope
        names (``LightmapRecords._marker_records``' reading) -- and each
        shipped armature's bones, which the FBX writes as nodes of their own
        (an articulated rig's joints)."""
        import bpy

        names = set()
        for root in roots or ():
            obj = bpy.data.objects.get(root) if isinstance(root, str) else root
            if obj is None:
                continue
            for shipped in (obj, *obj.children_recursive):
                names.add(shipped.name)
                if shipped.type == "ARMATURE" and shipped.data is not None:
                    names.update(bone.name for bone in shipped.data.bones)
        return frozenset(names)

    @classmethod
    def publish(
        cls,
        ctx: Optional[ptk.ExportContext] = None,
        only: Optional[Iterable[Any]] = None,
    ) -> ptk.ExportSnapshot:
        """Assemble every producer's record and commit the carrier ONCE
        (mirror of ``mtk.FbxUtils.publish``; the WHY lives there).

        *ctx* carries the exporter's decisions (a pipeline context for this
        file by default); *only* narrows the run.  A hand-off context
        refreshes only the DERIVED records.  Each producer is isolated, and a
        failing one's record is left as stored.  Producers always see the
        staged scene: outside a bracket the session stagers' (idempotent)
        ``prepare`` runs first.

        Returns:
            ptk.ExportSnapshot: What was produced and written.
        """
        from blendertk.node_utils.data_nodes import DataNodes

        ctx = ctx or cls.export_context()
        if ctx.mode != ptk.ExportContext.AUTHORING:
            cls._write_context = ctx
        if not cls._export_depth:
            cls._run_stagers("prepare", dict(cls._session_stagers))
        snapshot = ptk.ExportSnapshot.assemble(cls.producers(only), ctx)
        snapshot.commit(DataNodes)
        if cls._export_depth and snapshot.scene_wide:
            # Written for the bracket's write alone (a transient record, a
            # narrowed one): the bracket puts the file's own copy back.
            cls._bracket_snapshots.append(snapshot)
        return snapshot

    @classmethod
    def write_context(cls) -> Optional[ptk.ExportContext]:
        """The context of the write in progress: the one its bracket opened
        with, else the one its publish ran under (a writer that stages
        before it publishes, as the Scene Exporter does, stages again after);
        ``None`` outside an export. A stager that touches only what the
        write ships reads its scope here."""
        return cls._write_context

    @classmethod
    def publish_authored(cls, records) -> ptk.ExportSnapshot:
        """Commit records a tool already holds -- its AUTHORING-time publish
        (mirror of ``mtk.FbxUtils.publish_authored``).

        ``ptk.ExportSnapshot.publish`` under this file's authoring context, so
        the handoff block the commit restamps keeps its provenance.  Runs no
        stager: nothing is being written, and a tool republishing its own
        record must not stand a preview down.

        Parameters:
            records: Record spec (or key) -> a ``ptk.Record``, a payload, or a
                falsy value (the record is cleared).

        Returns:
            ptk.ExportSnapshot: The committed snapshot.
        """
        from blendertk.node_utils.data_nodes import DataNodes

        return ptk.ExportSnapshot.publish(
            DataNodes, records, cls.export_context(mode=ptk.ExportContext.AUTHORING)
        )

    # -- stagers ---------------------------------------------------------

    @classmethod
    def stagers(
        cls, names: Optional[Iterable[str]] = None
    ) -> Dict[str, Tuple[Optional[Callable], Optional[Callable]]]:
        """The stager table for a bracket: the known stagers (*names* narrows
        them; ``None`` = all) resolved to callables, then every session
        stager -- those always run."""
        table = ptk.SceneRecords.resolved_stagers(cls.STAGERS, cls.HOST, names, log=logger)
        table.update(cls._session_stagers)
        return table

    @classmethod
    def stage(cls, names: Optional[Iterable[str]] = None):
        """Run every stager's ``prepare`` now and return the table that ran
        (mirror of ``mtk.FbxUtils.stage``; ``prepare`` is idempotent)."""
        table = cls.stagers(names)
        cls._run_stagers("prepare", table)
        return table

    @staticmethod
    def _run_stagers(phase: str, table) -> None:
        """Run one *phase* (``"prepare"`` / ``"finish"``) of every stager in
        *table*, each isolated; ``finish`` runs in reverse order (LIFO).

        A ``prepare`` is idempotent: a writer that stages before it
        publishes (the Scene Exporter) stages again in its bracket."""
        items = list(table.items())
        if phase == "finish":
            items.reverse()
        for name, (prepare, finish) in items:
            fn = prepare if phase == "prepare" else finish
            if fn is None:
                continue
            try:
                fn()
            except Exception:  # one subsystem's failure must not block others
                logger.warning(
                    "Export stager %r failed to %s.", name, phase, exc_info=True
                )
        if phase == "finish" and not FbxUtils._export_depth:
            FbxUtils._write_context = None  # the write is over

    # -- the bracket -------------------------------------------------------

    @classmethod
    def begin_export(
        cls,
        ctx: Optional[ptk.ExportContext] = None,
        only: Optional[Iterable[Any]] = None,
        stagers: Optional[Iterable[str]] = None,
    ) -> Optional[ptk.ExportSnapshot]:
        """Open an export bracket (outermost only): stage the scene, then --
        when a *ctx* is given -- publish.  Mirror of mayatk's; pair with
        :meth:`end_export` in a ``finally``, or use :meth:`export_prepared`."""
        cls._export_depth += 1
        if cls._export_depth != 1:
            return None
        try:
            if ctx is not None:  # the stagers stage what this write ships
                cls._write_context = ctx
            cls._bracket_stagers = cls.stage(stagers)
            return cls.publish(ctx, only) if ctx is not None else None
        except BaseException:
            # No ``end_export`` follows a bracket that failed to OPEN: finish
            # what was staged and leave the depth as it was found.
            cls._export_depth -= 1
            table, cls._bracket_stagers = cls._bracket_stagers, None
            if table is not None:
                cls._run_stagers("finish", table)
            raise

    @classmethod
    def end_export(cls) -> None:
        """Close an export bracket (outermost only): put back the file's own
        copy of what every publish inside it wrote for the write alone -- a
        transient record cleared, a narrowed one whole
        (``ptk.ExportSnapshot.restore_scene_wide``), newest first -- then run
        the stagers' finish. Mirror of mayatk's."""
        if cls._export_depth <= 0:
            return
        cls._export_depth -= 1
        if cls._export_depth == 0:
            snapshots, cls._bracket_snapshots = cls._bracket_snapshots, []
            if snapshots:
                from blendertk.node_utils.data_nodes import DataNodes

                for snapshot in reversed(snapshots):
                    try:
                        snapshot.restore_scene_wide(DataNodes)
                    except Exception:  # noqa: BLE001 - a restore never costs the finish
                        logger.warning(
                            "Scene records not restored after the write.",
                            exc_info=True,
                        )
            table, cls._bracket_stagers = cls._bracket_stagers, None
            cls._run_stagers("finish", table if table is not None else cls.stagers())

    @classmethod
    @contextlib.contextmanager
    def export_prepared(
        cls,
        ctx: Optional[ptk.ExportContext] = None,
        only: Optional[Iterable[Any]] = None,
        stagers: Optional[Iterable[str]] = None,
    ):
        """Stage the scene (and publish, given a *ctx*) for an export; finish
        on exit -- AFTER everything inside the block.  Yields the snapshot
        :meth:`begin_export` published, or ``None``."""
        snapshot = cls.begin_export(ctx, only, stagers)
        try:
            yield snapshot
        finally:
            cls.end_export()

    @classmethod
    @contextlib.contextmanager
    def scratch_export(cls):
        """Bracket for a THROWAWAY FBX write: nothing inside stages or
        publishes (mirror of mayatk's)."""
        cls._export_depth += 1
        try:
            yield
        finally:
            cls._export_depth = max(cls._export_depth - 1, 0)

    @classmethod
    @contextlib.contextmanager
    def _raw_write_scoped(cls, shipped):
        """Ship the carrier's records narrowed to *shipped* for the block --
        a selected write outside any bracket -- and put the scene's whole
        copy back after it.

        mayatk's session hook scopes a raw Export Selection the same way
        (``FbxUtils._raw_export_scope``); Blender has no before-export event,
        so the write does it. Only the narrowing: no producer or stager
        runs, as none does on a raw Blender write. A write inside a bracket,
        or one that ships no carrier, is left alone (measured 2026-10-31:
        both cubes' lightmaps and the other cube's shadow plane shipped)."""
        from blendertk.node_utils.data_nodes import DataNodes

        names = tuple(obj.name for obj in shipped)
        if cls._export_depth or DataNodes.EXPORT not in names:
            yield
            return
        snapshot = ptk.ExportSnapshot.assemble({}, cls.export_context(scope=names))
        snapshot.commit(DataNodes)
        try:
            yield
        finally:
            try:
                snapshot.restore_scene_wide(DataNodes)
            except Exception:  # noqa: BLE001 - never costs the export
                logger.warning("Scene records not restored after the write.", exc_info=True)

    # -- opt-ins (parity with mayatk's session hook) ---------------------------

    @classmethod
    def enable_export_producer(cls, spec) -> None:
        """Record that *spec*'s producer wants to run before every export.
        Kept for API parity: Blender has no before-export event to run it
        from, and every producer already runs in the Scene Exporter's publish."""
        cls._session_producers.add(ptk.SceneRecords.resolve(spec).key)

    @classmethod
    def disable_export_producer(cls, spec) -> None:
        cls._session_producers.discard(ptk.SceneRecords.resolve(spec).key)

    @classmethod
    def register_export_stager(
        cls,
        name: str,
        prepare: Optional[Callable[[], Any]] = None,
        finish: Optional[Callable[[], Any]] = None,
    ) -> None:
        """Run *prepare* before and *finish* after every bracketed export.

        *prepare* must be idempotent (a publish outside a bracket runs it so
        the producers see the staged scene, and the bracket that follows runs
        it again), and *finish* must tolerate a second call (the Scene
        Exporter also finishes what its publish prepared, for a run that
        stops before its write).  Registering *name* again replaces the half
        given and keeps the other."""
        old_prepare, old_finish = cls._session_stagers.get(name, (None, None))
        cls._session_stagers[name] = (prepare or old_prepare, finish or old_finish)

    @classmethod
    def unregister_export_stager(cls, name: str) -> None:
        cls._session_stagers.pop(name, None)

    # ------------------------------------------------------------------
    # Animation takes (generic — any tool can declare takes on a node)
    # ------------------------------------------------------------------

    #: Armed take definitions consumed by the next :meth:`export` write(s) —
    #: the Blender analog of Maya's sticky global exporter state (MEL
    #: ``FBXExportSplitAnimationIntoTakes``): applies to EVERY export until
    #: :meth:`reset_takes`, which is why the Scene Exporter's takes task
    #: stages that reset (see the module docstring's takes divergence note).
    _pending_takes = None

    #: Blender's multi-stack animation modes. Both are ON in the operator's
    #: defaults, and either one makes the exporter write a start-zeroed take
    #: per NLA strip / action INSTEAD of the scene-range take
    #: (``export_fbx_bin.fbx_animations``) -- a shape no toolkit write uses.
    MULTI_STACK_OPTIONS: Tuple[str, str] = (
        "bake_anim_use_nla_strips",
        "bake_anim_use_all_actions",
    )

    @classmethod
    def scene_range_take(cls, options: dict) -> list:
        """Pin *options* to ONE scene-range animation take: every
        :attr:`MULTI_STACK_OPTIONS` off. No-op unless *options* bakes
        animation.

        The toolkit's FBX contract: armed takes are split out of that one take
        after the write, replacing it (one take per shot), and :meth:`bake_range`
        is the span it carries.

        Returns:
            The keys *options* turned ON -- an explicit request a caller
            reports. An absent key is set too (the operator's default is ON),
            silently.
        """
        if not options.get("bake_anim"):
            return []
        asked = [key for key in cls.MULTI_STACK_OPTIONS if options.get(key)]
        for key in cls.MULTI_STACK_OPTIONS:
            options[key] = False
        return asked

    @staticmethod
    def bake_range(takes=None):
        """The ``(start, end)`` frames the next write will actually BAKE.

        Same question, and the same name, as mayatk's ``FbxUtils.bake_range``;
        the source differs because the exporters do. Maya keeps a sticky
        bake-complex range on the FBX plugin, so its twin reads that back.
        Blender has no such global -- the range is the SCENE's, which the write
        bakes over -- so this composes it from the scene range and the one rule
        the export applies to it whatever the range source: every declared take
        WIDENS it (``min``/``max``, never a narrowing), so each take's window
        lies inside the baked span.  ``apply_declared_takes`` widens the scene
        and ``set_bake_animation_range`` -- LAST in ``TASK_ORDER`` -- widens its
        own measurement in turn.

        The producers publish BEFORE both (``export_data_node`` precedes them
        in ``TASK_ORDER``), which is exactly why the widening has to be
        reproduced here rather than read off the scene: at publish time the
        scene does not yet carry it.  What the range source will then set is
        not known here either, unless the exporter states it for the publish
        (:meth:`_planning`: the Scene Exporter's predicted range, mayatk's
        write plan); else the scene range stands in for it.

        What a shotless file's one take holds, which its audio cues count
        from (``AudioUtils.export_record``).

        Parameters:
            takes: The take list to widen by (``{"name","start","end"}``
                entries or ``(name, start, end)`` tuples); ``None`` reads the
                one the shot store declares (``ptk.ShotStore.declared_takes``).

        Returns:
            The range, or None outside Blender / with no scene to read.
        """
        planned = FbxUtils._planned_bake_range
        if planned is not None:
            start, end = float(planned[0]), float(planned[1])
        else:
            try:
                import bpy

                scene = bpy.context.scene
                start, end = float(scene.frame_start), float(scene.frame_end)
            except Exception as error:  # noqa: BLE001 -- a probe must not fail a write
                logger.debug(f"Could not read the scene frame range: {error}")
                return None

        for _name, take_start, take_end in FbxUtils._declared_take_bounds(takes):
            start, end = min(start, take_start), max(end, take_end)
        return (start, end)

    @staticmethod
    def _take_window(ctx) -> Optional[Tuple[float, float]]:
        """The window a shotless file's one take declares, in scene frames --
        what its audio cues count from (``AudioUtils.export_record``; mirror
        of mayatk's): measured off the written file when a host's post-write
        step states it (``ctx.take_window``), else the range Blender's writer
        bakes (:meth:`bake_range`), which is exactly what it declares and
        holds -- every frame of it, a key at each end, none outside (measured
        through :meth:`export` and the Scene Exporter, 2026-11-05: keys 10-100
        under a 1-120 range shipped a 1-120 take declaring 1-120). So no
        Blender write needs its window fitted. A write that carries no
        animation has none -- unless its writer states the take it plays the
        file on (``ctx.take_window``: a WebXR push's one clip)."""
        if getattr(ctx, "take_window", None):
            return (float(ctx.take_window[0]), float(ctx.take_window[1]))
        if ctx.animated is False:
            return None
        return FbxUtils.bake_range()

    #: The range the write in progress will set before it bakes, stated by its
    #: exporter for a publish (:meth:`_planning`); None reads the scene's.
    _planned_bake_range = None

    @staticmethod
    @contextlib.contextmanager
    def _planning(span):
        """For the block -- a publish -- :meth:`bake_range` starts from *span*,
        the range the exporter will set before its write, rather than the
        scene's as it stands; None changes nothing. Blender's writer declares
        the range it bakes as its take's window (:meth:`_take_window`), so a
        producer publishing before the range is set reads it here; Maya's
        writer declares its playback range, which mayatk reads directly."""
        previous = FbxUtils._planned_bake_range
        if span is not None:
            FbxUtils._planned_bake_range = (float(span[0]), float(span[1]))
        try:
            yield
        finally:
            FbxUtils._planned_bake_range = previous

    @staticmethod
    def declared_takes():
        """The takes the scene declares: one per shot the shot store's export
        declares, ``{"name", "start", "end"}`` in timeline order
        (``ptk.ShotStore.declared_takes`` -- the record publishes no frames, so
        the store is where a take's range lives at export time); empty when
        none is. Read only: a preview push arms these with no scene side
        effect. A store that cannot be read raises: an FBX that splits takes
        must not ship one whole-timeline take in their place (mirror of
        mayatk's)."""
        from blendertk.anim_utils.shots._shots import ShotStore

        return ShotStore.declared_takes()

    @staticmethod
    def _declared_take_bounds(takes=None):
        """``(name, start, end)`` for each of *takes* -- by default the ones the
        shot store declares -- malformed ones skipped.

        The store rather than ``_pending_takes``: the producers run before
        ``apply_declared_takes`` has armed anything, so the pending list is
        still empty when :meth:`bake_range` needs the answer.
        """
        if takes is None:
            takes = FbxUtils.declared_takes()
        for take in takes or ():
            try:
                if isinstance(take, dict):
                    yield str(take["name"]), float(take["start"]), float(take["end"])
                else:
                    yield str(take[0]), float(take[1]), float(take[2])
            except (KeyError, IndexError, TypeError, ValueError):
                continue  # one bad entry must not decide the whole range

    @staticmethod
    def reset_takes() -> None:
        """Clear the armed take definitions (mirror of ``mtk.FbxUtils.reset_takes``).

        The Maya twin also restores bake-complex MEL state; Blender's exporter
        options are plain per-write kwargs, so the pending list is the only
        sticky state to clear.
        """
        FbxUtils._pending_takes = None

    @staticmethod
    def apply_takes(takes) -> int:
        """Arm one FBX take (Unity AnimationClip) per entry for the coming export.

        EVERY subsequent :meth:`export` write consumes the armed state — it is
        sticky until :meth:`reset_takes`, mirroring Maya's global exporter
        state — by replacing the file's single baked scene-range AnimStack with
        windowed per-take stacks, one per shot (see
        ``_split_animation_takes``).  The write
        must go out with
        ``bake_anim`` enabled and a scene frame range covering every take —
        the Scene Exporter's ``apply_declared_takes`` task guarantees both.

        Parameters:
            takes: Sequence of ``{"name","start","end"}`` mappings (what
                ``ptk.ShotStore.declared_takes`` returns) or
                ``(name, start, end)`` tuples.

        Returns:
            int: Number of takes armed.  Empty input only clears state.
        """
        FbxUtils.reset_takes()

        norm = []
        for t in takes or []:
            if isinstance(t, dict):
                name, start, end = t["name"], t["start"], t["end"]
            else:
                name, start, end = t
            norm.append((str(name), int(round(start)), int(round(end))))

        if not norm:
            return 0
        FbxUtils._pending_takes = norm
        logger.info(
            f"Armed {len(norm)} FBX take(s) for the next export: "
            + ", ".join(n for n, _s, _e in norm)
        )
        return len(norm)

    @staticmethod
    def apply_takes_from_node(node=None, attr=None) -> int:
        """Arm the takes the scene declares for the next write.

        Defaults to the takes the shot store declares -- one per shot,
        spanning its range (``ptk.ShotStore.declared_takes``) -- so this is
        shot-agnostic (mirror of ``mtk.FbxUtils.apply_takes_from_node``; *node*
        is an object name here).
        An explicit *attr* reads a JSON take list off *node* (the carrier when
        ``None``) instead; a *node* alone names no list: it arms nothing, and
        warns why.

        Returns:
            int: Number of takes armed (0 if nothing is declared).
        """
        import json

        from blendertk.node_utils.data_nodes import DataNodes

        if node is None and attr is None:
            defs = FbxUtils.declared_takes()
        else:
            if not attr:
                # Until 0.20.0 a node alone read the retired ``fbx_takes``
                # channel; say why nothing is armed rather than return 0.
                logger.warning(
                    f"apply_takes_from_node(node={node!r}) armed no takes: a take "
                    "list is read only from an explicit attr=, and the retired "
                    "'fbx_takes' channel is no default."
                )
                return 0
            if node is None:
                obj = DataNodes.get_export_node(create=False)
            else:
                import bpy

                obj = bpy.data.objects.get(node) if isinstance(node, str) else node
            raw = obj.get(attr) if obj is not None else None
            if not raw:
                return 0
            try:
                defs = json.loads(raw)
            except (ValueError, TypeError):
                logger.warning(f"Could not parse take defs from {obj.name}.{attr}")
                return 0
        if not defs:
            return 0
        return FbxUtils.apply_takes(defs)

    @staticmethod
    def export(
        filepath=None, objects=None, selection_only=True, strict=False, **fbx_opts
    ):
        """Export to an FBX file — the consolidated counterpart of mayatk's ``FbxUtils.export``.

        Parameters:
            filepath: output ``.fbx`` path (``.fbx`` appended if missing; parent dirs created).
                Defaults to ``<blend-stem>_bridge.fbx`` in a fresh
                ``ptk.TempArtifacts`` folder (``btk_bridge``; a hand-off the
                age sweep reclaims).
            objects: objects (datablocks or names) to export; ``None`` exports the current
                selection. When given, they are selected first and the prior selection is
                restored afterward.
            selection_only: ``True`` exports the selection (``use_selection``); ``False`` exports
                the whole scene.
            strict: the selection funnel can only ship selectable, visible objects — a
                hidden member of *objects* silently fails ``select_set`` and one in a
                view-layer-excluded collection makes it RAISE, so unselectable members
                are collected instead and logged as a WARNING (count + first names):
                content loss must never be silent. ``strict=True`` raises
                ``RuntimeError`` with that list instead of exporting without them.
                The ``data_export`` carrier is the exception: a metadata node,
                it is shown for the write and hidden again after it.
            **fbx_opts: overrides merged over the defaults, forwarded to
                ``bpy.ops.export_scene.fbx``.

        What the deliverable's own nodes need is the write's to guarantee, not
        the caller's: the carrier ships readable (``use_custom_props``,
        ``EMPTY`` -- forced, and said, over options that would drop it); a light the shadow record names as a
        plane's source passes a type filter without ``LIGHT``; and an animated
        write carries each shipped object's keyed ``hide_render`` as its FBX
        ``Visibility`` curve, which the exporter does not write; and what hangs
        under a light or a camera stands where the scene has it, keys included
        (``upstream_patches.TURNED_PARENTS``); a custom property FBX cannot hold
        (a group, an ID pointer) is left out, not written as Python's repr
        (``upstream_patches.PROPERTY_REPRS``).

        Returns:
            str: the written FBX path.

        Raises:
            RuntimeError: ``selection_only`` and nothing is selected to export,
                or ``strict`` and a requested object cannot be selected.
        """
        import bpy

        if not filepath:
            stem = (
                os.path.splitext(os.path.basename(bpy.data.filepath))[0] or "untitled"
            )
            folder = ptk.TempArtifacts("btk_bridge").dir_path()
            filepath = os.path.join(folder, f"{stem}_bridge.fbx")
        if not filepath.lower().endswith(".fbx"):
            filepath += ".fbx"
        os.makedirs(os.path.dirname(os.path.abspath(filepath)), exist_ok=True)

        opts = dict(_EXPORT_DEFAULTS)
        opts["use_selection"] = selection_only
        opts.update(fbx_opts)
        if "object_types" in opts:
            opts["object_types"] = _FbxUtilsInternal._as_object_types(
                opts["object_types"]
            )
        # Templates vendored from mayatk carry Maya MEL FBX names (e.g. FBXExportEmbeddedTextures);
        # translate them to export_scene.fbx kwargs so they don't fault the Blender exporter.
        opts = _FbxUtilsInternal._translate_fbx_options(opts)

        # ONE scene-range take for every animated write (scene_range_take). The
        # two multi-stack modes are the operator's DEFAULTS, so a caller passing
        # only bake_anim=True got per-action start-zeroed takes and no
        # scene-range take at all: armed takes had nothing to split, and the
        # data_export carrier's clip span -- seeded from the scene range the
        # write bakes -- described a take the file did not hold.
        asked = FbxUtils.scene_range_take(opts)
        if asked:
            logger.warning(
                "FBX export: %s overridden to False -- every animated write is ONE "
                "scene-range take (the takes, the scene records' clip span and "
                "mayatk's FBX all assume it).",
                ", ".join(asked),
            )

        # Selection is read via the window-independent ``selected_objects`` (view layer), never
        # ``bpy.context.selected_objects`` — the latter raises AttributeError from tentacle's Qt
        # event-pump timer (``bpy.context.window is None``). The operators run under
        # ``window_context_override`` because ``export_scene.fbx``'s io_scene_fbx handler *itself*
        # reads ``context.selected_objects`` internally, so a window must be in context for it.
        # ``preserved_selection`` puts the caller's selection (and active object) back
        # after a write that selected *objects* -- even when the write raises -- the
        # scope mayatk's export takes.
        with CoreUtils.window_context_override(), CoreUtils.preserved_selection():
            # What ships: the objects asked for, else the selection. A
            # whole-scene write ships the scene, which the type filter alone
            # narrows.
            if objects is not None:
                shipping = _FbxUtilsInternal._resolved_objects(objects)
            elif selection_only:
                shipping = list(CoreUtils.selected_objects())
            else:
                shipping = None
            written = (
                shipping if selection_only else list(bpy.context.scene.objects)
            ) or []
            # The deliverable's own nodes ship readable whatever the caller
            # passed (the shared step its callers also take for their reports).
            repaired = FbxUtils._force_carrier_readability(written, opts)
            if repaired:
                overruled = [
                    r for r in repaired if r.partition("=")[0].rstrip("+") in fbx_opts
                ]
                (logger.warning if overruled else logger.info)(
                    "FBX export ships the data_export carrier: "
                    "forced %s%s.",
                    ", ".join(repaired),
                    " over the options given" if overruled else "",
                )
            rigged = FbxUtils._force_rig_readability(written, opts)
            if rigged:
                overruled = [
                    r for r in rigged if r.partition("=")[0].rstrip("+") in fbx_opts
                ]
                (logger.warning if overruled else logger.info)(
                    "FBX export ships an articulated rig: forced %s%s.",
                    ", ".join(rigged),
                    " over the options given" if overruled else "",
                )
            left_out = (
                FbxUtils._admit_shadow_sources(written, opts) if selection_only else []
            )

            with FbxUtils._carriers_shippable(written):
                dropped = []
                if shipping is not None:
                    bpy.ops.object.select_all(action="DESELECT")
                    for obj in shipping:
                        if obj in left_out:
                            continue
                        # An unselectable object must not kill the whole export
                        # (an excluded-collection member makes select_set RAISE),
                        # but it will be silently absent from the FBX — a hidden
                        # object "succeeds" without selecting. Compare requested
                        # vs actually-selected and surface the difference below.
                        try:
                            obj.select_set(True)
                            selected = obj.select_get()
                        except RuntimeError:
                            selected = False
                        if not selected:
                            dropped.append(obj.name)

                if dropped:
                    shown = ", ".join(dropped[:10]) + (
                        " …" if len(dropped) > 10 else ""
                    )
                    msg = (
                        f"{len(dropped)} requested object(s) cannot be selected and "
                        f"will be DROPPED from the FBX (hidden, selection-locked, or "
                        f"outside the active view layer): {shown}"
                    )
                    if strict:
                        raise RuntimeError(msg)
                    logger.warning(msg)
                if selection_only and not CoreUtils.selected_objects():
                    raise RuntimeError("Nothing selected to export.")
                scene = bpy.context.scene
                with _FbxUtilsInternal._range_covering(
                    scene,
                    (FbxUtils._pending_takes or ()) if opts.get("bake_anim") else (),
                ), FbxUtils._raw_write_scoped(
                    CoreUtils.selected_objects() if selection_only else ()
                ):
                    # What hangs under a light or a camera is written where the
                    # scene has it (upstream_patches.TURNED_PARENTS), and no
                    # custom property as Python's repr (PROPERTY_REPRS).
                    with TURNED_PARENTS.applied(), PROPERTY_REPRS.applied():
                        bpy.ops.export_scene.fbx(filepath=filepath, **opts)
                    # One rewrite of the file for what the exporter cannot
                    # write: the keyed visibility (_add_visibility_curves), and
                    # the armed takes, consumed by every write until
                    # reset_takes -- the Maya-parity sticky-state semantics (see
                    # apply_takes). A failing rewrite raises: the promised
                    # per-shot clips are the write's contract, and the
                    # single-take file on disk saying otherwise must not pass
                    # as success.
                    visibility = (
                        _FbxUtilsInternal._visibility_curves(
                            written, scene.frame_start, scene.frame_end
                        )
                        if opts.get("bake_anim")
                        else {}
                    )
                    if visibility or FbxUtils._pending_takes:
                        _FbxUtilsInternal._rewrite_animation(
                            filepath,
                            FbxUtils._pending_takes,
                            visibility,
                            (scene.frame_start, scene.frame_end),
                            scene.name,
                        )
                    if opts.get("bake_anim"):
                        # Blender's exporter writes no take for a file nothing
                        # moves in: the takes the records play on are added.
                        fps = scene.render.fps / scene.render.fps_base
                        takes = FbxUtils._pending_takes or [
                            (scene.name, scene.frame_start, scene.frame_end)
                        ]
                        ptk.FbxMedia.hold_takes(
                            filepath,
                            {name: (start / fps, end / fps) for name, start, end in takes},
                            shotless=not FbxUtils._pending_takes,
                            logger=logger,
                        )
        if opts.get("use_custom_props"):
            _FbxUtilsInternal._drop_format_settings(filepath, written)
        return filepath

    #: The curves Blender's FBX importer drops that :meth:`import_fbx` lands
    #: (its ``channels``): ``"visibility"`` -- each node's ``Visibility``, as
    #: stepped ``hide_viewport`` / ``hide_render`` keys inherited down the
    #: hierarchy -- and ``"properties"`` -- every animated user property (a
    #: DCC's custom attribute: the render effects' ``opacity`` / ``highlight``,
    #: any other) as its custom property's fcurve.
    IMPORT_CHANNELS = ("visibility", "properties")

    @staticmethod
    def import_fbx(
        filepath, stash=True, logger=None, channels=IMPORT_CHANNELS, **fbx_opts
    ):
        """Import an FBX file -- ALL of its animation (over ``bpy.ops.import_scene.fbx``).

        Args:
            filepath: the ``.fbx`` to import (``$VARS`` expanded). Raises ``FileNotFoundError`` if
                absent.
            stash: Park each take that disagrees with the takes that play WHOLE as a Key
                Stash clip named after it (``btk.KeyStash``: retrievable, previewable,
                export-inert) -- the default. ``False`` plays the same animation, parks
                nothing and WARNS naming each take left out: for a throwaway import (a
                staged comparison scene) that must not write Key Stash records.
            logger: Where the import reports (the INFO line, the warnings); default this
                module's logger.
            channels: Which of the curves the importer drops are landed
                (:attr:`IMPORT_CHANNELS`, all by default); ``()`` lands none -- for a
                caller that carries them another way (the Maya bridge, whose manifest
                replays the source scene's own).
            **fbx_opts: forwarded to ``bpy.ops.import_scene.fbx``.

        Returns:
            list: the objects created by the import (those newly added to ``bpy.data.objects``).

        Raises:
            FileNotFoundError: *filepath* does not exist.
            ValueError: *channels* names a family :attr:`IMPORT_CHANNELS` does not.

        No importer merges takes: Blender's makes an action per (take, object), hands each
        object the FIRST take keying it and parks the rest under a fake user, so a Shots
        Only file played its first shot and a whole-timeline take listed after its slices
        played a slice. ``ptk.FbxFile.take_layout`` sorts the file's takes, and the importer
        reads ONE file holding exactly what plays and what is parked:

        * no animation / one take -- the file as it is;
        * covered (a whole-timeline take beside its slices) -- the covering take alone,
          the slices dropped from a scratch copy;
        * merged (one take per shot, per-object takes, gap-0 seams) -- the takes merged
          into one (``ptk.FbxMedia.merge_takes``) in a scratch copy;
        * conflicted (a clip library: takes keying the same channels differently) -- the
          file's current take, plus every take agreeing with it, plays; each other take
          rides the same scratch copy whole and is stashed after the import.

        No ``<object>|<take>`` action is left behind, the scratch copy is deleted, and one
        INFO line says what happened. The twin of mayatk's ``FbxUtils.import_scene`` (same
        ``stash`` / ``logger``), which plays the same takes through ``FBXImportSetTake``.

        ``anim_offset`` defaults to 0.0 here, not Blender's 1.0: an imported curve keeps
        the frames it was authored on, which is what Maya's own importer does.

        Blender's importer animates transforms, shape keys and camera lenses only: a
        node's ``Visibility`` and every custom-attribute curve (``opacity``,
        ``highlight``) were read and dropped -- a production module keyed them on 558
        channel-takes and none arrived. Each lands here (*channels*) exactly where the
        Maya bridge's pull lands it, in the same take structure: stepped
        ``hide_viewport`` / ``hide_render`` keys (a group's inherited by every
        descendant without its own, as Maya shows them, and a hidden group's parts
        hidden with it), a custom property's fcurve
        through ``RenderEffects.apply_channel_records``.

        Every sibling armature binds its meshes here, which the stock importer does not do
        (``env_utils.upstream_patches.SIBLING_ARMATURES``) -- so this wrapper is the only
        supported way to import an FBX that carries more than one skeleton. Keys arrive
        as they were set, too: the stock importer makes every one linear, so easing,
        steps and whole turns were lost (``upstream_patches.KEY_INTERPOLATION``).
        What hangs under a locator that was frozen in place stands where the file
        says, not moved by the locator's offset again (``upstream_patches.NODE_OFFSETS``).
        A setting of the format itself that a file states as a person's property
        (``ptk.FbxFile.own_properties``: Maya's importer makes such attributes) is
        read as the setting it is (``upstream_patches.NODE_SETTINGS``), and is no
        custom property here. A cloud-only texture is named and not opened, which
        would download it.
        """
        import bpy

        log = logger or logging.getLogger(__name__)
        filepath = os.path.abspath(os.path.expandvars(filepath))
        if not os.path.isfile(filepath):
            raise FileNotFoundError(f"FBX not found: {filepath}")
        channels = tuple(channels or ())
        unknown = sorted(set(channels) - set(FbxUtils.IMPORT_CHANNELS))
        if unknown:
            raise ValueError(
                f"Unknown FBX import channel(s) {unknown}; "
                f"expected any of {FbxUtils.IMPORT_CHANNELS}."
            )
        # Blender's importer defaults this to 1.0, so a curve authored at frames
        # 1-10 arrives at 2-11 and every Maya -> Blender -> Maya hop drifts a frame
        # further (measured on a production module: 3845/4738 -> 3846/4739 ->
        # 3847/4740). Maya's importer shifts nothing, so 0.0 is what makes the two
        # agree. A caller that wants the shift still passes it.
        fbx_opts.setdefault("anim_offset", 0.0)
        fbx, layout = _FbxUtilsInternal._take_layout(filepath, log)
        # Read now, so the parsed file (its every curve decoded) is not held
        # through the import.
        dropped = _FbxUtilsInternal._dropped_channels(
            fbx if layout and fbx_opts.get("use_anim", True) else None,
            channels,
            filepath,
            log,
        )
        del fbx
        alternatives = list(layout["stash"]) if layout else []
        parked = alternatives if stash else []
        with ptk.TempArtifacts("btk_fbx_takes", policy="scoped") as scratch:
            source, play = filepath, None
            if layout is not None:
                try:
                    source, play = _FbxUtilsInternal._take_source(
                        filepath,
                        layout,
                        parked,
                        lambda: scratch.path(extension=".fbx"),
                    )
                except (ValueError, OSError) as error:  # never refuse the import
                    log.warning(
                        f"FBX {os.path.basename(filepath)}: its takes could not be "
                        f"combined ({error}); it imports as written, each object "
                        "playing the first take that keys it."
                    )
                    layout, parked, alternatives = None, [], []
            before = set(bpy.data.objects)
            before_actions = set(bpy.data.actions)
            before_images = set(bpy.data.images)
            # Same contract as export above: io_scene_fbx reads context internally
            # (it selects the imported objects), so a window must be in context —
            # driven bare from tentacle's Qt event-pump timer, context.window is
            # None and the op raises. A light in the file no longer aborts the
            # whole import (upstream_patches.LIGHT_SHADOWS).
            with CoreUtils.window_context_override(), SIBLING_ARMATURES.applied(), NODE_OFFSETS.applied():
                with NODE_SETTINGS.applied(), KEY_INTERPOLATION.applied(), LIGHT_SHADOWS.applied():
                    with _FbxUtilsInternal._cloud_images_named():
                        bpy.ops.import_scene.fbx(filepath=source, **fbx_opts)
            created = [o for o in bpy.data.objects if o not in before]
        for image in bpy.data.images:
            # The importer spells a texture through the FBX's own folder
            # (``<fbx folder>/../../maps/wall.png``), so the file went missing
            # with that folder: named where it is.
            if image not in before_images and ".." in image.filepath and not image.filepath.startswith("//"):
                image.filepath = os.path.normpath(image.filepath)
        from blendertk.node_utils.data_nodes import DataNodes

        for obj in created:
            for name in ptk.FbxFile.own_properties(obj.keys()):
                del obj[name]
        _FbxUtilsInternal._hide_below(created)
        DataNodes.conceal(created)
        if dropped and layout is not None:
            # Before the takes settle: a parked take's curves ride its stash.
            try:
                _FbxUtilsInternal._land_channels(
                    dropped,
                    layout,
                    play,
                    parked,
                    created,
                    [a for a in bpy.data.actions if a not in before_actions],
                    float(fbx_opts["anim_offset"]),
                    filepath,
                    log,
                )
            except Exception as error:  # noqa: BLE001 - never refuse the import
                log.warning(
                    f"FBX {os.path.basename(filepath)}: its visibility and "
                    f"custom-property curves could not be landed ({error}).",
                    exc_info=True,
                )
        stashed: List[str] = []
        if parked:
            stashed = _FbxUtilsInternal._settle_takes(
                filepath,
                [a for a in bpy.data.actions if a not in before_actions],
                play,
                parked,
                log,
            )
        if layout is not None:
            _FbxUtilsInternal._log_takes(
                filepath,
                layout,
                play,
                stashed,
                [] if stash else alternatives,
                log,
            )
        try:
            FbxUtils._adopt_lod_heights(filepath, created, log)
        except Exception as error:  # noqa: BLE001 - never refuse the import
            log.warning(f"FBX {os.path.basename(filepath)}: its LOD switch heights were not read ({error}).")
        # What a reader says of the file (ptk.FbxMedia.report): each record its
        # note names and it lacks, or records with no note, a warning; a plain
        # file, the usual import, at DEBUG; a file holding all its note names,
        # nothing.
        ptk.HandoffRecord.say(
            lambda: ptk.FbxMedia.report(filepath),
            log,
            f"FBX {os.path.basename(filepath)}",
        )
        return created

    @staticmethod
    def _adopt_lod_heights(filepath: str, created: List, log) -> List[str]:
        """Give each imported LOD group Empty the switch heights its FBX
        LodGroup states (``ptk.FbxMedia.lod_heights``) as ``lod_heights``,
        which the exporter writes back: Blender's importer reads the node type
        and drops the thresholds, so a group from another DCC's file (or the
        GLB-to-FBX conversion) re-exported at the default ladder. Read only
        when an imported name is a LOD level; one already stating heights keeps
        its own. Returns the groups given heights."""
        from blendertk.edit_utils.lods import LodUtils

        # The file's names; an import beside a namesake takes Blender's ".001".
        if not ptk.LodChain.names_levels(
            CoreUtils.strip_dup_suffix(o.name) for o in created
        ):
            return []
        try:
            stated = ptk.FbxMedia.lod_heights(filepath)
        except (OSError, ValueError) as error:
            log.debug(f"FBX {os.path.basename(filepath)}: LOD heights not read ({error}).")
            return []
        adopted = []
        for obj in created:
            if obj.type != "EMPTY" or LodUtils.HEIGHTS in obj.keys():
                continue
            heights = stated.get(obj.name) or stated.get(
                CoreUtils.strip_dup_suffix(obj.name)
            )
            if heights and len(heights) == len(obj.children):
                obj[LodUtils.HEIGHTS] = [float(h) for h in heights]
                adopted.append(obj.name)
        if adopted:
            log.info(f"FBX {os.path.basename(filepath)}: LOD switch heights read for {', '.join(adopted)}.")
        return adopted

    @staticmethod
    def scene_settings(filepath):
        """The time setup an FBX file itself carries, as a (partial) ``scene`` record
        (see ``EnvUtils.SCENE_SETTINGS_KEYS``): ``fps`` from ``GlobalSettings``
        (``TimeMode`` / ``CustomFrameRate``) and the animation range as the union of
        the AnimationStacks' ``LocalStart`` / ``LocalStop`` (what Maya's
        *Fill Timeline* reads), else ``GlobalSettings`` ``TimeSpanStart`` /
        ``TimeSpanStop`` — Maya writes both; Blender's exporter writes a dummy 0-1 s
        global span and the real range on the stack. ktime → frames at that fps. The
        fallback for a source with no conversion manifest — Blender's importer applies
        the fps but drops the span. Keys the file doesn't pin are omitted; ``{}`` for
        an unparsable file.
        """
        from io_scene_fbx import parse_fbx
        from io_scene_fbx.fbx_utils import FBX_FRAMERATES

        filepath = os.path.abspath(os.path.expandvars(filepath))
        try:
            root, version = parse_fbx.parse(filepath)
        except Exception:  # noqa: BLE001 — a record, never a failed import
            return {}
        gs = _FbxUtilsInternal._find_elem(root, b"GlobalSettings")
        props = gs and _FbxUtilsInternal._find_elem(gs, b"Properties70")
        raw = {}
        for p in props.elems if props else ():
            if p.id == b"P" and p.props:
                raw[p.props[0]] = p.props[-1]
        # Same resolution as the importer: a named TimeMode wins, else CustomFrameRate.
        by_mode = {eid: val for val, eid in FBX_FRAMERATES[1:]}
        fps = by_mode.get(raw.get(b"TimeMode"), raw.get(b"CustomFrameRate"))
        out = {}
        if fps and float(fps) > 0:
            out["fps"] = float(fps)
        spans = []
        objects = _FbxUtilsInternal._find_elem(root, b"Objects")
        for stack in (
            _FbxUtilsInternal._find_elems(objects, b"AnimationStack") if objects else ()
        ):
            sprops = _FbxUtilsInternal._find_elem(stack, b"Properties70")
            local = {}
            for p in sprops.elems if sprops else ():
                if p.id == b"P" and p.props:
                    local[p.props[0]] = p.props[-1]
            if b"LocalStop" in local:
                spans.append((local.get(b"LocalStart", 0), local[b"LocalStop"]))
        if not spans:
            start, stop = raw.get(b"TimeSpanStart"), raw.get(b"TimeSpanStop")
            if start is not None and stop is not None:
                spans.append((start, stop))
        if "fps" in out and spans:
            start = min(s for s, _ in spans)
            stop = max(e for _, e in spans)
            if stop > start:
                per_frame = _FbxUtilsInternal._file_ktime(root, version) / out["fps"]
                out["anim_start"] = int(round(start / per_frame))
                out["anim_end"] = int(round(stop / per_frame))
        return out

    @staticmethod
    def export_selection_fbx(filepath=None, objects=None, strict=False, **fbx_opts):
        """Export the selection (or ``objects``) to an FBX file for an external-app hand-off.

        The non-interactive counterpart of the scene slot's "Export Selection" — used by the
        Substance / Marmoset / RizomUV bridges to stage the current selection. Thin selection-only
        alias for :meth:`FbxUtils.export` (``strict`` passes through — see there).
        """
        return FbxUtils.export(
            filepath=filepath,
            objects=objects,
            selection_only=True,
            strict=strict,
            **fbx_opts,
        )

    @staticmethod
    def embed_dependencies(
        file_path: str,
        search_dirs: Optional[Iterable[str]] = None,
        logger: Optional[logging.Logger] = None,
        walk_root: Optional[str] = None,
        files: Optional[Iterable[Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        """Embed every file a written FBX's scene records name, in place.

        The records name their files by file name -- ``lightmaps`` its
        maps and reflection probe, ``shadows`` its silhouette, atlas
        and horizon maps, ``materials`` each material's maps -- and a
        lighting-only bake binds its maps to no material (nor can an
        openPBRSurface's slots carry its own), so the FBX carried none of
        them and every consumer had them copied in beside it. ``ptk.FbxMedia.embed_dependencies`` puts each
        inside the file under its name, the form Unity's importer extracts,
        resolved where this scene keeps it: *search_dirs*, else
        :meth:`LightmapRecords.search_dirs` -- the folders the GLB build joins
        the same names against; what those miss is looked for anywhere
        under *walk_root*, the folder the exporter's path check walks. The
        audio the file's ``audio`` events play rides in too, each
        strip's file under its event's name (:meth:`AudioUtils.track_files`).
        The last of the passes :meth:`finish_deliverable` runs. Mirror of
        mayatk's.

        Never raises -- a failure is a warning and the file stays as written.
        A file that is not a binary FBX is left alone.

        Parameters:
            file_path: The FBX just written from this scene.
            search_dirs: Folders to resolve the names against, in priority
                order; ``None`` asks the scene.
            walk_root: Where a name they miss is searched for, recursively;
                ``None`` takes the scene's texture root, ``""`` none.
            files: Further files to embed (paths or ``(name, path)`` pairs);
                ``None`` takes the audio the file's events play.
            logger: Where the outcome is said; this module's otherwise.

        Returns:
            ``ptk.FbxMedia.embed_dependencies``'s report (``"named"``,
            ``"embedded"``, ``"present"``, ``"missing"``, ``"bytes"``), or
            ``None`` when the file is not a binary FBX or the pass failed.
        """
        log = logger or logging.getLogger(__name__)
        if not ptk.FbxFile.is_fbx(file_path):
            return None
        try:
            search_dirs, walk_root, files = FbxUtils._dependency_inputs(
                file_path, search_dirs, walk_root, files, log
            )
            return ptk.FbxMedia.embed_dependencies(
                file_path,
                search_dirs=search_dirs,
                walk_root=walk_root,
                files=files,
                logger=log,
            )
        except Exception as error:  # noqa: BLE001 -- the deliverable already shipped
            log.warning(f"FBX dependencies: not embedded -- the pass failed: {error}")
            log.debug("Dependency pass failed.", exc_info=True)
            return None

    @staticmethod
    def state_lights(
        file_path: str,
        objects: Optional[Iterable[Any]] = None,
        logger: Optional[logging.Logger] = None,
    ) -> Dict[str, List[str]]:
        """Set each light of the FBX just written from its statement, so the
        file, the GLB converted from it and the USD of the same scene state
        one light (``ptk.MeshConvert.state_fbx_lights``; the FBX twin of
        ``UsdUtils.state_lights``). Mirror of mayatk's
        ``FbxUtils.state_lights``, by name, signature and behavior: the same
        pass, each host's read; what each writer gets wrong differs.

        Blender's FBX writer states a light as its energy times 100, a
        point's watts like a sun's strength (measured 2026-12-08), which no
        reader takes for the light Blender draws. Each light is read by
        ``LightStatements.read`` and its FBX light set from the statement,
        joined by its path, else by its name. Run right after the write,
        before the GLB conversion or a reader opens the file; the scene is
        not touched. The writer keys none of a light's values, so a light
        whose data the scene animates is stated at the scene's frame, and
        named. A light the file holds that the read states nothing of keeps
        the writer's numbers, and is named once with the read's reason.

        Parameters:
            file_path: The FBX just written.
            objects: The lights to state; ``None`` every light of the scene.
                One the file does not hold is passed over.
            logger: Where a light left as written or animated is named;
                pythontk's otherwise.

        Returns:
            ``ptk.MeshConvert.state_fbx_lights``' report: the lights
            ``"stated"``, and those left as written (``"unstated"``,
            ``"ambiguous"``, ``"animated"``).
        """
        from blendertk.light_utils.light_statements import LightStatements

        entries, refused = LightStatements._file_entries(objects)
        report = ptk.MeshConvert.state_fbx_lights(file_path, entries, logger=logger)
        LightStatements._name_animated("FBX", report["stated"], logger)
        if refused and ptk.FbxFile.is_fbx(file_path):
            held = {light["name"] for light in ptk.FbxFile.load(file_path, raw_payloads=False).lights()}
            for name, said in refused.items():
                if name in held:
                    (logger or logging.getLogger(__name__)).info(
                        "FBX: %s left as written, in Blender's numbers (%s)",
                        name,
                        " ".join(said) or "no statement",
                    )
        return report

    @staticmethod
    def finish_deliverable(
        file_path: str,
        glb: Optional[str] = None,
        search_dirs: Optional[Iterable[str]] = None,
        logger: Optional[logging.Logger] = None,
        walk_root: Optional[str] = None,
        files: Optional[Iterable[Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        """The passes a written FBX deliverable takes, in place.

        What the Scene Exporter and the Unity bridge run on the FBX they ship,
        after the GLB built from it (*glb*, whose geometry the highlight copies
        are drawn on; ``None`` builds that geometry, no lightmap encoded): an
        instance whose pivots differ from its siblings' gets a mesh of its
        own, the reflection probe's highlight copies go in, every file
        the records name is embedded (:meth:`embed_dependencies`'s folders
        and audio), and the folders of the machine that wrote it leave the
        file (``ptk.FbxMedia.strip_machine_paths``: the source ``.blend``,
        each embedded map's staged path). ``ptk.MeshConvert.finish_fbx_deliverable``
        is the sequence. Mirror of mayatk's.

        Never raises -- a pass that fails is a warning and the next still runs.

        Parameters:
            file_path: The FBX just written from this scene.
            glb: The GLB this export built from it, if any.
            search_dirs: Folders the records' files are resolved against;
                ``None`` asks the scene.
            walk_root: Where a name they miss is searched for, recursively;
                ``None`` takes the scene's texture root, ``""`` none.
            files: Further files to embed; ``None`` takes the strips' audio.
            logger: Where the outcome is said; this module's otherwise.

        Returns:
            ``ptk.MeshConvert.finish_fbx_deliverable``'s report, or ``None``
            when the file is not a binary FBX. A scene that cannot say where
            its files are is warned about, and the passes run on what was
            given: the split, the copies and the drop need none of it.
        """
        report = ptk.MeshConvert.finish_fbx_deliverable(
            file_path,
            glb,
            search_dirs=search_dirs,
            walk_root=walk_root,
            files=files,
            logger=logger or logging.getLogger(__name__),
            inputs=FbxUtils._dependency_inputs,
        )
        return report or None

    @staticmethod
    def _dependency_inputs(
        file_path: str,
        search_dirs: Optional[Iterable[str]],
        walk_root: Optional[str],
        files: Optional[Iterable[Any]],
        log: logging.Logger,
    ) -> Tuple[List[str], str, Iterable[Any]]:
        """:meth:`embed_dependencies`'s inputs, each ``None`` asked of the scene."""
        from blendertk.env_utils._env_utils import EnvUtils

        if search_dirs is None:
            dirs = FbxUtils.hook("dependency_dirs")
            if dirs is None:
                log.warning(
                    "No dependency-folder hook resolved (the lightmap records'): "
                    "files are searched for in the project's texture folders only."
                )
            search_dirs = dirs() if dirs else EnvUtils.texture_search_dirs()
        if walk_root is None:
            walk_root = EnvUtils.source_images_dir() or ""
        if files is None:
            files = FbxUtils._shipped_audio(file_path, log)
        return list(search_dirs), walk_root, files

    @staticmethod
    def _shipped_audio(file_path: str, log) -> List[Tuple[str, str]]:
        """``(file name, path)`` of the audio the FBX's cues play: the sounds
        its ``audio`` record names (each a strip's file under the strip id),
        resolved through this scene's strips (``ptk.FbxMedia.audio_files``). Mirror of mayatk's.
        """
        from blendertk.audio_utils._audio_utils import AudioUtils

        return ptk.FbxMedia.audio_files(file_path, AudioUtils.track_files, log)
