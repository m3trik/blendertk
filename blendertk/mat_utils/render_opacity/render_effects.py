# !/usr/bin/python
# coding=utf-8
"""Render Effects — Blender per-object render-effect channels for engine-ready control (mirror of
mayatk's ``mat_utils.render_opacity.RenderEffects``: ``btk.RenderEffects`` ↔ ``mtk.RenderEffects``;
``RenderOpacity`` is the previous name; its import alias was removed in blendertk 0.20.0).

Adds a keyable custom property per channel to objects — ``opacity`` (0-1) and ``highlight`` with its
color ramp — the channels the deliverables carry. ``key_fade`` animates a fade and, for opacity,
**mirrors it onto the object's render visibility** (stepped, hidden when opacity ≤ 0), as mayatk
mirrors it onto ``visibility``. ``key_fade`` / ``key_pulse`` key from the scene's effect recipe
(``scene_recipe``) unless told otherwise, as the Shot Manifest's build does through ``apply_effect``
-- every key landing through the one writer, ``write_keys``. The exports read the authored channels, not that mirror: for an FBX
write ``prepare_for_export`` stages one transient curve proxy per keyed channel (a child
``<object>__<channel>`` whose ``scale.x`` carries the curve; ``finish_export`` removes them), which
Unity's ``RenderEffectsImporter`` rebinds -- it reconstructs a fade from the visibility mirror only
for a file exported before that transport existed -- and the GLB derives presence from the authored
channels (an opacity at 0 is presence, by the ``render_effects`` contract). ``prepare_for_export``
writes no visibility mirror.

**Divergences from Maya (documented, not reductions):**
  - **No attribute-vs-material split** -- in either DCC now: the viewport material binding (Maya's
    "material" mode, the material drivers here) was retired 2026-09-05 and the mode removed
    2026-09-21; lookdev is the WebXR push.
  - **No transform/shape split & no ``visibility`` attr.** The visibility analog is the object's
    ``hide_render`` (render visibility), keyed stepped.

``import bpy`` is deferred into the call bodies so the module resolves headless / under the .venv.
"""

from typing import Optional

import pythontk as ptk


class RenderEffects(ptk.LoggingMixin):
    """Per-object render-effect channels: the keyable ``opacity`` prop (mirrored
    to render visibility) and the ``highlight`` prop with its color."""

    ATTR_NAME = "opacity"
    #: The highlight channel: an additive emissive intensity (0-1) plus its
    #: color, both custom properties on the object. Mirror of mayatk's
    #: ``channels.HIGHLIGHT`` row; the GLB half lives in pythontk's table.
    HIGHLIGHT_ATTR = "highlight"
    #: The two ends of the highlight's color ramp: the property read at
    #: intensity 1 and the one read at 0. Mirror of mayatk's
    #: ``HIGHLIGHT.color_stops``; the published keys the GLB carrier expects
    #: are pythontk's, and :data:`HIGHLIGHT_TRACK_STOPS` states them so the two
    #: spellings of one concept sit side by side rather than in two files.
    HIGHLIGHT_COLOR_STOPS = ptk.ColorStops("highlightColor", "highlightColorDim")
    HIGHLIGHT_TRACK_STOPS = ptk.ColorStops("highlight_color", "highlight_color_dim")
    CHANNELS = ("opacity", "highlight")
    #: The fcurve data paths of every render-effect property (the channels
    #: and both ends of the highlight color) -- the mirror of mayatk's
    #: ``ChannelSpec.attrs``, what the shot system reads as content beside the
    #: transform channels.
    PROP_PATHS = tuple(f'["{n}"]' for n in CHANNELS + HIGHLIGHT_COLOR_STOPS.keys)
    #: Custom property stamping a transient curve-proxy Empty: the GLB
    #: conversion strips nodes carrying it and the Unity importer rebinds and
    #: deletes them. Read off its contract (``ptk.SceneRecords.TRANSPORT``), not
    #: ``ptk.MeshConvert``, which would load the mesh converter with this module.
    PROXY_MARKER = ptk.SceneRecords.TRANSPORT.marker
    #: ``<object>__<channel>`` (``ptk.SceneRecords.TRANSPORT``).
    PROXY_SEPARATOR = ptk.SceneRecords.TRANSPORT.separator
    # The render-visibility channel mirrored from opacity (Blender's m_Enabled analog).
    VIS_PATH = "hide_render"

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _resolve(objects):
        import bpy

        if objects is None:
            from blendertk.core_utils._core_utils import CoreUtils

            # not bpy.context.selected_objects: absent windowless (the Qt pump)
            return list(CoreUtils.selected_objects())
        out = []
        for o in objects:
            obj = bpy.data.objects.get(o) if isinstance(o, str) else o
            if obj is not None:
                out.append(obj)
        return out

    @classmethod
    def ensure_opacity_prop(cls, obj, value=1.0):
        """Seed the keyable ``opacity`` custom property (0-1) with UI limits if absent."""
        if cls.ATTR_NAME not in obj:
            obj[cls.ATTR_NAME] = float(value)
        try:
            obj.id_properties_ui(cls.ATTR_NAME).update(
                min=0.0, max=1.0, soft_min=0.0, soft_max=1.0, default=1.0
            )
        except (AttributeError, TypeError, KeyError):
            pass

    @staticmethod
    def _fcurve(obj, data_path, index=-1):
        """*obj*'s fcurve for *data_path* (slot-aware via the shared anim_utils helper — Blender
        4.4+/5.x drop the legacy flat ``action.fcurves``)."""
        from blendertk.anim_utils._anim_utils import AnimUtils

        for fc in AnimUtils.get_fcurves([obj]):
            if fc.data_path == data_path and (index < 0 or fc.array_index == index):
                return fc
        return None

    @staticmethod
    def _remove_fc(obj, fc):
        """Remove fcurve *fc* from *obj*'s action (slot-aware, via the shared anim_utils helper)."""
        from blendertk.anim_utils._anim_utils import AnimUtils

        ad = getattr(obj, "animation_data", None)
        if ad and ad.action is not None and fc is not None:
            try:
                AnimUtils._remove_fcurve(
                    ad.action, getattr(ad, "action_slot", None), fc
                )
            except (RuntimeError, ReferenceError, ValueError):
                pass

    # ------------------------------------------------------------ hand-off transfer
    # Mirror of mayatk's ``channel_records`` / ``apply_channel_records``: neither
    # carrier animates a custom property, so the shot store's transfer carries
    # these records (``ptk.ShotTransfer``'s ``channels`` payload). Labels are
    # mayatk's attribute spelling -- a vector property's components as leaves
    # (``highlightColorR``) -- so one vocabulary serves both directions.

    #: Blender interpolation -> the transfer's; anything else is ``"smooth"``.
    _INTERP_FROM_BLENDER = {"CONSTANT": "step", "LINEAR": "linear"}
    _BLENDER_FROM_INTERP = {"step": "CONSTANT", "linear": "LINEAR", "smooth": "BEZIER"}

    @classmethod
    def _axes_for(cls, obj, prop: str) -> str:
        """The leaf letters a vector property's components travel under."""
        if prop in cls.HIGHLIGHT_COLOR_STOPS.keys:
            return "RGB"
        try:
            subtype = obj.id_properties_ui(prop).as_dict().get("subtype")
        except (AttributeError, TypeError, KeyError):
            subtype = None
        return "RGB" if subtype in ("COLOR", "COLOR_GAMMA") else "XYZ"

    @classmethod
    def _fc_keys(cls, fc) -> list:
        """``[[frame, value, interpolation], ...]`` for *fc* (``[]`` for none)."""
        if fc is None:
            return []
        return [
            [
                float(k.co[0]),
                float(k.co[1]),
                cls._INTERP_FROM_BLENDER.get(getattr(k, "interpolation", ""), "smooth"),
            ]
            for k in fc.keyframe_points
        ]

    @classmethod
    def channel_records(cls, objects=None) -> dict:
        """``{object name: {label: {"value", "keys"}}}`` -- every render-effect
        property *objects* carry (keyed or not) and every other keyed numeric
        custom property, a key being ``[frame, value, interpolation]``.

        Parameters:
            objects: The objects to read (``None`` = every object).
        """
        import bpy
        from blendertk.anim_utils._anim_utils import AnimUtils

        declared = tuple(cls.CHANNELS) + tuple(cls.HIGHLIGHT_COLOR_STOPS.keys)
        objs = cls._resolve(objects) if objects is not None else list(bpy.data.objects)
        out: dict = {}
        for obj in objs:
            if obj.get(cls.PROXY_MARKER):
                continue
            fcurves: dict = {}
            if getattr(obj, "animation_data", None):
                for fc in AnimUtils.get_fcurves(obj):
                    path = fc.data_path
                    if path.startswith('["') and path.endswith('"]'):
                        fcurves.setdefault(path[2:-2], {})[fc.array_index] = fc
            records: dict = {}
            for prop in dict.fromkeys(list(declared) + list(fcurves)):
                if prop not in obj.keys() or prop == cls.PROXY_MARKER:
                    continue
                value = obj[prop]
                curves = fcurves.get(prop, {})
                if not curves and prop not in declared:
                    continue
                if isinstance(value, (int, float)):
                    fc = curves.get(0, curves.get(-1))
                    records[prop] = {"value": float(value), "keys": cls._fc_keys(fc)}
                    continue
                try:
                    components = [float(c) for c in value]
                except (TypeError, ValueError):
                    continue  # a string or a nested property: not a channel
                axes = cls._axes_for(obj, prop)
                for index, component in enumerate(components[: len(axes)]):
                    records[f"{prop}{axes[index]}"] = {
                        "value": component,
                        "keys": cls._fc_keys(curves.get(index)),
                    }
            if records:
                out[obj.name] = records
        return out

    @classmethod
    def _channel_slot(cls, obj, label: str) -> tuple:
        """``(property, array index)`` a transfer *label* lands on for *obj*."""
        if label in cls.CHANNELS:
            return label, -1
        stem, suffix = label[:-1], label[-1:]
        if stem in cls.HIGHLIGHT_COLOR_STOPS.keys and suffix in "RGB":
            return stem, "RGB".index(suffix)
        if stem in obj.keys() and not isinstance(obj[stem], (int, float, str)):
            axes = cls._axes_for(obj, stem)
            if suffix in axes:
                return stem, axes.index(suffix)
        return label, -1

    @staticmethod
    def _set_prop(obj, prop: str, index: int, value: float) -> None:
        """Set a custom property, or one component of a vector one."""
        if index < 0:
            obj[prop] = value
            return
        current = obj.get(prop)
        try:
            components = [float(c) for c in current]
        except TypeError:
            components = []
        components += [0.0] * (index + 1 - len(components))
        components[index] = float(value)
        obj[prop] = components

    @classmethod
    def apply_channel_records(cls, obj_name, records: dict) -> int:
        """Land :meth:`channel_records` records on the object; returns the
        properties written (mirror of mayatk's).

        A declared channel is seeded through its own ensurer (limits and the
        color ramp are the channel's); any other label lands as a float, or
        as one component of an existing vector property. Frames must already
        be on the scene's clock. Each label's keys land in one bulk write
        (:meth:`_land_keys`).
        """
        import bpy

        obj = bpy.data.objects.get(obj_name) if isinstance(obj_name, str) else obj_name
        if obj is None:
            return 0
        written = 0
        for label, rec in (records or {}).items():
            prop, index = cls._channel_slot(obj, label)
            if prop in cls.CHANNELS or prop in cls.HIGHLIGHT_COLOR_STOPS.keys:
                channel = cls.ATTR_NAME if prop == cls.ATTR_NAME else cls.HIGHLIGHT_ATTR
                cls._ensure_channel(
                    [obj], channel, auto_create=True, delete_visibility_keys=False
                )
            elif prop not in obj.keys():
                obj[prop] = 0.0 if index < 0 else [0.0, 0.0, 0.0]
            value = rec.get("value")
            if value is not None:
                cls._set_prop(obj, prop, index, float(value))
            keys = []
            for key in rec.get("keys") or []:
                try:
                    frame, val = float(key[0]), float(key[1])
                except (TypeError, ValueError, IndexError):
                    continue
                interp = cls._BLENDER_FROM_INTERP.get(
                    key[2] if len(key) > 2 else "smooth", "BEZIER"
                )
                keys.append((frame, val, interp))
            if keys:
                cls._land_keys(obj, prop, index, keys)
            written += 1
        return written

    @classmethod
    def _land_keys(cls, obj, prop: str, index: int, keys: list) -> None:
        """Key ``(frame, value, interpolation)`` *keys* on *obj*'s custom
        property *prop* (component *index*, ``-1`` for a scalar) as
        :meth:`set_key` per key would, in one bulk write
        (``AnimUtils._insert_keys``): a key on a keyed frame replaces it, and
        the property ends at the last key's value. Each interpolation lands on
        its own point only (``set_key`` also restyles a subframe key's
        whole-frame neighbor), and an artist's FREE / ALIGNED handles are not
        cut by the insert's subdivision.

        The curve is looked up once; a missing one is made by keying the
        first key, so its action, slot and settings are ``keyframe_insert``'s.
        Per key, the insert scanned every curve and every point of its own --
        quadratic in its length (20 curves x 2000 keys: 59 s).
        """
        from blendertk.anim_utils._anim_utils import AnimUtils

        data_path = f'["{prop}"]'
        fc = cls._fcurve(obj, data_path, index)
        if fc is None:
            cls._set_prop(obj, prop, index, keys[0][1])
            obj.keyframe_insert(data_path=data_path, frame=keys[0][0], index=index)
            fc = cls._fcurve(obj, data_path, index)
        if fc is None:  # keyed where no slot shows it: key one by one, as ever
            for frame, value, interp in keys:
                cls.set_key(obj, data_path, frame, value, interp, index=index)
            return
        AnimUtils._insert_keys(fc, keys)
        cls._set_prop(obj, prop, index, keys[-1][1])

    @classmethod
    def objects_with_visibility_keys(cls, objects) -> list:
        """The subset of *objects* that already have keyframes on render visibility."""
        return [
            o for o in cls._resolve(objects) if cls._fcurve(o, cls.VIS_PATH) is not None
        ]

    # ------------------------------------------------------------------ create / remove
    @classmethod
    def create(
        cls,
        objects=None,
        mode: str = "attribute",
        delete_visibility_keys: bool = False,
        channel: str = "opacity",
    ):
        """Add the channel's prop to *objects* (or remove it).

        ``mode`` mirrors mayatk: ``"attribute"`` adds the prop, ``"remove"``
        delegates to :meth:`remove`, and anything else -- the retired
        ``"material"`` included -- is refused (logged, ``{}`` returned) before
        any object is touched. Only the named *channel*'s prior state is
        cleared. For the opacity (presence) channel alone, objects with
        existing visibility keys raise unless *delete_visibility_keys* is True.
        """
        if mode not in ("attribute", "remove"):
            # Refused up front, as mayatk does: past this point the channel's
            # prior state (and, with delete_visibility_keys, the objects'
            # visibility keys) is cleared.
            cls.logger.error(f"Unknown mode: {mode}")
            return {}

        objects = cls._resolve(objects)
        if not objects:
            cls.logger.warning("No objects selected.")
            return {}

        # The presence channel's guard alone (mirror of mayatk): a highlight never
        # writes render visibility, so an object's fade mirror is no reason to
        # refuse one.
        vis_keyed = (
            cls.objects_with_visibility_keys(objects)
            if channel == cls.ATTR_NAME
            else []
        )
        if vis_keyed:
            names = [o.name for o in vis_keyed]
            if delete_visibility_keys:
                for o in vis_keyed:
                    cls._remove_fc(o, cls._fcurve(o, cls.VIS_PATH))
                    o.hide_render = False
                cls.logger.info("Deleted visibility keys on: %s", ", ".join(names))
            else:
                raise RuntimeError(
                    f"Visibility keys found on: {', '.join(names)}. Enable 'Delete Visibility "
                    "Keys' or remove them manually before applying opacity."
                )

        # Clean the named channel's prior state first (legacy drivers too) --
        # only that channel, as mayatk: removing them all wiped a fading
        # object's opacity keys to give it a highlight.
        cls.remove(objects, channel=channel)
        if mode == "remove":
            return {}

        results = {}
        for obj in objects:
            if channel == cls.HIGHLIGHT_ATTR:
                cls.ensure_highlight_props(obj)
            else:
                cls.ensure_opacity_prop(obj, 1.0)
            results[obj.name] = {channel: True}
        return results

    @classmethod
    def ensure_highlight_props(cls, obj, color=None, dim_color=None):
        """Seed ``highlight`` (0-1, keyable) and both ends of its color ramp.

        An end the object already carries is kept: colors are written only
        where the channel is being created. Unstated ends take the effect
        recipe's defaults (``ptk.EffectRecipe``) -- the bright end the linear
        value OF #0054DD, matching mayatk's ``highlight`` attribute preset; the
        dim end BLACK on purpose, so the published ramp collapses to the
        one-color shape this channel had before the end existed.
        """
        defaults = ptk.EffectRecipe().colors
        color = defaults[0] if color is None else color
        dim_color = defaults[1] if dim_color is None else dim_color
        if cls.HIGHLIGHT_ATTR not in obj:
            obj[cls.HIGHLIGHT_ATTR] = 0.0
        try:
            obj.id_properties_ui(cls.HIGHLIGHT_ATTR).update(
                min=0.0, max=1.0, soft_min=0.0, soft_max=1.0, default=0.0
            )
        except (AttributeError, TypeError, KeyError):
            pass
        for prop, value in zip(cls.HIGHLIGHT_COLOR_STOPS.keys, (color, dim_color)):
            if prop in obj:
                continue
            obj[prop] = [float(c) for c in value[:3]]
            try:
                obj.id_properties_ui(prop).update(subtype="COLOR", min=0.0, max=1.0)
            except (AttributeError, TypeError, KeyError):
                pass

    @classmethod
    def _remove_emission_drivers(cls, obj):
        from blendertk.mat_utils._mat_utils import _MatUtilsInternal

        for mat in getattr(obj.data, "materials", None) or []:
            node = _MatUtilsInternal._principled_node(mat) if mat else None
            if node is None:
                continue
            for name, indices in (
                ("Emission Strength", (-1,)),
                ("Emission Color", (0, 1, 2)),
            ):
                socket = node.inputs.get(name)
                if socket is None:
                    continue
                path = socket.path_from_id("default_value")
                for index in indices:
                    try:
                        if index >= 0:
                            mat.node_tree.driver_remove(path, index)
                        else:
                            mat.node_tree.driver_remove(path)
                    except (TypeError, RuntimeError):
                        pass

    @classmethod
    def key_pulse(
        cls,
        objects=None,
        start=0,
        end=100,
        period=None,
        bright_fraction=None,
        ramp_fraction=None,
        lead_in=None,
        lead_out=None,
        color=None,
        dim_color=None,
        auto_create=True,
        channel="highlight",
        delete_visibility_keys=False,
        whole_frames=True,
        recipe=None,
        cycles=None,
    ):
        """Key a repeating bright/dim pulse on *channel*'s prop over ``start..end``.

        The highlight by default; on the opacity channel it is a blink (no
        render-visibility mirror, as mayatk). A color for a channel with no
        color ramp is skipped.

        Mirror of mayatk's ``RenderEffects.key_pulse``: four LINEAR keys per
        cycle (bright hold, ramp down, dim hold, ramp up), because the published
        ramp is read linearly. Every cadence argument left ``None`` -- *period*
        and the leads in FRAMES -- comes from *recipe* (the scene's,
        :meth:`scene_recipe`, when omitted) at the scene's rate, so a pulse keyed
        at 24 fps beats as one keyed at 30; a lead left ``None`` beside a given
        *period* or *ramp_fraction* is that cycle's own ramp. Channel creation is owned here too
        (see :meth:`_ensure_channel`); a channel created here takes the recipe's
        colors, and *color* / *dim_color* are written over them when given.
        The keys already in the window are replaced.

        The train is bracketed by dim keys at *start* and *end*, because an
        F-Curve holds its first key value backwards and its last forwards: a
        pulse that merely BEGAN bright glowed for the whole timeline before it.
        *lead_in* / *lead_out* are the frames each bracket ramp takes; None
        takes the cycle's own ramp, so the ends match every interior
        transition, and 0 cuts as hard as the floor allows (one frame
        under *whole_frames*).

        *whole_frames* (the default) snaps every key to a whole frame and
        widens the brackets to :attr:`WHOLE_FRAME_GAP_MIN`; the cycle itself
        still advances by the exact *period*, so the cadence is kept. Mirror of
        mayatk's twin.

        *cycles* is how many times it beats before it holds bright to the
        trail-out, -1 as long as the window holds; the recipe's count
        (``pulse_count``) when omitted.

        Returns the keyed objects' names.
        """
        objects = cls._resolve(objects)
        recipe = recipe or cls.scene_recipe()
        cadence = recipe.pulse_cadence(cls._scene_fps() or recipe.REFERENCE_FPS)
        given = {
            "period": period,
            "bright_fraction": bright_fraction,
            "ramp_fraction": ramp_fraction,
            "lead_in": lead_in,
            "lead_out": lead_out,
            "cycles": cycles,
        }
        if period is not None or ramp_fraction is not None:
            # A caller's own cycle: a lead it does not state is that cycle's
            # own ramp (the writer's rule), not the recipe's seconds -- which
            # fit only the recipe's cycle.
            cadence["lead_in"] = cadence["lead_out"] = None
        cadence.update({k: v for k, v in given.items() if v is not None})
        # Planned once, host-free (``ptk.RampKeys.pulse``) -- the plan mayatk's
        # writer keys and the WebXR preview publishes without keying.
        plan = ptk.RampKeys.pulse(start, end, whole_frames=whole_frames, **cadence)
        if not objects or not plan:
            return []
        # The channel asked for -- this keyed the highlight whatever it was
        # given, so an opacity pulse lit the object instead of blinking it.
        cls._ensure_channel(
            objects,
            channel,
            auto_create,
            delete_visibility_keys,
            colors=recipe.colors,
        )
        start, end = plan[0][0], plan[-1][0]
        path = f'["{channel}"]'
        keyed = []
        for obj in objects:
            if channel not in obj:
                continue
            fc = cls._fcurve(obj, path)
            if fc is not None:
                # Highest index first, re-fetched each time: a removal shifts the
                # array, so a held KeyframePoint reference goes stale (RuntimeError
                # 'Keyframe not in F-Curve' when re-keying over an existing pulse).
                hits = [
                    i
                    for i, k in enumerate(fc.keyframe_points)
                    if start <= k.co[0] <= end
                ]
                for i in reversed(hits):
                    fc.keyframe_points.remove(fc.keyframe_points[i])
            # A blink on the presence channel stays one: no visibility mirror.
            cls.write_keys(obj, plan, channel, "LINEAR", mirror=False)
            for stop, value in (("hi", color), ("lo", dim_color)):
                if value is None:
                    continue
                try:
                    attr = cls._color_attr(channel, stop)
                except ValueError:  # no color ramp on this channel; mayatk skips
                    continue
                obj[attr] = [float(c) for c in value[:3]]
            keyed.append(obj.name)
        return keyed

    @classmethod
    def preview_channels(
        cls, objects, channel="highlight", keys=(), colors=None, fps=None
    ) -> dict:
        """The WebXR-push overlay that previews one effect on *objects* at *keys*.

        Mirror of mayatk's ``RenderEffects.preview_channels``: nothing is
        created, keyed or colored. The objects' names go into
        ``ptk.MeshConvert.effect_preview_channels``, and the result goes to
        ``WebXrPreview.push(data_export=...)``, which builds the GLB as if these
        keys had been authored -- with whatever the objects already carry left
        out, so the page shows this effect alone.

        Parameters:
            objects: Objects or their names.
            channel: ``"opacity"`` or ``"highlight"``.
            keys: ``[(frame, value), ...]`` -- a ``ptk.RampKeys`` plan.
            colors: ``(bright, dim)`` for the highlight; ``None`` in either
                place leaves that end to the reader's default.
            fps: The rate *keys* are quoted in; the scene's when ``None``.

        Raises:
            KeyError: For a channel that is not a render-effect channel.
            ValueError: No object resolved, or fewer than two keys.
        """
        if channel not in cls.CHANNELS:
            raise KeyError(
                f"Unknown render-effect channel {channel!r}. "
                f"Known: {', '.join(cls.CHANNELS)}."
            )
        return ptk.MeshConvert.effect_preview_channels(
            [obj.name for obj in cls._resolve(list(objects or []))],
            channel,
            keys,
            colors=colors,
            fps=fps or cls._scene_fps() or 30.0,
        )

    # ------------------------------------------------------------------ selection

    @classmethod
    def selected_objects(cls, last_only: bool = False) -> list:
        """The objects the Render Effects actions act on, by name -- mirror of
        mayatk's, whose nodes are names. With *last_only*, the selection's
        lead alone: the active object, Blender keeping no selection order (an
        active object outside the selection leaves one of the selected).

        Returns:
            Object names; ``[]`` when nothing is selected, or without Blender
            (a panel builds before any scene is there to read).
        """
        try:
            import bpy  # noqa: F401
        except ImportError:
            return []
        from blendertk.core_utils._core_utils import CoreUtils

        objects = list(CoreUtils.selected_objects())
        if last_only and objects:
            active = CoreUtils.active_object()
            objects = [active] if active in objects else objects[-1:]
        return [o.name for o in objects]

    @classmethod
    def has_channel(cls, obj, channel="opacity") -> bool:
        """Whether *obj* (an object or its name) carries *channel*'s property
        -- mirror of mayatk's.

        Raises:
            KeyError: An unknown channel.
        """
        if channel not in cls.CHANNELS:
            raise KeyError(
                f"Unknown render-effect channel {channel!r}. "
                f"Known: {', '.join(cls.CHANNELS)}."
            )
        found = cls._resolve([obj])
        return bool(found) and channel in found[0]

    @classmethod
    def select_objects(cls, objects) -> list:
        """Make *objects* (objects or names) the selection, the first one
        active, and return their names, the missing ones dropped -- mirror of
        mayatk's. A view of them, not an edit: ``CoreUtils.select`` pushes no
        undo step. With none resolved the selection is left as it was.
        """
        objects = list(objects or ())
        if not objects:
            return []
        from blendertk.core_utils._core_utils import CoreUtils

        resolved = cls._resolve(objects)
        if resolved:
            CoreUtils.select(resolved)
        return [o.name for o in resolved]

    # ------------------------------------------------------------------ color

    @classmethod
    def _color_attr(cls, channel, stop: str = "hi") -> str:
        """The property holding one end of *channel*'s color ramp.

        Parameters:
            channel: The channel name; ``"highlight"``.
            stop: ``"hi"`` (the color at intensity 1) or ``"lo"`` (at 0).

        Raises:
            KeyError: For a channel that is not a render-effect channel.
            ValueError: For one that owns no color, or an unknown *stop*.
        """
        if stop not in ("hi", "lo"):
            raise ValueError(f"Unknown colour stop {stop!r}; expected 'hi' or 'lo'.")
        if channel not in cls.CHANNELS:
            raise KeyError(
                f"Unknown render-effect channel {channel!r}. "
                f"Known: {', '.join(cls.CHANNELS)}."
            )
        if channel != cls.HIGHLIGHT_ATTR:
            raise ValueError(f"Channel {channel!r} has no colour attribute.")
        return (
            cls.HIGHLIGHT_COLOR_STOPS.hi
            if stop == "hi"
            else cls.HIGHLIGHT_COLOR_STOPS.lo
        )

    @classmethod
    def objects_with_channel(cls, channel="highlight") -> list:
        """Every object carrying the channel's property.

        Parameters:
            channel: The channel name; ``"highlight"``.

        Returns:
            Blender objects, in data order.
        """
        import bpy

        if channel not in cls.CHANNELS:
            raise KeyError(
                f"Unknown render-effect channel {channel!r}. "
                f"Known: {', '.join(cls.CHANNELS)}."
            )
        return [o for o in bpy.data.objects if channel in o]

    @classmethod
    def channel_colors(
        cls, objects=None, channel="highlight", stop: str = "hi"
    ) -> dict:
        """What each object's channel color is authored as right now.

        The read half of :meth:`set_channel_color` -- what a revision starts
        from, and what proves one landed.

        Parameters:
            objects: Objects to read. ``None`` reads every object carrying the
                channel.
            channel: The channel name; ``"highlight"``.
            stop: Which end of the ramp to read -- ``"hi"`` (the default) or
                ``"lo"``.

        Returns:
            ``{object name: (r, g, b)}``, skipping objects without the color.
        """
        attr = cls._color_attr(channel, stop)
        pool = (
            cls.objects_with_channel(channel)
            if objects is None
            else cls._resolve(objects)
        )
        colors = {}
        for obj in pool:
            if attr in obj:
                colors[obj.name] = tuple(float(c) for c in list(obj[attr])[:3])
        return colors

    @classmethod
    def channel_color_stops(cls, objects=None, channel="highlight") -> dict:
        """Both ends of each object's color ramp, high first.

        Mirror of mayatk's ``RenderEffects.channel_color_stops``. What an
        editor showing the two ends side by side seeds from: reading the pair
        in ONE pass is what lets it tell a mixed selection from an agreeing one
        without walking the scene twice. An end the object does not carry reads
        ``None``.

        Returns:
            ``{object name: ((r, g, b) | None, ...)}``, skipping objects
            carrying neither end.
        """
        props = cls.HIGHLIGHT_COLOR_STOPS.keys if channel == cls.HIGHLIGHT_ATTR else ()
        if not props:
            return {}
        pool = (
            cls.objects_with_channel(channel)
            if objects is None
            else cls._resolve(objects)
        )
        out = {}
        for obj in pool:
            stops = tuple(
                tuple(float(c) for c in list(obj[p])[:3]) if p in obj else None
                for p in props
            )
            if any(c is not None for c in stops):
                out[obj.name] = stops
        return out

    @classmethod
    def set_channel_color(
        cls, objects=None, color=None, channel="highlight", stop: str = "hi"
    ) -> list:
        """Restate an already-authored channel color, leaving its keys alone.

        The revision path for a look signed off after the pulses were keyed.
        The color is its own property rather than part of the curve, so it can
        be rewritten at any time and the animation is untouched -- which is what
        makes a scene-wide recolor a one-liner instead of a re-key.

        Parameters:
            objects: Objects to write. ``None`` takes the selection, and falls
                back to every object carrying the channel when nothing is
                selected -- the scene-wide revision this exists for.
            color: ``(r, g, b)``, linear 0-1. Required.
            channel: The channel name; ``"highlight"``.
            stop: Which end of the ramp to write -- ``"hi"`` (the default) or
                ``"lo"``.

        Returns:
            The names of the objects written.

        Raises:
            ValueError: When *color* is missing or is not three components, or
                the channel owns no color.
        """
        attr = cls._color_attr(channel, stop)
        if color is None:
            raise ValueError("A colour is required.")
        rgb = [float(c) for c in tuple(color)[:3]]
        if len(rgb) != 3:
            raise ValueError(f"Expected an (r, g, b) colour, got {color!r}.")

        pool = cls._resolve(objects)
        if objects is None and not pool:
            pool = cls.objects_with_channel(channel)
        if not pool:
            cls.logger.warning(f"No objects carry the {channel} channel.")
            return []

        written = []
        for obj in pool:
            if channel not in obj:
                cls.logger.warning(f"No {channel} channel on {obj.name}; skipped.")
                continue
            obj[attr] = rgb
            try:
                obj.id_properties_ui(attr).update(subtype="COLOR", min=0.0, max=1.0)
            except (AttributeError, TypeError, KeyError):
                pass
            written.append(obj.name)
        cls.logger.info(
            "Set %s colour to (%s) on %d object(s).",
            channel,
            ", ".join(f"{c:.3f}" for c in rgb),
            len(written),
        )
        return written

    @classmethod
    def _remove_legacy_drivers(cls, obj, channel):
        """Strip the retired preview's drivers for *channel* off *obj*'s materials."""
        if channel == cls.HIGHLIGHT_ATTR:
            cls._remove_emission_drivers(obj)
            return
        from blendertk.mat_utils._mat_utils import _MatUtilsInternal

        for mat in getattr(obj.data, "materials", None) or []:
            node = _MatUtilsInternal._principled_node(mat) if mat else None
            if node is None:
                continue
            try:
                mat.node_tree.driver_remove(
                    node.inputs["Alpha"].path_from_id("default_value")
                )
            except (TypeError, RuntimeError):
                pass

    @classmethod
    def stage_export_proxies(cls):
        """Stage one transient Empty per keyed channel per object, for the FBX write.

        Blender's FBX exporter cannot ship custom-property animation, so each
        keyed channel gets a child Empty named ``<object>__<channel>`` whose
        ``scale.x`` carries the curve -- the same idiom EmissiveGroups uses for
        its weights and the transport mayatk stages for the same channels
        (``ptk.SceneRecords.TRANSPORT``), so every reader rebinds both DCCs'
        files identically. The channels are the ones :meth:`visibility_tracks`
        publishes, ``visibility`` among them: Blender's exporter writes no
        visibility animation (``FbxUtils`` adds the native channel for Unity's
        own reader), and FBX2glTF carries none in any form (measured
        2026-11-05).
        Marked with :attr:`PROXY_MARKER`; :meth:`remove_export_proxies` deletes
        them -- the ``render_effects`` row of ``FbxUtils.STAGERS`` stages and
        finishes both around every bracketed write. Stale proxies from
        an interrupted export are pre-cleaned here.

        Returns:
            The created proxy objects (empty when nothing is keyed).
        """
        import bpy
        from blendertk.env_utils.fbx_utils import FbxUtils

        cls.remove_export_proxies()
        proxies = []
        transport = ptk.SceneRecords.TRANSPORT
        for obj in list(bpy.data.objects):
            for attr, fc, options in cls._staged_channels(obj):
                name = transport.proxy_name(obj.name, attr)
                proxy = FbxUtils.stage_curve_proxy(name, obj, fc, **options)
                if proxy is None:
                    cls.logger.warning(
                        "Curve-proxy name %r is taken by an existing object -- %s's %s "
                        "animation will not ship this export.",
                        name,
                        obj.name,
                        attr,
                    )
                    continue
                proxies.append(proxy)
        if proxies:
            cls.logger.info(
                "Staged %d render-effect curve prox%s: %s",
                len(proxies),
                "y" if len(proxies) == 1 else "ies",
                ", ".join(p.name for p in proxies),
            )
        # The emissive-group copies' weights ride the same transport (material
        # targets under the carrier): this record's stager stages all of it.
        from blendertk.mat_utils.emissive_groups import EmissiveGroups

        return proxies + EmissiveGroups.stage_export_proxies(FbxUtils.write_context())

    @classmethod
    def _staged_channels(cls, obj) -> list:
        """``(channel, fcurve, options)`` for every channel of *obj* a curve
        proxy carries (:meth:`stage_export_proxies`, :meth:`effect_curves`):
        each keyed render-effect property, and a keyed ``hide_render`` no
        ``opacity`` mirrors onto -- *options* map its values to the
        contract's (shown at 1) and step it (``FbxUtils.stage_curve_proxy``).
        Empty for an un-animated object or a proxy itself."""
        if not getattr(obj, "animation_data", None) or obj.get(cls.PROXY_MARKER):
            return []
        staged = []
        for attr in cls.CHANNELS:
            fc = cls._fcurve(obj, f'["{attr}"]')
            if fc is not None and len(fc.keyframe_points):
                staged.append((attr, fc, {}))
        vis = cls._fcurve(obj, cls.VIS_PATH)
        if (
            vis is not None
            and len(vis.keyframe_points)
            and cls.ATTR_NAME not in {attr for attr, _fc, _o in staged}
        ):
            # ``hide_render`` is hidden at 1: the contract's channel is
            # shown at 1, stepped.
            staged.append(
                (
                    "visibility",
                    vis,
                    {"value": lambda v: 0.0 if v >= 0.5 else 1.0, "interpolation": "CONSTANT"},
                )
            )
        return staged

    @classmethod
    def effect_curves(cls, ctx: Optional[ptk.ExportContext] = None) -> dict:
        """The scene's render-effect curves as a write's curve proxies carry
        them, in the scene's frames -- for a write that carries no take to
        hold them: the WebXR push with animation off states them for its build
        (``ptk.MeshConvert.effect_preview_curves``). Mirror of mayatk's.

        Each curve is one :meth:`stage_export_proxies` would stage, each key
        ``[frame, value, interpolation]`` -- its segment's: ``"step"``
        (``CONSTANT``) or ``"linear"``, and any other segment as the curve's
        own values at each frame inside it, linear between. ``visibility`` is
        ``hide_render`` inverted (the contract's 1 is shown), stepped. Each
        animated emissive-group copy's weight rides as its material's
        ``emission`` (``EmissiveGroups.weight_curves``), a keyed tint as its
        ``tint_r``, ``tint_g`` and ``tint_b`` (``EmissiveGroups.tint_curves``).

        ``start`` is the frame an animated write puts at its clip's t=0: the
        start of the range Blender's writer bakes (``FbxUtils.bake_range``:
        every frame of it, a key at each end), so a push places an effect
        where it would with animation on.

        Parameters:
            ctx: The write's decisions (``nodes``): only the curves of the
                objects it ships.

        Returns:
            ``{"curves": [{"target", "channel", "keys"}], "start": frame,
            "fps": rate}``, or ``{}`` when no effect is keyed.
        """
        import bpy
        from blendertk.env_utils.fbx_utils import FbxUtils

        curves = []
        for obj in bpy.data.objects:
            if ctx is not None and not ctx.ships(obj.name):
                continue
            for channel, fc, options in cls._staged_channels(obj):
                keys = cls._segment_keys(fc, **options)
                if keys:
                    curves.append({"target": obj.name, "channel": channel, "keys": keys})
        # Each animated emissive-group copy's weight, as its
        # ``<material>__emission`` proxy carries it (that tool's stager).
        from blendertk.mat_utils.emissive_groups import EmissiveGroups

        def copy_keys(copy):
            fc = EmissiveGroups.HOST.emission_channel(copy)
            return cls._segment_keys(fc) if fc is not None else []

        curves += EmissiveGroups.weight_curves(copy_keys, ctx)
        curves += EmissiveGroups.tint_curves(lambda fc: cls._segment_keys(fc) if fc is not None else [], ctx)
        if not curves:
            return {}
        span = FbxUtils.bake_range()
        start = span[0] if span else min(c["keys"][0][0] for c in curves)
        return {"curves": curves, "start": float(start), "fps": cls._scene_fps()}

    @staticmethod
    def _segment_keys(fc, value=None, interpolation=None) -> list:
        """*fc*'s keys as ``[frame, value, interpolation]``, each segment's
        interpolation stated (:meth:`effect_curves`); *value* and
        *interpolation* as :meth:`_staged_channels`' options give them."""
        import math

        points = sorted(fc.keyframe_points, key=lambda k: k.co[0])
        mapped = value or float
        out = []
        for index, point in enumerate(points):
            time, own = float(point.co[0]), float(mapped(point.co[1]))
            kind = interpolation or getattr(point, "interpolation", "BEZIER")
            if index + 1 >= len(points):
                out.append([time, own, "step" if kind == "CONSTANT" else "linear"])
                break
            if kind == "CONSTANT":
                out.append([time, own, "step"])
                continue
            out.append([time, own, "linear"])
            if kind == "LINEAR":
                continue
            following = float(points[index + 1].co[0])
            for frame in range(int(math.floor(time)) + 1, int(math.ceil(following))):
                if time < frame < following:
                    out.append([float(frame), float(mapped(fc.evaluate(frame))), "linear"])
        return out

    @classmethod
    def remove_export_proxies(cls):
        """Delete every staged render-effect curve proxy and its action. Idempotent."""
        import bpy

        removed = []
        for obj in [
            o
            for o in bpy.data.objects
            if o.get(cls.PROXY_MARKER) and cls.PROXY_SEPARATOR in o.name
        ]:
            ad = getattr(obj, "animation_data", None)
            action = ad.action if ad is not None else None
            removed.append(obj.name)
            bpy.data.objects.remove(obj, do_unlink=True)
            if action is not None and action.users == 0:
                bpy.data.actions.remove(action)
        return removed

    @classmethod
    def finish_export(cls):
        """Undo :meth:`prepare_for_export`'s staging (mirror of mayatk's)."""
        from blendertk.mat_utils.emissive_groups import EmissiveGroups

        EmissiveGroups.remove_export_proxies()
        cls.remove_export_proxies()

    @classmethod
    def scope_export(cls, ctx) -> list:
        """Narrow this record's staging to the write's scope once a publish
        knows it (``FbxUtils.HOOKS["staging_scope"]``): an emissive-group
        copy's proxy rides the carrier, which every write ships, so a writer
        that staged before its scoped publish drops the proxies of copies it
        does not ship. A node's proxy needs nothing: it rides its node.

        Returns:
            The proxies removed.
        """
        from blendertk.mat_utils.emissive_groups import EmissiveGroups

        return EmissiveGroups.scope_export_proxies(ctx)

    @classmethod
    def remove(cls, objects=None, mode=None, channel=None):
        """Remove a channel's prop and anim curves from *objects*, and heal the
        retired preview's material drivers.

        *channel* ``None`` removes every channel; ``mode`` is accepted for mayatk
        API parity.
        """
        channels = cls.CHANNELS if channel is None else (channel,)
        if cls.HIGHLIGHT_ATTR in channels:
            for obj in cls._resolve(objects):
                cls._remove_legacy_drivers(obj, cls.HIGHLIGHT_ATTR)
                cls._remove_fc(obj, cls._fcurve(obj, f'["{cls.HIGHLIGHT_ATTR}"]'))
                for attr in (cls.HIGHLIGHT_ATTR,) + cls.HIGHLIGHT_COLOR_STOPS.keys:
                    if attr in obj:
                        del obj[attr]
        if cls.ATTR_NAME not in channels:
            return
        for obj in cls._resolve(objects):
            cls._remove_legacy_drivers(obj, cls.ATTR_NAME)
            cls._remove_fc(obj, cls._fcurve(obj, f'["{cls.ATTR_NAME}"]'))
            if cls.ATTR_NAME not in obj:
                # Not this channel's object (mayatk's ``has_channel`` gate): its
                # visibility keys and its hidden-from-render flag are the user's.
                continue
            # The mirrored visibility curve, and the hidden state it may have left.
            cls._remove_fc(obj, cls._fcurve(obj, cls.VIS_PATH))
            obj.hide_render = False
            del obj[cls.ATTR_NAME]

    # ------------------------------------------------------------------ keying
    #: The pulse brackets' floors, owned by the planner (``ptk.RampKeys``).
    #: Mirror of mayatk's names for them.
    PULSE_GAP_MIN = ptk.RampKeys.PULSE_GAP_MIN
    WHOLE_FRAME_GAP_MIN = ptk.RampKeys.WHOLE_FRAME_GAP_MIN

    @staticmethod
    def set_key(obj, data_path, frame, value, interp, index=-1):
        """Set *value* then insert a keyframe at *frame* with the given interpolation."""
        if data_path.startswith("["):  # custom prop, or one component of a vector one
            RenderEffects._set_prop(obj, data_path[2:-2], index, value)
        else:
            setattr(
                obj, data_path, value if data_path != "hide_render" else bool(value)
            )
        obj.keyframe_insert(data_path=data_path, frame=frame, index=index)
        fc = RenderEffects._fcurve(obj, data_path, index)
        if fc is not None:
            for kp in fc.keyframe_points:
                if round(kp.co[0]) == round(frame):
                    kp.interpolation = interp

    @classmethod
    def _resolve_auto_fade(cls, obj, reference_frame, channel=None):
        """True → fade-in, False → fade-out, from the most recent key of *channel* ≤ *reference_frame*."""
        fc = cls._fcurve(obj, f'["{channel or cls.ATTR_NAME}"]')
        prev = None
        for kp in sorted(getattr(fc, "keyframe_points", []), key=lambda k: k.co[0]):
            if kp.co[0] <= reference_frame:
                prev = kp.co[1]
            else:
                break
        return True if prev is None else prev < 0.5

    @classmethod
    def _ensure_channel(
        cls, objects, channel, auto_create, delete_visibility_keys, colors=None
    ):
        """Give *objects* the channel's prop before keying.

        Mirror of mayatk's ``RenderEffects._ensure_channel``. Objects lacking the
        prop get it -- a highlight with *colors* (``(bright, dim)``, the
        recipe's) on the ends it does not carry yet; with
        *delete_visibility_keys* the opacity channel's create path clears their
        render-visibility keys first, otherwise the keying mirror writes over
        whatever is there -- NOT via :meth:`create`, whose guard would raise.
        """
        if auto_create:
            for o in objects:
                if channel in o:
                    continue
                if delete_visibility_keys and channel == cls.ATTR_NAME:
                    cls._remove_fc(o, cls._fcurve(o, cls.VIS_PATH))
                    o.hide_render = False
                if channel == cls.HIGHLIGHT_ATTR:
                    cls.ensure_highlight_props(o, *(colors or (None, None)))
                else:
                    cls.ensure_opacity_prop(o)

    @classmethod
    def key_fade(
        cls,
        objects=None,
        start=0,
        end=None,
        direction="in",
        auto_create=True,
        tangent="LINEAR",
        delete_visibility_keys=False,
        channel="opacity",
        whole_frames=True,
        recipe=None,
    ):
        """Key an opacity fade (linear) and mirror it to render visibility (stepped).

        ``direction``: ``"in"`` (0→1), ``"out"`` (1→0), or ``"auto"`` (from the last key).
        *end* defaults to *start* plus the effect recipe's ``fade_frames`` (*recipe*, the
        scene's when omitted). Channel creation is owned here (see :meth:`_ensure_channel`).
        ``channel`` picks the prop (mirror of mayatk's); only the opacity channel mirrors to
        render visibility. *whole_frames* (the default) snaps the window to whole frames.
        Returns ``[(object_name, "in"|"out")]``.
        """
        objects = cls._resolve(objects)
        if not objects:
            cls.logger.warning("No objects selected.")
            return []
        if end is None:
            end = float(start) + (recipe or cls.scene_recipe()).fade_frames
        start, end = ptk.RampKeys.frames(whole_frames, start, end)
        cls._ensure_channel(objects, channel, auto_create, delete_visibility_keys)

        keyed = []
        for obj in objects:
            if channel not in obj:
                continue
            fade_in = (
                cls._resolve_auto_fade(obj, start, channel)
                if direction == "auto"
                else direction == "in"
            )
            # Already snapped above, where ``auto`` read its reference frame.
            plan = ptk.RampKeys.fade(
                start, end, "in" if fade_in else "out", whole_frames=False
            )
            cls.write_keys(obj, plan, channel, tangent)
            keyed.append((obj.name, "in" if fade_in else "out"))
        return keyed

    @classmethod
    def write_keys(
        cls, obj, keys, channel="opacity", interp="LINEAR", mirror=None, curve_key=None
    ):
        """Key a planned ``[(frame, value), ...]`` on *obj*'s channel prop -- the
        one writer every render effect keys through (mirror of mayatk's
        ``OpacityAttributeMode.write_keys``).

        It deletes nothing: a caller replacing keys takes out its own first.
        *mirror* keys the stepped ``hide_render`` mirror too (hidden when the
        value is ``<= 0``); by default when *channel* is the presence channel.

        Parameters:
            curve_key: ``curve_key(object name, data path) -> ledger key``:
                the shot ledger's curve spelling (``BlenderShotsHost.curve_key``),
                which sits above this layer, so the caller that records the
                keys passes it.  ``None``: nothing is recorded.

        Returns:
            ``(ledger curve key, frame)`` for every key set, the mirror's
            included -- what the manifest records as its own; ``[]`` without
            *curve_key*.
        """
        if mirror is None:
            mirror = channel == cls.ATTR_NAME
        path = f'["{channel}"]'
        written = []
        for frame, value in keys:
            cls.set_key(obj, path, frame, value, interp)
            if curve_key is not None:
                written.append((curve_key(obj.name, path), float(frame)))
            if mirror:
                cls.set_key(
                    obj, cls.VIS_PATH, frame, 0.0 if value > 0 else 1.0, "CONSTANT"
                )
                if curve_key is not None:
                    written.append((curve_key(obj.name, cls.VIS_PATH), float(frame)))
        return written

    @staticmethod
    def scene_store():
        """The class holding the scene's effect recipe -- the shot store. It
        sits above this layer, so it is reached through the record owners
        (``DataNodes.owner``), never imported; ``None`` when unavailable."""
        from blendertk.node_utils.data_nodes import DataNodes

        return DataNodes.owner(ptk.SceneRecords.SHOT_STORE.key)

    @classmethod
    def scene_recipe(cls):
        """The scene's effect recipe -- the shot store's, which the Render
        Effects panel edits and the Shot Manifest's build keys with; the
        defaults when no store can be had (mirror of mayatk's)."""
        try:
            return cls.scene_store().active().effect_recipe
        except Exception:
            return ptk.EffectRecipe()

    @classmethod
    def apply_effect(
        cls,
        obj,
        effect,
        start,
        end,
        recipe=None,
        fps=None,
        place=None,
        anchor=None,
        curve_key=None,
        settings=None,
    ):
        """Key one recipe effect on *obj*, placed in the range ``start..end``.

        The Shot Manifest's writer -- mirror of mayatk's ``apply_effect``: the
        plan :meth:`key_fade` / :meth:`key_pulse` key by hand
        (``ptk.EffectRecipe.plan``), placed where a behavior template puts it
        (``EffectRecipe.window``), written by :meth:`write_keys`. It deletes
        nothing, and writes the recipe's colors only on a channel it creates.
        *curve_key* spells the returned keys' curves (:meth:`write_keys`; the
        manifest passes ``BlenderShotsHost.curve_key``). The effect is declared
        once, in ``ptk.EffectRecipe.EFFECTS``: the channel it keys
        (``EffectRecipe.channel_of``, one of :attr:`CHANNELS`) and where it goes
        in the range when *place* is omitted (``EffectRecipe.place_of``).
        *settings* are the sheet row's own (``fade``, ``opacity``) over *recipe*
        (``ptk.EffectRecipe.for_row``).

        Returns:
            ``(ledger curve key, frame)`` for every key written; ``[]`` without
            *curve_key*.

        Raises:
            ValueError: An effect the recipe does not know, or one with no
                render channel (``"clip"`` places audio).
            RuntimeError: *obj* not in the scene.
        """
        import bpy

        channel = ptk.EffectRecipe.channel_of(effect)
        if channel not in cls.CHANNELS:
            raise ValueError(f"The {effect!r} effect keys no render channel.")
        node = bpy.data.objects.get(obj) if isinstance(obj, str) else obj
        if node is None:
            raise RuntimeError(f"Object '{obj}' not found in the scene")
        recipe = recipe or cls.scene_recipe()
        fps = float(fps or cls._scene_fps() or recipe.REFERENCE_FPS)
        recipe = recipe.for_row(settings, fps)  # the row's own fade and opacity over the scene's
        if place is None:
            place = ptk.EffectRecipe.place_of(effect)
        plan = recipe.plan(
            effect, *recipe.window(effect, start, end, place, anchor), fps
        )
        if channel == cls.HIGHLIGHT_ATTR:
            cls.ensure_highlight_props(node, *recipe.colors)
        else:
            cls.ensure_opacity_prop(node)
        return cls.write_keys(node, plan, channel, curve_key=curve_key)

    @classmethod
    def sync_visibility_from_opacity(cls, objects=None) -> None:
        """Rebuild the ``hide_render`` curve from the ``opacity`` curve (stepped, hidden when ≤ 0).

        Clears existing visibility keys first so repeated calls don't accumulate.
        """
        for obj in cls._resolve(objects):
            fc = cls._fcurve(obj, f'["{cls.ATTR_NAME}"]')
            if fc is None or not fc.keyframe_points:
                continue
            cls._remove_fc(obj, cls._fcurve(obj, cls.VIS_PATH))
            for kp in fc.keyframe_points:
                cls.set_key(
                    obj,
                    cls.VIS_PATH,
                    kp.co[0],
                    0.0 if kp.co[1] > 0 else 1.0,
                    "CONSTANT",
                )

    @classmethod
    def ensure_connections(cls, objects=None) -> None:
        """Kept for mayatk API parity; there is no wiring to re-establish.

        The prop IS the channel in Blender, and the material drivers that used
        to shadow it were the retired preview. A no-op.
        """
        return None

    @classmethod
    def prepare_for_export(cls) -> list:
        """Stage the curve-proxy transport for an FBX write; write nothing else.

        Mirror of mayatk's: one transient child per keyed channel carries the
        per-object curve (:meth:`stage_export_proxies`), and :meth:`finish_export`
        removes them after the write. No ``hide_render`` mirror is written for an
        opacity keyed by hand -- an opacity at 0 is presence by the
        ``render_effects`` contract. The staging covers every keyed channel in
        the file.

        The return is always empty (it named the objects whose visibility was
        re-synced).
        """
        cls.stage_export_proxies()
        return []

    # ------------------------------------------------------------------ in-band export metadata
    #: ``data_export`` channel of the ``ptk.SceneRecords.VISIBILITY`` record
    #: (``render_effects``; mirror of mayatk's ``RenderEffects.DATA_CHANNEL``).
    DATA_CHANNEL = ptk.SceneRecords.VISIBILITY.key
    #: Schema this producer writes (stamped by the declaration).
    SCHEMA_VERSION = ptk.SceneRecords.VISIBILITY.version

    @classmethod
    def visibility_tracks(cls) -> list:
        """Every object carrying a keyed render effect, as ``render_effects`` v2
        tracks: ``{"node", "channels", "highlight_color"?, "highlight_color_dim"?}``.

        Mirror of mayatk's ``RenderEffects.visibility_tracks``: a track names
        the channels its object carries -- ``visibility`` (``hide_render``,
        published inverted by its proxy: the contract's 1 is visible),
        ``opacity``, ``highlight`` -- and the curves ride the transport
        (:meth:`stage_export_proxies`), never the record. An object with a
        keyed ``opacity`` publishes no ``visibility``: its ``hide_render`` keys
        are that channel's mirror (``key_fade`` writes it), and opacity at 0 is
        presence by the record's contract.
        """
        import bpy

        tracks = []
        for obj in bpy.data.objects:
            # ``_fcurve`` resolves an action slot per call, so it is not free;
            # an un-animated object cannot carry a curve and most of a scene's
            # objects are un-animated.
            if not getattr(obj, "animation_data", None):
                continue
            if obj.get(cls.PROXY_MARKER):
                continue  # a transport node, never a track of its own
            keyed = [
                attr
                for attr in cls.CHANNELS
                if (fc := cls._fcurve(obj, f'["{attr}"]')) is not None
                and len(fc.keyframe_points)
            ]
            vis = cls._fcurve(obj, cls.VIS_PATH)
            track = {"node": obj.name, "channels": []}
            if vis is not None and len(vis.keyframe_points) and cls.ATTR_NAME not in keyed:
                track["channels"].append("visibility")
            track["channels"].extend(keyed)
            if cls.HIGHLIGHT_ATTR in keyed:
                # One published key per end the object actually carries. An
                # object stating no dim end states nothing for it, so the
                # reader falls back to THAT end's default (black) rather than
                # to the bright color.
                for prop, key in zip(
                    cls.HIGHLIGHT_COLOR_STOPS.keys, cls.HIGHLIGHT_TRACK_STOPS.keys
                ):
                    if prop not in obj:
                        continue
                    try:
                        track[key] = [float(c) for c in list(obj[prop])[:3]]
                    except (TypeError, ValueError):
                        pass
            if track["channels"]:
                tracks.append(track)
        return tracks

    @classmethod
    def export_record(cls, ctx: ptk.ExportContext) -> Optional[ptk.Record]:
        """The ``render_effects`` record for this file, or ``None`` when it
        keys no effect -- the ``ptk.SceneRecords.VISIBILITY`` producer
        (``FbxUtils.PRODUCERS``, mirror of mayatk's).  Pure: it reads the
        curves and never writes.

        Version 2: which objects carry which channels (:meth:`visibility_tracks`)
        and their colors. The curves are the file's own, each on its proxy in
        each take the write bakes (:meth:`stage_export_proxies`), so no frame
        and no rate is published: a curve scopes to its clip by construction.

        Parameters:
            ctx: The export's decisions (``nodes``). A scoped write keeps the
                tracks of the objects it ships (mirror of mayatk's; the record
                is ``export_scoped``).

        Returns:
            The record, or ``None`` when no effect is keyed (the publisher then
            clears the channel).
        """
        tracks = [track for track in cls.visibility_tracks() if ctx.ships(track["node"])]
        # Each animated emissive-group copy is a material entry: its weight
        # rides its ``<material>__emission`` proxy (staged with this record's).
        from blendertk.mat_utils.emissive_groups import EmissiveGroups

        materials = EmissiveGroups.render_effect_materials(ctx)
        payload = ptk.MeshConvert.build_visibility_tracks(tracks, materials)
        return ptk.SceneRecords.VISIBILITY.make(payload) if payload is not None else None

    @classmethod
    def refresh_export_metadata(cls) -> Optional[str]:
        """Republish the ``render_effects`` channel on the ``data_export`` carrier.

        The authoring-time publish of :meth:`export_record`, committed through
        ``FbxUtils.publish_authored`` (an export pipeline runs the producer
        itself: ``FbxUtils.PRODUCERS``).  Clears the channel when the file
        keys no effect, leaving no empty carrier behind.

        Returns:
            The published JSON string, or ``None`` when cleared.
        """
        from blendertk.env_utils.fbx_utils import FbxUtils

        record = cls.export_record(ptk.ExportContext(mode=ptk.ExportContext.AUTHORING))
        FbxUtils.publish_authored({ptk.SceneRecords.VISIBILITY: record})
        if record is None:
            return None
        cls.logger.info(
            "Render effects: published %d track(s); their curves ride each "
            "export's curve proxies.",
            len(record.payload.get("tracks") or []),
        )
        return record.text

    @staticmethod
    def _scene_fps() -> float:
        """The scene's playback rate (``fps / fps_base``)."""
        import bpy

        render = bpy.context.scene.render
        return float(render.fps) / float(render.fps_base or 1.0)
