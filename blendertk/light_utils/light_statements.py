# !/usr/bin/python
# coding=utf-8
"""Blender's lights as UsdLux statements, and back: Blender's read and build adapters.

Mirror of mayatk's ``light_utils.light_statements`` (name + behavior). A light
is stated once, in UsdLux's terms and meters (``ptk.LightStatement``); the
factor from a Blender light's value to the statement's, per light type and per
``normalize``, is pythontk's table (``ptk.LightFactors``, host ``"blender"``),
never a number here. The bridge's ``lights`` section (``ptk.LightTransfer``) and
the light rig both go through this pair.

**Read** (:meth:`LightStatements.read`) states each light unfolded: the
artist's controls (energy through the table, exposure, color, color
temperature, ``normalize``) each as its own key, never one folded from them.

- A point is a SphereLight; a spot a SphereLight shaped by its cone
  (``shaping:cone:angle``, half Blender's ``spot_size``), so it keeps its radius;
  an area light a RectLight (square, rectangle) or a DiskLight; a sun a
  DistantLight with its angular diameter.
- Sizes are world sizes in meters, the size Cycles draws: a point's or a
  spot's radius (``shadow_soft_size``) whatever the object's scale or its
  parents', and an area light's plate under its world scale, a constraint's
  included (both measured, Blender 5.1), each through the scene's
  ``scale_length`` (``Units``).
- The color goes from the scene's working space to linear Rec.709, unclamped:
  one outside Rec.709 keeps its negative component and is reported.
- What only Blender states rides ``attrs["blender"]``: a spot's blend (a soft
  cone edge is pending the proof, and said), a square spot, an area light's
  spread, a light without soft falloff.
- What UsdLux has no term for is reported by name and not stated: an ellipse
  area light, and a light whose factor the table refuses or has pending with
  none yet (a point or spot with ``normalize`` off at radius 0, which Cycles
  draws and UsdLux does not).

**Build** (:meth:`LightStatements.build`) makes the node the statement's light,
whatever the importer made of it: an importer's light of another type or value
is set, and an empty becomes a light object in its place, keeping its name,
transform, parent, children, collections, custom properties and animation. A
size is set so the world size holds under the node's scale and the scene's
unit scale; the color goes into the scene's working space, a component below 0
there reported with the cure. A statement type Blender has no light for (a
CylinderLight), another host's ``attrs`` and a node that is neither an empty
nor a light are reported by name; nothing is built on them.
"""

import logging
import math
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

import pythontk as ptk

from blendertk.core_utils.units import Units


class _LightStatementsInternal(object):
    """The conversions and the empty's replacement behind :class:`LightStatements`."""

    #: The factor table's name for Blender.
    HOST = "blender"
    #: An area light's shape -> the statement type it states.
    _AREA_TYPES = {"SQUARE": "RectLight", "RECTANGLE": "RectLight", "DISK": "DiskLight"}
    #: What only Blender states, per light type, and what a statement that does
    #: not say it means: read into ``attrs["blender"]`` where it differs, set
    #: back to it on a build whose statement does not say it. A spot's blend
    #: unsaid is a hard edge (the statement's softness fallback), not a fresh
    #: Blender spot's 0.15.
    _OWN: Dict[str, Dict[str, Any]] = {
        "POINT": {"use_soft_falloff": True},
        "SPOT": {"spot_blend": 0.0, "use_square": False, "use_soft_falloff": True},
        "AREA": {"spread": math.pi},
        "SUN": {},
    }
    #: Linear Rec.709 by the name pythontk's color matrices know it.
    _REC709 = "scene-linear Rec.709-sRGB"
    #: The transform channels an empty hands its light, the mode first.
    _TRANSFORM = (
        "rotation_mode",
        "location",
        "rotation_euler",
        "rotation_quaternion",
        "rotation_axis_angle",
        "scale",
        "delta_location",
        "delta_rotation_euler",
        "delta_rotation_quaternion",
        "delta_scale",
    )
    _VISIBILITY = ("hide_viewport", "hide_render", "hide_select")

    # ------------------------------------------------------------- the scene
    @staticmethod
    def _plate_scale(obj) -> Tuple[float, float]:
        """The world scale an area light's plate is drawn under: its X and Y,
        from the authored matrices (a node just set or hidden reads a stale
        ``matrix_world``), or from the evaluated ``matrix_world`` where a
        constraint stands on it or on what it hangs under, which no authored
        matrix holds."""
        from blendertk.xform_utils.matrices import Matrices

        node, constrained = obj, False
        while node is not None and not constrained:
            constrained = any(c.enabled for c in node.constraints)
            node = node.parent
        world = obj.matrix_world if constrained else Matrices.authored_world(obj)
        scale = world.to_scale()
        return abs(scale.x), abs(scale.y)

    @staticmethod
    def _working_space() -> str:
        import bpy

        return str(bpy.data.colorspace.working_space)

    @classmethod
    def _convert(cls, color, src: str, dst: str) -> Optional[List[float]]:
        """*color* from *src* to *dst*, unclamped; ``None`` for a space pythontk
        does not know (a custom OCIO config)."""
        import numpy as np

        try:
            out = ptk.ImgUtils.convert_scene_linear(np.asarray(color, dtype=float), src, dst)
        except KeyError:
            return None
        return [float(c) for c in out]

    @staticmethod
    def _spelled(color) -> str:
        return "(" + ", ".join(f"{c:.4g}" for c in color) + ")"

    @staticmethod
    def _names(obj) -> List[str]:
        """*obj*'s object names, root to node."""
        names = []
        while obj is not None:
            names.append(obj.name)
            obj = obj.parent
        return names[::-1]

    @staticmethod
    def _animated(obj) -> bool:
        """Whether *obj*'s light data is animated: an action or a driver."""
        data = getattr(obj.data, "animation_data", None)
        return bool(data and (data.action or data.drivers))

    @classmethod
    def _file_entries(
        cls, objects=None
    ) -> Tuple[List[Dict[str, Any]], Dict[str, List[str]]]:
        """The entries a pass over a file Blender's FBX or glTF writer wrote
        joins its lights by (``ptk.MeshConvert.state_fbx_lights``,
        ``state_written_glb_lights``): each light of *objects* (default: the
        scene's) :meth:`read` states, keyed by its object names root to node
        (the names both writers give its node), none hidden (a file states
        every light it holds).

        Returns:
            tuple: ``(entries, refused)``: the entries, and ``{name: the
            read's notices}`` for each light the read states nothing of.
        """
        import bpy

        entries: List[Dict[str, Any]] = []
        refused: Dict[str, List[str]] = {}
        for obj in bpy.context.scene.objects if objects is None else objects:
            if getattr(obj, "type", None) != "LIGHT":
                continue
            pairs, notices = cls.read([obj])
            if pairs:
                entries.append(ptk.LightTransfer.entry(cls._names(obj), pairs[0][1]))
            else:
                refused[obj.name] = notices
        return entries, refused

    @classmethod
    def _name_animated(cls, form: str, stated: Iterable[str], logger=None) -> List[str]:
        """Name, once on *logger* under the file's *form* (``"FBX"``,
        ``"GLB"``), each light of *stated* (the node paths or names a pass
        over a written file reports stated) whose data the scene animates:
        neither Blender's FBX nor its glTF writer keys a light's values
        (measured 2026-12-08), so the file states it at the scene's frame.
        Returns the names."""
        import bpy

        names = []
        for path in stated:
            obj = bpy.data.objects.get(str(path).rsplit("|", 1)[-1])
            if obj is not None and obj.type == "LIGHT" and cls._animated(obj):
                names.append(obj.name)
        if names:
            (logger or logging.getLogger(__name__)).info(
                "%s: %s animated, stated at frame %s (the writer keys none of a light's values).",
                form,
                ", ".join(names),
                bpy.context.scene.frame_current,
            )
        return names

    # ------------------------------------------------------------- read
    @classmethod
    def _state(cls, obj) -> Tuple[Optional[Dict[str, Any]], List[str]]:
        """One light object's statement and its notices."""
        data, name = obj.data, obj.name
        kind = data.type
        s = Units.metres_per("internal")
        statement_type = None
        if kind == "AREA":
            statement_type = cls._AREA_TYPES.get(data.shape)
            if statement_type is None:
                return None, [
                    f"The light {name} is an {data.shape.lower()} area light, which "
                    "UsdLux has no shape for; it was not stated."
                ]
        kelvin = float(data.temperature) if data.use_temperature else None
        radius = float(data.shadow_soft_size) * s if kind in ("POINT", "SPOT") else None
        try:
            conversion = ptk.LightFactors.to_statement(
                cls.HOST,
                kind,
                float(data.energy),
                normalize=bool(data.normalize),
                kelvin=kelvin,
                meters_per_unit=s,
                statement_type=statement_type,
                radius=radius,
            )
        except ValueError as error:
            return None, [f"The light {name} was not stated: {error}"]
        notices = []
        if conversion.pending:
            notices.append(
                f"The light {name} is stated through factors pending the proof "
                f"({', '.join(conversion.pending)})."
            )
        space = cls._working_space()
        color = cls._convert(tuple(data.color), space, cls._REC709)
        if color is None:
            color = [float(c) for c in data.color]
            notices.append(
                f"The light {name}'s color is in {space}, a working space with no "
                "known matrix to Rec.709; it was stated as it is."
            )
        elif min(color) < -1e-6:
            notices.append(
                f"The light {name}'s color is outside Rec.709 {cls._spelled(color)}; "
                "it was stated unclamped."
            )
        out: Dict[str, Any] = {
            "type": conversion.type,
            "intensity": conversion.intensity,
            "exposure": float(data.exposure),
            "color": color,
            "normalize": conversion.normalize,
            "enableColorTemperature": bool(data.use_temperature),
            "colorTemperature": float(data.temperature),
            "diffuse": float(data.diffuse_factor),
            "specular": float(data.specular_factor),
            "shadow:enable": bool(data.use_shadow),
        }
        if kind in ("POINT", "SPOT"):
            out["radius"] = radius
            out["treatAsPoint"] = radius == 0.0
            if kind == "SPOT":
                out["shaping:cone:angle"] = math.degrees(float(data.spot_size)) / 2.0
                if data.spot_blend:
                    notices.append(
                        f"The spot {name}'s blend ({data.spot_blend:.3g}) rides "
                        "attrs['blender']: a soft cone edge is pending the proof (cone edge)."
                    )
        elif kind == "AREA":
            sx, sy = cls._plate_scale(obj)
            size_y = data.size_y if data.shape == "RECTANGLE" else data.size
            if statement_type == "RectLight":
                out["width"] = float(data.size) * sx * s
                out["height"] = float(size_y) * sy * s
            else:
                out["radius"] = float(data.size) / 2.0 * sx * s
                if abs(sx - sy) > 1e-6 * max(sx, sy, 1e-12):
                    notices.append(
                        f"The disk light {name} is scaled unevenly ({sx:.4g} x {sy:.4g}); "
                        "it was stated as a disk of its X radius."
                    )
        elif kind == "SUN":
            out["angle"] = math.degrees(float(data.angle))
        own = {}
        for attr, unsaid in cls._OWN.get(kind, {}).items():
            value = getattr(data, attr)
            if isinstance(unsaid, float):
                if abs(float(value) - unsaid) > 1e-6:
                    own[attr] = float(value)
            elif value != unsaid:
                own[attr] = value
        if own:
            out["attrs"] = {cls.HOST: own}
        return out, notices

    # ------------------------------------------------------------- build
    @staticmethod
    def _blender_type(statement: Dict[str, Any]) -> Tuple[Optional[str], Optional[str]]:
        """``(Blender light type, area shape)`` the statement builds; ``(None, None)``
        for a type Blender has no light for."""
        light_type = statement["type"]
        if light_type == "SphereLight":
            return ("SPOT" if "shaping:cone:angle" in statement else "POINT"), None
        if light_type == "RectLight":
            return "AREA", "RECTANGLE"
        if light_type == "DiskLight":
            return "AREA", "DISK"
        if light_type == "DistantLight":
            return "SUN", None
        return None, None

    @classmethod
    def _replace(cls, old, kind: str):
        """A light object of *kind* in the empty *old*'s place: its name,
        transform, parent, children, collections, visibility, custom
        properties and animation. Every other reference to *old* (a
        constraint's target, a driver) is remapped to it; *old* is removed."""
        import bpy

        name = old.name
        old.name = name + ".replaced"  # frees the name: a clash would suffix the light
        new = bpy.data.objects.new(name, bpy.data.lights.new(name, kind))
        new.parent = old.parent
        new.parent_type = old.parent_type
        new.parent_bone = old.parent_bone
        new.matrix_parent_inverse = old.matrix_parent_inverse.copy()
        for attr in cls._TRANSFORM + cls._VISIBILITY:
            setattr(new, attr, getattr(old, attr))
        for key in list(old.keys()):
            value = old[key]
            new[key] = value.to_dict() if hasattr(value, "to_dict") else value
        anim = old.animation_data
        if anim is not None and anim.action is not None:
            new.animation_data_create()
            new.animation_data.action = anim.action
            slot = getattr(anim, "action_slot", None)
            if slot is not None:
                new.animation_data.action_slot = slot
        # Collections, the children's parent, constraint targets, drivers: each
        # usage of the empty becomes the light's. A child keeps its parent
        # inverse, so it stays where it was under a light where the empty stood.
        old.user_remap(new)
        bpy.data.objects.remove(old)
        return new

    @classmethod
    def _working_color(cls, color, name: str, notices: List[str]) -> List[float]:
        """The statement's Rec.709 *color* in the scene's working space, clamped
        at 0 with a notice naming the cure."""
        space = cls._working_space()
        out = cls._convert(color, cls._REC709, space)
        if out is None:
            notices.append(
                f"The light {name} was built in {space}, a working space with no "
                "known matrix from Rec.709; its color was set as stated."
            )
            out = [float(c) for c in color]
        if min(out) < 0.0:
            notices.append(
                f"The light {name}'s color falls below 0 in {space} {cls._spelled(out)}; "
                "it was clamped. Set the scene's working space to ACEScg or Rec.2020 "
                "to build it whole."
            )
            out = [max(0.0, c) for c in out]
        return out

    @classmethod
    def _size(cls, obj, statement: Dict[str, Any], shape: Optional[str], s: float, notices) -> None:
        """Set the plate or radius so the statement's world size holds."""
        data, name = obj.data, obj.name
        if data.type in ("POINT", "SPOT"):
            data.shadow_soft_size = 0.0 if statement["treatAsPoint"] else statement["radius"] / s
            return
        if data.type != "AREA":
            return
        sx, sy = cls._plate_scale(obj)
        if sx < 1e-12 or sy < 1e-12:
            notices.append(
                f"The light {name} is scaled to nothing; its plate size was not set."
            )
            return
        if shape == "DISK":
            data.shape = "DISK"
            data.size = 2.0 * statement["radius"] / (s * sx)
            return
        size, size_y = statement["width"] / (s * sx), statement["height"] / (s * sy)
        square = abs(size - size_y) <= 1e-9 * max(size, size_y, 1e-12)
        data.shape = "SQUARE" if square else "RECTANGLE"
        data.size = size
        if not square:
            data.size_y = size_y

    @classmethod
    def _attrs(cls, data, statement: Dict[str, Any], name: str, notices: List[str]) -> None:
        """Blender's own settings from ``attrs["blender"]``, else Blender's
        default; another host's reported by name."""
        attrs = statement.get("attrs") or {}
        own = dict(attrs.get(cls.HOST) or {})
        for attr, unsaid in cls._OWN.get(data.type, {}).items():
            setattr(data, attr, own.pop(attr, unsaid))
        for attr, value in own.items():
            prop = data.bl_rna.properties.get(attr)
            if prop is None or prop.is_readonly:
                notices.append(
                    f"The light {name}'s Blender setting {attr} is not one a "
                    f"{data.type.lower()} light has; it was left out."
                )
                continue
            try:
                setattr(data, attr, value)
            except (TypeError, ValueError) as error:
                notices.append(f"The light {name}'s Blender setting {attr}: {error}")
        for host, values in attrs.items():
            if host == cls.HOST:
                continue
            try:
                label = ptk.LightFactors.label(host)
            except ValueError:
                label = str(host)
            names = ", ".join(sorted(values or {}))
            notices.append(
                f"The light {name}'s {label} settings ({names}) have no Blender "
                "twin; they were left out."
            )


class LightStatements(_LightStatementsInternal, ptk.HelpMixin):
    """Blender's read and build adapters for a light stated in UsdLux's terms
    (mirror of ``mtk.LightStatements``). See the module docstring.

    Example:
        >>> pairs, notices = LightStatements.read()          # every light of the scene
        >>> light, notices = LightStatements.build(empty, pairs[0][1])
    """

    @classmethod
    def read(cls, objects: Optional[Iterable[Any]] = None) -> Tuple[List[Tuple[Any, Dict[str, Any]]], List[str]]:
        """State each light object of *objects* (default: every light of the scene).

        Parameters:
            objects: Objects to read; any that is not a light object is passed over.

        Returns:
            tuple: ``(pairs, notices)``: ``[(object, statement)]`` for each light
            stated, and a notice naming each light not stated or stated with
            something to say (a pending factor, a color outside Rec.709, a soft
            cone edge).
        """
        import bpy

        if objects is None:
            objects = bpy.context.scene.objects
        pairs: List[Tuple[Any, Dict[str, Any]]] = []
        notices: List[str] = []
        for obj in objects:
            if getattr(obj, "type", None) != "LIGHT":
                continue
            statement, said = cls._state(obj)
            notices += said
            if statement is None:
                continue
            checked = ptk.LightStatement.validate(statement)
            if not checked.ok:  # a plate scaled to no area, say
                notices.append(
                    f"The light {obj.name} was not stated: {'; '.join(checked.errors)}."
                )
                continue
            pairs.append((obj, statement))
        return pairs, notices

    @classmethod
    def entries(
        cls,
        objects: Optional[Iterable[Any]] = None,
        path: Optional[Callable[[Any], Sequence[str]]] = None,
        *,
        aim: bool = False,
    ) -> Tuple[List[Dict[str, Any]], List[str]]:
        """The bridge sidecar's ``lights`` entries for *objects*' lights
        (``ptk.LightTransfer``): what a Blender sender writes.

        Each light stated (:meth:`read`) is keyed to its node's path in the
        carrier, and marked ``hidden`` when it contributes nothing (off in
        renders, or at energy 0).

        Parameters:
            objects: As :meth:`read` (default: every light of the scene).
            path: ``path(obj)`` -> the node's path in the carrier, root to node,
                each name spelled as the route's exporter writes it. Default: the
                object names (the FBX exporter writes an object's name as it is);
                the USD route passes the prim names Blender's exporter writes.
            aim: The carrier loses the node's rotation (the FBX route): each entry
                carries the light's -Z and local X in Blender's world axes,
                ``axis_up`` ``"Z"``.

        Returns:
            tuple: ``(entries, notices)``: the section's entries, and :meth:`read`'s notices.
        """
        from mathutils import Vector

        from blendertk.xform_utils.matrices import Matrices

        if path is None:
            path = cls._names
        pairs, notices = cls.read(objects)
        out: List[Dict[str, Any]] = []
        for obj, statement in pairs:
            turn = {}
            if aim:
                axes = Matrices.authored_world(obj).to_3x3()
                turn = {
                    "aim": list((axes @ Vector((0.0, 0.0, -1.0))).normalized()),
                    "right": list((axes @ Vector((1.0, 0.0, 0.0))).normalized()),
                    "axis_up": "Z",
                }
            out.append(
                ptk.LightTransfer.entry(
                    list(path(obj)),
                    statement,
                    hidden=bool(obj.hide_render or not obj.data.energy),
                    **turn,
                )
            )
        return out, notices

    @classmethod
    def build(cls, obj: Any, statement: Dict[str, Any]) -> Tuple[Any, List[str]]:
        """Make *obj* the light *statement* states, whatever the importer made of it.

        A light object is set (its light data copied first when another object
        shares it); an empty is replaced by a light object that keeps its name,
        transform, parent, children, collections, visibility, custom properties
        and animation.

        Parameters:
            obj: The node: a light object or an empty.
            statement: A ``ptk.LightStatement``.

        Returns:
            tuple: ``(object, notices)``: the light object built (*obj* itself
            when it was a light, or when nothing was built), and a notice naming
            what was not built or not built whole.
        """
        name = obj.name
        checked = ptk.LightStatement.validate(dict(statement))
        if not checked.ok:
            return obj, [
                f"The light {name} is no light statement ({'; '.join(checked.errors)}); "
                "it was not built."
            ]
        kind, shape = cls._blender_type(statement)
        if kind is None:
            return obj, [
                f"The light {name} is a {statement['type']}, which Blender has no light "
                "for; it was not built."
            ]
        if obj.type not in ("LIGHT", "EMPTY"):
            return obj, [
                f"The light {name} arrived as a {obj.type.lower()}, neither an empty nor "
                "a light; it was not built."
            ]
        st = ptk.LightStatement.resolved(statement)
        s = Units.metres_per("internal")
        kelvin = st["colorTemperature"] if st["enableColorTemperature"] else None
        radius = None  # the radius Cycles draws (_size): a point's is 0
        if kind in ("POINT", "SPOT"):
            radius = 0.0 if st["treatAsPoint"] else float(st["radius"])
        try:
            conversion = ptk.LightFactors.from_statement(
                cls.HOST, kind, float(st["intensity"]), bool(st["normalize"]),
                kelvin=kelvin, meters_per_unit=s, radius=radius,
            )
        except ValueError as error:
            return obj, [f"The light {name} was not built: {error}"]
        notices: List[str] = []
        if conversion.pending:
            notices.append(
                f"The light {name} is built through factors pending the proof "
                f"({', '.join(conversion.pending)})."
            )
        if obj.type == "EMPTY":
            obj = cls._replace(obj, kind)
        else:
            if obj.data.users > 1:
                obj.data = obj.data.copy()
            obj.data.type = kind
        data = obj.data  # re-read: a type change refines the datablock's class
        data.energy = conversion.intensity
        data.normalize = conversion.normalize
        data.exposure = float(st["exposure"])
        data.color = cls._working_color(st["color"], name, notices)
        data.use_temperature = bool(st["enableColorTemperature"])
        data.temperature = float(st["colorTemperature"])
        data.diffuse_factor = float(st["diffuse"])
        data.specular_factor = float(st["specular"])
        data.use_shadow = bool(st["shadow:enable"])
        if kind == "SPOT":
            data.spot_size = math.radians(min(180.0, max(1.0, 2.0 * st["shaping:cone:angle"])))
            blend = (statement.get("attrs") or {}).get(cls.HOST, {}).get("spot_blend")
            if blend is None and st["shaping:cone:softness"]:
                notices.append(
                    f"The spot {name}'s cone softness ({st['shaping:cone:softness']:.3g}) "
                    "was built hard: a soft cone edge is pending the proof (cone edge)."
                )
        elif kind == "SUN":
            data.angle = math.radians(float(st["angle"]))
        cls._size(obj, st, shape, s, notices)
        cls._attrs(data, statement, name, notices)
        return obj, notices
