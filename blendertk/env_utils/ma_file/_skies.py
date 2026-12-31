# !/usr/bin/python
# coding=utf-8
"""The scene's World as the sky dome of a ``.ma``, both ways (``ptk.MaSky``).

A World is a dome's level and color or image, turned by a Mapping node and seen from the
scene, or from an object (a Texture Coordinate's *Object*). One seen from an object that
stands off the origin takes that object's turn alone, by drivers: a sky seen from there
would slide. It is read back by the same nodes, whoever made them. One of one color shows no
turn: what its dome sits on is a link of its own (``NodeUtils.MAYA_PARENT_PROP``).
"""

import math
import os
from typing import Any, Callable, Dict, List, Mapping, NamedTuple, Optional, Tuple

import numpy as np
import pythontk as ptk

from blendertk.core_utils._core_utils import CoreUtils
from blendertk.env_utils.ma_file._replays import Replays
from blendertk.node_utils._node_utils import NodeUtils
from blendertk.rig_utils._rig_utils import RigUtils


class _Seen(NamedTuple):
    """What a World's image is seen through: ``v = turn @ (seat's own axes) @ direction``."""

    turn: Any  # a 3 x 3, in what it is seen from
    about: Optional[float]  # its angle about its pole alone, in degrees, where it is that
    seat: Any  # what it is seen from: ``(the object, its bone or "")``
    slides: bool  # whether where that object stands moves it


class Skies:
    """Reads and makes the World that lights a scene."""

    #: A World as Blender makes it, which another application's own dark stands for.
    FRESH = (0.0505, 1.0)
    #: A dome's settings that a World's ray visibility holds: on, or off at 0.
    RAYS = {"camera": "camera", "transmission": "transmission", "aiDiffuse": "diffuse", "aiSpecular": "glossy", "aiVolume": "scatter"}
    #: The level and stops a World's strength was set by (``LightUtils.set_world_hdri``).
    INTENSITY, EXPOSURE = "btk_hdri_intensity", "btk_hdri_exposure"

    # ------------------------------------------------------------------ the World read
    @staticmethod
    def _linked(socket: Any) -> Any:
        """The node that feeds *socket*, reroutes passed by."""
        while socket is not None and socket.is_linked:
            node = socket.links[0].from_node
            if node.type != "REROUTE":
                return node
            socket = node.inputs[0]
        return None

    @classmethod
    def _nodes(cls, world: Any) -> Tuple[Any, Any]:
        """``(the Background, the Environment Texture)`` *world* is lit by, each ``None``
        where it has none.

        Raises:
            ValueError: It is worked out by nodes no sky dome holds.
        """
        tree = world.node_tree
        out = next((node for node in tree.nodes if node.type == "OUTPUT_WORLD" and node.is_active_output), None) if tree else None
        ground = cls._linked(out.inputs["Surface"]) if out else None
        if ground is None:
            return None, None
        if ground.type != "BACKGROUND" or ground.inputs["Strength"].is_linked:
            raise ValueError("is mixed of nodes a sky dome does not hold")
        image = cls._linked(ground.inputs["Color"])
        if image is not None and (image.type != "TEX_ENVIRONMENT" or image.projection != "EQUIRECTANGULAR" or image.image is None):
            raise ValueError("is colored by nodes a sky dome does not hold")
        return ground, image

    @staticmethod
    def _followed(world: Any, mapping: Any) -> Any:
        """``(the object, its bone or "")`` whose own turn drives *mapping*'s, if one does
        (:meth:`_follow`)."""
        path = mapping.inputs["Rotation"].path_from_id("default_value")
        anim = world.node_tree.animation_data
        curves = [curve for curve in anim.drivers if curve.data_path == path] if anim else []
        if not curves:
            return None
        found = set()
        for curve in curves:
            driver = curve.driver
            target = driver.variables[0].targets[0] if len(driver.variables) == 1 else None
            if target is None or driver.variables[0].type != "TRANSFORMS" or target.transform_type != f"ROT_{'XYZ'[curve.array_index]}":
                found.add(None)
            else:
                found.add((target.id, target.bone_target) if target.transform_space == "WORLD_SPACE" else None)
        if len(curves) != 3 or len(found) != 1 or None in found:
            raise ValueError("is turned by drivers a sky dome does not hold")
        return found.pop()

    @classmethod
    def _seen(cls, world: Any, image: Any) -> _Seen:
        """What *world*'s *image* is seen through now.

        Raises:
            ValueError: By nodes no sky dome holds.
        """
        from mathutils import Euler

        turn, angle, node = np.eye(3), 0.0, cls._linked(image.inputs["Vector"])
        while node is not None and node.type == "MAPPING":
            moved = [*node.inputs["Location"].default_value] if node.vector_type in ("POINT", "TEXTURE") else [0.0]
            if any(node.inputs[name].is_linked for name in ("Location", "Rotation", "Scale") if name in node.inputs):
                raise ValueError("is turned by nodes a sky dome does not hold")
            if max(map(abs, moved)) > 1e-6 or max(abs(v - 1.0) for v in node.inputs["Scale"].default_value) > 1e-6:
                raise ValueError("moves or sizes its image, which a sky dome does not")
            seat = cls._followed(world, node)
            if seat is not None:
                if node.vector_type != "TEXTURE" or cls._linked(node.inputs["Vector"]) is not None and cls._linked(node.inputs["Vector"]).type != "TEX_COORD":
                    raise ValueError("is turned by drivers a sky dome does not hold")
                return _Seen(turn, angle, seat, False)
            euler, back = node.inputs["Rotation"].default_value, -1.0 if node.vector_type == "TEXTURE" else 1.0
            held = np.array(Euler(euler, "XYZ").to_matrix())
            turn = turn @ (held.T if back < 0 else held)
            angle = None if angle is None or max(abs(euler[0]), abs(euler[1])) > 1e-9 else angle + back * math.degrees(euler[2])
            node = cls._linked(node.inputs["Vector"])
        if node is None:
            return _Seen(turn, angle, None, False)
        if node.type != "TEX_COORD":
            raise ValueError("is turned by nodes a sky dome does not hold")
        by = {link.from_socket.identifier for output in node.outputs for link in output.links}
        if by == {"Object"}:
            return _Seen(turn, angle, node.object and (node.object, ""), node.object is not None)
        if by == {"Generated"}:
            return _Seen(turn, angle, None, False)
        raise ValueError("is seen by coordinates a sky dome does not have")

    @classmethod
    def is_fresh(cls, world: Any) -> bool:
        """Whether *world* is as Blender makes one: it says nothing of the scene."""
        try:
            ground, image = cls._nodes(world)
        except ValueError:
            return False
        if image is not None or ground is None or Replays.plays(world) or cls._given(world) or NodeUtils.MAYA_PARENT_PROP in world:
            return False
        color, strength = ground.inputs["Color"].default_value[:3], ground.inputs["Strength"].default_value
        return max(abs(v - cls.FRESH[0]) for v in color) < 1e-3 and abs(strength - cls.FRESH[1]) < 1e-6

    @classmethod
    def _given(cls, world: Any) -> List[str]:
        """The names of what a person, or another application, gave *world*."""
        return [name for name in sorted(NodeUtils.given_properties(world.keys())) if name not in (cls.INTENSITY, cls.EXPOSURE)]

    @classmethod
    def said(cls, world: Any, up: str, sent: Callable[[Any], Optional[str]], stands: Callable[[Any, str], Optional[str]]) -> Dict[str, Any]:
        """*world* now, as the sky dome it is (``ptk.MaLanding``'s ``sky``).

        Parameters:
            up: The file's up axis.
            sent: The file an image crosses as, or none.
            stands: What the file knows an object, or its bone, by; ``None`` for one it has
                no node for, which turns the dome itself.

        Raises:
            ValueError: No sky dome holds it (it says why).
        """
        ground, image = cls._nodes(world)
        exposure = float(world.get(cls.EXPOSURE, 0.0))
        out: Dict[str, Any] = {"name": world.name, "strength": 1.0 if ground is None else float(ground.inputs["Strength"].default_value)}
        if exposure:
            out["exposure"] = exposure
        if image is None:
            out["color"] = [float(v) for v in (world.color if ground is None else ground.inputs["Color"].default_value)[:3]]
            obj, bone = NodeUtils.maya_parent(world)
            named = stands(obj, bone) if obj is not None else None
            seen = None
            if named is not None:
                out["seat"] = named
        else:
            path = sent(image.image)
            if not path or not os.path.isfile(path):
                raise ValueError(f"reads {image.image.name}, whose file is not there")
            out["hdri"] = path
            if image.image.colorspace_settings.is_data:
                out["raw"] = True
            seen = cls._seen(world, image)
        turn, about, over = (seen.turn, seen.about, up) if seen else (None, None, up)
        if seen is not None and seen.seat is not None:
            (obj, bone), about = seen.seat, None
            named = stands(obj, bone)
            if named is not None:
                out["seat"], over = named, "z"
                turn = turn @ cls._axes(obj, bone).T
            else:
                turn = turn @ np.array(RigUtils.world_of(obj, bone).to_quaternion().to_matrix()).T
        if seen is None:
            pass  # one color, which no turn shows on
        elif about is not None and up == "y":
            out["angle"] = ptk.MaSky.about(about)
        else:
            out["turn"] = ptk.MaSky.turned(turn, over).tolist()
        rays, own = getattr(world, "cycles_visibility", None), {name: world[name] for name in cls._given(world)}
        for name, ray in cls.RAYS.items():
            on = getattr(rays, ray, True)
            if bool(own.get(name, 1.0)) != on:  # switched here since
                own[name] = float(on)
        attrs = {ptk.UsdLayers.spelled(name): value.to_list() if hasattr(value, "to_list") else value for name, value in own.items()}
        if attrs:
            out["attrs"] = attrs
        return out

    @staticmethod
    def _axes(obj: Any, bone: str) -> Any:
        """The turn *obj*, or its *bone*, stands at in its node's own axes: an object keeps
        them, a bone lies along one of its joint's (``NodeUtils.joint_turn``)."""
        return np.array(NodeUtils.joint_turn(obj.data.bones[bone]))[:3, :3] if bone else np.eye(3)

    @classmethod
    def slides(cls, world: Any) -> Any:
        """The object off the origin *world* is seen from, if any: its sky slides with it,
        which no dome does."""
        ground, image = cls._nodes(world)
        seen = cls._seen(world, image) if image is not None else None
        off = seen is not None and seen.slides and max(map(abs, seen.seat[0].matrix_world.translation)) > 1e-6
        return seen.seat[0] if off else None

    # ------------------------------------------------------------------ the World made
    @classmethod
    def land(cls, sky: "ptk.MaSky", up: str, seat: str = "", bone: str = "", offset: float = 0.0) -> Any:
        """Light the open scene with *sky*, a dome of a file whose axis *up* is up, seen
        from the object *seat*, or its *bone*, and return the World."""
        import bpy

        from blendertk.light_utils._light_utils import LightUtils

        said, scene = sky.said, bpy.context.scene
        world = bpy.data.worlds.new(said["name"])
        if world.name != said["name"]:  # the one lit by until now gives up the name
            world.rename(said["name"], mode="ALWAYS")
        scene.world = world
        ground, mapping = LightUtils.world_nodes(world, said.get("hdri"), raw=bool(said.get("raw")))
        axes = np.eye(3)
        if mapping is not None and seat:
            cls._follow(world, mapping, bpy.data.objects[seat], bone, sky.centered)
            up, axes = "z", cls._axes(bpy.data.objects[seat], bone)
        elif seat:
            NodeUtils.hang_in_maya(world, bpy.data.objects[seat], bone)

        def say(held: Mapping[str, Any]) -> None:
            ground.inputs["Strength"].default_value = float(held["strength"])
            if held.get("color") is not None:
                ground.inputs["Color"].default_value = (*held["color"][:3], 1.0)
            if held.get("exposure"):
                world[cls.EXPOSURE] = float(held["exposure"])
                world[cls.INTENSITY] = held["strength"] / ptk.LightStatement.level(1.0, held["exposure"])
            if mapping is not None:
                mapping.inputs["Rotation"].default_value = cls._euler(held, up, axes)

        say(said)
        attrs = said.get("attrs") or {}
        for name, value in attrs.items():
            world[name] = value
        rays = getattr(world, "cycles_visibility", None)
        for name, ray in cls.RAYS.items():
            if rays is not None and name in attrs and not attrs[name]:
                setattr(rays, ray, False)
        if sky.replay is not None:
            Replays.land(world, sky.replay, lambda held: say({**said, **held}), CoreUtils.bag_of, offset, but=(f'["{cls.EXPOSURE}"]', f'["{cls.INTENSITY}"]'))
        return world

    @staticmethod
    def _euler(said: Mapping[str, Any], up: str, axes: Any) -> Any:
        """How a World's Mapping turns the image of the dome *said* tells of, seen from
        something that stands at *axes* in its node (:meth:`_axes`)."""
        from mathutils import Matrix

        if said.get("angle") is not None:
            return (0.0, 0.0, math.radians(ptk.MaSky.about(said["angle"])))
        return Matrix((ptk.MaSky.seen(said["turn"], up) @ axes).tolist()).to_euler("XYZ")

    @staticmethod
    def _follow(world: Any, mapping: Any, seat: Any, bone: str, centered: bool) -> None:
        """See *world*'s image, turned by *mapping*, from *seat*, or its *bone*: by its own
        coordinates where it is an object *centered* on the origin, else by its turn alone."""
        tree = world.node_tree
        coords = mapping.inputs["Vector"].links[0].from_node
        if centered and not bone:
            coords.object = seat
            tree.links.new(coords.outputs["Object"], mapping.inputs["Vector"])
            return
        turned = tree.nodes.new("ShaderNodeMapping")
        turned.vector_type, turned.label = "TEXTURE", f"Turned with {bone or seat.name}"
        turned.location = coords.location.x, coords.location.y - 380.0
        tree.links.new(coords.outputs["Generated"], turned.inputs["Vector"])
        tree.links.new(turned.outputs["Vector"], mapping.inputs["Vector"])
        for at, curve in enumerate(RigUtils._driver_add(turned.inputs["Rotation"], "default_value")):
            driver = curve.driver
            driver.type = "AVERAGE"
            variable = driver.variables.new()
            variable.type = "TRANSFORMS"
            target = variable.targets[0]
            target.id, target.bone_target, target.transform_type = seat, bone, f"ROT_{'XYZ'[at]}"
            target.transform_space, target.rotation_mode = "WORLD_SPACE", "XYZ"
