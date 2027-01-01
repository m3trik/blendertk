# !/usr/bin/python
# coding=utf-8
"""The sender's lights and world, built here from what its file states of each.

One part of what :class:`~blendertk.env_utils.maya_bridge._scene_import.MayaSceneImport` lands; its two
public names and their docstrings are that class's (``build_lights``, ``apply_world``).
"""

from __future__ import annotations

import os
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple, Union

import pythontk as ptk

from blendertk.core_utils._core_utils import CoreUtils
from blendertk.env_utils.maya_bridge._landed_names import _LandedNames


class _LightLanding:
    """Builds each stated light on the node that arrived for it, and lights the world."""

    @classmethod
    def build(
        cls,
        manifest: Any,
        objects: Sequence[Any],
        nodes: Optional[Mapping[str, str]] = None,
        replays: Optional[Mapping[Tuple[str, ...], Any]] = None,
        whole: bool = False,
    ) -> Tuple[List[Any], List[str]]:
        """What :meth:`MayaSceneImport.build_lights` does; its docstring is there. *replays*:
        what each states otherwise as the scene plays, by its way there
        (``ptk.MaReading.replays``), keyed on the light. *whole*: whether *objects* are as large as the
        nodes they are of, and show and hide as those do, keys and drivers included (``MaMaking``):
        what an entry says of either, which is of one frame, then changes nothing."""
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
        names = _LandedNames.as_named(live) if nodes is None else _LandedNames.of_paths(nodes)
        # Keyed by name, unique in a file, so a notice names the object.
        arrived = {obj.name: names.steps(obj) for obj in live if names.path(obj)}
        lights = [obj.name for obj in live if obj.type == "LIGHT"]
        if not entries and not lights:
            return [], notices
        match = transfer.match(entries, arrived, lights)
        notices += match.notices
        # One switched on for a bake may stand on a hidden node, whose place nothing works out.
        lit = [bpy.data.objects[name] for name, entry in match.pairs if not (whole or entry.get(transfer.HIDDEN))]
        if any(node.hide_viewport for node in lit):
            for node in lit:
                node.hide_viewport = node.hide_render = False
            bpy.context.view_layer.update()
        built = []
        for name, entry in match.pairs:
            node = bpy.data.objects[name]
            light, said = LightStatements.build(node, entry[transfer.LIGHT])
            notices += said
            if light.type != "LIGHT":
                continue  # not built: the build said why
            notices += [] if whole else cls.even([light])
            if entry.get(transfer.HIDDEN) and not whole:
                light.hide_viewport = light.hide_render = True
            if whole and light.data.type == "AREA":  # its object's own space has centimeters, as each that lands has
                light.data.size = ptk.MaLightTable.PLATE
                if light.data.shape in LightStatements.HIGH:
                    light.data.size_y = ptk.MaLightTable.PLATE
            built.append(light)
            replay = (replays or {}).get(tuple(entry[transfer.PATH]))
            if replay is not None:
                cls._play(light, replay)
        return built, notices

    @staticmethod
    def _play(light: Any, replay: Any) -> None:
        """Key on *light* what is stated otherwise as the scene plays: but the size of an area's
        plate, which is the world's there, and here its object's scale has it."""
        from blendertk.env_utils.ma_file._replays import Replays
        from blendertk.light_utils.light_statements import LightStatements

        Replays.land(light.data, replay, lambda said: said and LightStatements.build(light, said), CoreUtils.bag_of, but=("size", "size_y"))

    #: The least a plate is of its node's Z: under it it has no size there, be that said as 0 or as what stands in for one.
    LEAST = 1e-6

    @classmethod
    def plate(cls, lights: Sequence[Any]) -> bool:
        """Have each of the area *lights*, objects that share one data, built as large as their nodes
        (:meth:`build`'s *whole*), be as large as its node is along its Z, evenly, and their plate as
        much wider and higher as the node is along its X and its Y: a light a person sized by its
        *Size* returns as one, and Maya's by two of its scales alone is sized by its *Size*. False, with
        nothing changed, where that is not the same light on every frame."""
        from blendertk.anim_utils._anim_utils import AnimUtils
        from blendertk.light_utils.light_statements import LightStatements

        data, held = lights[0].data, []
        for light in lights:
            curves = {curve.array_index: curve for curve in AnimUtils.get_fcurves(light) if curve.data_path == "scale"}
            held.append((light, curves, [cls._share(light, curves, axis) for axis in (0, 1)]))
        across, along = held[0][2]
        alike = across is not None and along is not None and cls._times(across, along) == 1.0
        if across is None or along is None or data.shape == "DISK" and not alike:
            return False
        if len(held) > 1 and any(isinstance(share, ptk.KeyCurve) or share != first for _light, _curves, shares in held for share, first in zip(shares, held[0][2])):
            return False  # one plate, and one of them wants another
        if data.shape == "SQUARE" and not alike:
            data.shape = "RECTANGLE"
        for light, curves, shares in held:
            for axis, share in enumerate(shares):
                if axis in curves and 2 in curves:
                    AnimUtils.map_values(curves[axis], 1.0 / share)
                elif axis in curves:
                    CoreUtils.bag_of(light).fcurves.remove(curves[axis])
                light.scale[axis] = light.scale[2]
        for name, share in (("size", across), ("size_y", along)) if data.shape in LightStatements.HIGH else (("size", across),):
            if not isinstance(share, ptk.KeyCurve):
                setattr(data, name, share * ptk.MaLightTable.PLATE)
            else:
                AnimUtils.set_key_curves({CoreUtils.bag_of(data).fcurves.new(name): share.with_values_mapped(ptk.MaLightTable.PLATE)})
        return True

    @classmethod
    def _share(cls, light: Any, curves: Mapping[int, Any], axis: int) -> Union[None, float, "ptk.KeyCurve"]:
        """How many times its Z the scale of *light* on *axis* is, or the curve of it where that plays;
        None where it is no size a light has (one of none is no light, ``ptk.LightStatement``), or no one curve."""
        from blendertk.anim_utils._anim_utils import AnimUtils

        size, held = light.scale, {at: AnimUtils.get_key_curves([curve])[0] for at, curve in curves.items() if at in (axis, 2)}
        if len(held) == 2:
            return cls._times(held[axis], held[2])
        if 2 in held or size[2] <= cls.LEAST:
            return None
        if axis not in held:
            return ptk.MaText.typed(size[axis] / size[2]) if size[axis] / size[2] > cls.LEAST else None
        share = held[axis].with_values_mapped(1.0 / size[2])
        ends = [key.value + rise for key in share.keys for rise in (0.0, key.in_handle[1], key.out_handle[1])]
        return share if min(ends) > cls.LEAST and {share.pre_infinity, share.post_infinity} == {"constant"} else None

    @classmethod
    def _times(cls, one: Any, other: Any) -> Optional[float]:
        """How many times *other*, a number or a curve as *one* is, *one* is on every frame; None where that varies, or is
        not over 0."""
        if not (isinstance(one, ptk.KeyCurve) and isinstance(other, ptk.KeyCurve)):
            return None if isinstance(one, ptk.KeyCurve) or isinstance(other, ptk.KeyCurve) else one / other
        keyed = sorted({key.time for curve in (one, other) for key in curve.keys})
        times = [keyed[0] - 1.0, *(at + part * (after - at) for at, after in zip(keyed, keyed[1:]) for part in (0.0, 0.25, 0.5, 0.75)), keyed[-1], keyed[-1] + 1.0]
        found = other.mapped_onto(times, one.values_at(times))
        by = ptk.MaText.typed(found[0]) if found is not None else 0.0
        return by if by > cls.LEAST and abs(found[1]) <= 1e-6 * by else None

    @classmethod
    def even(cls, lights: Iterable[Any], free: Callable[[Any], bool] = lambda light: True) -> List[str]:
        """Have no spot of *lights* squash its cone by its object's scale, as Blender does and Maya does
        not: each whose size is its own to change (*free*) is made as large each way as along its Z, and
        one that a limit, a rig or a layer has a part in keeps it, for the motion comes first. A sentence of
        each scaled unevenly. Every other light keeps its node's: an area's plate is as large as that
        makes it in both, and a point's and a sun's size is no part of it."""
        said = []
        for light in lights:
            size = cls._uneven(light)
            if size and free(light):
                cls._made_even(light, size)
                said.append(f"The spot {light.name} is scaled unevenly, which squashes its cone here and not in Maya: it lands as large each way as along its Z.")
            elif size:
                said.append(f"The spot {light.name} is scaled unevenly, and a limit, a rig or an animation layer has a part in its size: that stays, and its cone is squashed here, which it is not in Maya.")
        return said

    @staticmethod
    def _uneven(light: Any) -> List[float]:
        """How many times its Z the world scale of the spot *light* is along each axis; none of one that is even."""
        from blendertk.xform_utils.matrices import Matrices

        size = [axis.length for axis in Matrices.authored_world(light).to_3x3().col] if light.data.type == "SPOT" else []
        return [v / size[2] for v in size] if size and all(size) and max(size) - min(size) > 1e-6 * max(size) else []

    @staticmethod
    def _made_even(node: Any, size: Sequence[float]) -> None:
        """Bring the spot *node* to the world scale of its Z, *size* being :meth:`_uneven`'s, its scale
        keys with it, its children kept where they stand."""
        from mathutils import Matrix

        from blendertk.anim_utils._anim_utils import AnimUtils

        node.scale = [v / s for v, s in zip(node.scale, size)]
        for curve in AnimUtils.get_fcurves(node):
            if curve.data_path == "scale":
                AnimUtils.map_values(curve, 1.0 / size[curve.array_index])
        for child in node.children:
            if child.parent_type == "OBJECT":
                child.matrix_parent_inverse = Matrix.Diagonal((*size, 1.0)) @ child.matrix_parent_inverse

    @staticmethod
    def world(world: Any, hdri: str = "", strength: float = 1.0, include_hidden: bool = False) -> Dict[str, str]:
        """What :meth:`MayaSceneImport.apply_world` does; its docstring is there."""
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
        if not world or (world.get("hidden") and not include_hidden):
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
