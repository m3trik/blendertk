# !/usr/bin/python
# coding=utf-8
"""The objects of a ``.ma``, made from what the file states: no Maya, no file between.

:class:`MaMaking` makes every node ``ptk.MaNodes`` reads (objects, armatures, meshes, skins,
shape keys, plain materials, cameras, custom properties) and places nothing:
:class:`blendertk.env_utils._node_landing._NodeLanding` stands and plays them, by the rules
every format's nodes land by.

A light arrives as an Empty, which :meth:`MayaSceneImport.build_lights` makes one from its
statement, and a material as its plain colors, which the scene's own materials replace.
"""

import functools
import math
import re
from types import MappingProxyType
from typing import Any, Callable, Collection, Dict, Iterable, Iterator, List, Mapping, Optional, Sequence, Set, Tuple

import numpy as np
import pythontk as ptk

from blendertk.anim_utils._anim_utils import AnimUtils
from blendertk.core_utils._core_utils import CoreUtils
from blendertk.core_utils.units import Units
from blendertk.node_utils.properties import Properties
from blendertk.rig_utils._carried import Carried
from blendertk.env_utils.ma_file._clusters import Clusters
from blendertk.env_utils.ma_file._curves import Curves
from blendertk.env_utils.ma_file._hooks import Hooks
from blendertk.env_utils.ma_file._instances import Instances
from blendertk.env_utils.ma_file._colors import Colors
from blendertk.env_utils.ma_file._late_shapes import LateShapes
from blendertk.env_utils.ma_file._lattices import Lattices
from blendertk.env_utils.ma_file._mushes import Mushes
from blendertk.env_utils.ma_file._nonlinears import Nonlinears
from blendertk.env_utils.ma_file._nurbs_surfaces import Surfaces
from blendertk.env_utils.ma_file._own_moves import OwnMoves
from blendertk.env_utils.ma_file._shares import Shares
from blendertk.env_utils.ma_file._skin_shares import SkinShares
from blendertk.env_utils.ma_file._parented import Parented
from blendertk.env_utils.ma_file._smooths import Smooths
from blendertk.env_utils.ma_file._settings import Settings
from blendertk.env_utils.ma_file._wires import Wires
from blendertk.light_utils.light_statements import LightStatements
from blendertk.rig_utils._deform_numbers import DeformNumbers
from blendertk.rig_utils._node_switches import NodeSwitches
from blendertk.node_utils._node_utils import NodeUtils
from blendertk.rig_utils._rig_utils import RigUtils
from blendertk.rig_utils._shape_weights import ShapeWeights
from blendertk.rig_utils._stand_ins import StandIns


class MaMaking:
    """Makes the objects of one Maya scene."""

    #: The armature of the joints at the scene's root, which no node of the file is.
    ROOT, ROOT_NAME = -1, "Armature"
    #: What that armature stands for (``NodeUtils.MAYA_NODE_TYPE_PROP``): Maya's world, the
    #: node every root of a scene hangs under; so does one a node that draws holds
    #: (:attr:`held`), which stands for no node either. A statement of the scene
    #: (``MaStating``) hangs what hangs under it where it hangs itself.
    WORLD = NodeUtils.MAYA_WORLD

    #: What a rig part's bone is drawn by: the object holding its curves, named as Rigify
    #: names a bone's shape, in a collection of the armature's kept out of the view layer.
    SHAPE, SHAPES = "WGT-{}", "WGTS_{}"
    #: The shapes a transform may draw and still land as a rig's part: a bone draws no
    #: other (a mesh, a light, a camera stays an object).
    PART_SHAPES = frozenset({"nurbsCurve", "locator"})
    #: How near a color stands to one of a byte's 255 steps and is it, in steps: what single
    #: precision leaves of one that went through the file.
    BYTE_STEP = 1e-3

    def __init__(
        self,
        nodes: Any,
        *,
        properties: bool = True,
        scale: float = 1.0,
        triangulate: bool = False,
        rigged: Sequence[Collection[str]] = (),
        taken: Collection[int] = (),
        faults: Optional["ptk.Containment"] = None,
    ):
        """
        Parameters:
            nodes: The scene's ``ptk.MaNodes``.
            properties: Keep the properties a person gave the nodes.
            scale: What a centimeter is in the scene's units.
            triangulate: Cut each face into triangles.
            rigged: Each rig to land as one armature's parts, as the paths of the nodes
                its records read or drive (``ptk.MaReading.rigs``, its ``carried`` ones):
                each such transform is a bone (:meth:`_part`) of the armature that stands
                for the node holding the rig's joints and parts.
            taken: The nodes the rig's records took in, by their ids in the file
                (``ptk.MaReading.taken_in``): what stands for one is what its record is
                built as, by a later step (:meth:`became`).
            faults: Holds a fault to the node it is met at, of a caller that makes the scene
                again without it (:meth:`land`).
        """
        self.faults = faults or ptk.Containment(strict=True)
        self.nodes, self.values, self.properties, self.scale = nodes, nodes.values, properties, scale
        self.taken = frozenset(taken)
        self.rigs = [frozenset(rig) for rig in rigged]
        self.rigged = frozenset().union(*self.rigs)
        self.triangulate = triangulate
        #: The object, and the ``(armature, bone name)``, made of each node.
        self.objects: Dict[int, Any] = {}
        self.bones: Dict[int, Tuple[Any, str]] = {}
        #: ``{an armature's place in :attr:`objects`: the node it hangs under}``, of each that
        #: stands for no node, as that one draws something (:meth:`_skeletons`).
        self.held: Dict[int, int] = {}
        #: What each weight of a deformer plays: the key blocks made of a blend shape target,
        #: each with its share of the weight (``None``: all of it), or, of a modifier's
        #: setting, ``(the object that wears it, its path)`` with ``(times, plus)``, and of where
        #: a point stands, ``(its data, its path, the axis)`` with those.
        self.shapes: Dict[int, List[Tuple[Any, Optional[Callable]]]] = {}
        self.lattices, self.nonlinears, self.clusters, self.hooks = Lattices(nodes), Nonlinears(nodes), Clusters(nodes), Hooks(nodes)
        self.late, self.surfaces = LateShapes(nodes), Surfaces()
        self.mushes, self.wires, self.skin_shares = Mushes(nodes, self.late), Wires(nodes, self.late), SkinShares(nodes, self.late)
        #: The nodes that end an armature for their size, each with those of its children the next
        #: one starts at (:meth:`_skews`).
        self._skewed: Dict[int, List[int]] = {}
        self._worn: Dict[int, Any] = {}  # {a skinned mesh's node: its armature}
        #: ``{a skinned mesh's node: the node whose armature it is worn in}``, of each that joints of other
        #: armatures move too, or alone (:meth:`_gather`).
        self._wears: Dict[int, int] = {}
        self._stand_ins: Dict[Any, Dict[int, str]] = {}  # {an armature: {a joint of another: the bone that stands in for it there (``StandIns``)}}
        self._over: Dict[int, List[int]] = {}  # (:meth:`_above`)
        self._unmoved: Dict[str, List[str]] = {}  # {the name of a lattice that is a mesh here: what of the file's moves none of its points}
        self._switched: List[Tuple[List[Any], Any]] = []  # [(modifiers, the deformer they are, which is off or plays whether it is)]
        self._shapes: Dict[int, Any] = {}  # the object each bone made of a node that draws is drawn by (:meth:`_drawn_by`)
        self._drawn_bones: List[Tuple[Any, str]] = []  # the bones drawn by curves of their nodes' own (:meth:`_turn_shapes`)
        self._meshes: Dict[Any, Any] = {}
        self._unsorted: Dict[Any, List[int]] = {}  # {a mesh: which each of its points is, in the order it had}
        self._materials: Dict[int, Any] = {}
        self._own_slots: Dict[int, List[Any]] = {}  # the materials of each node that wears others on one mesh
        self._defaults: Dict[int, bool] = {}  # each shader: Maya's default as Maya makes it
        self._grouped: Dict[str, Any] = {}  # {what a set is called (``MaNodes.called``): the grouping made of it} (:meth:`_sets`)
        #: The nodes a grouping hides (a display layer's, a set's switches): none hides itself.
        self.grouped_hidden: Set[int] = set()
        #: The nodes a hidden layer holds that a grouping that shows holds too: Blender shows
        #: what any of its groupings shows, so each is hidden itself, as the layer hides it.
        self.layer_hidden: Set[int] = set()
        #: ``[(a grouping made, {its switch: on})]``: set once every object stands
        #: (:meth:`switch_groups`), as what Blender leaves out it never places.
        self._switching: List[Tuple[Any, Dict[str, bool]]] = []
        #: ``[(a node of the file, point(link))]``: each link to a node that became nothing
        #: here, and what points it once a later step says what that node became (:meth:`_link`).
        self.owed: List[Tuple[Any, Callable[[Any], None]]] = []

    # ------------------------------------------------------------------ the whole
    @classmethod
    def land(
        cls,
        nodes: Any,
        *,
        properties: bool = True,
        align_bones: bool = False,
        triangulate: bool = False,
        made: Optional[Dict[str, Tuple[str, str]]] = None,
        logger: Any = None,
        rigged: Sequence[Collection[str]] = (),
        owed: Optional[List[Tuple[Any, Callable[[Any], None]]]] = None,
        taken: Collection[int] = (),
        rests: Optional[List[Tuple[Any, Dict[str, Any]]]] = None,
        solves: Optional[List[Callable[..., None]]] = None,
        parked: Optional[Dict[str, Dict[str, Any]]] = None,
        layers: Optional[List[Callable[[], Mapping[Any, Mapping[Tuple[str, int], List[Any]]]]]] = None,
        resting: Optional[List[Any]] = None,
        shaders: Optional[Dict[str, Tuple[Any, str]]] = None,
        turns: Optional[List[Callable[[], List[Tuple[Any, str, str, Dict[Any, Any]]]]]] = None,
        clips: Optional[Dict[str, Dict[Any, Any]]] = None,
        tops: Optional[List[str]] = None,
        lights: Optional[List[Callable[[Mapping[int, Any]], None]]] = None,
        limits: Optional[List[Callable[[], None]]] = None,
    ) -> List[Any]:
        """Make the objects of *nodes* in the open scene, at the frame rate they are told in,
        each where the file has it and moving as it does. A fault nobody foresaw costs what it
        was met at (``ptk.Containment``): the scene is made again without that.

        Parameters:
            nodes: The scene's ``ptk.MaNodes``.
            properties: Keep the properties a person gave the nodes.
            align_bones: Point each bone at its children.
            triangulate: Cut each face into triangles.
            made: Takes what was made of each node, by the node's path:
                ``(the object's name, its bone's name or "")``.
            rigged: Each rig to land as one armature's parts, as the paths of the nodes
                its records read or drive (``ptk.MaReading.rigs``, its ``carried`` ones),
                which land as bones (:meth:`_part`).
            owed: Takes each link to a node that became no object here (a shader, a
                constraint, a math node), as ``(that node of the file, point(link))``:
                the step that makes something of the node calls ``point`` with the link
                to it (``NodeUtils.link_to``). Without it such a link is left out.
            taken: The nodes the rig's records took in, by their ids in the file
                (``ptk.MaReading.taken_in``): a link to one follows what its record is
                built as (*owed*), never the object made of the node (an IK handle's,
                which its record may fold away).
            rests: Takes each object and bone a constraint holds, with its own channels at
                the node's own beneath it (``_NodeLanding.rests``): the step that builds the
                constraint gives them (``ScenePlaces.hold_rests``). It lands where it stands.
            solves: Takes what keys nodes, by their paths, and numbers, by the parts of the rig
                they are, as the rig plays them (``_NodeLanding.solves``): what a rig plays lands
                standing, and the step that builds it calls this for all whose record did not stay.
            parked: Takes the keys of each clip *nodes* parks beside what plays
                (``ptk.MaNodes.parked``): ``{its take: {object's name: an action}}``, which
                plays nothing. Key Stash's to keep (``KeyStash.park``), or to remove.
            layers: Takes what tells what the scene's animation layers give each channel, by
                the object or data that plays it (``_NodeLanding.layers``): what lands is what
                they play together, until the last step layers it (:meth:`layer`), asking then,
                as what a rig left to the bake plays is no longer its layers' (*solves*).
            resting: Takes the data of each armature the file leaves in *Rest Position*, which
                lands posed, for what later steps measure of it, and is the last one's to put
                at rest (:meth:`rest`). Without it each is at rest here.
            shaders: Takes the plain material made of each shader, by the shader's name in the
                file: ``(the material, the name it was given)``, which Blender numbers where
                another has it.
            turns: Takes what tells each object and bone another app keys by no angles
                (``_NodeLanding.turned``): it lands by its angles, which a rig is built on, until
                a step after that asks and turns it (:meth:`turn`). Without it each is turned here.
            clips: Takes the keys of each clip *nodes* keeps beside what plays
                (``ptk.MaNodes.clips``): ``{its take: {data-block: an action}}``, which plays
                nothing (``LandedClips``).
            lights: Takes what gives each light what its shape holds, as each other object's data
                was given it here (:meth:`_own`, :meth:`_play_data`): the step that builds the
                lights on their Empties calls it with them, ``{their nodes: each}``.
            limits: Takes what holds each node within its limits as it plays in the end
                (``_NodeLanding.hold``), for the step after the last that keys one.
                Without it that is done here.

        Returns:
            The objects made."""
        import bpy

        from blendertk.env_utils._node_landing import _NodeLanding

        held, faults = set(bpy.data.user_map()), ptk.Containment(logger)
        outs = [out for out in (made, owed, rests, solves, parked, layers, resting, shaders, turns, clips, tops, lights, limits) if out is not None]

        def undo() -> None:  # whole, or nothing of it
            bpy.data.batch_remove([data for data in bpy.data.user_map() if data not in held])
            for out in outs:
                out.clear()

        landed = faults.whole(lambda: cls._land(nodes, properties, align_bones, triangulate, made, logger, rigged, owed, taken, rests, solves, parked, layers, resting, shaders, turns, clips, tops, faults, lights, limits), undo)
        _NodeLanding.keep_time(nodes.fps, nodes.own_fps, logger)  # what is the scene's own changes once all of it is here
        return landed

    @staticmethod
    def _mute(actions: Mapping[Any, Any], nodes: Any, logger: Any) -> None:
        """Lay the curves of *actions*, the take that is muted (``ptk.MaNodes.muted``), muted
        beside what plays each data-block, whose channel stands where it stood. One Blender
        plays with others (a joint's, whose bone counts along other axes) stays behind."""
        import bpy

        left = {}
        for held, action in actions.items():
            for curve in CoreUtils._slot_fcurves(action):
                playing = CoreUtils.bag_of(held, nodes.TAKE).fcurves
                if playing.find(curve.data_path, index=curve.array_index) is not None:
                    left[f"{held.name}: {curve.data_path}"] = "keys"
                    continue
                made = playing.new(curve.data_path, index=curve.array_index, group_name=curve.group.name if curve.group else "")
                AnimUtils.set_key_curves(dict(zip([made], AnimUtils.get_key_curves([curve]))))
                made.mute = True
            bpy.data.actions.remove(action)
        if left and logger is not None:
            logger.warning(ptk.MaUnread.told(left, "channel lands", "channels land", "without its muted keys"))

    @staticmethod
    def _parked(actions: Mapping[Any, Any], logger: Any) -> Dict[str, Any]:
        """The *actions* of one take by the names of the objects they move; what moves another
        data-block (a bone's hide flag, on its armature) has no place in a Key Stash, and goes."""
        import bpy

        kept = {held.name: action for held, action in actions.items() if isinstance(held, bpy.types.Object)}
        for held, action in actions.items():
            if not isinstance(held, bpy.types.Object):
                bpy.data.actions.remove(action)
                if logger is not None:
                    logger.warning(f"Key Stash: parked keys that hide a bone of {held.name!r} stay behind: a clip holds an object's.")
        return kept

    @classmethod
    def _land(cls, nodes, properties, align_bones, triangulate, made, logger, rigged=(), owed=None, taken=(), rests=None, solves=None, parked=None, layers=None, resting=None, shaders=None, turns=None, clips=None, tops=None, faults=None, lights=None, limits=None) -> List[Any]:
        from blendertk.env_utils._node_landing import _NodeLanding
        from blendertk.node_utils.data_nodes import DataNodes

        making = cls(nodes, properties=properties, scale=Units.convert(1.0, "cm", "internal"), triangulate=triangulate, rigged=rigged, taken=taken, faults=faults)
        created, takes = making.make(), nodes.takes()
        at_rest = [obj.data for obj in created if obj.type == "ARMATURE" and obj.data.pose_position == "REST"]
        for data in at_rest:
            data.pose_position = "POSE"
        if made is not None:
            tree = nodes.nodes
            made.update((tree[uid].path, (obj.name, "")) for uid, obj in making.objects.items() if uid in tree)
            made.update((tree[uid].path, (arm.name, bone)) for uid, (arm, bone) in making.bones.items())
        if shaders is not None:
            by_uid = nodes.scene.nodes
            shaders.update((by_uid[uid].name, (material, ptk.MaText.given(by_uid[uid]))) for uid, material in making._materials.items())
        if owed is not None:
            owed.extend(making.owed)
        landing = _NodeLanding(nodes, making.objects, making.bones, making.shapes, align_bones=align_bones, logger=logger, held=making.held, faults=faults)
        held = lambda uid: uid in making._worn and nodes.posed(uid)  # noqa: E731 - where it was bound holds its shear
        carried = {obj: nodes.carried(uid) for uid, obj in making.objects.items() if uid in nodes.nodes and uid not in making.bones and not held(uid)}
        for obj, values in carried.items():
            if values:
                Carried.apply(obj, values, SkinShares.past(obj))  # keyed by its name with the rest (``play_channels``)
        landing.stand(takes, [uid for uid in nodes.nodes if nodes.switched(uid)])
        for arm, joints in making._stand_ins.items():
            StandIns.stand(arm, {name: (*landing.bones[uid], landing.joint_in(uid, arm)) for uid, name in joints.items()})
        making._tell_pivots(landing)
        for uid in nodes.twice:
            if uid in making._worn:
                OwnMoves.stand(making.objects[uid], landing.bound_in(uid, making._worn[uid]), *landing.counted_in(uid), laid_on=ptk.MaSmooth.laid_on(nodes.scene, nodes.nodes[uid].shape))
        making.clusters.stand(landing)
        making.wires.stand(landing)
        making.late.stand(landing)
        if making.late.left and logger is not None:
            logger.warning(ptk.MaUnread.told(making.late.left, "mesh arrives", "meshes arrive", making.late.LEFT))
        making.hooks.stand(landing, making.bones)
        if making.clusters.left and logger is not None:
            logger.warning(ptk.MaUnread.told(making.clusters.left, "shape arrives", "shapes arrive", "without what a cluster or a soft modification moves of it"))
        if making._unmoved and logger is not None:
            logger.warning(ptk.MaUnread.told(making._unmoved, "lattice arrives", "lattices arrive", "without what only Maya works out moves of its points"))
        if making.hooks.left and logger is not None:
            logger.warning(ptk.MaUnread.told(making.hooks.left, "curve arrives", "curves arrive", f"as it stands {ptk.MaUnread.HELD_AT}, without what moves its points: no hook and no shape key of Blender's does that"))
        for obj, values in carried.items():
            if values:
                Carried.hang(obj)
        landing.play(takes)
        data = making._play_data()
        for name, uids in nodes.shared().items():
            Settings.share(name, [making.objects[uid] for uid in uids if uid in making.objects and making.objects[uid].type in ("CAMERA", "ARMATURE")])
        if properties:
            landing.keep_axes()
            landing.keep_orders()
            landing.keep_orients()
            landing.keep_bound_sizes()
            landing.keep_asides()
        making._turn_shapes()
        making._sort()
        making._draw_surfaces()
        if rests is not None:
            rests.extend(landing.rests())
        if solves is not None:
            solves += [landing.solves(), data]
        if tops is not None:
            tops.extend(landing.tops())
        DataNodes.conceal(created)
        landing.play_channels({take: landing.channels(take, properties) for take in takes}, play=takes[0] if takes else None)
        if landing.mirrors and logger is not None:
            logger.warning(ptk.MaUnread.told(landing.mirrors, "joint is", "joints are", "mirrored partway by its keys, and joints that set its size aside take that mirror here, as nothing of Blender's sets it aside"))
        sheared = landing.sheared() if logger is not None else {}
        if sheared:
            logger.warning(ptk.MaUnread.told(sheared, "joint stands", "joints stand", "without a shear of its own, and what hangs under it as if there were none: no bone of Blender's holds one"))
        leaning = landing.leaning() if logger is not None else {}
        if leaning:
            logger.warning(ptk.MaUnread.told(leaning, "joint was", "joints were", "bound turned in the uneven size of the joint over it, which it takes (segmentScaleCompensate off): a bone rests square, so what turns it bends its skin near to how Maya does, without that skew"))
        lifted = {held.name: nodes.nodes[held.named].name for held in nodes.nodes.values() if held.lifted} if logger is not None else {}
        if lifted:
            logger.warning(ptk.MaUnread.told(lifted, "joint stands", "joints stand", "free of its parent here, which is sized to nothing along an axis: a constraint holds it off that, farther in its own channels than a bone's hold, and what lean it has of that size goes"))
        if landing.paced and logger is not None:
            logger.warning(ptk.MaUnread.told(landing.paced, "object is", "objects are", "keyed in place at as many frames as it takes, to go about a pivot as nothing of Blender's does"))
        if landing.overshot and logger is not None:
            logger.warning(ptk.MaUnread.told(landing.overshot, "key stops", "keys stop", f"at {ShapeWeights.MOST:g}, the most Blender lets a shape key be, where the weight goes on"))
        if layers is not None:
            layers.append(landing.layers())
        if turns is None:
            cls.turn(landing.turned())
        else:
            turns.append(landing.turned)
        if limits is None:
            landing.hold()
            landing.still()
        else:
            limits += [landing.hold, landing.still]
        if parked is not None:
            parked.update((take, cls._parked(landing.actions.get(take, {}), logger)) for take in nodes.parked)
        if clips is not None:
            clips.update((take, landing.actions.get(take, {})) for take in nodes.clips)
        cls._mute(landing.actions.pop(nodes.MUTED, {}), nodes, logger)
        # What the screen hides for another reason than a node's own switch (a display
        # layer, a drawing override, its shapes switched off, a joint's style) is hidden alone: it hides
        # nothing it holds that shows. A switch Blender has no word for rides the object,
        # and Blender's own, given back, are set as they were.
        undrawn = {uid for uid in making.objects if uid in making.layer_hidden or uid in nodes.nodes and nodes.undrawn(uid)}
        undrawn.update(uid for uid in making.bones if uid in nodes.nodes and nodes.bare(uid))
        for uid, obj in making.objects.items():
            if uid in nodes.nodes:
                cls._switch(obj, *nodes.hides(uid), undrawn=uid in undrawn, grouped=uid in making.grouped_hidden)
        blink = {uid for uid in nodes.nodes if nodes.blinks(uid)} if properties else set()
        landing.show([uid for uid in blink if nodes.nodes[uid].light is None], undrawn, [uid for uid in making.bones if uid in nodes.nodes and nodes.restyles(uid)] if properties else ())
        landing.hang_framed()
        NodeSwitches.said_whole([(obj, "") for obj in making.objects.values()])
        making.switch_groups()
        still = Colors.land(nodes, making.objects, making.bones, making._shapes) if properties else {}
        if still and logger is not None:
            logger.warning(ptk.MaUnread.told(still, "control keeps", "controls keep", "one color here, where Maya plays it by what no driver turns into one"))
        veiled = {nodes.nodes[uid].name: nodes.veiled(uid) for uid in nodes.nodes if uid in making.objects or uid in making.bones} if properties else {}
        if any(veiled.values()) and logger is not None:
            logger.warning(ptk.MaUnread.told({name: plugs for name, plugs in veiled.items() if plugs}, "node stands", "nodes stand", f"shown or hidden as {ptk.MaUnread.HELD_AT}, where Maya plays a switch beside *Visibility*"))
        for told, one, many, what in making.layers_left() if properties and logger is not None else ():
            logger.warning(ptk.MaUnread.told(told, one, many, what))
        at_rest += [obj for obj in making.objects.values() if Parented.SAID in obj.keys()]

        def lit(built: Mapping[int, Any]) -> None:
            landing.take_places(built)
            making.objects.update(built)
            for uid, obj in built.items():
                making._contain("What its light holds of its own", uid, making._own, obj.data, uid, True)
            if solves is not None:
                solves.append(making._play_data(built))
            landing.show(blink.intersection(built), undrawn)

        if lights is not None and properties:
            lights.append(lit)
        if resting is None:
            cls.rest(at_rest)
        else:
            resting.extend(at_rest)
        return created

    @staticmethod
    def rests(nodes: Any) -> bool:
        """Whether the file *nodes* are of leaves an armature in *Rest Position*, or a mesh
        its parenting bends (:class:`Parented`)."""
        name, at_rest = Settings.AT_REST
        return any(Parented.SAID in placed.node.added or name in placed.node.added and nodes.told(placed.node, name) == at_rest for placed in nodes.nodes.values())

    @staticmethod
    def rest(held: Iterable[Any]) -> None:
        """Leave each of *held* (:meth:`land`'s *resting*) that a later step did not take away
        as the file has it: an armature in *Rest Position*, a mesh bent by its parenting."""
        for data in held:
            try:
                if hasattr(data, "pose_position"):
                    data.pose_position = "REST"
                else:
                    Parented.land(data)
            except ReferenceError:
                continue

    @staticmethod
    def turn(turns: Iterable[Tuple[Any, str, str, Mapping[Any, Any]]]) -> None:
        """Turn each object and bone of *turns* (``_NodeLanding.turned``) by the rotation mode the app
        that wrote the file turns it by, its keys that mode's, in place of the angles it landed
        by. One whose angles a driver plays or reads keeps them, and so does one whose keys no
        four curves of its mode play. What holds it by angles in its mode's order
        (``AUTO``) is told that order."""
        from bpy_extras import anim_utils

        turns = list(turns)
        by_angles = MaMaking._driven_angles() if turns else set()
        for obj, name, mode, fours in turns:
            try:
                target = obj.pose.bones[name] if name else obj
                root = target.path_from_id("location").rpartition("location")[0]
            except (ReferenceError, KeyError):  # a later step put something else in its place
                continue
            keyed = {}  # {the keys of an action on this turn: the four in their place}
            for action, four in fours.items():
                try:
                    bag = anim_utils.action_get_channelbag_for_slot(action, action.slots[0])
                except ReferenceError:  # or took it away
                    continue
                held = [curve for curve in bag.fcurves if curve.data_path in (f"{root}rotation_euler", f"{root}rotation_quaternion")]
                if held:
                    keyed[action] = bag, held, four
            path = NodeUtils.TURNED_BY.get(mode)
            if (obj, f"{root}rotation_euler") in by_angles or path and any(four is None for _bag, _held, four in keyed.values()):
                continue
            was, own = (held if len(held) == 3 else "XYZ" for held in (target.rotation_mode, mode))
            target.rotation_mode = mode
            for con in target.constraints:
                for word in ("euler_order", "to_euler_order", "from_rotation_mode"):
                    order = getattr(con, word, None)
                    if order is not None:
                        order = was if order == "AUTO" else order
                        setattr(con, word, "AUTO" if order == own else order)
            for bag, held, four in keyed.values() if path else ():
                group = held[0].group.name if held[0].group else ""
                for curve in held:
                    bag.fcurves.remove(curve)
                AnimUtils.set_key_curves({bag.fcurves.new(root + path, index=index, group_name=group): curve for index, curve in enumerate(four)})

    @staticmethod
    def _driven_angles() -> Set[Tuple[Any, str]]:
        """``{(an object, the path of its angles or one of its bones')}`` of each a driver of the
        file plays, or reads by name."""
        found, ids = set(), CoreUtils.all_ids()
        for held in (*ids, *(tree for tree in (getattr(data, "node_tree", None) for data in ids) if tree is not None)):
            anim = getattr(held, "animation_data", None)
            for curve in anim.drivers if anim else ():
                ends = [(held, curve.data_path)] + [(target.id, target.data_path) for var in curve.driver.variables if var.type == "SINGLE_PROP" for target in var.targets]
                found.update((data, path.partition("rotation_euler")[0] + "rotation_euler") for data, path in ends if "rotation_euler" in path)
        return found

    @staticmethod
    def layer(nodes: Any, layers: Sequence[Callable[[], Mapping[Any, Mapping[Tuple[str, int], List[Any]]]]]) -> Dict[Any, Any]:
        """Play each channel of *layers* (:meth:`land`'s) through the scene's animation layers,
        in place of what they play together: a track each (``AnimLayers``). A channel a step
        since the landing keyed otherwise, or what plays no more, is left. Returns the action
        of each layer."""
        from blendertk.anim_utils.anim_layers import AnimLayers

        rows = {}
        for data, channels in [row for told in layers for row in told().items()]:
            try:
                held = CoreUtils.bag_of(data).fcurves
            except ReferenceError:  # another step put something else in its place
                continue
            rows[data] = {at: parts for at, parts in channels.items() if held.find(at[0], index=at[1])}
        return AnimLayers.stack({data: channels for data, channels in rows.items() if channels}, [layer for layer in nodes.anim_layers.held.values() if layer], ptk.MaLayers.BASE)

    @staticmethod
    def _switch(obj: Any, own: Dict[str, Any], drawn: Dict[str, Any], undrawn: bool = False, grouped: bool = False) -> None:
        """Hide *obj* as the file's switches say (``ptk.MaNodes.hides``): Blender's own as
        they were given (``ptk.MaNodes.SWITCHES``: its eye, its monitor, its camera), else in
        the viewport and renders where *undrawn* or a switch of Maya's hides it, which rides
        the object (*own*) or its data (*drawn*) by name. Where a grouping that hides holds it
        (*grouped*) and nothing of its own says it is hidden, the grouping hides it: shown."""
        given = {name: own.pop(name) for name in ptk.MaNodes.SWITCHES if name in own}
        for name, value in own.items():
            obj[name] = value
        for name, value in drawn.items():
            at = NodeSwitches.place(obj, drawn=True)
            if at is not None:
                at[2][NodeSwitches.named(at[1])] = value
        if given:
            eye, monitor, camera = (bool(given.get(name)) for name in ptk.MaNodes.SWITCHES)
            try:
                obj.hide_set(eye, view_layer=CoreUtils.active_view_layer())
            except RuntimeError:  # in no view layer: a grouping left out holds it
                pass
            for flag, hidden in zip(NodeSwitches.FLAGS, (monitor, camera)):
                if NodeSwitches.plays(obj, flag) is None:
                    setattr(obj, flag, hidden)
        elif undrawn or own or drawn:
            obj.hide_viewport = obj.hide_render = True
        elif grouped:
            if not {curve.data_path for curve in AnimUtils.get_fcurves([obj])} & {"hide_viewport", "hide_render"}:
                obj.hide_viewport = obj.hide_render = False

    def make(self) -> List[Any]:
        """Make every node, under the parent the file gives it.

        Returns:
            The objects made, the armatures first; :attr:`objects` and :attr:`bones` say
            which node each is."""
        import bpy

        tree = self.nodes.nodes
        roots = [uid for uid, node in tree.items() if node.parent not in tree]
        skeletons, bones = self._skeletons(roots)
        self.nonlinears.settle(bones)
        self.clusters.settle(bones)
        self.late.settle(bones)
        order: List[int] = []
        stack = roots[::-1]
        while stack:
            order.append(stack.pop())
            stack.extend(reversed(tree[order[-1]].children))
        parted = {uid for holder, tops in skeletons.items() if holder in bones for uid in tops}  # which start an armature of their own
        for holder, tops in skeletons.items():
            if holder != self.ROOT and (tree[holder].kind != "Null" or tree[holder].curves or self.nodes.lights(tree[holder].node)):
                self.held[self.ROOT - 1 - holder] = holder
            self.objects[self.ROOT - 1 - holder if holder in self.held.values() else holder] = self._armature(holder, tops, bones - parted, self._others(holder, skeletons))
        apart = [uid for uid in order if uid not in bones]  # what no bone stands for
        for uid in apart:
            if uid not in self.objects:
                self.objects[uid] = obj = bpy.data.objects.new(tree[uid].name, self._contain("what it draws", uid, self._data, uid))
                bpy.context.collection.objects.link(obj)
                for slot, material in zip(obj.material_slots, self._own_slots.get(uid, ())):
                    slot.link = "OBJECT"
                    slot.material = material
                self._contain("what bends or sizes it", uid, self._fit_out, obj, uid)
        for uid, first in self.nodes.shows.items():
            self._contain("what it shows of another", uid, self._show_other, uid, first)
        for key, holder in self.held.items():
            if holder in bones:
                self.objects[key].parent, self.objects[key].parent_bone = self.bones[holder]
                self.objects[key].parent_type = "BONE"
            else:
                self.objects[key].parent = self.objects[holder]
        for uid in apart:
            obj, above = self.objects[uid], self.nodes.hangs_under(uid)
            if uid in self._worn and above in tree:
                self._say_inherits(obj, self._worn[uid], uid)
            if uid in self._worn and self.nodes.posed(uid):
                obj.parent = arm = self._worn[uid]
                self._hung_apart(obj, arm, above if above in tree else self.ROOT)
            elif tree[uid].free and (above in self.bones or above in self.objects):
                self._hang_named(obj, above)
            elif above in bones:
                obj.parent, name = self.bones[above]
                obj.parent_type, obj.parent_bone = "BONE", name
            elif above in self.objects:
                obj.parent = self.objects[above]
        for uid, (arm, name) in self.bones.items():
            if uid in tree and tree[uid].free:
                self._hang_named(arm.pose.bones[name], self.nodes.hangs_under(uid))
        self.lattices.tie(self.objects, self.shapes)
        self.surfaces.tie(self.objects, self.nodes, self.shapes)
        self.nonlinears.tie(self.objects, self.shapes)
        self.clusters.tie(self.objects, self.shapes)
        self.hooks.tie(self.shapes)
        self.mushes.tie(self.shapes)
        self.wires.tie(self.objects, self.shapes)
        self.skin_shares.tie(self.shapes)
        self.late.tie(self.objects)
        for modifiers, step in (*self._switched, *self.hooks.steps()):
            DeformNumbers.switch(modifiers, step, self.nodes, self.shapes)
        holding = {obj.parent for obj in bpy.data.objects}  # asked once: Object.children goes over the whole file
        for uid in apart:  # once each holds what it holds
            self._contain("its type", uid, self._typed, self.objects[uid], uid, holding)
        if self.properties:
            for uid in order:
                arm, name = self.bones.get(uid, (None, ""))
                held = arm.pose.bones[name] if arm else self.objects[uid]
                self._contain("its properties", uid, self._own, held, uid)
                frame = self.nodes.frame(uid) if uid in tree else None
                if frame is not None:
                    held[ptk.MaNodes.WITHIN] = frame.T.ravel().tolist()
        self._maya_names()
        self._sets()
        self._layers()
        if self.properties:
            self._link(order)
        return list(self.objects.values())

    def _contain(self, what: str, uid: int, run: Callable[..., Any], *args: Any) -> Any:
        """What *run* gives of *args*: *what* of node *uid*, which a fault in it costs that node
        alone (``ptk.Containment.step``)."""
        return self.faults.step((what, uid), f"{self.nodes.nodes[uid].name}: {what} could not be made: it arrives without", run, *args)

    def _fit_out(self, obj: Any, uid: int) -> None:
        """Give *obj*, made of node *uid*, what bends what it draws, or an Empty its size."""
        node = self.nodes.nodes[uid]
        if obj.type == "MESH" and (node.kind == "Lattice" or node.shaped and uid not in self.nodes.shows):  # a cage may be one more mesh
            self._dress(obj, uid)
            if node.kind == "Lattice":  # the reading of the file tells of a mesh, not knowing what a lattice is here
                waits = ptk.MaUnread(self.nodes.scene, self.values).waits(ptk.MaDeforms(self.values, node.shape, self.nodes.mesh(uid)))
                self._unmoved.update({obj.name: [f"{step.type}: {why}" if why else step.type for step, why in waits]} if waits else {})
        elif obj.type in ("CURVE", "LATTICE") and self.nodes.bent(uid):
            self._keys(obj, uid)
            if not self._work(obj, uid):
                self.hooks.wear(obj, uid, self.lattices)
        elif obj.type == "CURVE":
            self.hooks.leave(obj, uid)
        elif obj.type == "EMPTY":
            self._sized(obj, uid)
        for shape in node.curves[:1]:  # a rig's build binds it (``RigGraphBuilder``)
            bound = self.values.source(shape, "create")
            if bound is not None and bound[0].type == "skinCluster":
                self._skin_set(obj, bound[0])

    def _show_other(self, uid: int, first: int) -> None:
        """Have the object of node *uid* show what that of node *first* does."""
        self._show_smooth(self.objects[uid], uid)
        Instances.wear(self.objects[uid], self.objects[first], self.nodes.nodes[uid].caged)

    def _maya_names(self) -> None:
        """Have each object and bone Blender named otherwise than the file (a name another
        held, one longer than it keeps) carry the name it was to have, which it returns
        under (``NodeUtils.keep_name``); and what stands for a light or a locator, the name of its
        shape, where a person gave it one (``NodeUtils.MAYA_SHAPE_PROP``)."""
        tree = self.nodes.nodes
        held = [(uid, obj) for uid, obj in self.objects.items() if uid in tree]
        held += [(uid, arm.data.bones[name]) for uid, (arm, name) in self.bones.items() if uid in tree]
        for uid, made in held:
            if made.name != tree[uid].node.name:
                NodeUtils.keep_name(made, tree[uid].name)
            shape = self.nodes.unnamed_shape(uid)
            if shape:
                owner = made if made is self.objects.get(uid) else self.bones[uid][0].pose.bones[made.name]
                owner[NodeUtils.MAYA_SHAPE_PROP] = shape

    def _sets(self) -> None:
        """Each set a person made (``MaNodes.sets``) as Blender groups the same: its bones
        in a bone collection of its name on their armature, its objects in a collection of
        its name, which becomes their one home; a set inside a set, a grouping inside its
        grouping (``MaStating`` states each as the set again)."""
        import bpy

        sets = self.nodes.sets()
        loose = {name: [self.objects[uid] for uid in uids if uid not in self.bones and uid in self.objects] for name, (uids, _held) in sets.items()}
        bones = {name: [self.bones[uid] for uid in uids if uid in self.bones] for name, (uids, _held) in sets.items()}

        def reach(name: str, seen: Tuple[str, ...] = ()) -> Tuple[bool, Set[Any]]:
            """Whether *name* groups objects, down its sets, and the armatures its bones are on."""
            objects, arms = bool(loose[name]), {arm for arm, _bone in bones[name]}
            for kid in sets[name][1]:
                if kid not in seen:
                    more, theirs = reach(kid, seen + (name,))
                    objects, arms = objects or more, arms | theirs
            return objects, arms

        reached = {name: reach(name) for name in sets}
        holders = {name: [holder for holder, (_uids, held) in sets.items() if name in held] for name in sets}
        groups: Dict[str, Any] = {}

        def group(name: str) -> Any:
            if name not in groups:
                made = groups[name] = bpy.data.collections.new(name)
                NodeUtils.keep_name(made, name)
                above = [holder for holder in holders[name] if reached[holder][0]]
                for holder in above:
                    group(holder).children.link(made)
                if not above:
                    bpy.context.collection.children.link(made)
            return groups[name]

        def bone_group(arm: Any, name: str) -> Any:
            made = arm.data.collections_all.get(name)
            if made is None:
                above = [holder for holder in holders[name] if arm in reached[holder][1]]
                made = arm.data.collections.new(name, parent=bone_group(arm, above[0]) if above else None)
            return made

        for name in sets:
            if reached[name][0]:
                self._grouped[name] = group(name)
            for arm in reached[name][1]:
                self._grouped.setdefault(name, bone_group(arm, name))
            for arm, bone in bones[name]:
                bone_group(arm, name).assign(arm.data.bones[bone])
            for obj in loose[name]:
                groups[name].objects.link(obj)
                if obj.name in bpy.context.collection.objects:
                    bpy.context.collection.objects.unlink(obj)
        for name in sets if self.properties else ():
            said, abouts = self.nodes.set_notes(name), self.nodes.set_abouts(name)
            for made in (groups.get(name), *(arm.data.collections_all.get(name) for arm in reached[name][1])):
                if made is not None:
                    self._give(made, said, abouts)
        for name, made in groups.items():
            switches = self.nodes.set_switches(name)
            if switches:
                self._switching.append((made, dict(switches)))
                self.grouped_hidden.update(uid for uid in sets[name][0] if uid in self.objects)

    #: What a display layer lands as (``NodeUtils.MAYA_NODE_TYPE_PROP``): a collection.
    LAYER = "displayLayer"

    def _layers(self) -> None:
        """Each display layer (``ptk.MaNodes.layers``) as a collection of its name marked a
        layer, linking what it draws: its switch the collection's (in the viewport and in
        renders), a reference or a template unselectable, and what else the file sets of
        it riding the collection by name. What it hides, it hides alone. The bones among it are a
        collection of their armature's, which says whose they are (``NodeUtils.MAYA_LAYER_PROP``)."""
        import bpy

        for name, (uids, said) in self.nodes.layers().items():
            made = bpy.data.collections.new(name)
            NodeUtils.keep_name(made, name)
            bpy.context.scene.collection.children.link(made)
            made[NodeUtils.MAYA_NODE_TYPE_PROP] = self.LAYER
            for attr, value in said.items():
                if attr != "visibility" and isinstance(value, (bool, int, float, str)):
                    made[attr] = int(value) if isinstance(value, float) and value.is_integer() else value
            made.hide_select = int(said.get("displayType", 0)) in (1, 2)
            hides = not said.get("visibility", True)
            if hides:
                self._switching.append((made, {"disableInViewports": True, "disableInRenders": True}))
            groups: Dict[Any, Any] = {}  # of each armature
            for uid in uids:
                if uid in self.bones:
                    arm, bone = self.bones[uid]
                    if arm not in groups:
                        groups[arm] = arm.data.collections.new(name)
                        groups[arm][NodeUtils.MAYA_LAYER_PROP], groups[arm].is_visible = made, not hides
                    groups[arm].assign(arm.data.bones[bone])
                if uid not in self.objects or uid in self.bones:
                    continue
                obj = self.objects[uid]
                made.objects.link(obj)
                if obj.name in bpy.context.collection.objects:  # its one home, as a set's
                    bpy.context.collection.objects.unlink(obj)
                if hides:
                    switched = {id(group): said for group, said in self._switching}
                    hidden = lambda group: group.hide_viewport or any(switched.get(id(group), {}).get(s) for s in ("disableInViewports", "excludeFromViewLayer"))  # noqa: E731
                    shown_too = [group for group in obj.users_collection if group is not made and not hidden(group)]
                    (self.layer_hidden if shown_too else self.grouped_hidden).add(uid)

    def layers_left(self) -> Iterator[Tuple[Dict[str, str], str, str, str]]:
        """What the display layers lose here, as no collection has keys or a wire, each ``({a layer: its
        settings}, how one, and several, are told, what of them)`` (``ptk.MaUnread.told``): those that play and
        are no color a control is told by (``Colors.land``) stand, and what sets one but its keys is not kept."""
        color, values = (*ptk.MaColors.LAYER[:3], ptk.MaColors.RGB), self.nodes.values
        stand: Dict[str, str] = {}
        wired: Dict[str, str] = {}
        for name, (layer, plugs) in self.nodes.layer_plays().items():
            sources = {plug: [values.source(layer, part) for part in (plug, *self.nodes.scene.children_of(layer, plug)) if part in layer.sources] for plug in plugs}
            for told, those in ((stand, [plug for plug in plugs if plug not in color]), (wired, [plug for plug, held in sources.items() if any(by is not None and not values.in_time(by[0]) for by in held)])):
                if those:
                    told[name] = ", ".join(those)
        if stand:
            yield stand, "layer stands", "layers stand", f"as {ptk.MaUnread.HELD_AT}, where Maya plays what it hides or how it draws"
        if wired:
            yield wired, "layer returns", "layers return", "without what sets it in Maya, but keys: no collection is wired to a control"

    def switch_groups(self) -> None:
        """Switch each grouping made as the file says (:meth:`_group_switches`), every
        object standing where it stands first: what Blender leaves out or hides it never
        evaluates, so it keeps where it stood when it was switched."""
        import bpy

        if self._switching:
            bpy.context.view_layer.update()
        for made, switches in self._switching:
            self._group_switches(made, switches)
        self._switching = []

    @staticmethod
    def _group_switches(made: Any, switches: Mapping[str, bool]) -> None:
        """Switch the collection *made* as another app's switches given its set say
        (``ptk.MaNodes.SET_SWITCHES``): its eye and its leaving the view out (the active view
        layer's), its monitor and its camera."""
        eye, monitor, camera, exclude = (bool(switches.get(name)) for name in ptk.MaNodes.SET_SWITCHES)
        made.hide_viewport, made.hide_render = monitor, camera
        found = CoreUtils.layer_collection(made)
        if found is not None:
            found.exclude = exclude
            if not exclude:
                found.hide_viewport = eye

    def became(self, node: Any) -> Any:
        """What stands here for *node*, a node of the file: the object, or the pose bone,
        made of it (a shape is the node that draws it), or the grouping made of a set, its
        objects' collection before a bone collection. ``None`` where no one thing does: a
        node of Maya's own keeping, one a record of the rig took in (:attr:`taken`: what
        that record is built as stands for it, made by a later step)."""
        tree = self.nodes
        if node.id in self.taken:
            return None
        uid = tree.of_node.get(node.id)
        if uid is None and node.parents and not tree.scene.is_a(node, "transform"):
            uid = tree.of_node.get(node.parents[0])
        if uid in self.bones:
            arm, name = self.bones[uid]
            return arm.pose.bones[name]
        if uid in self.objects:
            return self.objects[uid]
        return self._grouped.get(tree.called(node)) if node.type == "objectSet" else None

    def _link(self, order: Sequence[int]) -> None:
        """Give each node the links it has to others (``MaNodes.links``) as Blender keeps
        one (``NodeUtils.link_to``): a property that points at what the other became
        (:meth:`became`), a group of them, each under its place, where it takes many. A
        link to what became nothing here is owed (:attr:`owed`): a later step may make
        something of that node, a material of a shader or a driver of a math node."""
        for uid in order:
            links = self.nodes.links(uid)
            arm, name = self.bones.get(uid, (None, ""))
            held = arm.pose.bones[name] if arm else self.objects.get(uid)
            if held is None:
                continue
            for attr in NodeUtils.given_properties(links):
                many, to = links[attr]
                if arm and not many and any(Settings.point(held, attr, self.became(node)) for node in to.values()):
                    continue
                things = {str(place): (node, self.became(node)) for place, node in to.items()}
                found = {place: NodeUtils.link_to(thing) for place, (_node, thing) in things.items() if thing is not None}
                if attr == Curves.SURFACE and getattr(held, "type", "") == "CURVES" and found:
                    held.data.surface = found["0"]  # what its strands grow from
                elif many:
                    held[attr] = found
                elif found:
                    held[attr] = found["0"]
                for place, (node, thing) in things.items():
                    if thing is None:
                        self.owed.append((node, self._pointing(uid, attr, place if many else None)))

    def _pointing(self, uid: int, attr: str, place: Optional[str]) -> Callable[[Any], None]:
        """What points the link *attr* of node *uid* at a thing, given the link to it
        (``NodeUtils.link_to``): under *place* of its group where it takes many, kept in
        the order of their places; the property itself where *place* is None. What holds
        the link is found by its name where a later step made another in its place (a
        light); nothing is pointed where it is gone."""

        import bpy

        arm, bone = self.bones.get(uid, (None, ""))
        owner = arm or self.objects[uid]
        named = owner.name

        def point(link: Any) -> None:
            found = owner
            try:
                found.name
            except ReferenceError:  # replaced by a later step (a light in its Empty's place)
                found = bpy.data.objects.get(named)
            held = found.pose.bones.get(bone) if found is not None and bone else found
            if held is None:
                return
            if place is None:
                held[attr] = link
                return
            group = {at: (to.to_dict() if hasattr(to, "to_dict") else to) for at, to in held.get(attr, {}).items() if to is not None}
            group[place] = link
            held[attr] = NodeUtils.by_place(group)

        return point

    def _data(self, uid: int) -> Any:
        node = self.nodes.nodes[uid]
        if node.curves:
            wires = self.nodes.wires(uid)
            return self._net(uid, wires) if len(wires) == len(node.curves) else self._curve(uid)
        if node.kind == "Lattice":
            return self._given(self.lattices.data(uid, node.name if node.shape is None else self._named(uid, node.shape)), uid)
        data = self._camera(node) if node.kind == "Camera" else self._mesh(uid) if node.shaped else self._patches(uid) if node.surfaces else None
        return self._given(data, uid)

    def _patches(self, uid: int) -> Any:
        """The surfaces node *uid* draws, which no cage draws, as the data of one Surface object,
        one for all that draw them with the same materials."""
        node = self.nodes.nodes[uid]
        worn = tuple(shape.id for shape in node.surfaces), tuple(node.material_ids)
        if worn not in self._meshes:
            held = [(surface, slot) for _shape, surface, slot in self.nodes.surfaces(uid)]
            made = [None if self._maya_default(material) else self._material(material) for material in node.material_ids]
            self._meshes[worn] = self.surfaces.make(self._named(uid, node.surfaces[0]), held, made if any(made) else ())  # as a mesh's
        return self._meshes[worn]

    def _net(self, uid: int, wires: Sequence[Tuple[Any, List[int]]]) -> Any:
        """The mesh of edges alone whose edges the curves of node *uid* are (*wires*,
        ``MaNodes.wires``), one for all that draw them."""
        import bpy

        node = self.nodes.nodes[uid]
        worn = tuple(shape.id for shape in node.curves), tuple(node.material_ids)
        if worn not in self._meshes:
            at = {point: place[:3] for curve, points in wires for point, place in zip(points, Curves.line(curve).points)}
            numbers = {point: i for i, point in enumerate(sorted(at, key=lambda point: max(point, ~point)))}
            mesh = self._meshes[worn] = bpy.data.meshes.new(self._named(uid, node.curves[0]))
            mesh.from_pydata([at[point] for point in numbers], [(numbers[a], numbers[b]) for a, b in self._ends(wires)], [])
            self._given(mesh, uid)
        return self._meshes[worn]

    @staticmethod
    def _ends(wires: Sequence[Tuple[Any, List[int]]]) -> List[Tuple[int, int]]:
        """The two points of each edge the curves *wires* run along."""
        return [ends for curve, points in wires for ends in zip(points, points[1:] + (points[:1] if Curves.line(curve).closed else []))]

    def _given(self, data: Any, uid: int) -> Any:
        """*data*, with what a person gave the shape it is made of (``MaNodes.notes``, the
        shape node *uid* draws): the way back states a data-block's own on that shape."""
        if data is not None and self.properties:
            self._contain("its shape's properties", uid, self._own, data, uid, True)
        return data

    def _named(self, uid: int, shape: Any) -> str:
        """What the data of node *uid*'s shape *shape* is named: its object's name where the
        shape has Maya's own (``<node>Shape``), as Blender names an object's data; else the
        shape's (``ptk.MaNodes.given``), which the way back gives the shape again (``MaStating``)."""
        node = self.nodes.nodes[uid]
        given = ptk.MaNodes.given(shape)
        return node.name if given in (f"{node.name}Shape", f"{node.node.name}Shape") else given

    def _curve(self, uid: int) -> Any:
        """The curves node *uid* draws as one Curve, each a spline, or as one Hair Curves
        where they are strands (:class:`~blendertk.env_utils.ma_file._curves.Curves`), one for
        all that draw them with the same materials. ``None`` where one is of a degree Blender
        has not: the node lands as an Empty."""
        node = self.nodes.nodes[uid]
        worn = tuple(shape.id for shape in node.curves), tuple(node.material_ids)
        if worn in self._meshes:
            return self._meshes[worn]
        strands = node.kind == "Strands"
        if strands:
            lines = [Curves.line(curve, True, {"radius": radii, **given}) for curve, radii, given in self.nodes.strands(uid)]
        else:
            lines = [Curves.line(curve, False, given) for curve, given in self.nodes.given_curves(uid)]
        if not lines or None in lines:
            return None
        data = (Curves.make_strands if strands else Curves.make_splines)(self._named(uid, node.curves[0]), lines)
        for material in node.material_ids:
            data.materials.append(self._material(material))
        self._given(data, uid)
        if strands:
            data.pop(Curves.ROOT, None)
            data.surface_uv_map = data.pop(Curves.SURFACE_MAP, "")
        self._meshes[worn] = data
        return data

    # ------------------------------------------------------------------ skeletons
    def _skeletons(self, roots: Sequence[int]) -> Tuple[Dict[int, List[int]], set]:
        """``({the node an armature stands for: its top bones}, every bone)``.

        An armature is the highest node a joint hangs right under (:attr:`ROOT`, for joints
        at the scene's root). All joints below it are its bones, and so is a rig's part
        (:meth:`_part`) and a group that leads to either: Blender reads a bone's own
        channels apart from where its parent puts it, an object's only with it (its whole
        placement, its parent's included), so a rig that reads a node and moves what holds
        it loops among objects. Only such a rig is told here (:attr:`rigs`): every other
        node lands as the kind it is, one shape each way. A rig whose parts stand beside its joints' node is one armature,
        standing for the lowest node that holds them all, each group between them a bone;
        one with no joints is an armature over its parts. Where a group between draws
        geometry, its parts stay objects. An armature draws nothing of a node's own, so one
        over a node that draws hangs under what that lands as (:attr:`held`). So does one under
        a group whose uneven size skews joints as no bone passes it on (:meth:`_skews`), and one
        under a joint so sized hangs on that one's bone. A mesh whose joints are bones of several, or of
        one that leaves it, is worn in the armature over them all (:meth:`_gather`)."""
        tree, bones, tops = self.nodes.nodes, set(), {}
        self._skewed = self._skews(roots)

        def stands(uid: int) -> bool:
            """Whether *uid* is no bone: it draws a mesh, a camera or a light, or is an armature of its own."""
            return not tree[uid].is_joint and bool(self.nodes.draws(uid) - self.PART_SHAPES or self._own_rig(uid))

        order, tree_tops, led = self._each_after_its_own(roots), set(roots), set()  # led: what hangs in a skeleton
        for uid in reversed(order):  # each before all under it
            over = tree[uid].parent
            holds = over in tree and over not in led and any(tree[child].is_joint for child in tree[over].children)
            if (over in led or holds or tree[uid].is_joint) and not stands(uid):
                led.add(uid)
        for uid in order:
            children = tree[uid].children
            if uid in led:
                if tree[uid].is_joint or any(child in bones for child in children) or self._part(uid):
                    bones.add(uid)
            elif any(tree[child].is_joint for child in children):
                tops[uid] = [child for child in children if child in bones]
            if tree[uid].is_joint and uid in tree_tops:
                tops.setdefault(self.ROOT, []).append(uid)
        for uid, starts in self._skewed.items():
            held = [child for child in starts if child in bones]  # one that is no bone holds its own
            if tree[uid].is_joint and held:
                tops[uid] = held
        self._gather(tree, roots, tops, bones)
        return tops, bones

    def _each_after_its_own(self, roots: Sequence[int]) -> List[int]:
        """*roots* and all under them, each after what hangs under it, those of one parent in their
        order: walked with no call inside a call, as a chain is as long as it is."""
        order, waiting = [], list(roots)
        while waiting:
            order.append(waiting.pop())
            waiting.extend(self.nodes.nodes[order[-1]].children)
        return order[::-1]

    def _gather(self, tree: Dict[int, Any], roots: Sequence[int], tops: Dict[int, List[int]], bones: set) -> None:
        """Lift each armature to the node that holds its rig's parts beside it (:meth:`_skeletons`). One
        that is no bone's to lift stays, and a mesh its joints move is worn in the armature of the node
        over all that move it (:attr:`_wears`) where those are more than its joints, or move it as it
        stands still itself."""
        above = self._above

        def barred(uid: int, common: int) -> bool:  # whether a node from it up to *common* is no bone
            chain = above(uid)
            return any(self.nodes.draws(h) - self.PART_SHAPES or self._own_rig(h) or h in self._skewed for h in chain[: chain.index(common)] if h in tree)

        by_path = {node.path: uid for uid, node in tree.items()}
        gathered = [(None, held) for rig in self.rigs for held in self._beneath([by_path[path] for path in rig if path in by_path])]
        gathered += [(uid, [uid, *self._joints_of(uid)]) for uid in self.nodes.skins]  # a skin no record tells of is a rig too
        for skin, uids in gathered:
            parts = [uid for uid in uids if uid not in bones and self._part(uid)]
            holders = {self._holder(above(uid), tops) for uid in uids if tree[uid].is_joint}
            holders.discard(None)
            pulled = [uid for uid in uids if self.nodes.posed(uid) and self._pulled(uid, holders)]
            # Blender evens a point's weights over each armature alone, so one skin's joints are one's.
            split = skin is not None and len(holders) > 1
            if not (parts or pulled or split) or not (holders or parts):
                continue
            own = [above(uid) for uid in [*holders, *parts]]
            # With no joints' node to stand for it, the armature is a node over every part.
            reach = own if holders else [chain[1:] for chain in own]
            chains = reach + [above(uid)[1:] for uid in pulled]  # a mesh is no bone, nor is a group that only holds it
            common = next(h for h in chains[0] if all(h in chain for chain in chains[1:]))
            stay = {holder for holder in holders if barred(holder, common)}
            if any(barred(uid, common) for uid in parts) or stay and not (split or skin is not None and self._leaves(skin, stay)):
                continue  # none of these is a bone, as above
            if stay:
                self._wears[skin] = common
                holders -= stay
                if not (holders - {common} or parts):
                    continue
            for holder in holders - {common}:  # each now a group of the one armature
                del tops[holder]
            bones |= {h for uid in [*holders, *parts] for h in above(uid)[: above(uid).index(common)]}
            kids = roots if common == self.ROOT else tree[common].children
            tops[common] = [uid for uid in kids if uid in bones]
        for skin, place in self._wears.items():
            if place in bones and place not in tops:  # a bone of the armature over it
                self._wears[skin] = self._holder(above(place), tops)
            tops.setdefault(self._wears[skin], [])

    def _above(self, uid: int) -> List[int]:
        """*uid* and the nodes over it, lowest first, the scene's root last: each node's
        walked once, and read, never changed, by every rig and skin that asks."""
        if uid not in self._over:
            out, at = [], uid
            while at in self.nodes.nodes:
                out.append(at)
                at = self.nodes.nodes[at].parent
            self._over[uid] = out + [self.ROOT]
        return self._over[uid]

    def _armature_of(self, place: int) -> Any:
        """The armature that stands for node *place*."""
        return self.objects.get(self.ROOT - 1 - place) or self.objects[place]

    def _place_of(self, arm: Any) -> int:
        """The node the armature *arm* stands for."""
        place = next(key for key, made in self.objects.items() if made is arm)
        return self.held.get(place, place)

    def _hang_named(self, held: Any, above: int) -> None:
        """Name node *above* on *held*, the object or pose bone of a node that takes nothing of
        what it hangs under, which nothing here does: it stands at the root, that node named
        (``NodeUtils.MAYA_PARENT_PROP``)."""
        NodeUtils.hang_in_maya(held, *self.bones.get(above, (self.objects.get(above), "")))

    def _say_inherits(self, obj: Any, arm: Any, uid: int) -> None:
        """Say whether the skinned mesh *obj* (node *uid*) takes what it hangs under in the file,
        bound to *arm*, where one made here would do so otherwise (``ScenePlaces._seat``): it
        would not where its armature hangs there too, by the group that holds nothing but such
        meshes where one does (``NodeUtils.MAYA_INHERITS_PROP``)."""
        tree, rides, hung = self.nodes.nodes, self.nodes.rides, self.nodes.hangs_under

        def over(at: int) -> List[int]:  # each node over it, up to one that stands by itself
            out = []
            while hung(at) in tree and not (tree[at].free and out):
                at = hung(at)
                out.append(at)
            return out

        place, line = self._place_of(arm), over(uid)
        kept = {place, *(over(place) if place in tree and not tree[place].free else ())}
        carried, takes = not kept.isdisjoint(line), not any(map(rides, (uid, *line)))
        grouped = line[0] not in kept and all(kid in self._worn for kid in tree[line[0]].children)
        if takes == carried or rides(uid) and grouped:
            obj[NodeUtils.MAYA_INHERITS_PROP] = takes

    def _hung_apart(self, obj: Any, arm: Any, above: int) -> None:
        """Name where the skinned mesh *obj*, hung on its armature *arm* as Blender's modifier
        needs, hangs in the file (node *above*), where *arm* stands for another node there
        (``NodeUtils.MAYA_PARENT_PROP``, Maya's root ``NodeUtils.MAYA_ROOT``)."""
        if self._place_of(arm) == above:
            return
        if above == self.ROOT:
            obj[NodeUtils.MAYA_PARENT_PROP] = NodeUtils.MAYA_ROOT
            return
        NodeUtils.hang_in_maya(obj, *self.bones.get(above, (self.objects.get(above), "")))

    def _joints_of(self, uid: int) -> List[int]:
        """The joints the skinned mesh of node *uid* is bound to."""
        skin = self.nodes.skinned.get(self.nodes.nodes[uid].geometry_id)
        found = (self.nodes.of_node.get(joint.id) for _index, joint in sorted(skin.joints.items())) if skin is not None else ()
        return [joint for joint in found if joint is not None]

    def _between(self, uid: int, holder: int) -> List[int]:
        """The nodes over the joints *holder* holds, it too, that are not over the skinned mesh *uid*:
        none where the mesh hangs under what holds its joints."""
        over, chain = self._above(uid)[1:], self._above(holder)
        return chain[: chain.index(next(h for h in chain if h in over))]

    def _leaves(self, uid: int, holders: Iterable[int]) -> bool:
        """Whether one of *holders* goes from where the skinned mesh *uid* stands: a joint is over it, which is
        there to move, or a node something plays."""
        nodes, keyed = self.nodes, [self.nodes.curves(take) for take in self.nodes.takes()]
        return not nodes.rides(uid) and any(
            nodes.nodes[h].is_joint or any(prop in curves.get(h, {}) or prop in nodes.played_by_rig(h) for curves in keyed for prop in nodes.MOVES)
            for holder in holders for h in self._between(uid, holder)
        )  # fmt: skip

    def _pulled(self, uid: int, holders: Collection[int]) -> bool:
        """Whether a node over the skeleton that skinned mesh *uid* is bound to, and not over
        the mesh, moves that skeleton against it: one that is keyed or a rig moves, or that has moved since
        the skin was bound (``PlacedNodes.bound``) as the mesh has not. Maya's joints carry
        what moves them into the skin; Blender's modifier takes an armature object's own
        motion out of a mesh that is not hung on it. So such a node is a bone, of an
        armature that stands over it and the mesh both, and the mesh keeps its place. One
        that takes nothing of what it hangs under (``PlacedNodes.rides``) is moved by its
        joints alone, as one that hangs on their armature is."""
        nodes = self.nodes
        if nodes.rides(uid):
            return False
        if self._leaves(uid, holders):
            return True
        since = nodes.world(uid) @ np.linalg.inv(nodes.skins[uid])
        for holder in holders:
            if not self._between(uid, holder):
                continue
            moved = nodes.world(holder) @ np.linalg.inv(nodes.bound(holder))
            if not np.allclose(moved, since, rtol=1e-4, atol=1e-4 * max(1.0, float(np.abs(since[:3, 3]).max()))):
                return True
        return False

    def _own_rig(self, uid: int) -> bool:
        """Whether the file says node *uid* is an armature by itself (``Settings.POSED``), wherever
        it hangs; or it is one for its size (:meth:`_skews`)."""
        node = self.nodes.nodes[uid]
        return not node.is_joint and (Settings.POSED[0] in node.node.added or uid in self._skewed)

    def _skews(self, roots: Sequence[int]) -> Dict[int, List[int]]:
        """The groups over joints, and the joints over others that take their size, whose own size was
        uneven when their skeleton was bound; and those that have or play one over a chain an IK turns, or
        over joints that set a sized parent's size aside; with no other such node between. Each with
        the children an armature starts at under it: those of a joint that take its size, any other
        staying its bone's.
        A joint that turns under one is skewed in Maya. A bone takes that of the bone over it
        whole, but not the size that one was bound at, which no rest holds and no pose has;
        Blender's solver works in its armature's space, where such a chain bends
        another way; and a bone that takes none of its parent's size loses the skew with it. An
        object takes what it hangs in whole, so the armature that stands for such a group, or
        hangs on such a joint's bone, is right inside, turned by a key or by a hand.
        Whatever a skin does: one of joints on both sides is worn in the armature over them (:meth:`_gather`)."""
        nodes, tree, scale = self.nodes, self.nodes.nodes, self.nodes.MOVES[2]
        keyed, found = [nodes.curves(take) for take in nodes.takes()], {}

        def sized(uid: int) -> bool:
            played = any(not c.holds() for curves in keyed for c in ((curves.get(uid) or {}).get(scale) or {}).values())
            return played or nodes.sizes(uid) or not np.allclose(nodes.setting(uid, scale), 1.0, atol=1e-4)

        def skewed(uid: int) -> bool:
            """Whether joint *uid* is one no bone stands right under a size that has come since."""
            above = tree[uid].parent
            return nodes.chained(uid) or tree[uid].keeps_size and above in tree and tree[above].is_joint and sized(above)

        def uneven(uid: int) -> bool:
            sizes = [nodes.setting(uid, scale)[None], nodes.sizes_seen(uid)]
            for curves in keyed:
                moves = {scale: (curves.get(uid) or {}).get(scale) or {}}
                if moves[scale]:
                    sizes.append(nodes.sampled(uid, moves, np.unique(np.concatenate([c.times for c in moves[scale].values()])))[scale])
            sizes = np.abs(np.concatenate(sizes))
            return bool((np.ptp(sizes, axis=1) > 1e-6 * sizes.max(axis=1)).any())

        led: Dict[int, set] = {}  # the joints each is or leads to, but for those a node found leads to
        for uid in self._each_after_its_own(roots):
            below = {child: led.pop(child, set()) for child in tree[uid].children}
            if tree[uid].is_joint and not nodes.chained(uid):  # a chain is one armature's
                takes = [child for child, joints in below.items() if joints and not tree[child].keeps_size]
                then = bool(takes) and nodes.bound_uneven(uid)
                starts = takes if then else [child for child in takes if any(map(skewed, below[child]))]
                if starts and (then or uneven(uid)):  # last: a rig's sizes are looked at for it
                    found[uid] = starts
                    for start in starts:
                        del below[start]
            joints = next(iter(below.values())) if len(below) == 1 else set().union(*below.values())
            if tree[uid].is_joint:
                joints.add(uid)
            elif joints and (nodes.bound_uneven(uid) or any(map(skewed, joints)) and uneven(uid)):
                found[uid], joints = list(tree[uid].children), set()
            led[uid] = joints
        return found

    def _beneath(self, uids: Sequence[int]) -> List[List[int]]:
        """*uids*, the nodes of one rig: those under each group of :attr:`_skewed` apart, each such
        group with what it hangs beside."""
        cells: Dict[int, List[int]] = {}
        for uid in uids:
            cells.setdefault(self._holder(self._above(uid), self._skewed), []).append(uid)
        return list(cells.values())

    @staticmethod
    def _holder(chain: Sequence[int], holds: Mapping[int, Sequence[int]]) -> Optional[int]:
        """The nearest node over the first of *chain*, a node and those over it, that *holds* the
        child the way there goes through: what else hangs beside such a child is not held."""
        return next((over for child, over in zip(chain, chain[1:]) if child in holds.get(over, ())), None)

    def _part(self, uid: int) -> bool:
        """Whether node *uid* is a rig's part: a transform the rig's records read or drive
        (:attr:`rigged`) that draws nothing a bone cannot (:attr:`PART_SHAPES`)."""
        node = self.nodes.nodes[uid]
        if node.is_joint or node.path not in self.rigged or node.kind not in ("Null", "Curve") or self.nodes.node_type(uid) == ptk.MaManyShapes.KIND:
            return False
        return self.nodes.draws(uid) <= self.PART_SHAPES

    def _stands_for(self, uid: int) -> Optional[str]:
        """The Maya node type a bone of node *uid* stands for, where it is no joint: what
        it returns as (``NodeUtils.MAYA_NODE_TYPE_PROP``)."""
        node = self.nodes.nodes[uid]
        typed = self.nodes.node_type(uid)
        if node.is_joint:
            return typed  # None for a joint, its own type for another kind of one (a HumanIK control)
        if typed not in (None, "group", "locator"):
            return typed  # a transform of another type (a HumanIK effector)
        return "locator" if self.nodes.draws(uid) == {"locator"} else "transform"

    def _drawn_by(self, arm: Any, made: Dict[int, str]) -> None:
        """Mark each bone of *arm* that stands for a transform, and draw a curve's bone by
        its curves, a joint that has some too: an object of them (:attr:`SHAPE`) in the armature's collection of
        shapes (:attr:`SHAPES`), kept out of the view layer, as a Blender rig keeps its
        bones' shapes. The bone rests in the transform's own frame, so the curves draw in
        it as they are. A group's bone is hidden with what the file does not show
        (``_conceal``): Maya draws nothing for a group. None of them deforms: a skin is
        bound to joints, as a Blender rig's is to its deform bones."""
        import bpy

        tree, shapes = self.nodes.nodes, None
        for uid, name in made.items():
            stands = self._stands_for(uid)
            if stands is not None:  # a joint of another type is still a joint: its type said, nothing more
                arm.data.bones[name][NodeUtils.MAYA_NODE_TYPE_PROP] = stands
            if not tree[uid].is_joint:
                if stands is None:
                    continue
                arm.data.bones[name].use_deform = False
            data = self._curve(uid) if tree[uid].curves and not self._shaped(uid) else None
            if data is None:
                continue
            if shapes is None:
                shapes = bpy.data.collections.new(self.SHAPES.format(arm.name))
                bpy.context.collection.children.link(shapes)
                for layer in bpy.context.scene.view_layers:  # as Rigify keeps its widgets
                    CoreUtils.layer_collection(shapes, layer).exclude = True
            shape = bpy.data.objects.new(self.SHAPE.format(name), data)
            shapes.objects.link(shape)
            self._shapes[uid] = shape
            shape[NodeUtils.MAYA_NODE_TYPE_PROP] = "nurbsCurve"  # no node of the file of its own
            self._drawn_bones.append((arm, name))
            pose = arm.pose.bones[name]
            pose.custom_shape, pose.use_custom_shape_bone_size = shape, False

    def _shaped(self, uid: int) -> bool:
        """Whether node *uid*, a joint, says which node of the file its curves show
        (``Settings.POINTERS``): that object is its bone's shape (:meth:`_link`)."""
        said = self.nodes.links(uid).get("customShape") if self.properties and self.nodes.nodes[uid].is_joint else None
        return bool(said) and any(self.nodes.of_node.get(node.id) in self.nodes.nodes for node in said[1].values())

    def _turn_shapes(self) -> None:
        """Turn and size each shape made of a node's own curves as its bone stands to that node,
        once the bones say how (``NodeUtils.joint_turn``, ``NodeUtils.bound_size``): it draws
        where the node draws them, mirrored where that is."""
        from mathutils import Matrix

        for arm, name in self._drawn_bones:
            pose, bone = arm.pose.bones[name], arm.data.bones[name]
            if not NodeUtils.is_transform_bone(bone):
                for path in Settings.WORN:
                    pose.property_unset(path)
                pose.use_custom_shape_bone_size = False
                pose.custom_shape_rotation_euler = Matrix(NodeUtils.joint_turn(bone)).transposed().to_euler()
            if NodeUtils.bound_size(bone) != (1.0, 1.0, 1.0):
                pose.custom_shape_scale_xyz = NodeUtils.bound_size(bone)

    def _others(self, holder: int, skeletons: Mapping[int, List[int]]) -> List[int]:
        """The joints of other armatures that move a mesh worn in that of node *holder* (:attr:`_wears`)."""
        joints = dict.fromkeys(joint for uid, place in self._wears.items() if place == holder for joint in self._joints_of(uid))
        return [joint for joint in joints if self._holder(self._above(joint), skeletons) != holder]

    def _armature(self, holder: int, tops: List[int], bones: set, others: Sequence[int] = ()) -> Any:
        import bpy

        tree = self.nodes.nodes
        name = self.ROOT_NAME if holder == self.ROOT else f"{tree[holder].name}{self.ROOT_NAME if holder in self.held.values() else ''}"
        obj = bpy.data.objects.new(name, bpy.data.armatures.new(name))
        bpy.context.collection.objects.link(obj)
        if holder == self.ROOT or holder in self.held.values():
            obj[NodeUtils.MAYA_NODE_TYPE_PROP] = self.WORLD
        elif self.nodes.node_type(holder) == "locator":  # HumanIK's reference: a locator its skeleton hangs under
            obj[NodeUtils.MAYA_NODE_TYPE_PROP] = "locator"
        elif holder in self._skewed and Settings.POSED[0] not in tree[holder].node.added:  # a group, an armature by its size alone
            obj[NodeUtils.MAYA_NODE_TYPE_PROP] = "transform"
        made: Dict[int, str] = {}
        with RigUtils._active_mode(obj, "EDIT"):
            edit = obj.data.edit_bones
            stack = [(uid, None) for uid in reversed(tops)]
            while stack:
                uid, above = stack.pop()
                bone = edit.new(tree[uid].name)
                bone.tail = (0.0, 1.0, 0.0)  # a bone of no length is dropped
                bone.parent = above
                made[uid] = bone.name
                stack.extend((child, bone) for child in reversed(tree[uid].children) if child in bones)
            for uid in others:
                bone = obj.data.edit_bones.new(tree[uid].name)
                bone.tail = (0.0, 1.0, 0.0)
                self._stand_ins.setdefault(obj, {})[uid] = bone.name
        self.bones.update({uid: (obj, name) for uid, name in made.items()})
        self._drawn_by(obj, made)
        return obj

    # ------------------------------------------------------------------ meshes
    def _mesh(self, uid: int) -> Any:
        """The mesh node *uid* draws, one for all that wear it: one that wears it with other
        materials than the first has them in its own slots (:attr:`_own_slots`), one that
        has them on other faces a mesh of its own."""
        import bpy

        node = self.nodes.nodes[uid]
        own, faces = node.geometry_id, tuple(sorted(node.faces.items()))
        worn = own, tuple(node.material_ids), faces
        if worn in self._meshes:
            return self._meshes[worn]
        # Maya's default shader as Maya makes it is Blender's own default, no material:
        # an empty slot, and none where the mesh wears nothing else (the write's reverse).
        made = [None if self._maya_default(material) else self._material(material) for material in node.material_ids]
        slots = made if any(made) else []
        alike = own, len(slots), faces
        if slots and alike in self._meshes:
            self._own_slots[uid] = slots
            return self._meshes[alike]
        if own in self._meshes and not self.triangulate:
            mesh = self._meshes[own].copy()
            mesh.materials.clear()
            if self._meshes[own] in self._unsorted:
                self._unsorted[mesh] = self._unsorted[self._meshes[own]]
        else:
            mesh = self._meshes[own] = bpy.data.meshes.new(self._named(uid, node.shape))
            self._shape(mesh, self.nodes.mesh(uid))
            used = mesh.uv_layers.get(str(self.values.get(node.shape, "currentUVSet") or ""))
            if used is not None:  # the one being edited there, as here
                mesh.uv_layers.active = used
            self._loose(mesh, self.nodes.wires(uid), self.nodes.unjoined(uid))
        self._meshes[worn] = self._meshes[alike] = mesh
        for material in slots:
            mesh.materials.append(material)
        if len(mesh.polygons):
            faces = np.zeros(len(mesh.polygons), "i4")
            for face, which in node.faces.items():
                if face < len(faces) and which < len(node.material_ids):
                    faces[face] = which
            mesh.polygons.foreach_set("material_index", faces)
            if self.triangulate:
                self.cut(mesh)
        return mesh

    def _loose(self, mesh: Any, wires: Sequence[Tuple[Any, List[int]]], unjoined: Mapping[int, Sequence[float]]) -> None:
        """Give *mesh* the edges the curves *wires* are of it (``MaNodes.wires``), and the
        points only they have or nothing does (*unjoined*, ``MaNodes.unjoined``), last until all
        that counts its points has (:meth:`_sort`)."""
        own, first, edges = dict(unjoined), len(mesh.vertices), len(mesh.edges)
        for curve, points in wires:
            own.update({point: place[:3] for point, place in zip(points, Curves.line(curve).points) if point < 0})
        loose = [ends for ends in self._ends(wires) if max(ends) < first]
        if not loose and not own:
            return
        at = {point: first + i for i, point in enumerate(sorted(own, reverse=True))}
        kept = [number for number in range(first + len(at)) if ~number not in own][:first]
        if at and kept[-1] > first - 1:
            self._unsorted[mesh] = kept + [~point for point in at]
        mesh.vertices.add(len(at))
        mesh.edges.add(len(loose))
        for point, i in at.items():
            mesh.vertices[i].co = own[point]
        for i, ends in enumerate(loose, edges):
            mesh.edges[i].vertices = [at.get(point, point) for point in ends]
        mesh.update(calc_edges_loose=True)

    def _draw_surfaces(self) -> None:
        """Have each cage of a surface draw it (``Surfaces.dress``), after all that bends its points and
        all that counts them."""
        for uid, node in self.nodes.nodes.items():
            if node.caged and uid in self.objects:
                self._contain("the surface it draws", uid, self.surfaces.dress, self.objects[uid], self.nodes.mesh(uid).surface)
        self.surfaces.clear()

    def _sort(self) -> None:
        """Put the points of each mesh :meth:`_loose` added some to in the order they had."""
        import bmesh

        for mesh, numbers in self._unsorted.items():
            held = bmesh.new()
            try:
                held.from_mesh(mesh)
                for point, number in zip(held.verts, numbers):
                    point.index = number
                held.verts.sort()
                held.to_mesh(mesh)
            finally:
                held.free()

    @staticmethod
    def cut(mesh: Any) -> None:
        """Cut the faces of *mesh* into triangles, each corner's normal as it was."""
        import bmesh

        rows = np.empty(len(mesh.loops) * 3, "f4")
        mesh.corner_normals.foreach_get("vector", rows)
        mesh.attributes.new("uncut_normal", "FLOAT_VECTOR", "CORNER").data.foreach_set("vector", rows)
        cut = bmesh.new()
        try:
            cut.from_mesh(mesh)
            bmesh.ops.triangulate(cut, faces=cut.faces[:])
            cut.to_mesh(mesh)
        finally:
            cut.free()
        rows = np.empty(len(mesh.loops) * 3, "f4")
        held = mesh.attributes["uncut_normal"]
        held.data.foreach_get("vector", rows)
        mesh.attributes.remove(held)
        mesh.normals_split_custom_set(rows.reshape(-1, 3))

    def _shape(self, mesh: Any, held: Any) -> None:
        """Give *mesh* the points, faces and layers of *held*, a ``ptk.MaMesh``."""
        mesh.vertices.add(len(held.points))
        mesh.vertices.foreach_set("co", np.asarray([p[:3] for p in held.points], "f4").ravel())
        if not held.faces:
            return
        counts = np.array([len(loop) for loop in held.faces], "i4")
        mesh.loops.add(int(counts.sum()))
        mesh.loops.foreach_set("vertex_index", np.concatenate(held.faces).astype("i4"))
        mesh.polygons.add(len(counts))
        mesh.polygons.foreach_set("loop_start", np.cumsum(counts, dtype="i4") - counts)
        mesh.update(calc_edges=True)
        if held.turned is not None:  # which start a corner on from where Maya starts them: Blender parts one from its first to its third
            mesh.attributes.new(ptk.MaSurface.SPLIT, "BOOLEAN", "FACE").data.foreach_set("value", np.isin(np.arange(len(counts)), held.turned))
        hard = np.array([edge[2] for edge in held.edges], bool)
        if hard.any():
            sides = np.empty(len(mesh.loops), "i4")
            mesh.loops.foreach_get("edge_index", sides)
            sharp = np.zeros(len(mesh.edges), bool)
            sharp[sides] = hard[np.concatenate(held.face_edges)]
            mesh.attributes.new("sharp_edge", "BOOLEAN", "EDGE").data.foreach_set("value", sharp)
        if held.edge_creases:
            sides = np.empty(len(mesh.loops), "i4")
            mesh.loops.foreach_get("edge_index", sides)
            made = {int(edge): int(side) for edge, side in zip(np.concatenate(held.face_edges), sides)}
            creases = mesh.attributes.new("crease_edge", "FLOAT", "EDGE").data
            for edge, level in held.edge_creases.items():
                if edge in made:
                    creases[made[edge]].value = ptk.MaSmooth.share(level)
        if held.point_creases:
            creases = mesh.attributes.new("crease_vert", "FLOAT", "POINT").data
            for point, level in held.point_creases.items():
                if point < len(creases):
                    creases[point].value = ptk.MaSmooth.share(level)
        for name, points, loops in held.uv_sets:
            layer = mesh.uv_layers.new(name=name, do_init=False)
            placed, left = self._corners(points, loops, counts, self.UNPLACED)
            layer.uv.foreach_set("vector", placed)
            self._mark_unmapped(mesh, layer.name, left)
        for name, points, loops in held.color_sets:
            painted, left = self._corners(points, loops, counts, self.UNPAINTED)
            painted = np.asarray(painted, "f8")
            steps = painted * 255.0  # Maya's are floats: a byte holds those that stand on its steps, and no other
            whole = painted.size == 0 or painted.min() >= 0.0 and painted.max() <= 1.0 and np.abs(steps - np.round(steps)).max() < self.BYTE_STEP
            layer = mesh.color_attributes.new(name=name, type="BYTE_COLOR" if whole else "FLOAT_COLOR", domain="CORNER")
            if whole:
                layer.data.foreach_set("color_srgb", painted.ravel())
            else:
                values, at = np.unique(painted.reshape(-1, 4), axis=0, return_inverse=True)
                linear = np.array([ptk.Color.linear_from_srgb(value) for value in values.tolist()], "f4")
                layer.data.foreach_set("color", linear[at.ravel()].ravel())
            self._mark_unmapped(mesh, layer.name, left)
        if mesh.uv_layers:
            mesh.uv_layers.active_index = 0
            mesh.uv_layers[0].active_render = True
        if mesh.color_attributes:
            mesh.color_attributes.active_color_index = mesh.color_attributes.render_color_index = 0
        # Its own only where Blender would show others by itself.
        mesh.update()
        if held.surface is not None:  # a surface's cage has none: what it draws faces by itself
            return
        wanted, own = held.corner_normals().astype("f4"), np.empty(len(mesh.loops) * 3, "f4")
        mesh.corner_normals.foreach_get("vector", own)
        if np.abs(own.reshape(-1, 3) - wanted).max() > ptk.MaParts.SAME_NORMAL:
            mesh.normals_split_custom_set(wanted)

    #: Where a corner a set leaves out is, and what color, here, where each has some.
    UNPLACED, UNPAINTED = (0.0, 0.0), (1.0, 1.0, 1.0, 1.0)

    @staticmethod
    def _mark_unmapped(mesh: Any, name: str, left: Any) -> None:
        """Mark on *mesh* each corner the UV or color set *name* leaves out (``ptk.MaMesh.UNMAPPED``), where it does any."""
        if left.any():
            mesh.attributes.new(f"{name}.{ptk.MaMesh.UNMAPPED}", "BOOLEAN", "CORNER").data.foreach_set("value", left)

    @staticmethod
    def _corners(points: Sequence[Any], loops: Sequence[Any], counts: Any, bare: Tuple[float, ...]) -> Tuple[Any, Any]:
        """``(what a set's *points* give each corner, whether it leaves that out)``, *bare* there."""
        rows = np.full((len(points) + 1, len(bare)), bare, "f4")
        for i, point in enumerate(points):
            rows[i, : len(point)] = point[: len(bare)]
        which: List[int] = []
        for loop, count in zip(loops, counts):
            which += loop if loop and len(loop) == count else [-1] * count
        return rows[which].ravel(), np.array(which, "i8") < 0

    # ------------------------------------------------------------------ what moves a mesh
    def _dress(self, obj: Any, uid: int) -> None:
        """Give *obj* its mesh's shape keys, then what else deforms it, in the file's order:
        each lattice (``Lattices.wear``), each bend, twist and the like
        (``Nonlinears.wear``), each cluster or soft modification (``Clusters.wear``), delta mush
        (``Mushes.wear``) and wire (``Wires.wear``), what no shape key gives (``LateShapes.wear``), and its skin (:meth:`_bind`),
        between the two that have it move with its object too where Maya's does (``OwnMoves``),
        and the two that give it an envelope of its own (``SkinShares``);
        and last what shows it smooth (:meth:`_show_smooth`)."""
        blocks = self._keys(obj, uid)
        self.late.hold(obj, uid)
        mesh = self.nodes.mesh(uid)
        for step in mesh.order:
            worn = len(obj.modifiers)
            if step is mesh.skin:
                self._bind(obj, uid, self.nodes.skinned.get(self.nodes.nodes[uid].geometry_id))
            elif step.type == "ffd":
                self.lattices.wear(obj, step, uid)
            elif step.type == "nonLinear":
                self.nonlinears.wear(obj, step, uid)
            elif step.type in ptk.MaCluster.KINDS:
                self.clusters.wear(obj, step, uid)
            elif step.type == "deltaMush":
                self.mushes.wear(obj, step, uid)
            elif step.type == "wire":
                self.wires.wear(obj, step, uid)
            else:
                self.late.wear(obj, step, uid, blocks)
            self._switches(obj, step, worn)
        self._show_smooth(obj, uid)

    def _switches(self, obj: Any, step: Any, worn: int) -> None:
        """Note the modifiers *obj* wears past its first *worn* as the deformer *step*, whose node state
        says whether they work (``DeformNumbers.switch``). A blend shape's mutes its shape keys
        (:meth:`_keys`)."""
        made = list(obj.modifiers)[worn:]
        if made and step.type != "blendShape" and (ptk.MaDeforms.off(self.values, step) or self.values.source(step, ptk.MaDeformNumbers.STATE) is not None):
            self._switched.append((made, step))

    def _work(self, obj: Any, uid: int) -> bool:
        """Give *obj*, which node *uid* draws, what bends a curve as it does a mesh
        (``ptk.MaDeforms.worked``); whether anything does."""
        found = ptk.MaDeforms(self.values, self.nodes.nodes[uid].curves[0], self.nodes.mesh(uid)).worked() if obj.type == "CURVE" else None
        for step, held in found or ():
            worn = len(obj.modifiers)
            (self.wires if step.type == "wire" else self.clusters).bend(obj, step, uid, held)
            self._switches(obj, step, worn)
        return bool(found)

    def _show_smooth(self, obj: Any, uid: int) -> None:
        """Show the cage *obj* draws as smooth as Maya's preview does (``Smooths``); one already
        cut into triangles is no cage."""
        how = self.nodes.smooth(uid) if not self.triangulate else None
        if how is not None:
            Smooths.wear(obj, how, Smooths.takes(self.nodes.notes(uid, drawn=True)) if self.properties else {})

    def _bind(self, obj: Any, uid: int, skin: Any) -> None:
        """Bind *obj* to the bones its *skin* names: each a vertex group, an empty one where
        it weighs nothing (Blender's own Armature Deform With Empty Groups), and each a bone
        that deforms. So each group of a bone that deforms is an influence again on the way
        back (``ScenePlaces._influences``)."""
        if skin is None:
            return
        held: Dict[int, List[Tuple[int, float]]] = {}
        for point, row in ptk.MaMesh.spread(self.nodes.mesh(uid).goes, skin.weights).items():
            for index, weight in row.items():
                if weight:
                    held.setdefault(index, []).append((point, weight))
        bound: Dict[int, List[Tuple[int, float]]] = {}
        arms: List[Any] = []
        place = self._wears.get(uid)
        worn = {} if place is None else self._stand_ins.get(self._armature_of(place), {})
        for index, joint in sorted(skin.joints.items()):
            at = self.nodes.of_node.get(joint.id)
            arm, name = self.bones.get(at, (None, "")) if at not in worn else (self._armature_of(place), worn[at])
            if arm is None:
                continue
            group = obj.vertex_groups.get(name) or obj.vertex_groups.new(name=name)
            arm.data.bones[name].use_deform = True  # a transform a skin binds deforms, as a joint does
            group.lock_weight = index in skin.locked
            if index in held:
                bound[group.index] = held[index]
                if arm not in arms:
                    arms.append(arm)
        if bound:
            self._weigh(obj.data, bound)
        # It counts from its own mesh, however the file says so, where a node says the place and
        # it is ever the mesh's; from where the pair about it says, where the mesh moves too.
        own = skin.space is not None and self.nodes.posed(uid)
        share, apart = self.nodes.stack(uid).share, self.nodes.stack(uid).eased
        known = {"relativeSpaceMode": ptk.MaSkin.LOCAL if own else ptk.MaSkin.WORLD, **({"envelope": 0.0} if share != 1.0 or apart is not None else {})}
        name = self._skin_set(obj, skin.node, known)
        eased = bool(arms) and self.skin_shares.hold(obj, uid)
        if arms and skin.method > 1:  # no modifier mixes two methods: how much of each a point takes rides the mesh
            mixed = ptk.MaMesh.spread(self.nodes.mesh(uid).goes, skin.mixed)
            Shares.paint(obj, f"{name}.{skin.MIXED}", np.array([mixed.get(at, 0.0) for at in range(len(obj.data.vertices))]))
        for arm in arms:
            modifier = obj.modifiers.new(name, "ARMATURE")
            modifier.vertex_group = Shares.paint(obj, f"{name}.envelope", np.full(len(obj.data.vertices), share))
            modifier.object, modifier.use_deform_preserve_volume = arm, skin.method == 1
            self._worn.setdefault(uid, arm)
        if arms and uid in self.nodes.twice:
            OwnMoves.wear(obj)
        if eased:
            self.skin_shares.wear(obj, uid)

    def _skin_set(self, obj: Any, skin: Any, known: Optional[Mapping[str, Any]] = None) -> str:
        """What the modifier of the ``skinCluster`` *skin* on *obj* is called: as the skin,
        where a person named it; one Maya named itself takes Blender's own. What the skin has
        set only Maya has a word for (``ptk.MaSkin.settings``) rides *obj*, a modifier holding
        no property of its own, under that name (``tubeSkin.maxInfluences``); *known*: those
        whose value here is another than the file's (none where it is no more than unset)."""
        said = skin.name.rpartition("|")[2]
        name = "Armature" if re.fullmatch(r"skinCluster\d*", said) else said
        said = {**ptk.MaSkin.settings(self.values, skin), **(known or {})}
        for setting, value in said.items():
            if value or setting not in (known or ()):
                obj[f"{name}.{setting}"] = value
        return name

    def _sized(self, obj: Any, uid: int) -> None:
        """Draw the Empty *obj* as the app that wrote the file does where it says so
        (``ptk.MaNodes.look``), and as large as node *uid*'s locator. Maya draws a locator's arms
        its ``localScale`` long each way, told in centimeters as every length is; Blender draws
        a Plain Axes Empty's its display size long, in its object's frame, which counts them
        too: one number is the other, and each default (1) the other's. What of a locator
        one size does not tell (``ptk.MaNodes.locator``) rides the Empty by name. Curves no Blender spline holds (:meth:`_curve`)
        draw a ball as far as their points reach."""
        if self.nodes.nodes[uid].curves:
            reach = max((math.dist(point[:3], (0.0, 0.0, 0.0)) for _name, curve in self.nodes.splines(uid) for point in curve.points), default=0.0)
            if reach > 0.0:
                obj.empty_display_type, obj.empty_display_size = "SPHERE", reach
            return
        size, beside = self.nodes.locator(uid)
        if size is not None:
            obj.empty_display_size = size
        for name, value in beside.items():
            obj[name] = value
        kinds = obj.bl_rna.properties["empty_display_type"].enum_items
        kind = self.nodes.look(uid).get(ptk.MaNodes.LOOK[0])
        if isinstance(kind, str) and kind in kinds:
            obj.empty_display_type = kind

    def _typed(self, obj: Any, uid: int, holding: Collection[Any]) -> None:
        """Say on *obj* that it is a shape of what it hangs under, where node *uid* is one
        (``ptk.MaManyShapes``); and give an Empty the Maya node type its node is (``ptk.MaNodes.node_type``)
        where Blender's own reading of it would be another (``NodeUtils.get_maya_node_type``,
        and the send's: a display but Plain Axes is a locator): a group that holds nothing, a
        locator that holds something. The mark stays in the ``.blend``, so the way back
        writes the node it was, and an Empty made in Blender gets none it never had. A group
        draws as Maya draws one, nothing to speak of, but where the file says how large.
        *holding* are the objects that something hangs under."""
        node_type = self.nodes.node_type(uid)
        if node_type == ptk.MaManyShapes.KIND:
            obj[NodeUtils.MAYA_NODE_TYPE_PROP] = node_type
            return
        if node_type is None or obj.type != "EMPTY":
            return
        held = "group" if obj in holding else "locator"
        looks = self.nodes.look(uid)
        kind, size = (looks.get(name) for name in ptk.MaNodes.LOOK)
        # One whose handle the file tells was read by the send alone.
        read = {held} if obj.empty_display_type == "PLAIN_AXES" else {"locator"} if kind else {held, "locator"}
        if read != {node_type}:
            NodeUtils.set_maya_node_type(obj, node_type, look=False)
        if size is not None:
            obj.empty_display_size = float(size)
        elif node_type == "group":
            obj.empty_display_size = NodeUtils.MAYA_GROUP_DISPLAY_SIZE

    @staticmethod
    def _weigh(mesh: Any, bound: Dict[int, List[Tuple[int, float]]]) -> None:
        """Write *bound*, ``{group: [(point, weight)]}``, on *mesh* at once."""
        import bmesh

        held = bmesh.new()
        try:
            held.from_mesh(mesh)
            layer = held.verts.layers.deform.verify()
            points = list(held.verts)
            for group, rows in bound.items():
                for point, weight in rows:
                    if 0 <= point < len(points):
                        points[point][layer][group] = weight
            held.to_mesh(mesh)
        finally:
            held.free()

    def _keys(self, obj: Any, uid: int) -> Dict[Tuple[int, str], List[Tuple[Any, Any]]]:
        """Every target on the mesh, or the curve, as a shape key, its value the weight, and each
        shape on the way to one as a key beside it that the value plays (``ShapeWeights.play``), each
        muted where its blend shape is switched off, as that plays. One of a blend shape apart from the
        others (``ptk.MaStack.apart``) moves nothing by itself.

        Returns:
            ``{(a blend shape's id, a weight's plug): [(a key of it, what that moves)]}``.
        """
        targets, blocks, apart = self.nodes.shapes(uid), {}, {step.id for step in self.nodes.stack(uid).apart}
        if not targets:
            return blocks
        fresh = obj.data.shape_keys is None
        curve = self.nodes.given_curves(uid)[0][0] if obj.type == "CURVE" else None
        if fresh and curve is not None:
            rest = np.array(curve.points, "f8")
        elif fresh:
            points, place = (obj.data.points, "co_deform") if obj.type == "LATTICE" else (obj.data.vertices, "co")
            rest = np.empty(len(points) * 3, "f4")
            points.foreach_get(place, rest)
        if fresh:
            obj.shape_key_add(name=self.nodes.rest_name(uid) or "Basis", from_mix=False)
        if fresh and self.nodes.shapes_name(uid):
            obj.data.shape_keys.name = self.nodes.shapes_name(uid)
        free = iter(list(obj.data.shape_keys.key_blocks)[1:])

        def key(label: str, moves: Any, at: int) -> Any:
            if not fresh:
                return next(free, None)
            block = obj.shape_key_add(name=label, from_mix=False)
            points = rest.reshape(-1, 3).copy()
            moves = self.lattices.back(uid, moves) if obj.type == "LATTICE" else moves
            rows = [point for point in moves if point < len(points) and self.nodes.targets[at][0].id not in apart]
            points[rows] += np.asarray([moves[point][:3] for point in rows], "f4").reshape(-1, 3)
            if curve is not None:
                curve.points = list(map(tuple, points.tolist()))
                Curves.set_key(block, Curves.rows(Curves.line(curve)))
                block.mute = self.nodes.shape_muted(at)
                return block
            block.data.foreach_set("co", points.ravel())
            self._held_to(obj, block, uid, at)
            return block

        names, told = {name for _at, name, _weight, _steps in targets}, {}
        for at, name, weight, steps in targets:
            own, beside = ptk.MaShapeWeights.apart(steps)
            block, fulls = key(name, own, at), [full for full, _moves in steps]
            made = blocks[self.nodes.targets[at][0].id, self.nodes.targets[at][1]] = [(block, own)]
            for full, moves in beside:
                label = self.nodes.shape_step(at, full) or f"{name}_{full * 100:g}"
                while label in names:  # a weight's, which it is to keep
                    label += "_"
                step = key(label, moves, at)
                made.append((step, moves))
                if fresh:
                    ShapeWeights.play(step, block, fulls, full)
            if fresh and self.values.source(self.nodes.targets[at][0], ptk.MaDeformNumbers.STATE) is not None and not self.nodes.shape_hidden(at):
                state = self.shapes.setdefault(self.nodes.weighed(self.nodes.targets[at][0], ptk.MaDeformNumbers.STATE), [])
                state += [((one.id_data, one.path_from_id("mute")), (-1.0, 1.0)) for one, _moves in made]  # on where that is off
            held = self.shapes.setdefault(at, [])
            if block is None or any(block == other for other, _share in held):
                continue
            given = self.nodes.shape_settings(at) if fresh else {}
            ends = tuple(given.pop(end, own) for end, own in zip(Settings.ENDS, (0.0, 1.0)))
            ShapeWeights.slide(block, *ShapeWeights.opened(weight, weight, ends))
            told[block.name] = given.pop(Settings.RELATIVE, "")
            for setting, value in given.items():
                Settings.land(block, setting, value)
            block.value = weight
            held.append((block, None))
        if any(told.values()):
            called = {word: name for name, word in ShapeWeights.words(obj.data.shape_keys).items()}
            ShapeWeights.relate(obj.data.shape_keys, {name: called.get(to, to) for name, to in told.items()})
        if fresh:
            self._told_apart(obj.data.shape_keys, targets, blocks)
        return {key: made for key, made in blocks.items() if made[0][0] is not None}

    def _told_apart(self, keys: Any, targets: Any, made: Mapping[Tuple[int, str], List[Tuple[Any, Any]]]) -> None:
        """Hold on *keys*, the block of shape keys that *targets* (``MaNodes.shapes``) were *made*, what those
        do not tell of the blend shapes they are of (``NodeUtils.MAYA_BLENDS_PROP``)."""
        held: Dict[int, Dict[str, Any]] = {}
        called: Dict[Tuple[int, str], List[str]] = {}
        for at, *_target in targets:
            blend, plug = self.nodes.targets[at]
            told = held.setdefault(blend.id, {"name": ptk.MaText.given(blend), "targets": []})
            names = called[blend.id, plug] = [block.name for block, _moves in made[blend.id, plug]]
            told["targets"] += names
            if ptk.MaDeforms.idle(self.values, blend):
                told["state"] = int(self.values.number(blend, ptk.MaDeformNumbers.STATE))
                if self.nodes.shape_hidden(at):
                    told["hidden"] = told.get("hidden", []) + names
        for uid, told in held.items():
            groups = ptk.MaBlendShape(self.values, self.nodes.scene.nodes[uid]).groups()
            if groups:
                told["groups"] = [{**group, "targets": [name for plug in group["targets"] for name in called.get((uid, plug), ())]} for group in groups]
        if len(held) > 1 or any(told.keys() & {"state", "groups"} for told in held.values()):
            if len(held) == 1 and "state" not in told:  # so a key made here is one of it too
                del told["targets"]
            keys[NodeUtils.MAYA_BLENDS_PROP] = list(held.values())

    def _held_to(self, obj: Any, block: Any, uid: int, at: int) -> None:
        """Hold the shape key *block* of *obj* to what target *at* of node *uid*'s mesh is held to:
        muted where that is hidden, and to a vertex group of its weights."""
        block.mute = self.nodes.shape_muted(at)
        name, shares = self.nodes.shape_weights(uid, at)
        if not shares:
            return
        group = obj.vertex_groups.get(name) if name else None  # another key's too
        if group is None:
            said, held = name or f"{block.name}{ptk.MaParts.MASK}", obj.data.points if obj.type == "LATTICE" else obj.data.vertices
            taken = [shares.get(i, 1.0) for i in range(len(held))]
            if obj.type == "LATTICE":
                group = obj.vertex_groups[Shares.paint(obj, said, np.array(taken))]
            else:
                group = obj.vertex_groups.new(name=said)
                self._weigh(obj.data, {group.index: [(i, w) for i, w in enumerate(taken) if w]})
        block.vertex_group = group.name

    # ------------------------------------------------------------------ the rest
    def _maya_default(self, uid: int) -> bool:
        """Whether the shader *uid* is Maya's default as Maya makes it (``ptk.MaShading.as_maya_makes``)."""
        if uid not in self._defaults:
            self._defaults[uid] = ptk.MaShading.as_maya_makes(self.nodes.scene, self.nodes.scene.nodes[uid])
        return self._defaults[uid]

    def _material(self, uid: int) -> Any:
        """A material by its own values, with no map: what a file's statement of it
        (``ptk.MaMaterials``) gives where its maps are not asked for."""
        import bpy

        if uid not in self._materials:
            node = self.nodes.scene.nodes[uid]
            material = self._materials[uid] = bpy.data.materials.new(name := ptk.MaText.given(node))
            NodeUtils.keep_name(material, name)
            self.faults.step(("material", uid), f"The material {material.name} could not be made: it arrives plain", self._shade, material, node)
        return self._materials[uid]

    def _shade(self, material: Any, node: Any) -> None:
        """Give *material* the values, and what else is its own, of the shader *node*."""
        from blendertk.mat_utils._mat_utils import MatUtils
        from blendertk.mat_utils.mat_manifest import MatManifest

        tree = MatUtils.get_node_tree(material, create=True)
        shader = next((n for n in tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
        reads = ptk.MaMaterials(ptk.MaTextScene(self.nodes.scene, self.values))
        if shader is not None:
            MatManifest.set_values(material, reads.reading(node).get("props"))
            MatManifest.show_own(material)  # before what the file says of it by name; the one built in its place is drawn as it is (``Settings.carry``)
        if self.properties:
            self._give(material, *self.nodes.shader_notes(node))
            self._give(material, Settings.as_seen(reads.seen(node)))  # set where its maps are (``Settings.carry``)

    def _camera(self, node: Any) -> Any:
        import bpy

        camera = bpy.data.cameras.new(self._named(node.uid, node.shape))
        if not (Settings.SENSOR_FIT in node.shape.added and self.values.get(node.shape, Settings.SENSOR_FIT) == "AUTO"):
            camera.sensor_fit = {"width": "HORIZONTAL", "height": "VERTICAL"}[self.nodes.film_side(node.shape)]
        self._set_lens(camera, ptk.MaCameras.lens(self.values, node.shape))
        return camera

    def _set_lens(self, camera: Any, said: Mapping[str, float]) -> None:
        """Set the camera data *camera*, its fit set, to the lens *said* (``ptk.MaCameras.lens``).
        Blender shifts it by parts of the side it is fitted to; one that fits the longer side
        of an upright image measures that by its film's width (``MaStating._lens``)."""
        number, inch = said.__getitem__, ptk.MaCameras.MILLIMETERS
        wide, high = (number(f"{side}FilmAperture") * inch for side in ("horizontal", "vertical"))
        upright = camera.sensor_fit == "AUTO" and number("filmFit") == 2
        fitted = high if upright or camera.sensor_fit == "VERTICAL" else wide
        camera.sensor_width, camera.sensor_height = (high, wide) if upright else (wide, high)
        camera.lens = number("focalLength")
        camera.shift_x, camera.shift_y = (number(f"{side}FilmOffset") * inch / (fitted or 1.0) for side in ("horizontal", "vertical"))
        camera.clip_start = number("nearClipPlane") * self.scale
        camera.clip_end = number("farClipPlane") * self.scale
        camera.dof.focus_distance = number("focusDistance") * self.scale
        camera.dof.use_dof, camera.dof.aperture_fstop = bool(number("depthOfField")), number("fStop")
        if number("orthographic"):  # how long the side it is fitted to is, in both
            camera.type, camera.ortho_scale = "ORTHO", number("orthographicWidth") * self.scale

    def _play_data(self, uids: Optional[Collection[int]] = None) -> Callable[..., None]:
        """Key what moves of what each object, or bone, draws (those of the nodes *uids*, all by
        default), whatever moves it: a camera's
        lens, and what crosses of its shape by name. What a rig alone moves stands, until what
        this returns is called with the parts of the rig that fell (``_NodeLanding.solves``)."""
        import bpy

        from blendertk.env_utils.ma_file._replays import Replays

        rules: Dict[Any, Any] = {}
        says: Dict[Any, Any] = {}
        waits: Dict[Any, Set[str]] = {}  # the parts of the rig that play each it alone does
        for uid, node in self.nodes.nodes.items() if uids is None else ((uid, self.nodes.nodes[uid]) for uid in uids):
            shape = self._shapes.get(uid) or self.objects.get(uid)
            data = getattr(shape, "data", None)
            unheld = node.locator or (node.drawn if getattr(data, "id_type", "") == "MESH" else None)  # whose switch no data holds
            if unheld is not None and self.properties and self.nodes.blinks(uid):
                rules[uid, "shown"] = [unheld], lambda unheld=unheld: self.nodes.values.number(unheld, ptk.MaNodes.SHOWN, 1.0)
                waits[uid, "shown"] = self.nodes.parts_rigged(unheld, [ptk.MaNodes.SHOWN])
            if data is None or node.drawn is None or getattr(shape, "type", "") == "ARMATURE":
                continue
            if node.kind == "Camera":
                rules[uid, "lens"] = [node.shape], lambda node=node: ptk.MaCameras.lens(self.values, node.shape)
                says[uid, "lens"] = data, lambda said, data=data: self._set_lens(data, said)
                waits[uid, "lens"] = self.nodes.parts_rigged(node.shape, node.shape.sources)
            crossing = [plug for plug in node.drawn.sources if self.nodes.crosses(node.drawn, plug) and not (unheld is node.drawn and plug == ptk.MaNodes.SHOWN)] if self.properties else []
            if crossing:
                waits[uid, "own"] = self.nodes.parts_rigged(node.drawn, crossing)
                rules[uid, "own"] = [node.drawn], lambda uid=uid, data=data: self._drawn_notes(data, uid)
                says[uid, "own"] = data, lambda said, data=data: [data.__setitem__(name, value) for name, value in ((Properties.named(data, attr), value) for attr, value in said.items()) if name]

        for name, (layer, plugs) in self.nodes.layer_plays().items() if self.properties and uids is None else ():  # a collection has no keys
            rules["layer", name] = [layer], functools.partial(Colors.layer_says, self.values, layer, name, plugs)
            says["layer", name] = bpy.context.scene, functools.partial(Colors.layer_set, bpy.context.scene)

        def play(asked: Iterable[Any]) -> None:
            for what, replay in self.nodes.replays({what: rules[what] for what in asked}).items():
                if what not in says:  # a switch no data holds
                    at = self.bones.get(what[0]) or (self.objects[what[0]], "")
                    NodeSwitches.key(at, [(frame, abs(on) >= 0.5) for frame, on in zip(replay.frames, replay.said)], CoreUtils.bag_of(at[0]), drawn=True)
                    continue
                data, say = says[what]
                if what[0] == "layer":
                    say(replay.said[0])  # which the scene has not yet
                Replays.land(data, replay, say, CoreUtils.bag_of)

        def key(paths: Optional[Iterable[str]], numbers: Iterable[str] = ()) -> None:
            fallen = [what for what, parts in waits.items() if parts and (paths is None or not parts.isdisjoint(numbers))]
            play(fallen)
            for what in fallen:
                del waits[what]

        play([what for what in rules if not waits.get(what)])
        return key

    def _tell_pivots(self, landing: Any) -> None:
        """Give what stands for each node its four pivots as they were set (``ptk.MaNodes.apart``),
        where its one point here does not tell them, or *landing* holds not how far it was moved,
        or a cluster takes shares of them (``Clusters.pivoted``).
        How far it was moved counts along what the node hangs in: before the up axis change its
        rotate axis is, where it is one (``_NodeLanding.crossed``). They count from the points as
        the file has them, and where those were moved from another node's, that is told too."""
        shared = self.clusters.pivoted()
        for uid in self.nodes.nodes if self.properties else ():
            arm, name = self.bones.get(uid) or (None, "")
            held = arm.pose.bones[name] if arm else self.objects.get(uid)
            told = self.nodes.apart(uid, moved=not landing.holds_pivot(uid), lost=uid in shared or landing.loses_pivots(uid)) if held is not None else {}
            turn = landing.crossed(uid) if told and not arm else None
            if turn is not None:
                rotate, moved = (np.array(told[attr]) for attr in ptk.MaNodes.APART[:2])
                told[ptk.MaNodes.APART[1]] = ((rotate + moved) @ turn - rotate).tolist()
            drawn = landing.drawn_from(uid) if told and not arm else None
            if drawn is not None:
                told[NodeUtils.MAYA_ORIGIN_PROP] = drawn
            for attr, value in told.items():
                held[attr] = value

    def _own(self, held: Any, uid: int, drawn: bool = False) -> None:
        """Give *held* what a person, or a tool, gave the node (``NodeUtils.given_properties``),
        or with *drawn* the shape it draws: not what its app notes on every node of its own
        accord, nor a mark of the transfer's own a statement left as an attribute. A setting
        only Maya has is one of them, by its name; one only Blender has, given the node by a
        writer, is set again (``Settings``); one of what shows a mesh smooth is that modifier's
        (:meth:`_show_smooth`), one of a light's, which a writer added, its statement's (``LightStatements``): Maya's
        own of such a name (an area light's ``normalize``, which only Maya's renderers read) is a note.
        What the locator holds that it is drawn as rides it too (``NodeUtils.locator_says``)."""
        notes = self._drawn_notes(held, uid) if drawn else self.nodes.notes(uid)
        light = self.nodes.nodes[uid].light
        taken = (LightStatements.settings(held) & set(light.added) if light is not None else Smooths.takes(notes)) if drawn else ()
        self._give(held, {name: value for name, value in notes.items() if name not in taken}, self.nodes.abouts(uid, drawn))
        locator = None if drawn else self.nodes.nodes[uid].locator
        for name, value in self.nodes.noted(locator, self.values.given(locator), but=self.nodes.MARKS).items() if locator is not None else ():
            Properties.give(held, f"{ptk.RigNode.DRAWN}.{name}", value, self.nodes.said_about(locator, name) if name in locator.added else None)

    def _drawn_notes(self, data: Any, uid: int) -> Dict[str, Any]:
        """What the shape node *uid* draws holds of its own (``ptk.MaNodes.notes``) that *data* has
        a place for: a mesh, none for its switch (``NodeSwitches.place``)."""
        return {name: value for name, value in self.nodes.notes(uid, drawn=True).items() if name != ptk.MaNodes.SHOWN or data.id_type != "MESH"}

    @staticmethod
    def _give(held: Any, notes: Mapping[str, Any], abouts: Mapping[str, Mapping[str, Any]] = MappingProxyType({})) -> None:
        """Give *held* each of *notes* (:meth:`_own`), described as *abouts* says
        (``Properties``)."""
        given = NodeUtils.given_properties(notes) | set(ptk.MaNodes.HIDES["own"])  # its color's switch, where it hides nothing
        for name, value in notes.items():
            if name in given and not Settings.land(held, name, value):
                Properties.give(held, name, value, abouts.get(name))


# -----------------------------------------------------------------------------

if __name__ == "__main__":
    pass
