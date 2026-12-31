# !/usr/bin/python
# coding=utf-8
"""The scene written as a ``.ma``: no Maya runs (``MaStating``)."""

import contextlib
import itertools
import json
import math
import os
import re
from typing import Any, Callable, Collection, Container, Dict, Iterable, Iterator, List, Mapping, Optional, Sequence, Set, Tuple

import numpy as np
import pythontk as ptk

from blendertk.anim_utils._anim_utils import AnimUtils
from blendertk.anim_utils.anim_layers import AnimLayers
from blendertk.anim_utils.deformation import Deformation
from blendertk.core_utils._core_utils import CoreUtils
from blendertk.env_utils._node_landing import _NodeLanding, _Place, _Turns
from blendertk.env_utils.ma_file._bendy import BendyBones
from blendertk.env_utils.ma_file._clips import Actions, Clips
from blendertk.env_utils.ma_file._colors import Colors
from blendertk.env_utils.ma_file._curves import Curves
from blendertk.env_utils.ma_file._instances import Instances
from blendertk.env_utils.ma_file._late_shapes import MOVES
from blendertk.env_utils.ma_file._layers import Layers
from blendertk.env_utils.ma_file._markers import Markers
from blendertk.env_utils.ma_file._meshes import Meshes
from blendertk.env_utils.ma_file._mushes import Mushed
from blendertk.env_utils.ma_file._parented import Parented
from blendertk.env_utils.ma_file._parked import Parked
from blendertk.env_utils.ma_file._places import ScenePlaces, Seen, Stated
from blendertk.env_utils.ma_file._said import SceneSaid
from blendertk.env_utils.ma_file._settings import Settings
from blendertk.env_utils.ma_file._shares import Shares
from blendertk.env_utils.ma_file._skies import Skies
from blendertk.env_utils.ma_file._skin_shares import Eased
from blendertk.env_utils.ma_file._smooths import Smooths
from blendertk.env_utils.ma_file._told_motion import Heard, ToldMotion
from blendertk.env_utils.ma_file.ma_making import MaMaking
from blendertk.node_utils._node_groups import NodeGroup
from blendertk.node_utils._node_utils import NodeUtils
from blendertk.node_utils.properties import Properties
from blendertk.rig_utils._carried import Carried
from blendertk.rig_utils._ik_reach import IkReach
from blendertk.rig_utils._node_switches import NodeSwitches
from blendertk.rig_utils._node_tail import NodeTail
from blendertk.rig_utils._own_limits import OwnLimits
from blendertk.rig_utils._rig_root import RigRoot
from blendertk.rig_utils._rig_graph_settings import SettingPlugs
from blendertk.rig_utils._rig_utils import RigUtils
from blendertk.rig_utils._shape_weights import ShapeSet, ShapeWeights
from blendertk.rig_utils.rig_graph_build import RigGraphBuilder
from blendertk.rig_utils.rig_graph_extract import RigGraphExtractor


class _MaStatingInternal(ScenePlaces):
    """What each node draws, what moves it and what it wears, as Maya's nodes."""

    #: A transform channel a rig names, as Blender's: its path and index.
    PATHS = {
        f"{kind}.{axis}": (path, index)
        for kind, path in (("translate", "location"), ("rotate", "rotation_euler"), ("scale", "scale"))
        for index, axis in enumerate("xyz")
    }
    #: How far each kind of channel is moved to see what it moves (:meth:`MaStating.held`).
    STEPS = {"location": 0.25, "rotation_euler": 0.05, "scale": 0.25}
    #: How a landing notes the *Draw Style* that draws no bone (``ptk.MaNodes.UNDRAWN``).
    NO_STYLE = "None"
    #: What else may move, of what moved, and still be the single precision the scene holds.
    IN_STEP = 1e-4
    #: How near a measured factor stands to a unit's and is that unit's: what a rest held in
    #: single precision leaves of one (a bone's axes are a unit long to a millionth, and a
    #: chain multiplies them), ten times over.
    UNIT_NEAR = 1e-5
    #: A channel's offset (the file's value less the scaled Blender one, :meth:`MaStating.held`)
    #: below this, in centimeters or degrees, is none. ``NO_PIVOT_OFFSET`` measures another
    #: thing: the parts of a pivot, of their largest.
    NO_CHANNEL_OFFSET = 1e-4

    #: What a node's place is stated as (``Stated.place``, in this order): its attribute, short
    #: name, the curve that keys it, each part's name and what it rests at.
    CHANNELS = (
        ("translate", "t", "animCurveTL", ("X", "Y", "Z"), 0.0),
        ("rotate", "r", "animCurveTA", ("X", "Y", "Z"), 0.0),
        ("scale", "s", "animCurveTU", ("X", "Y", "Z"), 1.0),
        ("shear", "sh", "animCurveTU", ("XY", "XZ", "YZ"), 0.0),
    )
    #: How far each may wander over the whole play and still be held, or sit from its rest
    #: and still be at it, in the world's centimeters, degrees and factors: what a matrix
    #: read from single precision leaves.
    HELD = (1e-3, math.degrees(1e-4), 1e-4, 1e-4)
    #: How far a point of a mesh played as shapes may land from its own, of the mesh's size.
    NEAR = 1e-4
    #: The types of object that draw nothing the file leaves out: stated by other means (a
    #: light, a lattice, the joints of an armature, a curve a skin moves), or drawing nothing.
    PLAIN = frozenset(("EMPTY", "ARMATURE", "LIGHT", "LATTICE", "CURVE"))
    #: The attributes of a mesh a file states by other means than a UV or a color set.
    KEPT = frozenset(("position", "sharp_edge", "sharp_face", "crease_edge", "crease_vert", "material_index", "custom_normal", ptk.MaSurface.SPLIT))

    def __init__(
        self,
        objects: Iterable[Any],
        span: Optional[Tuple[int, int]] = None,
        logger: Any = None,
        units: bool = True,
        triangulate: bool = False,
        materials: bool = True,
        up: str = "y",
        known: Optional[Mapping[str, str]] = None,
        sky: Optional[Callable[[Any], Optional[str]]] = None,
        parked: Any = None,
        layers: Optional[Mapping[Any, Any]] = None,
        markers: Iterable[Mapping[str, Any]] = (),
        clips: Any = None,
        faults: Optional["ptk.Containment"] = None,
    ):
        """
        Parameters:
            objects, span, units, up: As :class:`ScenePlaces`.
            logger: As ``ptk.MaLanding``.
            triangulate: Cut each face into triangles.
            materials: State what each face wears; off, all wear Maya's own.
            known: ``{the name an object is written under (``NodeUtils.sole_name``): the one
                a person knows it by}``, where a write renamed it first.
            sky: State the World that lights the scene too, as the sky dome it is, each
                image by the file this gives for it (:class:`~._skies.Skies`).
            parked: The scene's Key Stash (``KeyStash``), whose clips the file keeps in
                Maya's (:class:`~._parked.Parked`).
            layers: What each data-block's animation layers play, while it plays them as one
                (``AnimLayers.together_now``): the file's then play it (:class:`~._layers.Layers`).
            markers: The timeline's markers (:meth:`~._markers.Markers.rows`), which the
                file keeps as bookmarks.
            clips: The scene's actions (:class:`~._clips.Actions`), read before any of it was
                changed, which the file keeps by name.
            faults: What a fault costs, where the scene was stated before without it (:meth:`MaStating.state`).
        """
        self.faults = faults or ptk.Containment(logger)
        self._given = dict(objects=list(objects), span=span, logger=logger, units=units, triangulate=triangulate, materials=materials, up=up, known=known, sky=sky, parked=parked, layers=layers, markers=list(markers), clips=clips, faults=self.faults)
        super().__init__(self._given["objects"], span, units, up)
        self.bends.wires.drawn = lambda obj: self._skin_of(obj) is not None or self._drawn(obj)
        self.triangulate, self.materials = triangulate, materials
        self.logger, self.known, self.sky, self.parked, self.layers = logger, dict(known or {}), sky, parked, dict(layers or {})
        self.markers, self.clips = self._given["markers"], clips
        self.replays.faults = self.faults
        #: What reads the rest the scene says (:class:`~._said.SceneSaid`), where :meth:`MaStating.save`
        #: writes it whole: asked of what stands in the scene only through one sent.
        self.said: Any = None
        #: What else is said of the scene (:meth:`MaStating.state`), in the shape of the
        #: transfer document's sections, and what the sender states of its nodes
        #: (``ptk.MaLanding.STATEMENTS``).
        self.sections: Dict[str, Any] = {}
        self.statements: Dict[str, Any] = {}
        self._told: Optional[Dict[str, str]] = None  # what the file holds each object by
        #: What was left out, each a sentence.
        self.notices: List[str] = []
        #: ``{an object or collection: its monitor switch}``, ``{a view layer's collection:
        #: left out}``, as the person left them while the file is read (:meth:`_evaluated`).
        self._monitors: Dict[Any, bool] = {}
        self._resting: Set[Any] = set()
        self._parented: Set[Any] = set()  # the objects their parenting bends
        self._steps: Dict[Any, int] = {}  # what each curve something follows is drawn in (:meth:`_evaluated`)
        self._excludes: Dict[Any, bool] = {}
        self._homes: Dict[Any, List[Any]] = {}  # {an object: the collections that hold it} (:meth:`_held_in`)
        #: The scene being written.
        self.ma = ptk.MaText.new(linear="centimeter", angle="degree", time=ptk.MaEval.rate(CoreUtils.frame_rate(self.scene))[0])
        self.ma.single = True
        #: ``{node: its node of the file}``.
        self.made: Dict[Stated, Any] = {}
        self._made_by_id: Dict[Any, Stated] = {}  # :attr:`made` the other way, by the id of the file's node
        self._bones_under: Dict[Stated, List[Stated]] = {}  # the bones that hang under each node stated (:meth:`gather`)
        self._recorded: Set[str] = set()  # the ids of the nodes a record of the rig stated sets or reads (:meth:`gather`)
        self._parts: Optional[Collection[str]] = None  # the records of it this round builds alone (:meth:`state`)
        self._built: Optional[Collection[str]] = None  # those that stayed, once it is built
        self.kept: Any = None  # what works out where a node of the file stands
        #: ``{what draws: its shape}``: the instances of one share it.
        self._shapes: Dict[Any, Any] = {}
        self._draws: Dict[Any, Any] = {}  # {a mesh's object: what draws it, a key of :attr:`_shapes`}
        self._worn_faces: Dict[int, Any] = {}  # which of its materials each face of a shape wears
        self._surfaces: Optional[Set[Any]] = None  # the meshes a Shrinkwrap constraint lays something on
        self._groups: Dict[Any, Any] = {}  # each material's shading group
        self._looks = NodeUtils.names_home(dict.fromkeys(slot.material for obj in self.sent for slot in obj.material_slots if slot.material is not None))
        self._grouped: Dict[Any, str] = {}  # {a collection: the name the file has it by} (:meth:`_groupings`)
        self._sets_made: Dict[str, Any] = {}  # {a grouping's name: its set} (:meth:`_groupings`)
        self._built_of: Dict[str, List[Any]] = {}  # what each record took in: the nodes built of it (``ptk.MaLanding.stands``)
        #: ``{shape keys: [(a blend shape made of them, {each key's data path: its plug})]}``.
        self.targets: Dict[Any, List[Tuple[Any, Dict[str, str]]]] = {}
        self._shading = ptk.MaShading(self.ma)
        self.parts = ptk.MaParts(self.ma)
        self._bender = ptk.MaBendyBone(self.ma)
        self._playing: Dict[Any, Dict[str, Set[str]]] = {}  # what plays of each armature's pose bones (:meth:`_played`)
        self._bent_along: Dict[Stated, List[Tuple[Any, Any]]] = {}  # the places along each bone that bends (:meth:`_places_along`)
        self._bent_near: Dict[str, str] = {}  # the bones that bend near as they do here, not as they do
        self.values: Dict[Any, Any] = {}
        self._bonds: Optional[List[Tuple[Any, Set[Tuple[Any, str]]]]] = None  # what each skin is bound through, and its skeletons
        self._poses: Dict[Any, Any] = {}  # {(what a skin is bound through, its skeletons): its bind pose}
        self._curve_skins: Dict[Any, Optional[Dict[str, Any]]] = {}  # each curve's, where a skin moves it
        #: ``{what draws (:attr:`_shapes`): (each shape's way from the mesh as it stands, how much of
        #: it plays at each frame of the span)}`` of what a modifier reshapes as it plays.
        self._reshaped: Dict[Any, Tuple[Any, Any]] = {}
        self._worn_slots: Dict[int, List[Any]] = {}  # the materials of each shape that is no data's own
        self._shaded: Dict[str, str] = {}  # {an object's name: what reshapes it}, whose own normals stand still then
        self._unshared: Dict[str, List[str]] = {}  # {the name of an object whose mesh others draw too: what bends or smooths it alone, so that it states its own}
        self._hides_apart: Dict[str, str] = {}  # {an object's name: which of its two hide flags plays Maya's one}
        self._flags_played: Dict[Any, Tuple[List[bool], Tuple[bool, bool]]] = {}  # {an object: whether each is played, and hides now}
        self._undrawn: Dict[str, str] = {}  # {an object's name: what it draws, which no node of Maya's does}
        self._applied: Dict[str, List[str]] = {}  # {an object's name: the modifiers, or the type, its mesh is the result of}
        self._combed: Dict[str, List[str]] = {}  # {a hair's name: the modifiers its strands are the result of}
        self._stilled: Dict[str, List[str]] = {}  # and of one they move as the scene plays
        self._edged: Dict[Any, List[Any]] = {}  # {a bone's shape: the curves that draw it}
        self._unwired: Dict[str, List[str]] = {}  # {an object's name: the points and edges of its mesh no face has, left out}
        #: ``{a node: {a channel of the file's whose limits play: (its channel here, how far that moves it, from where)}}``.
        self._limits_from: Dict[Stated, Dict[int, Tuple[Tuple[str, int], float, float]]] = {}
        self._as_shown: Dict[str, str] = {}  # {a channel within limits stated as the scene shows it: what of it Maya would play otherwise}
        self._unkept: Dict[str, List[str]] = {}  # {an object's name: the attributes of its mesh the file has no place for}
        self.turned_aside: Set[int] = set()  # the ids of the nodes keys that play nothing turn (``Parked.rows``)
        self._limited_to: Dict[str, List[str]] = {}  # {an object's name: its Subdivision, which shows it otherwise than Maya can}
        self._unshaded: Dict[str, List[str]] = {}  # {an object's name: the modifiers that only shade what its Subdivision shows}
        self._previews: List[Tuple[Any, str, Any]] = []  # (a shape shown smooth, its object's name, how it is shown here)
        self._nears: Dict[str, List[str]] = {}  # {an object's name: what bends its mesh near to how Maya does, not the same}
        self._shaped_after: Dict[str, List[str]] = {}  # {a skinned object's name: the modifiers that shape it after its skin}
        self._row = 0  # which of the places read the scene stands at: now, or one of its frames (:meth:`_where_sized`)
        #: What of the scene's motion the file says by itself, for which no frame is played.
        self.told_motion = ToldMotion(self)

    def find(self, placed: bool = True) -> None:
        """Find every node, what each hangs under, and what the file names it
        (``Stated.leaf``). Blender numbers the second of two objects that share a name,
        and Maya keeps one name for two nodes under two parents: a numbered object has the
        bare name wherever what it hangs under holds no other of it. The names nobody
        numbered are given first, and the nodes a sent one only shows last. A bone keeps
        its number: a rig made here numbers its own (``Bone``, ``Bone.001`` down one
        chain), which no reading tells from Blender's. A name is given once under
        one parent, and never one the file holds for a node that stands nowhere (``time1``):
        the next of it is numbered here, so each is made under the name it was told by."""
        super().find(placed)
        held = {node.name for node in self.ma.nodes.values() if not self.ma.is_a(node, "dagNode")}
        below: Dict[Optional[Stated], List[Stated]] = {}
        for node in self.nodes.values():
            below.setdefault(node.above, []).append(node)
        for kin in below.values():
            taken = set(held)
            for node, bare in sorted(((node, self._bare(node)) for node in kin), key=lambda held: (bool(held[0].shown), bool(held[1]))):
                leaf = bare if bare and bare not in taken else ptk.MaText.spelled(node.name if node.obj.library is None else self._own_name(node))
                stem, count = leaf.rstrip("0123456789"), 0
                while leaf in taken:
                    leaf, count = f"{stem}{count + 1}", count + 1
                node.leaf = leaf
                taken.add(leaf)

    def _bare(self, node: Stated) -> str:
        """The name of the object *node* less the number Blender gave it, as Maya can hold
        it; the Maya name it carries, where it carries one (``NodeUtils.maya_name``); ``""``
        where Blender gave it no number, and for a bone that carries none."""
        carried = NodeUtils.maya_name(node.bone if node.bone is not None else node.obj, self._own_name(node))
        if carried and not node.shown:
            return ptk.MaText.spelled(carried)
        if node.shown or node.bone:
            return ""
        bare = CoreUtils.strip_dup_suffix(self.called(node.obj))
        return ptk.MaText.spelled(bare) if bare != node.name else ""

    def _own_name(self, node: Stated) -> str:
        """The name a person knows *node* by: a bone's, or its object's."""
        return node.name if node.bone is not None or node.shown else self.called(node.obj)

    def lands_as(self, node: Stated) -> str:
        """The name a landing gives *node*: the one it carries where the file has it by that
        (:meth:`find`), else its own."""
        own = self._own_name(node)
        carried = NodeUtils.maya_name(node.bone if node.bone is not None else node.obj, own)
        return carried if carried and node.leaf == ptk.MaText.spelled(carried) else own

    def _name(self, made: Any, name: str) -> None:
        """Have *made* be given *name* where Maya folds it, read back as given."""
        if made.name != name:
            self.ma.give(made, ptk.MaNodes.GIVEN_NAME, name)

    def _shape_names(self) -> None:
        """Give the shape of each light and locator the name a person gave it in Maya
        (``NodeUtils.MAYA_SHAPE_PROP``), where what stands for its node says one."""
        for node, made in self.made.items():
            said = (node.bone if node.bone is not None else node.obj).get(NodeUtils.MAYA_SHAPE_PROP)
            shape = next((kid for uid in made.children for kid in (self.ma.nodes[uid],) if kid.type == "locator" or self.ma.is_a(kid, "light")), None) if isinstance(said, str) and said else None
            if shape is not None:
                self.ma.rename(shape, self.ma.free_name(said, shape.type, made))
                self._name(shape, said)

    def _placed(self) -> Iterator[Tuple[Any, Any]]:
        lit = self.said is None or self.said.lit
        return (held for held in super()._placed() if lit or held[0][1].type != "LIGHT")

    @staticmethod
    def _sole(obj: Any) -> str:
        return NodeUtils.sole_name(obj)

    def called(self, obj: Any) -> str:
        """The name a person knows *obj* by: its own before the write renamed it (:attr:`known`)."""
        return self.known.get(self._sole(obj), obj.name)

    def told(self, name: str, bone: str = "") -> str:
        """What the file holds the object written as *name* by: its own name where no
        other node has it, else the shortest path that tells it apart (``second|twin``);
        a name of no object written, as given. With *bone*, that bone of the armature
        *name*, by a path that names what it hangs under at least (``rig_a|spine``; at the
        top of the file ``|spine``): the bones of two armatures share names, and none is
        spelled as an object is named.

        Asked before the file is stated too: what else is said of the scene names each
        node as the file does."""
        if self._told is None:
            if not self.nodes:
                self.find(placed=False)
            chains: Dict[Stated, Tuple[str, ...]] = {}
            for node in self._down():
                chains[node] = chains.get(node.above, ()) + (node.leaf,)
            tails: Dict[Tuple[str, ...], int] = {}
            for chain in chains.values():
                for take in range(1, len(chain) + 1):
                    tails[chain[-take:]] = tails.get(chain[-take:], 0) + 1
            self._told = {}
            for node, chain in chains.items():
                if node.shown:
                    continue
                apart = (chain[-take:] for take in range(2 if node.bone else 1, len(chain) + 1) if tails[chain[-take:]] == 1)
                self._told[(self._sole(node.obj), node.name) if node.bone else node.name] = "|".join(next(apart, ("",) + chain))
        return self._told.get((name, bone) if bone else name, bone or name)

    def gather(self) -> Tuple[List[int], Dict[Any, Any]]:
        """Find the nodes to state, and where each stands."""
        self.find()
        self.meshes.realize(dict.fromkeys(node.obj for node in self.nodes.values() if not node.bone))
        placed = dict.fromkeys((node.name, node.obj) for node in self.nodes.values() if node.shown)
        if placed and self.said is not None:
            self.said.beside(placed, self.sections, self.statements)
        stated = self._stated()
        played = self.play(stated)
        idle = {node.name for node in self.nodes.values()}
        self.nodes = {key: node for key, node in self.nodes.items() if node in stated}
        idle -= {node.name for node in self.nodes.values()}
        self._recorded = {node_id for record in self._records_of() for node_id in record.node_ids()}
        for node in self.nodes.values():
            if node.bone is not None and node.above is not None:
                self._bones_under.setdefault(node.above, []).append(node)
        shown = self.statements.get("shown") or {}
        switched = {node.name for node in self.nodes.values() if not node.bone and self._switched_off(node.obj)}
        shown = {name: state for name, state in shown.items() if name not in idle and not (state == 0 and name in switched)}
        self.statements["shown"] = {**shown, **self._unseen(), **self._played_bones()}
        self._sampled_switches(*played)
        self.kept = ptk.MaEval(self.ma)
        self.kept.frame = self.scene.frame_current_final  # as each node was read, its size keyed or not (:meth:`length`)
        self._stand()
        return played

    def _read_switches(self) -> None:
        """Read what plays whether each node shows, before the scene's switches are lifted
        (:meth:`_evaluated`): whose a flag is, others say (``NodeSwitches.alone``)."""
        kids = NodeSwitches.kids()
        flags = {obj: [NodeSwitches.plays(obj, flag) is not None for flag in NodeSwitches.FLAGS] for obj in self.sent}
        self._flags_played = {obj: (played, (obj.hide_viewport, obj.hide_render)) for obj, played in flags.items() if any(played)}
        nodes = [(obj, bone) for obj in self.sent for bone in ("", *(obj.data.bones.keys() if obj.type == "ARMATURE" else ()))]
        self._driven = {node: {kind: (block, path, hides) for kind, (block, path, hides) in NodeSwitches.played(*node, kids).items() if NodeSwitches.plays(block, path).driver is not None} for node in nodes}
        self._bones_shown = {node: state for node in nodes if node[1] for state in (NodeSwitches.state(*node, kids),) if state is not None}
        #: ``{(object, bone)}`` hidden, no group's, that hold something that shows.
        off = [(obj, bone) for obj, bone in nodes if bone and obj.pose.bones[bone].hide and obj.data.bones[bone].get(NodeUtils.MAYA_NODE_TYPE_PROP) != "group"]
        self._hidden_alone = {node for node in off if NodeSwitches.holds_shown(*node, kids)}

    def _played_bones(self) -> Dict[str, Any]:
        """``{the file's name of each bone something plays the show/hide of: its state}``
        (``NodeSwitches.state``), as what shows says of an object."""
        nodes = ((node.obj, node.name) for node in self.nodes.values() if node.bone and not node.shown)
        return {self.told(self._sole(obj), bone): self._bones_shown[obj, bone] for obj, bone in nodes if (obj, bone) in self._bones_shown}

    def _reads(self, nodes: List[Stated]) -> Dict[Any, Callable[[], Any]]:
        return {**super()._reads(nodes), **self._driven_switches(nodes)}

    def _driven_switches(self, nodes: Iterable[Stated]) -> Dict[Tuple[str, Any, str, str], Callable[[], Any]]:
        """``{("switch", object, bone, what it is): what reads whether it shows, now}`` of each switch
        of *nodes* (``NodeSwitches.played``) a driver plays and no record of the rig states:
        a baked one, which says how it plays. Flags are read off the render's, for the
        monitor's is lifted meanwhile (:meth:`_evaluated`)."""
        records = ((self.statements.get("rig") or {}).get("graph") or {}).get("records") or ()
        told = {record.get("target") for record in records if isinstance(record.get("target"), str)}
        reads: Dict[Tuple[str, Any, str, str], Callable[[], Any]] = {}
        for node in nodes:
            at = node.obj, node.name if node.bone else ""
            driven = self._driven.get(at, {}) if not node.shown else {}
            for kind, (block, path, hides) in driven.items():
                if f"{node.id}.{f'{ptk.RigNode.DRAWN}.' if kind == NodeSwitches.DRAWN else ''}{ptk.MaNodes.SHOWN}" not in told:
                    path = "hide_render" if path == "hide_viewport" else path
                    reads[("switch", *at, kind)] = lambda block=block, path=path, hides=hides: np.array([(abs(float(block.path_resolve(path))) >= 0.5) != hides], "f4")
        return reads

    def _sampled_switches(self, frames: List[int], values: Mapping[Any, Any]) -> None:
        """State each switch :meth:`_driven_switches` reads by what it showed at each of
        *frames* (*values*: now, then at each), as what keys say of it."""
        shown = self.statements["shown"]
        for (_what, obj, bone, kind), rows in ((what, rows) for what, rows in values.items() if isinstance(what, tuple) and what[0] == "switch"):
            node = self.nodes[(obj, bone) if bone else obj]
            on = [int(row[0]) for row in rows]
            keys = [[float(frame), said] for at, (frame, said) in enumerate(zip(frames, on[1:])) if not at or said != on[at]]
            name = self.told(self._sole(node.obj), node.name) if node.bone else node.name
            state = shown.get(name)
            if not keys:  # nothing moves it
                if not on[0] and state is None and kind == NodeSwitches.OWN:
                    shown[name] = 0
                continue
            said = dict(state) if isinstance(state, Mapping) else {NodeSwitches.OWN: state} if state else {}
            said[NodeSwitches.ABOVE if kind == NodeSwitches.OWN and NodeSwitches.ABOVE in said else kind] = keys
            shown[name] = said

    def _unseen(self) -> Dict[str, int]:
        """``{the file's name of each bone the rig does not show: 0}`` (``RigUtils.hide_bone``),
        as what shows says of an object. A joint's bone, a control's and a locator's says its
        switch; a group's says nothing, for it is hidden by rule: Maya draws nothing for a
        group (``_NodeLanding._conceal``). A switch keyed or driven is the keys' or the rig's,
        and may show. Maya hides a joint with all it holds, so a bone is said hidden only where
        nothing under it shows (:attr:`_hidden_alone`); else, and where a landing hid it for that,
        it is its joint's *Draw Style* (:meth:`_style`)."""
        bones = [node for node in self.nodes.values() if node.bone and not node.shown]
        said: Dict[Stated, Optional[bool]] = {}  # its own switch; None: a group's, which draws nothing
        for node in bones:
            if not (node.joint or node.owner.custom_shape is not None or node.bone.get(NodeUtils.MAYA_NODE_TYPE_PROP) == "locator"):
                said[node] = None
                continue
            block, path = RigUtils.bone_hide_slot(node.obj, node.name)
            on = node.owner.get("drawStyle") == self.NO_STYLE and node.owner.get(ptk.MaNodes.SHOWN, True)  # hidden by its style alone
            said[node] = bool(block.path_resolve(path)) and NodeSwitches.plays(block, path) is None and not on
        below: Dict[Optional[Stated], List[Stated]] = {}
        for node in bones:
            below.setdefault(node.above, []).append(node)
        whole: Dict[Stated, bool] = {}

        def unseen(node: Stated) -> bool:  # it, and every bone under it, shows nothing
            if node not in whole:
                whole[node] = said[node] is not False and all(unseen(kid) for kid in below.get(node, ()))
            return whole[node]

        def held_shows(node: Stated) -> bool:  # an object of the scene hung on a bone of it, shown
            names = set()
            todo = [node]
            while todo:
                names.add(todo[-1].name)
                todo += below.get(todo.pop(), [])
            return any(
                kid.parent_type == "BONE"
                and kid.parent_bone in names
                and not (self._monitor(kid) or kid.hide_get(view_layer=CoreUtils.active_view_layer()) or RigGraphBuilder.is_helper(kid))
                for kid in node.obj.children
            )

        # A group's bone holding bones, none of which shows, is the group switched off:
        # Maya hides a group with all it holds, and Blender each bone alone.
        return {
            self.told(self._sole(node.obj), node.name): 0
            for node in bones
            if (said[node] and (node.obj, node.name) not in self._hidden_alone or said[node] is None and unseen(node) and below.get(node) and not held_shows(node))
        }

    def _style(self, node: Stated) -> Optional[int]:
        """The *Draw Style* of the joint of *node*, a bone no shape draws, where what Blender shows of it
        says one: none of a bone hidden alone, or still hidden where a landing hid it for that; and a
        bone again of one shown since. ``None`` where the joint's own, noted or not, says it."""
        pose = node.owner
        if not node.joint or NodeSwitches.shape(node.obj, node.name) is not None:
            return None
        block, path = RigUtils.bone_hide_slot(node.obj, node.name)
        noted = pose.get("drawStyle") == self.NO_STYLE
        if not block.path_resolve(path) or NodeSwitches.plays(block, path) is not None:
            return 0 if noted else None
        return ptk.MaNodes.UNDRAWN if noted or (node.obj, node.name) in self._hidden_alone else None

    @staticmethod
    def _helps(node: Stated) -> bool:
        """Whether a rig's build made *node* for itself (``RigGraphBuilder.is_helper``): no
        node of the scene it was built from."""
        return not node.shown and RigGraphBuilder.is_helper(node.bone or node.obj)

    def _rig_stated(self) -> Optional[Mapping[str, Any]]:
        """The rig stated: the records that touch a node of the scene's own (:meth:`_helps`), and
        no other from here on, for what a record says of a node is asked before any is found. One
        whose records touch no node that stands anywhere is stated too: a material's, by the frame."""
        nodes = ((obj, bone) for obj in self.sent for bone in (None, *(obj.data.bones if obj.type == "ARMATURE" else ())))
        with RigUtils.read_once():
            made = {RigGraphExtractor.node_id(obj, bone.name if bone else "") for obj, bone in nodes if RigGraphBuilder.is_helper(bone or obj)}
        rig = ptk.RigTransfer.without(self.statements.pop("rig", None), made)
        if ((rig or {}).get("graph") or {}).get("records"):
            self.statements["rig"] = rig
        return self.statements.get("rig")

    def _stated(self) -> Set[Stated]:
        """The nodes to state: each of the scene's own, and what it hangs under, is skinned
        to and is rigged by."""
        own = {node for node in self.nodes.values() if not self._helps(node)}
        named = ptk.RigTransfer.named(self.statements.get("rig"))
        going = [*own, *(node for node in self.nodes.values() if node.id in named)]
        stated: Set[Stated] = set()
        while going:
            node = going.pop()
            if node is None or node in stated:
                continue
            stated.add(node)
            going.append(node.above)
            for arm in self._arms(node):
                moves = node.obj.vertex_groups
                going += [self.joint_of(arm, bone.name) for bone in arm.data.bones if bone.name in moves or not self._helps(self.nodes[arm, bone.name])]
        return stated

    def _stands(self, made: Any, at: Optional[int] = None) -> Any:
        """Where a node of the file stands now, as the scene plays: one stated by its own
        channels beneath a constraint (:attr:`Stated.led`) stands where that puts it, as what
        is bound under it does. One that has no size now stands where it does at the row *at* of its places, without
        one where what hangs on it begins (:attr:`ScenePlaces.begins`)."""
        node = self._made_by_id.get(made.id)
        if node is not None and node.led is None and node.bone is None and node.obj in self.sizeless:
            at = self._begins(node.obj) if at is None else at
            return node.world[at] if len(node.world) > 1 and at else self._stood_at(node.obj) @ np.linalg.inv(self.right_of(node))
        world = np.array(self.kept.world(made)).reshape(4, 4).T
        return world if node is None or node.led is None else np.linalg.inv(node.led) @ world

    def _since(self, node: Optional[Stated], at: int) -> Any:
        """What takes *node*, and all that hangs on it, from where it stands now to where it does at the row *at* of its
        places. Nothing where a constraint puts it, or where it has no size now: it is told where it stands then as it is."""
        if node is None or node.led is not None or len(node.world) < 2 or np.array_equal(node.world[0], node.world[at]) or self._lost(node.world[:1], node.world[at][None])[0]:
            return np.eye(4)
        return node.world[at] @ self._back(node.world[0])

    def _since_begun(self, obj: Any) -> Any:
        """What takes the object *obj*, and what is bound to it, from where it stands now to where that begins: by its node,
        or what holds one that is none (an armature of joints)."""
        return self._since(self.nodes.get(obj) or self._over(obj), self._begins(obj))

    def _stood_when(self, made: Any, at: int) -> Any:
        """Where a node of the file stands (:meth:`_stands`) at the row *at* of its places."""
        return self._since(self._made_by_id.get(made.id), at) @ self._stands(made, at)

    def _bound_from(self, node: Stated) -> Any:
        """Where the bone of *node* rests (:meth:`_bound_at`), its armature where that begins."""
        return self._since_begun(node.obj) @ self._bound_at(node)

    def _pose(self, rests: Mapping[int, Any], bound: Iterable[Stated], kept: Container[int], over: Mapping[int, Any], back: Any) -> Any:
        """The bind pose (``ptk.MaParts.pose``) of the joints *rests* numbers, seen from *back*: what holds each of the nodes
        *bound* stands where it did when that was bound (:meth:`_stood_bound`), but one *over* places."""
        begins: Dict[int, int] = {}
        for node in bound:
            for held in self._over_it(node):
                begins.setdefault(self.made[held].id, self._begins(node.obj))
        return self.parts.pose(rests, lambda node: (over[node.id] if node.id in over else back @ self._stood_bound(node, begins.get(node.id, 0))).T, kept)

    def _tidy(self) -> None:
        """Take out each helper of a rig's build that nothing of the file came to use: a
        bone a mesh names a group for and weighs nothing by, one a record that did not
        hold was to read."""
        ma, serving = self.ma, ("dagPose", "objectSet", "shadingEngine")
        for node, made in reversed(list(self.made.items())):
            if not self._helps(node):
                continue
            kids = [ma.nodes[uid] for uid in made.children]
            own = {made.id} | {kid.id for kid in kids}
            readers = [ma.nodes[uid] for held in [made] + kids for ends in held.outs.values() for uid, _plug in ends if uid not in own]
            if not any(ma.is_a(kid, "transform") for kid in kids) and all(reader.type in serving for reader in readers):
                played = {uid for uid, _plug in made.sources.values() if ma.nodes[uid].type.startswith("animCurve")}
                ma.drop(made.id)
                ma.drop(*(uid for uid in played if not any(ma.nodes[uid].outs.values())))
                del self.made[node]
                del self._made_by_id[made.id]

    # Blender's own names for the grouping it makes itself: no person's set.
    DEFAULT_GROUPS = re.compile(r"(Collection|Bones)(\.\d+)?")

    def _groupings(self, rigged: Mapping[str, Any]) -> None:
        """Each grouping a person made, as Maya groups: a collection and a bone collection
        are the set of what they hold that the file states, one set to a name, a nested one
        a member of its own. Blender's own default groupings are no set.

        And each control is tagged as Maya tags one: a bone drawn by a shape, and an object
        that draws its wire alone where the rig reads it or hangs under it (*rigged*,
        ``ptk.MaLanding.rigged``; one read for its shape is a curve). No tag says a
        pick-walk parent: Blender walks by its hierarchy, as Maya does where none is said."""
        import bpy

        ma = self.ma
        held: Dict[str, Tuple[List[Any], List[str]]] = {}
        self._grouped = NodeUtils.names_home(
            group for group in bpy.context.scene.collection.children_recursive if group.get(NodeUtils.MAYA_NODE_TYPE_PROP) == MaMaking.LAYER or any(obj in self.nodes for obj in group.all_objects)
        )
        collections = {name: group for group, name in self._grouped.items()}
        layered = {name: group for name, group in collections.items() if group.get(NodeUtils.MAYA_NODE_TYPE_PROP) == MaMaking.LAYER}
        self._display_layers(layered)
        # A landing's own (``RigRoot.home``) is none a person made, but for what a person switched on it.
        mine = {name for name, group in collections.items() if group.get(RigRoot.HOME) and not any(self._collection_switches(group))}
        groups = [(group, group.objects, group.children, lambda item: self.nodes.get(item)) for name, group in collections.items() if name not in layered and name not in mine]
        for arm in dict.fromkeys(node.obj for node in self.nodes.values() if node.bone):
            groups += [
                (group, group.bones, group.children, lambda bone, arm=arm: self.nodes.get((arm, bone.name)))
                for group in arm.data.collections_all
                if NodeUtils.MAYA_LAYER_PROP not in group.keys()
            ]
        grouping: Dict[str, List[Any]] = {}
        for group, items, children, stated in groups:
            name = self._grouped.get(group, group.name)
            if self.DEFAULT_GROUPS.fullmatch(name):
                continue
            grouping.setdefault(name, []).append(group)
            members, kids = held.setdefault(name, ([], []))
            members += [made for made in (self.made.get(stated(item)) for item in items) if made is not None and made not in members]
            kids += [kid for kid in (self._grouped.get(child, child.name) for child in children) if kid not in kids]
        made_sets = self._sets_made

        def made_set(name: str) -> Any:
            if name not in made_sets:
                members, kids = held.get(name, ((), ()))
                nested = [made for made in (made_set(kid) for kid in kids) if made is not None]
                made_sets[name] = None
                if members or nested:
                    group = made_sets[name] = ma.make("objectSet", ptk.MaText.spelled(name), None, 'setAttr ".ihi" 0')
                    self._name(group, name)
                    if name in collections:
                        for switch, on in zip(ptk.MaNodes.SET_SWITCHES, self._collection_switches(collections[name])):
                            if on:
                                ma.give(group, switch, True)
                    for kept in grouping[name]:
                        self._own(group, kept)
                    for member in members:
                        ma.wire(member, "iog", group, "dsm", "-na")
                    for kid in nested:
                        ma.wire(kid, "msg", group, "dnsm", "-na")
            return made_sets[name]

        for name in held:
            made_set(name)
        records = self._records_of()
        read = {rigged[uid].id for record in records for uid in set(record.source_ids()) - set(record.shape_ids()) if uid in rigged}
        over = {uid for node in rigged.values() for uid in ma.chains(node.id)[0][:-1]}
        draws: Dict[int, Set[str]] = {}
        for node in ma.nodes.values():
            if not ma.is_a(node, "transform"):
                for parent in node.parents:
                    draws.setdefault(parent, set()).add(node.type)
        for node in self.nodes.values():
            made = self.made.get(node)
            if made is None or self._is_shape(node):  # which is drawn by what it hangs under
                continue
            if node.bone:
                control = NodeSwitches.shape(node.obj, node.name) is not None
            else:
                control = draws.get(made.id) == {"nurbsCurve"} and (made.id in read or made.id in over)
            if control:
                ma.wire(made, "msg", ma.make("controller", f"{made.name}_tag"), "act")

    @staticmethod
    def _is_shape(node: Any) -> bool:
        """Whether *node* is but a shape of what it hangs under, there a node of its own (``MaManyShapes``)."""
        return not node.bone and node.obj.get(NodeUtils.MAYA_NODE_TYPE_PROP) == ptk.MaManyShapes.KIND

    def stated_as(self, thing: Any, nth: int = 0) -> Any:
        """The node of the file that states *thing*: an object's or a pose bone's own, the
        set a collection or a bone collection is, a material's shader, and of a material's
        tree the shading group its output is, the shader its Principled BSDF is, the node
        made under the name a person gave one (``ptk.MaShading.named_of``). A constraint, a
        driver or an object a record of the rig took in is the nodes built of that record
        (``ptk.MaLanding.stands``, by ``RigGraphExtractor.said_of``): the *nth* of them, the
        last where they are fewer, so each of several links to one thing has a node of its
        own. ``None`` where the file states it by no node."""
        import bpy

        from blendertk.mat_utils.mat_manifest import MatManifest

        if isinstance(thing, bpy.types.PoseBone):
            return self.made.get(self.nodes.get((thing.id_data, thing.name)))
        if isinstance(thing, (bpy.types.Collection, bpy.types.BoneCollection)):
            return self._sets_made.get(self._grouped.get(thing, thing.name))
        if isinstance(thing, bpy.types.Material):
            return self._shading.shader_of(self._groups[thing]) if thing in self._groups else None
        if isinstance(thing, bpy.types.Node):
            group = next((group for material, group in self._groups.items() if material.node_tree == thing.id_data), None)
            if group is None:
                return None
            if thing.type == "OUTPUT_MATERIAL":
                return group
            if thing.type == "BSDF_PRINCIPLED":
                return self._shading.shader_of(group)
            return self._shading.named_of(group).get(MatManifest.given_name(thing) or "")
        own = self.made.get(self.nodes.get(thing)) if isinstance(thing, bpy.types.Object) else None
        if own is not None:
            return own
        built = self._built_of.get(RigGraphExtractor.said_of(thing)) or ()
        return built[min(nth, len(built) - 1)] if built else None

    def _links(self) -> None:
        """Each link a node holds to another (``NodeUtils.linked``: a property that points
        at a data-block, or names a part of one by its path), as Maya keeps one: an
        attribute of the kind ``message`` the other's node is wired into
        (:meth:`stated_as`), one place each where it is a group. A group keyed by places
        keeps them; one keyed by words is linked in its order. Several links of a group to
        one thing that several nodes were built of (a driver's math) take those nodes in
        turn. A link to what the file states by no node is left out, and with it a link to
        one thing alone."""
        for key, node in self.nodes.items():
            made = self.made.get(node)
            if made is None:
                continue
            for held in (node.bone, node.obj.pose.bones[node.name]) if node.bone else (node.obj,):
                links = {name: held[name] for name in sorted(NodeUtils.given_properties(held.keys()))}
                if getattr(held, "type", "") == "CURVES" and held.data.surface is not None:
                    links[Curves.SURFACE] = held.data.surface  # what its strands grow from
                for name, value in links.items():
                    found = NodeUtils.linked(value)
                    if found is None:
                        continue
                    many, things = found
                    placed = all(place.isdigit() for place in things)
                    met = list(things.values())
                    to = {
                        int(place) if placed else at: self.stated_as(thing, sum(1 for other in met[:at] if other == thing))
                        for at, (place, thing) in enumerate(things.items())
                    }
                    left = sum(1 for target in to.values() if target is None)
                    to = {place: target for place, target in to.items() if target is not None}
                    if left:
                        self.notices.append(f"{node.name}.{name}: {left} link(s) left out, to what the file states by no node")
                    if not many and not to:
                        continue
                    try:
                        self.ma.link(made, Properties.attr(held, name), to, many=many)
                    except ValueError as error:
                        self.notices.append(f"{node.name}.{name}: {error}")
            if node.bone and self._worn_by(node.obj.pose.bones[node.name]) is not None:
                for name, thing in Settings.pointers(node.obj.pose.bones[node.name]):
                    if self.stated_as(thing) is not None:
                        self.ma.link(made, name, {0: self.stated_as(thing)}, many=False)
            for name, bone in Settings.pointers(node.bone) if node.bone else ():
                if self.stated_as(node.obj.pose.bones[bone.name]) is not None:
                    self.ma.link(made, name, {0: self.stated_as(node.obj.pose.bones[bone.name])}, many=False)

    # ------------------------------------------------------------------ nodes
    def _contain(self, what: str, node: Stated, run: Callable[..., Any], *args: Any, instead: Optional[Callable[..., Any]] = None) -> Any:
        """What *run* gives of *args*: *what* of *node*, which a fault in it costs that node alone
        (``ptk.Containment.step``)."""
        return self.faults.step((what, node.obj, node.name), f"{what} of {node.name} could not be stated: it arrives without", run, *args, instead=instead)

    def _plain(self, node: Stated) -> Any:
        """Make *node* where it stands, and say nothing else of it."""
        ma, above = self.ma, self.made.get(node.above)
        # A transform or joint of another type (a HumanIK effector or control) returns as it.
        kind = NodeUtils.stands_for(node.bone if node.bone is not None else node.obj)
        made = self.made[node] = ma.make(kind or ("joint" if node.joint else "transform"), node.leaf, above)
        self._made_by_id[made.id] = node
        if not node.shown:
            self._name(made, self.lands_as(node))
        stands = node.bone or not ptk.SceneStoreBase.is_carrier(node.name)  # one that holds records alone does not
        if stands:
            self._contain("The place", node, self._channels, node, made)
        if node.free:
            ma.put(made, "it", False)
        # A joint's orient, or that of one placed as a joint is; any where a rotate axis that
        # undoes it is stated (``ScenePlaces._aligned``): the two make no turn but together.
        if node.orient is not None and (node.orient.any() or node.tilt is not None):
            ma.put(made, "jo", *map(float, node.orient), kind="double3")
        if node.joint:
            # A joint sets only the size wired to it aside, and Maya wires a parent joint's:
            # under no joint the flag does nothing, so it stays Maya's own, or off as it was
            # given (``ptk.MaNodes.ASIDE``), nothing wired.
            jointed = node.above is not None and node.above.joint
            if not node.apart if jointed else not node.bone.get(ptk.MaNodes.ASIDE, True):
                ma.put(made, "ssc", False)
            if jointed or node.apart:
                ma.wire(above, "s", made, "is")
        return made

    def _node(self, node: Stated) -> None:
        ma, made = self.ma, self._plain(node)
        joined = self._joined(node) if node.bone else None
        if joined is not None:
            said = ptk.MaNodes.BONE_JOINED
            ma.say(made, f'addAttr -ci true -sn "{said}" -ln "{said}" -at "bool"')
            ma.put(made, said, joined)
        if node.joint:
            ma.put(made, "radi", node.bone.head_radius)  # both drawn in the space the joint hangs in
            tail = node.bone.tail_radius
            shape = {
                ptk.MaNodes.BONE_LENGTH: self._bone_length(node),
                ptk.MaNodes.BONE_TAIL: None if abs(tail - node.bone.head_radius / 2.0) <= self.SAME_LENGTH * max(tail, 1.0) else tail,
            }
            for said, value in shape.items():  # what of its bone the joint would draw otherwise
                if value is not None:
                    ma.say(made, f'addAttr -ci true -sn "{said}" -ln "{said}" -at "doubleLinear"')
                    ma.put(made, said, value)
            axes = self._bone_axes(node)
            if axes is not None:
                said = ptk.MaNodes.BONE_AXES
                ma.say(made, f'addAttr -ci true -sn "{said}" -ln "{said}" -at "double3" -nc 3')
                ma.say(made, *(f'addAttr -ci true -sn "{said}{x}" -ln "{said}{x}" -at "double" -p "{said}"' for x in "XYZ"))
                ma.put(made, said, *axes, kind="double3")
            self._own(made, node.bone, self._slid(node))
            self._own(made, node.owner, {**self._worn(node.owner), **self._bent(node)})
            return
        if node.bone:  # a rig's part: the transform, or the locator, it stands for
            if node.bone.get(NodeUtils.MAYA_NODE_TYPE_PROP) == "locator":
                ma.make("locator", ma.shape_of(made.name), made, 'setAttr -k off ".v"')
            self._own(made, node.bone, self._slid(node))
            self._own(made, node.owner, {**self._worn(node.owner), **self._bent(node)})
            return
        if node.obj.type == "ARMATURE":
            self._own(made, node.obj.data)
            if node.obj.data in self._resting:
                ma.give(made, *Settings.AT_REST)
            elif self._within_another(node) and node.obj.get(NodeUtils.MAYA_NODE_TYPE_PROP) != "transform":  # one its size makes needs no word
                ma.give(made, *Settings.POSED)
        if node.obj in self._parented:
            ma.give(made, Parented.SAID, next(m.type for m in node.obj.modifiers))
        if node.obj.type == "ARMATURE" and node.obj.get(NodeUtils.MAYA_NODE_TYPE_PROP) == "locator":
            ma.make("locator", ma.shape_of(made.name), made, 'setAttr -k off ".v"')  # the locator its skeleton hangs under
        rest = "add_rest_position_attribute"
        kept = getattr(node.obj, rest) and (self.bends.rested(node.obj) or RigGraphExtractor.pinned(node.obj))
        self._own(made, node.obj, {rest: True} if kept else None)

    @staticmethod
    def _within_another(node: Stated) -> bool:
        """Whether what *node* hangs under is another armature, one of its bones, or under one."""
        above = node.above
        while above is not None and above.obj.type != "ARMATURE":
            above = above.above
        return above is not None

    @staticmethod
    def _bent(node: Stated) -> Dict[str, Any]:
        """The IK limits *node*'s bone has that its joint's own limits say (:meth:`_limits`)."""
        stated = IkReach.limits_of(node.obj, node.owner)
        names = [f"{name}_{'xyz'[index]}" for _path, index in stated for name in ("use_ik_limit", "ik_min", "ik_max")]
        return {name: getattr(node.owner, name) for name in names}

    @staticmethod
    def _slid(node: Stated) -> Dict[str, Any]:
        """What of how *node*'s bone takes its parent is said by other means: the axes it takes
        its location in, once what plays it is known (:meth:`_slides`), and none or all of
        that one's size (``segmentScaleCompensate``)."""
        how = node.bone.inherit_scale
        return {"use_local_location": node.bone.use_local_location, "inherit_scale": "NONE" if how == "NONE" and node.apart else "FULL"}

    def _slides(self) -> None:
        """Say which axes each bone takes its location in (its Local Location) where a landing
        would take it in the others, by the rule it goes by (``_Place.slides_off``); and that one
        takes none of its parent's size where a landing would have it take what can reach that
        parent from above, as Maya's switch does (``_Place.climb``)."""
        def stands(node: Stated) -> Any:  # its joint's rest, in its armature
            turn = np.eye(4) if NodeUtils.is_transform_bone(node.bone) else np.array(NodeUtils.joint_turn(node.bone), "f8")
            rest = np.eye(4)
            rest[:3, :3] = np.array(NodeUtils.bone_rest(node.bone), "f8")[:3, :3] @ turn[:3, :3].T
            return rest

        def hung(node: Stated) -> Optional[Stated]:  # the bone it hangs under in its own armature, as a landing asks
            above = node.above
            return above if above is not None and above.bone and above.obj is node.obj else None

        for node, made in self.made.items():
            if not node.bone:
                continue
            over = stands(hung(node)) if hung(node) is not None else np.eye(4)
            rests = node.within is None or ptk.MaNodes.rests_in(node.within)  # else it lands by where it stands
            if node.within is not None:  # its channels count through the still frame of its own
                over = over @ node.within
            own = not (rests and self.kept.slides(made) and _Place.slides_off(stands(node), over))
            if node.bone.use_local_location != own:
                self.ma.give(made, _NodeLanding.SLIDES_OWN, bool(node.bone.use_local_location))
            if node.apart and node.bone.inherit_scale == "NONE" and self.sets_aside(made) and not self.kept.keeps_whole(made):
                over = _Place.climb(node.above, hung, lambda one: self.kept.keeps_scale(self.made[one]))
                if any(whole for _over, whole in over):
                    self.ma.give(made, _NodeLanding.TAKES_SIZE, "NONE")

    def _channels(self, node: Stated, made: Any) -> None:
        """Place *made* where *node* stands as it is stated, by its channels and its pivot."""
        ma = self.ma
        for (_name, short, _curve, _parts, rest), rows, held in zip(self.CHANNELS, node.place, self.nearness(node)):
            if (np.abs(rows[0] - rest) > held).any():
                ma.put(made, short, *map(ptk.MaText.typed, rows[0]), kind="double3")
        if node.order != "xyz":
            ma.put(made, "ro", ptk.MaMatrix.ORDERS.index(node.order))
        if node.within is not None:
            ma.put(made, "opm", *map(float, node.within.T.ravel()), kind="matrix")
        if node.axis is not None:
            ma.put(made, "ra", *map(float, node.axis), kind="double3")
        if node.pivot is not None:
            # The point it turns and sizes about (``ScenePlaces._pivot_of``): its pivot where
            # its points are measured back by as much, moved from there where they are not.
            center, offset = node.pivot
            for short, value in zip(("rp", "rpt", "sp", "spt"), node.pivots or (center, offset - center, center, np.zeros(3))):
                if (np.abs(value) > self.nearness(node)[0]).any():
                    ma.put(made, short, *map(float, value), kind="double3")

    def _display_layers(self, layered: Mapping[str, Any]) -> None:
        """Each collection marked a display layer (``MaMaking.LAYER``) as Maya keeps one: in
        the layer manager at its place, drawing each object of it, each bone of what says it is its
        (``NodeUtils.MAYA_LAYER_PROP``) and what those draw, its switch off where the collection is
        hidden, and what else it carried by name."""
        if not layered:
            return
        ma = self.ma
        manager = ma.make("displayLayerManager", "layerManager")
        ma.wire(manager, "dli[0]", ma.make("displayLayer", "defaultLayer"), "id")
        taken = {int(group["displayOrder"]) for group in layered.values() if isinstance(group.get("displayOrder"), (int, float))}
        free = (n for n in itertools.count(1) if n not in taken)
        played, stated = Colors.layers_held(self.scene), {}

        def say(said: Mapping[str, Any]) -> None:
            for one, (layer, plug) in played.items():
                value = said[one]
                ma.put(stated[layer], plug, *(value if plug == ptk.MaColors.RGB else (value,)), kind="double3" if plug == ptk.MaColors.RGB else "")

        bones: Dict[Any, List[Any]] = {}
        for arm in dict.fromkeys(node.obj for node in self.nodes.values() if node.bone):
            for held in arm.data.collections_all:
                if held.get(NodeUtils.MAYA_LAYER_PROP) is not None:
                    bones.setdefault(held[NodeUtils.MAYA_LAYER_PROP], []).extend(self.nodes.get((arm, bone.name)) for bone in held.bones)
        for name, group in layered.items():
            layer = stated[group] = ma.make("displayLayer", ptk.MaText.spelled(name))
            self._name(layer, name)
            for attr in group.keys():
                if attr not in NodeUtils.TRANSFER_PROPS and attr != "visibility" and ma.canon(layer, attr) is not None and isinstance(group[attr], (int, float)):
                    ma.put(layer, attr, group[attr])
            if self._monitor(group):
                ma.put(layer, "v", False)
            order = int(group["displayOrder"]) if isinstance(group.get("displayOrder"), (int, float)) else next(free)
            ma.put(layer, "do", order)
            ma.put(manager, f"dli[{order}]", order)
            ma.wire(manager, f"dli[{order}]", layer, "id")
            members = {made.id: made for made in map(self.made.get, (*map(self.nodes.get, group.objects), *bones.get(group, ()))) if made is not None}
            # A shape with an override of its own keeps it, which is over the layer's; and one that others
            # draw too, out of the layer, is theirs as well.
            for shape in [ma.nodes[uid] for made in members.values() for uid in made.children]:
                if ma.is_a(shape, "shape") and not shape.values.get(ptk.MaColors.ENABLED) and ptk.MaColors.ENABLED not in shape.sources and members.keys() >= set(shape.parents):
                    members[shape.id] = shape
            for drawn in members.values():
                ma.wire(layer, "di", drawn, "do")
        if played:
            say(self.scene)
            self.replays.key(self.parts, self.frames, "layers", self.scene, say)

    def _collection_switches(self, group: Any) -> Tuple[bool, bool, bool, bool]:
        """The switches of the collection *group*, as ``ptk.MaNodes.SET_SWITCHES`` names
        them: its eye and its leaving the view out (the active view layer's), its monitor
        and its camera."""
        found = CoreUtils.layer_collection(group)
        exclude = bool(found is not None and self._excluded(found))
        return (bool(found is not None and found.hide_viewport) and not exclude, self._monitor(group), group.hide_render, exclude)

    def _held_in(self, obj: Any) -> List[Any]:
        """The collections that hold *obj*, a scene's own too: each is asked what it holds once, where
        ``Object.users_collection`` asks them all for each object."""
        import bpy

        if not self._homes:
            for group in (*bpy.data.collections, *(scene.collection for scene in bpy.data.scenes)):
                for held in group.objects:
                    self._homes.setdefault(held, []).append(group)
        return self._homes.get(obj, [])

    def _switched_off(self, obj: Any) -> bool:
        """Whether a switch of Maya's that a landing carried hides *obj*, and stands still
        (``ptk.MaNodes.HIDES``): its own, its data's, or an object's above it, which hides
        what it holds; or a display layer it is in. Such an object is not hidden again by
        its ``visibility``."""
        if any(group.get(NodeUtils.MAYA_NODE_TYPE_PROP) == MaMaking.LAYER and self._monitor(group) for group in self._held_in(obj)):
            return True

        def off(held: Any) -> bool:
            return bool(held.get("overrideEnabled")) and not held.get("overrideVisibility", True) or not held.get("lodVisibility", True)

        if obj.data is not None and (off(obj.data) or any(not obj.data.get(name, True) for name in ptk.MaNodes.HIDES["drawn"])):
            return True
        while obj is not None:
            if off(obj):
                return True
            obj = obj.parent
        return False

    def _switches(self) -> None:
        """Each object's switches the file states another way than ``visibility``: Maya's a
        landing carried (``ptk.MaNodes.HIDES``), set on it and on what it draws, its own
        ``visibility`` only while it is still hidden; Blender's
        where they are not the pair ``visibility`` stands for (the monitor and the camera,
        both), given it (``ptk.MaNodes.SWITCHES``), what it draws not rendered where it is
        hidden in renders alone. A switch keyed is its keys'."""
        layer = CoreUtils.active_view_layer()
        ma = self.ma
        for node, made in self.made.items():
            if node.shown or ptk.SceneStoreBase.is_carrier(node.name):  # records are hidden by rule
                continue
            obj, own = node.obj, ptk.MaNodes.SHOWN
            if node.bone is not None:
                pose = obj.pose.bones[node.name]
                block, path = RigUtils.bone_hide_slot(obj, node.name)
                style = self._style(node)
                if style is not None:
                    ma.put(made, "drawStyle", style)
                for name in ptk.MaNodes.HIDES["own"]:
                    if name in pose.keys() and (name != own or block.path_resolve(path)):
                        ma.put(made, name, int(pose[name]))
                continue
            shapes = [ma.nodes[uid] for uid in made.children if ma.is_a(ma.nodes[uid], "shape") and not ma.nodes[uid].values.get("intermediateObject")]
            for name in ptk.MaNodes.HIDES["own"]:
                if name in obj.keys() and (name != own or self._monitor(obj)):
                    ma.put(made, name, int(obj[name]))
            if NodeUtils.LOCATOR_SHOWN in obj.keys():
                for shape in shapes:
                    ma.put(shape, own, int(obj[NodeUtils.LOCATOR_SHOWN]))
            self._drawn_switches(obj.data, shapes)
            try:
                eye = obj.hide_get(view_layer=layer)
            except RuntimeError:  # in no view layer: no eye of its own
                eye = False
            if obj in self._flags_played:
                self._half_hidden(node, made, shapes)
                if eye:
                    ma.give(made, ptk.MaNodes.SWITCHES[0], True)
                continue
            switches = (eye, self._monitor(obj), obj.hide_render)
            # A grouping that hides holds it: Maya hides it as the set's, so its own pair is said.
            grouped = any(group.get(NodeUtils.MAYA_NODE_TYPE_PROP) != MaMaking.LAYER and any(self._collection_switches(group)) for group in self._held_in(obj))
            if switches == (False, False, False) or switches == (False, True, True) and not grouped:
                continue
            for name, on in zip(ptk.MaNodes.SWITCHES, switches):
                if on:
                    ma.give(made, name, True)
            if switches == (False, False, True):
                self._never_rendered(shapes)

    def _never_rendered(self, shapes: Iterable[Any]) -> bool:
        """Switch each of *shapes* off in Maya's renders alone (``ptk.MaNodes.UNRENDERED``); whether each has such switches."""
        found = {shape.id: [name for name in ptk.MaNodes.UNRENDERED if self.ma.canon(shape, name) is not None] for shape in shapes}
        for uid, names in found.items():
            for name in names:
                self.ma.put(self.ma.nodes[uid], name, 0)
        return all(found.values())

    def _half_hidden(self, node: Stated, made: Any, shapes: Sequence[Any]) -> None:
        """State of the object *node*, whose hide flags something plays, that Maya's one switch, which *made* is
        played by, plays one of them alone: the other, that stands still, by a mark (``ptk.MaNodes.STILL``), and
        as what it draws, *shapes*, is never rendered. What Maya does otherwise for that is told."""
        played, hidden = self._flags_played[node.obj]
        if all(played):
            if self._hidden_apart(node.obj):
                self._hides_apart[node.name] = self.PLAYED_BY[0]
            return
        at = played.index(True)
        self.ma.give(made, ptk.MaNodes.STILL[1 - at], hidden[1 - at])
        if at or not hidden[1] or not self._never_rendered(shapes):
            self._hides_apart[node.name] = self.PLAYED_BY[at]

    @staticmethod
    def _hidden_apart(obj: Any) -> bool:
        """Whether *obj* is hidden in the view by other keys than in renders."""
        plays = [NodeSwitches.plays(obj, flag) for flag in NodeSwitches.FLAGS]
        return None in (curve.driver for curve in plays) and len({tuple(tuple(key.co) for key in curve.keyframe_points) for curve in plays}) > 1

    #: What plays Maya's one switch of an object of two (:meth:`_half_hidden`).
    PLAYED_BY = ("as the view hides it here", "as a render hides it here")

    def _drawn_switches(self, data: Any, shapes: Iterable[Any]) -> None:
        """Set on *shapes*, all that *data* draws, each switch of Maya's a landing gave it
        (``ptk.MaNodes.HIDES``: its color's switch too)."""
        for name in ptk.MaNodes.HIDES["own"] if data is not None else ():
            if name in data.keys():
                for shape in shapes:
                    self.ma.put(shape, name, int(data[name]))

    def _own(self, made: Any, held: Any, landed: Optional[Mapping[str, Any]] = None, but: Collection[str] = ()) -> None:
        """What a person, or a tool, gave *held*, as attributes of *made*, one Maya has set as
        Maya's own; and each setting only Blender has (``Settings.said``, given *landed*)."""
        skin = self._skin_of(held) if getattr(held, "type", "") == "CURVE" else None
        worn = {CoreUtils.strip_dup_suffix(m.name) for m in getattr(held, "modifiers", ()) if m.type == "ARMATURE"} | ({skin.get("name") or "Armature"} if skin else set())
        weighs = RigGraphExtractor.weighs(held)  # its constraints' to say
        rides = Colors.rides(held)  # said last, by what the file says of it by then (``Colors.state``)
        for name, value in itertools.chain(self.own(held), Settings.said(held, landed, self._played(held))):
            if name in rides and name not in held.keys():
                continue
            if name == "resolutionU" and held in self._steps:
                value = self._steps[held]  # not as fine as the file's is read
                if value == held.bl_rna.properties["resolution_u"].default:
                    continue
            if name.rpartition(".")[0] in worn or name in weighs or name in but:  # its skin's to say (:meth:`_skin_set`)
                continue
            given = name in held.keys()
            about = Properties.about(held, name) if given else {}
            name = Properties.attr(held, name) if given else ptk.UsdLayers.spelled(name)
            held_by = self.ma.long(made, name)
            if held_by and (held_by in made.added or held_by in ptk.MaEval.STATED):
                continue  # its other half was given too, or what it says is stated already
            try:
                self.ma.give(made, name, value, about)
            except ValueError as error:
                self.notices.append(f"{held.name}.{name}: {error}")

    def _played(self, held: Any) -> Set[str]:
        """The paths of the settings of *held*, a pose bone, that keys or a driver play."""
        if getattr(held, "bone", None) is None:
            return set()
        if held.id_data not in self._playing:
            self._playing[held.id_data] = Settings.played(held.id_data)
        return self._playing[held.id_data].get(held.name, set())

    # ------------------------------------------------------------------ what a node draws
    def _draw(self, node: Stated, made: Any) -> None:
        obj = node.obj
        if not node.shown and self.bends.draw(node, made):
            return
        if obj.type == "CAMERA":
            self._camera(obj, made)
        elif obj.type == "CURVE" and self._skin_of(obj) is not None:
            self._skinned_curve(made, obj, self._skin_of(obj))
        elif obj.type == "CURVE" and self._drawn(obj):
            self._splines(obj, made)
        elif obj.type == "CURVES":
            self._strands(obj, made)
        elif obj.type in self.MESHED:
            if not self.surfaces.draw(node, made):
                self._mesh(node, made)
        elif obj.type not in self.PLAIN:
            self._undrawn[self.called(obj)] = obj.type.lower().replace("_", " ")
        elif obj.type == "EMPTY" and obj.empty_display_type == "IMAGE":
            self._undrawn[self.called(obj)] = "image"

    def _skin_of(self, obj: Any) -> Optional[Dict[str, Any]]:
        """*obj*'s skin where it is a curve a skin moves (``RigGraphExtractor.curve_skin``)."""
        if obj not in self._curve_skins:
            self._curve_skins[obj] = RigGraphExtractor.curve_skin(obj) if obj.type == "CURVE" else None
        return self._curve_skins[obj]

    def _alone(self, node: Stated) -> bool:
        """A curve a skin moves stands by its hooks alone (``ScenePlaces._alone``), where what it hangs under
        moves: Maya would carry its points by that as well."""
        return not (node.bone or node.shown) and self._skin_of(node.obj) is not None and self.is_moved(node.obj)

    def _skinned_curve(self, made: Any, obj: Any, skin: Dict[str, Any]) -> None:
        """The NURBS curve *skin* reads *obj* as, as bound, moved by a ``skinCluster``
        over its influences, or by a ``cluster`` of each: what Blender can say only through
        hooks and helpers."""
        ma = self.ma
        shape = self._shape("nurbsCurve", made, obj)
        self._shapes[obj] = [shape]
        self._own(shape, obj.data, {"resolution_u": RigGraphBuilder.curve_resolution(skin["spans"])})
        held = ma.make("nurbsCurve", f"{shape.name}Orig", made, 'setAttr -k off ".v"', 'setAttr ".io" yes')
        points = skin["points"]
        ma.put(held, "cc", *ptk.MaCurveShape(skin["degree"], skin["form"], skin["knots"], points, skin["pulls"]).words(), kind="nurbsCurve")
        weights = skin["weights"][: skin["own"]]  # a repeat goes with its own point
        joints, rests, stood = [], {}, []
        for (target, bone), bound in zip(skin["influences"], skin["bind"]):
            joint = self.made[self.nodes[target, bone] if bone else self.nodes[target]]
            world = self.upright @ np.array(bound)  # as bound, in the file's axes and units
            if bone:  # a joint stands turned from its bone (:meth:`_joint`)
                node = self.nodes[target, bone]
                world = world @ self._joint(node.bone) @ self._axes(node) @ self._sized_at(node.bone)
            elif self.nodes[target].pivot is not None:  # and a node, from the point it turns about
                world = world @ self._moved(-self.nodes[target].pivot[0])
            joints.append((joint, self._back(world).T))
            rests[joint.id] = world.T
            stood.append((self.nodes[target, bone] if bone else self.nodes[target], world))
        stands = self._stood_at(obj).T
        if skin["clusters"]:
            last = (held, "ws")
            for index, (cluster, (handle, bind)) in enumerate(zip(skin["clusters"], joints)):
                if cluster["locator"]:
                    ma.make("locator", f"{handle.name}Shape", handle, 'setAttr -k off ".v"')
                shares = {at: 1.0 if abs(row[index] - 1.0) < 1e-6 else row[index] for at, row in enumerate(weights) if row[index] > 1e-6}
                mine, part = [*shares], {*shares.values()} != {1.0}
                into = ptk.MaMatrix.mul(stands.ravel().tolist(), bind.ravel().tolist())
                last = self.parts.cluster(held, last, ptk.MaText.spelled(cluster["name"]), handle, mine, made, into, None if self.is_moved(obj) else stands.ravel().tolist(), False, [*shares.values()] if part else (), self.hooks.rests(*stood[index]) if part else None)
            ma.wire(*last, shape, "cr")
            return
        rows: List[List[str]] = [[] for _ in weights]
        for row, shares in zip(rows, weights):
            for index, weight in enumerate(shares):
                if weight > 1e-9:
                    row += (str(index), f"{weight:.9g}")
        kept = {uid for uid in rests if "bindPose" in self.ma.nodes[uid].values}  # a joint says its bind once
        pose = self._pose(rests, [node for node, _world in stood], kept, {}, np.eye(4))
        named = ptk.MaText.spelled(skin.get("name") or "skinCluster1")  # Maya's own where none was given
        settings = self.skin_set(obj, skin.get("name") or "Armature")
        blends = skin["blends"][: skin["own"]] if skin["method"] == "weightBlended" else ()
        last = self.parts.skin(held, (held, "ws"), named, joints, rows, pose, stands, skin["method"] == "dualQuaternion", settings, blends=blends)
        ma.wire(*last, shape, "cr")

    def _shape(self, node_type: str, made: Any, obj: Any, *said: str, owner: str = "") -> Any:
        """A shape of *made* drawing *obj*'s data, named as the data is where Blender keeps a
        name of its own for it (a reading gave it its Maya shape's), else Maya's own,
        ``<node>Shape``: data named as its object is Blender's own (``MaMaking``), or as the
        bone it draws, *owner*. A second of one name is numbered, as Maya numbers it, and so is one
        a node of Maya's own has (``lambert1``); a name that is not the data's says that
        (``ptk.MaNodes.GIVEN_NAME``)."""
        own = CoreUtils.strip_dup_suffix(obj.data.name)
        name = f"{made.name}Shape" if own == CoreUtils.strip_dup_suffix(owner or obj.name) else ptk.MaText.spelled(own)
        shape = self.ma.make(node_type, name, made, 'setAttr -k off ".v"', *said)
        if name == ptk.MaText.spelled(own):
            self._name(shape, own)
        return shape

    def _drawn(self, obj: Any) -> bool:
        """Whether *obj* is a curve as it was drawn, no surface made of it, each of its
        splines one Maya has, and moved by nothing that is not stated (``HookStating.bent``)."""
        data = obj.data
        solid = data.bevel_depth or data.extrude or data.bevel_object or data.bevel_mode == "PROFILE" and data.bevel_depth
        filled = data.dimensions == "2D" and data.fill_mode != "NONE" and any(line.use_cyclic_u for line in data.splines)
        played = (data.shape_keys or not all(map(self.states.off, obj.modifiers))) and not self.hooks.bent(obj)
        known = all(map(Curves.states, Curves.splines(data)))
        return bool(data.splines) and known and not (solid or filled or played)

    def hooked(self, obj: Any) -> List[List[Any]]:
        """The hooks of the Curve object *obj* that the file holds as clusters, those that are
        one together: what is said of its rig names no other (``SceneSaid.rig``)."""
        return [held for held, _each in self.hooks.clusters(obj)] if self._drawn(obj) and obj in self.nodes else []

    def _splines(self, obj: Any, made: Any, owner: str = "") -> None:
        """*obj*'s splines, each a curve (``Curves``). *owner*: the bone *obj* draws, where
        it is a shape."""
        bent, keys = self.hooks.bent(obj), obj.data.shape_keys
        key = obj if bent else obj.data
        if self._drawn_already(key, made):
            return
        shapes = self._shapes[key] = []
        for line in [Curves.placed(obj.data, Curves.settled(obj.data, Curves.key_rows(keys.key_blocks[0])))] if bent and keys else Curves.splines(obj.data):
            rounds = self.hooks.rounds(obj, line)
            shape = self._line(line, made, obj, owner, rounds=rounds)
            shapes.append(shape)
            if bent:
                self._bend_curve(shape, line, made, obj, rounds)
            for name, values in line.given.items():
                self.ma.give_array(shape, name, values)
        if shapes:  # the shape its data is named for holds what the data was given
            self._own(shapes[0], obj.data)

    def _bend_curve(self, shape: Any, line: Any, made: Any, obj: Any, rounds: bool) -> None:
        """Have the curve *shape*, which is *line* as it comes to what moves *obj*'s points
        (*rounds*: ``HookStating.rounds``), moved by that: its shape keys, then its hooks."""
        held = self.ma.make(shape.type, f"{shape.name}Orig", made, 'setAttr -k off ".v"', 'setAttr ".io" yes')
        self.ma.put(held, "cc", *Curves.shape(line, self._center_of(obj.data), rounds).words(), kind="nurbsCurve")
        last = held, "l"
        names = [key.name for key in obj.data.shape_keys.key_blocks[1:]] if obj.data.shape_keys is not None else []
        if names:
            last = self._keys(held, last, obj, obj.data, names)
        self.ma.wire(*self.hooks.state(obj, held, last), shape, "cr")
        self.hooks.play(obj, shape)

    def _strands(self, obj: Any, made: Any) -> None:
        """The strands of the Hair Curves *obj*, each a curve that is rendered as thick as it
        is, in the first material *obj* wears (Blender renders a Hair Curves in one)."""
        played = any(modifier.show_viewport for modifier in obj.modifiers)
        if self._drawn_already(obj if played else obj.data, made):
            return
        shapes = self._shapes[obj if played else obj.data] = []
        lines = self._grown(obj) if played else Curves.strands(obj.data)
        worn = next((slot.material for slot in obj.material_slots if slot.material), None) if self.materials else None
        shader = self._shading.shader_of(self.group(worn)) if worn is not None else None
        unit = ptk.MaEval.scales(made.units)["distance"]
        for line in lines:
            if not Curves.states(line):
                continue
            shape = self._line(line, made, obj)
            shapes.append(shape)
            radius = line.given["radius"]
            self.ma.give(shape, "aiRenderCurve", True)
            self.ma.give(shape, "aiCurveWidth", 2.0 * unit * max(radius))
            if len(radius) > 1:
                self.ma.give_array(shape, "radius", radius)
            if Curves.ROOT in line.given:
                self.ma.give(shape, Curves.ROOT, line.given[Curves.ROOT])
            if shader is not None:
                self.ma.give_color(shape, "aiCurveShader")
                self.ma.wire(shader, "oc", shape, "aiCurveShader")
        left = len(lines) - len(shapes)
        if left:
            self.notices.append(f"{obj.name}: {left} strand(s) of one point, or that no Maya curve is, were left out")
        if shapes:
            self._own(shapes[0], obj.data)
            if obj.data.surface_uv_map:
                self.ma.give(shapes[0], Curves.SURFACE_MAP, obj.data.surface_uv_map)

    def _grown(self, obj: Any) -> List[Any]:
        """The strands of *obj* as its modifiers leave them."""
        held, name = Curves.grown(obj), self.called(obj)
        made_by = [modifier.name for modifier in obj.modifiers if modifier.show_viewport]
        self._combed[name] = made_by
        reached = self.values.get(("hair", obj))
        if reached is not None and (np.ptp(reached, axis=0) * self.scale > self.HELD[0]).any():
            self._stilled[name] = made_by
        if held.curves is None:
            self.notices.append(f"{obj.name}: its modifiers leave no strands, so it is stated as they find it")
        return Curves.strands(held.curves or obj.data)

    def _drawn_already(self, key: Any, made: Any) -> bool:
        """Whether the curves of *key* are stated: *made* then draws them too."""
        for shape in self._shapes.get(key, ()):
            self.ma.hang(shape, made)
        return key in self._shapes

    def centered(self, data: Any, points: Any) -> Any:
        """*points* of *data*, measured back from the point the first node that draws them
        turns about (``ScenePlaces._pivot_of``): Maya measures a node's points from its own
        point, apart from its pivot."""
        center = self._center_of(data)
        return points if center is None else points + center

    def _center_of(self, data: Any) -> Any:
        """How far :meth:`centered` moves *data*'s points; ``None`` where it does not."""
        center = self._centers.get(data)
        return None if center is None or not center.any() else center

    def _worn(self, pose: Any) -> Dict[str, Any]:
        """What of how the pose bone *pose* wears its custom shape its joint's curves hold
        already, the shape no node of the file (:meth:`_worn_by`): as set, so unsaid."""
        return {} if self._worn_by(pose) is not None else {path: Settings.value(pose, path) for path in Settings.WORN if hasattr(pose, path)}

    def _worn_by(self, pose: Any) -> Optional[Any]:
        """The node of the file the pose bone *pose*'s custom shape is; ``None`` where it has
        none, or its joint's own curves are all the file says of it (``ScenePlaces.drawn_by``;
        a shape that was not sent)."""
        shape = NodeSwitches.shape(pose.id_data, pose.name)
        return None if shape is None else self.nodes.get(shape)

    def _shape_of(self, node: Stated, made: Any) -> None:
        """What *node*, a bone, is drawn by: its custom shape's curves, or the edges of one
        that is no curve, on its own joint or transform where Blender draws them, and no bone
        beside them. Where the shape is a node of the file too, the joint links to it with how
        it wears it (``Settings.pointers``, ``Settings.WORN``). One a rig's build drew it by is
        nothing of the file's (``NodeSwitches.shape``)."""
        from mathutils import Matrix

        pose = node.obj.pose.bones[node.name]
        shape = NodeSwitches.shape(node.obj, node.name)
        if shape is None:
            return
        if node.joint and pose.get("drawStyle") is None and node.bone.get("drawStyle") is None:
            self.ma.put(made, "drawStyle", ptk.MaNodes.UNDRAWN)
        size = np.array(pose.custom_shape_scale_xyz, "f8") * (pose.bone.length if pose.use_custom_shape_bone_size else 1.0)
        frame = np.array(Matrix.LocRotScale(pose.custom_shape_translation, pose.custom_shape_rotation_euler, None), "f8") @ np.diag((*size, 1.0))
        stands = pose.custom_shape_transform
        if stands is not None and not RigGraphBuilder.is_helper(stands.bone):  # drawn at that bone; a build's own only follows this one
            frame = np.linalg.inv(np.array(pose.matrix, "f8")) @ np.array(stands.matrix, "f8") @ frame
        frame = np.linalg.inv(self._joint(node.bone) @ self._sized_at(node.bone)) @ frame
        if not node.joint and shape.type == "CURVE" and self._drawn(shape) and np.abs(frame - np.eye(4)).max() <= 1e-7:
            self._splines(shape, made, owner=node.name)
            return
        if shape not in self._edged:
            self._edged[shape] = [line for line in Curves.drawing(shape) if Curves.states(line)]
        lines = [Curves.moved(line, frame) for line in self._edged[shape]]
        if not lines:
            self.notices.append(f"{node.name}: its shape {shape.name} draws no edge, so nothing draws it")
            return
        linked = self._worn_by(pose) is not None
        shapes = [self._line(line, made, shape, shape.name if linked else node.name, still=node.joint) for line in lines]
        for made_of, line in zip(shapes, lines):
            for name, values in line.given.items():
                self.ma.give_array(made_of, name, values)
        if not linked:
            self._own(shapes[0], shape.data)
            self._drawn_switches(shape.data, shapes)

    def _wires(self, obj: Any, made: Any, mesh: Any, key: Any, kept: Any = None) -> None:
        """The edges of *mesh*, *obj*'s, no face has, each run of them a curve of *made*
        (``Curves.runs``): Maya fails on a mesh that holds one. *kept*: the points of *mesh*
        the mesh stated beside them has (:meth:`_faced`), where one is."""
        ends, sides = self.rows(mesh.edges, "vertices", 2, "i4").reshape(-1, 2), self.rows(mesh.loops, "edge_index", 1, "i4")
        loose = np.setdiff1d(np.arange(len(ends)), sides)
        self._shapes[key] = shapes = []
        if not len(mesh.polygons) and len(np.unique(ends)) < len(mesh.vertices):
            self._unwired[self.called(obj)] = ["points no edge has"]
        for line in Curves.runs(ends[loose], self.rows(mesh.vertices, "co", 3, "f4").reshape(-1, 3).astype("f8")) if len(loose) else ():
            shapes.append(self._line(line, made, obj))
            points = np.asarray(line.given[ptk.MaNodes.VERTEX])
            if kept is not None:  # the mesh's own number of it, or which of all it is
                points = np.where(np.isin(points, kept), np.searchsorted(kept, points), ~points)
            self.ma.give_array(shapes[-1], ptk.MaNodes.VERTEX, points.tolist())

    def _line(self, line: Any, made: Any, obj: Any, owner: str = "", still: bool = False, rounds: bool = False) -> Any:
        """*line* (``Curves``) of *obj* as a shape of *made*, its points measured as *obj*'s
        data is, or as they are (*still*); *rounds*: ``HookStating.rounds``."""
        curve = Curves.shape(line, None if still else self._center_of(obj.data), rounds)
        shape = self._shape("bezierCurve" if curve.by_handles else "nurbsCurve", made, obj, owner=owner)
        self.ma.put(shape, "cc", *curve.words(), kind="nurbsCurve")
        return shape

    @contextlib.contextmanager
    def _drawn_mesh(self, obj: Any, whole: bool = False) -> Iterator[Tuple[Any, List[Any]]]:
        """As :meth:`Meshes.mesh`, its faces cut where they are asked to be."""
        import bpy

        with self.meshes.mesh(obj, whole) as (mesh, slots):
            if not self.triangulate or not len(mesh.polygons):
                yield mesh, slots
                return
            cut = mesh.copy()
            try:
                MaMaking.cut(cut)
                yield cut, slots
            finally:
                bpy.data.meshes.remove(cut)

    @contextlib.contextmanager
    def _faced(self, mesh: Any, cut_down: bool = True) -> Iterator[Tuple[Any, Any]]:
        """``(*mesh* less the points no face has, the numbers in it of those it keeps)``: Maya
        opens a mesh that holds one as a file it could not read whole. ``(*mesh*, None)``
        where it holds none, or no face, or is not to be *cut_down*: a deformer counts them all."""
        import bmesh
        import bpy

        kept = np.unique(self.rows(mesh.loops, "vertex_index", 1, "i4"))
        if not cut_down or len(kept) in (0, len(mesh.vertices)):
            yield mesh, None
            return
        faced, cut = mesh.copy(), bmesh.new()
        try:
            cut.from_mesh(faced)
            bmesh.ops.delete(cut, geom=[point for point in cut.verts if not point.link_faces], context="VERTS")
            cut.to_mesh(faced)
            yield faced, kept
        finally:
            cut.free()
            bpy.data.meshes.remove(faced)

    def _mesh(self, node: Stated, made: Any) -> None:
        obj, ma, shows = node.obj, self.ma, self._shows(node)
        arms = self._arms(node)
        skins = [m for m in obj.modifiers if m.type == "ARMATURE" and m.object in self._sent]
        behind = [m.object.name for m in obj.modifiers if m.type == "ARMATURE" and self.states.on(m) and m.object is not None and m.object not in self._sent]
        if behind and not skins:
            self.notices.append(f"{obj.name}: its armature {behind[0]} is not among what is sent, so no joint bends it there: send the two together.")
        if skins and not arms:  # no skin holds what binds it by no group: none made yet, or bone envelopes alone
            self.notices.append(f"{obj.name}: its Armature modifier binds it by no vertex group of a bone that deforms, so it is stated with no skin.")
        elif any(self.states.on(m) and self._envelope(m) is None for m in skins):
            self.notices.append(f"{obj.name}: its skin moves all of it: Maya's has no vertex group that holds one to a part.")
        bends = {} if node.shown or shows else self.bends.of(obj)
        whole = self._drawn_whole(node)
        key = (obj, "whole") if whole else self._drawn_key(shows or obj)
        shape = self._shapes.get(key)
        if shape is None and key is obj and obj.type == "MESH" and obj.data.users > 1 and not (arms or bends or obj.data.shape_keys or obj in self._reshaped):
            held = self.smooth(obj)  # shaped, and so not its data's: another of that may be shaped to the same
            key = self.meshes.first_alike(obj, held and (held.how, held.worn, Smooths.look(obj)))
            shape = self._shapes.get(key)
            if shape is not None:
                self._count_lost(obj)
        self._draws.setdefault(shows or obj, key)
        if bends and shape is None and not arms and all(self.states.off(bend.modifier) for bend in bends.values()) and any(held.data == obj.data and held is not obj and Instances.source(held) is not obj for held in self.sent):
            self._unshared[self.called(obj)] = [*bends]
        slots = [slot.material for slot in obj.material_slots]
        binding = [m for m in obj.modifiers if m.type == "ARMATURE" and self.states.on(m)]  # before the mesh is read without them
        if shape is None:
            if not node.shown or whole or obj not in self._sent:
                self._count_lost(obj, whole)
            if arms and self._after_skin(obj) and not self.meshes.carries(obj, self._after_skin(obj)):
                self._shaped_after[self.called(obj)] = [m.name for m in self._after_skin(obj)]
            for name in (name for name, bend in bends.items() if getattr(bend, "kind", "") and isinstance(bend, Mushed) and not self.states.off(bend.modifier)):
                self._nears.setdefault(self.called(obj), []).append(name)
            with self._drawn_mesh(obj, whole) as (drawn, slots), self._faced(drawn, not bends) as (mesh, kept):
                if len(mesh.vertices) and not len(mesh.polygons):  # Maya has no mesh without a face
                    self._wires(obj, made, mesh, key)
                    if self._shapes[key]:
                        self._own(self._shapes[key][0], mesh)
                    if arms or bends or mesh.shape_keys:
                        self._unwired.setdefault(self.called(obj), []).append("what deforms them")
                    return
                shape = self._shapes[key] = self._shape("mesh", made, obj, 'setAttr ".vir" yes', 'setAttr ".vif" yes')
                keyed = mesh.shape_keys and len(mesh.shape_keys.key_blocks) > 1
                reshaped = self._reshaped.pop(key, None)
                if reshaped and kept is not None:
                    reshaped = reshaped[0][:, kept], reshaped[1]
                held = shape
                if keyed or arms or reshaped or bends:  # what its deformers read, and no one sees
                    held = ma.make("mesh", f"{shape.name}Orig", made, 'setAttr -k off ".v"', 'setAttr ".io" yes')
                    self._sets(shape, mesh)
                starts, split = self._begun(obj.data, mesh, held is not shape)
                # Maya turns the normals a file holds with a skin's joints, and with nothing else.
                weighed = self._geometry(held, mesh, held is not shape and not mesh.has_custom_normals, obj.data, starts)
                if mesh.has_custom_normals and (keyed or reshaped or any(not isinstance(bend, Eased) for bend in bends.values())):
                    self._shaded[self.called(obj)] = "shape keys" if keyed else "a deformer"
                if held is not shape:
                    self.parts.weigh(shape, weighed)
                self._own(shape, mesh)
                self._preview(shape, mesh, obj)
                last = self._contain("What bends the points", node, self.moved_by, made, shape, held, (held, "w"), obj, mesh, bends, arms, binding, reshaped, kept, instead=lambda *_given: (held, "w"))
                if held is not shape:
                    ma.wire(*(last if last[0] is not held else (held, "o")), shape, "i")
                if split is not None:
                    self.parts.part(shape, split)
                self._worn_faces[shape.id] = self.rows(mesh.polygons, "material_index", 1, "i4")
                if self.meshes.shaped(obj, whole):  # nodes may give its faces materials it has no slot for
                    self._worn_slots[shape.id] = slots
                if held is shape:
                    self._wires(obj, made, drawn, (key, "loose"), kept)
                elif len(np.unique(self.rows(drawn.loops, "edge_index", 1, "i4"))) < len(drawn.edges):
                    self._unwired[self.called(obj)] = ["edges a deformer moves"]
                alone = () if kept is None else np.setdiff1d(np.arange(len(drawn.vertices)), np.union1d(kept, self.rows(drawn.edges, "vertices", 2, "i4")))
                if len(alone) and held is shape:
                    center = self._center_of(obj.data)
                    places = self.rows(drawn.vertices, "co", 3, "f4").reshape(-1, 3)[alone].astype("f8") + (0.0 if center is None else center)
                    ma.give_array(shape, ptk.MaNodes.UNJOINED, np.column_stack([alone, places]).ravel().tolist())
                elif len(alone):
                    self._unwired.setdefault(self.called(obj), []).append("points no edge has")
        elif isinstance(shape, list):  # edges alone
            self._drawn_already(key, made)
            return
        else:
            ma.hang(shape, made)
            self._drawn_already((key, "loose"), made)
        faces = self._worn_faces[shape.id]
        if shows is None:
            slots = self._worn_slots.get(shape.id, slots)
        elif len(faces) == len(obj.data.polygons):
            faces = self.rows(obj.data.polygons, "material_index", 1, "i4")
        self._wear(made, shape, slots if self.materials else [], faces, obj.data)

    def moved_by(
        self, made: Any, shape: Any, held: Any, last: Tuple[Any, str], obj: Any, mesh: Any, bends: Mapping[str, Any], arms: Sequence[Any], binding: Collection[Any],
        reshaped: Any = None, kept: Any = None,
    ) -> Tuple[Any, str]:  # fmt: skip
        """What gives the points of *obj* on once all that moves them has, over what *last* gives
        of *held*, its shape before that: its shape keys, what was sampled of it (*reshaped*), then
        each modifier in its place among them, one of *bends* (``Bends.state``) or of *binding*, which
        bind it to *arms*. *kept*: as :meth:`_keys` takes it."""
        keyed = mesh.shape_keys and len(mesh.shape_keys.key_blocks) > 1
        late = self.bends.late.nodes(obj, bends, [key.name for key in mesh.shape_keys.key_blocks[1:]]) if keyed else {}
        if "" in late:
            last = self._keys(held, last, obj, mesh, *late[""], kept=kept)
        if reshaped:
            last = self.parts.shapes(held, last, made.name, *reshaped, range(self.span[0], self.span[1] + 1))
        skins, steps = list(arms), []
        for modifier in obj.modifiers:  # each in its place among them
            if modifier.name in bends or modifier in binding and modifier.object in skins:
                steps.append(modifier)
                skins = [arm for arm in skins if modifier.name in bends or arm != modifier.object]
        for modifier in steps:
            if modifier.name in late:
                last = self._keys(held, last, obj, mesh, *late[modifier.name], named=modifier.name, kept=kept)
            elif modifier.name not in bends:
                bound = self._skin(made, held, last, obj, mesh, modifier)
                if bound is not last:  # else it moves nothing, in whatever part
                    self.bends.skins.state(obj, bends, bound[0])
                    self.bends.note(modifier, bound[0])
                last = bound
            elif modifier is steps[-1] and getattr(bends[modifier.name], "kind", "") == "moved":
                self.bends.late.nudge(shape, "pt" if shape.type == "mesh" else "cp", bends[modifier.name])  # the shape's own
            else:
                last = self.bends.state(obj, modifier, held, last)
        return last

    def _drawn_key(self, obj: Any) -> Any:
        """What the shape that draws *obj* is one of: *obj* alone where something shapes or
        deforms it, else its data, whose shape every object that has it shows, each as smooth
        (:meth:`smooth`): Maya says that of the shape."""
        node = self.nodes.get(obj)
        deformed = node is not None and (self._arms(node) or self.bends.of(obj))
        if deformed or self.meshes.shaped(obj):
            return obj
        held = self.smooth(obj)
        if held is not None:
            return obj.data, held.how, held.worn, Smooths.look(obj)
        surface = self.surfaces.look(obj)
        return (obj.data, surface) if surface else obj.data

    def _smoothed_apart(self) -> Dict[str, List[str]]:
        """``{an object's name: what smooths it}`` of each that is not as smooth as most others of
        its mesh, and so states one of its own (:meth:`_drawn_key`)."""
        looks: Dict[Any, Dict[Any, List[Any]]] = {}
        for obj, key in self._draws.items():
            data = key[0] if isinstance(key, tuple) else key
            if obj.type == "MESH" and data == obj.data:
                looks.setdefault(data, {}).setdefault(key, []).append(obj)
        apart = [obj for held in looks.values() for objects in sorted(held.values(), key=len, reverse=True)[1:] for obj in objects]
        return {self.called(obj): [m.name for m in obj.modifiers if m.show_viewport or m.show_render] or "no modifier" for obj in apart}

    def _shows(self, node: Stated) -> Optional[Any]:
        """The object sent whose deformed mesh *node*'s object draws (``Instances``), where the
        file holds that mesh as it draws it."""
        source = Instances.source(node.obj) if not node.bone and not node.shown else None
        return source if source is not None and self._same_place(source) else None

    def _drawn_whole(self, node: Stated) -> bool:
        """Whether *node*, which stands only through one sent, is stated as its mesh stands,
        with what deforms it: the file holds that beside its own node, whose shape draws this
        one too where that node stands as the object does (:meth:`_same_place`)."""
        obj = node.obj
        if not node.shown or obj.type != "MESH" or not any(m.show_viewport and self.stated(m) and not self.stated(m, True) for m in obj.modifiers):
            return False
        return not self._same_place(obj)

    def _same_place(self, obj: Any) -> bool:
        """Whether the file holds *obj*, deformed, on a node that stands where *obj* does: its
        points are then the same measured from either."""
        node = self.nodes.get(obj)
        if node is None or node.base is not None or node.pivot is not None:
            return False
        return not any(m.show_viewport and Carried.is_effect(m) for m in obj.modifiers)

    def _count_lost(self, obj: Any, whole: bool = False) -> None:
        """Note what the mesh stated of *obj* does not say of it (*whole*: stated with what
        deforms it)."""
        name = self.called(obj)
        made_by = self.meshes.shapers(obj, whole)
        if Deformation.absolute(obj):
            made_by.insert(0, "absolute shape keys")
        elif made_by and obj.type == "MESH" and obj.data.shape_keys and (whole or not self.meshes.live(obj)):
            made_by.insert(0, "shape keys")
        if obj.type != "MESH":
            self._applied[name] = [obj.type.lower(), *made_by]
            return
        if made_by:
            self._applied[name] = made_by
        mesh = obj.data
        drawn = {*(held.name for held in mesh.uv_layers), *(held.name for held in self._colors(mesh))}
        drawn |= {f"{held}.{ptk.MaMesh.UNMAPPED}" for held in drawn}
        drawn |= self.surfaces.own(obj)
        drawn |= {MOVES.attribute(held.modifier, "moves") for held in self.bends.of(obj).values() if getattr(held, "kind", "") in ("moved", "shape")}
        own = [held.name for held in mesh.attributes if not (held.is_internal or held.is_required or held.name in self.KEPT or held.name in drawn)]
        if own:
            self._unkept[name] = own

    @staticmethod
    def _colors(mesh: Any) -> List[Any]:
        """*mesh*'s colors, the active first."""
        colors = [held for held in mesh.color_attributes if held.domain in ("CORNER", "POINT")] if len(mesh.loops) else []
        return sorted(colors, key=lambda held: held.name != mesh.color_attributes.active_color_name)

    def _sets(self, shape: Any, mesh: Any) -> None:
        """What *mesh*'s UV and color sets are called."""
        uvs = list(mesh.uv_layers) if len(mesh.loops) else []
        used = mesh.uv_layers.active.name if uvs and mesh.uv_layers.active else ""
        self.parts.sets(shape, [held.name for held in uvs], [held.name for held in self._colors(mesh)], used)

    def _lays(self, data: Any) -> bool:
        """Whether a constraint lays something on an object that draws *data*
        (``RigGraphExtractor.lays_on``)."""
        import bpy

        if self._surfaces is None:
            owners = (owner for obj in bpy.data.objects for owner in (obj, *(obj.pose.bones if obj.pose else ())))
            self._surfaces = {on.data for owner in owners for con in owner.constraints if (on := RigGraphExtractor.lays_on(con)) is not None}
        return data in self._surfaces

    def _begun(self, data: Any, mesh: Any, deforms: bool) -> Tuple[Any, Optional[int]]:
        """``(the corner of *mesh* each corner stated is, how it is to be parted for Maya to
        part its faces of four corners as Blender does)``, the last ``None`` where it does by
        itself: a face that starts a corner on starts where it did (``ptk.MaMesh.turn``).
        Asked only of a mesh something is laid on, *data* what its object draws: Maya parts
        such a face by its shape, which *deforms* may change, or as the mesh says
        (``ptk.MaSurface.split``)."""
        rows, split = self.rows, ptk.MaSurface.SPLIT
        marks, said = mesh.attributes.get(split), data.get(split)
        if marks is None and not self._lays(data):
            return slice(None), None
        four = rows(mesh.polygons, "loop_total", 1, "i4") == 4
        turned = np.zeros(four.sum(), bool) if marks is None else rows(marks.data, "value", 1, "?")[four]
        quads = rows(mesh.polygons, "loop_start", 1, "i4")[four][:, None] + np.arange(4)
        by = ptk.MaSurface.SPLITS.index(said) if said in ptk.MaSurface.SPLITS else 2
        starts = np.arange(len(mesh.loops))
        starts[quads[turned]] = np.roll(quads[turned], 1, axis=1)
        points, loops = rows(mesh.vertices, "co", 3, "f4").reshape(-1, 3), rows(mesh.loops, "vertex_index", 1, "i4")[starts][quads]
        bent = ptk.MaSurface.bent(points, loops)
        same = lambda split: np.array_equal(ptk.MaSurface.across(points, loops, split)[bent], ~turned[bent])  # noqa: E731
        if not deforms and same(2):  # nothing has it say otherwise
            return starts, None
        if same(by) and not (deforms and marks is None and by == 2):
            return starts, None if deforms else by
        return slice(None), 1  # from its first corner to its third, as Blender does

    def _geometry(self, shape: Any, mesh: Any, deforms: bool, data: Any = None, starts: Any = slice(None)) -> int:
        """*mesh*'s points, edges, faces, UV sets, colors and creases, and its normals as far
        as Maya does not give them by itself; how its faces are weighed for those is
        returned (``ptk.MaParts.mesh``, *deforms* too). *data*: what its object draws, whose
        points are measured back from the point it turns about. *starts*: the corner each
        corner stated is (:meth:`_begun`)."""
        ma, rows = self.ma, self.rows
        ends = rows(mesh.edges, "vertices", 2, "i4").reshape(-1, 2)
        corners, sides = rows(mesh.loops, "vertex_index", 1, "i4")[starts], rows(mesh.loops, "edge_index", 1, "i4")[starts]
        totals = rows(mesh.polygons, "loop_total", 1, "i4")
        self._sets(shape, mesh)
        hard = self._hard(mesh, sides)
        used = np.unique(sides)  # an edge no face has is not one of a Maya mesh
        ends, sides, soft = ends[used], np.searchsorted(used, sides), ~hard[used]

        def kept(name: str, values: Any, at: Any, bare: Sequence[float]) -> Tuple[Any, Any]:
            """The set *name* without the corners it left out in the file that still are as they landed, *bare*:
            of a UV set, which has all of a face or none in Maya, those of a face that is so whole."""
            marks = mesh.attributes.get(f"{name}.{ptk.MaMesh.UNMAPPED}")
            if marks is None or (marks.domain, marks.data_type) != ("CORNER", "BOOLEAN"):
                return values, at
            left = rows(marks.data, "value", 1, "?")[starts] & (values == np.array(bare, "f4")).all(axis=1)[at]
            if bare is MaMaking.UNPLACED:
                left = np.repeat(np.logical_and.reduceat(left, np.cumsum(totals) - totals), totals)
            return self.parts.without(values, at, left)

        uvs, colors = [], []
        for held in mesh.uv_layers if len(corners) else ():
            values, at = np.unique(rows(held.uv, "vector", 2, "f4").reshape(-1, 2)[starts], axis=0, return_inverse=True)
            uvs.append(kept(held.name, values, at.ravel(), MaMaking.UNPLACED))
        for held in self._colors(mesh):
            fine = held.data_type == "FLOAT_COLOR"
            values, at = np.unique(rows(held.data, "color" if fine else "color_srgb", 4, "f4").reshape(-1, 4), axis=0, return_inverse=True)
            if fine:  # Blender's own way to sRGB is off by one part in 20,000
                values = np.array([ptk.Color.srgb_from_linear(value) for value in values.tolist()], "f4")
            colors.append(kept(held.name, values, at.ravel()[corners if held.domain == "POINT" else starts], MaMaking.UNPAINTED))
        turned = ends[sides, 0] != corners
        held = rows(mesh.corner_normals, "vector", 3, "f4").reshape(-1, 3)[starts] if len(corners) else None
        points = self.centered(data, rows(mesh.vertices, "co", 3, "f4").reshape(-1, 3)).ravel()
        weighed = self.parts.mesh(shape, points, ends, soft, np.where(turned, ~sides, sides), totals, uvs, colors, held, deforms)

        def creased(short: str, of: str, sharp: Any) -> None:
            at = np.flatnonzero(sharp)
            if len(at):
                said = " ".join(f"{i} {v:.9g}" for i, v in zip(at.tolist(), ptk.MaSmooth.level(sharp[at]).tolist()))
                ma.say(shape, f'setAttr ".{short}" -type "dataPolyComponent" Index_Data {of} {len(at)} {said}')

        crease = mesh.attributes.get("crease_edge")
        if crease is not None:
            creased("cd", "Edge", rows(crease.data, "value", 1, "f4")[used])
        crease = mesh.attributes.get("crease_vert")
        if crease is not None:
            creased("cvd", "Vertex", rows(crease.data, "value", 1, "f4"))
        return weighed

    def _hard(self, mesh: Any, sides: Any) -> Any:
        """Whether each edge of *mesh* is hard: marked so, or one of a face shaded flat;
        *sides*: the edge at each face corner."""
        hard = np.zeros(len(mesh.edges), bool)
        for name, of, width in (("sharp_edge", np.arange(len(hard)), 1), ("sharp_face", sides, self.rows(mesh.polygons, "loop_total", 1, "i4"))):
            sharp = mesh.attributes.get(name)
            if sharp is not None:
                hard[of[np.repeat(self.rows(sharp.data, "value", 1, "?"), width)]] = True
        return hard

    def _preview(self, shape: Any, mesh: Any, obj: Any) -> None:
        """Have *shape*, whose cage is *mesh*, show it as smooth as *obj* does (:meth:`smooth`):
        by the settings a landing kept on the mesh where they still say so. One of those that
        its shape is not shown by there (its preview, with something standing on the cage) says
        that something does. What the modifier has set besides rides the shape by name."""
        held = self.smooth(obj)
        if held is None:
            return
        sides, words = self.rows(mesh.loops, "edge_index", 1, "i4"), ptk.MaSmooth
        hard = words.parted(self._hard(mesh, sides), sides)
        ridden = {name: mesh[name] for name in words.NAMES if name in mesh.keys()}
        laid = "displaySmoothMesh" in ridden
        told = held.how.told(ridden, hard, laid)
        for name in {**ridden, **told}:
            self.ma.put(shape, name, told.get(name, words.made(name)))
        for name, value in Smooths.said(held, words.of(told, hard, laid)):
            self.ma.give(shape, name, value)
        name = self.called(obj)
        self._previews.append((shape, name, held.how))
        if held.modifier.use_limit_surface and max(held.how[:2]):
            self._limited_to[name] = [held.modifier.name]
        flat = mesh.attributes.get("sharp_face")
        flat = self.rows(flat.data, "value", 1, "?") if flat is not None else np.zeros(1, bool)
        if flat.all():
            self.ma.give(shape, Smooths.FLAT, True)
        if held.shades or flat.any():
            self._unshaded[name] = [*held.shades, *(["faces shaded flat"] if flat.any() else [])]

    def _stood_by_cage(self) -> None:
        """Say of each shape shown smooth here that something of the file stands on that it is
        shown so: what stands on it does so by its cage in Maya, so a reader shows that."""
        words, near = ptk.MaSmooth, {}
        for shape, name, how in self._previews:
            if how.shown and words.laid_on(self.ma, shape):
                near[name] = ["its cage"]
                self.ma.give(shape, words.HIDDEN, True)
                if how.rendered:
                    self.ma.give(shape, next(iter(Smooths.takes({f"{words.LED}ShowRender": True}))), True)
        if near:
            self.notices.append(ptk.MaUnread.told(near, "mesh holds", "meshes hold", "what stands on it by another surface than the smooth one shown here"))

    # ------------------------------------------------------------------ what moves a mesh
    def _keys(self, held: Any, last: Tuple[Any, str], obj: Any, mesh: Any, wanted: Sequence[str], lives: Sequence[Any] = (), named: str = "", kept: Any = None) -> Tuple[Any, str]:
        """The shape keys of *obj* that are *wanted*, over what *last* gives of *held*: each blend shape
        they are (``ShapeWeights.sets``, :meth:`_key_set`), the first called *named* where that is not
        the first of *obj*."""
        block = obj.data.shape_keys
        for at, one in enumerate(ShapeWeights.sets(block, wanted)):
            one = one._replace(called=named) if named and not at and block in self.targets else one
            last = self._key_set(held, last, obj, mesh, one, [live for live in lives if live.key in one.names], kept)
        return last

    def _key_set(self, held: Any, last: Tuple[Any, str], obj: Any, mesh: Any, one: ShapeSet, lives: Sequence[Any], kept: Any) -> Tuple[Any, str]:
        """Each shape key of *obj* that is of *one* as a target of one blend shape called as that is
        (nothing, or Blender's own name for a block of them, ``Key``, as Maya calls one), with its
        vertex group as the target's own weights, those hidden as targets hidden, and what plays the
        mute of the others, or switches them off for good, as the node state of them all; one that is
        an in-between of another (``ShapeWeights.steps``), as that target's shape on its way; one of *lives*, the mesh
        that says (``LateStating.owe``). *kept*: which of its points *mesh* has, where not all
        (:meth:`_faced`)."""
        block, blocks = obj.data.shape_keys, mesh.shape_keys.key_blocks
        played = self.values.get(block)
        if obj.show_only_shape_key:
            self.notices.append(f"{obj.name}: its shape keys play together: Maya has no pin that shows one alone.")
        wanted, own, steps = one.names, CoreUtils.strip_dup_suffix(one.called) or "Key", ShapeWeights.steps(block)
        moved = {**{key.name: (at, moves) for key, at, moves in self.moves(mesh)}, **self.bends.late.moves(self.bends.of(obj))}
        masks = {} if self.meshes.live(obj) else self.masks(obj)  # what goes through modifiers is held to its group already
        if obj in self.hooks.told:
            moved, masks = self.hooks.follow(obj, moved, masks)
        beside = {name for _last, others in steps.values() for name in others}
        targets = [
            (name, *held, blocks[name].value, None if played is None else played[1:, blocks.find(name)]) for name, held in moved.items() if name not in beside and name in wanted
        ]
        keys = {key.name: self._keys_of(block, key) for key in blocks} if self.span else {}
        named = "blendShape#" if own == "Key" else ptk.MaText.spelled(own)
        keys = {name: curves for name, curves in keys.items() if curves}
        plays = next((name for name in wanted if isinstance(ShapeWeights.hidden(block.key_blocks[name]), str)), None)
        count = {"MESH": lambda: len(mesh.vertices), "LATTICE": lambda: math.prod(self.hooks.told[obj].divisions)}.get(obj.type, lambda: len(Curves.shape(Curves.splines(mesh)[0]).points))()
        shapes = {name: self._along(moved, name, *held, count) for name, held in steps.items()}
        if kept is not None:
            masks = {name: (group, shares[kept]) for name, (group, shares) in masks.items()}
        words = ShapeWeights.words(block)
        said = {name: self._key_settings(block, block.key_blocks[name], words, values if values is not None and len(values) else (now,), keys.get(name, ())) for name, _at, _far, now, values in targets}
        share = next((live.share for live in lives), 1.0)  # its envelope, of which each other key is told already
        if share != 1.0:
            targets = [(name, at, far / share, *rest) for name, at, far, *rest in targets]
            shapes = {name: [(full, at, far / share, step) for full, at, far, step in rows] for name, rows in shapes.items()}
        shapes.update((live.key, ()) for live in lives)
        blend, out = self.parts.targets(held, last, named, targets, self.frames, keys, masks, one.hidden, shapes, said)
        if one.groups:
            ptk.MaBlendShape.state_groups(self.ma, blend, one.groups, [target[0] for target in targets])
        if one.off:
            self.states.say(blend, (1.0,), off=one.off)
        elif plays is not None:
            rows, at = self.values.get(("mutes", block)), blocks.find(plays)
            self.states.say(blend, (float(blocks[at].mute),) if rows is None else rows[:, at], self.replays.keys(block, blocks[at].path_from_id("mute")) if self.span else ())
        if share != 1.0:
            self.ma.put(blend, "en", share)
        if any(live.world for live in lives):
            self.ma.put(blend, "or", 0)
        for live in lives:
            self.bends.late.owe(blend, next(at for at, target in enumerate(targets) if target[0] == live.key), live)
        if own != "Key":
            self._name(blend, own)
        if block.reference_key.name != "Basis":  # as Blender names one
            self.ma.give(blend, ptk.MaNodes.REST_SHAPE, block.reference_key.name)
        plugs = {block.key_blocks[target[0]].path_from_id("value"): f"weight[{index}]" for index, target in enumerate(targets)}
        self.targets.setdefault(block, []).append((blend, plugs))
        return blend, out

    @staticmethod
    def _key_settings(block: Any, key: Any, words: Mapping[str, str], values: Any, curves: Iterable["ptk.KeyCurve"]) -> Dict[str, Any]:
        """What only Blender sets of the shape key *key* of *block* (``Settings.said``), and the
        one of *words* it is told from: not the ends of a slider a landing leaves so, by what a
        driver says last of all or by the *values* and the *curves* that play."""
        plays = NodeSwitches.plays(block, key.path_from_id("value"))
        if getattr(plays, "driver", None) is not None:
            landed = key.slider_min, key.slider_max
        else:
            values = [*values, *(point.value for curve in curves for point in curve.keys)]
            landed = ShapeWeights.opened(float(min(values)), float(max(values)))
        to = words.get(key.relative_key.name)
        return {**dict(Settings.said(key, dict(zip(("slider_min", "slider_max"), landed)))), **({Settings.RELATIVE: to} if to else {})}

    def _keys_of(self, block: Any, key: Any) -> List["ptk.KeyCurve"]:
        """The curves set on the value of the shape key *key* of *block*, each held as its slider
        holds it."""
        curves = self.replays.keys(block, key.path_from_id("value"))
        with contextlib.suppress(ValueError):  # one no curve is, held so: it lands as it plays
            return [curve.within(key.slider_min, key.slider_max) for curve in curves]
        return curves

    @staticmethod
    def _along(moved: Dict[str, Tuple[Any, Any]], name: str, last: float, others: Dict[str, float], count: int) -> List[Tuple[float, Any, Any, str]]:
        """Each shape of the target *name* of a mesh of *count* points (``ptk.MaParts.targets``'
        *steps*), its own told from where it is whole at *last* and each of *others* where that is,
        of how far each key moves the points it does (*moved*)."""

        def whole(key: str) -> Any:
            rows = np.zeros((count, 3))
            rows[moved[key][0]] = moved[key][1]
            return rows

        called = {full: key for key, full in others.items()}
        out = []
        for full, rows in ptk.MaShapeWeights.together(last, whole(name), [(full, whole(key)) for key, full in others.items()]):
            at = np.flatnonzero(rows.any(axis=1))
            at = at if len(at) else np.zeros(1, "i8")
            out.append((full, at, rows[at], called.get(full, "")))
        return out

    def _reshape(self) -> None:
        """Sample each mesh something other than its joints and its keys reshapes; each that
        stands only through one sent with what deforms it (:meth:`_drawn_whole`)."""
        stated = dict.fromkeys(node.obj for node in self.nodes.values() if (node.obj in self._sent or not self._drawn_whole(node)) and self._shows(node) is None)
        # a curve a skin moves is stated with its skin (:meth:`_skinned_curve`)
        own = [obj for obj in stated if self._skin_of(obj) is None]
        live = [obj for obj in own if self.meshes.live(obj)]
        with self.meshes.at_rest(live):
            self._sampled("own", own, self.stated, lambda obj: obj, live)
        self._sampled("whole", [node.obj for node in self.nodes.values() if self._drawn_whole(node)], lambda modifier: self.stated(modifier, True), lambda obj: (obj, "whole"))

    def _sampled(self, which: str, objects: List[Any], stated: Callable[[Any], bool], key: Callable[[Any], Any], rest: Sequence[Any] = ()) -> None:
        """Take in the shapes of each of *objects* that what is not *stated* reshapes, for its shape *key* names:
        those :attr:`seen` has of *which*, where they were sampled by all these are, their keys at *rest* too."""
        by = [(obj, *((modifier.name, stated(modifier)) for modifier in obj.modifiers)) for obj in objects], list(rest), self.states.on_meanwhile()
        if self.seen.shapes.get(which, (None,))[0] != by:
            self.seen.shapes[which] = by, self._sampled_anew(objects, stated, key)
        shapes, told = self.seen.shapes[which][1]
        self._reshaped.update(shapes)
        self.notices += told

    def _sampled_anew(self, objects: List[Any], stated: Callable[[Any], bool], key: Callable[[Any], Any]) -> Tuple[Dict[Any, Tuple[Any, Any]], List[str]]:
        """``({the shape *key* names of each of *objects* that what is not *stated* reshapes: (its shapes, how much of
        each plays)}, what is told of them)``, sampled as the scene plays."""
        found: Dict[Any, Tuple[Any, Any]] = {}
        if not objects:
            return found, []
        named = {obj: self._sole(obj) for obj in objects}
        known = {name: obj for obj, name in named.items()}
        moving, sample = Deformation.over(*self.span, objects, stated=stated, named=named)
        still = {name: why for name, (_by, why) in moving.items() if why}
        sampled, refused = sample([name for name in moving if name not in still])
        still.update(refused)
        told = [f"{name} is as it stands {ptk.MaUnread.HELD_AT}, its {', '.join(moving[name][0])} left out: {why}" for name, why in still.items()]
        while sampled:
            name, held = sampled.popitem()
            rest = held["rest"]
            within = self.NEAR * float(np.linalg.norm(np.ptp(rest, axis=0))) if len(rest) else 0.0
            weights, shapes, off = ptk.PointMotion.shapes(held["points"] - rest, within)
            if len(shapes):
                shapes.flags.writeable = weights.flags.writeable = False  # another round's too
                found[key(known[name])] = shapes, weights
            if off > within:
                told.append(f"{name} plays near the scene's, up to {off:.3g} of its units off")
        return found, told

    def _skin(self, made: Any, held: Any, last: Tuple[Any, str], obj: Any, mesh: Any, worn: Any) -> Tuple[Any, str]:
        """*obj* bound by its modifier *worn* to its influences on the armature that names
        (:meth:`ScenePlaces._influences`), where both rest."""
        arm = worn.object
        weights = self.weights(obj, mesh, arm) or self._near_weights(obj, mesh, arm)
        if not weights:  # it moves nothing here either
            return last
        # A helper of a rig's build binds only what it weighs.
        held_by = {bone: self.joint_of(arm, bone.name) for bone in self._influences(obj, arm)}
        bones = [bone for bone, node in held_by.items() if node and (bone.name in weights or not self._helps(node))]
        # One that takes nothing of what it hangs under is placed by its channels alone
        # (:attr:`Stated.base`): bound through what that leaves, its joints move it as here.
        node, base = self.nodes.get(obj), self._through(obj)
        begun, stands = self._since_begun(arm), self._stood(obj)  # one that goes along with its armature is told where the two begin, as its bind pose is
        along = np.abs((begun - self._since_begun(obj)) @ stands).max() <= ptk.PlacedNodes.STOOD * max(1.0, float(np.abs(stands).max()))
        told = self.own_move(obj) is not None and self._space(obj) is None  # the place its skin counts from is the file's own word: what it draws goes by it
        begun = begun if along and not told and np.array_equal(base, np.eye(4)) else np.eye(4)
        places = {held_by[bone]: begun @ self._bound_by(arm, bone.name) for bone in bones}
        moving = [(self.made[held_by[bone]], places[held_by[bone]], weights.get(bone.name, ((), ()))) for bone in bones]
        for index, bone in enumerate(bones):
            along = self._places_along(held_by[bone]) if bone.name in weights and held_by[bone].bone == bone else ()
            if along:  # its joint is bound still, and moves nothing by itself
                shared = BendyBones.shares(held_by[bone].owner, *moving[index][2], self._back(self._armature_at(held_by[bone])) @ self._stood(obj), mesh)
                moving[index] = (*moving[index][:2], ((), ()))
                moving += [(joint, begun @ rest, share) for (joint, rest), share in zip(along, shared)]
        rows: List[List[str]] = [[] for _ in mesh.vertices]
        for index, (_joint, _rest, share) in enumerate(moving):
            for point, weight in zip(*share):
                rows[point] += (str(index), f"{weight:.9g}")
        joints = [(joint, (self._back(rest) @ base).T) for joint, rest, _share in moving]
        stands = self._back(base) @ begun @ stands
        if node is not None and node.pivot is not None:  # its node stands at its own point (``Stated.pivot``)
            stands = stands @ self._moved(-node.pivot[0])
        stands = stands.T
        if self.volume(obj, arm) and any(itertools.starmap(self._is_sized, places.items())):
            self._nears.setdefault(self.called(obj), []).append("Preserve Volume of bones that are sized")
        # Named as the modifier that binds it; Blender's own name for one is Maya's.
        said = CoreUtils.strip_dup_suffix(worn.name)
        name = "skinCluster1" if said == "Armature" else ptk.MaText.spelled(said)
        settings, space = self.skin_set(obj, said), self._space(obj)
        if space is not None:
            settings["relativeSpaceMode"] = ptk.MaSkin.CUSTOM
        elif self.strays(obj):
            settings["relativeSpaceMode"] = ptk.MaSkin.LOCAL
        share = self._envelope(worn)
        if share is not None and worn.vertex_group:
            settings["envelope"] = share
        locked = {index for index, bone in enumerate(bones) if obj.vertex_groups[bone.name].lock_weight}
        mixed = f"{said}.{ptk.MaSkin.MIXED}"  # none painted: each point takes all of the second method (``Shares.paint``)
        blends = () if settings.get("skinningMethod") != 2 else Shares.of(obj, mixed) if mixed in obj.vertex_groups else np.ones(len(mesh.vertices))
        out = self.parts.skin(held, last, name, joints, rows, self._bound(base, places), stands, self.volume(obj, arm), settings=settings, locked=locked, blends=blends)
        if space is not None:
            self.ma.wire(self.made[space], "wm", out[0], "relativeSpaceMatrix")
        elif self.strays(obj):
            self._take_standing(out[0], made, self.made.get(self.nodes.get(arm)), begun)
        return out

    def _envelope(self, worn: Any) -> Optional[float]:
        """How much of the way its bones take each point the Armature modifier *worn* goes, all of
        it but by a vertex group; ``None`` where that is not one share of each, or the mesh is
        carried along with its bones: the way there starts where it was bound, in Maya."""
        obj = worn.id_data
        held = Shares.of(obj, worn.vertex_group, worn.invert_vertex_group) if worn.vertex_group in obj.vertex_groups else np.ones(1)
        carried = len(held) and held[0] != 1.0 and self._placed_apart(obj, None) and not self.strays(obj)
        return None if not len(held) or np.ptp(held) or carried else float(held[0])

    def _is_sized(self, bone: Stated, bound: Any) -> bool:
        """Whether the bone of *bone* is ever of another size than it was *bound* in."""
        moves = np.asarray(bone.world, "f8")[:, :3, :3] @ self._back(bound)[:3, :3]
        return bool(np.abs(np.linalg.norm(moves, axis=1) - 1.0).max() > 1e-4)

    def _armature_at(self, node: Stated) -> Any:
        """Where the armature of *node*'s bone stands where its joints were bound."""
        return self._rest(node.obj, node.bone, stands=self._stood_at(node.obj)) @ self._back(np.array(node.bone.matrix_local) @ np.array(NodeUtils.joint_turn(node.bone)))

    def _places_along(self, node: Stated) -> List[Tuple[Any, Any]]:
        """The joints along the bone of *node*, each with where it rests, where it moves a skin
        by its curve (``ptk.MaBendyBone``): made for the first skin that asks, and every other's."""
        if node not in self._bent_along:
            self._bent_along[node] = self._bend(node) if BendyBones.bends(node.bone) else []
        return self._bent_along[node]

    def _bend(self, node: Stated) -> List[Tuple[Any, Any]]:
        arm, reads, over = self._armature_at(node), [], self.made.get(self.nodes.get(node.obj))
        frame = arm if over is None else self._back(self._stands(over)) @ arm  # the armature, as what tells where a bone stands sees it
        unit, turns = float(np.linalg.norm(frame[:3, 0])), {}

        def held_by(pose: Any) -> Stated:
            held = self.nodes[node.obj, pose.name]
            if pose.name not in turns:
                turns[pose.name] = self._back(np.array(pose.bone.matrix_local)) @ self._back(arm) @ self._bound_at(held)
            return held

        def stands(pose: Any) -> Any:
            return self._bender.stand(reads, self.made[held_by(pose)], over, turns[pose.name])

        def read(pose: Any, name: str, at: Optional[int] = None) -> str:
            """The number *at* of the setting *name* of *pose*, where its joint has one."""
            made = self.made[held_by(pose)]
            if name == "scale":
                axes, bound = self._bender.axes(turns[pose.name])
                along = int(np.abs(axes[at]).argmax())
                said = self._bender.read(reads, made, f"s{'xyz'[along]}")
                return said if bound[along] == 1.0 else f"{said} / {float(bound[along])!r}"
            attr = Settings.called("PoseBone", name) + ("" if at is None else ptk.MaText.SLOTS[at])
            return self._bender.read(reads, made, attr) if self.ma.long(made, attr) else ""

        bone, pose = stands(node.owner), node.owner
        start, end = BendyBones.handles(pose, stands, frame)
        places = self._bender.build(self.made[node], reads, pose.bone.bbone_segments, pose.bone.length * unit, bone, start, end, BendyBones.settings(pose, read, unit), turns[pose.name])
        # Where a size over it that is not even skews a bone, a place, a turn and a size do not say
        # all of how it stands, and the law reads those alone.
        worlds = [self.nodes[node.obj, name].world for name in turns]
        if any(np.abs(self._parted(np.linalg.pinv(self.nodes[node.obj].world[:, :3, :3]) @ world[:, :3, :3])[1]).max() > 1e-4 for world in worlds):
            self._bent_near[f"{node.obj.name}.{pose.name}"] = "Bendy Bone"
        return list(zip(places, (arm @ np.array(pose.bone.matrix_local) @ rest for rest in BendyBones.rests(pose))))

    def _take_standing(self, skin: Any, made: Any, arm: Optional[Any], begun: Any) -> None:
        """Have *skin* take its mesh as the node *made* stands over that of its armature, *arm*,
        at each frame (``ptk.MaSkin.over``), as Blender's modifier does; over the world where the
        armature is no node of the file. Its joints are bound where the armature stands taken by *begun*."""
        ma = self.ma
        if arm is None:
            ma.wire(made, "wm", skin, "gm")
            return
        over = ma.make("multMatrix", ma.named_after("{}_over_{}_multMatrix1", made.name, arm.name))
        ma.wire(made, "wm", over, "i[0]")
        ma.wire(arm, "wim", over, "i[1]")
        self.parts.matrix(over, "i[2]", (begun @ self._stands(arm)).T)
        ma.wire(over, "o", skin, "gm")

    @staticmethod
    def _back(place: Any) -> Any:
        return ptk.MaParts.back(place)

    def _after_skin(self, obj: Any) -> List[Any]:
        """The modifiers of the skinned *obj* that shape it after its skin does, and that the
        file holds the work of alone: on the mesh as it was bound, for Maya bends it last."""
        last = max(at for at, modifier in enumerate(obj.modifiers) if modifier.type == "ARMATURE")
        return [modifier for modifier in list(obj.modifiers)[last + 1 :] if modifier.show_viewport and not self.stated(modifier)]

    def _near_weights(self, obj: Any, mesh: Any, arm: Any) -> Dict[str, Tuple[List[int], List[float]]]:
        """As :meth:`weights`, of a *mesh* what shapes it after its skin gave points that know of
        none (a Remesh): each takes those of the nearest the skin holds."""
        from mathutils.kdtree import KDTree

        after = self._after_skin(obj)
        if not after:
            return {}
        Meshes._switch(after, False)
        try:
            with self.meshes.mesh(obj) as (bound, _slots):
                held, count, tree = self.weights(obj, bound, arm), len(bound.vertices), KDTree(len(bound.vertices))
                for vertex in bound.vertices:
                    tree.insert(vertex.co, vertex.index)
        finally:
            Meshes._switch(after, True)
        tree.balance()
        near, out = [tree.find(vertex.co)[1] for vertex in mesh.vertices], {}
        for bone, (points, weights) in held.items():
            shares = np.zeros(count)
            shares[points] = weights
            at = np.flatnonzero(shares[near])
            out[bone] = at.tolist(), shares[near][at].tolist()
        return out

    def _stood(self, obj: Any) -> Any:
        """Where the skinned mesh *obj* stands with its joints at rest: as its object does, or,
        where that moves it too (:meth:`own_move`), where it was bound."""
        own = self.own_move(obj)
        return self._stood_at(obj) if own is None else self._stood_at(own.armature) @ own.bound

    def _space(self, obj: Any) -> Optional[Stated]:
        """The node the skin of *obj* counts from, where its object moves it too and an object
        says that place (:meth:`own_move`)."""
        own = self.own_move(obj)
        return self.nodes.get(own.space) if own is not None and own.space is not None else None

    def _through(self, obj: Any) -> Any:
        """What a skin of *obj* is bound through: none but where *obj* takes nothing of what it
        hangs under (:attr:`Stated.base`), or its object moves it too and its skin counts from
        elsewhere than it now stands with its joints at rest."""
        node, own = self.nodes.get(obj), self.own_move(obj)
        if own is not None and self._space(obj) is None:
            place = self.upright if own.space is None else self._stood_at(own.space)
            base = self._stood(obj) @ np.linalg.inv(place @ own.counted)
            near = ptk.PlacedNodes.STOOD * max(1.0, float(np.abs(self._stood(obj)[:3, 3]).max()))
            return np.eye(4) if np.abs(base - np.eye(4)).max() <= near else base
        return node.base[0] if node is not None and node.base is not None else np.eye(4)

    @staticmethod
    def _top_of(arm: Any, bone: Any) -> Tuple[Any, str]:
        """The skeleton the *bone* of *arm* is of, by its top bone."""
        return arm, next(iter(reversed(bone.parent_recursive)), bone).name

    def _trees(self, base: Any, joints: Iterable[Stated]) -> Set[Tuple[Any, str]]:
        """The skeleton (:meth:`_top_of`) each of *joints* is of, and each a skin bound
        through *base* binds with one of those: as Maya, which adds a skeleton to the bind pose
        of another a skin binds with it (measured in Maya 2025)."""
        if self._bonds is None:
            worn = [(obj, m.object) for obj in self.sent for m in obj.modifiers if m.type == "ARMATURE" and m.object in self.sent]
            held = [(obj, [self.joint_of(arm, bone.name) for bone in self._influences(obj, arm)]) for obj, arm in worn]
            self._bonds = [(self._through(obj), {self._top_of(node.obj, node.bone) for node in nodes if node}) for obj, nodes in held]
        out, more = {self._top_of(node.obj, node.bone) for node in joints}, True
        while more:
            more = set().union(*(held for through, held in self._bonds if held & out and np.allclose(through, base, atol=1e-9))) - out
            out |= more
        return out

    def _rests(self) -> None:
        """Give each skeleton no skin binds the bind pose it rests in, where a bone of it
        stands off where it rests: a joint says its turn from there (its orient), and its
        translate is only where it stands."""
        for arm in dict.fromkeys(node.obj for node in self.nodes.values() if node.bone and node.joint):
            for top in [bone for bone in arm.data.bones if bone.parent is None]:
                bones = [bone for bone in (top, *top.children_recursive) if (arm, bone.name) in self.nodes]
                nodes = [self.nodes[arm, bone.name] for bone in bones]
                if not nodes or any(node not in self.made or "bindPose" in self.ma.nodes[self.made[node].id].values for node in nodes):
                    continue
                if any(node.joint and self._slipped(arm.pose.bones[node.bone.name]) for node in nodes):
                    self._bound(np.eye(4), {node: self._bound_from(node) for node in nodes})

    @staticmethod
    def _slipped(pose: Any) -> bool:
        """Whether the pose bone *pose* stands, or its own channels put it, off where its bone
        rests over the one it hangs from: by more, in the scene's own size, than single
        precision that far out and a solver's fit leave of a bone that holds still."""
        over = pose.parent
        now = pose.matrix if over is None else over.matrix.inverted_safe() @ pose.matrix
        rest = pose.bone.matrix_local if over is None else over.bone.matrix_local.inverted_safe() @ pose.bone.matrix_local
        size = max(pose.id_data.matrix_world.to_scale())  # a Maya scene's armature counts in centimeters
        near = ptk.PlacedNodes.STOOD * max(1.0 / size if size > ScenePlaces.UNSEEN else 1.0, pose.bone.matrix_local.translation.length)
        return pose.location.length > near or (now.translation - rest.translation).length > near

    def _bound(self, base: Any, places: Mapping[Stated, Any]) -> Any:
        """The bind pose of the skeletons the joints of *places* are of, ``{each: where it was
        bound}``, as a skin bound through *base* has it (:meth:`_skin`): where their bones rest, and what those
        hang under where it stands, each seen from there, so the pose says one frame with the skin: how a skeleton
        rests in a group put elsewhere since is read off the two. A group known to have stood elsewhere is where it
        did: its armature has moved since, or its bone rests there (:meth:`_rests_there`). One of every skin bound to the same skeletons through the same, as Maya keeps one of each skeleton
        (measured in Maya 2025; :meth:`_trees`); a joint says where it was bound by the first."""
        tops = self._trees(base, places)
        key = tuple(np.round(base, 9).ravel()), frozenset(tops)
        if key not in self._poses:
            back, moved = self._back(base), {}
            for node, place in places.items():  # an armature that has moved since has its other joints with one of these
                now = self._bound_from(node)
                if not np.allclose(place, now, rtol=1e-5, atol=1e-6):
                    moved.setdefault(node.obj, place @ self._back(now))
            arms = dict.fromkeys(arm for arm in self.sent if any(arm is top for top, _name in tops))
            nodes = [node for arm in arms for bone in arm.data.bones for node in (self.nodes.get((arm, bone.name)),) if node and self._top_of(arm, bone) in tops]
            rests = {self.made[node].id: (back @ places.get(node, moved.get(node.obj, np.eye(4)) @ self._bound_from(node))).T for node in nodes if self._rests_there(node, places)}
            kept, over = {uid for uid in rests if "bindPose" in self.ma.nodes[uid].values}, {}
            for node in (node for node in places if node.obj in moved):  # and what that hangs under, where it was then
                shift = moved[node.obj]
                for held in self._over_it(node):
                    shift = moved.get(held.obj, np.eye(4)) if held.bone else shift
                    over.setdefault(self.made[held].id, back @ shift @ (self._bound_from(held) if self._rests_there(held, places) else self._stood_bound(self.made[held], self._begins(node.obj))))
            self._poses[key] = self._pose(rests, nodes, kept, over, back)
        return self._poses[key]

    def _stood_bound(self, made: Any, at: int) -> Any:
        """Where *made*, which rests nowhere of its own, stood when the skeleton was bound: where it does as that begins, at the
        row *at* of its places (:meth:`_stood_when`), and one with a joint over it as far off that as it is there, for that joint has turned since."""
        node, begins = self._made_by_id.get(made.id), self._stood_when(made, at)
        over = next((held for held in self._over_it(node) if held.obj is node.obj and self.made[held].type == "joint"), None) if node and node.bone else None
        return begins if over is None else self._bound_from(over) @ self._back(self._stood_when(self.made[over], at)) @ begins

    def _rests_there(self, node: Stated, bound: Container[Stated]) -> bool:
        """Whether *node* stood where its bone rests when the skeleton was bound: a joint did, and one a skin
        *bound*; a bone that is a group in the file, whose rest is where its channels count from, where the joints
        under it stand off that, rather than off where it stood by its own (:meth:`_stood_bound`), by what their own channels say."""
        if not node.bone or node in bound or self.made[node].type == "joint":
            return bool(node.bone)
        kids = [self.nodes[node.obj, bone.name] for bone in node.bone.children if (node.obj, bone.name) in self.nodes]
        joints = [kid for kid in kids if self.made[kid].type == "joint"]
        if not joints:
            return any(self._rests_there(kid, bound) for kid in kids)
        own = [np.array(self.kept.local(self.made[kid], {"rotate": (0.0, 0.0, 0.0), "scale": NodeUtils.bound_size(kid.bone)})).reshape(4, 4).T for kid in joints]

        def off(over: Any) -> Tuple[bool, float]:  # turned or sized apart, and how far
            gaps = [self._back(over) @ self._bound_from(kid) - stood for kid, stood in zip(joints, own)]
            return max(float(np.abs(gap[:3, :3]).max()) for gap in gaps) > 1e-3, sum(float(np.linalg.norm(gap[:3, 3])) for gap in gaps)

        return off(self._bound_from(node)) <= off(self._stood_bound(self.made[node], self._begins(node.obj)))

    # ------------------------------------------------------------------ materials
    def _wear(self, made: Any, shape: Any, slots: List[Any], faces: Any, shown_by: Any = None) -> None:
        """Put each material of *slots* on the faces that name its slot: a whole shape
        in its shading group, or a part of one through a group of its faces."""
        used = [slot for slot in np.unique(faces).tolist() if slot < len(slots)] if len(faces) else []
        worn = [(slots[slot], slot) for slot in used] if slots else [(None, 0)]
        groups = [(self.group(material), slot) for material, slot in worn]
        self.parts.wear(made, shape, groups, faces)
        shown = next((held.name for held in getattr(shown_by, "uv_layers", ()) if held.active_render), "")
        for group, _slot in groups:
            self._shading.read_sets(group, shape, shown)

    def group(self, material: Any) -> Any:
        """The shading group of *material*; Maya's own of a bare face."""
        if material is None:
            return self.ma.find("initialShadingGroup")[0]
        said = f"The material {material.name} could not be stated: its faces wear Maya's own"
        return self._groups.get(material) or self.faults.step(("material", material), said, self._shade, material, instead=lambda _material: self.group(None))

    def _shade(self, material: Any) -> Any:
        entry = self.said.worn(material) if self.said is not None else None
        self.notices += [f"{material.name}: {line}" for line in (entry or {}).get("unread") or ()]
        name = self._looks.get(material, material.name)
        held = self._groups[material] = self._shading.material(ptk.MaText.spelled(name), entry, self.replays.said(material), Settings.seen(material))
        shader = self._shading.shader_of(held)
        self._name(shader, name)
        self._own(shader, material)
        kept = dict.fromkeys(called for _name, called, _value in Settings.of_shader(material))
        if kept:
            self.notices.append(f"{material.name}: Maya draws nothing of what only Blender's shader has, kept on it by name: {', '.join(kept)}")
        return held

    # ------------------------------------------------------------------ the rest
    def _camera(self, obj: Any, made: Any) -> None:
        ma, held = self.ma, obj.data
        shape = self._shape("camera", made, obj)
        self._say_lens(shape, self._lens(held, obj))
        for short, word in (("imn", ""), ("den", "_depth"), ("man", "_mask")):  # as Maya names what one renders
            ma.put(shape, short, f"{made.name}{word}", kind="string")
        ma.put(shape, "rnd", obj is self.scene.camera)
        ma.put(shape, "o", held.type == "ORTHO")
        if Settings.fitted(held, self.scene) == "height":
            ma.put(shape, "ff", 2)
        self._own(shape, held)

    def _lens(self, held: Any, obj: Any) -> Dict[str, Tuple[float, ...]]:
        """What the camera data *held* of *obj* is now, by the plugs that hold it. One focused
        on an object is focused at its distance along the view, as Blender plays it. Blender shifts it by
        parts of the side it is fitted to; one that fits the longer side of an upright image
        measures that by its film's width, so its film stands upright too."""
        wide, high = held.sensor_width / ptk.MaCameras.MILLIMETERS, held.sensor_height / ptk.MaCameras.MILLIMETERS
        upright = Settings.fitted(held, self.scene) == "height"
        if upright and held.sensor_fit == "AUTO":
            wide, high = high, wide
        fitted = high if upright else wide
        said = {
            "cap": (wide, high),
            "fio": (fitted * held.shift_x, fitted * held.shift_y),
            "fl": (held.lens,),
            "ncp": (held.clip_start * self.scale,),
            "fcp": (held.clip_end * self.scale,),
            "fd": (self._focus(obj, held.dof) * self.scale,),
            "dof": (held.dof.use_dof,),
            "fs": (held.dof.aperture_fstop,),
        }
        if held.type == "ORTHO":  # how long the side it is fitted to is, in both
            said["ow"] = (held.ortho_scale * self.scale,)
        return said

    @staticmethod
    def _focus(obj: Any, dof: Any) -> float:
        """How far the camera *obj* is focused now."""
        if dof.focus_object is None:
            return dof.focus_distance
        bones = getattr(dof.focus_object.pose, "bones", {})
        at = dof.focus_object.matrix_world
        if dof.focus_subtarget in bones:
            at = at @ bones[dof.focus_subtarget].matrix
        view = obj.matrix_world
        return max(abs((at.translation - view.translation).dot(view.col[2].to_3d().normalized())), 1e-5)

    def _say_lens(self, shape: Any, said: Mapping[str, Tuple[float, ...]]) -> None:
        for plug, numbers in said.items():
            own = np.ravel(self.ma.row(shape, self.ma.long(shape, plug))[4]).tolist()  # Maya's, which a float32 is only near
            numbers = tuple(made if abs(number - made) <= 1e-6 * abs(made) else number for number, made in zip(numbers, own))
            self.ma.put(shape, plug, *numbers, kind="double2" if len(numbers) == 2 else "")

    # ------------------------------------------------------------------ motion
    def _play(self) -> None:
        """Key what moves, at each frame it does."""
        for node, made in self.made.items():
            self._contain("The motion", node, self._key_motion, node, made)

    def _key_motion(self, node: Stated, made: Any) -> None:
        keeps = self.told_motion.keeps(node)
        frames, place = self.told_motion.rows(node) if keeps or self.told_motion.tells(node) else (self.frames, node.place)
        place = place if keeps else self._as_set(node, made, frames, place)
        for (name, short, curve, parts, _rest), rows, held in zip(self.CHANNELS, place, self.nearness(node)):
            moving = np.flatnonzero(np.ptp(rows, axis=0) > held).tolist()
            if name == "rotate" and len(moving) > 1:  # near a lock its spread says nothing
                turning = ptk.Quaternion.turning_axes(node.order, rows, math.radians(held))
                moving = [column for column in moving if column in turning]
            for column in moving:
                part = parts[column]
                if keeps or not self.told_motion.plays(node, name, part):
                    carried = name == "shear" and not node.bone  # a property's own keys, which no section holds
                    keys = self.replays.keys(node.obj, f'["{ptk.MaNodes.CARRIED[column]}"]') if carried else ()
                    self.parts.play(made, f"{short}{part.lower()}", frames, rows[1:, column], curve, f"{made.name}_{name}{part}", keys)
        if node.pivoted is None or all(len(rows) == 1 for rows in node.pivoted):
            return
        played = [f"{node.obj.path_from_id('delta_location')}", *(path for path, *_way in NodeTail.pivot_channels(node.obj))]
        keys = AnimUtils.get_key_curves([curve for curve in AnimUtils.get_fcurves(node.obj) if curve.data_path in played])
        for name, short, rows in zip(ptk.MaNodes.PIVOTS, ("rp", "rpt", "sp", "spt"), node.pivoted):
            for column in np.flatnonzero(np.ptp(rows, axis=0) > self.nearness(node)[0]) if len(rows) > 1 else ():
                self.animate(made, f"{short}{'xyz'[column]}", f"{made.name}_{name}{'XYZ'[column]}", "animCurveTL", rows[:, column], keys)

    def _as_set(self, node: Stated, made: Any, frames: List[int], place: Any) -> Any:
        """*place* of *node*, now and at each of *frames*, as its file is to say it within the limits it has there
        (:meth:`_limits`), as those play (:meth:`_ends_at`): a channel its own curve plays as its keys are set, past them too, where that is held to
        what the scene shows. One Maya would hold otherwise (a turn past half a turn no curve holds, which a limit
        of Blender's holds at the other side; a curve that holds itself within others: ``OwnLimits.HELD``) as it is
        shown, and told (:attr:`_as_shown`)."""
        if node.owner is None or not frames:
            return place
        told, held, sides = self.told_motion, self.told_motion.held(node), RigUtils.limits_of(node.owner)
        as_told = not held or all(at in sides and np.allclose([np.nan if end is None else end for end in ends], [np.nan if end is None else end for end in sides[at]], atol=1e-5, equal_nan=True) for at, ends in held.items())
        if as_told and (told.tells(node) or not sides or self.mixes(node) and not held):
            return place
        limits, play = ptk.MaEval(self.ma).limits(made), self._limits_from.get(node, {})
        if not limits and not play and not held:
            return place
        own = place if told.tells(node) else told.as_set(node, frames)
        shown = told.as_shown(node, frames, within=not play) if told.tells(node) else place
        out = [np.array(rows) for rows in place]
        for which, near in enumerate(self.nearness(node)[:3]):
            name, _short, _curve, parts, _rest = self.CHANNELS[which]
            for column, part in enumerate(parts):
                ends = tuple(None if end is None else math.degrees(end) if name == "rotate" else end for end in limits.get(name + part, (None, None)))
                ends = self._ends_at(node, 3 * which + column, ends, frames)
                if not held and all(end is None for end in ends):
                    continue
                within = [OwnLimits.clipped(np.broadcast_to(rows[which], (len(frames) + 1, 3))[:, column], *ends) for rows in (own, shown)]
                alike = np.abs(np.subtract(*within)).max() <= near * 10.0
                rows = own if alike else shown
                if len(out[which]) < len(rows[which]):
                    out[which] = np.repeat(out[which][:1], len(rows[which]), axis=0)
                out[which][:, column] = rows[which][:, column]
                if not alike:
                    self._say_shown(node, 3 * which + column, held)
        return out

    def _ends_at(self, node: Stated, which: int, ends: Tuple[Optional[float], Optional[float]], frames: Sequence[int]) -> Tuple[Any, Any]:
        """``(least, most)`` that hold the file's channel *which* of *node*, now and at each of *frames*: *ends*, or as
        they play here, of its limits or of the properties that say them (``SettingPlugs.alone``; one of those a
        driver sets, now alone), each past any number where it is out of force."""
        at, times = self._limits_from.get(node, {}).get(which), [self.scene.frame_current, *frames]
        if at is not None:
            channel, by, shift = at
            played = self.own_limits(node.owner).ends_at(*channel, times)
            return tuple(None if side is None else side * by + shift for side in played)[:: 1 if by > 0.0 else -1]
        prefix, curves = node.owner.path_from_id() if node.bone else "", {(curve.data_path, curve.array_index): curve for curve in CoreUtils.animating_fcurves(node.obj)}
        out, own = [], f"{ptk.MaNodes.MOVES[which // 3]}.{'xyz'[which % 3]}"
        for end, side in enumerate(ends):
            said = [SettingPlugs.alone(ptk.RigGraph.limit_on(own, end, switch)) for switch in (False, True)]
            bound, on = (curves.get((f'{prefix}["{name}"]', part or 0)) for name, part in said)
            if bound is None and on is None:
                out.append(side)
                continue
            still = node.owner[said[0][0]][said[0][1]]
            rows, force = (None if curve is None else np.array([curve.evaluate(time) for time in times], "f8") for curve in (bound, on))
            out.append(np.where(True if force is None else force > 0.5, still if rows is None else rows, (-math.inf, math.inf)[end]))
        return tuple(out)

    def _say_shown(self, node: Stated, which: int, held: Collection[Tuple[str, int]]) -> None:
        """Tell that the file's channel *which* of *node* is stated as the scene shows it (:meth:`_as_set`), where
        limits alone have it so: by the channel here a curve plays it by."""
        for path, index in self.told_motion.keyed(node):
            if (path, index) in held or path in RigUtils.LIMITS and not self.limits_alike(node.owner):
                found = self.probed(node, path, index)
                if found is not None and found[0] == which:
                    self._as_shown[f"{node.owner.name}.{path}[{index}]"] = f"by its curve's modifier {OwnLimits.HELD}, within other limits" if (path, index) in held else "by Blender's limit, at its other side"

    def _node_of(self, made: Any) -> Optional[Stated]:
        """The node the file made as *made*, if any."""
        return None if made is None else self._made_by_id.get(made.id)

    def limits_alike(self, owner: Any) -> bool:
        """As every scene's places have it; nor where a driver plays what is limited and the file does not
        (``ToldMotion.unsaid``): no curve says how far that goes."""
        turned = {path for path, _index in RigUtils.limits_of(owner)} - {"location"}
        turned |= {"rotation_quaternion"} if "rotation_euler" in turned else set()
        return not (turned and self.told_motion.unsaid(owner, turned)) and super().limits_alike(owner)

    def nearness(self, node: Stated) -> Tuple[float, ...]:
        """``HELD`` for *node*: the first in its parent's own units, as its place is stated,
        at the largest size the parent takes (one that grows is small as the file is written, one of
        none at all makes no odds of it, nor does one that is small where its own channels say its place);
        the last two as true as Blender holds a bone its IK turns, and one under it
        (``RigUtils.BONE_NEAR``)."""
        over = 1.0 if node.above is None or node.free else np.linalg.norm(node.above.sized[:, :3, :3], axis=1).max()
        over = max(over, 1.0) if node.stands[1] else over or 1.0
        bone = node.obj.pose.bones[node.bone.name] if node.bone else None
        solved = bone is not None and any(held.is_in_ik_chain for held in (bone, bone.parent) if held is not None)
        return (self.HELD[0] / over, self.HELD[1], *((RigUtils.BONE_NEAR,) * 2 if solved else self.HELD[2:]))

    def animate(self, node: Any, plug: str, name: str, curve: str, values: Any, keys: Sequence[Any] = ()) -> None:
        """Key *plug* by *values*, one now and one at each frame sampled, where they move: by
        *keys*, those set on what plays it, where they do (``ptk.MaParts.play``)."""
        if self.frames and len(values) - 1 == len(self.frames):
            self.parts.play(node, plug, self.frames, values[1:], curve, name, keys)
        elif keys and self.span:
            self.parts.play(node, plug, (), values[:1], curve, name, keys)

    def _unsaid(self, data: Any) -> bool:
        return self.told_motion.moves(data)

    def _played_for(self, nodes: Iterable[Stated], reads: Mapping[Any, Any]) -> Set[Any]:
        return self.told_motion.played(nodes, reads)

    def frames_of(self, curves: Iterable[Any]) -> List[int]:
        """The frames *curves* move something at."""
        return self._frames_in(self._changes(curves))

    def _restated(self, nodes: Iterable[Stated]) -> Iterator[Tuple[Any, Any, Callable[[], Any]]]:
        """Each camera, light and material *nodes* draw, and what states it now."""
        from blendertk.light_utils.light_statements import LightStatements
        from blendertk.mat_utils.mat_manifest import MatManifest

        lit = ptk.LightTransfer.LIGHT
        seen = set()
        if self.sky is not None:
            yield "sky", self.scene.world, self._world
        played = Colors.layers_held(self.scene)
        if played:
            yield "layers", self.scene, lambda: {name: self.scene[name] for name in played}
        for obj in dict.fromkeys(filter(None, (self._drawn_as(node) for node in nodes if node.bone))):
            if obj.data is not None and self._data_now(obj.data):
                yield (obj, "own"), obj.data, lambda held=obj.data: self._data_now(held)
        driven = {obj: Settings.driven(obj) for obj in dict.fromkeys(node.obj for node in nodes if node.bone)}
        for node in nodes:  # what drives how a bone bends, for a driver no node of Maya's works out
            bent = {Settings.called("PoseBone", name): name for name in sorted(driven[node.obj].get(node.name, ())) if name.startswith("bbone_")} if node.bone else {}
            if bent:
                yield (node.owner, "bend"), node.obj, lambda held=node.owner, bent=bent: {said: Settings.value(held, name) for said, name in bent.items()}
        for obj in dict.fromkeys(node.obj for node in nodes if not node.bone):
            if obj.type == "CAMERA":
                yield obj, obj.data, lambda held=obj: self._lens(held.data, held)
            elif obj.type == "LIGHT" and self.sections.get(ptk.HandoffManifest.LIGHTS):
                yield obj, obj.data, lambda held=obj: next((entry[lit] for entry in LightStatements.entries([held], own=True)[0]), None)
            if obj.data is not None and self._data_now(obj.data):
                yield (obj, "own"), obj.data, lambda held=obj.data: self._data_now(held)
            for slot in obj.material_slots if self.materials else ():
                if slot.material is not None and slot.material not in seen:
                    seen.add(slot.material)
                    yield slot.material, slot.material, lambda held=slot.material: ptk.MaterialReading.playing(MatManifest.reading(held))

    def _data_now(self, data: Any) -> Dict[str, Any]:
        """What *data* holds of its own now, and each switch of Maya's of what it draws
        (``ptk.MaNodes.HIDES``), where a landing gave it that."""
        return {**dict(self.own(data)), **{name: int(data[name]) for name in ptk.MaNodes.HIDES["own"] if name in data.keys()}}

    def _world(self) -> Dict[str, Any]:
        """The scene's World now, as the sky dome it is (:class:`Skies`)."""

        def stands(obj: Any, bone: str) -> Optional[str]:
            node = self.nodes.get((obj, bone) if bone else obj)
            return None if node is None else node.name

        return Skies.said(self.scene.world, self.up, self.sky, stands)

    def _has_sky(self) -> bool:
        """Whether the scene has a World of its own to state, that a dome holds (said where
        none does)."""
        world = self.scene.world
        if self.sky is None or world is None or Skies.is_fresh(world):
            return False
        try:
            self._world()
        except ValueError as error:
            self.notices.append(f"The World {world.name} {error}: no sky crosses.")
            return False
        slides = Skies.slides(world)
        if slides is not None:
            self.notices.append(f"The World {world.name} is seen from {slides.name}, which stands off the origin: its sky slides here, and no dome's does.")
        return True

    def _lights(self) -> Iterator[Tuple[Any, Any]]:
        """Each light shape of the file, and the light data it was stated of."""
        for node, made in self.made.items():
            if not node.bone and node.obj.type == "LIGHT":
                for shape in (self.ma.nodes[uid] for uid in made.children):
                    if self._is_light(shape):
                        yield shape, node.obj.data

    def _lit(self) -> None:
        """Give each light the landing made the rest its data holds, as :meth:`_draw` gives any
        other shape: before a rig reads it, or plays it instead."""
        for shape, held in self._lights():
            self.faults.step(("light", held), f"What {held.name} holds of its own could not be stated: it arrives without", self._light_own, shape, held)
        if self.frames:
            self._replay_own(lights=True)

    def _light_own(self, shape: Any, held: Any) -> None:
        """Give the light *shape* what *held*, its data, has of its own to have by the name: a
        light drawn here holds them."""
        table = ptk.MaLightTable
        self._drawn_switches(held, [shape])
        for name, value in self.own(held):
            if name in (table.NODE_TYPE, *table.SWITCHES, *table.SWITCHES.values()):
                continue  # its statement's to say (``LightStatements``)
            try:
                self.ma.give(shape, Properties.attr(held, name), value, Properties.about(held, name))
            except ValueError as error:
                self.notices.append(f"{held.name}.{name}: {error}")

    def _is_light(self, shape: Any) -> bool:
        """Whether *shape* lights: a light of Maya's own, or of Arnold's (a locator to Maya)."""
        return self.ma.is_a(shape, "light") or shape.type in ptk.MaLightTable.ARNOLD

    def _replay_own(self, lights: bool) -> None:
        """Key what each object's data holds of its own otherwise at one frame than at
        another, on the first shape made of it: the one that holds what the data was given; and
        its switch on them all (``ptk.MaNodes.blinks``); and what drives how a bone bends. Of the *lights*, whose shapes the
        landing makes, or of all else."""
        for node, made in self.made.items():
            if node.bone and not lights and self.replays.said((node.owner, "bend")):

                def bend(said: Any, made: Any = made) -> None:
                    for name, value in said.items():
                        self.ma.give(made, name, value)

                self.replays.key(self.parts, self.frames, (node.owner, "bend"), None, bend)
            held = self._drawn_as(node)
            if held is None or held.data is None or (held.type == "LIGHT") != lights:
                continue
            shapes = [self.ma.nodes[uid] for uid in made.children if self.ma.is_a(self.ma.nodes[uid], "shape")]
            if not shapes:
                continue

            def give(said: Any, shapes: Any = shapes, data: Any = held.data) -> None:
                for name, value in said.items():
                    name = Properties.attr(data, name)
                    for shape in shapes if name in ptk.MaNodes.HIDES["own"] else shapes[:1]:
                        if self.ma.row(shape, name) is not None:
                            self.ma.give(shape, name, value)

            self.replays.key(self.parts, self.frames, (held, "own"), held.data, give)

    @staticmethod
    def _drawn_as(node: Stated) -> Any:
        """The object whose data is what *node* draws: itself, or its bone's shape; ``None``
        of one that stands only through what shows it."""
        if node.shown:
            return None
        return NodeSwitches.shape(node.obj, node.name) if node.bone else node.obj

    def _replay(self, landing: Any) -> None:
        """Key what each camera, light and material states otherwise at one frame than at
        another (:class:`Replays`)."""
        noted = len(landing.notices)
        for node, made in self.made.items():
            if node.bone:
                continue
            obj = node.obj
            shapes = [self.ma.nodes[uid] for uid in made.children if self.ma.is_a(self.ma.nodes[uid], "shape")]
            for shape in shapes:
                if obj.type == "CAMERA" and shape.type == "camera":
                    self.replays.key(self.parts, self.frames, obj, obj.data, lambda said, shape=shape: self._say_lens(shape, said))
                elif obj.type == "LIGHT" and self._is_light(shape):

                    def say(said: Any, made: Any = made, shape: Any = shape) -> None:
                        if said is not None:
                            landing.say_light(made, shape, said)

                    self.replays.key(self.parts, self.frames, obj, obj.data, say)
        if landing.sky is not None:
            self.replays.key(self.parts, self.frames, "sky", self.scene.world, landing.say_sky)
        for material, group in self._groups.items():
            self.replays.key(self.parts, self.frames, material, material, lambda said, group=group: self._shading.say(group, said))
        del landing.notices[noted:]  # each said once, as it was made
        landing.notices += [f"{name}: its scale plays, so its light keeps the size of its own it has now, whose keys stay behind." for name in sorted(landing.still_plates)]


class MaStating(_MaStatingInternal):
    """*objects* of the open scene, as the text of a ``.ma``.

    :meth:`save` writes a file whole, with everything the scene says of them; an instance
    states what it is told alone.

    Example:
        >>> MaStating.save("O:/scene.ma")
    """

    @classmethod
    @CoreUtils._edits_left()
    @CoreUtils.preserved_unkeyed()
    @AnimLayers.untweaked()
    @NodeGroup.unchanged()
    def save(
        cls,
        path: str,
        objects: Optional[Iterable[Any]] = None,
        *,
        animation: bool = True,
        rig: bool = True,
        lights: bool = True,
        materials: bool = True,
        records: bool = True,
        units: bool = True,
        triangulate: bool = False,
        up: str = "y",
        media: str = "",
        logger: Any = None,
    ) -> "MaStating":
        """Write *objects* of the open scene as the ``.ma`` at *path*, whole: their geometry,
        places and motion, and all the scene says of them (:class:`~._said.SceneSaid`) on Maya's own
        nodes. The one way a scene here becomes a file of Maya's, whoever asks for it.

        The scene is a person's, open in front of them, so everything the write needs
        changed is put back: Edit Mode (``CoreUtils._edits_left``: an armature that is edited stands at rest, and a
        mesh shows no UVs, colors or creases, nor what its bones make of it), the names Maya cannot hold (``SceneSaid.maya_names``), the layers
        (``AnimLayers.together_now``), a strip open to be edited (``AnimLayers.untweaked``: what is
        written plays as the tracks lie) and what is hidden (:meth:`_evaluated`). It changes no
        node group a modifier wears, so each is read once (``NodeGroup.unchanged``).

        Parameters:
            path: The file.
            objects: What is written; the scene's own objects by default. The World goes with
                every one of them, since it lights them all.
            animation: Write what plays over the scene's range. A scene nothing reads time in
                holds one pose, whatever constraints and drivers it holds and however long its
                range: it is written as a still.
            rig: State the rig, each part as Maya's own node where it can be; off, what it
                moves is written as keys.
            lights: Write the lights and the World; a light left out that holds something
                stays, as the group it is then.
            materials: State what each face wears; off, all wear Maya's own.
            records: State the scene's records (its shots, its sounds), and the Key Stash.
            units, triangulate, up: As the class.
            media: The folder an image with no file Maya opens is written to; ``<path>.media``
                by default.
            logger: Told what stays behind (:attr:`notices`), and how the rig landed.

        Returns:
            The stating: its :attr:`sent` are the objects written.
        """
        from blendertk.anim_utils.key_stash._key_stash import KeyStash
        from blendertk.anim_utils.shots.shot_sequencer.sequencer_host import SequencerHost
        from blendertk.env_utils._env_utils import EnvUtils
        from blendertk.env_utils.ma_file._left_out import LeftOut

        import bpy

        scene = bpy.context.scene
        own = EnvUtils.without_held_references(scene.objects)
        sent = own if objects is None else list(objects)
        whole = not set(own) - set(sent)  # and so what is the scene's own, its World and markers
        if not lights:
            sent = [obj for obj in sent if obj.type != "LIGHT" or obj.children]
        blocks = AnimLayers.blocks(sent)
        # Those that wait, on an object or in the Key Stash, need nothing that plays.
        clips, parked = Actions(blocks, AnimLayers.blocks(own), whole) if animation else None, KeyStash.active() if animation and records else None
        animation = animation and CoreUtils.scene_reads_time()
        media = media or os.path.splitext(path)[0] + ".media"
        with ptk.CoreUtils.deep_calls(), cls._at_rate(scene) as fps, SequencerHost.transient_edit(), SceneSaid.maya_names(sent) as names, AnimLayers.together_now(blocks, every=animation) as layers:
            if animation:  # what is keyed is told by its keys, whatever a person has set there since
                CoreUtils.frame_player(scene)(scene.frame_current, scene.frame_subframe)
            stating = cls(
                sent,
                CoreUtils.played_range(scene) if animation else None,
                logger,
                units=units,
                triangulate=triangulate,
                materials=materials,
                up=up,
                known={is_: was for was, is_ in names.items() if is_ != was},
                sky=(lambda image: SceneSaid.on_disk(SceneSaid.image_file(image, media))) if whole and lights else None,
                parked=parked,
                layers=layers,
                markers=Markers.rows(scene) if whole else (),
                clips=clips,
            )
            stating.said = SceneSaid(sent, logger, media, stating.told, stating.crossing.back, stating.hooked)
            with stating._standing() as stood:  # a rig is read, and each node stated, at the one frame
                sections = stating.said.read(
                    rig=SceneSaid.rig_frames(animation) if rig else (), keys=animation, lights=lights, records=records, names=names
                )
                sections.get(ptk.HandoffManifest.SCENE, {}).update(fps=fps, frame_current=stood)
                statements = {word: sections.pop(word) for word in ptk.MaLanding.STATEMENTS if word in sections}
                stating.write(path, sections, **statements)
        near = ptk.MaEval.rate(fps)[1]
        if animation and abs(near - fps) > 1e-3:
            stating.notices.append(f"Maya has no unit for {fps:g} frames a second: the scene plays at {near:g} there, each key at its frame.")
        stating.notices += LeftOut(scene, stating.sent, whole=whole, plays=animation).sentences()
        for notice in stating.notices if logger is not None else ():
            logger.warning(notice)
        return stating

    @staticmethod
    @contextlib.contextmanager
    def _at_rate(scene: Any) -> Iterator[float]:
        """*scene* played at the nearest rate Maya has a unit for, so all that is told in seconds
        is told in the file's; gives the rate it was at, set back after."""
        render = scene.render
        was, fps = (render.fps, render.fps_base), CoreUtils.frame_rate(scene)
        near = ptk.MaEval.rate(fps)[1]
        try:
            if abs(near - fps) > 1e-3:
                CoreUtils.set_frame_rate(near, scene)
            yield fps
        finally:
            if (render.fps, render.fps_base) != was:
                render.fps, render.fps_base = was

    def state(self, sections: Optional[Mapping[str, Any]] = None, **statements: Any) -> "ptk.MaText":
        """The file, as a scene of text (``ptk.MaText``) that can be added to.

        Parameters:
            sections: What is said of the scene, in the shape of the transfer document's
                sections (``ptk.HandoffManifest``): its materials, its lights, its clock, its
                records. All of it is stated as Maya's own nodes.
            **statements: What the sender states of its nodes, made part of the file
                (``ptk.MaLanding.land``'s words: ``empties``, ``rig``, ``keys``, ``shown``).
                Each names a node as it is written under, or as the file holds it (:meth:`told`).
        """
        unknown = set(statements) - set(ptk.MaLanding.STATEMENTS)
        if unknown:
            raise TypeError(f"Not a statement of the file: {', '.join(sorted(unknown))}.")
        project, path = self._shading.project, self.ma.path
        missed: Set[str] = set()
        apart: List[str] = []  # the parts of the rig the scene was stated again without, as a person knows them
        solved: Set[Tuple[Any, str]] = set()  # the limits it was stated again with as the rig's (:attr:`_outdone`)
        parts: Optional[Collection[str]] = None  # the records the next round builds alone: of what missed in the last
        self.seen = Seen()  # by a stating before this one, where the scene may be another since

        def afresh() -> None:
            said, seen = self.said, self.seen  # of the scene, which is another by nothing done here
            self.__init__(**self._given)
            self._shading.project, self.ma.path, self.said, self.seen = project, path, said, seen

        def stated() -> Optional["ptk.MaText"]:
            nonlocal parts
            if ptk.MaLanding.RIG in self.faults.left:  # so each node is stated by all it plays
                statements.pop("rig", None)
            self.sections, self.statements = dict(sections or {}), dict(statements)
            taken = ptk.RigTransfer.planned(self._rig_stated(), ptk.MaRigBuilder.capability())
            self.led, self.mixed, self.stacked = ptk.RigTransfer.led(taken), ptk.RigTransfer.mixed(taken), ptk.RigTransfer.stacked(taken)
            self.told_motion, self._parts = ToldMotion(self, taken, missed), parts
            self._read_switches()
            self._silent = Parked.muted(self.sent) if self.span else []  # before the evaluation mutes any of its own
            with self._evaluated():
                made = self._state()
            # A solve the file did not take, or a constraint taken in part, leaves its nodes as
            # they play, not on their own channels beneath it, nor in a frame that holds no such place
            # (:attr:`held_off`): the scene is stated again without it.
            # Before that, what a record that was not built was to play is played.
            if self._outdone:
                self.seen = Seen()  # by the limits taken for a node's own, which are others now
                solved.update(self._outdone)
                statements.pop("rig", None)
                with RigUtils.solving(solved):
                    rig = self.said.rig_again() if self.said is not None else None
                statements.update({"rig": rig} if rig else {})
                parts = None
                return None
            missed.update(self._missed)
            left = self.led & self._unsolved if not self._missed else set()
            off, graph = self._missed | left, ptk.RigGraph.from_dict((taken or {}).get("graph") or {})
            if left or self._torn:
                graph = ptk.RigGraph.from_dict(statements["rig"]["graph"])
                apart.extend(record.called(graph.leaf) for record in graph.records if record.id in self._torn or left.intersection(record.target_ids()))
                statements["rig"] = ptk.RigTransfer.without_led(ptk.RigTransfer.without_records(statements["rig"], self._torn), left)
            # What one part of the rig misses costs the others no round: its records alone, those that are left,
            # are built and checked (``ptk.RigGraph.standing``) till none misses, then all of them again.
            if self._built is not None:
                part = graph.standing(record.id for record in graph.records if off.intersection((record.id, *record.target_ids(), *record.stood_ids())))
                parts = ({*part}.intersection(record["id"] for record in statements["rig"]["graph"]["records"]) if part else None) or None
            return None if left or self._missed or self._torn or self._parts is not None else made

        while True:
            with RigUtils.solving(solved):
                made = self.faults.whole(stated, afresh)
            if made is not None:
                if apart:
                    self.notices.append(f"What would play apart in Maya from how it does here lands as keys, a key a frame: {', '.join(apart)}.")
                self._heard.tell(self.logger)
                return made
            afresh()

    def _state(self) -> "ptk.MaText":
        if not self._has_sky():
            self.sky = None
        with RigUtils.read_once():  # what is gathered is read, and nothing set
            self.frames, self.values = self.gather()
            self._outdone = self._held_otherwise()
            if self._outdone:
                return self.ma
            self._unsolved, self._heard, self._missed = set(), Heard(), self.told_motion.strays()
            self._torn = set() if self._missed else self.told_motion.torn()
        if self._missed or self._torn:
            return self.ma
        self.states.settle()
        if self.sky is not None:
            self.statements["sky"] = self._world()
        self.ma.file_info[ptk.MaEval.UP] = self.up
        if self.span:
            self._reshape()
        self.hooks.sample()
        for node in self._down():
            self._contain("What is said", node, self._node, node, instead=self._plain)
        self.kept.forget(wires=True)
        for again in (False, True):  # each after the joints that may move it, and after what it shows
            for node, made in self.made.items():
                if (node.shown is not None or self._shows(node) is not None) != again:
                    continue
                self._contain("The shape", node, self._shape_of if node.bone else self._draw, node, made)
        self.bends.late.wire(lambda obj: self._shapes[self._draws[obj]])
        self.bends.wires.wire(lambda obj: self._shapes[obj if obj in self._shapes else obj.data][0])
        self._rests()
        self._switches()
        with RigUtils.read_once():
            self._limits()  # what is keyed next, and a rig built below, plays within
            if self.span:
                self._play()
        named: Dict[str, List[Any]] = {}
        for node, made in self.made.items():
            named.setdefault(node.name, []).append(made)
        if self.frames:
            self._replay_own(lights=False)  # what a rig built below reads, or plays instead
        ids = {made.id: node.id for node, made in self.made.items() if node.id}
        worlds = [made.id for node, made in self.made.items() if self._was_world(node)]
        landing = ptk.MaLanding(self.ma, named, self._heard, channels=self, ends=self.past, ids=ids, worlds=worlds, faults=self.faults)
        rig = self.statements.get("rig")
        if rig and self._parts is not None:
            rig = ptk.RigTransfer.without_records(rig, {record.id for record in self._records_of()}.difference(self._parts))
        landing.land(self.sections, lit=self._lit, own=True, at=self.scene.frame_current_final, **{**self.statements, "rig": rig})
        self._shape_names()
        switched = {node.id for node in self.made if node.bone and RigUtils.switched_by(node.obj, node.owner) is not None}
        self._built = landing.built
        self._unsolved, self._missed = (switched | self.mixed | self.held_off) & landing.baked, self.told_motion.unplayed(landing.built, self._parts)
        if self._missed or self.led & self._unsolved or self._parts is not None:  # it is stated again (:meth:`state`): the rest is said of a file that stays
            return self.ma
        if self.frames:
            self._replay(landing)
        self._stood_by_cage()
        self._sized()
        self._slides()
        self._tidy()
        self._groupings(landing.rigged)
        self._built_of = landing.stands
        self._links()
        layers = Layers(self)
        if self.layers and self.span:
            layers.write(self.layers)
            if layers.left:
                self.notices.append(f"Animation layers play as one what no one channel of Maya's is: {', '.join(layers.left)}.")
            if layers.baked:
                self.notices.append(f"Animation layers are keys, a key a frame, with the constraint baked over them: {', '.join(layers.baked)}.")
        if self.parked is not None:
            self._park(landing)
        if self._silent:
            self._mute()
        if self.clips is not None:
            self.kept.forget(wires=True)
            self.notices += Clips(self).write(self.clips, layers.nodes)
        self._turn_modes()  # by all that plays each
        ptk.MaBookmarks.write(self.ma, [{**row, "camera": self.stated_as(row["camera"]) if row["camera"] is not None else None} for row in self.markers])
        self.notices += self._shading.notices + landing.notices
        if self._shaded:
            self.notices.append(ptk.MaUnread.told(self._shaded, "mesh reshaped here keeps", "meshes reshaped here keep", "custom normals still in Maya, which turns them with a skin alone"))
        hidden = {self.called(obj): names for obj in dict.fromkeys(node.obj for node in self.nodes.values() if not node.shown) for names in (self.states.lost(obj),) if names}
        if hidden:
            self.notices.append(ptk.MaUnread.told(hidden, "object leaves", "objects leave", "behind a modifier that is hidden: the file holds no such deformer switched off"))
        apart = {self.called(obj): names for obj in dict.fromkeys(node.obj for node in self.nodes.values() if not node.shown) for names in (self.states.apart(obj),) if names}
        if apart:
            self.notices.append(ptk.MaUnread.told(apart, "object is bent there", "objects are bent there", "by a modifier wherever the view or a render shows it: a deformer of Maya's has one switch for both"))
        self._unshared.update(self._smoothed_apart())
        if self._unshared:
            self.notices.append(ptk.MaUnread.told(self._unshared, "object parts", "objects part", "from others of one mesh, for what bends or smooths each alone: in Maya that is the mesh's own"))
        if self._hides_apart:
            self.notices.append(ptk.MaUnread.told(self._hides_apart, "object is shown and hidden there", "objects are shown and hidden there", "in the view and in renders alike: a node of Maya's has one switch to key for both"))
        if self._undrawn:
            self.notices.append(ptk.MaUnread.told(self._undrawn, *ptk.MaUnread.LEFT_OUT))
        self.notices += self.bends.unsaid()
        if self._applied:
            self.notices.append(ptk.MaUnread.told(self._applied, "object lands", "objects land", "as a mesh, what shapes it applied"))
        if self._nears:
            self.notices.append(ptk.MaUnread.told(self._nears, "mesh bends", "meshes bend", "near to how it does here, not the same"))
        if self.hooks.played:
            self.notices.append(ptk.MaUnread.told(self.hooks.played, "curve lands", "curves land", "with keys on the handles that go with the points beside them as those move, which none of Maya's do; the points, and every other handle, move as here"))
        if self._shaped_after:
            self.notices.append(ptk.MaUnread.told(self._shaped_after, "skin bends", "skins bend", "a mesh that what shapes it after them has shaped already, so it plays apart where they do bend it"))
        if self._limited_to:
            self.notices.append(ptk.MaUnread.told(self._limited_to, "mesh is", "meshes are", "shown in Maya as with Limit Surface off, which it has none of: a cube stands up to a tenth of its size farther out at one level, a fortieth at two"))
        if self._unshaded:
            self.notices.append(ptk.MaUnread.told(self._unshaded, "mesh leaves", "meshes leave", "behind what only shades its smooth surface"))
        if self._combed:
            self.notices.append(ptk.MaUnread.told(self._combed, "hair lands", "hairs land", "with what shapes it applied"))
        if self._stilled:
            self.notices.append(ptk.MaUnread.told(self._stilled, "hair stands", "hairs stand", f"still, as {ptk.MaUnread.HELD_AT}, where modifiers move it as the scene plays"))
        if self._bent_near:
            self.notices.append(ptk.MaUnread.told(self._bent_near, "bone bends", "bones bend", "near as here, not alike, where a parent sized unevenly skews what it curves by"))
        if self.lifted:
            self.notices.append(ptk.MaUnread.told({node.name: node.above.name for node in self.lifted}, "object stands", "objects stand", "free of its parent there (inheritsTransform off), which is sized to nothing: a constraint stands it off that here"))
        if self._unwired:
            self.notices.append(ptk.MaUnread.told(self._unwired, "mesh leaves", "meshes leave", "behind what Maya has no mesh of"))
        if self._as_shown:
            self.notices.append(ptk.MaUnread.told(self._as_shown, "channel lands", "channels land", "as the scene shows it, a key a frame: held here where Maya would not hold its keys"))
        if self._unkept:
            self.notices.append(ptk.MaUnread.told(self._unkept, "mesh leaves", "meshes leave", "data of its points behind"))
        self._locks()
        self._share()
        self.kept.forget(wires=True)
        self.parts.restorable(self.kept)
        self._locators()
        ptk.MaSeveralCurves(self.ma, self.kept).part()  # before the shapes that stand apart here join: it asks for a node of curves alone
        still = Colors.state(self.ma, self.kept, list(self.made.items()))
        if still:
            self.notices.append(ptk.MaUnread.told(still, "control keeps", "controls keep", "one color there"))
        ptk.MaManyShapes.join(self.ma, [made for node, made in self.made.items() if self._is_shape(node)])
        return self.ma

    @contextlib.contextmanager
    def _standing(self) -> Iterator[float]:
        """The scene at the frame all of it is measured at (``ptk.MaEval.measured_at``), by the size of each thing whose size
        plays; gives the one a person left it at, and stands there again after. A still is told as it stands. A size is read
        off its keys: the scene is played only where something else plays one (:meth:`_size_curves`), once for all the
        times it is stated (:attr:`seen`)."""
        import bpy

        scene = bpy.context.scene
        stood, player = (scene.frame_current, scene.frame_subframe), CoreUtils.frame_player(scene)
        look = bool(self.span) and self.seen.measured is None
        played = {owner: self._size_curves(owner) for obj in self.sent for owner in self._sizes_played(obj)} if look else {}

        def go(frame: int, subframe: float = 0.0) -> None:
            if (scene.frame_current, scene.frame_subframe) != (frame, subframe):
                player(frame, subframe)

        def sizes(frame: float, those: List[Any]) -> List[List[float]]:
            if any(played[owner] is None for owner in those):
                go(int(frame))
            return [[played[owner][axis].evaluate(frame) if axis in (played[owner] or ()) else size for axis, size in enumerate(owner.scale)] for owner in those]

        try:
            if look:
                self.seen.measured = int(ptk.MaEval.measured_at(self.span, {owner: self._size_keys(curves) for owner, curves in played.items()}, sizes))
            if self.span:
                go(self.seen.measured)
            yield round(sum(stood), 5)
        finally:
            go(*stood)

    @contextlib.contextmanager
    def _evaluated(self) -> Iterator[None]:
        """Every object of the scene evaluated while the file is read off it. Blender never
        evaluates what its monitor switch hides, or what a collection hidden so or left out
        of the view holds: such an object would be read where it last stood. Each such
        switch is lifted (``NodeSwitches.lifted``) and set back after; :meth:`_monitor`
        and :meth:`_excluded` read them as the person left them meanwhile, and the render's
        plays by the driver of one it has none of its own beside. A modifier that
        renders and that the monitor does not show is shown as well: a file holds one mesh,
        and what is on in either is part of it; a deformer that is off at times is on meanwhile
        (``ModifierStates``). An armature at rest plays none of its keys: it
        is posed meanwhile. The scene stands at the frame all of it is measured at (:meth:`_standing`), and a curve something
        follows is drawn as fine as Maya plays it (``RigGraphExtractor.drawn_fine``)."""
        import bpy

        scene = bpy.context.scene
        layer = CoreUtils.active_view_layer()
        groups = [scene.collection, *scene.collection.children_recursive]
        entries = list(CoreUtils.layer_collections(layer))
        self._monitors = {held: held.hide_viewport for held in [*scene.objects, *groups] if held.hide_viewport}
        self._excludes = {entry: True for entry in entries if entry.exclude}
        self._resting = {obj.data for obj in scene.objects if obj.type == "ARMATURE" and obj.data.pose_position == "REST"}
        self.states.read(scene.objects)
        rendered = [modifier for obj in scene.objects for modifier in obj.modifiers if modifier.show_render and not modifier.show_viewport and not self.states.holds(modifier)]
        self._rendered, self._smooths, self._stood_on = rendered, {}, None
        ways = [data for data in RigGraphExtractor.ways(scene.objects) if all(self._drawn(obj) for obj in scene.objects if obj.data == data)]
        twins = {obj: obj.hide_render for obj in scene.objects if getattr(NodeSwitches.plays(obj, "hide_viewport"), "driver", None) is not None and NodeSwitches.plays(obj, "hide_render") is None}
        try:
            for obj in twins:
                drivers = obj.animation_data.drivers
                drivers.from_existing(src_driver=drivers.find("hide_viewport")).data_path = "hide_render"
            for modifier in rendered:
                modifier.show_viewport = True
            for data in self._resting:
                data.pose_position = "POSE"
            with NodeSwitches.lifted(scene.objects), self.states.lifted(), Parented.worn(self.sent) as self._parented, RigGraphExtractor.drawn_fine(ways) as self._steps:
                for held in self._monitors:
                    CoreUtils.reveal(held)
                for entry in self._excludes:
                    entry.exclude = False
                if layer is not None and (self._monitors or self._excludes or self._resting or self._parented or rendered or ways):
                    layer.update()
                with self._standing():  # what was hidden till now plays its size too
                    yield
        finally:
            for entry in entries if self._excludes else ():  # each parent before its own: to leave one out leaves all under it out
                if entry.exclude != (entry in self._excludes):
                    entry.exclude = entry in self._excludes
            for held, hidden in self._monitors.items():
                held.hide_viewport = hidden
            for modifier in rendered:
                modifier.show_viewport = False
            for data in self._resting:
                data.pose_position = "REST"
            for obj, hidden in twins.items():
                obj.driver_remove("hide_render")
                obj.hide_render = hidden
            self._monitors, self._excludes, self._resting, self._parented, self._steps = {}, {}, set(), set(), {}
            self.meshes.release()
            if layer is not None:
                layer.update()

    def _monitor(self, held: Any) -> bool:
        """The monitor switch of the object or collection *held*, as the person left it."""
        return self._monitors.get(held, held.hide_viewport)

    def _excluded(self, entry: Any) -> bool:
        """Whether the view layer's collection *entry* is left out, as the person left it."""
        return self._excludes.get(entry, entry.exclude)

    def _locators(self) -> None:
        """Give the locator each Empty, or bone, went as what it holds of it (``NodeUtils.locator_says``)."""
        ma = self.ma
        for node, made in self.made.items():
            if node.owner is None:  # only shown here, by what places it
                continue
            said = {attr: name for name in node.owner.keys() for attr in (NodeUtils.locator_says(node.owner, name),) if attr and name != NodeUtils.LOCATOR_SHOWN}
            for shape in (ma.nodes[uid] for uid in made.children) if said else ():
                for attr, name in said.items() if shape.type == "locator" else ():
                    value = node.owner[name]
                    ma.give(shape, attr, value.to_list() if hasattr(value, "to_list") else value, Properties.about(node.owner, name))

    def _sized(self) -> None:
        """Draw each locator an Empty went as (``ptk.MaLanding``'s) as large as the Empty is
        drawn: its display size is the locator's ``localScale``, which Maya draws times the unit
        the scene is worked in (``ptk.MaNodes.locator``), and
        Maya's own, 1, is said by nothing. What no locator, or no group, tells of how it is
        drawn rides the node (``ptk.MaNodes.LOOK``)."""
        kind, size = ptk.MaNodes.LOOK
        ma = self.ma
        unit = ptk.MaEval.scales(ma.worked)["distance"]
        for node, made in self.made.items():
            obj = node.obj
            if node.bone or obj.type != "EMPTY" or ptk.SceneStoreBase.is_carrier(node.name):  # one draws nothing
                continue
            shapes = [ma.nodes[uid] for uid in made.children if ma.is_a(ma.nodes[uid], "shape")]
            if any(shape.type != "locator" for shape in shapes):
                continue  # it draws something of Maya's own
            for shape in shapes:
                if abs(obj.empty_display_size / unit - 1.0) > 1e-7:
                    ma.put(shape, "localScale", *[float(obj.empty_display_size) / unit] * 3, kind="double3")
                for name, by in zip(ptk.MaNodes.LOCATOR, (1.0, unit)):
                    if name in obj.keys():
                        ma.put(shape, name, *(float(value) / by for value in obj[name]), kind="double3")
            if obj.empty_display_type not in ("PLAIN_AXES", "IMAGE"):
                ma.give(made, kind, obj.empty_display_type)
            own = NodeUtils.stands_for(obj)
            if own and ptk.MaNodes.SIZED in ptk.MaNodeTypes.get().rows(own):
                ma.put(made, ptk.MaNodes.SIZED, float(f"{obj.empty_display_size:.7g}"))
                continue
            drawn = 1.0 if own else NodeUtils.MAYA_GROUP_DISPLAY_SIZE  # a node of another type draws as Blender makes one
            if not shapes and abs(obj.empty_display_size - drawn) > 1e-7:
                ma.give(made, size, float(f"{obj.empty_display_size:.7g}"))

    def _turn_modes(self) -> None:
        """Say how each object and bone is turned here (its ``rotation_mode``) on its node
        (``ptk.MaNodes.TURN_MODE``), where a landing would turn it otherwise: a turn keyed by a
        quaternion or an axis and angle that Maya's own curves do not say, one that rests so,
        and a bone at rest that turns by angles where a landing finds nothing that needs them
        (:meth:`_lands_whole`)."""
        self.kept.forget(wires=True)
        records = self._records_of()
        led = {node_id for record in records for node_id in RigGraphBuilder.turned_whole(record)} - RigGraphBuilder.angles_read(records)
        moved = {node.obj for node in self.made if node.bone and node.obj.animation_data}
        driven = {(obj, curve.data_path) for obj in moved for curve in obj.animation_data.drivers}
        for node, made in self.made.items():
            if node.owner is None or not node.bone and ptk.SceneStoreBase.is_carrier(node.name):
                continue
            mode = node.owner.rotation_mode  # what a rig turns by drivers, a build drives by the same angles
            whole = node.id in led and (node.obj, node.owner.path_from_id("rotation_euler")) not in driven
            if mode != "QUATERNION" if self._lands_whole(node, made, whole) else len(mode) != 3:
                self.ma.give(made, ptk.MaNodes.TURN_MODE, mode)

    def _lands_whole(self, node: Stated, made: Any, led: bool) -> bool:
        """Whether a landing turns what *made* stands for by a quaternion, by the rule it goes by
        (``_NodeLanding._set``, ``_play_node``): one Maya plays as one; and a joint's bone, but
        where its joint turns in an order of its own, or by angles no quaternion is read back
        as, or where a channel of it plays. A rig that gives its turn whole (*led*) leaves it
        none of its own, unless it leaves an angle out, or that has keys beneath."""
        kept = self.kept
        if kept.plays_quaternion(made):
            return True
        if not node.joint or RigUtils.counted_from(node.owner) is not None:
            return False
        over = node.above if node.above and node.above.world is not None and not node.free else None
        if node.tilted or not _Turns.near(self._rest_turn(node, over), self._rested(node, over), 1e-4):
            return True  # it rests turned from its joint's zero, so none of its angles is the joint's
        if node.order != "xyz" or made.id in self.turned_aside:  # keys that wait land by its angles
            return False
        plays = {f"{what}{axis}" for what in ptk.MaNodes.MOVES for axis in "XYZ" if kept.source(made, f"{what}{axis}") is not None and not kept.holds(made, f"{what}{axis}")}
        turns = {plug for plug in plays if plug.startswith(ptk.MaNodes.MOVES[1])}
        beneath = [kept.mixed(made, plug) or (made, plug) for plug in turns]
        if led and len(turns) in (0, 3) and all(kept.keyed(*plug) is None for plug in beneath):
            return True
        return not plays and not kept.spells(made) and bool(_Turns.read_back(np.degrees(kept.three(made, "rotate"))))

    # ------------------------------------------------------------------ what the rig names past the tree
    def past(self, kind: str, path: str, channel: str) -> Optional[Tuple[Any, Sequence[Any]]]:
        """Where the file holds *channel* of what stands nowhere, the *kind* named *path*
        (``ptk.MaRigBuilder``'s *ends*): a number of the shader made of the material of that
        name, of one of its maps' gain or of where one lies (``ptk.MaShading.held``).
        ``None`` where the file holds no such thing."""
        group = next((group for material, group in self._groups.items() if material.name_full == path), None)
        if kind != ptk.RigNode.MATERIAL or group is None:
            return None
        return self._shading.held(self._shading.shader_of(group), channel)

    # ------------------------------------------------------------------ how each channel is held
    def held(self, made: Any, channel: str) -> Optional[Tuple[str, float, float]]:
        """How the file holds *channel* of the node it made as *made*: ``(attribute, scale,
        offset)``, the file's value of Blender's (``ptk.MaChannels``). Measured, not assumed:
        the channel is moved twice, by the math that placed the node, and the one attribute
        that moves with it, as far each time, is the one. ``None`` where it moves several, or
        none, or not in step (a quaternion's turn)."""
        node = self._node_of(made)
        if node is None:
            return None
        if channel not in self.PATHS:  # a property of its own: the file's of the same name
            return channel, 1.0, 0.0
        if node.owner is None or self._limit_basis(node.owner, self.PATHS[channel][0]) is not None:
            return None
        return self._held_by(node, channel)

    def limited(self, made: Any, channel: str) -> Optional[Tuple[str, float, float]]:
        """How the file holds *channel* of the node it made as *made* where limits of that hold it
        (``ptk.MaChannels.limited``): :meth:`held`, a quaternion's turn by the angles a limit reads it in."""
        node = self._node_of(made)
        return None if node is None or node.owner is None or channel not in self.PATHS else self._held_by(node, channel)

    def near(self, attr: str) -> float:
        """How near none an offset of *attr* is none (``ptk.MaChannels.near``): of a size, any is one."""
        return 0.0 if attr.startswith("scale") else self.NO_CHANNEL_OFFSET

    @staticmethod
    def _limit_basis(owner: Any, path: str) -> Optional[Any]:
        """Where *owner*'s *path* channels are told from for a limit to read them (:meth:`probed`): its rest,
        for a turn it holds by no angles; else None, where they are."""
        return np.eye(4) if path == "rotation_euler" and len(owner.rotation_mode) != 3 else None

    def _held_by(self, node: Any, channel: str) -> Optional[Tuple[str, float, float]]:
        """:meth:`held` of the *channel* of *node*, one of a turn a quaternion holds by the angles a limit reads."""
        path, index = self.PATHS[channel]
        found = self.probed(node, path, index, self._limit_basis(node.owner, path))
        if found is None:
            return None
        which, one, here, now = found
        scale = self._unit(float(one[which]), self._sizes_of(node, path))
        offset = float(here[which]) - scale * now
        attr = ("translate", "rotate", "scale")[which // 3] + "XYZ"[which % 3]
        return attr, scale, 0.0 if abs(offset) < self.NO_CHANNEL_OFFSET else offset

    def along(self, made: Any, channel: str) -> Optional[Tuple[Sequence[float], float, float]]:
        """How the translate of the node made as *made* holds *channel*, a part of its owner's
        location along no one axis of it (``ptk.MaChannels.along``): measured, as :meth:`held`."""
        node = self._node_of(made)
        path, index = self.PATHS.get(channel, ("", 0))
        if node is None or node.owner is None or path != "location":
            return None
        step = self._step(node, path)
        here, *moved = (self._placed_by(node, path, axis, by) for axis, by in ((0, 0.0), (0, step), (1, step), (2, step)))
        moves = np.stack([row - here for row in moved]) / step  # a row for each axis of the location
        if abs(moves[:, 3:]).max() * step > 1e-6 or abs(np.linalg.det(moves[:, :3])) < 1e-12:
            return None
        way = np.linalg.inv(moves[:, :3])[:, index]  # location = (translate - here) . way + the one it has
        scale = self._unit(1.0 / float(np.linalg.norm(way)), self._sizes_of(node, path))
        way = [round(float(v), 7) + 0.0 for v in way / np.linalg.norm(way)]
        offset = float(np.dot(way, here[:3])) - scale * float(node.owner.location[index])
        return way, scale, 0.0 if abs(offset) < self.NO_CHANNEL_OFFSET else offset

    def sets_aside(self, made: Any) -> bool:
        """Whether the joint made as *made* sets aside all the size its parent stands at, as its
        bone does (``ptk.MaChannels.sets_aside``), not that one's own alone."""
        node = self._node_of(made)
        if node is None or node.bone is None or node.bone.inherit_scale not in ("NONE", "NONE_LEGACY"):
            return False
        return not any(RigUtils.takes_size_by(node.owner, con) for con in node.owner.constraints)

    @contextlib.contextmanager
    def _where_sized(self, node: Any) -> Iterator[bool]:
        """Stand where what *node* hangs under has a size (one popped in from nothing has none as the file opens,
        and then shows nothing under it a place): at this frame, else the nearest read where it does. How a
        node's channels are held is the same at each. Whether there is one."""
        over = self._frame_of(node)
        size = np.ones((1, 3)) if over is None else np.linalg.norm(over.sized[:, :3, :3], axis=1)
        sized = np.broadcast_to(size.min(axis=1) > self.LEAST_OF * size.max(axis=1), len(self.frames) + 1)
        if sized[0]:
            yield True
            return
        rows = [row for row in np.flatnonzero(sized) if row]
        if not rows or node.moved is not None:
            yield False
            return
        now = self.scene.frame_current
        self._row = min(rows, key=lambda row: abs(self.frames[row - 1] - now))
        try:
            with CoreUtils.preserved_frame(self.scene):
                CoreUtils.frame_player(self.scene)(self.frames[self._row - 1])
                yield True
        finally:
            self._row = 0

    #: An axis this much shorter than another is what rounding leaves of none.
    LEAST_OF = 1e-12

    def probed(self, node: Any, path: str, index: int, basis: Any = None) -> Optional[Tuple[int, Any, Any, float]]:
        """``(the file's one channel, of translate, rotate and scale in a row, that moves as
        *node*'s owner's *path* channel *index* moves twice: in step, as far each time; how
        far each moves for one of the channel's; where they all stood, and the channel)``, else ``None``: it
        moves several, or none, or not in step. A quaternion's channel is its turn about its own
        axis; from *basis*, where given."""
        if node.owner is None:
            return None
        with self._where_sized(node) as sized:
            return self._moved_twice(node, path, index, basis) if sized else None

    def _step(self, node: Any, path: str) -> float:
        """How far *node*'s owner's *path* channels are moved to be measured (:attr:`STEPS`): a place as far as it stands off,
        a bone's in its armature too, for single precision holds one by its size; a turn and a size are held as near anywhere."""
        if path != "location":
            return self.STEPS[path]
        held = (node.owner.location, node.obj.matrix_world.translation, *([node.owner.matrix.translation] if node.bone else ()))
        return max(self.STEPS[path], *(abs(v) for at in held for v in at))

    def _moved_twice(self, node: Any, path: str, index: int, basis: Any) -> Optional[Tuple[int, Any, Any, float]]:
        """:meth:`probed` at the frame the scene stands at. How its channels are held no size of its own changes: each of
        0, which shows no turn, is measured as one of 1."""
        owner, step = node.owner, self._step(node, path)
        try:
            here, moved, twice = (self._placed_by(node, path, index, by, basis, sized=True) for by in (0.0, step, 2.0 * step))
        except np.linalg.LinAlgError:
            return None
        one, two = moved - here, twice - here
        one[3:6], two[3:6] = (one[3:6] + 180.0) % 360.0 - 180.0, (two[3:6] + 180.0) % 360.0 - 180.0
        which = int(np.argmax(np.abs(one)))
        rest = np.abs(np.stack((one, two)))
        if which // 3 == 2:  # a turn is told in degrees, a size as a factor: the same noise is 57 times as much
            rest[:, 3:6] = np.radians(rest[:, 3:6])
        rest = np.delete(rest, which, axis=1)
        near = self.IN_STEP * abs(one[which])
        if abs(one[which]) < 1e-9 or rest.max() > near or abs(two[which] - 2.0 * one[which]) > near:
            return None
        now = self._own_scale(node, sized=True)[0] if path == "scale" else getattr(owner, path)
        return which, one / step, here, float(now[index]) if basis is None else 0.0

    def _own_scale(self, node: Any, sized: bool) -> Tuple[Any, Any, Any]:
        """``(the scale channels of *node*'s owner, the size those and its delta make, which axes of that are none)``; *sized*,
        with a size of 1 along each that is none."""
        scale, delta = np.array(node.owner.scale, "f8"), 1.0 if node.bone else np.array(node.owner.delta_scale, "f8")
        none = self._unsized(node.owner) & sized
        scale = np.where(none, np.copysign(1.0, scale) / np.where(delta == 0.0, 1.0, np.abs(delta)), scale)
        return scale, np.where(none, np.copysign(1.0, scale * delta), scale * delta), none

    #: Each of Blender's lock families, with the channel it locks and the file's channel.
    LOCKS = (("lock_location", "location", "t"), ("lock_rotation", "rotation_euler", "r"), ("lock_scale", "scale", "s"))

    def _locks(self) -> None:
        """Lock each node's channels as its object or bone locks its own: a family locked
        whole, whole; an axis on the one channel of the file's that it moves alone
        (:meth:`probed`, the measure :meth:`held` keys by). One that moves no one is told. And each
        attribute Maya kept locked, of the node or of what it draws (``NodeUtils.MAYA_LOCKED_PROP``),
        that nothing plays: Maya wires none that is."""
        for node, made in self.made.items():
            owner = node.owner
            if owner is None or not (node.bone or not ptk.SceneStoreBase.is_carrier(node.name)):  # as :meth:`_node` stands it
                continue
            shapes = [shape for shape in (self.ma.nodes[uid] for uid in made.children) if self.ma.is_a(shape, "shape")]
            for held, at in ((owner, made), *(((self._drawn_as(node) or node.obj).data, shape) for shape in shapes[:1] if not node.shown)):
                for name in (held.get(NodeUtils.MAYA_LOCKED_PROP) or {}).keys() if held is not None else ():
                    attr = Properties.attr(held, name)
                    if name in held.keys() and self.ma.long(at, attr) and not any(part in at.sources for part in (attr, *self.ma.children_of(at, attr))):
                        self.ma.say(at, f'setAttr -l on ".{attr}"')
            for family, (name, path, short) in enumerate(self.LOCKS):
                held = [bool(v) for v in getattr(owner, name)]
                if all(held):
                    self.ma.say(made, f'setAttr -l on ".{short}"')
                    continue
                for index in (i for i, on in enumerate(held) if on):
                    found = self.probed(node, path, index)
                    if found is None or found[0] // 3 != family:
                        self.notices.append(f"{owner.name}: its {path} lock {'XYZ'[index]} moves no one channel of the file's; left off")
                        continue
                    self.ma.say(made, f'setAttr -l on ".{short}{"xyz"[found[0] % 3]}"')

    def _share(self) -> None:
        """Say of each object that has its light, or its camera, in common with others which
        that is (``ptk.MaNodes.SHARED``), and have what a rig sets of the first set each: a shape apiece
        in Maya. What a light, or an armature no other object has, is called is said too where that is
        not its object's name: no shape is named for either."""
        shared: Dict[Any, List[Tuple[Any, Any]]] = {}
        for node, made in self.made.items():
            if not node.bone and not node.shown and node.obj.type in ("LIGHT", "CAMERA", "ARMATURE"):
                shared.setdefault(node.obj.data, []).append((node.obj, made))
        for data, nodes in shared.items():
            obj = nodes[0][0]
            named = CoreUtils.strip_dup_suffix(data.name) != CoreUtils.strip_dup_suffix(obj.name)
            said = obj.type != "ARMATURE" if len(nodes) > 1 else named and obj.type != "CAMERA"
            for _obj, made in nodes if said else ():
                self.ma.give(made, ptk.MaNodes.SHARED, data.name)
            first, *others = [next((kid for uid in made.children for kid in (self.ma.nodes[uid],) if self.ma.is_a(kid, "shape") and kid.type != "locator"), None) for _obj, made in nodes]
            for shape in others if first is not None else ():
                for plug, (uid, out) in list(first.sources.items()) if shape is not None and shape.type == first.type else ():
                    if plug not in shape.sources:
                        self.ma.wire(self.ma.nodes[uid], out, shape, plug)

    def _limits(self) -> None:
        """Limit each node's channels as its object's or bone's own constraints hold its own
        (``RigUtils.limits_of``), or its bone's IK limits the turn an IK gives it: each on the
        one channel of the file's that it moves alone. One that moves no one is told, as is one
        that what the node plays goes past: Maya would hold the keys within it. What
        keys play of one goes onto the end of the node's that it is (``SettingPlugs.keys``)."""
        words = tuple(ptk.MaEval.LIMITED.values())
        for node, made in self.made.items():
            owner = node.owner
            if owner is None:
                continue
            held = {**RigUtils.limits_of(owner), **(IkReach.limits_of(node.obj, owner) if node.bone else {})}
            played = SettingPlugs.limits_play(owner)
            held.update((at, (None, None)) for at in played if at not in held)
            for (path, index), sides in held.items():
                found = self.probed(node, path, index, self._limit_basis(owner, path))
                if found is None or found[0] // 3 != list(RigUtils.LIMITS).index(path):
                    if any(self._keeps(owner, words[1], axis, sides) for axis in "XYZ") and path == "rotation_euler":
                        continue
                    self.notices.append(f"{owner.name}: the limit of its {path} {'XYZ'[index]} holds no one channel of the file's; left off")
                    continue
                which, one, here, now = found
                ends = [None if side is None else float(here[which] + one[which] * (side - now)) for side in sides]
                ends = ends[::-1] if one[which] < 0.0 else ends
                if self._keeps(owner, words[which // 3], "XYZ"[which % 3], ends):
                    continue
                by = float(one[which])
                unit = by, float(here[which] - by * now)
                if (path, index) in played:
                    self._limits_from.setdefault(node, {})[which] = (path, index), *unit
                plays = {(end if by > 0.0 else 1 - end, switch): (value, curve) if switch else (value * unit[0] + unit[1], curve and curve.with_values_mapped(*unit)) for (end, switch), (value, curve) in played.get((path, index), {}).items()}
                if self._beyond(node, which, ends, plays):
                    self.notices.append(f"{owner.name}: its {path} {'XYZ'[index]} goes past its limit by the keys the file has, a key a frame, and Maya would hold them within it; the limit is left off")
                    continue
                names = [f"{end}{words[which // 3]}{'XYZ'[which % 3]}Limit" for end in ("min", "max")]
                for name, side in zip(names, ends):
                    if side is not None:
                        self.ma.put(made, name, side)
                        self.ma.put(made, f"{name}Enable", True)
                for (end, switch), (value, curve) in plays.items():
                    name = f"{names[end]}Enable" if switch else names[end]
                    self.ma.put(made, name, bool(value) if switch else value)
                    if curve:
                        times = curve.times()
                        self.parts.play(made, name, times, [curve.evaluate(time) for time in times], keys=[curve])
            called = RigUtils.limits_called(owner) if held else []
            if called:
                self.ma.give(made, ptk.MaEval.STACK, json.dumps(called, separators=(",", ":")))

    def _held_otherwise(self) -> Set[Tuple[Any, str]]:
        """``(its data-block, its data path)`` of each limit of a node's own channel that the file's own limits
        would not hold as it plays: where its ends cross (``OwnLimits.crossed``) and the file's channel would be
        held to the other of them, for Maya holds one to its least, then to its most, whatever way it
        runs; or two hold one end of it (``RigUtils.contested``). Its rig holds it as it is held here."""
        out: Set[Tuple[Any, str]] = set()
        for node in self.nodes.values():
            owner = node.owner
            if owner is None or not any(con.type in RigUtils.LIMITS.values() for con in owner.constraints):
                continue
            crossed = self.own_limits(owner).crossed()
            for path, index in RigUtils.limits_of(owner):
                found = self.probed(node, path, index, self._limit_basis(owner, path)) if (path, index) in crossed else None
                if found is not None and crossed[path, index] != (found[1][found[0]] < 0.0) or RigUtils.contested(owner, path, index):
                    out.update((con.id_data, con.path_from_id()) for con in owner.constraints if con.type == RigUtils.LIMITS[path] and RigUtils.is_own_limit(owner, con))
        return out

    def _beyond(self, node: Any, which: int, ends: Sequence[Optional[float]], plays: Mapping[Tuple[int, bool], Tuple[float, Any]]) -> bool:
        """Whether *node* is stated by where it stands, not by what its own channels are set to, and
        Maya, which holds a channel to its least and then to its most, moves the file's channel *which* from there
        at some frame, by its *ends* as they play (*plays*, by an end and whether it is its switch, as
        ``SettingPlugs.limits_play``): what a driver sets of them, now alone."""
        if node.place is None or self.mixes(node) or self.told_motion.tells(node):
            return False
        values, near = np.asarray(node.place[which // 3])[:, which % 3], self.nearness(node)[which // 3] * 10.0

        def rows(end: int, switch: bool, still: float) -> Any:
            now, curve = plays.get((end, switch), (still, ()))
            return np.array([now, *(curve.evaluate(frame) if curve else math.nan if curve is None else now for frame in self.frames)][: len(values)], "f8")

        held = values
        for end, side, hold, none in zip((0, 1), ends, (np.fmax, np.fmin), (-math.inf, math.inf)):
            on = rows(end, True, 1.0) > 0.5
            held = np.where(on, hold(held, rows(end, False, none if side is None else side)), held)
        return bool((np.abs(held - values) > near).any())

    @staticmethod
    def _keeps(owner: Any, word: str, axis: str, ends: Sequence[Optional[float]]) -> bool:
        """Whether a limit of *owner*'s only says what its joint's own switch does, which rides
        by its name: that the joint keeps *axis* from its IK (``ptk.MaEval.kept``), at one value."""
        free = ptk.MaEval.FREE.get(f"rotate{axis}") if word == ptk.MaEval.LIMITED["rotate"] else None
        return free is not None and free in owner.keys() and not owner[free] and None not in ends and abs(ends[1] - ends[0]) < 1e-4

    def own_place(self, made: Any) -> Optional[Tuple[Any, Any, Any]]:
        """``(translate, rotate, scale)`` the file would state the node it made as *made* by
        were its own channels alone to place it (``ptk.MaChannels``): a bone's, under where
        the bone above it stands, whatever a solver or a constraint makes of it; an object's
        a constraint holds, under its parent. ``None`` for any other object: its channels
        are where it stands. A bone a switch turns (:meth:`_started`) is placed by where its
        solve starts it."""
        node = self._node_of(made)
        if node is None or not (node.bone or self._held_frame(node) is not None):
            return None
        try:
            placed = self._placed_by(node, "location", 0, 0.0, basis=self._started(node))
        except np.linalg.LinAlgError:
            return None
        return placed[:3], placed[3:6], placed[6:]

    def rests(self, made: Any) -> Dict[str, Any]:
        """The rests the object of the node the file made as *made* holds by Maya's names
        (``ptk.MaChannels.rests``, ``ScenePlaces.hold_rests``)."""
        node = self._node_of(made)
        held = None if node is None else node.owner
        return {name: tuple(held[name]) for name in ptk.MaNodes.RESTED if held is not None and name in held.keys()}

    @staticmethod
    def _started(node: Any) -> Any:
        """The basis a solve starts *node*'s bone from where a switch turns it: a Copy
        Rotation of another bone's turn (``RigUtils.switched_by``), whose source a solver
        turns. Its own basis, turned as the copy turns it by that bone's channels; None for
        any other."""
        from mathutils import Matrix

        owner = node.owner
        twin = RigUtils.switched_by(node.obj, owner) if node.bone else None
        if twin is None:
            return None
        off = (owner.bone.matrix_local.to_3x3().inverted() @ twin.bone.matrix_local.to_3x3()).to_quaternion()
        move, _turn, size = owner.matrix_basis.decompose()
        return np.array(Matrix.LocRotScale(move, off @ twin.matrix_basis.decompose()[1] @ off.inverted(), size))

    #: A length a reader draws a bone at, of the bone's, that is the bone's.
    SAME_LENGTH = 1e-5

    def _bone_length(self, node: Stated) -> Optional[float]:
        """How long *node*'s bone is, in its joint's own space as the translate of what hangs
        under it, where a reader would draw it otherwise (``ptk.MaNodes.BONE_LENGTH``): by the
        mean of how far the bones under it stand; one that ends its chain, as long as the joint
        it hangs from; one over no joint, twice its radius; ``None`` where that is its length."""
        bone = node.bone
        apart = [d for d in ((child.head_local - bone.head_local).length for child in bone.children) if d > 1e-9]
        over = self.nodes.get((node.obj, bone.parent.name)) if bone.parent is not None else None
        parent = bone.parent if over is not None and over.joint else None
        # a joint over no joint is drawn twice as long as its radius is wide
        drawn = float(np.mean(apart)) if apart else parent.length if parent is not None else 2.0 * bone.head_radius
        if abs(drawn - bone.length) <= _NodeLanding._reach(np.array(bone.tail_local)) / 2.0:  # which joins what stands there
            return None
        along = np.array(NodeUtils.joint_turn(bone), "f8")[:3, 1] / np.array(NodeUtils.bound_size(bone), "f8")
        return bone.length * float(np.linalg.norm(along))

    @classmethod
    def _joined(cls, node: Stated) -> Optional[bool]:
        """Whether *node*'s bone is joined to its parent's tail, where a landing would take it
        otherwise (``ptk.MaNodes.BONE_JOINED``), which joins a joint nothing draws that stands
        there all through the scene and no other; ``None`` where it would not. One that only
        stands there is told as widely as twice the reach a landing goes by, past which no
        rounding takes it in."""
        bone, places = node.bone, node.place[0]
        joins = node.joint and node.owner.custom_shape is None
        if bone.use_connect or not joins or bone.parent is None:
            return True if bone.use_connect and not joins else None
        if np.ptp(places, axis=0).max() > cls.SAME_LENGTH * max(1.0, np.abs(places).max()):
            return None
        return False if (bone.head_local - bone.parent.tail_local).length <= 2.0 * _NodeLanding._reach(np.array(bone.head_local)) else None

    def _bone_axes(self, node: Stated) -> Optional[Sequence[float]]:
        """How *node*'s bone stands from its joint, in degrees, where a landing would point it
        another way (``ptk.MaNodes.BONE_AXES``, ``_NodeLanding._pointed``): along the axis of
        its joint nearest to its children, as the joint it hangs from where it has none, and a
        lone one by Maya's own. ``None`` where that is how it stands, and where a rig's
        record turned it from there (its words say how): the next landing turns it so again."""
        bone = node.bone
        turn = np.array(NodeUtils.joint_turn(bone), "f8")
        here = self._back(np.array(node.obj.matrix_world) @ np.array(bone.matrix_local) @ np.linalg.inv(turn))
        under = [held for held in self._bones_under.get(node, ()) if held.joint or held.obj is node.obj]
        if under:
            lands = NodeUtils.turn_toward([(here @ np.array((*(held.obj.matrix_world @ held.bone.head_local), 1.0)))[:3] for held in under])
        else:
            lands = NodeUtils.joint_turn(node.above.bone) if node.above is not None and node.above.joint else NodeUtils.JOINT_TURN
        if np.abs(np.array(lands, "f8") - turn).max() <= NodeUtils.A_QUARTER:
            return None
        if NodeUtils.joint_axes(bone) != NodeUtils.JOINT_AXES and node.id in self._recorded:
            return None
        return [round(math.degrees(v), 9) + 0.0 for v in ptk.MaMatrix.euler(turn.T.ravel().tolist())]

    def _records_of(self) -> List[Any]:
        """The records of the rig stated."""
        return [ptk.RigRecord.from_dict(record) for record in ((self.statements.get("rig") or {}).get("graph") or {}).get("records") or ()]

    def _held_frame(self, node: Any) -> Any:
        """The frame *node*'s object's own channels count from (``RigUtils.own_frame``) where
        a constraint holds it, or the empty that turns for it (:attr:`turners`), whole
        (:meth:`ScenePlaces.rests_under`) or in part (:meth:`ScenePlaces.mixes`), or limits do
        (``RigUtils.limits_of``): its world then is no measure of them. ``None`` where nothing
        holds it so, or where only its world tells."""
        if not (ScenePlaces.rests_under(node.obj, turner=self.turners.get(node.obj)) or self.mixes(node) or RigUtils.limits_of(node.obj)):
            return None
        frame = RigUtils.own_frame(node.obj)
        return None if frame is None else np.array(frame)

    def _unit(self, scale: float, sizes: Iterable[float] = ()) -> float:
        """*scale* as the unit factor it is (``ptk.MathUtils.unit_factor``): a
        meter's centimeters, a radian's degrees, the scene's unit, or
        that times one of the *sizes* what it measures is told at (:meth:`_sizes_of`)."""
        units = [unit * size for size in (1.0, *sizes) for unit in (math.degrees(1.0), 1.0, self.scale)]
        return ptk.MathUtils.unit_factor(scale, self.UNIT_NEAR, units)

    @staticmethod
    def _sizes_of(node: Stated, path: str) -> List[float]:
        """What the *path* channel of *node*'s bone is told over: the size it was bound at,
        for its scale, and that of the bone above, for its place (``NodeUtils.bound_size``)."""
        bone = node.bone if path == "scale" or node.bone is None else node.bone.parent
        if bone is None or path not in ("scale", "location"):
            return []
        return [size if path == "scale" else 1.0 / size for size in map(abs, NodeUtils.bound_size(bone)) if size != 1.0]

    def axes(self, made: Any) -> Optional[Any]:
        """How the node the file made as *made* turns from the one it was made of
        (``ptk.MaChannels``): a joint from its bone, by the turn its bone's two words name
        (:meth:`_joint`), a landed file's root by the turn between the two apps' axes (its group
        has the file's own, as a handle has: ``Stated.carries``), and any by a rotate axis its bone
        or object does not stand turned by (``Stated.tilt``); ``None`` for any other node, which keeps its object's axes."""
        node = self._node_of(made)
        if node is None:
            return None
        turn = self._joint(node.bone)[:3, :3] if node.joint else np.array(self.crossing.turn).T if self._was_world(node) else None
        if node.tilt is not None and not node.tilted and (node.joint or node.carries or node.orient is not None):
            turn = node.tilt if turn is None else turn @ node.tilt
        return None if turn is None else turn.tolist()

    def size(self, made: Any) -> Sequence[float]:
        """How large the node the file made as *made* was bound (``ptk.MaChannels.size``): a
        joint's bone rests at no size (``NodeUtils.bound_size``)."""
        node = self._node_of(made)
        return (1.0, 1.0, 1.0) if node is None or node.bone is None else NodeUtils.bound_size(node.bone)

    def origin(self, made: Any) -> Sequence[float]:
        """The point of the node the file made as *made*, in its own frame, where its object
        stands (``ptk.MaChannels.origin``): the pivot its object's origin is stated as."""
        node = self._node_of(made)
        return (0.0, 0.0, 0.0) if node is None or node.pivot is None else tuple(float(v) for v in node.pivot[0])

    def weight_plugs(self, made: Any, weight: str) -> List[Tuple[Any, str]]:
        """Where the file holds the value a graph calls *weight* of the shape keys of the object
        made as *made* (``ptk.MaChannels.weight_plugs``): each object that wears them under
        modifiers of its own is stated with a blend shape of its own."""
        node = self._node_of(made)
        block = None if node is None else ShapeWeights.of(node.obj)
        name = None if block is None else next((name for name, word in ShapeWeights.words(block).items() if word == weight), None)
        path = "" if name is None else block.key_blocks[name].path_from_id("value")
        return [(blend, plugs[path]) for blend, plugs in self.targets.get(block, ()) if path in plugs]

    def deform_plugs(self, made: Any, word: str) -> Optional[List[Tuple[Any, str, float, float]]]:
        """Where the file holds the number *word* of what deforms the object made as *made*
        (``ptk.MaChannels.deform_plugs``)."""
        node = self._node_of(made)
        return [] if node is None else self.bends.plugs(node.obj, word)

    def world(self, node: Any = None) -> List[float]:
        """Blender's world as the file's (``ptk.MaChannels.world``): its axes stood the
        file's way up and its meters the file's centimeters, by rows. For a bone that hangs under
        none, the frame of its armature, which the file has none of."""
        held, frame = self._node_of(node), np.eye(4)
        if held is not None and held.bone:
            frame[:3, :3] = np.array(held.obj.matrix_world)[:3, :3]
        return [float(v) for v in (self.upright @ frame).T.flatten()]

    def length(self, space: Any = None) -> float:
        """A length between two of the scene's points, in the file's centimeters; one in the
        frame of the node the file made as *space*, as that frame holds it: the file stands
        each node where the scene does, so its size there and here tells (a root that holds
        the scene's unit at 0.01 stands at 1 in the file). One that has no size now tells
        nothing, and is as large in the file as here."""
        node = self._node_of(space)
        if node is None or node.world is None:
            return self.scale
        sizes = np.linalg.norm(node.world[:, :3, :3], axis=1)
        if (sizes[0] <= np.maximum(sizes.max(axis=0) / self.FLAT, self.UNSEEN * self.scale)).any():
            return 1.0
        stood = node.world[0] @ self.upright if self._was_world(node) else node.world[0]  # a file's root, in its own unit again
        here = abs(np.linalg.det(stood[:3, :3])) ** (1.0 / 3.0)  # Blender's size, in the file's axes and unit
        there = abs(np.linalg.det(self._stands(space)[:3, :3])) ** (1.0 / 3.0)
        return self._unit(float(here / there)) if there > 1e-12 else self.scale

    def _park(self, landing: Any) -> None:
        """Keep the clips of the scene's Key Stash in the file's (``ptk.MaKeyStash``)."""
        self.kept.forget(wires=True)
        parked = Parked(self)
        clips = parked.clips(self.parked)
        if clips:
            ptk.MaKeyStash.write(ptk.MaTextScene(self.ma, self.kept), self.ma.path, clips, CoreUtils.frame_rate(self.scene), landing.shots or None)
        if parked.left:
            self.notices.append(f"Key Stash: parked keys of what Maya has no channel of stay behind: {', '.join(parked.left)}.")

    def _mute(self) -> None:
        """Mute each channel the scene mutes, over its keys (``ptk.MaMutes``)."""
        self.kept.forget(wires=True)
        parked = Parked(self)
        for said in parked.rows(self._silent):
            if not ptk.MaMutes.write(self.ma, self.kept, said["node"], said["plug"], said["curve"], said.get("axes", "")):
                parked.left[f"{said['node'].name}.{said['plug']}"] = None
        if parked.left:
            self.notices.append(ptk.MaUnread.told(dict.fromkeys(parked.left, "keys"), "channel lands", "channels land", "without its muted keys"))

    def _placed_by(self, node: Any, path: str, index: int, by: float, basis: Any = None, sized: bool = False) -> Any:
        """Translate (cm), rotate (degrees) and scale the file states *node* at, with its
        owner's (``Stated.owner``) *path* channel moved *by* and nothing else: :meth:`_stand`'s
        place, at this frame, parted as it parts one (:meth:`_stated_place`). The channel
        moves inside the owner's basis (*basis* in its place, where given), so its deltas
        stay as Blender composes them. *sized*: with a size of 1 of its own where it has none."""
        from mathutils import Euler, Matrix

        owner, angles = node.owner, None
        scale, sizes, none = self._own_scale(node, sized)
        if basis is None:
            basis = np.array(RigUtils.sized_basis(owner, 1.0) if none.any() else owner.matrix_basis)
            for at in np.flatnonzero(none):
                basis[:3, at] /= np.linalg.norm(basis[:3, at])
        basis = np.array(basis)
        if path == "location":
            basis[index, 3] += by
        elif path == "scale":
            basis[:3, index] *= (scale[index] + by) / scale[index]
        else:  # (turn and delta) @ size, its own turn moved: turn @ (was.T @ now) @ size
            if len(owner.rotation_mode) == 3:
                was = np.array(Euler(owner.rotation_euler, owner.rotation_mode).to_matrix())
                angles = list(owner.rotation_euler)
                angles[index] += by
                turn = was.T @ np.array(Euler(angles, owner.rotation_mode).to_matrix())
            else:  # a quaternion's, or an axis angle's: about its own axis, as its lock holds it
                turn = np.array(Matrix.Rotation(by, 3, "XYZ"[index]))
            basis[:3, :3] = basis[:3, :3] / sizes @ turn * sizes
        return self.stood_by(node, [basis], angles)[0]

    def stood_by(self, node: Any, bases: Sequence[Any], angles: Any = None) -> Any:
        """Translate (cm), rotate (degrees) and scale the file states *node* at, a row for each
        of *bases*, its owner's basis then (``matrix_basis``), at this frame; *angles* are what
        its owner's turn channels hold, once or at each, its own now where ``None``."""
        return np.hstack(self.stated_by(node, bases, angles)[:3])

    def stated_by(self, node: Any, bases: Sequence[Any], angles: Any = None, carried: Any = None, scales: Any = None) -> Any:
        """:meth:`stood_by`, as ``Stated.place`` holds it; *carried* is the shear an object carries
        and its scale (``Carried.values``) at each of *bases*, and *scales* what its owner's scale channels hold there, what it has now where ``None``."""
        over, stand = self._frame_of(node), None if node.bone or node.sides is not None else self._stands_on(node)
        if carried is None and not node.bone and not node.shown:
            carried = Carried.values(node.obj)
        skews = None if carried is None else Carried.beneath(np.asarray(carried, "f4").astype("f8"))  # as :meth:`_read` reads it
        return self._stated_place(node, over, self._local_by(node, over, np.array(bases), stand, skews), angles, scales)

    def _stands_on(self, node: Any) -> Any:
        """The frame the channels of the object *node* is count from, as it stands now: the same wherever
        they stand it."""
        obj, ends = node.obj, bool(NodeTail.of(node.obj))
        frame, basis = self._held_frame(node), np.array(obj.matrix_basis, "f8")
        if frame is None and (ends or self.added_to(obj) or not np.linalg.det(basis[:3, :3])):  # one of no size measures nothing
            frame = RigUtils.own_frame(obj)
        return np.array(obj.matrix_world, "f8") @ np.linalg.inv(basis) if frame is None else np.array(frame)

    def _local_by(self, node: Any, over: Any, bases: Any, stand: Any, skews: Any = None) -> Any:
        """Where *node* stands over *over*, a 4 x 4 for each of *bases* (its owner's), an object on
        *stand* (:meth:`_stands_on`) with the shear *skews* beneath it, one or one each, where it
        carries any."""
        if node.sides is not None:  # its own channels alone say it, as :meth:`_local` found
            before, after = node.sides
            channels = bases if node.bone else self._ended(node.obj, bases) if skews is None else self._ended(node.obj, bases) @ skews
            local = self._sized_along((before if before.ndim == 2 else self._at_row(before)) @ channels @ after, self._at_row(self._taken(node, over)))
        else:
            world = self._world_by(node, bases, stand, skews)
            local = world if over is None else self.under(self._at_row(over.world), world, real=self._at_row(over.sized))
        if node.apart:  # its parent's own size is set aside, as :meth:`_stand` sets it
            local = self._sized_along(local, self._at_row(self._sizes(over)))
        return local

    @staticmethod
    def _ended(obj: Any, bases: Any) -> Any:
        """Where the object *obj* ends with its own channels at each of *bases* (4 x 4s), in what those count from
        (``NodeTail.past``)."""
        from mathutils import Matrix

        return np.array([np.array(NodeTail.past(obj, Matrix(basis))) for basis in bases.tolist()]) if NodeTail.of(obj) else bases

    def _at_row(self, rows: Any) -> Any:
        """The one of *rows*, a row now and at each frame read, or a still one, the scene stands at."""
        return rows[self._row : self._row + 1] if len(rows) > 1 else rows[:1]

    def _world_by(self, node: Any, bases: Any, stand: Any, skews: Any = None) -> Any:
        """Where *node* stands as the file states it, a 4 x 4 for each of *bases*, as :meth:`_local_by`
        takes them (altered)."""
        from mathutils import Matrix

        owner = node.owner
        if node.bone:
            counts = RigUtils.counted_from(owner)
            if counts is not None:  # its channels turn it from there
                bases[:, :3, :3] = np.array(counts) @ bases[:, :3, :3]
            poses = [Matrix(basis) for basis in bases.tolist()]
            if self._told_whole(node):
                poses = [RigUtils.posed_whole(owner, basis) for basis in poses]
            else:
                poses = [node.obj.convert_space(pose_bone=owner, matrix=basis, from_space="LOCAL", to_space="POSE") for basis in poses]
                taken = RigUtils.size_taken(owner)
                poses = poses if taken is None else [pose @ taken for pose in poses]
            above = self._own_now(node.obj).get(owner.parent.name) if owner.parent is not None else None
            if above is not None:  # under where the bone above is stated: by its own channels
                moved = above @ owner.parent.matrix.inverted()
                poses = [moved @ pose for pose in poses]
            world = np.array(node.obj.matrix_world, "f8") @ np.array([np.array(pose) for pose in poses]) @ self._joint(node.bone)
        else:
            world = stand @ self._ended(owner, bases)
            world = world if skews is None else world @ skews
        world = self.upright @ world
        if node.moved is not None:  # with what it hangs under, by that one's own channels
            world = node.moved @ world
        if node.base is not None:  # as :meth:`_read` places one that takes nothing of its parent
            world = np.linalg.inv(node.base[0]) @ world
        return world @ node.point  # from its own point, as :meth:`_stand` stands it

    def write(self, path: str, sections: Optional[Mapping[str, Any]] = None, **statements: Any) -> str:
        """Write the file to *path*, with what else is said of the scene (:meth:`state`),
        and return it. An image inside the project *path* lies in is named by its path in it."""
        self._shading.project, self.ma.path = ptk.Workspace.spelling(path), path
        self.state(sections, **statements)
        written = self.ma.write(path)
        if self.ma.numbered:
            self.notices.append(f"Letters this computer's code page ({self.ma.codeset()}) has not, which Maya has no way to hold, read by their numbers there (&#21517;), and are themselves again here.")
        return written
