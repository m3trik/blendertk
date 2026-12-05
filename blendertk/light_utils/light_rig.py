# !/usr/bin/python
# coding=utf-8
"""Light Rig manager (Blender): save, manage, swap and restore named light rigs.

Mirror of mayatk's ``light_utils.light_rig`` (name + behavior; the mechanism is
Blender's). The engine is pythontk's, written once (``ptk.LightRig``):
:class:`BlenderLightRigHost` is what it asks of Blender, and :class:`LightRig`
binds it with Blender's tables and overrides nothing. One shared Light Rigs
panel drives it, as it drives Maya's.

**Groups.** A rig's group is a collection: its lights are the light objects
in it (and in its children). Apply keeps the collection's place under its
parent; Remove deletes the objects only the group holds and the light data
only they used.

**Lights.** A rig is version 2 (``ptk.LightRigPayload``): each light is its
statement in UsdLux's terms, read and built by Blender's light statement
adapter (:class:`~blendertk.light_utils.light_statements.LightStatements`), and
where it stands -- meters, +Y up, ``rotateXYZ`` degrees, emitting along its
local -Z -- through the Z-up <-> Y-up change of basis and the scene's
``scale_length`` (``ptk.LightRigStatement.from_world`` / ``to_world``). A rig
saved in Maya is the same light here. What the statement does not hold is said
by name when a rig is saved: a light it cannot state is left out, and an
object's ray visibility (``visible_camera`` ...) is not carried.

**Overrides.** An override sets a property of an object, its data, a material
or a collection by name, or by a data path under it
(``node_tree.nodes["Principled BSDF"].inputs["Emission Strength"].default_value``),
in version 1's units: a length in centimeters, an angle in degrees. A property
a driver or an F-curve drives is left alone and reported: Blender cannot hand
a driver back the way Maya reconnects a plug.
"""

import contextlib
import math
from typing import Any, ContextManager, Dict, List, Optional, Set, Tuple

import pythontk as ptk

from blendertk.core_utils._core_utils import CoreUtils
from blendertk.core_utils.units import Units
from blendertk.light_utils.light_statements import LightStatements


class _BlenderLightRigHostInternal(object):
    """Blender reads and writes behind :class:`BlenderLightRigHost`."""

    #: Object properties a version 1 rig carried beside its light data's, which
    #: the statement does not hold: a capture says a light whose differ from a
    #: fresh light object's.
    OBJECT_ATTRS = (
        "visible_camera",
        "visible_diffuse",
        "visible_glossy",
        "visible_transmission",
        "visible_volume_scatter",
        "visible_shadow",
    )
    #: A version 2 light's keys that are not its statement's.
    _PLACEMENT = ("name", "translate", "rotateXYZ", "visible", "user_attrs")
    #: A fresh light object's :attr:`OBJECT_ATTRS`, read once per session.
    _fresh: Optional[Dict[str, Any]] = None

    # ------------------------------------------------------------- the scene graph
    @staticmethod
    def _id(node: str):
        """The datablock *node* names: an object, a material, a light or a collection."""
        import bpy

        for pool in (bpy.data.objects, bpy.data.materials, bpy.data.lights, bpy.data.collections):
            found = pool.get(node)
            if found is not None:
                return found
        return None

    @staticmethod
    def _tree(collection) -> set:
        return {collection} | set(collection.children_recursive)

    @classmethod
    def _lights(cls, group: str) -> list:
        import bpy

        collection = bpy.data.collections.get(group)
        if collection is None:
            return []
        return [o for o in collection.all_objects if o.type == "LIGHT"]

    # ------------------------------------------------------------- values and units
    @staticmethod
    def _prop(container, name: str):
        props = getattr(getattr(container, "bl_rna", None), "properties", None)
        return props.get(name) if props is not None else None

    @classmethod
    def _resolve(cls, owner, attr: str) -> Optional[Tuple[Any, Any, str]]:
        """``(container, its property, name)`` for *attr* on an object's data or
        else on *owner* itself (a light's ``color`` is its data's, never the
        object's viewport color): a property name or a data path under it."""
        base, _, name = attr.rpartition(".")
        for candidate in (getattr(owner, "data", None), owner):
            if candidate is None:
                continue
            try:
                container = candidate.path_resolve(base) if base else candidate
            except (ValueError, AttributeError):
                continue
            prop = cls._prop(container, name)
            if prop is not None and not prop.is_readonly:
                return container, prop, name
        return None

    @staticmethod
    def _factor(prop) -> Optional[float]:
        """Payload units per scene unit for a length or an angle property, else None."""
        unit = getattr(prop, "unit", "NONE")
        if unit == "LENGTH":
            return Units.convert(1.0, "internal", "cm")
        if unit == "ROTATION":
            return math.degrees(1.0)
        return None

    @classmethod
    def _read(cls, container, prop, name: str) -> Any:
        """*name*'s value on *container*, in the payload's units (a list for an array)."""
        value = getattr(container, name)
        if getattr(prop, "is_array", False):
            value = list(value)
        factor = cls._factor(prop)
        if factor is not None:
            value = [v * factor for v in value] if isinstance(value, list) else value * factor
        if isinstance(value, list) and getattr(prop, "type", "") == "BOOLEAN":
            value = [bool(v) for v in value]
        return value

    @classmethod
    def _write(cls, container, prop, name: str, value: Any) -> None:
        """Set *name* on *container* from a payload-units *value*."""
        factor = cls._factor(prop)
        if factor is not None:
            value = (
                [v / factor for v in value] if isinstance(value, (list, tuple)) else value / factor
            )
        setattr(container, name, value)

    @staticmethod
    def _animated(container, name: str) -> Optional[str]:
        """``"driven"`` / ``"animated"`` when a driver or an F-curve sets the property
        (on the datablock that holds it: an object's light data is its own)."""
        anim = getattr(container.id_data, "animation_data", None)
        if anim is None:
            return None
        try:
            path = container.path_from_id(name)
        except (ValueError, TypeError, AttributeError):
            return None
        if any(d.data_path == path for d in anim.drivers):
            return "driven"
        action = anim.action
        curves = getattr(action, "fcurves", None) or []
        if any(c.data_path == path for c in curves):
            return "animated"
        return None

    # ------------------------------------------------------------- lights
    @classmethod
    def _fresh_object(cls) -> Dict[str, Any]:
        """A fresh light object's :attr:`OBJECT_ATTRS`."""
        if _BlenderLightRigHostInternal._fresh is None:
            import bpy

            probe = bpy.data.lights.new("__light_rig_probe", "POINT")
            holder = bpy.data.objects.new("__light_rig_probe", probe)
            try:
                _BlenderLightRigHostInternal._fresh = {
                    a: getattr(holder, a) for a in cls.OBJECT_ATTRS
                }
            finally:
                bpy.data.objects.remove(holder)
                bpy.data.lights.remove(probe)
        return _BlenderLightRigHostInternal._fresh

    @classmethod
    def _capture(cls, group: str) -> Tuple[List[Dict[str, Any]], List[str]]:
        """``(lights, notices)``: each light under *group* as Blender's light
        statement adapter states it, and where it stands."""
        from blendertk.xform_utils.matrices import Matrices

        pairs, notices = LightStatements.read(cls._lights(group))
        s = Units.metres_per("internal")
        fresh = cls._fresh_object()
        lights = []
        for obj, statement in pairs:
            loc, rot, _scale = Matrices.authored_world(obj).decompose()
            light = dict({"name": obj.name}, **statement)
            light.update(
                ptk.LightRigStatement.from_world(
                    [v * s for v in loc], [list(row) for row in rot.to_matrix()], "z"
                )
            )
            if obj.hide_render:
                light["visible"] = False
            user = {
                k: {"type": type(v).__name__, "value": v}
                for k, v in obj.data.items()
                if isinstance(v, (bool, int, float, str))
            }
            if user:
                light["user_attrs"] = user
            unseen = [a for a in cls.OBJECT_ATTRS if getattr(obj, a) != fresh[a]]
            if unseen:
                notices.append(
                    f"The light {obj.name}'s ray visibility ({', '.join(unseen)}) is not "
                    "held by a version 2 rig; it was left out."
                )
            lights.append(light)
        return lights, notices

    @classmethod
    def _build(cls, light: Dict[str, Any]) -> Tuple[Optional[str], List[str]]:
        """Build version 2 *light* in the scene's collection, where it stands:
        ``(its object's name, or None, what the build said)``."""
        import bpy
        from mathutils import Matrix, Vector

        name = light["name"]
        statement = {k: v for k, v in light.items() if k not in cls._PLACEMENT}
        translate, rotation = ptk.LightRigStatement.to_world(light, "z")
        s = Units.metres_per("internal")
        empty = bpy.data.objects.new(name, None)
        bpy.context.scene.collection.objects.link(empty)
        empty.rotation_mode = "XYZ"
        empty.matrix_world = Matrix.LocRotScale(
            Vector([v / s for v in translate]), Matrix(rotation).to_quaternion(), None
        )
        if light.get("visible") is False:
            empty.hide_render = empty.hide_viewport = True
        obj, notices = LightStatements.build(empty, statement)
        if obj.type != "LIGHT":
            bpy.data.objects.remove(obj)
            return None, notices or [f"{name}: Blender built no light for it, left out"]
        if obj.name != name:
            notices.insert(0, f"{name}: the name was taken, built as {obj.name}")
        for attr, spec in (light.get("user_attrs") or {}).items():
            obj.data[attr] = spec["value"]
        return obj.name, notices


class BlenderLightRigHost(_BlenderLightRigHostInternal):
    """The ``ptk.LightRigHost`` Blender is: collections, light objects, and the
    ``light_rigs`` record on the scene store (:class:`DataNodes`)."""

    package = "blendertk"

    def payload_units(self) -> ContextManager:
        """A no-op: every read and write here converts itself (module docstring)."""
        return contextlib.nullcontext()

    def scene_units(self) -> Any:
        """Nothing to hand back: no Blender override reconnects a driver."""
        return None

    def undo_step(self, name: str) -> ContextManager:
        return CoreUtils.undo_chunk(name)

    def record_store(self) -> Any:
        from blendertk.node_utils.data_nodes import DataNodes

        return DataNodes

    def exists(self, node: str) -> bool:
        return self._id(node) is not None

    def source(self) -> Dict[str, Any]:
        """``{"host": "blender", "version": Blender's}``."""
        import bpy

        return {"host": LightStatements.HOST, "version": bpy.app.version_string}

    def prepare(self, kinds: Set[str], group: str) -> None:
        """Nothing to ready: Blender builds every light it has a type for."""

    def capture_lights(self, group: str) -> Tuple[List[Dict[str, Any]], List[str]]:
        return self._capture(group)

    def remove_group(self, group: str) -> List[str]:
        import bpy

        collection = bpy.data.collections.get(group)
        if collection is None:
            return []
        tree = self._tree(collection)
        for obj in list(collection.all_objects):
            if set(obj.users_collection) <= tree:
                data = obj.data if obj.type == "LIGHT" else None
                bpy.data.objects.remove(obj)
                if data is not None and data.users == 0:
                    bpy.data.lights.remove(data)
            else:  # linked elsewhere too: it leaves the group, nothing more
                for owner in tree & set(obj.users_collection):
                    owner.objects.unlink(obj)
        for child in sorted(tree - {collection}, key=lambda c: -len(c.children_recursive)):
            bpy.data.collections.remove(child)
        bpy.data.collections.remove(collection)
        return [group]

    def group_parent(self, group: str) -> Optional[str]:
        import bpy

        collection = bpy.data.collections.get(group)
        if collection is None:
            return None
        for candidate in bpy.data.collections:
            if collection.name in candidate.children:
                return candidate.name
        return None

    def group_lights(
        self, made: List[str], group: str, parent: Optional[str]
    ) -> Tuple[str, List[str]]:
        import bpy

        collection = bpy.data.collections.new(group)
        host = bpy.data.collections.get(parent) if parent else None
        (host or bpy.context.scene.collection).children.link(collection)
        for name in made:
            obj = bpy.data.objects[name]
            for owner in list(obj.users_collection):
                owner.objects.unlink(obj)
            collection.objects.link(obj)
        return collection.name, list(made)

    def build_light(self, light: Dict[str, Any]) -> Tuple[Optional[str], List[str]]:
        return self._build(light)

    def plug(self, node: str, attr: str) -> Optional[Tuple[str, str]]:
        owner = self._id(node)
        if owner is None or self._resolve(owner, attr) is None:
            return None
        plug = f"{node}.{attr}"
        return plug, plug

    def plug_key(self, plug: str) -> str:
        return plug

    def set_overrides(
        self, node: str, attrs: Dict[str, Any], scene_units: Any = None
    ) -> Tuple[List[str], List[str]]:
        owner = self._id(node)
        if owner is None:
            return [f"{node}: not in the scene"], []
        skipped = []
        for attr, value in attrs.items():
            found = self._resolve(owner, attr)
            if found is None:
                skipped.append(f"{node}.{attr}: no such attribute")
                continue
            if isinstance(value, dict):  # another host's driver: nothing here drives it
                skipped.append(f"{node}.{attr}: driven by {value.get('from')} elsewhere, left alone")
                continue
            held = self._animated(found[0], found[2])
            if held:
                skipped.append(f"{node}.{attr}: {held}, left alone")
                continue
            try:
                self._write(*found, value)
            except (TypeError, ValueError) as e:
                skipped.append(f"{node}.{attr}: {e}")
        return skipped, []

    def current_values(
        self, section: Optional[Dict[str, Dict[str, Any]]]
    ) -> Dict[str, Dict[str, Any]]:
        out: Dict[str, Dict[str, Any]] = {}
        for node, attrs in (section or {}).items():
            owner = self._id(node)
            if owner is None:
                continue
            for attr in attrs:
                found = self._resolve(owner, attr)
                if found is not None:
                    out.setdefault(node, {})[attr] = self._read(*found)
        return out


class LightRig(ptk.LightRig):
    """Save, manage, swap and restore named light rigs (Blender; mirror of
    ``mtk.LightRig``). See the module docstring and ``ptk.LightRig``.

    Example:
        >>> rig = LightRig(group="MOODY_LIGHTS")
        >>> rig.save("moody_v1", description="first pass")
        >>> rig.apply("moody_v2")   # the scene's rig swapped; the outgoing one kept
        >>> rig.swap_back()         # and back again
    """

    HOST = BlenderLightRigHost()
    #: The version 1 settings an override may name, onto Blender's properties;
    #: one Blender has no twin for keeps a name no Blender light has, so Apply
    #: reports it.
    HOST_SETTINGS = {
        "intensity": "energy",
        "exposure": "exposure",
        "cone": "spot_size",
        "penumbra": "penumbra",
        "dropoff": "dropoff",
        "radius": "shadow_soft_size",
        # Blender's spread is an angle; the neutral one a 0..1 fraction.
        "spread": "spread_fraction",
        "normalize": "normalize",
        "samples": "samples",
        "decay": "decay",
        "specular": "specular_factor",
        "diffuse": "diffuse_factor",
        "volume": "volume_factor",
        "roundness": "roundness",
        "camera": "visible_camera",
        "color": "color",
    }
    HOST_FIXTURE_MODES = {
        "glow": (False, False),
        "emissive": (True, False),
        "lamp": (False, True),
    }
    DIFFUSE_VISIBILITY = ("visible_diffuse",)
