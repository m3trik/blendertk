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
- What UsdLux has no term for is stated as what it is nearest to, and said by name:
  an ellipse as the rectangle it fits in, and a point, a spot or a sun of
  no size with ``normalize`` off as the normalized one Cycles draws it as.
  What each was rides ``attrs["blender"]``, so a build makes it again.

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
from typing import Any, Collection, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

import pythontk as ptk

from blendertk.core_utils.units import Units


class _LightStatementsInternal(object):
    """The conversions and the empty's replacement behind :class:`LightStatements`."""

    #: The factor table's name for Blender.
    HOST = "blender"
    #: An area light's shape -> the statement type it states.
    _AREA_TYPES = {"SQUARE": "RectLight", "RECTANGLE": "RectLight", "DISK": "DiskLight", "ELLIPSE": "RectLight"}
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
    #: The shapes of an area light that have a height of their own (``size_y``).
    HIGH = ("RECTANGLE", "ELLIPSE")
    #: What a statement's own keys hold of a light, and what is no setting of one: any
    #: other number or choice of Blender's is read into ``attrs["blender"]`` where it is off
    #: Blender's default (its volume share, its shadow's filter).
    _STATED = frozenset(
        "type color energy exposure normalize use_temperature temperature diffuse_factor specular_factor use_shadow "
        "shadow_soft_size spot_size shape size size_y angle use_nodes".split()
    )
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
    _VISIBILITY = ("hide_viewport", "hide_render", "hide_select", "color", "show_name", "show_axis", "show_in_front", "pass_index")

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
    def _names(obj, name=lambda o: o.name) -> List[str]:
        """*obj*'s object names, root to node, each as *name* gives it."""
        names = []
        while obj is not None:
            names.append(name(obj))
            obj = obj.parent
        return names[::-1]

    @staticmethod
    def _animated(obj) -> bool:
        """Whether *obj*'s light data is animated: an action or a driver."""
        data = getattr(obj.data, "animation_data", None)
        return bool(data and (data.action or data.drivers))

    @classmethod
    def _file_entries(
        cls, objects=None, name=lambda o: o.name
    ) -> Tuple[List[Dict[str, Any]], Dict[str, List[str]]]:
        """The entries a pass over a file Blender's FBX or glTF writer wrote
        joins its lights by (``ptk.MeshConvert.state_fbx_lights``,
        ``state_written_glb_lights``): each light of *objects* (default: the
        scene's) :meth:`read` states, keyed by its object names root to node, as
        *name* gives them (the file's: ``DataNodes.written_name``), none hidden (a
        file states every light it holds).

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
                entries.append(ptk.LightTransfer.entry(cls._names(obj, name), pairs[0][1]))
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
    @staticmethod
    def _emission(data: Any) -> Tuple[Sequence[float], float, str]:
        """``(the color, the strength, "")`` the node tree of the light *data* multiplies its own
        by (Cycles), or white, 1 and why where the tree is more than an Emission's two numbers."""
        from blendertk.core_utils._core_utils import CoreUtils

        none = (1.0, 1.0, 1.0), 1.0
        tree = CoreUtils.node_tree_of(data)
        if tree is None:
            return (*none, "")
        out = next((node for node in tree.nodes if node.bl_idname == "ShaderNodeOutputLight" and node.is_active_output), None)
        links = out.inputs["Surface"].links if out is not None else ()
        node = links[0].from_node if links else None
        if node is None or node.bl_idname != "ShaderNodeEmission":
            return (*none, "no Emission feeds its output" if node is None else f"a {node.bl_label} feeds its output")
        fed = [name for name in ("Color", "Strength") if node.inputs[name].is_linked]
        if fed:
            return (*none, f"nodes feed the {' and the '.join(fed)} of its Emission")
        return tuple(node.inputs["Color"].default_value)[:3], float(node.inputs["Strength"].default_value), ""

    @classmethod
    def _state(cls, obj, energy: Optional[float] = None, own: bool = False) -> Tuple[Optional[Dict[str, Any]], List[str]]:
        """One light object's statement and its notices, at *energy* (its own by default); with
        *own*, its plate in its object's own space, a unit of it a centimeter."""
        data, name = obj.data, obj.name
        kind = data.type
        emits, strength, lost = cls._emission(data)
        s = Units.metres_per("internal")
        statement_type = cls._AREA_TYPES[data.shape] if kind == "AREA" else None
        kelvin = float(data.temperature) if data.use_temperature else None
        radius = float(data.shadow_soft_size) * s if kind in ("POINT", "SPOT") else None
        width = float(data.angle) if kind == "SUN" else radius
        bare = width == 0.0 and not data.normalize
        times = ptk.LightFactors.bare_scale(cls.HOST, kind) if bare else 1.0
        try:
            conversion = ptk.LightFactors.to_statement(
                cls.HOST,
                kind,
                (float(data.energy) if energy is None else energy) * times * strength,
                normalize=bare or bool(data.normalize),
                kelvin=kelvin,
                meters_per_unit=s,
                statement_type=statement_type,
                radius=width,
            )
        except ValueError as error:
            return None, [f"The light {name} was not stated: {error}"]
        notices = [f"The light {name} is stated without its node tree: {lost}."] if lost else []
        if bare:
            notices.append(
                f"The light {name} has no size and normalize off, which UsdLux gives no light; it was stated "
                f"as the normalized one Cycles draws it as, {times:g} times as strong."
            )
        if conversion.pending:
            notices.append(
                f"The light {name} is stated through factors pending the proof "
                f"({', '.join(conversion.pending)})."
            )
        space = cls._working_space()
        painted = tuple(a * b for a, b in zip(data.color, emits))
        color = cls._convert(painted, space, cls._REC709)
        if color is None:
            color = [float(c) for c in painted]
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
            sx, sy = (0.01 / s,) * 2 if own else cls._plate_scale(obj)
            size_y = data.size_y if data.shape in cls.HIGH else data.size
            if data.shape == "ELLIPSE":
                notices.append(
                    f"The light {name} is an ellipse, which UsdLux has no shape for; it was "
                    "stated as the rectangle it fits in."
                )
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
        own, played = {}, cls._played(data)
        if bare:
            own["normalize"] = False
        if kind == "AREA" and data.shape == "ELLIPSE":
            own["shape"] = data.shape
        for attr, unsaid in cls._unsaid(data).items():
            value = getattr(data, attr)
            apart = abs(value - unsaid) > 1e-6 if isinstance(unsaid, float) else value != unsaid
            if apart or attr in played:
                own[attr] = value
        if own:
            out["attrs"] = {cls.HOST: own}
        spelled = cls._spelled_there(data, out, played)
        if spelled:
            out.setdefault("attrs", {})[ptk.MaLightTable.HOST] = spelled
        return out, notices

    @staticmethod
    def _spelled_there(data: Any, statement: Mapping[str, Any], played: Collection[str]) -> Dict[str, Any]:
        """``attrs["maya"]`` of *statement*: how Maya had what it says, where it has more than one
        way: the type of the light, of the several one statement may be, and the switch that took a
        share of its light, while that is still none and nothing plays it."""
        table, driven = ptk.MaLightTable, {fc.data_path for fc in (data.animation_data.drivers if data.animation_data else ())}
        node_type = data.get(table.NODE_TYPE)
        spelled: Dict[str, Any] = {table.NODE_TYPE: node_type} if isinstance(node_type, str) else {}
        for share, switch in table.SWITCHES.items():
            key = table.CONTROLS[share][0]
            if switch in data.keys() and not data[switch] and not statement[key] and f"{key}_factor" not in {*played, *driven}:
                spelled.update({name: data[name] for name in (switch, share) if name in data.keys()})
        return spelled

    @classmethod
    def _unsaid(cls, data) -> Dict[str, Any]:
        """What each setting of *data* that no key of a statement holds is where a statement
        does not say it: Blender's default, but for :attr:`_OWN`'s."""
        base = data.bl_rna.base.base.properties  # those of every light, and none of every ID's
        plain = {
            prop.identifier: prop.default
            for prop in data.bl_rna.properties
            if prop.identifier not in cls._STATED
            and prop.identifier not in base
            and not prop.is_readonly
            and prop.type in ("BOOLEAN", "INT", "FLOAT", "ENUM")
            and not getattr(prop, "is_array", False)
        }
        return {**plain, **cls._OWN.get(data.type, {})}

    @staticmethod
    def _played(data) -> set:
        """The settings of *data* its own keys play."""
        from blendertk.core_utils._core_utils import CoreUtils

        return {curve.data_path for curve in CoreUtils.animating_fcurves(data)}

    # ------------------------------------------------------------- build
    @classmethod
    def _blender_type(cls, statement: Dict[str, Any]) -> Tuple[Optional[str], Optional[str]]:
        """``(Blender light type, area shape)`` the statement builds; ``(None, None)``
        for a type Blender has no light for."""
        light_type = statement["type"]
        if light_type == "SphereLight":
            return ("SPOT" if "shaping:cone:angle" in statement else "POINT"), None
        if light_type == "RectLight":
            own = (statement.get("attrs") or {}).get(cls.HOST) or {}
            return "AREA", "ELLIPSE" if own.get("shape") == "ELLIPSE" else "RECTANGLE"
        if light_type == "DiskLight":
            return "AREA", "DISK"
        if light_type == "DistantLight":
            return "SUN", None
        return None, None

    @classmethod
    def _replace(cls, old, kind: str):
        """A light object of *kind* in the empty *old*'s place: its name,
        transform, constraints, parent, children, collections, visibility, custom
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
        for con in old.constraints:  # its limits, and what it turns about
            new.constraints.copy(con)
        anim = old.animation_data
        if anim is not None and anim.action is not None:
            new.animation_data_create()
            new.animation_data.action = anim.action
            if anim.action_slot is not None:
                new.animation_data.action_slot = anim.action_slot
        for curve in anim.drivers if anim is not None else ():
            new.animation_data_create().drivers.from_existing(src_driver=curve)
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
        data.shape = "SQUARE" if square and shape != "ELLIPSE" else shape
        data.size = size
        if data.shape != "SQUARE":
            data.size_y = size_y

    @classmethod
    def _attrs(cls, data, statement: Dict[str, Any], name: str, notices: List[str]) -> None:
        """Blender's own settings from ``attrs["blender"]``, else what each is unsaid
        (:meth:`_unsaid`); what is none of a light's, and another host's, as the light's
        custom properties by their own names."""
        attrs = statement.get("attrs") or {}
        own = {name: value for name, value in (attrs.get(cls.HOST) or {}).items() if name not in ("shape", "normalize")}
        for attr, unsaid in cls._unsaid(data).items():
            try:
                setattr(data, attr, own.pop(attr, unsaid))
            except (TypeError, ValueError) as error:
                notices.append(f"The light {name}'s Blender setting {attr}: {error}")
        for host, values in attrs.items():
            if host == cls.HOST:
                continue
            own.update(values or {})
            table = ptk.MaLightTable
            felt = sorted(set(values or {}) - {*table.WRITTEN, *table.SWITCHES, *table.SWITCHES.values()})  # but what no renderer reads, or the shares say
            if felt:
                try:
                    label = ptk.LightFactors.label(host)
                except ValueError:
                    label = str(host)
                notices.append(
                    f"The light {name}'s {label} settings ({', '.join(felt)}) have no Blender "
                    "twin; they ride it as custom properties."
                )
        for attr, value in own.items():
            data[attr] = value


class LightStatements(_LightStatementsInternal, ptk.HelpMixin):
    """Blender's read and build adapters for a light stated in UsdLux's terms
    (mirror of ``mtk.LightStatements``). See the module docstring.

    Example:
        >>> pairs, notices = LightStatements.read()          # every light of the scene
        >>> light, notices = LightStatements.build(empty, pairs[0][1])
    """

    @classmethod
    def read(cls, objects: Optional[Iterable[Any]] = None, own: bool = False) -> Tuple[List[Tuple[Any, Dict[str, Any]]], List[str]]:
        """State each light object of *objects* (default: every light of the scene).

        Parameters:
            objects: Objects to read; any that is not a light object is passed over.
            own: State an area light's plate in its object's own space, a unit of it a centimeter,
                for a file that holds the object's scale beside it (``ptk.MaLanding.land``'s *own*).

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
            statement, said = cls._state(obj, own=own)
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
    def settings(cls, data: Any) -> Set[str]:
        """The properties of the light *data* that are Blender's own settings, which a statement
        sets by their names (``attrs["blender"]``): no custom property of it."""
        return {*cls._unsaid(data), "shape", "normalize"}

    @classmethod
    def stated(cls, obj: Any) -> Dict[str, Tuple[str, float]]:
        """``{a property of the light data of *obj*: (the key of its statement it is, what its
        number is times there)}`` of each that is that key's alone: what a rig graph calls it
        (``ptk.RigNode.STATED``), so that what drives it drives another app's. A part of its
        color is no such number (each app keeps a color in a space of its own), nor is its
        plate's size, which its node's scale has a part in, or the size of one with
        *normalize* off, which lights by it."""
        statement, data = cls._state(obj, 1.0)[0], obj.data
        if statement is None:
            return {}
        held = {"energy": ("intensity", statement["intensity"]), "exposure": ("exposure", 1.0)}
        held.update(diffuse_factor=("diffuse", 1.0), specular_factor=("specular", 1.0))
        if data.type == "SPOT":
            held["spot_size"] = "shaping:cone:angle", math.degrees(0.5)
        if data.type in ("POINT", "SPOT") and data.normalize:
            held["shadow_soft_size"] = "radius", Units.metres_per("internal")
        elif data.type == "SUN" and data.normalize:
            held["angle"] = "angle", math.degrees(1.0)
        return held

    @classmethod
    def entries(
        cls,
        objects: Optional[Iterable[Any]] = None,
        own: bool = False,
    ) -> Tuple[List[Dict[str, Any]], List[str]]:
        """The bridge sidecar's ``lights`` entries for *objects*' lights
        (``ptk.LightTransfer``): what a Blender sender writes.

        Each light stated (:meth:`read`) is keyed to its node's path by the
        object names, and marked ``hidden`` when it contributes nothing (off in
        renders, or at energy 0 with nothing that plays it).

        Parameters:
            objects, own: As :meth:`read` (default: every light of the scene).

        Returns:
            tuple: ``(entries, notices)``: the section's entries, and :meth:`read`'s notices.
        """
        pairs, notices = cls.read(objects, own)
        entry = ptk.LightTransfer.entry
        return [entry(list(cls._names(obj)), said, hidden=bool(obj.hide_render or not (obj.data.energy or cls._animated(obj)))) for obj, said in pairs], notices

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
        radius = float(st["angle"]) if kind == "SUN" else None  # the size Cycles draws (_size): a point's is 0
        if kind in ("POINT", "SPOT"):
            radius = 0.0 if st["treatAsPoint"] else float(st["radius"])
        notices: List[str] = []
        level = float(st["intensity"])
        if radius == 0.0 and not st["normalize"]:  # a light UsdLux and Arnold give no light
            notices.append(f"The light {name} has no size and normalize off, which lights nothing; it was built at no power.")
            level, st["normalize"] = 0.0, True
        try:
            conversion = ptk.LightFactors.from_statement(
                cls.HOST, kind, level, bool(st["normalize"]),
                kelvin=kelvin, meters_per_unit=s, radius=radius,
            )
        except ValueError as error:
            return obj, [f"The light {name} was not built: {error}"]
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
        if radius == 0.0 and not ((statement.get("attrs") or {}).get(cls.HOST) or {}).get("normalize", True):
            data.normalize = False  # stated as the light it is drawn as (:meth:`_state`)
            data.energy /= ptk.LightFactors.bare_scale(cls.HOST, kind)
        cls._size(obj, st, shape, s, notices)
        cls._attrs(data, statement, name, notices)
        return obj, notices
