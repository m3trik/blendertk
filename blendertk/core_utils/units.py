# !/usr/bin/python
# coding=utf-8
"""Blender's lengths and angles, converted by the kind of value that holds them.

Mirror of mayatk's ``core_utils.units``. Where Maya answers a length in one of
two units by how it is asked, Blender answers every length in ONE unit, the
Blender unit (BU) -- ``bpy`` properties, ``mathutils`` matrices, ``bmesh``
coordinates alike -- and every angle in radians: nothing converts on read. The
scene's unit settings say what a BU is: ``scale_length`` meters (1 under a
unit system of None, which disables the scale), the factor Blender's FBX
writer scales the geometry by (``apply_unit_scale``); ``length_unit`` and
``system_rotation`` only choose how the UI DISPLAYS a value. So mayatk's two
kinds of value collapse to one here: ``"internal"`` and ``"working"`` are both
the BU, and both radians for an angle.

The Scene Exporter switches the units (``set_linear_unit``) before it produces
the records, and the FBX write then scales the geometry by them -- so a record
reads the meters per BU (:meth:`Units.metres_per`) when it is produced, never
when its tool ran, and a deliverable record's lengths follow the geometry
(``ptk.SceneRecords``).
"""
import contextlib
from typing import Any, Iterator, Optional, Tuple

import pythontk as ptk


class Units(ptk.HelpMixin):
    """Lengths and angles between Blender's units and the ones a deliverable
    ships (mirror of ``mtk.Units``).

    A *source* or *target* is ``"internal"`` or ``"working"`` (both the Blender
    unit, read now; radians for an angle) or a unit name -- ``"cm"``, ``"m"``,
    ``"in"`` ... (:attr:`ptk.MathUtils.LENGTH_UNIT_FACTORS`), or ``"deg"``,
    ``"rad"``, ``"min"``, ``"sec"`` for an angle. Values are a number or a
    (nested) sequence of numbers; ``None`` passes through.
    """

    #: Radians in one of each angle unit: pythontk's one table, which mayatk's
    #: ``Units`` reads too (``ptk.MathUtils.ANGLE_UNIT_RADIANS``).
    RADIANS_PER: dict = ptk.MathUtils.ANGLE_UNIT_RADIANS
    #: A display length unit's short name -> ``(unit system, length_unit)``;
    #: ``"adaptive"`` keeps the system.
    LENGTH_UNITS: dict = {
        "km": ("METRIC", "KILOMETERS"),
        "m": ("METRIC", "METERS"),
        "cm": ("METRIC", "CENTIMETERS"),
        "mm": ("METRIC", "MILLIMETERS"),
        "um": ("METRIC", "MICROMETERS"),
        "mi": ("IMPERIAL", "MILES"),
        "ft": ("IMPERIAL", "FEET"),
        "in": ("IMPERIAL", "INCHES"),
        "thou": ("IMPERIAL", "THOU"),
        "adaptive": (None, "ADAPTIVE"),
    }
    #: A display angle unit's short name -> ``system_rotation``.
    ANGLE_UNITS: dict = {"deg": "DEGREES", "rad": "RADIANS"}
    #: Every pair a scene can hold, by name: :attr:`LENGTH_UNITS`, and adaptive in each
    #: system (a system of None has no other).
    SCENE_UNITS: dict = {
        **{name: pair for name, pair in LENGTH_UNITS.items() if pair[0]},
        "metric": ("METRIC", "ADAPTIVE"),
        "imperial": ("IMPERIAL", "ADAPTIVE"),
        "none": ("NONE", "ADAPTIVE"),
    }
    #: The units a scene of Blender's is worked in, as another app's takes them.
    LINEAR = ptk.SceneUnit("m", frozenset(SCENE_UNITS))
    ANGULAR = ptk.SceneUnit("deg", frozenset(ANGLE_UNITS))
    #: The meters one Blender unit is in the file each of Blender's writers
    #: writes, by writer (``ptk.ExportContext.register_writer_units``,
    #: registered as this module is imported; ``FbxUtils._writer_unit`` and
    #: the light pass's GLB read them). Mirror of mayatk's.
    WRITER_UNITS: dict = {
        # io_scene_fbx scales by scale_length only with apply_unit_scale on
        # (its default), and by global_scale always: off, one BU is one meter.
        "fbx": lambda scene, options: (
            (scene if options.get("apply_unit_scale", True) else 1.0)
            * float(options.get("global_scale", 1.0))
        ),
        # Blender's native glTF and USD writers ignore scale_length: one BU is
        # one meter (measured: a 1 BU = 1 cm scene's node at 100 BU wrote 100
        # to the glTF, 2026-10-17, and 100 m to the USD under every
        # convert_scene_units, its metersPerUnit and root scale agreeing,
        # 2026-10-31). This library's USD export converts from the scene's
        # unit (apply_unit_scale, on by default): its file holds one BU as
        # scale_length meters under every convert_scene_units.
        "gltf": lambda scene, options: 1.0,
        "usd": lambda scene, options: (
            scene if options.get("apply_unit_scale", True) else 1.0
        ),
    }

    #: How many times smaller than the scene says a Blender unit counts now (:meth:`at_scale`).
    _smaller: float = 1.0

    @classmethod
    @contextlib.contextmanager
    def at_scale(cls, scale: float) -> Iterator[None]:
        """Count a Blender unit as *scale* times smaller than the scene says it is, for a block:
        what a file lands by at a scale of its own. Every length that is made of the file, its
        geometry's, its lights' and its rig's, then comes *scale* times as large, as it does in
        a scene whose unit is that small. The scene's settings are not touched."""
        was = Units._smaller
        Units._smaller = was * float(scale)
        try:
            yield
        finally:
            Units._smaller = was

    @staticmethod
    def working_as(
        linear: Optional[str] = None, angle: Optional[str] = None
    ) -> "_WorkingAs":
        """The scene's display units set to *linear* and *angle* for a block or
        a call (a context manager and a decorator), and put back after;
        ``None`` leaves that one as it is.

        For mirror parity only: Blender's API never converts a value, so
        inside, ``bpy`` takes and answers exactly the Blender units and
        radians it does outside -- only the UI shows them otherwise. A length
        unit of the other system switches the unit system with it; the scale
        (``scale_length``, what a Blender unit IS) is never touched.

        Raises:
            ValueError: A unit Blender cannot display (:attr:`LENGTH_UNITS`,
                :attr:`ANGLE_UNITS`).
        """
        return _WorkingAs(linear, angle)

    @classmethod
    def working(cls, kind: str = "linear") -> str:
        """The display unit now: ``"m"``, ``"cm"``, ``"in"`` ... or
        ``"adaptive"`` (*kind* ``"linear"``), or ``"deg"`` / ``"rad"``
        (``"angle"``). What the UI shows, not what a value is in:
        :meth:`metres_per` reads the scale, never this."""
        settings = cls._settings()
        if kind == "angle":
            names = {v: k for k, v in cls.ANGLE_UNITS.items()}
            return names[settings.system_rotation]
        names = {unit: name for name, (_system, unit) in cls.LENGTH_UNITS.items()}
        return names.get(settings.length_unit, str(settings.length_unit).lower())

    @classmethod
    def said(cls, scene: Any) -> dict:
        """The display units of *scene* as its record says them (``ptk.SceneUnit``)."""
        settings = scene.unit_settings
        held = settings.system, settings.length_unit
        length = next(name for name, pair in cls.SCENE_UNITS.items() if pair == held)
        angle = next(name for name, unit in cls.ANGLE_UNITS.items() if unit == settings.system_rotation)
        return {
            "linear_unit": cls.LINEAR.says(length, scene.get(ptk.SceneUnit.KEPT)),
            "angular_unit": cls.ANGULAR.says(angle),
        }

    @classmethod
    def give(cls, scene: Any, said: Any) -> list:
        """Show *scene* in the units a record *said*, each only where it says of it at all;
        the ones it named. What one Blender unit is, and every number, stay as they are."""
        settings = scene.unit_settings
        if "linear_unit" in said:
            unit, meters = said["linear_unit"], cls._meters(settings)
            name = cls.LINEAR.given(unit)
            if name == "none" and meters != 1.0:  # under no system one is a meter
                name = cls.LINEAR.default
            # The system first: switching it resets the length unit to its own.
            settings.system, settings.length_unit = cls.SCENE_UNITS[name]
            if cls._meters(settings) != meters:  # it had no system, and a scale that counted for nothing
                settings.scale_length = meters
            scene.pop(ptk.SceneUnit.KEPT, None)
            if cls.LINEAR.rides(unit):
                scene[ptk.SceneUnit.KEPT] = unit
        if "angular_unit" in said:
            settings.system_rotation = cls.ANGLE_UNITS[cls.ANGULAR.given(said["angular_unit"])]
        return [key for key in ("linear_unit", "angular_unit") if said.get(key)]

    @classmethod
    def metres_per(cls, unit: str = "internal") -> float:
        """Meters in one *unit* (``"internal"``, ``"working"`` or a unit name).

        ``"internal"`` and ``"working"`` are the Blender unit: the scene's
        ``scale_length`` meters, read now, or 1 under a unit system of None --
        the factor the FBX writer scales the geometry by
        (io_scene_fbx ``units_blender_to_fbx_factor``). Told to the 7 digits a
        single-precision number holds: a scene's 0.01 reads 0.0099999998. Smaller while a
        file lands at a scale of its own (:meth:`at_scale`).

        Raises:
            ValueError: An unknown unit name.
        """
        if unit in ("internal", "working"):
            return cls._meters(cls._settings()) / Units._smaller
        factor = ptk.MathUtils.metres_per_unit(unit)
        if factor is None:
            raise ValueError(f"Unknown length unit {unit!r}.")
        return factor

    @classmethod
    def convert(cls, value: Any, source: str = "internal", target: str = "m") -> Any:
        """A length (or lengths) from *source* units to *target* units.

        Example:
            Units.convert(obj.matrix_world.translation[:])  # in meters
            Units.convert(1.0, "m", "internal")  # a meter, as bpy takes it
        """
        return cls._scaled(value, cls.metres_per(source) / cls.metres_per(target))

    @classmethod
    def angle(cls, value: Any, source: str = "working", target: str = "deg") -> Any:
        """An angle (or angles) from *source* units to *target* units.

        Example:
            Units.angle(light.data.spot_size)  # degrees: bpy answers radians
        """
        return cls._scaled(value, cls._radians_per(source) / cls._radians_per(target))

    @staticmethod
    def _meters(settings: Any) -> float:
        """The meters in one Blender unit of a scene of these ``unit_settings``."""
        return 1.0 if settings.system == "NONE" else float(f"{settings.scale_length or 1.0:.7g}")

    @staticmethod
    def _settings():
        """The current scene's ``unit_settings``."""
        import bpy

        return bpy.context.scene.unit_settings

    @classmethod
    def _radians_per(cls, unit: str) -> float:
        name = "rad" if unit in ("internal", "working") else unit
        factor = ptk.MathUtils.radians_per_unit(name)
        if factor is None:
            raise ValueError(f"Unknown angle unit {name!r}.")
        return factor

    @classmethod
    def _scaled(cls, value: Any, factor: float) -> Any:
        if value is None:
            return None
        if isinstance(value, (list, tuple)):
            return [cls._scaled(v, factor) for v in value]
        return float(value) * factor


class _WorkingAs(contextlib.ContextDecorator):
    """:meth:`Units.working_as`: re-entrant, a no-op when the units already are."""

    def __init__(self, linear: Optional[str], angle: Optional[str]):
        if linear is not None and linear not in Units.LENGTH_UNITS:
            raise ValueError(f"Blender cannot display the length unit {linear!r}.")
        if angle is not None and angle not in Units.ANGLE_UNITS:
            raise ValueError(f"Blender cannot display the angle unit {angle!r}.")
        self.units = (linear, angle)
        self._saved = []

    @staticmethod
    def _read(settings) -> Tuple[str, str, str]:
        return (settings.system, settings.length_unit, settings.system_rotation)

    @staticmethod
    def _write(settings, units: Tuple[str, str, str]) -> None:
        # The system first: switching it resets the length unit to its own.
        settings.system = units[0]
        settings.length_unit = units[1]
        settings.system_rotation = units[2]

    def __enter__(self) -> "_WorkingAs":
        settings = Units._settings()
        current = self._read(settings)
        system, length_unit, rotation = current
        linear, angle = self.units
        if linear is not None:
            wanted_system, length_unit = Units.LENGTH_UNITS[linear]
            if wanted_system is not None:  # "adaptive" keeps the system
                system = wanted_system
        if angle is not None:
            rotation = Units.ANGLE_UNITS[angle]
        wanted = (system, length_unit, rotation)
        self._saved.append(current if current != wanted else None)
        if current != wanted:
            self._write(settings, wanted)
        return self

    def __exit__(self, *exc) -> bool:
        saved = self._saved.pop()
        if saved is not None:
            self._write(Units._settings(), saved)
        return False


# A registration that must run at import (CODE_STANDARD section 4): the shared
# table states no host's rows, and each reader of Blender's imports this module
# first (it reads the scene's unit here), so they are stated before any is
# read. Mirror of mayatk's.
ptk.ExportContext.register_writer_units("blender", Units.WRITER_UNITS)
