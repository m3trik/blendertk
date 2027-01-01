# !/usr/bin/python
# coding=utf-8
"""Read a Blender rig into a RigGraph -- the Blender side of phase 2.

The twin of ``ptk.MaReading.graph``, which reads a Maya rig from its file. Object constraints,
pose-bone constraints and drivers become records in the six shapes of
``ptk.RigGraph``; anything that drives the scene but has no
op is emitted as ``opaque`` rather than skipped, so ``RigGraph.coverage()`` --
not the plan's severity -- is what says the graph is complete.

Identity is a path (:meth:`RigGraphExtractor.node_id`): the parent chain, each the one
name that tells it apart (``NodeUtils.sole_name``) as a prim path spells it; a bone's id
is its armature's path plus the bone name, which is what the Maya builder
resolves to a joint.

``import bpy`` is deferred into the call bodies (no import side effects), so
the surface resolves under headless ``--background`` and in plain-venv tests.
"""

from __future__ import annotations

import ast
import functools
import itertools
import math
import re
from types import MappingProxyType, SimpleNamespace
from typing import AbstractSet, Any, Callable, Collection, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple, Union

import pythontk as ptk

from blendertk.core_utils._core_utils import CoreUtils
from blendertk.core_utils.fcurves import Fcurves
from blendertk.core_utils.units import Units
from blendertk.node_utils._node_groups import NodeGroup, NodeInputs
from blendertk.node_utils._node_utils import NodeUtils
from blendertk.node_utils._nurbs_surface import NurbsCage
from blendertk.node_utils.properties import Properties
from blendertk.rig_utils._carried import Carried
from blendertk.rig_utils._control_colors import ControlColors
from blendertk.rig_utils._deform_numbers import DeformNumbers
from blendertk.rig_utils._ik_reach import IkReach
from blendertk.rig_utils._node_switches import NodeSwitches
from blendertk.rig_utils._rig_graph_beneath import Beneath
from blendertk.rig_utils._rig_graph_character import _RigGraphCharacterReading
from blendertk.rig_utils._rig_graph_folds import IkFold
from blendertk.rig_utils._rig_graph_laid import _RigGraphLaidReading
from blendertk.rig_utils._rig_graph_mechanisms import _RigGraphMechanismsInternal
from blendertk.rig_utils._rig_graph_networks import _RigGraphNetworksInternal
from blendertk.rig_utils._rig_graph_paths import MOTION_PATH
from blendertk.rig_utils._rig_graph_rivets import FACES, RIVET, SURFACE_RIVET
from blendertk.rig_utils._rig_graph_settings import SettingPlugs
from blendertk.rig_utils._rig_graph_stacks import StackProgram
from blendertk.rig_utils._node_tail import NodeTail
from blendertk.rig_utils._rig_root import RigRoot
from blendertk.rig_utils._rig_utils import RigUtils
from blendertk.rig_utils._shared_solves import _SharedSolvesReading
from blendertk.rig_utils._shape_weights import ShapeWeights
from blendertk.rig_utils._stand_ins import StandIns
from blendertk.rig_utils._whole_numbers import WholeNumbers


class _Keys:
    """A key curve beside a driver's variables: what a word of its math (``keyed``) reads a
    number through."""

    type, targets = "KEYS", ()

    def __init__(self, name: str, curve: ptk.KeyCurve):
        self.name, self.keys = name, curve.to_dict()


class _Axis:
    """One axis of the size a driver variable *var* reads the average of, as a variable reads one."""

    type = "TRANSFORMS"

    def __init__(self, name: str, var: Any, axis: str):
        held = var.targets[0]
        said = {word: getattr(held, word) for word in ("id", "id_type", "data_path", "bone_target", "transform_space", "rotation_mode")}
        self.name, self.targets = name, [SimpleNamespace(**said, transform_type=f"SCALE_{axis}")]


class _RigGraphExtractorInternal(_RigGraphMechanismsInternal, _RigGraphCharacterReading, _RigGraphLaidReading, _SharedSolvesReading):
    """Readers: one per driver shape, plus identity and census helpers."""

    #: Blender constraint type -> the channels a ``blend`` record writes.
    _BLEND_TYPES: Dict[str, Tuple[str, ...]] = {
        "CHILD_OF": ("translate", "rotate"),
        "COPY_TRANSFORMS": ("translate", "rotate", "scale"),
        "COPY_LOCATION": ("translate",),
        "COPY_ROTATION": ("rotate",),
        "COPY_SCALE": ("scale",),
    }
    _AIM_TYPES: Tuple[str, ...] = RigUtils.AIMS
    #: Blender track / up enums -> the record's local axis vectors: the builder's, read back.
    _AXIS: Dict[str, List[float]] = {
        enum.replace("TRACK_", ""): [float(v) for v in vector]
        for vector, enum in _RigGraphNetworksInternal._TRACK_AXIS.items()
    }
    _CHANNEL_OF: Dict[Tuple[str, Optional[int]], str] = {path: channel for channel, path in _RigGraphNetworksInternal._CHANNEL_PATH.items()}
    _VAR_CHANNEL: Dict[str, str] = {var: channel for channel, var in _RigGraphNetworksInternal._TRANSFORM_VAR.items()}

    #: ``params.geometry`` of a ``points/skin`` record, by object type.
    _GEOMETRY_KIND: Dict[str, str] = {
        "MESH": "mesh",
        "CURVE": "curve",
        "CURVES": "curve",
        "SURFACE": "surface",
        "LATTICE": "lattice",
    }

    def __init__(self, world: Optional[ptk.SceneCrossing] = None, hooked: Optional[Callable[[Any], List[List[Any]]]] = None, logger: Any = None) -> None:
        """
        Parameters:
            world: What takes the world of the file the graph is for to the scene's: by
                default a Y-up one's in centimeters, as Maya has it.
            hooked: Which hooks of a curve that file holds, those that are one cluster
                together: by default each a cluster can be (:meth:`hooks`).
            logger: Told of each fault nobody foresaw, which costs what it was met at alone.
        """
        self.faults = ptk.Containment(logger)
        self._hooked = hooked or self.hooks
        self.world = world or ptk.SceneCrossing(to_unit=Units.metres_per("internal"))
        self._nodes: Dict[str, Dict[str, Any]] = {}
        #: ``{node id: (object, its bone's name or "")}``: what each node read here is.
        self._by_id: Dict[str, Tuple[Any, str]] = {}
        self._records: List[Dict[str, Any]] = []
        self._census: Dict[str, int] = {}
        #: What the last extract read otherwise than its builder made it, a sentence each
        #: (a character read as its parts: ``_RigGraphCharacterReading``).
        self.notices: List[str] = []
        #: What the driver that lets go of a constraint reads, by what holds it (:meth:`_influence`).
        self._lets_go: Dict[Tuple[str, str], str] = {}
        #: The plugs a driver reads that hold a switch, on or off and nothing between.
        self._flags: Set[str] = set()
        #: ``{plug: (block, data path)}``: where a driver reads each plug.
        self._read_at: Dict[str, Tuple[Any, str]] = {}
        #: The shares that are one constraint's strength times whether it works (:meth:`_influence`).
        self._shared: Set[str] = set()
        self._numberless: Dict[str, str] = {}  # each driver of a setting Maya has none of: the setting
        self._foreign: Dict[str, List[str]] = {}  # each node a group of nodes unknown here places: the group
        self._chords: Dict[str, str] = {}  # each curve run along in steps a person sees: how far off it they are (:meth:`_stepped`)
        self._rolls: Dict[str, List[List[float]]] = {}  # of each curve a path runs down (:meth:`roll_along`)
        self._played_rolls: Optional[Dict[Tuple[str, str], Dict[str, Any]]] = None  # of each path whose curve bends (:meth:`_roll_played`)
        #: ``(holder, data path)`` of each driver a constraint's record states
        #: (an influence that is a weight): read with it, never alone.
        self._consumed: set = set()
        #: ``{node id: twin}``: an object whose turning records a builder's twin, or the empty
        #: that turns for it, carries (:meth:`_twin_of`), which turns as that one does.
        #: Of the solves that share bones, each by ``(armature, bone, constraint)``: which it is
        #: (``rank``), and why no handles of Maya's play it; and the copies of a twin that wait for
        #: another always on, by the same three (:meth:`_rank_solves`).
        self._ranks: Dict[Tuple[str, str, str], int] = {}
        self._parted: Dict[Tuple[str, str, str], str] = {}
        self._covered: Set[Tuple[str, str, str]] = set()
        #: The IKs that wait for one before them of their bone that always works, where no two handles say
        #: so; and the solves that share bones and are handles, each said by its own app's words too.
        self._unplayed: Set[Tuple[str, str, str]] = set()
        self._sharing: Set[Tuple[str, str, str]] = set()
        #: ``{(armature, the path to how strongly a copy acts): the plugs that say so of the solves after it}``.
        self._waited: Dict[Tuple[str, str], Set[Optional[str]]] = {}
        self._twins: Dict[str, Any] = {}
        self._turners: Dict[Any, Any] = {}  # ``NodeUtils.turners`` of the last extract
        #: ``{(armature, bone of a hidden solved chain): the bone it stands for}``
        #: (:meth:`_taken`): what is held by the first is held by the solve of the second.
        self._stood_for: Dict[Tuple[str, str], str] = {}
        #: ``(armature, bone, constraint)`` and the objects a mechanism's record
        #: states (:meth:`_fold_splines`): read with it, never alone.
        self._spent: set = set()
        #: ``{(armature, bone, IK constraint): what bends its chain in its place}``.
        self._bent: Dict[Tuple[str, str, str], List[Tuple[Any, Any]]] = {}
        self._unseen: set = set()
        #: What drivers give nodes beneath their own channels (:meth:`_fold_beneath`): ``{a hidden empty: its
        #: node}`` and ``{an object: those of it and its bones}``, by name; the drivers that only add it, ``(an
        #: object, a data path)``; and ``{plug: what its record says of that}``.
        self._beneath: Dict[str, Any] = {}
        self._beneath_of: Dict[str, List[Any]] = {}
        self._adding: Set[Tuple[str, str]] = set()
        self._over_own: Dict[str, Dict[str, Any]] = {}
        #: ``{carrier: (program id, point)}``: an empty a program's output rides
        #: (:meth:`_fold_programs`), read as that output.
        self._outputs: Dict[str, Tuple[str, int]] = {}
        #: ``{carrier: derived id}``: an empty a derived node's world rides
        #: (:meth:`_fold_matrices`), read as that node.
        self._derived_ids: Dict[str, str] = {}
        #: ``{its id: the empty}`` of each that stands off a node by an offset that plays (:meth:`_tell_offsets`).
        self._offsets: Dict[str, Any] = {}
        #: What a builder's empty measures of the place of a curve it is read with, by its name.
        self._counted: Dict[str, Dict[str, str]] = {}
        #: ``{data: the first object holding it}``, read once per extract (:meth:`_data_owner`).
        self._owners: Optional[Dict[Any, Any]] = None
        #: ``{an object: the first (armature, bone) it is the shape of}`` (:meth:`_drawn_by`).
        self._wearers: Optional[Dict[Any, Tuple[Any, str]]] = None
        #: ``{object: its children}``, read once per extract (:meth:`_flag_plug`).
        self._kids: Optional[Dict[Any, List[Any]]] = None
        #: The plugs a material's drivers may set (:meth:`_worn_trees`): ``{(its tree, a data
        #: path, an index): (the material, the channel, a scale, an offset)}`` at the first
        #: place that holds each, the plug's number that place's times the scale, plus the
        #: offset; and, by each place that holds it besides, that first place.
        self._held_at: Dict[Tuple[int, str, int], Tuple[Any, str, float, float]] = {}
        self._besides: Dict[Tuple[int, str, int], Tuple[int, str, int]] = {}
        #: ``{plug: (holder, property)}``: each number of a constraint read so far that what it
        #: moves holds (:meth:`weighs`).
        self._weighing: Dict[str, Tuple[Any, str]] = {}
        #: ``{plug: (what it holds, what it holds now)}`` of each number of a constraint's own that no
        #: driver sets (:meth:`_own_weight`, :meth:`_number_plug`).
        self._numbers: Dict[str, Tuple[Any, float]] = {}
        #: ``{(a data-block's name, a data path): (its plug, the provenance of its driver)}`` of each
        #: number of a constraint a driver reads (:meth:`_fold_numbers`), and where a record takes one as it
        #: is, the plug the constraint itself has for that (:meth:`_told`), of those named here (a number
        #: that is another plug as it is has that one's); and those not named yet.
        self._influences: Dict[Tuple[str, str], Tuple[str, str]] = {}
        self._homed: Dict[str, str] = {}
        self._named: set = set()
        self._unnamed: Dict[Tuple[Any, str], None] = {}
        #: ``{a tree: its material}`` of each material's tree a driver sets anything on; and the
        #: object each is read with, the first read that wears it (:meth:`_read_drivers`).
        self._trees: Dict[int, Any] = {}
        self._trees_read: Dict[int, Any] = {}
        #: ``{a material's name: its node's id}``, none an object's (:attr:`_object_ids`).
        self._material_ids: Dict[str, str] = {}
        #: The id of every object of the file, read once an extract names a material.
        self._object_ids: Optional[set] = None

    # ------------------------------------------------------------ identity
    @staticmethod
    def node_id(obj: Any, bone: str = "") -> str:
        """The id a graph gives *obj*, or the bone of it named *bone*: what a record of the
        rig calls it, the path of what it hangs under before its own name."""
        obj = NodeUtils.turned_for(obj)
        if bone:
            held = obj.data.bones.get(bone)
            names = [bone] if held is None else [one.name for one in (*reversed(held.parent_recursive), held)]
            return "/".join((RigGraphExtractor.node_id(obj), *(RigGraphExtractor._step(name, obj.data) for name in names)))
        above, over = RigRoot.above(obj), obj.parent_bone if obj.parent_type == "BONE" else ""
        path = RigGraphExtractor.node_id(above, over) if above is not None else ""
        return f"{path}/{RigGraphExtractor._step(NodeUtils.sole_name(obj))}"

    @staticmethod
    def _step(name: str, armature: Any = None) -> str:
        """What the object called *name*, or the bone of the data *armature*, is in the path of an id: that name
        as such a path spells it, apart from any other's (``ptk.UsdLayers.told_apart``)."""
        step = RigGraphExtractor._spelled(name)
        return step if step == name else RigUtils._read_of(armature, RigGraphExtractor._steps_apart).get(name, step)

    @staticmethod
    def _steps_apart(armature: Any) -> Dict[str, str]:
        """Of the bones of the data *armature*, or of the file's objects, those :meth:`_step` numbers."""
        import bpy

        names = map(NodeUtils.sole_name, bpy.data.objects) if armature is None else (bone.name for bone in armature.bones)
        return ptk.UsdLayers.told_apart(names)

    def _id(self, obj: Any) -> str:
        return self.node_id(obj)

    def _material_id(self, mat: Any) -> str:
        """The node of *mat*, which stands nowhere (``ptk.RigNode.MATERIAL``): an id no
        object of the file and no node read has (Blender lets a material share an
        object's name, and an object outside the scope is read as a parent or a
        source), and its ``path`` the one name Blender tells it by (``name_full``: a
        material linked from a library may share its ``name`` with one of the file)."""
        import bpy

        if mat.name_full not in self._material_ids:
            if self._object_ids is None:
                self._object_ids = {self._id(obj) for obj in bpy.data.objects}
            base = node_id = "/" + self._spelled(mat.name)
            count = 0
            while node_id in self._object_ids or node_id in self._nodes:
                count += 1
                node_id = f"{base}_{count}"
            self._material_ids[mat.name_full] = node_id
            self._nodes[node_id] = {"id": node_id, "path": mat.name_full, "kind": ptk.RigNode.MATERIAL}
        return self._material_ids[mat.name_full]

    def _worn_trees(self, obj: Any) -> List[Any]:
        """The node tree of each material *obj* wears that is read with no other object, where a
        driver sets anything: read with the object (:meth:`_read_drivers`), a driver of a plug
        of the material's (``MatManifest.plugs``) a record on it (:meth:`_plug_at`), any other
        one ``opaque``."""
        from blendertk.mat_utils.mat_manifest import MatManifest

        found = []
        for mat in dict.fromkeys(slot.material for slot in getattr(obj, "material_slots", ())):
            tree = getattr(mat, "node_tree", None)
            if tree is None or self._trees_read.get(tree.as_pointer(), obj) != obj:
                continue
            if getattr(tree, "animation_data", None) is None or not len(tree.animation_data.drivers):
                continue
            self._trees[tree.as_pointer()] = mat
            for plug, places in MatManifest.plugs(mat).items():
                keys = [(tree.as_pointer(), path, max(index, 0)) for path, index, *_unit in places]
                scale, offset = places[0][2:]
                self._held_at[keys[0]] = (mat, plug, 1.0 / scale, -offset / scale)
                self._besides.update(dict.fromkeys(keys[1:], keys[0]))
            found.append(tree)
        return found

    @staticmethod
    def _by_place(tree: Any, path: str) -> str:
        """The data *path* in a material's node *tree* as Blender spells it itself, a socket by its
        place among its node's (``MatManifest.plugs``), where a person's names that socket."""
        stem, _, word = path.rpartition(".")
        try:
            return tree.path_resolve(stem).path_from_id(word) if stem else path
        except (AttributeError, ValueError):  # it is there no more
            return path

    def _bone_id(self, armature: Any, bone_name: str) -> str:
        return self.node_id(armature, bone_name)

    def _anchor_id(self, target: Any, subtarget: str = "") -> Optional[str]:
        """The id a constraint's target names: an object, or one of an
        armature's bones when ``subtarget`` is set; a builder's twin, the object
        it stands for (:meth:`_twin_of`); a builder's frame of a joint, that
        joint (:meth:`_unframed`); the empty at a node's origin, that node (``HEAD``)."""
        if target is None or RigRoot.at_rest(target):  # which is no node
            return None
        if getattr(target, "get", None) is not None and target.get("rig_graph") == _RigGraphNetworksInternal.HEAD:
            made = _RigGraphNetworksInternal
            target, subtarget = target.get(made.OF), target.get(made.BONE, "")
            if target is None:
                return None
        target, subtarget = self._unframed(target, subtarget)
        subtarget = self._stood_for.get((getattr(target, "name_full", ""), subtarget), subtarget)
        derived = self._derived_ids.get(getattr(target, "name_full", ""))
        if derived is None and self._stands_off(target):
            derived = self._derived_ids[target.name_full] = self._derived_id(self._spelled(CoreUtils.strip_dup_suffix(target.name)))
            self._offsets[derived] = target
        if derived is not None:
            return derived
        stood = self._twin_of(target)
        if stood is not None:
            return self._ensure_node(stood)
        if (
            subtarget
            and getattr(getattr(target, "data", None), "bones", None) is not None
        ):
            self._ensure_node(target)
            bone = target.data.bones.get(subtarget)
            if bone is not None:
                return self._ensure_bone(target, bone)
        return self._ensure_node(target)

    # ---------------------------------------------------------------- nodes
    def _ensure_node(self, obj: Any) -> str:
        obj = NodeUtils.turned_for(obj)
        node_id = self._id(obj)
        if node_id in self._nodes:
            return node_id
        if RigRoot.above(obj) is not None:
            self._ensure_node(obj.parent)
        kind = {
            "ARMATURE": "transform",
            "EMPTY": "locator",
            "CURVE": "curve",
            "MESH": "mesh",
            "LATTICE": "lattice",
        }.get(getattr(obj, "type", ""), "transform")
        rest = {
            "translate": [float(v) for v in obj.location],
            "rotate": [float(v) for v in obj.rotation_euler],
            "scale": [float(v) for v in obj.scale],
            "rotate_order": str(obj.rotation_mode).lower()
            if obj.rotation_mode in ("XYZ", "XZY", "YXZ", "YZX", "ZXY", "ZYX")
            else "xyz",
        }
        self._nodes[node_id] = {
            "id": node_id,
            "path": NodeUtils.sole_name(obj),
            "kind": kind,
            "rest": rest,
        }
        self._by_id[node_id] = obj, ""
        return node_id

    def _ensure_bone(self, armature: Any, bone: Any) -> str:
        node_id = self._bone_id(armature, bone.name)
        if node_id in self._nodes:
            return node_id
        self._ensure_node(armature)
        if bone.parent is not None:
            self._ensure_bone(armature, bone.parent)
        head = bone.head_local
        self._nodes[node_id] = {
            "id": node_id,
            "path": f"{NodeUtils.sole_name(armature)}:{bone.name}",
            "kind": "joint",
            "rest": {
                "translate": [float(v) for v in head],
                "rotate": [0.0, 0.0, 0.0],
                "scale": [1.0, 1.0, 1.0],
                "rotate_order": "xyz",
            },
        }
        self._by_id[node_id] = armature, bone.name
        return node_id

    def _ensure_attr(self, obj: Any, name: str, node_id: Optional[str] = None, slot: Optional[Tuple[str, int]] = None) -> None:
        """Declare *obj*'s property *name* on its node (*node_id*: a pose bone's); with
        *slot* (``(its plug, its place)``), the slot of the vector *name* is, as its plug,
        the vector and its place said (``of``, ``at``)."""
        node_id = node_id or self._ensure_node(obj)
        if name in (ptk.MaNodes.SHOWN, NodeUtils.LOCATOR_SHOWN) or name in self.weighs(obj):
            return
        drawn = "" if hasattr(obj, "constraints") else f"{ptk.RigNode.DRAWN}."  # an object's data: what its node draws
        value = obj.get(name)
        said = Properties.about(obj, name) if value is not None else {}
        entry: Dict[str, Any] = {"type": "float", "keyable": True, **{end: said[end] for end in ("min", "max") if end in said}}
        attr = Properties.attr(obj, name)
        if slot is not None:
            value = value[slot[1]]
            entry.update({"of": attr, "at": slot[1]})
            attr = slot[0]
        elif said.get("items"):
            entry["enum"] = {word: number for number, word in said["items"]}
        if isinstance(value, (int, float)):
            entry["default"] = float(value)
        self._nodes[node_id].setdefault("attrs", {})[drawn + attr] = entry

    # -------------------------------------------------------------- records
    def _emit(
        self,
        shape: str,
        op: str,
        target: Any,
        sources: List[Dict[str, Any]],
        params: Dict[str, Any],
        provenance: List[str],
    ) -> Dict[str, Any]:
        if shape == "channel":
            params = {**params, **self._over_own.get(target, {})}
        record = {
            "id": f"rec_{len(self._records) + 1:03d}",
            "shape": shape,
            "op": op,
            "target": target,
            "sources": sources,
            "params": params,
            "provenance": provenance,
        }
        self._records.append(record)
        return record

    def _one_by_one(self, items: Iterable[Any], what: str, read: Callable[[Any], None], instead: Optional[Callable[[Any], None]] = None) -> None:
        """Read each of *items*, an object or a pose bone, by *read*, as *what* it may be. One a
        fault leaves out (:attr:`faults`) is read as its parts, *instead* first."""
        for item in items:
            label = self._label(item)
            self.faults.step((what, label), f"{what[0].upper()}{what[1:]} {label} could not be read whole: it is read as its parts", read, item, instead=instead)

    def _read_held(self, owner: Any, constraints: Sequence[Any], owner_id: str, label: str) -> None:
        """:meth:`_read_constraints`, or where a fault leaves *owner* out each as ``opaque``."""

        def left(*_held: Any) -> None:
            for con in constraints:
                self._count(con.type)
                self._opaque(con.type, f"{label}.{con.name}", [owner_id])

        self.faults.step(owner_id, f"What holds {label} could not be read: it is keyed", self._read_constraints, owner, constraints, owner_id, label, instead=left)

    def _opaque(self, node_type: str, node: str, target: Union[str, Iterable[str]], also: Sequence[str] = (), unread: str = "") -> None:
        """An ``opaque`` record of *node*: *target*, the ids of the nodes it moves, or the plug
        of the one number it sets; *also*, the provenance of what is read with it
        (``driver:<label>``), said by it too. *unread*: the fault that left it so, that of what
        holds its *target* by default (:meth:`_read_held`)."""
        ids = [target] if isinstance(target, str) else [i for i in dict.fromkeys(target) if i]
        if not ids:
            return
        unread = unread or next(filter(None, map(self.faults.left.get, ids)), "")
        self._emit(
            "opaque",
            "opaque",
            target if isinstance(target, str) else {"ids": ids},
            [],
            {"origin": {"app": "blender", "node_type": node_type, "node": node}, **({"unread": unread} if unread else {})},
            [f"{node_type}:{node}", *also],
        )

    def _opaque_solve(self, owner: Any, con: Any, owner_label: str) -> None:
        """An ``opaque`` record of the solve *con* of the bone *owner*: its chain is baked, and
        what sets how much of it is taken is said with it."""
        path = con.path_from_id("influence")
        self._consumed.add((owner.id_data.name_full, path))
        driven = [f"driver:{owner.id_data.name}.{path}[0]"] if self._driven_share(con) else []
        self._opaque(con.type, f"{owner_label}.{con.name}", self._chain(IkFold.solved(owner, con))[0], driven)

    def _count(self, node_type: str) -> None:
        self._census[node_type] = self._census.get(node_type, 0) + 1

    # ---- constraints ------------------------------------------------------
    @staticmethod
    def _is_idle(owner: Any, con: Any) -> bool:
        """Whether *con* does nothing of *owner*: muted and left so, given nothing to act by, an
        IK an object is given (it moves bones alone), one that follows a curve and is given none, one that
        rides bones and is short of one, one placed by an attribute no modifier at work gives, or one that only says where a solve starts
        (``RigUtils.starts_solve``)."""
        lost = hasattr(con, "target") and con.target is None and con.type not in StackProgram.ALONE and not getattr(con, "use_eval_time", False)
        astray = con.type in ("FOLLOW_PATH", "SPLINE_IK") and con.target is not None and con.target.type != "CURVE"
        off = con.mute and not _RigGraphExtractorInternal._set_apart(con, "mute")
        short = con.type == "ARMATURE" and not StackProgram.rides(con)
        bare = con.type == "GEOMETRY_ATTRIBUTE" and con.target is not None and _RigGraphExtractorInternal._gives_none(con)
        return off or lost or astray or short or bare or con.type in ("IK", "SPLINE_IK") and not hasattr(owner, "bone") or RigUtils.starts_solve(owner, con)

    @staticmethod
    def _gives_none(con: Any) -> bool:
        """Whether each modifier that gives the attribute the constraint *con* reads is switched off
        (``NodeGroup.works``), and the mesh has none of that name of its own. Where none is known
        to give it, as one whose name for it is worked out, any may."""
        held = con.target.modifiers
        if all(map(NodeGroup.works, held)) or con.attribute_name in getattr(con.target.data, "attributes", ()):
            return False
        gives = [modifier for modifier in held if NodeGroup.stores(modifier, con.attribute_name)]
        return all(NodeGroup.works(modifier) is False for modifier in gives or held)

    @staticmethod
    def _holds_own(owner: Any, con: Any) -> bool:
        """Whether *con* is no part of the rig, but how *owner*'s own channels count or what
        they are held within (``RigUtils.counted_from``, ``RigUtils.is_own_limit``), or what drivers
        give beneath them (``Beneath``), or what of its parent's size it takes (``RigUtils.takes_size_by``), or how its node ends
        (``NodeTail``), or takes the
        place of *owner* itself, as a stand aimed in its stead does, or of what stands where a
        group lays it, or of the empty at its origin, whose constraints are read as *owner*'s
        (:meth:`_holding`)."""
        if con.type == "COPY_LOCATION" and con.id_data != owner.id_data and RigGraphExtractor._stands_laid(con.target) == owner:
            return True
        if con.type == "COPY_LOCATION" and con.target is not None and (con.target == owner or con.target.get("rig_graph") == _RigGraphNetworksInternal.HEAD):
            return (RigGraphExtractor._twin_of(con.target) or con.target) == owner
        if con.id_data != owner.id_data:
            return False
        return Beneath.adds(con) or NodeTail.holds(owner, con) or RigUtils.is_own_limit(owner, con) or RigUtils.takes_size_by(owner, con) or con.mute and RigUtils.sizes_so(owner, con) or (RigUtils.counts(con) and RigUtils.counted_from(owner) is not None)

    @staticmethod
    def _among(owner: Any, con: Any) -> Any:
        """The constraints *con* of *owner* stands among: that one's, or those of the empty it
        is on in its stead (:meth:`_twin_of`)."""
        return owner.constraints if con.id_data == owner.id_data else con.id_data.constraints

    @staticmethod
    def _is_part(held: Any) -> bool:
        """Whether *held* is a builder's part: no node, nor what turns for one."""
        return held is not None and NodeUtils.turned_for(held) == held and bool(held.get("rig_graph"))

    @classmethod
    def _holding(cls, owner: Any) -> List[Any]:
        """The constraints that hold *owner*, those on the empty at its origin, which place it
        (``RigGraphBuilder._head_stand``), where it copies that."""
        heads = (con.target for con in owner.constraints if con.type == "COPY_LOCATION" and con.target is not None and cls._holds_own(owner, con))
        return [*(held for head in heads for held in head.constraints), *owner.constraints]

    def _unspent(self, owner: Any) -> List[Any]:
        """Those of :meth:`_holding`, and of the empty that turns for *owner* (:attr:`_turners`),
        that are part of the rig (:meth:`_holds_own`) and that no mechanism has taken in
        (:attr:`_spent`)."""
        held, bone = owner.id_data, "" if owner == owner.id_data else owner.name
        spent = lambda con: (con.id_data.name_full, bone if con.id_data == held else "", con.name) in self._spent  # noqa: E731
        held_by = [*self._holding(owner), *getattr(self._turners.get(owner), "constraints", ())]
        return [con for con in held_by if not spent(con) and not self._holds_own(owner, con)]

    #: What a constraint is set to do that no word of the graph's says: ``{its type: {setting:
    #: what it holds where it does not}}``, over those of every type.
    _BEYOND: Dict[str, Dict[str, Any]] = {
        "": {"head_tail": 0.0, "invert_x": False, "invert_y": False, "invert_z": False},
        "COPY_ROTATION": {"mix_mode": "REPLACE"},
        "COPY_SCALE": {"power": 1.0, "use_make_uniform": False, "use_offset": False, "use_add": False},
        "COPY_TRANSFORMS": {"mix_mode": "REPLACE", "remove_target_shear": False},
    }

    @classmethod
    def unsaid(cls, owner: Any, con: Any) -> bool:
        """Whether *con* on *owner* is one the graph has no operator for: a type of Blender's
        own, a Child Of no Maya constraint takes after (:meth:`_said_as_maya`), an aim of the
        least turn no Maya aim makes (:meth:`_turns_least`), a copy of its place put over what
        moves its owner, one read in other spaces than its operator works in (:meth:`_spaced`),
        one that sizes its owner (:meth:`_sizes`), an aim ahead of what places it
        (:meth:`_aims_first`), or any set to do more than its operator says (:meth:`_set_beyond`). A turn beside an aim is said with it (:meth:`_turns_beside`), and a
        Child Of its owner rides whole in its parent's stead a matrix (:meth:`_rides_whole`), as
        an Armature is that sums its targets' alone (:meth:`_rides_sum`)."""
        if con.type not in StackProgram.SOLVES or any(con in cls._beside(owner, aim) for aim in cls._among(owner, con)):
            return False
        if cls._rides_whole(owner, con) or cls._rides_sum(owner, con) or cls._adds(con) or cls._apart(con) is not None:
            return False
        if con.type == "COPY_SCALE" and cls._is_stand(con.target):
            return False  # what several sizes make, told off the stand that holds it
        if con.type == "FOLLOW_PATH":
            return not cls._path_said(owner, con)
        if con.type not in cls._BLEND_TYPES and con.type not in cls._AIM_TYPES:
            return True
        if con.type in ("CHILD_OF", "COPY_LOCATION") and RigUtils.joined(owner):
            return True  # the place it would give its owner is not taken
        if cls._set_beyond(owner, con) or not cls._spaced(owner, con) or cls._sizes(owner, con) or cls._aims_first(owner, con):
            return True
        if con.type == "CHILD_OF":
            return not cls._said_as_maya(owner, con)
        if con.type == "COPY_LOCATION":
            return con.use_offset and bool(RigUtils.own_keys(owner, ("translate",))) or cls._adds_over(owner, con)
        if con.type == "COPY_SCALE":  # axis by axis: a joint's, which its bone's are not
            sides = (getattr(owner, "bone", None), con.target.data.bones.get(con.subtarget) if con.subtarget and con.target.type == "ARMATURE" else None)
            return any(bone is not None and not cls._on_joint(bone) for bone in sides)
        if con.type == "LOCKED_TRACK":
            return not any(cls._turns_up(aim, con) or cls._steers(aim, con) for aim in cls._among(owner, con))
        return con.type == "DAMPED_TRACK" and (cls._in_part(con) or not cls._turns_least(owner))

    @classmethod
    def _adds_over(cls, owner: Any, con: Any) -> bool:
        """Whether *con* adds a place to one a constraint ahead of it gives *owner*: to that as it
        plays, which is no offset to hold."""
        if con.type != "COPY_LOCATION" or not con.use_offset:
            return False
        ahead = list(cls._among(owner, con))
        ahead = ahead[: ahead.index(con)]
        ahead += [held for other in ahead if other.type == "COPY_LOCATION" and other.target not in (None, owner) and cls._holds_own(owner, other) for held in other.target.constraints]
        return cls._places(owner, ahead)

    @classmethod
    def _aims_first(cls, owner: Any, con: Any) -> bool:
        """Whether *con* aims *owner* from where it stands before a later constraint places it,
        where Maya's aim turns it from where that leaves it."""
        among = list(cls._among(owner, con))
        return con.type in cls._AIM_TYPES and cls._places(owner, among[among.index(con) + 1 :])

    @classmethod
    def _places(cls, owner: Any, constraints: Iterable[Any]) -> bool:
        """Whether one of *constraints* of *owner*, at work, gives it its place."""
        places = (other for other in constraints if other.type == "FOLLOW_PATH" or "translate" in cls._BLEND_TYPES.get(other.type, ()))
        return any(not cls._is_idle(owner, other) and not cls._holds_own(owner, other) for other in places)

    @classmethod
    def _set_beyond(cls, owner: Any, con: Any) -> bool:
        """Whether *con* on *owner* is set to do more than the graph's word for it says
        (:attr:`_BEYOND`), whatever moves such a setting, or copies some of the angles of an
        order that is not its owner's, which is the one a word names them in."""
        beyond = {**cls._BEYOND[""], **cls._BEYOND.get(con.type, {})}
        if getattr(getattr(con, "target", None), "type", "") != "ARMATURE" or not con.subtarget:
            beyond.pop("head_tail")  # of a bone alone
        if any(getattr(con, name, still) != still or cls._set_apart(con, name) for name, still in beyond.items() if hasattr(con, name)):
            return True
        return con.type == "COPY_ROTATION" and con.euler_order not in ("AUTO", cls._mode_of(owner)) and not (con.use_x and con.use_y and con.use_z)

    @staticmethod
    def _set_apart(con: Any, name: str) -> bool:
        """Whether keys or a driver set the setting *name* of *con*: of its ``mute``, the eye it
        is switched by too (``enabled``, :meth:`_switch`)."""
        paths, anim = [con.path_from_id(one) for one in ((name, "enabled") if name == "mute" else (name,))], getattr(con.id_data, "animation_data", None)
        return any(fc.data_path in paths and not fc.mute for fc in (*(anim.drivers if anim else ()), *CoreUtils.animating_fcurves(con.id_data)))

    @classmethod
    def _switch(cls, con: Any) -> str:
        """Which setting switches *con* on and off as the scene plays: the eye in its header
        (``enabled``) where keys or a driver set that, else its ``mute``, which is the same turned over."""
        return "enabled" if cls._set_apart(con, "enabled") else "mute"

    @staticmethod
    def _mode_of(owner: Any) -> str:
        """The order the object or pose bone *owner* tells its angles in: XYZ where it turns by
        a quaternion or about an axis, as Blender's constraints take it."""
        return owner.rotation_mode if len(owner.rotation_mode) == 3 else "XYZ"

    @classmethod
    def of_aim(cls, owner: Any, aim: Any) -> List[Any]:
        """The constraints of *owner* that are its Track To *aim*'s own: what turns it the same
        beside it (:meth:`_turns_beside`), and what turns its up toward an object
        (:meth:`_turns_up`)."""
        among = list(cls._among(owner, aim))
        ups = among[among.index(aim) + 1 :][:1]
        return [*cls._beside(owner, aim), *(up for up in ups if cls._turns_up(aim, up))]

    @classmethod
    def _beside(cls, owner: Any, aim: Any) -> List[Any]:
        """The constraints of *owner* that turn it the same beside its aim *aim* (:meth:`_turns_beside`)."""
        before, after = cls._turns_beside(owner, aim)
        return [con for con in (before, *after) if con is not None]

    @classmethod
    def _turns_beside(cls, owner: Any, aim: Any) -> Tuple[Optional[Any], List[Any]]:
        """``(before, after)``: the constraints of *owner* beside its aim *aim* that turn it the
        same whatever their targets do, in the axes it has by then, and are the aim's
        (``RigGraphBuilder._turn_aimed``). After it (and after the Locked Track that turns its
        up) stands its offset: one turn, or where the offset plays, that (:meth:`_turns_so`) and a still
        one either side of it (``RigGraphBuilder._turn_past``). Before it stands what points the axis an aim of the least turn
        points, or what takes its offset back for one taken in part, which has both or
        neither. None for each that is not there, or is no part of the aim, or of one that does
        nothing."""
        if aim.type not in ("TRACK_TO", "DAMPED_TRACK") or aim.mute or cls._is_idle(owner, aim):
            return None, []
        held = [con for con in cls._among(owner, aim) if not cls._is_idle(owner, con)]
        at = held.index(aim)
        past = at + (2 if at + 1 < len(held) and cls._turns_up(aim, held[at + 1]) else 1)
        before = held[at - 1] if at and cls._turns_same(held[at - 1]) else None
        after = held[past : past + 1] if past < len(held) and cls._turns_same(held[past]) else []
        if cls._in_part(aim):
            back = aim.type == "TRACK_TO" and before is not None and after and not cls.holds((cls._turn_by(owner, before) @ cls._turn_by(owner, after[0])).to_4x4(), parts=("turn",))
            return (before, after) if back else (None, [])
        past += len(after)
        if past < len(held) and cls._turns_so(held[past]):
            after += held[past : past + 1]
            if past + 1 < len(held) and hasattr(owner, "bone") and cls._turns_same(held[past + 1]):  # an object's is its own (``NodeTail``)
                after += held[past + 1 : past + 2]
        return (before if aim.type == "DAMPED_TRACK" else None), after

    @classmethod
    def _turns_same(cls, con: Any) -> bool:
        """Whether the constraint *con* turns its owner, whole, the same whatever its target
        does, in the owner's own axes."""
        if not cls._turns_apart(con):
            return False
        still = all(getattr(con, f"to_min_{axis}_rot") == getattr(con, f"to_max_{axis}_rot") for axis in "xyz")
        return still and not cls._in_part(con) and not cls._set_by(con)

    @staticmethod
    def _turns_apart(con: Any) -> bool:
        """Whether the constraint *con* turns its owner in that one's own axes, whatever by."""
        return con.type == "TRANSFORM" and con.target is not None and con.map_to == "ROTATION" and con.mix_mode_rot == "AFTER" and con.owner_space in ("WORLD", "CUSTOM")

    @classmethod
    def _turns_so(cls, con: Any) -> bool:
        """Whether the constraint *con* turns its owner by the angles a key or a driver sets, in the
        owner's own axes, and by nothing its target does: an input of no length, so the least of
        each is what it gives."""
        if not cls._turns_apart(con) or cls._in_part(con):
            return False
        moves, turns = RigUtils.settings_that_move(con), {f"to_min_{axis}_rot" for axis in "xyz"}
        word = {"LOCATION": "", "ROTATION": "_rot", "SCALE": "_scale"}[con.map_from]
        none = all(getattr(con, f"from_min_{axis}{word}") == getattr(con, f"from_max_{axis}{word}") for axis in "xyz")
        return bool(moves) and moves <= turns and none and con.to_euler_order != "AUTO"

    @staticmethod
    def _turn_by(owner: Any, con: Any) -> Any:
        """The turn *con* gives *owner* whatever its target does (:meth:`_turns_same`)."""
        from mathutils import Euler

        order = con.to_euler_order if con.to_euler_order != "AUTO" else owner.rotation_mode if len(owner.rotation_mode) == 3 else "XYZ"
        return Euler([getattr(con, f"to_min_{axis}_rot") for axis in "xyz"], order).to_matrix()

    @staticmethod
    def _set_by(con: Any) -> bool:
        """Whether a key or a driver sets anything of *con*."""
        root = con.path_from_id()
        drivers = getattr(getattr(con.id_data, "animation_data", None), "drivers", None) or ()
        return any(fc.data_path.startswith(f"{root}.") and not fc.mute for held in (Fcurves.get_fcurves([con.id_data]), drivers) for fc in held)

    @staticmethod
    def _on_joint(bone: Any) -> bool:
        """Whether *bone*'s axes are its joint's (``NodeUtils.joint_turn``)."""
        from mathutils import Matrix

        turn = Matrix(NodeUtils.joint_turn(bone))
        return all(abs(turn[at][at] - 1.0) < NodeUtils.A_QUARTER for at in range(3))

    @classmethod
    def _turns_least(cls, owner: Any) -> bool:
        """Whether an aim of the least turn turns *owner* from where Maya's does, one with no
        up: the axes of what it hangs under, no turn of its own nor of its rest between. The
        delta turn an object of a Y-up file stands up by (``_NodeLanding._stand_up``) is the
        world's, not its own."""
        from mathutils import Matrix

        if RigUtils.moves_itself(owner, ("rotate",)):
            return False
        turn = (owner.matrix_basis @ RigUtils.own_signs(owner)).to_quaternion()
        if getattr(owner, "bone", None) is None and RigRoot.above(owner) is None:
            delta = owner.delta_rotation_quaternion if owner.rotation_mode == "QUATERNION" else owner.delta_rotation_euler.to_quaternion()
            if delta.rotation_difference(Matrix(ptk.SceneCrossing().turn).to_quaternion()).angle < cls.SIZED:
                turn = delta.inverted() @ turn
        turns = [turn.to_matrix().to_4x4()]
        bone = getattr(owner, "bone", None)
        if bone is not None:
            stands = [held.matrix_local @ Matrix(NodeUtils.joint_turn(held)).inverted() for held in (bone, bone.parent) if held is not None]
            turns.append(stands[0] if bone.parent is None else stands[1].inverted_safe() @ stands[0])
        elif RigRoot.above(owner) is not None:
            held = owner.parent.data.bones.get(owner.parent_bone) if owner.parent_type == "BONE" else None  # whose joint it hangs under, by other axes
            turns.append(owner.matrix_parent_inverse if held is None else Matrix(NodeUtils.joint_turn(held)) @ owner.matrix_parent_inverse)
        return all(turn.to_quaternion().angle < cls.SIZED or abs(turn.to_quaternion().angle - math.tau) < cls.SIZED for turn in turns)

    @classmethod
    def _spaced(cls, owner: Any, con: Any) -> bool:
        """Whether the graph's operator for *con* on *owner* works in its spaces: the world's,
        or one both sides are read in, whose axes the ones it leaves its owner are each a channel
        of (:meth:`_skipped`). A Child Of on a bone is made in its armature's, where it rides
        its target in the world alike, and a whole one read in its owner's own is a matrix's
        (:meth:`_placed`). A turn copied, or an aim, in the world of what an uneven size above
        leans (``RigUtils.turns_even``) is none: Maya's tells it in there."""
        if con.type == "CHILD_OF" and con.target_space == "WORLD":
            if con.owner_space == "POSE" or RigRoot.in_world(con):
                return True
            whole = all(getattr(con, f"use_{what}_{axis}") for what in ("location", "rotation", "scale") for axis in "xyz")
            return whole and con.influence == 1.0 and RigUtils.in_own_space(owner, con)
        if con.owner_space != con.target_space or con.owner_space not in ("WORLD", "CUSTOM"):
            return False
        if con.owner_space == "WORLD" and con.type in ("COPY_ROTATION", *cls._AIM_TYPES) and not RigUtils.turns_even(owner):
            return False
        if con.owner_space == "CUSTOM" and con.type in cls._AIM_TYPES and con.space_object is not None and not con.space_object.get("rig_graph"):
            return False  # a person's, which may move: none an aim here is made in
        off = [axis for axis in "xyz" if con.type in cls._COPIED and not getattr(con, f"use_{axis}")]
        return len(cls._skipped(owner, con)) == len(off) if off else True

    #: How far the size a constraint gives its owner stands from its own and is it.
    SIZED = 1e-4

    @classmethod
    def _sizes(cls, owner: Any, con: Any) -> bool:
        """Whether *con* takes its target's size to *owner* as no constraint of Maya's does,
        however that size stands now, for it may be set at any time. A Child Of that takes one
        does: Maya's parent constraint sizes nothing. One that takes none does where that size
        moves: Maya's holds its offset in its target's size, Blender's in none. A copy of a
        whole place is a parent and a scale constraint, where those stand alike
        (``RigUtils.copies_as_maya``) and the axes of the two are the same ones."""
        if con.type not in ("CHILD_OF", "COPY_TRANSFORMS") or con.target is None:
            return False
        if con.type == "CHILD_OF":
            return any(getattr(con, f"use_scale_{axis}") for axis in "xyz") or RigUtils.size_moves(cls._held_by(con))
        held = [cls._held_by(other) for other in cls._among(owner, con) if other.type == con.type and not cls._is_idle(owner, other)]
        return not all(cls._axes_alike(owner, node) for node in held) or not RigUtils.copies_as_maya(owner, held)

    @staticmethod
    def _held_by(con: Any) -> Any:
        """What *con* reads: its target, or that one's pose bone."""
        return (con.target.pose.bones.get(con.subtarget) if con.subtarget and con.target.pose else None) or con.target

    @staticmethod
    def _ended(owner: Any, held: Any) -> Any:
        """*held*, a frame a constraint holds *owner* at (4 x 4), as its node stands there: past
        its own turn by what it ends turned by (``NodeTail``), which a graph has among its axes."""
        turn = NodeTail.turn(owner)
        return held if turn is None else held @ turn.to_4x4()

    @classmethod
    def _gives_angles(cls, owner: Any, con: Any) -> bool:
        """Whether the constraint *con* of what a stand holds turns *owner* by its angles, one by
        one, which its mirror is no matter of (``RigGraphBuilder._turn_by``)."""
        return cls._is_stand(con.id_data) and any(one.type == "TRANSFORM" and one.map_to == "ROTATION" and one.target == con.id_data for one in map(RigUtils.angles_copied, owner.constraints))

    @staticmethod
    def _signs_aimed(owner: Any, con: Any) -> Any:
        """Along which axes *owner* stands mirrored under the aim *con*: those of its own size
        (``RigUtils.own_signs``), but under a Track To, by which Blender draws no node mirrored in
        the space that works in, the world or one of its own: where its own size alone would, as its
        place is told then (all three axes one way)."""
        from mathutils import Matrix

        own = RigUtils.own_signs(owner).to_3x3()
        if con.type != "TRACK_TO":
            return own
        above = owner.matrix_world @ owner.matrix_local.inverted_safe() if owner == owner.id_data else owner.id_data.matrix_world @ (owner.parent.matrix if owner.parent else Matrix())
        told = math.copysign(1.0, (above @ RigUtils.rest_under(owner)).determinant()) * _RigGraphNetworksInternal._space_way(con)
        return own if own.determinant() == told else Matrix.Identity(3) * told

    @classmethod
    def _turn_held(cls, owner: Any, con: Any, source: Any, held: Any) -> Any:
        """The frame *held* the copy *con* of a turn holds its *owner* at in *source*, an object or
        a pose bone, less the axes the own size of each mirrors: no part of the turn Maya copies
        (``RigGraphBuilder._turn_given``), and where the owner's own is mixed in, or angles are
        given one by one (:meth:`_gives_angles`), of none here."""
        from mathutils import Matrix

        own = RigUtils.own_signs(owner) if getattr(con, "mix_mode", "REPLACE") == "REPLACE" and not cls._gives_angles(owner, con) else Matrix.Identity(4)
        turned = RigUtils.own_signs(source) @ held @ own
        turned.translation = held.translation
        return turned

    @classmethod
    def _axes_alike(cls, a: Any, b: Any) -> bool:
        """Whether *a* and *b*, each an object or a pose bone, stand alike in their own nodes'
        axes (``NodeUtils.joint_turn``): along each, the size of one is that of the other."""
        from mathutils import Matrix

        one, other = (Matrix(NodeUtils.joint_turn(bone)) if bone is not None else Matrix.Identity(4) for bone in (getattr(held, "bone", None) for held in (a, b)))
        return all(abs(p - q) < cls.SIZED for rows in zip(one, other) for p, q in zip(*rows))

    def _read_stack(self, owner: Any, constraints: Sequence[Any], owner_id: str, owner_label: str) -> bool:
        """One ``transform/stack`` for *constraints* of *owner*, all that move it, one of which
        the graph has no operator for: what they compute together (:class:`StackProgram`),
        and each by its own words. Whether they are so said: not where some of it moves
        in a way no program says, which is noted, nor where one is no constraint of a
        person's but a builder's part, read as what it was built for."""
        from mathutils import Matrix

        if any(self._is_part(held) for con in constraints for held in (getattr(con, "target", None), getattr(con, "space_object", None))):
            return False
        said: Dict[str, Dict[str, Any]] = {}
        provenance = [f"{con.type}:{owner_label}.{con.name}" for con in constraints] or [f"inherit:{owner_label}"]
        was = self._read_so_far()

        def named(obj: Any, bone: str) -> Optional[str]:
            return None if self._is_part(obj) else self._anchor_id(obj, bone)

        def path_of(con: Any) -> Tuple[str, Optional[List[float]]]:
            stands = self._stand_on(owner_id, con, [f"{con.type}:{owner_label}.{con.name}"], self._said(con))
            return stands, self._constant(Matrix(self.world.matrix).inverted())  # as it takes a place of Blender's world

        own = f"{owner_id}/{self._spelled(constraints[0].name)}" if constraints else owner_id
        moving = {con.name: RigUtils.settings_that_move(con) for con in constraints}

        def number_of(con: Any, name: str, at: Optional[int], k: int) -> Any:
            return self._setting_said(con, name, at, f"{own}.{name}{'' if at is None else at}_{k}", moving[con.name], provenance)

        try:
            shares = [self._influence(owner, con, said) for con in constraints]
            made = StackProgram.of(owner, constraints, [share for share, _label in shares], named, path_of, number_of)
            provenance += [label for _share, label in shares if label]
            for k, (share, _label) in enumerate(shares):
                made.sources[k]["weight"] = self._told(share, said, f"{own}.w{k}", provenance)
        except ptk.RigRefusal as error:
            self._go_back(was)
            self.notices.append(f"The constraints of {owner_label} are none Maya can be given ({error}): what they move is keyed.")
            return False
        for con in constraints:
            self._count(con.type)
        if not constraints:
            self._count("inherit")
        self._emit("transform", "stack", {"id": owner_id, "channels": ["offset_parent"]}, made.sources, {"program": made.text(), "constraints": made.stated}, provenance)
        return True

    def _read_so_far(self) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, int], set, Dict[Tuple[str, str], str], List[Dict[str, Any]]]:
        """The records there are by now, and what was read with them (:meth:`_go_back`)."""
        derived = {node_id: node for node_id, node in self._nodes.items() if node["kind"] == "derived"}  # each a record's
        return derived, dict(self._census), set(self._consumed), dict(self._lets_go), list(self._records)

    def _go_back(self, to: Tuple[Dict[str, Dict[str, Any]], Dict[str, int], set, Dict[Tuple[str, str], str], List[Dict[str, Any]]]) -> None:
        """Hold what was read by *to* (:meth:`_read_so_far`) and nothing else."""
        derived, self._census, self._consumed, self._lets_go, self._records[:] = to
        for node_id in [node_id for node_id, node in self._nodes.items() if node["kind"] == "derived" and node_id not in derived]:
            del self._nodes[node_id]
        self._nodes.update(derived)

    def _read_constraints(self, owner: Any, constraints: Any, owner_id: str, owner_label: str) -> None:
        """Every constraint on an object or pose bone that moves it (:meth:`_is_idle`): each by
        the graph's own word for it, else all of them by what they compute together
        (:meth:`_read_stack`), where one has none, two set one channel (one record's alone,
        ``RigGraph.shared_axes``), one sets a channel a driver reads as its owner holds it
        (:meth:`_read_beneath`) or they are taken by more shares than one strength says; and
        where nothing says that either, each that has a word by it, unless two set one channel;
        but under a solve taken in part, those that have none are baked: whether the nearest word
        holds is told by how it plays (``ptk.RigVerify``), which the solve hides as it stands.
        Those that move nothing are kept as they are (:meth:`_read_idle`)."""
        idle = [con for con in constraints if self._is_idle(owner, con) or (owner.id_data.name_full, owner.name, con.name) in self._unplayed]
        if idle:
            self._read_idle(owner, idle, owner_id, owner_label)
        constraints = [con for con in constraints if con not in idle]
        unsaid = any(self.unsaid(owner, con) for con in constraints)
        if (unsaid or self._takes_part(owner, constraints)) and self._read_stack(owner, constraints, owner_id, owner_label):
            return
        if unsaid and any(con.type in ("IK", "SPLINE_IK") and self._in_part(con) for con in constraints):
            for con in [con for con in constraints if self.unsaid(owner, con)]:
                self._count(con.type)
                self._opaque(con.type, f"{owner_label}.{con.name}", [owner_id])
                constraints.remove(con)
        was = self._read_so_far()
        said = self._read_each(owner, constraints, owner_id, owner_label)
        made = [ptk.RigRecord.from_dict(record) for record in self._records[len(was[-1]) :]]
        shared = ptk.RigGraph.shared_axes(made)
        if not shared and (unsaid or said and not self._read_beneath(owner, made)):
            return
        each = self._read_so_far()
        self._go_back(was)
        if not unsaid and self._read_stack(owner, constraints, owner_id, owner_label):
            return
        if not shared:
            self._go_back(each)
            return
        for con in constraints:
            self._count(con.type)
            self._opaque(con.type, f"{owner_label}.{con.name}", [owner_id])

    def _read_beneath(self, owner: Any, records: Iterable[Any]) -> bool:
        """Whether a driver reads a channel of *owner*'s as it is set, that one of *records*, what
        its constraints are by the graph's own words, would write over: a property of it, or a
        transform variable in *Transform Space*, which tell what stands beneath its constraints.
        A builder's stand reads them only to spell the angles of where its node stands
        (:meth:`_stood_place`), a chain's helpers and its twin to be solved as long as that is."""

        def of_twin(holder: Any, fc: Any) -> bool:
            named = self._IN_BONE.match(fc.data_path)
            return named is not None and (holder.name_full, named[1]) in self._stood_for

        if self._own_told is None:
            self._own_told = set()
            reading = [obj for obj in self._scope if obj.get("rig_graph") != _RigGraphNetworksInternal.PLACE and obj.name_full not in self._unseen]
            for fc in (fc for obj in reading for holder, fc in self._drivers_of(obj)[0] if not of_twin(holder, fc)):
                for var, target in ((var, target) for var in fc.driver.variables for target in var.targets if target.id is not None):
                    path, bone, axis = RigUtils._target_path(target) if var.type == "SINGLE_PROP" else "", "", ""
                    if var.type == "TRANSFORMS" and str(target.transform_space) == "TRANSFORM_SPACE":
                        kind, _under, axis = str(target.transform_type).rpartition("_")
                        path, bone = {"LOC": "location", "ROT": "rotation", "SCALE": "scale"}[kind], target.bone_target
                    elif self._IN_BONE.match(path):
                        bone, path = self._IN_BONE.match(path).groups()
                    path, _open, at = path.partition("[")
                    kind = {"location": "translate", "scale": "scale"}.get(path, "rotate" if path.startswith("rotation") else "")
                    if at[:1] in ("0", "1", "2") and path in ("location", "rotation_euler", "scale"):
                        axis = "XYZ"[int(at[0])]
                    if kind:
                        self._own_told.update((target.id.name_full, bone, f"{kind}.{one}") for one in (axis.lower() if axis in ("X", "Y", "Z") else "xyz"))
        holder, bone = owner.id_data.name_full, owner.name if getattr(owner, "bone", None) is not None else ""
        return any((holder, bone, axis) in self._own_told for record in records for axis in record.set_axes())

    @staticmethod
    def _takes_part(owner: Any, constraints: Sequence[Any] = ()) -> bool:
        """Whether *owner* is a bone that takes less of its parent than a joint of Maya's does
        (``RigUtils.takes_part``), and a program says it whole with its *constraints*: none
        does under a solve."""
        if getattr(owner, "bone", None) is None or not RigUtils.takes_part(owner) or RigUtils.in_ik(owner.id_data, owner.name):
            return False
        return all(con.type in StackProgram.SOLVES for con in constraints)

    def _read_idle(self, owner: Any, constraints: Sequence[Any], owner_id: str, owner_label: str) -> None:
        """One ``idle/stack`` for *constraints* of *owner*, which move nothing
        (:meth:`_is_idle`): each by its own words (``StackProgram.words``), how strongly it
        would act, and what it reads. One that reads a builder's part reads nothing after,
        which is noted: no other app holds that part."""
        provenance = [f"{con.type}:{owner_label}.{con.name}" for con in constraints]
        said: Dict[str, Dict[str, Any]] = {}
        read: Dict[str, str] = {}

        def role_of(obj: Any, bone: str) -> str:
            if self._is_part(obj):
                off = {held.node_group.name: None for held in obj.modifiers if NodeGroup.stores(held, con.attribute_name)} if con.type == "GEOMETRY_ATTRIBUTE" and self._gives_none(con) else {}
                told = f"What places {owner_label} ({', '.join(off)} on {obj.name}) is hidden in the view and in a render, which switches it off: it stays behind." if off else f"A constraint of {owner_label} that is switched off reads {obj.name}, a part of its rig: it returns with nothing to read."
                self.notices += [told] * (told not in self.notices)
                return ""
            return read.setdefault(self._anchor_id(obj, bone), f"T{len(read)}")

        weights, held, numbers = [], [], []
        for k, con in enumerate(constraints):
            self._count(con.type)
            share, label = self._influence(owner, con, said)
            provenance += [label] if label else []
            weights.append(self._told(share, said, f"{owner_id}/{self._spelled(constraints[0].name)}.w{k}", provenance))
            moving = RigUtils.settings_that_move(con)

            def number_of(name: str, at: Optional[int], con: Any = con, moving: Collection[str] = moving) -> Optional[str]:
                word = f"{name}{'' if at is None else at}_{len(constraints) + len(numbers)}"
                said = self._setting_said(con, name, at, f"{owner_id}/{self._spelled(constraints[0].name)}.{word}", moving, provenance)
                if said is None:
                    return None
                numbers.append(said)
                return f"I{len(constraints) + len(numbers) - 1}"

            held.append(StackProgram.words(con, f"I{k}", role_of, number_of))
        sources = [*({"role": f"I{k}", "weight": weight} for k, weight in enumerate((*weights, *numbers))), *({"role": role, "id": node_id} for node_id, role in read.items())]
        self._emit("idle", "stack", {"id": owner_id}, sources, {"constraints": held}, provenance)

    def _read_each(self, owner: Any, constraints: Sequence[Any], owner_id: str, owner_label: str) -> bool:
        """Each of *constraints*, all that move *owner*, by the graph's own word for it.
        Whether each is said: one set to do more than its word says (:meth:`_set_beyond`), or of a
        share no strength says, is an ``opaque`` one.

        What holds the whole of a constraint its owner takes in part (a builder's stand,
        ``RigGraphBuilder._whole_stand``) is read as the constraint of its owner, and the
        copies of it there as how much of it is taken."""
        from mathutils import Euler, Matrix, Vector

        blends: Dict[Tuple[str, ...], Dict[str, Any]] = {}
        stacked: List[Dict[str, Any]] = []
        said_all = True
        taken: Dict[Any, List[Any]] = {}
        every, constraints = constraints, []
        for con in every:
            stand = getattr(RigUtils.angles_copied(con), "target", None)
            if not self._is_stand(stand):
                constraints.append(con)
                continue
            if stand not in taken:
                constraints.extend(held for held in stand.constraints if not held.mute and not self._holds_own(owner, held))
            taken.setdefault(stand, []).append(con)
        # A space helper both a place and a turn are copied off is one parent
        # constraint's space, read once.
        copied: Dict[Any, set] = {}
        for con in constraints:
            if getattr(con, "target", None) is not None and (self._is_space(con.target) or self._stands_off(con.target)):
                copied.setdefault(con.target, set()).add(con.type)
        both = {"COPY_LOCATION", "COPY_ROTATION"}
        whole = {helper for helper, kinds in copied.items() if both <= kinds}
        # An aim's up object is a Locked Track about the aim right after its Track To
        # (``RigGraphBuilder._build_aim``): read with it, one record.
        at = lambda con: (con.id_data.name_full, con.path_from_id())  # noqa: E731
        ups = {at(aim): turn for aim, turn in zip(constraints, constraints[1:]) if self._turns_up(aim, turn) or self._steers(aim, turn)}
        beside = {at(con): self._turns_beside(con.id_data if con.id_data in taken else owner, con) for con in constraints}
        upward = {at(turn) for turn in (*ups.values(), *(turn for before, after in beside.values() for turn in (before, *after) if turn is not None))}
        read: Dict[Any, Dict[str, Any]] = {}
        switched = IkReach.switched(owner) if hasattr(owner, "bone") else None
        for con in constraints:
            self._count(con.type)
            holder = con.id_data if con.id_data in taken else owner
            if at(con) in upward:
                continue  # stated with its aim
            provenance = [f"{con.type}:{owner_label if holder == owner else holder.name}.{con.name}"]
            said = self._said(con)
            target, subtarget = (
                getattr(con, "target", None),
                getattr(con, "subtarget", ""),
            )
            if con.type == "CHILD_OF" and self._placed(owner, con, owner_id, provenance, said):
                continue
            if con.type == "ARMATURE":
                if not (self._rides_sum(owner, con) and self._summed_on(owner, con, owner_id, provenance, said)):
                    self._opaque(con.type, f"{owner_label}.{con.name}", [owner_id])
                    said_all = False
                continue
            if con.type == "CHILD_OF" and not self._said_as_maya(owner, con):
                self._opaque(con.type, f"{owner_label}.{con.name}", [owner_id])
                continue
            sizes = con.id_data in taken and self._is_matrix(con) and {copy.type for copy in taken[con.id_data]} == {"COPY_SCALE"}
            heard: Dict[str, Dict[str, Any]] = {}
            faced = self._read_faced(owner, con, heard, provenance) if con.id_data in taken and self._is_matrix(con) and not sizes else None
            if faced is not None:  # an aim told in a frame that leans
                target, subtarget = faced[0]
                self._unseen.add(con.target.name_full)
            elif con.id_data in taken and self._is_matrix(con) and not sizes:  # several turns mixed as no stack of copies does
                record = self._read_mix(owner, con, set(map(self._taken_as, taken[con.id_data])), owner_id, provenance)
                self._influence(holder, con, record["_said"], record["target"]["channels"])  # whether it lets go
                record["_parts"] = [(con, repr(1.0))]
                blends[tuple(record["target"]["channels"])] = record
                if said:
                    record["name"] = said
                self._unseen.add(con.target.name_full)
                continue
            if con.id_data in taken and (con.type == "COPY_SCALE" or sizes):
                record = blends.get(("scale",)) or blends.setdefault(("scale",), self._read_size(owner, con, owner_id))
                record["provenance"] += provenance
                continue
            if con.type == "GEOMETRY_ATTRIBUTE" and faced is None and self._matrix_read(owner, con, owner_id, provenance, said):
                continue
            run = self._runs(con)
            if run is not None:  # its owner, or a builder's helper for it, stands on a path, or on a mesh
                if con.type != "COPY_ROTATION":
                    turns = next((other for other in constraints if other.type == "COPY_ROTATION" and other.target is not None and target in (other.target, other.target.parent)), None) if run != con else None
                    turned = con.mix_rot if run == con else turns is not None
                    if turns is not None:
                        provenance.append(f"{turns.type}:{owner_label if holder == owner else holder.name}.{turns.name}")
                    try:
                        placed = self._placed_by(run)  # Maya mixes what a path or a mesh gives, and no place read off a curve
                        mixed = {} if placed is not None and placed[0] not in (MOTION_PATH, RIVET, SURFACE_RIVET) else self._rides_mixed(owner, owner_id, con, taken.get(con.id_data), owner_label, provenance, turned)
                    except ptk.RigRefusal:
                        self._opaque(con.type, f"{owner_label}.{con.name}", [owner_id])
                        said_all = False
                        continue
                    if self.rivets(run):
                        self._read_rivet(owner_id, run, provenance, said, turned, mixed)
                        continue
                    if self.lays_by_axis(con) is not None:
                        weight = self.laid(owner, con)
                        if weight is not None:
                            self._read_surface(owner, con, owner_id, weight, provenance, said)
                        else:
                            self._opaque(con.type, f"{owner_label}.{con.name}", [owner_id])
                        continue
                    steers = next((turn for turn in target.constraints if self._steers(run, turn)), None)
                    if steers is not None:
                        self._count(steers.type)
                    self._read_path(owner_id, run, steers, provenance, said, turned, own=run.owner_space == "CUSTOM", mixed=mixed)
                continue
            made = self._is_part(target)  # read as what the two make
            if holder == owner and not made and (self._set_beyond(owner, con) or self._adds_over(owner, con)) and self.unsaid(owner, con):  # its nearest word plays another motion
                self._opaque(con.type, f"{owner_label}.{con.name}", [owner_id])
                said_all = False
                continue
            helper, rides = target, False
            joined = helper in whole and con.type in both
            channels = self._BLEND_TYPES.get("CHILD_OF" if joined else con.type, ("rotate",))
            if con.type == "COPY_TRANSFORMS" and RigUtils.joined(holder):
                channels = tuple(name for name in channels if name != "translate")  # it keeps its place
            if joined and helper in read:
                read[helper]["provenance"].extend(provenance)
                influence, said = self._influence(holder, con, read[helper].setdefault("_said", {}), channels)
                if said:  # the turn's share, bent to land where Maya's mean does
                    read[helper]["provenance"].append(said)
                skipped = [] if any(self._over(part, con) for part, _share in read[helper]["_parts"]) else self._skipped(owner, con)
                read[helper]["_parts"].append((con, influence))
                if skipped:
                    read[helper]["params"].setdefault("skip", {})[self._COPIED[con.type]] = skipped
                continue
            offset = bool(getattr(con, "use_offset", False))
            # Where the scene's own data says how the owner stands in its space, that frame
            # is stated with the source (``offset``): a reader then writes it as held, and
            # measures only what no source states.
            held = None if offset else Matrix.Identity(4)
            if con.type == "CHILD_OF":  # at the top its inverse and its owner's own channels are the offset
                # A bone's is measured: its inverse holds its target in its armature's frame,
                # and its channels move it from its rest, neither of which an object's has.
                top = hasattr(owner, "matrix_parent_inverse") and RigRoot.above(owner) is None
                held = self._held_unsized(con, owner) if top else None
                offset = not top or self.holds(held)
            stands = (
                next((c for c in target.constraints if c.type == "COPY_LOCATION"), None)
                if target is not None and self._is_space(target)
                else None
            )
            apart = stands is not None and stands.target is not None
            if apart:
                # A builder POINT HELPER: the space is what it stands on.
                self._count(stands.type)
                provenance.append(f"{stands.type}:{target.name}.{stands.name}")
                subtarget, offset = stands.subtarget, target.location.length > self.SAME_FRAME
                hung = owner.matrix_parent_inverse.to_3x3() if hasattr(owner, "matrix_parent_inverse") and RigRoot.above(owner) is not None else Matrix.Identity(3)
                if hung != Matrix.Identity(3) and owner.parent_type == "BONE":  # its joint's frame is no part of it: the graph names the bone
                    hung = hung @ NodeUtils.joint_frame(owner.parent.data.bones[owner.parent_bone]).to_3x3()
                target, held = stands.target, Matrix.Translation(hung.inverted_safe() @ target.location)  # along the axes its owner hangs in
            elif target is not None and self._is_space(target):
                offset = self._hand_holds(owner, con, joined)
                held = None if offset else Matrix.Identity(4)
            # A builder SPACE HELPER (the Maya-semantics blend), or a re-pointed
            # bone's frame: the space is what it rides and the offset it holds is
            # the record's maintain_offset -- fold each back so the graph names the
            # rig, not the plumbing.
            # What the constraint takes of a frame is all an offset in it can be: a place
            # copied holds no turn.
            takes = self._TAKES.get("CHILD_OF" if joined else con.type, ("move", "turn", "size"))
            while target is not None and (self._is_space(target) or target.get("rig_graph") == _RigGraphNetworksInternal.FRAME) and RigRoot.above(target) is not None:
                rides = rides or self._is_space(target)
                # A bone's frame helper holds its joint's axes from the bone's own: the graph
                # names the bone, so that turn is an offset as a space helper's is.
                frame = self._held_frame(target)
                moved = self.holds(frame, target.matrix_world.translation.length, takes)
                offset = offset or moved
                # A point helper's is along its owner's axes, whatever turn or size its space holds.
                held = None if held is None or apart and moved else held if apart else frame @ held
                target, subtarget = RigUtils.hangs_on(target)
            target = NodeUtils.turned_for(target)
            if held is not None and target is not None and (joined or con.type == "COPY_ROTATION"):
                turn = next((other for other in constraints if other.type == "COPY_ROTATION" and other.target == helper), con)
                held = self._turn_held(owner, turn, (target.pose.bones.get(subtarget) if subtarget and target.pose else None) or target, held)
                offset = offset or self.holds(held, target.matrix_world.translation.length, takes)
            up_held = self._holds_up(target) if con.type == "TRACK_TO" and con.use_target_z else None
            if up_held is not None:  # the aim's target is what its up holder stands on
                for part in up_held:
                    self._count(part.type)
                    provenance.append(f"{part.type}:{target.name}.{part.name}")
                target, subtarget = up_held[1].target, up_held[1].subtarget
            # An aim at several targets tracks a builder's helper at their mean: they are its sources.
            shapes = faced[3] if faced else []
            mean = self._aim_mean(con, target) if (con.type in self._AIM_TYPES or faced) and not shapes else None
            target_id = self._anchor_id(target, subtarget) if mean is None else None
            if con.type in self._BLEND_TYPES and target_id:
                # Maya says "one parentConstraint, N targets"; Blender says it as N
                # stacked constraints on the owner. Same intent: ONE blend record.
                record = blends.get(channels)
                if record is not None and len(record["sources"]) == 1 and self._over(record["_parts"][-1][0], con):
                    # The same copied again, one axis of it: what an axis taken whole is.
                    record["_parts"].append((con, repr(1.0)))
                    record["provenance"].extend(provenance)
                    continue
                if record is None:
                    record = blends[channels] = self._emit(
                        "transform",
                        "blend",
                        {"id": owner_id, "channels": list(channels)},
                        [],
                        {
                            # What rides a space is placed by its turn too.
                            "compose": "matrix" if "translate" in channels and (rides or con.type in ("CHILD_OF", "COPY_TRANSFORMS")) else "independent",
                            "maintain_offset": offset,
                        },
                        [],
                    )
                    record["_parts"] = []
                    if con.type != "CHILD_OF":
                        stacked.append(record)
                if joined:
                    read[helper] = record
                record["params"]["maintain_offset"] = record["params"]["maintain_offset"] or offset
                influence, driven = self._influence(holder, con, record.setdefault("_said", {}), channels)
                record["_parts"].append((con, influence))
                record["sources"].append({"id": target_id, "role": "space", "weight": influence, "_held": held})
                skipped = self._skipped(owner, con)
                if skipped:
                    record["params"].setdefault("skip", {})["translate" if con.type == "CHILD_OF" else self._COPIED[con.type]] = skipped
                record["provenance"].extend(provenance + ([driven] if driven else []))
                if len(record["sources"]) == 1:
                    record.update({"name": said} if said else {})
                elif said != record.get("name", ""):  # Blender's own word too, where the first has another
                    record["sources"][-1]["name"] = self._unnumbered(con)
            elif (con.type in self._AIM_TYPES or faced) and (target_id or mean or shapes):
                said_of: Dict[str, Dict[str, Any]] = {}
                share, driven = self._influence(holder, con, said_of, channels)
                parts, rest, copied = [(con, share)], {}, {"provenance": provenance, "params": {}}
                try:
                    if share != repr(1.0) and not faced and (at(con) in ups or con.type != "TRACK_TO"):
                        raise ptk.RigRefusal("an aim of two constraints, or of the least turn, taken in part")
                    if con.id_data in taken:  # the whole of it on a stand: its owner's copy says how much
                        let_go = at(con)[0], con.path_from_id("influence")
                        if let_go in self._lets_go:
                            rest = {"blend": 1.0, "rest": {"rotate": [0.0] * 3, **self._stated(self._ended(owner, self._stands_in(con.id_data))), **self._rest_spelled(con.id_data)}}
                            rest["rest"].pop("translate", None)
                        parts = self._copies(owner, taken[con.id_data], owner_label, copied, said_of, () if rest else channels)
                    plug = _RigGraphNetworksInternal._share_plug(owner_id, "aim", ("rotate",), shapes[0]["role"] if shapes else "target")
                    left = copied["params"]
                    mixed = {**rest, **left, **self._mixed(owner, parts[0][0], parts, said_of, ("rotate",), con.type == "TRACK_TO" or con.id_data in taken, plug, [driven], left.get("skip") or {})}
                except ptk.RigRefusal:
                    self._opaque(con.type, f"{owner_label}.{con.name}", [owner_id], [driven] if driven else [])
                    said_all = False
                    continue
                provenance.extend([driven] if driven else [])
                before, after = beside[at(con)]
                params: Dict[str, Any] = {**mixed, **(faced[2] if faced else {"aim_axis": self._AXIS[str(con.track_axis).replace("TRACK_", "")]})}
                own_signs = Matrix.Identity(3) if faced or self._gives_angles(owner, con) else self._signs_aimed(owner, con)  # no part of the turn an aim of Maya's gives
                if con.type == "DAMPED_TRACK" and before is not None:  # the axis it points, once turned there
                    params["aim_axis"] = self._rounded(self._turn_by(holder, before) @ Vector(params["aim_axis"]))
                own = f"{owner_id}/{self._spelled(said or con.name)}"
                aimed = (
                    self._aimed_at(mean, provenance, owner, own)
                    if mean
                    else [self._aimed_by(shape, self._told(shape["weight"], heard, f"{own}.w{index}", provenance)) for index, shape in enumerate(shapes)]
                    if shapes
                    else [{"id": target_id, "role": "target", "weight": self._alone(owner, con if rest else parts[0][0], _RigGraphNetworksInternal._maya_kind("aim"), said_of, own, provenance)}]
                )
                told = faced is not None and self._tell_played(params, heard, own, provenance)
                if faced and faced[1] is not None:
                    still = self._still_point(faced[1][0])
                    params["up_ref"] = still or params["up_ref"]
                    if still is None:
                        aimed.append({"id": self._anchor_id(*faced[1]), "role": "up"})
                if con.type == "TRACK_TO":
                    params["up_axis"] = self._AXIS[str(con.up_axis).replace("UP_", "")]
                    turn = ups.get(at(con))
                    if turn is not None:
                        provenance.append(f"{turn.type}:{owner_label}.{turn.name}")
                    params["up_ref"] = self._aim_up(con, up_held, turn, aimed, params)
                turned, plays, past = Matrix.Identity(3), None, Matrix.Identity(3)
                for turn in (before, *after):
                    if turn is not None:
                        provenance.append(f"{turn.type}:{owner_label}.{turn.name}")
                        if self._turns_so(turn):
                            plays = turn
                        elif plays is not None:
                            past = self._turn_by(holder, turn)
                        else:
                            turned = self._turn_by(holder, turn) if con.type == "TRACK_TO" else turned @ self._turn_by(holder, turn)
                ends = NodeTail.turn(owner)  # past its own turn, which an aim is told in the axes at the end of
                ends = own_signs if ends is None else own_signs @ ends
                if told:  # by what plays, which its own end comes past
                    offset = params.pop("offset")
                    past = self._told_beside("XYZ", past=Euler(offset["past"], "XYZ").to_matrix() @ ends)
                    offset = {**({"rotate": offset["rotate"]} if any(offset["rotate"]) else {}), **past}
                    params.update({"offset": offset} if offset else {})
                    ends = Matrix.Identity(3)
                elif faced:
                    turned = Euler((params.pop("offset", None) or {}).get("rotate") or (0.0, 0.0, 0.0), "XYZ").to_matrix()
                if plays is not None:  # told in the axes it has by then, what follows past it
                    held = [self._number_at(plays.id_data, plays.path_from_id(f"to_min_{axis}_rot"), getattr(plays, f"to_min_{axis}_rot"), f"{own}.offset{axis.upper()}") for axis in "xyz"]
                    params["offset"] = {"rotate": held, **self._told_beside(plays.to_euler_order, past=past @ ends)}
                    ends = turned
                turned = ends.transposed() @ turned @ ends
                for axis in ("aim_axis", "up_axis") if ends != Matrix.Identity(3) else ():
                    if axis in params:
                        params[axis] = self._rounded(ends.transposed() @ Vector(params[axis]))
                if plays is None and not told and self.holds(turned.to_4x4(), parts=("turn",)):
                    params["offset"] = {"rotate": self._turn_of(turned.to_4x4())}
                made = self._emit(
                    "transform",
                    "aim",
                    {"id": owner_id, "channels": ["rotate"]},
                    aimed,
                    params,
                    provenance,
                )
                if said:
                    made["name"] = said
            elif con.type == "SHRINKWRAP" and (weight := self.laid(owner, con)) is not None:
                self._read_surface(owner, con, owner_id, weight, provenance, said)
            elif con.type == "FOLLOW_PATH" and target_id and not self._in_part(con):
                how = self._path_said(holder, con)
                if how == "own":
                    turned = con.use_curve_follow and not any(on.type == "TRACK_TO" and not self._in_part(on) for on in constraints[constraints.index(con) + 1 :])
                    try:
                        mixed = self._rides_mixed(owner, owner_id, con, taken[con.id_data], owner_label, provenance, turned) if con.id_data in taken else {}
                    except ptk.RigRefusal:
                        self._opaque(con.type, f"{owner_label}.{con.name}", [owner_id])
                        said_all = False
                        continue
                    self._read_path(owner_id, con, ups.get(at(con)) if turned else None, provenance, said, turned, mixed=mixed)
                elif how == "over":
                    self._read_over(owner, owner_id, con, provenance, said)
                else:
                    self._opaque(con.type, f"{owner_label}.{con.name}", [owner_id])
                    said_all = False
            elif switched is not None and con in switched and target_id:  # one chain, whose pole lets go of it
                if con == switched[1]:
                    also = f"{con.type}:{owner_label}.{switched[0].name}"
                    self._read_reach(owner, con, target_id, [*provenance, also], said, switched[0])
            elif con.type == "IK" and target_id and (why := self._parted.get((owner.id_data.name_full, owner.name, con.name))):
                self.notices.append(f"The IK {con.name} of {owner_label} is taken as motion: {why}.")
                self._opaque_solve(owner, con, owner_label)
            elif con.type == "IK" and target_id and self._bends_alone(owner, con):
                self._read_reach(owner, con, target_id, provenance, said)
            elif con.type in ("IK", "SPLINE_IK") and target_id and (self._in_part(con) or con.type == "IK" and self._behind(owner, con)) and (share := self._strength(owner, con, f"{owner_id}/{self._spelled(said or con.name)}")) is not None:
                # Part of a solve, the bones their own channels': with a pole Blender takes it
                # as Maya does (``ikBlend``), by so much of each joint's turn; with none, by a
                # goal so far from where the chain ends. One at none and at all of it, those two
                # part between (measured).
                solver, solved = self._read_ik if con.type == "IK" else self._read_spline_ik, IkFold.solved(owner, con)
                posed = getattr(con, "pole_target", None) is not None
                kept = self._kept_words(owner, con, solved) if con.type == "IK" else {}  # by which it takes the same part again
                solver(owner, con, target_id, self._chain(solved), provenance, blend=share, **({} if posed else {"blend_by": "goal"}), **kept)
            elif con.type in ("IK", "SPLINE_IK") and self._in_part(con):
                self._opaque_solve(owner, con, owner_label)  # its part is told by no one plug or key curve
            elif con.type == "SPLINE_IK" and target_id:
                self._read_spline_ik(owner, con, target_id, self._chain(IkFold.solved(owner, con)), provenance)
            elif con.type == "IK" and target_id:
                solved, under = IkFold.solved(owner, con), {}
                if any(RigUtils.own_keys(bone, ("rotate",)) for bone in solved):  # keys beneath the whole of it, which turned down it lets play
                    under = {"blend": 1.0, **self._kept_words(owner, con, solved)}
                elif (which := (owner.id_data.name_full, owner.name, con.name)) in self._sharing and not self._bent.get(which):  # keys another holds its bones by
                    under = self._kept_words(owner, con, solved)
                self._read_ik(owner, con, target_id, self._chain(solved), provenance, **under)
            else:
                groups = [held.node_group.name for held in con.target.modifiers if held.type == "NODES" and held.node_group and NodeGroup.works(held) is not False] if con.type == "GEOMETRY_ATTRIBUTE" else []
                if groups:
                    self._foreign[owner_label] = groups
                self._opaque(con.type, f"{owner_label}.{con.name}", [owner_id])
        # Stacked copies lerp one onto the last: what each is left with is its
        # weight in the mean a record states (``ptk.RigExpr.weights``).
        for record in blends.values():
            said, parts = record.pop("_said", {}), record.pop("_parts", [])
            first, params, channels = parts[0][0], record["params"], record["target"]["channels"]
            influences = [str(source["weight"]) for source in record["sources"]]
            copied = any(record is s for s in stacked)
            weights = ptk.RigExpr.weights(influences) if copied else influences
            if copied and "rotate" in channels and len(influences) == 2 and not any(self._bent_to_mean(con) for con, _share in parts):
                params["interp"] = "shortest"  # a stack slerps
            shares = [ptk.RigMatrix.number(influence) for influence in influences[1:]]
            if copied and list(channels) == ["rotate"] and len(shares) > 1 and None not in shares and sum(shares) < 1.0:
                # Maya's too goes from each turn to the next, by its share of all the weights.
                params["interp"], weights = "shortest", [repr(1.0 - sum(shares)), *map(repr, shares)]
            own = f"{owner_id}/{self._spelled(record.get('name') or first.name)}"
            let_go = self._lets_go.get((first.id_data.name_full, first.path_from_id("influence")))
            played = self._played(owner, first.name, channels)
            if played and params.get("interp") == "shortest":
                params["interp"] = played
            try:
                if first.id_data in taken:  # the whole of it on a stand: its owner's copies say how much
                    if let_go is not None:
                        rest = self._stated(self._ended(owner, self._stands_in(first.id_data)))
                        params.update(blend=1.0, rest={**{what: rest[what] for what in channels if what in rest}, **self._rest_spelled(first.id_data)})
                    grouped = self._is_matrix(first) or first.type == "COPY_SCALE"
                    parts = self._copies(owner, taken[first.id_data], owner_label, record, said, channels if grouped else ())
                    if grouped and let_go is None:  # its owner's own channels are the rest
                        let_go = self._lets_go.get((parts[0][0].id_data.name_full, parts[0][0].path_from_id("influence")))
                elif len(influences) > 1:
                    if ptk.RigExpr.reduce(influences[0]) != repr(1.0):
                        raise ptk.RigRefusal("several spaces, taken in part over what their owner holds of its own")
                    parts = [(first, repr(1.0))]  # each over the last, they leave nothing of its own
                else:
                    weights = [repr(1.0)]
                plug = _RigGraphNetworksInternal._share_plug(owner_id, "blend", channels)
                params.update(self._mixed(owner, parts[0][0], parts, said, channels, first.id_data in taken or first.type in (*self._COPIED, "COPY_TRANSFORMS"), plug, record["provenance"], params.get("skip") or {}))
                if let_go is not None and len(weights) > 1 and ptk.RigExpr.reduce(f"({let_go}) - ({' + '.join(f'({weight})' for weight in weights)})") != repr(0.0):
                    raise ptk.RigRefusal("it lets go by something else than its weights")
                weighed = [self._told(weight, said, f"{own}.w{index}", record["provenance"]) for index, weight in enumerate(weights)]
            except ptk.RigRefusal:  # keyed influences no one weight says: itself, named, what it moves baked
                origin = {"app": "blender", "node_type": record["provenance"][0].partition(":")[0], "node": f"{owner_label}.{first.name}"}
                record.update({"shape": "opaque", "op": "opaque", "target": {"ids": [owner_id]}, "sources": [], "params": {"origin": origin}})
                said_all = False
                continue
            for source, weight in zip(record["sources"], weighed):
                source["weight"] = weight
                if len(weights) == 1 and source["weight"] == 1.0:
                    source["weight"] = self._alone(owner, first, _RigGraphNetworksInternal._maya_kind("blend", channels), said, own, record["provenance"])
                held = source.pop("_held", None)
                if "rotate" in channels and NodeTail.turn(owner) is not None:
                    held, record["params"]["maintain_offset"] = self._ended(owner, held or Matrix.Identity(4)), True
                if held is not None and record["params"]["maintain_offset"]:
                    source["offset"] = self._stated(held)
            if any(source["id"] in self._offsets for source in record["sources"]):
                try:
                    self._tell_offsets(owner, record, own)
                except ptk.RigRefusal as refusal:
                    origin = {"app": "blender", "node_type": first.type, "node": f"{owner_label}.{first.name}"}
                    record.update({"shape": "opaque", "op": "opaque", "target": {"ids": [owner_id]}, "sources": [], "params": {"origin": origin, "why": str(refusal)}})
                    said_all = False
        return said_all

    def _tell_played(self, params: Dict[str, Any], heard: Dict[str, Dict[str, Any]], own: str, provenance: Sequence[str]) -> bool:
        """Have each number of the *params* of an aim a node tree tells (:meth:`_read_faced`) that is an
        expression over *heard* be what plays it (:meth:`_told`), by its place in the constraint called
        *own*; whether an axis or its offset does, which are told before the turn its ``offset`` is ``past``."""
        ref, offset = params.get("up_ref") or {}, params.get("offset") or {}
        for held, word, name in ((params, "aim_axis", "aimVector"), (params, "up_axis", "upVector"), (ref, "vector", "worldUpVector"), (ref, "axis", "worldUpVector"), (offset, "rotate", "offset")):
            if any(isinstance(number, str) for number in held.get(word) or ()):
                told = [self._told(number, heard, f"{own}.{name}{axis}", provenance) if isinstance(number, str) else number for axis, number in zip("XYZ", held[word])]
                held[word] = [number if isinstance(number, dict) else self._rounded([number])[0] for number in told]
        return "past" in offset

    @staticmethod
    def _stands_off(node: Any) -> bool:
        """Whether *node* is the empty that stands off a node by an offset that plays
        (``RigGraphBuilder._ride_offsets``)."""
        return node is not None and node.get("rig_graph") == _RigGraphNetworksInternal.OFFSET

    def _tell_offsets(self, owner: Any, record: Dict[str, Any], own: str) -> None:
        """Have each source of the blend *record* of *owner* that is an empty standing off a node
        (:meth:`_stands_off`) be that node, held apart by the ``offset`` the empty's own channels
        play; *own*, what the constraint is called.

        Raises:
            RigRefusal: One stands there by more than its channels, or along axes that are none."""
        channels, params = record["target"]["channels"], record["params"]
        for index, source in enumerate(record["sources"]):
            empty = self._offsets.get(source["id"])
            if empty is None:
                source.setdefault("offset", {})
                continue
            node, copies, axes, by = self._along(owner, empty)
            if copies is not None and self._COPIED[copies] not in channels:
                raise ptk.RigRefusal("what stands off the node it follows gives it another part of its place")
            whole = copies is None and "translate" in channels
            offset: Dict[str, Any] = {}
            for word, path, none, times in (("translate", "location", 0.0, by), ("rotate", "rotation_euler", 0.0, (1.0,) * 3), ("scale", "scale", 1.0, (1.0,) * 3)):
                if word in channels:
                    attr = f"{own}.target[{index}].targetOffset{word.capitalize()}" if whole else f"{own}.offset"
                    held = [self._number_at(empty, path, value, f"{attr}{'XYZ'[at]}", times[at], index=at) for at, value in enumerate(getattr(empty, path))]
                    if any(value != none for value in held):
                        offset[word] = held
            offset.update(self._told_beside(empty.rotation_mode if "rotate" in offset else "XYZ", axes=axes))
            offset.update({"past": source["offset"]["rotate"]} if (source.get("offset") or {}).get("rotate") else {})
            source.update(id=self._anchor_id(*node), offset=offset)
            params["maintain_offset"] = True
            params["compose"] = "matrix" if whole else params["compose"]

    def _fold_offsets(self, objects: Sequence[Any]) -> None:
        """Have each number of a constraint's own that an offset here, or a way an aim goes by, plays by a
        factor, for its source holds it in a unit of its own (a turn in degrees) or along other axes, be
        told in the offset's, and by the axis it is of here (:attr:`_held_at`)."""
        for obj in objects:
            ways = self._ways_played(obj)
            for fc in (fc for fc in getattr(getattr(obj, "animation_data", None), "drivers", None) or () if not fc.mute):
                stem, _dot, word = fc.data_path.rpartition(".")
                told = ways.get(fc.data_path)
                if not (told or self._stands_off(obj) or re.fullmatch(r"to_min_[xyz]_rot", word) and self._turns_so(obj.path_resolve(stem))):
                    continue
                text, variables, *_points = self._curved(fc)
                fit = ptk.RigExpr.affine(ptk.RigExpr.from_python(text, [var.name for var in variables]) or "0") if text and len(variables) == 1 else None
                read = (variables[0].targets[0].id, RigUtils._target_path(variables[0].targets[0])) if fit is not None and variables[0].type == "SINGLE_PROP" else None
                name = read and re.search(rf'\["(.+\.{self.OFFSET_NUMBER})"\]$', read[1])
                if not name:
                    continue
                bone, by, called = self._IN_BONE.match(read[1]), fit[1], name.group(1)
                if told:
                    called, by = f"{called.rpartition('.')[0]}.{told[0]}", by * told[1]
                if word == "location":
                    owner = read[0].pose.bones[bone.group(1)] if bone else self._stands_by(read[0]) or read[0]
                    by *= self._along(owner, obj)[-1][fc.array_index]
                self._held_at[read[0].as_pointer(), read[1], 0] = read[0], called, by, 0.0

    #: A number of a constraint's offset, as Maya calls it.
    OFFSET_NUMBER = r"(?:offset|(?:aim|up|worldUp)Vector|target\[\d+\]\.targetOffset(?:Translate|Rotate))[XYZ]"

    def _along(self, owner: Any, empty: Any) -> Tuple[Tuple[Any, str], Optional[str], Any, List[float]]:
        """``(node, copies, axes, sizes)`` of the offset of *owner* that the own channels of *empty* play:
        the node it stands off, an object and its bone; which constraint copies that, ``None`` where it
        rides it; the still turn from the axes an offset is told in (the node's, or of a place it copies,
        those of what *owner* hangs in) to those the channels run along; what one of each is there.

        Raises:
            RigRefusal: They are no axes, or it stands off by more than its channels."""
        from mathutils import Matrix

        cons = [con for con in empty.constraints if not con.mute]
        if len(cons) > 1 or cons and cons[0].type not in self._COPIED:
            raise ptk.RigRefusal("what stands off the node it follows is held by more than that")
        copies, on = (cons[0].type, (cons[0].target, cons[0].subtarget)) if cons else (None, RigUtils.hangs_on(empty))
        frame, signs = Matrix.Identity(4), Matrix.Identity(3)
        if copies == "COPY_LOCATION":
            frame = empty.matrix_parent_inverse.to_3x3().to_4x4()
            if hasattr(owner, "matrix_parent_inverse") and RigRoot.above(owner) is not None:
                hung = owner.matrix_parent_inverse
                hung = hung @ NodeUtils.joint_frame(owner.parent.data.bones[owner.parent_bone]) if owner.parent_type == "BONE" else hung
                frame = hung.to_3x3().inverted_safe().to_4x4() @ frame
        elif copies is None:  # its own channels are what it holds, not where they start
            frame = self._held_frame(empty) @ empty.matrix_basis.inverted_safe()
        while copies != "COPY_LOCATION" and on[0].get("rig_graph") == _RigGraphNetworksInternal.FRAME and RigRoot.above(on[0]) is not None:
            frame, on = self._held_frame(on[0]) @ frame, RigUtils.hangs_on(on[0])  # the graph names the bone
        node = self._unframed(*on)
        if copies is None:  # what its size mirrors is no part of the turn an offset is told from
            signs = RigUtils.own_signs((node[0].pose.bones.get(node[1]) if node[1] and node[0].pose else None) or node[0]).to_3x3()
            if frame.translation.length > 1e-5 * max(1.0, empty.matrix_world.translation.length):
                raise ptk.RigRefusal("what stands off the node it follows starts away from it")
        frame = signs @ frame.to_3x3()
        by = [column.length for column in frame.col]
        axes = frame @ Matrix.Diagonal([1.0 / size for size in by])
        turned = self.holds(axes.to_4x4(), parts=("turn",))
        even = max(abs(v - (row == at)) for row, held in enumerate(axes.transposed() @ axes) for at, v in enumerate(held)) < 1e-5
        if axes.determinant() < 0.0 or not even or turned and signs != Matrix.Identity(3):
            raise ptk.RigRefusal("what stands off the node it follows leans")
        return node, copies, axes, [size * signs[at][at] for at, size in enumerate(by)]

    def _told_beside(self, order: str, **turns: Any) -> Dict[str, Any]:
        """What an ``offset`` that plays says beside its numbers: the *order* its turn is told in, and
        each of *turns* by its word (``axes``, ``past``); what is none unsaid."""
        said = {word: self._turn_of(turn.to_4x4()) for word, turn in turns.items() if self.holds(turn.to_4x4(), parts=("turn",))}
        return {**({} if order == "XYZ" else {"order": order.lower()}), **said}

    @staticmethod
    def _regrouped(owner: Any) -> Optional[float]:
        """What the offset of a scale constraint on *owner* is times under its file's root, where
        that is a group a person placed. Maya sizes a node by the inverse of what it hangs in:
        where that is uneven (``RigUtils.hangs_even``), such a group turns its axes, so the offset
        is none there and is measured where it stands (``None``); and one that takes none of its
        parent's size by none of it, so the group's own is in the offset."""
        top = getattr(owner, "id_data", owner)
        while top.parent is not None:
            top = top.parent
        if not RigRoot.is_root(top) or RigRoot.at_rest(top) or RigUtils.hangs_even(owner):
            return 1.0
        size, apart = top.matrix_world.to_scale(), owner != owner.id_data and owner.bone.inherit_scale != "FULL"
        if not apart or not RigUtils._one_size(size, (size[0],) * 3):
            return None
        return 1.0 if RigUtils._one_size(size, (1.0,) * 3) else 1.0 / size[0]

    def _read_size(self, owner: Any, first: Any, owner_id: str) -> Dict[str, Any]:
        """The blend record of the size a stand holds for *owner* (``RigGraphBuilder._build_size``),
        *first* the first of its copies: each a space, its weight its power, but one below
        nothing, which is what that size is told over; its own size the spaces' offset. One a node
        tree makes says its spaces there (``RigGraphBuilder._size_seen``)."""
        stand, said, sources, labels, held = first.id_data, {}, [], [], self._is_matrix(first)
        start, offset = tuple(stand.scale), not held and first.use_offset
        if held:
            _made, terms, *_ends = self._terms_of(first.target, (1, 0), said, labels, own=True)
            start, spaces = next(term[1:] for term in terms if term[0] == "size")
            sources = [{"id": node_id, "role": "space", "weight": weight} for node_id, weight in spaces]
            offset = any(abs(v - 1.0) > 1e-6 for v in start)
            self._unseen.add(first.target.name_full)
        for con in () if held else stand.constraints:
            weight, _label = self._driven(stand, con.path_from_id("power"), f"{con.power:.7g}", said)
            target, bone = con.target, con.subtarget
            if ptk.RigExpr.reduce(weight).startswith("-"):
                if target.get("rig_graph"):  # a part of its rig, not what the owner hangs in
                    self._unseen.add(target.name_full)
                continue
            target, bone = self._unframed(target, bone)  # past a joint's own axes
            sources.append({"id": self._anchor_id(target, bone), "role": "space", "weight": weight})
        times = self._regrouped(owner)
        if offset or times not in (None, 1.0):  # which Maya counts once a space
            bound = NodeUtils.bound_size(owner.bone) if getattr(owner, "bone", None) is not None else (1.0, 1.0, 1.0)
            whole = ptk.RigMatrix.number(ptk.RigExpr.reduce(self._whole_of(sources))) or 0.0  # keyed, it is over none
            for source in sources if times is not None else ():
                source["offset"] = {"scale": [math.copysign(abs(own * times * size**whole) ** (1.0 / len(sources)), own) for own, size in zip(start, bound)]}
        params = {"compose": "independent", "maintain_offset": bool(offset or times != 1.0)}
        record = self._emit("transform", "blend", {"id": owner_id, "channels": ["scale"]}, sources, params, labels)
        record.update(_said=said, _parts=[(first, repr(1.0))])
        if self._said(first):
            record["name"] = self._said(first)
        return record

    @staticmethod
    def _whole_of(sources: Sequence[Mapping[str, Any]]) -> str:
        """All the weights of *sources*, summed, in the graph's grammar."""
        return " + ".join(f"({source['weight']})" for source in sources)

    def _size_share(self, owner: Any, con: Any, sources: Sequence[Mapping[str, Any]], said: Dict[str, Dict[str, Any]]) -> Tuple[str, str]:
        """``(share, label)``: how much *con* gives *owner* of the size a stand holds of *sources*,
        whose root it takes by its power (``RigGraphBuilder._build_size``).

        Raises:
            RigRefusal: Its power is none their weights say."""
        power, label = self._driven(con.id_data, con.path_from_id("power"), repr(float(con.power)), said)
        whole = self._whole_of(sources)
        if ptk.RigExpr.reduce(power) == ptk.RigExpr.reduce(f"select({whole} > 0, 1 / ({whole}), 0)"):
            return repr(1.0), label
        share = ptk.RigMatrix.number(ptk.RigExpr.reduce(f"({power}) * ({whole})"))
        if share is None:
            raise ptk.RigRefusal("a size by another root than its weights'")
        return repr(round(share, 6)), label

    @classmethod
    def _played(cls, owner: Any, name: str, channels: Sequence[str]) -> str:
        """The way the constraint *name* of *channels* on *owner* mixes its turns in its source,
        where that is by how the scene was played (``RigGraphBuilder._say_played``); ``""``
        for any other."""
        held = cls._twin_of(owner) or owner
        called = {name, CoreUtils.strip_dup_suffix(name), _RigGraphNetworksInternal._maya_kind("blend", channels)}
        kept = next((at for at, of in cls.weighs(held).items() if of in called and at.endswith(f".{_RigGraphNetworksInternal._WAY}")), None)
        return "" if kept is None else ptk.RigGraph.BLEND_INTERPS[int(held[kept])]

    def _copies(
        self, owner: Any, copies: Sequence[Any], owner_label: str, record: Dict[str, Any], said: Dict[str, Dict[str, Any]], alone: Sequence[str] = ()
    ) -> List[Tuple[Any, Any]]:  # fmt: skip
        """``[(copy, how much it takes)]`` of the constraints of *owner* that copy a builder's
        stand (*copies*), in the graph's grammar over *said*, or of each channel by its own: each joins *record*, the
        constraint the stand holds the whole of, and says what axes that leaves its owner.
        *alone*: the channels its weights may let go of here (:meth:`_influence`)."""
        parts: List[Tuple[Any, Any]] = []
        for copy in copies:
            self._count(copy.type)
            sized = copy.type == "COPY_SCALE"
            taken, by = self._size_share(owner, copy, record["sources"], said) if sized else (repr(1.0), "")
            if sized and self._adds(copy):
                share, label = taken, by
                if ptk.RigExpr.names(self._whole_of(record["sources"])):  # its power is then none, where they let go
                    record["params"]["rest"] = {"scale": [1.0, 1.0, 1.0]}
            elif taken != repr(1.0):
                raise ptk.RigRefusal("a part of a size, over its owner's own")
            else:
                share, label = self._share_read(owner, copy, said) if self._apart(copy) is not None else self._influence(owner, copy, said, alone)
            record["provenance"].extend([f"{copy.type}:{owner_label}.{copy.name}", *([label] if label else [])])
            skipped = self._skipped(owner, copy)
            if skipped and not any(self._over(part, copy) for part, _share in parts):
                record["params"].setdefault("skip", {})[self._COPIED[self._taken_as(copy)]] = skipped
            parts.append((copy, share))
        return parts

    def _rides_mixed(self, owner: Any, owner_id: str, con: Any, copies: Optional[Sequence[Any]], owner_label: str, provenance: List[str], turns: bool) -> Dict[str, Any]:
        """How *owner* takes what the constraint *con* has it ride (:meth:`_runs`), over what it
        holds of its own (:meth:`_mixed`): by the *copies* it takes of a stand that rides in its
        stead (``RigGraphBuilder._ride_in_part``), else as much as each that rides for it is on.

        Raises:
            RigRefusal: No one share or key curve says how much."""
        said: Dict[str, Dict[str, Any]] = {}
        channels, record = ("translate", "rotate") if turns else ("translate",), {"provenance": provenance, "params": {}, "sources": []}
        if copies is None:
            rides, parts = self._runs(con), []
            for one in owner.constraints:
                if one == con or self._runs(one) == rides:
                    share, label = self._influence(owner, one, said, channels)
                    provenance += [label] if label else []
                    parts.append((one, share))
        else:
            parts = self._copies(owner, copies, owner_label, record, said)
        rivets, skip = self.rivets(self._runs(con) or con), record["params"].get("skip") or {}
        op, by = ("path", "target") if not rivets else ("rivet", ptk.RigGraph.RIVETS[bool(NodeInputs(rivets[0]).get("Constraint"))])
        plug = _RigGraphNetworksInternal._share_plug(owner_id, op, channels, by)
        return {**self._mixed(owner, con, parts, said, channels, True, plug, provenance, skip), **({"skip": skip} if skip else {})}

    @classmethod
    def laid(cls, owner: Any, con: Any) -> Any:
        """How the constraint *con*, a Shrinkwrap or a copy of what rides a *Surface by Axis*, lays
        *owner* on its mesh or its curve (:meth:`lays_on`), all or nothing: 1 or 0, or keys of
        the two (``RigGraph.switches``). ``None`` where it does what Maya's geometry constraint
        does not (``RigUtils.LAID``, a part of it), or before what places its owner or limits its
        place, or after what aims it, where Maya works that out the other way about."""
        shape, shares = cls.lays_on(con), dict.fromkeys((con, cls._runs(con) or con))  # what rides the group has its weight
        if shape is None or shape.type != "MESH" and (shape.type != "CURVE" or con.type == "SHRINKWRAP") or shape.type == "MESH" and not len(shape.data.polygons):
            return None
        if con.type == "SHRINKWRAP" and NurbsCage.of(shape) is not None:  # it lays on what is drawn, near the surface
            return None
        if con.type == "SHRINKWRAP" and any(getattr(con, name) != still for name, still in RigUtils.LAID.items()) or any(cls._driven_share(one) or cls._set_apart(one, "mute") for one in shares):
            return None
        weights = [weight for one in shares if (weight := cls._keyed(one.id_data, one.path_from_id("influence")) or float(one.influence)) != 1.0] or [1.0]
        if con.type != "SHRINKWRAP" and cls._laid_from(con) != owner:
            return None
        held = con.id_data if con.type == "SHRINKWRAP" and cls._twin_of(con.id_data) == owner else owner  # the empty its place is led by
        moving = [other for other in held.constraints if other == con or not cls._is_idle(owner, other)]
        before, after = moving[: moving.index(con)], moving[moving.index(con) + 1 :]
        after = [other for other in after if other.type not in (*cls._AIM_TYPES, "COPY_ROTATION", "COPY_SCALE")]
        if any(other.type in cls._AIM_TYPES for other in before) or any(other.type == "LIMIT_LOCATION" or not cls._holds_own(owner, other) for other in after):
            return None
        return weights[0] if len(weights) == 1 and ptk.RigGraph.switches(weights[0]) else None

    def _read_surface(self, owner: Any, con: Any, owner_id: str, weight: Any, provenance: List[str], said: str) -> None:
        """One ``surface`` for the constraint *con* that lays *owner* on a mesh or a curve
        (:meth:`laid`), its own channels, keys and all, beneath it."""
        held = self._twin_of(owner) or owner
        walks = any(name.endswith(f".{_RigGraphNetworksInternal._WALKS}") for name in self.weighs(held))
        shape, axes = self.lays_on(con), self._axes_laid(con)
        source = {"id": self._anchor_id(shape), "role": "curve" if shape.type == "CURVE" else "surface", "weight": weight}
        params = {**({"walks": True} if walks else {}), **({"by_axis": axes} if axes else {})}
        made = self._emit("transform", "surface", {"id": owner_id, "channels": ["translate"]}, [source], params, provenance)
        if said:
            made["name"] = said

    @staticmethod
    def _end_said(owner: Any, *words: str) -> Dict[str, str]:
        """What the pose bone *owner*, which holds an IK, says its chain's end is called in
        the source, and each other of *words*, as the record says it (``NodeUtils.IK_NAMES``)."""
        names = {word: owner.get(NodeUtils.IK_NAMES[word]) for word in ("effector", *words)}
        return {word: str(name) for word, name in names.items() if name}

    def _read_ik(self, owner: Any, con: Any, target_id: str, chain: Tuple[List[str], Dict[str, Any]], provenance: List[str], **more: Any) -> None:
        """One ``ik`` for the IK *con* on the pose bone *owner*, reaching for *target_id*
        and turning *chain* (``(joints, tip)``, :meth:`_chain`); *more* the params a
        mechanism says besides (a switch's ``blend``, :meth:`_fold_switches`)."""
        sources = [{"id": target_id, "role": "goal"}]
        try:
            ref = self._pole_ref(owner, con, sources, provenance)
        except ptk.RigRefusal:
            self._opaque(con.type, f"{self._label(owner)}.{con.name}", chain[0], provenance[1:])
            return
        rolled = IkFold.rolled(con)
        if rolled:  # its goal's own turn holds the plane
            ref = {"pole_ref": {"kind": "goal"}}
            for held in rolled[1].constraints:
                self._count(held.type)
                provenance.append(f"{held.type}:{rolled[1].name}.{held.name}")
        pole = bool(ref) or self._anchor_id(*IkFold.pole(con))
        if pole and not ref:
            sources.append({"id": pole, "role": "pole"})
        joints, tip = chain
        bent = self._bent.get((owner.id_data.name_full, owner.name, con.name), ())
        provenance.extend(f"{made.type}:{bone.id_data.name}:{bone.name}.{made.name}" for bone, made in bent)
        twisted = IkFold.twisted(con)
        if twisted is not None:
            _beside, start, held = twisted
            provenance.extend(f"{made.type}:{start.name}.{made.name}" for made in held)
            for made in held:
                self._count(made.type)
            own = f"{self._ensure_bone(owner.id_data, owner.bone)}/{self._spelled(self._said(con) or con.name)}"
            by = math.degrees(_RigGraphNetworksInternal._hung_way(IkFold.solved(owner, con)[0], con=held[-1]))
            twist = self._number_at(start, held[-1].path_from_id("to_min_x_rot"), held[-1].to_min_x_rot, f"{own}.twist", by)
        else:
            twist = IkReach.twist(owner, con) if pole and not bent and not rolled else 0.0
        # What it is set to that a handle says nothing of, for its own app to take up again.
        solved = IkFold.solved(owner, con)
        if con.use_rotation:  # the last bone's turn is its goal's, and the others reach for where that one starts
            if pole or len(solved) < 2 or more.get("blend", 1.0) != 1.0 or (con.weight, con.orient_weight, con.use_location) != (1.0, 1.0, True):
                self.notices.append(f"The IK {con.name} of {self._label(owner)} is taken as motion: its goal turns its end too, beside a pole or in part, as no handle of Maya's does.")
                self._opaque(con.type, f"{self._label(owner)}.{con.name}", joints, provenance[1:])
                return
            more["turns_end"] = True
        sized = IkReach.stretches(con, solved)
        if sized and any(RigUtils.moves_itself(bone, ("scale",)) or any(abs(size - 1.0) > 1e-6 for size in bone.scale) for bone in solved):
            self.notices.append(f"The IK {con.name} of {self._label(owner)} is taken as motion: it stretches bones that have a size of their own.")
            self._opaque(con.type, f"{self._label(owner)}.{con.name}", joints, provenance[1:])
            return
        kept = self._kept_words(owner, con, solved)
        settings = kept["constraints"][0]["settings"]
        settings.pop("pole_angle", None)
        if settings.pop("chain_count", 0) != len(solved):
            settings["chain_count"] = con.chain_count
        if pole and not bent and not rolled and len(solved) == 2 and not IkReach.outplayed(owner, con):  # Blender's own solver, which is to bend it here again
            more["hinged"] = True
        more.update(self._rank_of(owner, con))
        made = self._emit(
            "transform",
            "ik",
            {"chain": joints, "channels": ["rotate", *(["scale"] if sized else [])]},  # sizes no solver of Maya's gives: keyed there, the solve's here
            sources,
            # A pole holds the plane the chain bends in, Maya's rotate plane handle; with
            # none it is the chain each app's own solver bends, its single chain handle
            # (RIG_GRAPH_SCHEMA 15.26). A pole angle that stands the chain off that plane
            # is the twist it is turned by.
            {"solver": "rotate_plane" if pole and not rolled else "single_chain", "twist": twist, **ref, **tip, **self._end_said(owner, *(["pole_name"] if pole else [])), **(kept if settings or more.get("hinged") and IkReach.bends(solved) else {}), **more},
            provenance,
        )
        if self._said(con):
            made["name"] = self._said(con)

    def _read_lone(self, owner: Any, con: Any, target_id: str, chain: Tuple[List[str], Dict[str, Any]], provenance: List[str], **more: Any) -> None:
        """One ``ik`` for the pose bone *owner* whose aim *con* a builder made to solve it by its
        goal's place and turn (``IkFold.lone``), as :meth:`_read_ik` says one: a handle
        whose own turn holds the plane, Maya's single chain."""
        turn, (joints, tip) = IkFold.lone(owner)[0], chain
        self._count(turn.type)
        self._spent.add((owner.id_data.name_full, owner.name, turn.name))
        provenance.append(f"{turn.type}:{owner.id_data.name}:{owner.name}.{turn.name}")
        params = {"solver": "single_chain", "twist": 0.0, "pole_ref": {"kind": "goal"}, **tip, **self._end_said(owner), **self._rank_of(owner, con), **more}
        made = self._emit("transform", "ik", {"chain": joints, "channels": ["rotate"]}, [{"id": target_id, "role": "goal"}], params, provenance)
        if self._said(con):
            made["name"] = self._said(con)

    def _bends_alone(self, owner: Any, con: Any) -> bool:
        """Whether the IK *con* on the pose bone *owner*, with a pole, bends its chain as Blender's
        own solver alone does (``IkReach.plain``), and no builder's fold stands it as Maya's. One that only
        waits for another bends nothing (``IkReach.outplayed``)."""
        fold = self._bent.get((owner.id_data.name_full, owner.name, con.name))
        return con.pole_target is not None and not fold and not IkReach.plain(owner, con) and not IkReach.outplayed(owner, con)

    def _read_reach(self, owner: Any, con: Any, target_id: str, provenance: List[str], said: str, free: Any = None) -> None:
        """One ``ik`` for the IK *con* on the pose bone *owner*, reaching for *target_id*, whose
        chain Blender's own solver alone bends so (:meth:`_bends_alone`): how it does, by its
        goal's distance (``bend``, schema 15.64), and the constraint by its own words. One some
        more than that distance bends is itself, named, its chain baked. *free*: the IK with no
        pole that takes the chain in turn with it (``IkReach.switched``), whose words go with its,
        in their order: the pole holds the chain by a weight, how much of it that is a switch."""
        solved = IkFold.solved(owner, con)
        joints = [self._ensure_bone(owner.id_data, held.bone) for held in solved]
        first, shares, pole = solved[0], {}, {"id": self._anchor_id(con.pole_target, con.pole_subtarget), "role": "pole"}
        share, driven = self._influence(owner, con, shares) if free is None else (repr(float(con.influence)), "")
        name, path = said or con.name, con.path_from_id("pole_angle")
        try:
            if free is None and self._driven_share(con) and not driven:
                raise ptk.RigRefusal("a driver takes a part of it by what no graph says")
            bend = IkReach.stated(owner, con, free)
            if not bend:
                raise ptk.RigRefusal("more than its goal's distance bends it")
            if free is not None:
                pole["weight"] = self._pole_weight(free, con, f"{joints[0]}/{self._spelled(name)}.{ptk.MaReach.POLED}", provenance)
            plug = _RigGraphNetworksInternal._share_plug(joints[0], "aim", ("rotate",))
            mixed = self._mixed(first, con, [(con, share)], shares, ("rotate",), True, plug, [driven])
            turned = self._number_at(owner.id_data, path, con.pole_angle, f"{joints[0]}/{self._spelled(name)}.{ptk.MaReach.DIAL}")
        except ptk.RigRefusal as error:
            self.notices.append(f"The IK {con.name} of {self._label(owner)} is taken as motion: {error}.")
            self._opaque(con.type, f"{self._label(owner)}.{con.name}", joints, [driven] if driven else [])
            return
        kept = self._kept_words(owner, con, solved)
        words = kept["constraints"][0]
        if free is not None:
            among = list(owner.constraints)
            kept["constraints"].insert(int(among.index(free) > among.index(con)), *self._kept_words(owner, free, solved)["constraints"])
        params: Dict[str, Any] = {"solver": "rotate_plane", "bend": bend, **mixed, **kept}
        if isinstance(turned, dict):
            words["settings"].pop("pole_angle", None)
            params["pole_angle"] = turned
        else:  # one that never changes is no more than the way the chain bends
            (x, z), angle = bend["up"], float(con.pole_angle)
            bend["up"] = [[a * math.cos(angle) + b * math.sin(angle) for a, b in zip(x, z)]]
        made = self._emit(
            "transform",
            "ik",
            {"chain": joints, "channels": ["rotate", *(["scale"] if "sizes" in bend else [])]},
            [{"id": target_id, "role": "goal"}, pole],
            params,
            provenance + ([driven] if driven else []),
        )
        if said:
            made["name"] = said

    def _pole_weight(self, free: Any, poled: Any, plug: str, provenance: List[str]) -> Any:
        """Whether its pole holds a chain two IKs take in turn, 1 or 0, as the graph states a
        number (:meth:`_told`, by *plug* where math says it): where *free*, which has none, is
        switched off. What drives either joins *provenance*. Of two that both work Blender solves
        by the first.

        Raises:
            RigRefusal: Neither works at some time, or no graph says when one does."""
        keyed = [self._switch(con) == "mute" and self._keyed(con.id_data, con.path_from_id("mute")) for con in (free, poled)]
        if all(keyed):
            if not ptk.RigGraph.switches(keyed[0]) or not ptk.RigGraph.shares([ptk.KeyCurve.from_dict(held["keys"]) for held in keyed]):
                raise ptk.RigRefusal("its two IKs are keyed to work otherwise than in turn")
            return keyed[0]
        said: Dict[str, Dict[str, Any]] = {}
        (alone, first), (holds, second) = (self._works(con, said) for con in (free, poled))
        if not ptk.RigExpr.is_mean([f"max({alone}, {holds})"], repr(1.0), repr(0.0)):
            raise ptk.RigRefusal("neither of its two IKs works at some time")
        among = RigUtils.constraints_beside(free)
        if among.find(free.name) < among.find(poled.name):
            holds = f"1.0 - ({alone})"
        provenance += [label for label in (first, second) if label]
        return self._told(self._by_flag(holds, said), said, plug, provenance)

    def _works(self, con: Any, said: Dict[str, Dict[str, Any]]) -> Tuple[str, str]:
        """``(expression, label)``: 1 where *con* works and 0 where it is switched off, as what
        keys or drives its switch (:meth:`_switch`) says, in the graph's grammar over *said* (:meth:`_driven`),
        and the provenance of the driver. A switch takes a number of 1 or more for on.

        Raises:
            RigRefusal: No graph says it."""
        switch = self._switch(con)
        path = con.path_from_id(switch)
        keyed = self._keyed_as(con.id_data, path, said)
        if keyed:
            return (keyed if switch == "enabled" else f"1.0 - {keyed}"), ""
        off, label = self._driven(con.id_data, path, "", said)
        if not label:
            raise ptk.RigRefusal("what switches it off is none of the graph's math")
        if switch == "enabled":
            return (off if ptk.RigExpr.counts(off) == ptk.RigExpr.TRUTH else f"select(({off}) >= 1.0, 1.0, 0.0)"), label
        if ptk.RigExpr.counts(off) == ptk.RigExpr.TRUTH:
            return ptk.RigExpr.reduce(f"1.0 - ({off})"), label
        return f"select(({off}) >= 1.0, 0.0, 1.0)", label

    def _by_flag(self, expr: str, said: Mapping[str, Mapping[str, Any]]) -> str:
        """*expr*, a test of one number that is a switch itself (:attr:`_flags`), as that switch
        or what it leaves: what a person wires, no math between."""
        names = ptk.RigExpr.names(expr)
        if len(names) != 1 or said[next(iter(names))].get("plug") not in self._flags:
            return expr
        (name,) = names
        off, on = (ptk.RigExpr.value(expr, {name: at}) for at in (0.0, 1.0))
        return ptk.RigExpr.reduce(f"{on - off!r} * {name} + {off!r}")

    def _kept_words(self, owner: Any, con: Any, solved: Sequence[Any]) -> Dict[str, Any]:
        """The IK *con* of the pose bone *owner* by its own words, its goal and its pole by their
        roles (``constraints``, :class:`StackProgram`), and the bone it is ``on`` where that is
        not the last of those it turns (*solved*). What takes a part of it, and when, is the
        record's own to say, as is what holds its plane where no node does (``pole_ref``); that it
        sizes them too is said though it is how one is made."""
        words = StackProgram.words(con, "", lambda obj, bone: "goal" if (obj, bone) == (con.target, con.subtarget) else "pole")
        own = ("influence", "at", "mute", *(["pole"] if IkFold.rolled(con) or self._pole_stand(con) is not None else []))
        kept: Dict[str, Any] = {"constraints": [{word: held for word, held in words.items() if word not in own}]}
        if IkReach.stretches(con, solved):
            kept["constraints"][0]["settings"]["use_stretch"] = True
        if owner != solved[-1]:
            kept["on"] = self._ensure_bone(owner.id_data, owner.bone)
        return kept

    def _read_spline_ik(self, owner: Any, con: Any, target_id: str, chain: Tuple[List[str], Dict[str, Any]], provenance: List[str], **more: Any) -> Optional[Dict[str, Any]]:
        """One ``spline_ik`` for the Spline IK *con* on the pose bone *owner*, laying *chain*
        (``(joints, tip)``, :meth:`_chain`) along *target_id*; *more* the params a mechanism
        says besides. One sized some way no word says is itself, named, its chain baked."""
        joints, tip = chain
        try:
            fitted = self._fitted(owner, con)
        except ptk.RigRefusal:
            self._opaque(con.type, f"{self._label(owner)}.{con.name}", joints)
            return None
        # It stands each bone of its chain where the one before ends and turns it, and sizes
        # it but where a mode passes the bone's own size through. One taken in part leaves
        # each bone's own place (but the first's) and size.
        whole = ["translate"] if "blend" not in more else []
        sized = ["scale"] if "BONE_ORIGINAL" not in (con.y_scale_mode, con.xz_scale_mode) else []
        made = self._emit(
            "transform",
            "spline_ik",
            {"chain": joints, "channels": [*whole, "rotate", *sized]},
            [{"id": target_id, "role": "curve"}],
            # Blender's Spline IK turns nothing: no roll, no twist.
            {
                "twist": {"distribution": "linear", "roll": 0.0, "start": 0.0, "end": 0.0},
                **self._off_curve(owner, con), **fitted, **tip, **self._end_said(owner), **({} if "blend" in more else self._laid_words(owner, con, fitted)), **self._rank_of(owner, con), **more,
            },  # fmt: skip
            provenance,
        )
        if self._said(con):
            made["name"] = self._said(con)
        return made

    def _laid_words(self, owner: Any, con: Any, fitted: Mapping[str, Any]) -> Dict[str, Any]:
        """The Spline IK *con* on the pose bone *owner* by its own app's words (``constraints``):
        each setting that is not what a record of its ``stretch`` (*fitted*) lands as, and in how
        many steps its curve is drawn where those are not as fine as another app's curve."""
        from blendertk.rig_utils.rig_graph_build import RigGraphBuilder

        solved = IkFold.solved(owner, con)
        lands = {"chain_count": len(solved), "use_chain_offset": con.use_chain_offset, **RigGraphBuilder._fit_modes(dict(fitted.get("stretch") or {}), [bone.bone.length for bone in solved])}
        settings = StackProgram.settings(con)
        settings.pop("joint_bindings", None)  # its own bones' lengths, as Blender reads them
        for name, value in lands.items():
            settings.pop(name, None)
            own = getattr(con, name)
            if own != value and not (isinstance(value, float) and abs(own - value) < 1e-6):
                settings[name] = own
        steps = self._stepped(con.target)
        return {"constraints": [{"type": con.type, **({"settings": settings} if settings else {}), **steps}]} if settings or steps else {}

    @staticmethod
    def _turns_up(aim: Any, turn: Any) -> bool:
        """Whether the Locked Track *turn* points the up axis of the Track To *aim* at an
        object: about the axis *aim* aims, with the axis it points up, as strongly."""
        return (
            aim.type == "TRACK_TO"
            and turn.type == "LOCKED_TRACK"
            and turn.target is not None
            and str(turn.lock_axis)[-1] == str(aim.track_axis)[-1]
            and str(turn.track_axis)[-1] == str(aim.up_axis)[-1]
            and abs(turn.influence - aim.influence) < 1e-9
        )

    @staticmethod
    def _holds_up(target: Any) -> Optional[Tuple[Any, Any]]:
        """``(turn, stand)``, the two constraints of a builder's up holder (``RigGraphBuilder.
        _up_holder``): a helper an aim's Track To reads the Z of, standing on the aim's target
        and turning as the up object does, or pointing at it. None for any other target."""
        if target is None or target.get("rig_graph") != _RigGraphNetworksInternal.HELPER:
            return None
        held = {con.type: con for con in target.constraints if not con.mute}
        if list(held) not in (["COPY_ROTATION", "COPY_LOCATION"], ["COPY_LOCATION", "DAMPED_TRACK"]) or any(con.target is None for con in held.values()):
            return None
        stand = held.pop("COPY_LOCATION")
        return next(iter(held.values())), stand

    @staticmethod
    def _pole_stand(con: Any) -> Optional[Tuple[Any, Any, Any]]:
        """``(the pole, the helper it stands off, the turn that one copies)`` where the pole
        of the IK *con* is a builder's stand for a direction (``RigGraphBuilder._pole_held``),
        else None: a node of its own. They are read with the IK (:meth:`_pole_ref`). What
        holds the helper before that turn only places it, as the chain's first bone is."""
        stands = IkFold.pole(con)[0] if con.type == "IK" else None
        start = RigRoot.above(stands) if stands is not None else None
        if start is None or stands.constraints or any(held.get("rig_graph") != _RigGraphNetworksInternal.HELPER for held in (stands, start)):
            return None
        held = [c for c in start.constraints if not c.mute]
        if not held or held[-1].type != "COPY_ROTATION" or held[-1].target is None:
            return None
        return stands, start, held[-1]

    def _pole_ref(self, owner: Any, con: Any, sources: List[Dict[str, Any]], provenance: List[str]) -> Dict[str, Any]:
        """``{"pole_ref": the direction}`` that holds the plane of the IK *con* on *owner* where
        its pole is a builder's stand for one (:meth:`_pole_stand`): from where the chain starts
        to the helper, each number as the helper's own location is keyed or driven, in the axes
        of what it turns with (which joins *sources*), else the world's, the turn it copies
        joining *provenance*. Empty for any other pole: a node of its own.

        Raises:
            RigRefusal: One that moves runs along no one of those axes.
        """
        stand = self._pole_stand(con)
        if stand is None:
            return {}
        stands, start, copy = stand
        self._count(copy.type)
        provenance.append(f"{copy.type}:{start.name}.{copy.name}")
        target, bone = self._unframed(copy.target, copy.subtarget)
        world = RigRoot.at_rest(target)  # one that is not is the group its handle hangs in
        space = RigUtils.world_of(target, bone)
        own = f"{self._ensure_bone(owner.id_data, owner.bone)}/{self._spelled(self._said(con) or con.name)}"
        anim = stands.animation_data
        moves = {fc.array_index for fc in (*Fcurves.get_fcurves([stands]), *(anim.drivers if anim else ())) if fc.data_path == "location" and not fc.mute}
        held = [{"at": at} if at in moves else float(v) for at, v in enumerate(stands.location)]
        said = [
            self._number_at(stands, "location", stands.location[value["at"]], f"{own}.poleVector{axis}", by, index=value["at"]) if isinstance(value, dict) else round(value * by, 6) + 0.0
            for axis, (value, by) in zip("XYZ", ptk.RigGraph.turned(held, space.to_3x3().inverted_safe() @ start.matrix_world.to_3x3()))
        ]
        if world:
            return {"pole_ref": {"kind": "axis", "vector": said}}
        sources.append({"id": self._anchor_id(target, bone), "role": "pole"})
        return {"pole_ref": {"kind": "object_axis", "role": "pole", "axis": said}}

    @classmethod
    def _aim_mean(cls, con: Any, target: Any) -> Optional[List[Any]]:
        """The Copy Locations of the helper the aim *con* tracks (*target*, past its up
        holder) where it is a builder's mean of the aim's targets (``RigGraphBuilder.
        _aim_point``): a helper under nothing whose every constraint copies a whole place
        in the world. None for any other target: one a person made is a node of its own."""
        if target is None or target.get("rig_graph") != _RigGraphNetworksInternal.HELPER or RigRoot.above(target) is not None:
            return None
        held = [c for c in target.constraints if not c.mute]
        copies = len(held) > 1 and all(
            c.type == "COPY_LOCATION" and c.target is not None and c.use_x and c.use_y and c.use_z
            and not c.use_offset and c.owner_space == c.target_space == "WORLD"
            for c in held
        )  # fmt: skip
        return held if copies else None

    def _strength(self, owner: Any, con: Any, own: str) -> Any:
        """How strongly the solve *con* on the pose bone *owner* acts, as :meth:`_told` says
        it: *own* is its id under the bone, whose ``ikBlend`` a driver's math sets. None
        where a driver says what the grammar cannot."""
        said: Dict[str, Dict[str, Any]] = {}
        share, label = self._influence(owner, con, said)
        if self._driven_share(con) and not label:
            return None
        labels = [label]
        for one in self._behind(owner, con) if con.type == "IK" else ():
            first, by = self._influence(owner, one, said)
            share, labels = ptk.RigExpr.reduce(f"select(({first}) == 0.0, {share}, 0.0)"), [*labels, by]
        return self._told(share, said, f"{own}.ikBlend", labels)

    @classmethod
    def _in_part(cls, con: Any) -> bool:
        """Whether *con* takes only part of what it solves: an influence short of all of
        it, or one a driver or a key sets, or whether it works at all."""
        return abs(con.influence - 1.0) > 1e-9 or cls._set_apart(con, "influence") or cls._set_apart(con, "mute")

    @classmethod
    def _driven_share(cls, con: Any) -> bool:
        """Whether a driver sets how strongly *con* acts: its influence, or whether it works at
        all (:meth:`_influence`)."""
        return any(cls._driver(con.id_data, con.path_from_id(name)) is not None for name in ("influence", cls._switch(con)))

    def _aimed_at(self, mean: Sequence[Any], provenance: List[str], owner: Any, own: str) -> List[Dict[str, Any]]:
        """The aim's targets a builder's mean helper stands among (*mean*, its Copy
        Locations, :meth:`_aim_mean`), each weighted as the stack's shares say
        (``ptk.RigExpr.weights``); each copy joins *provenance*. *own* is the aim's id
        under *owner*, what it turns (:meth:`_weighed`)."""
        said: Dict[str, Dict[str, Any]] = {}
        influences = []
        for part in mean:
            self._count(part.type)
            provenance.append(f"{part.type}:{part.id_data.name}.{part.name}")
            influence, driven = self._influence(part.id_data, part, said)
            influences.append(influence)
            provenance.extend([driven] if driven else [])
        return [
            {"id": self._anchor_id(part.target, part.subtarget), "role": "target", "weight": self._told(weight, said, f"{own}.w{index}", provenance)}
            for index, (part, weight) in enumerate(zip(mean, ptk.RigExpr.weights(influences)))
        ]

    def _aimed_by(self, shape: Dict[str, Any], weight: Any) -> Dict[str, Any]:
        """The source of an aim that goes by *shape* (``_MatrixTree.faced``): of a mesh how it has
        its normals, but as one usually does."""
        words = {word: shape[word] for word, (_name, _kind, usual) in FACES.items() if shape.get(word, usual) != usual}
        return {"id": self._anchor_id(shape["shape"], ""), "role": shape["role"], "weight": weight, **words}

    def _aimed_mean(self, con: Any) -> Optional[Any]:
        """The builder's mean helper the unmuted aim *con* tracks, past its up holder
        (:meth:`_aim_mean`); None where it tracks none."""
        target = self._faced_at(con)
        if target is None and (con.type not in self._AIM_TYPES or con.mute):
            return None
        target = target or getattr(con, "target", None)
        held = self._holds_up(target) if con.type == "TRACK_TO" and con.use_target_z else None
        if held is not None:
            target = held[1].target
        return target if self._aim_mean(con, target) is not None else None

    def _aim_up(self, con: Any, held: Optional[Tuple[Any, Any]], turn: Any, sources: List[Dict[str, Any]], params: Dict[str, Any]) -> Dict[str, Any]:
        """The up reference of the Track To *con*, each as ``RigGraphBuilder._build_aim``
        makes it: an up object's axis where *con* reads the Z of an up holder (*held*) that
        turns as it does; an up object where that holder points its Z at it, or the Locked
        Track *turn* the up axis (its axis, signed, the up axis); else the Z of the space *con*
        works in: the world's where it names none, whose Y the up axis takes where the aim lies
        along that (``along``). An up object joins *sources*."""
        if held is not None:
            turned = held[0]
            if turned.type == "DAMPED_TRACK":
                if turned.track_axis == "TRACK_NEGATIVE_Z":
                    params["up_axis"] = [-v + 0.0 for v in params["up_axis"]]
                return self._up_said(turned, sources)
            sources.append({"id": self._anchor_id(turned.target, turned.subtarget), "role": "up"})
            axis = turned.id_data.matrix_basis.to_3x3().col[2].normalized()
            return {"kind": "object_axis", "role": "up", "axis": self._way_of(turned.target, turned.subtarget, -axis if self._turned_over(turned.target) else axis)}
        if con.use_target_z:  # its target's own Z
            sources.append({"id": self._anchor_id(con.target, con.subtarget), "role": "up"})
            return {"kind": "object_axis", "role": "up", "axis": [0.0, 0.0, 1.0]}
        if turn is not None:
            params["up_axis"] = self._AXIS[str(turn.track_axis).replace("TRACK_", "")]
            return self._up_said(turn, sources)
        space = con.space_object if con.owner_space == "CUSTOM" and con.target_space == "CUSTOM" else None
        if space is None:
            return {"kind": "axis", "vector": [0.0, 0.0, 1.0], "along": [0.0, 1.0, 0.0]}
        frame = space.matrix_world
        if con.space_subtarget and getattr(space, "pose", None) is not None and con.space_subtarget in space.pose.bones:
            frame = frame @ space.pose.bones[con.space_subtarget].matrix
        return {"kind": "axis", "vector": self._rounded(frame.to_3x3().col[2].normalized())}

    def _up_said(self, turn: Any, sources: List[Dict[str, Any]]) -> Dict[str, Any]:
        """The ``up_ref`` of what the constraint *turn* points an up at: a still place, or an
        object, which joins *sources*."""
        still = self._still_point(turn.target)
        if still is None:
            sources.append({"id": self._anchor_id(turn.target, turn.subtarget), "role": "up"})
        return still or {"kind": "object", "role": "up"}

    @classmethod
    def rides_over(cls, owner: Any, con: Any) -> bool:
        """Whether *con* takes *owner* past what it holds of its own by a matrix over it, a Maya
        node's offset parent matrix, which its limits come before: a path (:meth:`_rides_path`), a
        matrix tree (:meth:`_matrix_read`), a Child Of (:meth:`_rides_whole`) or an Armature
        (:meth:`_rides_sum`)."""
        tree = cls._is_matrix(con) and con.mix_mode == "BEFORE_FULL" and RigUtils.in_own_space(owner, con)
        return tree or any(rides(owner, con) for rides in (cls._rides_path, cls._rides_whole, cls._rides_sum))

    @classmethod
    def _moves_alone(cls, owner: Any, con: Any) -> bool:
        """Whether *con* is all that moves *owner* (``RigUtils.rig_constraints``), its limits aside:
        whether those are its own says ``RigUtils.is_own_limit``, by where they come."""
        return [other for other in RigUtils.rig_constraints(owner) if other.type not in RigUtils.LIMITS.values() and not cls._is_idle(owner, other)] == [con]

    @classmethod
    def _rides_whole(cls, owner: Any, con: Any) -> bool:
        """Whether *con* is a Child Of that puts its target, all of it, in the stead of what
        *owner* hangs under, its own channels beneath, as a matrix on a Maya node's offset
        parent matrix does: read in the owner's own space, or for a root object, which hangs
        in the world, in that, nothing else over it."""
        if con.type != "CHILD_OF" or con.target is None or con.target_space != "WORLD" or con.set_inverse_pending or cls._in_part(con) or RigUtils.joined(owner):
            return False
        if not all(getattr(con, f"use_{what}_{axis}") for what in ("location", "rotation", "scale") for axis in "xyz"):
            return False
        if RigUtils.own_space(owner) != "WORLD":
            return RigUtils.in_own_space(owner, con)
        return RigRoot.in_world(con) and cls._moves_alone(owner, con)

    def _above_id(self, owner: Any) -> Optional[str]:
        """The id of what *owner* hangs under in its file: a pose bone's parent bone, else its
        armature; none under a root that stands for the world (``RigRoot.at_rest``)."""
        if getattr(owner, "bone", None) is not None:
            return self._anchor_id(owner.id_data, owner.parent.name if owner.parent else "")
        if owner.parent is None or RigRoot.at_rest(owner.parent):
            return None
        return self._anchor_id(*RigUtils.hangs_on(owner))

    def _placed(self, owner: Any, con: Any, owner_id: str, provenance: List[str], said: str) -> bool:
        """A Child Of whole in its owner's parent's stead (``RigGraphBuilder``'s form of a
        node a matrix places there, :meth:`_rides_whole`): ``K * X * inverse(parent)`` on the
        owner's offset parent matrix, ``K * X`` for a root's, K the offset its inverse holds,
        over the owner's own channels. Whether it was."""
        from mathutils import Matrix

        if not self._rides_whole(owner, con):
            return False
        above = self._above_id(owner)
        rides, top = self._anchor_id(con.target, con.subtarget), RigUtils.own_space(owner) == "WORLD"
        if not rides or not above and not top:
            return False
        # Its world is X @ inverse @ channels, and by its own channels it stands at
        # parent @ rest @ channels: K is what takes the one to the other.
        turned = NodeUtils.joint_frame(con.target.data.bones[con.subtarget]) if con.subtarget else Matrix.Identity(4)
        # A top's count from the file's world, or its root, which its nodes state theirs in.
        held = self._constant(turned @ con.inverse_matrix @ (Matrix(self.world.matrix) if top else self._rest_under(owner)))
        expr = "a * inverse(b)" if above else "a"
        params = {"expr": f"k0 * {expr}", "constants": [held]} if held else {"expr": expr}
        sources = [{"id": rides, "role": "a"}, *([{"id": above, "role": "b"}] if above else [])]
        record = self._emit("transform", "matrix", {"id": owner_id, "channels": ["offset_parent"]}, sources, params, provenance)
        if said:
            record["name"] = said
        return True

    @classmethod
    def _rides_sum(cls, owner: Any, con: Any) -> bool:
        """Whether *con* is an Armature that moves *owner* whole, by the weighted sum of how far
        its targets' bones stand from their rests, as matrices added on a Maya node's offset
        parent matrix do: nothing else moves its owner, and it is set to mix them no other way
        (by their volume, or their reach), nor by the bend of one."""
        if con.type != "ARMATURE" or cls._in_part(con) or RigUtils.joined(owner) or StackProgram.settings(con) or not cls._moves_alone(owner, con):
            return False
        held = [(each.target, each.subtarget) for each in con.targets]
        if not held or any(obj is None or obj.type != "ARMATURE" or name not in obj.pose.bones for obj, name in held):
            return False
        bones = [obj.data.bones[name] for obj, name in held]
        return not any(bone.bbone_segments > 1 or bone.use_envelope_multiply for bone in bones)

    def _summed_on(self, owner: Any, con: Any, owner_id: str, provenance: List[str], said: str) -> bool:
        """The Armature *con* of *owner* (:meth:`_rides_sum`), the parent switch of Blender's rigs,
        on its owner's offset parent matrix, its own channels beneath: ``P * M * inverse(P)``, P
        what it hangs under and M the sum of what its targets move, ``inverse(armature) * K * bone``
        each, K its rest undone, by their weights, times what makes that their mean, and nothing
        where they are none (``ptk.RigExpr.mean_by``). An armature all of them are of is told once
        beside the sum. Whether it was: not where a weight is driven, or two keyed, in a way no
        node of Maya's computes.

        A matrix over a ``blend`` of the targets (Maya's parent constraint), which a switch of
        whole weights plays alike: a mean of matrices is what Blender takes, sizes and all, where
        the constraint takes one of turns; the owner's own keys stay beneath it; and it is no
        node of the outliner."""
        above = self._above_id(owner)
        read: Dict[str, Dict[str, Any]] = {}
        try:
            weights, by, rest = self._weights_of(owner, con, read, provenance)
        except ptk.RigRefusal:
            return False
        # What a matrix's sources are called: k names a constant.
        letters = itertools.chain("abcdefghijlmnopqrstuvwxyz", (f"v{at}" for at in itertools.count(25)))
        called = {name: next(letters) for name in read}
        *weights, by, rest = (ptk.RigExpr.inlined(weight, called) for weight in (*weights, by, rest))
        roles: Dict[str, str] = {}
        constants: List[List[float]] = []

        def node(node_id: str) -> str:
            if node_id not in roles:
                roles[node_id] = next(letters)
            return roles[node_id]

        def held(matrix: List[float]) -> str:
            constants.append(matrix)
            return f"k{len(constants) - 1}"

        def under(arm: Any) -> List[str]:  # P * inverse(armature): nothing where the one is the other
            arm_id = self._anchor_id(arm)
            return [] if arm_id == above else [*([node(above)] if above else []), f"inverse({node(arm_id)})"]

        one = next(iter({each.target for each in con.targets})) if len({each.target for each in con.targets}) == 1 else None
        parts = []
        for each in con.targets:
            rides = each.target.data.bones[each.subtarget]
            undone = self._constant(NodeUtils.joint_frame(rides) @ rides.matrix_local.inverted())
            moved = [*([held(undone)] if undone else []), node(self._anchor_id(each.target, each.subtarget))]
            parts.append((" * ".join(moved if one else [*under(each.target), *moved]), weights[len(parts)]))
        if ptk.RigMatrix.number(by) != 1.0:
            parts = [(ptk.RigMatrix.sum(parts), by)]
        if ptk.RigMatrix.number(rest) != 0.0:
            whole = self._anchor_id(one) if one else above
            parts.append((node(whole) if whole else held([float(row == column) for row in range(4) for column in range(4)]), rest))
        expr = " * ".join([*(under(one) if one else []), ptk.RigMatrix.sum(parts), *([f"inverse({node(above)})"] if above else [])])
        sources = [{"id": node_id, "role": role} for node_id, role in roles.items()]
        sources += [dict(source, role=called[name]) for name, source in read.items()]
        made = self._emit("transform", "matrix", {"id": owner_id, "channels": ["offset_parent"]}, sources, {"expr": expr, **({"constants": constants} if constants else {})}, provenance)
        if said:
            made["name"] = said
        return True

    def _weights_of(self, owner: Any, con: Any, read: Dict[str, Dict[str, Any]], provenance: List[str]) -> Tuple[List[str], str, str]:
        """``(weights, by, rest)`` of the targets of the Armature *con*, in the graph's grammar
        over *read*, which gains what drives or keys them (``ptk.RigExpr.mean_by``).

        Raises:
            RigRefusal: No node of Maya's computes one, or keys set them otherwise than two
                of which each is what the other leaves."""
        weights, keyed = [], []
        for at, each in enumerate(con.targets):
            path = f"{con.path_from_id()}.targets[{at}].weight"
            keys = None if self._driver(con.id_data, path) else self._keyed(con.id_data, path)
            if keys is not None:
                name = next(name for name in (f"keys{at}" for at in itertools.count()) if name not in read)
                read[name] = {"weight": keys}
                keyed.append(name)
                weights.append(name)
                continue
            weight, label = self._driven(con.id_data, path, repr(float(each.weight)), read)
            if not label and self._driver(con.id_data, path):
                raise ptk.RigRefusal("no node of Maya's computes what drives a weight of it")
            provenance += [label] if label else []
            weights.append(self._as_held(weight, read) if label else weight)
        if keyed:
            if keyed != weights or not ptk.RigGraph.shares([ptk.KeyCurve.from_dict(read[name]["weight"]["keys"]) for name in keyed]):
                raise ptk.RigRefusal("its weights are keyed otherwise than two of which each is what the other leaves")
            return weights, repr(1.0), repr(0.0)
        return (weights, *ptk.RigExpr.mean_by(weights))

    def _influence(self, owner: Any, con: Any, said: Dict[str, Dict[str, Any]], alone: Sequence[str] = ()) -> Tuple[str, str]:
        """``(influence, label)``: what *con*'s influence is in the graph's grammar, and the
        provenance of the driver it is read from (empty where none drives it). A driver's
        variables join *said* (``{variable: source}``, one plug one variable across the
        stack); one the grammar cannot say, or that remaps, leaves its value, the driver
        read as itself. A builder's bend of a turned mean (a measured turn ``d`` picking
        it) is read as the mean it bends. One keyed in time is its own variable, its
        keys (``RigGraph.is_keyed``). *alone*: the channels *con* holds as one constraint of
        Maya's, whose weights may let go of them. One switched off as the scene plays (its
        ``mute``) is as strong as it is set while it works: that strength times whether it
        does, one share whatever keys or drives the two (:attr:`_shared`), but two drivers,
        which no one label names."""
        holder = con.id_data  # an empty at *owner*'s origin, where that holds it (:meth:`_holding`)
        path = con.path_from_id("influence")
        if self._set_apart(con, "mute"):
            driven = self._driver(holder, path) is not None
            try:
                if driven and self._driver(holder, con.path_from_id(self._switch(con))) is not None:
                    raise ptk.RigRefusal("a driver sets how strong it is, and another whether it works")
                works, label = self._works(con, said)
                read = self._read_as(holder, path, said)
                share, by = read or (self._driven(holder, path, "", said) if driven else (self._keyed_as(holder, path, said) or repr(float(con.influence)), ""))
                if not share:
                    raise ptk.RigRefusal("how strong it is is none of the graph's math")
            except ptk.RigRefusal:
                return repr(float(con.influence)), ""
            share = ptk.RigExpr.reduce(f"({self._as_held(share, said) if by and not read else share}) * ({self._by_flag(works, said)})")
            self._shared.add(share)
            return share, label or by
        read = self._read_as(holder, path, said)
        if read:
            return read
        keyed = "" if self._driver(holder, path) is not None else self._keyed_as(holder, path, said)
        if keyed:
            return keyed, ""
        share, label = self._driven(holder, path, repr(float(con.influence)), said)
        if label and alone and RigUtils.on_or_off(con) and not RigUtils.own_keys(owner, alone):
            # Whole wherever its weights are above nothing: what lets go there is the weight
            # itself (:meth:`_alone`), and what it leaves, the rest.
            test = ast.parse(share, mode="eval").body
            if isinstance(test, ast.Compare):
                self._lets_go[holder.name_full, path] = ast.unparse(test.left)
                return repr(1.0), label
        return self._as_held(share, said) if label else share, label

    def _setting_said(self, con: Any, name: str, at: Optional[int], plug: str, moving: Collection[str], provenance: List[str]) -> Any:
        """The number *name* of *con* (of a vector, the one at *at*) as a source's ``weight`` says one,
        *plug* its own: ``None`` where nothing of what *moving* names (``RigUtils.settings_that_move``)
        is it, and no driver reads it. A length is told in meters, as the settings that stand are.

        Raises:
            RigRefusal: A driver sets it that is none of the graph's math."""
        holder, path, said = con.id_data, con.path_from_id(name), {}
        read = self._read_as(holder, path, said) if at is None else None
        if read is None and not any(one.partition("[")[0] == name for one in moving):
            return None
        by = StackProgram.metres(con, name)
        keyed = self._keyed(holder, path, at) if read is None else None
        if keyed is not None:
            return keyed if by == 1.0 else {"keys": ptk.KeyCurve.from_dict(keyed["keys"]).with_values_mapped(by, 0.0).to_dict()}
        share, label = read or self._driven(holder, path, "", said, at)
        if not share:
            if self._driver(holder, path, at) is None:
                return None  # another number of its vector
            raise ptk.RigRefusal(f"what sets its {name} is none of the graph's math")
        provenance += [label] if label else []
        share = share if read else WholeNumbers.stated(WholeNumbers.kind(con, name), share, {})
        return self._told(share if by == 1.0 else f"({share}) * {by!r}", said, plug, [label])

    def _fold_numbers(self, objects: Sequence[Any]) -> None:
        """Give each number of a constraint that a driver reads (``SettingPlugs.numbers_read``) a plug of
        the node its constraint moves, which what the constraint does and that driver then both read."""
        self._unnamed = dict.fromkeys(held for held in SettingPlugs.numbers_read(objects) if not self._limit_plugs(*held))
        for block, path in list(self._unnamed):
            self._number_plug(block, path)

    def _number_plug(self, block: Any, path: str) -> Optional[str]:
        """The plug the number of a constraint at *path* of *block* is (:attr:`_influences`), named now
        where it is not yet: what sets it is that plug's, a driver as the record of what it works out.
        ``None`` where no driver reads it, for an influence that lets a constraint go
        (``RigUtils.on_or_off``), and where the graph has no word for its own driver."""
        key, found = (block.name_full, path), SettingPlugs.at(block, path)
        if (block, path) not in self._unnamed:
            return self._influences.get(key, (None,))[0]
        del self._unnamed[block, path]
        if found is None or block.get("rig_graph") or found[2] == "influence" and RigUtils.on_or_off(found[1]):
            return None
        owner, con, setting = found
        now = float(getattr(con, setting))
        node_id = self._ensure_node(NodeUtils.turned_for(block)) if owner == block else self._ensure_bone(block, owner.bone)
        named = ptk.UsdLayers.spelled(f"{con.name}_{setting}")  # as a property of a person's is sent
        plug = next(said for said in (f"{node_id}.{named}{at or ''}" for at in itertools.count()) if said not in self._named and owner.get(said.rpartition(".")[2]) is None)
        self._named.add(plug)
        if self._driver(block, path) is None:
            self._influences[key] = plug, ""
            self._numbers[plug] = self._keyed(block, path) or now, now
            return plug
        said: Dict[str, Dict[str, Any]] = {}
        share, label = self._driven(block, path, "", said)
        if not share:
            return None
        share = self._as_held(share, said) if setting == "influence" else WholeNumbers.stated(WholeNumbers.kind(con, setting), share, {})
        told = self._told(share, said, plug, [label])
        if not ptk.RigGraph.is_plug(told):
            self._numbers[plug] = told, now
        self._influences[key] = told["plug"] if ptk.RigGraph.is_plug(told) else plug, label
        return self._influences[key][0]

    def _read_as(self, holder: Any, path: str, said: Dict[str, Dict[str, Any]]) -> Optional[Tuple[str, str]]:
        """``(the variable of *said* that is the plug of the constraint's number at *path* of *holder*,
        the provenance of its driver)`` where a driver reads that one too; else ``None``."""
        plug, label = self._influences.get((holder.name_full, path), ("", ""))
        if not plug:
            return None
        name = next((name for name, source in said.items() if source == {"plug": plug}), None)
        if name is None:
            called = path.rpartition(".")[2]
            name = next(name for name in (f"{called}{at}" for at in itertools.count()) if name not in said)
            said[name] = {"plug": plug}
        return name, label

    def _as_held(self, share: str, said: Mapping[str, Mapping[str, Any]]) -> str:
        """*share*, over *said*, what a driver gives a number Blender keeps from none to all (an
        influence, a target's weight), as Blender holds it: kept there, where it goes past that
        (``RigUtils.goes_past``)."""
        reads = {name: said[name] for name in ptk.RigExpr.names(share)}
        read = {name: self._read_at[source["plug"]] for name, source in reads.items() if source.get("plug") in self._read_at}
        curves = {name: ptk.KeyCurve.from_dict(source["keys"]) for name, source in reads.items() if "keys" in source}
        return ptk.RigExpr.reduce(f"clamp({share}, 0.0, 1.0)") if RigUtils.goes_past(share, read, curves) else share

    def _keyed_as(self, holder: Any, path: str, said: Dict[str, Dict[str, Any]]) -> str:
        """The variable of *said* that holds the keys of the data *path* of *holder*, taken in and
        called as what they key is; ``""`` where none are."""
        keyed = self._keyed(holder, path)
        if keyed is None:
            return ""
        name = next(name for name in (f"{path.rpartition('.')[2]}{at}" for at in itertools.count()) if name not in said)
        said[name] = keyed
        return name

    @staticmethod
    def _bent_to_mean(con: Any) -> bool:
        """Whether a driver bends *con*'s influence by how far the two turns it mixes stand
        apart, to land where their mean does (``RigGraphBuilder._weight_driver``)."""
        anim, path = getattr(con.id_data, "animation_data", None), con.path_from_id("influence")
        return any(var.type == "ROTATION_DIFF" for fc in (anim.drivers if anim else ()) if fc.data_path == path for var in fc.driver.variables)

    @classmethod
    def _over(cls, con: Any, again: Any) -> bool:
        """Whether *again* copies what *con* does, off the same thing, whole and for some of
        its axes alone: those *con* takes in part, taken whole."""
        alike = again.type == cls._taken_as(con) and again.target == con.target and again.subtarget == con.subtarget
        axes = [getattr(again, f"use_{axis}", True) for axis in "xyz"]
        return alike and again.type in _RigGraphNetworksInternal._COPIED and abs(again.influence - 1.0) < 1e-9 and any(axes) and not all(axes)

    def _mixed(
        self, owner: Any, first: Any, parts: Sequence[Tuple[Any, Any]], said: Dict[str, Dict[str, Any]], channels: Sequence[str], replaces: bool,
        plug: str, provenance: Sequence[str], skip: Mapping[str, Sequence[str]] = MappingProxyType({}),
    ) -> Dict[str, Any]:  # fmt: skip
        """How *owner* takes the constraints *parts* (each with its influence, in the graph's
        grammar over *said*, or that of each channel it gives), one Maya constraint of *channels* whose first
        is *first*, over what it holds of its own: how much of each axis (:meth:`_shares_of`) and what goes with it
        (``RigGraph.MIXING``); nothing where they are all it holds. Those that add to its own (:meth:`_adds`) say where
        it stands with nothing of either (``blend_adds``). *replaces*: they leave nothing of its own, so
        keys on it under them are said with all of it taken. A share worked out of plugs is
        *plug*, what the node holds it by (``RigGraphBuilder._share_plug``), driven by the
        record of what it computes; a second is the constraint's own, numbered.

        Raises:
            RigRefusal: No one share or key curve says how much of an axis, or it is a size, which
                nothing of Maya's mixes with a node's own."""
        from mathutils import Matrix

        adds = {self._adds(con) for con, _share in parts}
        if len(adds) > 1:
            raise ptk.RigRefusal("one part added to its own, and another mixed with it")
        shares = self._shares_of(owner, parts, channels, skip)
        shows, keyed = any(share not in (None, 1.0) for row in shares.values() for share in row), RigUtils.own_keys(owner, channels, skip)
        if adds == {False}:
            if not shows and not (keyed and replaces):
                return {}
            # Maya mixes no size: of a whole place its parent constraint is mixed, over which a scale constraint stands.
            if keyed and not replaces or "scale" in channels and (shows or RigUtils.own_keys(owner, ("scale",), skip)):
                raise ptk.RigRefusal("parts taken over a motion they carry on, or of a size")
        told: Dict[Any, Any] = {None: None, 1.0: 1.0}
        for share in (ptk.RigGraph.taking(shares)["blend"], *itertools.chain(*shares.values())):
            if share not in told:
                own = self._weighing.get(said.get(share, {}).get("plug"))  # the constraint's own
                own = own if own and (adds == {True} or f".{_RigGraphNetworksInternal._TAKEN}" in own[1]) else None
                at = len(told) - 1
                beside = f"{ptk.RigGraph.split_plug(plug)[0]}/{self._spelled(self._unnumbered(first))}.{_RigGraphNetworksInternal._TAKEN}{at}"
                told[share] = self._own_weight(*own) if own else self._told(share, said, plug if at == 1 else beside, provenance)
        out = ptk.RigGraph.taking({channel: [told[share] for share in row] for channel, row in shares.items()})
        if adds == {True}:
            space = RigRoot.above(RigUtils.angles_copied(parts[0][0]).target)  # the stand hangs where its owner's channels count from
            none = {"translate": [0.0] * 3, "rotate": [0.0] * 3, **self._stated(self._ended(owner, Matrix.Identity(4) if space is None else self._stands_in(space)))}
            out["blend_adds"] = {} if "scale" in channels else none  # a size is multiplied, wherever it stands
            euler = any(share not in (None, 1.0) for share in shares.get("rotate", ()))
        else:
            called = {self._unnumbered(first), *ptk.MaEval.AIMS.values(), _RigGraphNetworksInternal._maya_kind("blend", channels)}
            turns = {of for name, of in self.weighs(self._twin_of(owner) or owner).items() if name.endswith(f".{_RigGraphNetworksInternal._TURNS}")}
            euler = "rotate" in channels and (called & turns or any(con.type != "COPY_ROTATION" and self._taken_as(con) == "COPY_ROTATION" or RigUtils.angles_copied(con) != con for con, _share in parts))
        return {**out, **({"blend_interp": "euler"} if euler else {})}

    def _shares_of(self, owner: Any, parts: Sequence[Tuple[Any, Any]], channels: Sequence[str], skip: Mapping[str, Sequence[str]]) -> Dict[str, List[Any]]:
        """``{channel: how much of each axis *owner* takes}`` of *channels* by the constraints *parts*
        (:meth:`_mixed`), as math or all of it (1.0), ``None`` of one it is left (*skip*): an axis copied
        again whole is so.

        Raises:
            RigRefusal: Two of them give one axis a part each."""
        shares: Dict[str, List[Any]] = {channel: [None] * 3 for channel in channels}
        for con, share in parts:
            family = self._COPIED.get(self._taken_as(con))
            left = self._skipped(owner, con) if family and not isinstance(share, dict) else ()
            said = share if isinstance(share, dict) else {axis: share for axis in "xyz" if axis not in left}
            said = {axis: ptk.RigExpr.reduce(text) for axis, text in said.items()}
            said = {axis: 1.0 if text == repr(1.0) else text for axis, text in said.items()}
            for row in (row for channel, row in shares.items() if family in (None, channel)):
                for at, axis in enumerate("xyz"):
                    if axis in said and row[at] not in (None, said[axis]) and said[axis] != 1.0:
                        raise ptk.RigRefusal("two parts of one axis, by a share each")
                    row[at] = said.get(axis, row[at])
        return {channel: [None if axis in (skip.get(channel) or ()) else share for axis, share in zip("xyz", row)] for channel, row in shares.items()}

    @staticmethod
    def _keyed(holder: Any, path: str, index: Optional[int] = None) -> Optional[Dict[str, Any]]:
        """What keys the data *path* of *holder* (of a vector, the number at *index*), as the
        graph states a number keyed in time (``RigGraph.is_keyed``); None where nothing does."""
        held = [fc for fc in Fcurves.get_fcurves([holder]) if fc.data_path == path and index in (None, fc.array_index) and not fc.mute]
        curves = Fcurves.get_key_curves(held) or [line for line in map(_RigGraphExtractorInternal._line, held) if line is not None]
        return {"keys": curves[0].to_dict()} if curves else None

    @staticmethod
    def _line(fc: Any) -> Any:
        """The straight line a generator alone draws of *fc*, which has no key (Blender's *Animate
        Path* makes one), as keys where it is 0 and where it is 100, going on past both; None for
        any other."""
        drawn = [modifier for modifier in fc.modifiers if not modifier.mute]
        if len(fc.keyframe_points) or len(drawn) != 1 or drawn[0].type != "GENERATOR" or drawn[0].mode != "POLYNOMIAL" or drawn[0].use_restricted_range or drawn[0].use_influence:
            return None
        plus, by, *more = drawn[0].coefficients
        if not by or any(more):
            return None
        keys = sorted((round((value - plus) / by, 6), value) for value in (0.0, 100.0))
        return ptk.KeyCurve([ptk.CurveKey(time, value, interpolation="linear") for time, value in keys], pre_infinity="linear", post_infinity="linear")

    @classmethod
    def weighs(cls, held: Any) -> Dict[str, str]:
        """``{property: constraint}``: each property of *held*, an object or a pose bone,
        that holds a number of a constraint moving it, called by its name or its kind
        (``RigGraphBuilder._own_name``): a weight (``<constraint>.<target>W<index>``), where
        along a path it stands and how it turns there (``ptk.MaEval.DIALS``), how its turn is
        mixed or how much of it is added to or taken (``_take``), that it wanders over what it is laid on (``_build_surface``), or
        an end of a limit (``SettingPlugs.beside``):
        the constraint's to say, no attribute a person gave. And ``""`` for each that holds the keys
        of a number a driver of its own reads (``RigGraphBuilder._keyed_beside``)."""
        moving = list(getattr(held, "constraints", ()))
        for con in list(moving):  # what turns an object may be on its twin
            twin = getattr(con, "target", None)
            if twin is not None and cls._twin_of(twin) == held:
                moving += twin.constraints
        made = _RigGraphNetworksInternal
        marks = "|".join((made._TURNS, made._WALKS, rf"(?:{made._ADDED}|{made._TAKEN})\d*", made._WAY, cls.OFFSET_NUMBER, *itertools.chain(*ptk.MaEval.DIALS.values())))
        found = ((name, re.match(rf"(.+)\.(?:(?:.*W|w)\d+|{marks})$", name)) for name in held.keys())
        said = {name: match.group(1) for name, match in found if match}

        def names() -> Set[str]:
            own = {name for con in moving for name in (con.name, CoreUtils.strip_dup_suffix(con.name))}
            return own | {*made._KINDS.values(), *made._MADE.values(), *ptk.MaEval.AIMS.values(), made._maya_kind("blend")} if moving else own

        if not names().issuperset(said.values()):  # or on what turns for it, which the whole file is searched for
            moving += getattr(NodeUtils.turners().get(held), "constraints", ())
        held_by = names()
        beside = {name: "" for name in held.keys() if name.endswith(f".{made._BESIDE}")}
        beside.update((name, con.name) for con in moving for name in (SettingPlugs.beside(con, bound) for bound in RigUtils.BOUNDS) if name in held)
        return {**{name: of for name, of in said.items() if of in held_by}, **beside}

    def _own_weight(self, owner: Any, name: str) -> Any:
        """The number the property *name* of *owner* holds (:meth:`weighs`): the plug of the
        constraint's own, which a driver plays, or keys, or nothing (:meth:`_say_numbers`)."""
        owner = self._twin_of(owner) or owner
        held, path = owner.id_data, f'{"" if owner == owner.id_data else owner.path_from_id()}["{name}"]'
        anim, plug = held.animation_data, self._plug_at(held, path, None)
        if not any(fc.data_path == path and not fc.mute for fc in (anim.drivers if anim else ())):
            keyed, by = self._keyed(held, path), self._held_at.get((held.as_pointer(), path, 0), (None, "", 1.0, 0.0))[2]
            if keyed is not None and by != 1.0:
                keyed = {"keys": ptk.KeyCurve.from_dict(keyed["keys"]).with_values_mapped(by, 0.0).to_dict()}
            self._numbers.setdefault(plug, (keyed or float(owner[name]) * by, float(owner[name]) * by))
        return {"plug": plug}

    def _say_numbers(self) -> None:
        """Say each number of a constraint's own that no driver sets (:attr:`_numbers`) on its node
        (``RigGraph.held``), or where the one record that reads it does (``RigGraph.tell_lone``).
        An influence that something else reads is the number its constraint has for it
        (:attr:`_homed`); one no record takes as it is, an attribute of what that moves."""
        homed, targets = list(self._homed.values()), {record["target"] for record in self._records if isinstance(record["target"], str)}
        homes = {plug: home for plug, home in self._homed.items() if home not in targets and homed.count(home) == 1}

        def walk(held: Any) -> None:
            for at, value in list(held.items() if isinstance(held, dict) else enumerate(held)):
                if at in ("plug", "target") and isinstance(value, str) and value in homes:
                    held[at] = homes[value]
                elif isinstance(value, (dict, list)):
                    walk(value)

        walk(self._records if homes else [])
        for plug, (value, now) in list(self._numbers.items()):
            node_id, attr = ptk.RigGraph.split_plug(homes.get(plug, plug))
            entry = {"type": "double", "keyable": True, "value": now, **(value if ptk.RigGraph.is_keyed(value) else {})}
            self._nodes[self._own_node(node_id)].setdefault("attrs", {})[attr] = entry
        ptk.RigGraph.tell_lone(self._nodes, self._records, [homes.get(plug, plug) for plug in self._numbers])

    def _alone(self, owner: Any, con: Any, kind: str, said: Dict[str, Dict[str, Any]], own: str, provenance: List[str]) -> Any:
        """The weight of the one target of *con* on *owner*, which moves nothing by itself:
        the one kept of it there (:meth:`weighs`), by its name or its *kind*, what lets go of
        it at nothing (:meth:`_influence`; the rest as :meth:`_told` takes it), else all of it."""
        held = self._twin_of(owner) or owner
        called = {kind, self._unnumbered(con)}
        kept = next((name for name, of in self.weighs(held).items() if of in called and name.endswith("0")), None)
        if kept:
            return self._own_weight(owner, kept)
        read = self._lets_go.get((con.id_data.name_full, con.path_from_id("influence")))
        return 1.0 if read is None else self._told(read, said, f"{own}.w0", provenance)

    def _driven(self, holder: Any, path: str, value: str, said: Dict[str, Dict[str, Any]], index: Optional[int] = None) -> Tuple[str, str]:
        """``(expression, label)``: what the driver on *holder*'s *path* (of a vector, on the
        number at *index*) computes in the graph's grammar, and its provenance; *value* and no
        label where none drives it, or where the grammar cannot say it (:meth:`_influence`)."""
        anim = getattr(holder, "animation_data", None)
        fc = next((d for d in (anim.drivers if anim else ()) if d.data_path == path and index in (None, d.array_index) and not d.mute), None)
        if fc is None:
            return value, ""
        text, variables, points, _past = self._curved(fc)
        if text and points:
            text, variables = self._through(fc, text, variables)
        turned = [var for var in variables if var.type == "ROTATION_DIFF"]
        if text and len(turned) == 1:
            body = ast.parse(text.strip(), mode="eval").body
            test = getattr(body, "test", None)
            if isinstance(body, ast.IfExp) and isinstance(test, ast.Compare) and getattr(test.left, "id", None) == turned[0].name:
                text, variables = ast.unparse(body.orelse), [var for var in variables if var is not turned[0]]
        expr = self._over_said(text, variables, said) if text else None
        if expr is None:
            return value, ""
        self._count("driver")
        self._consumed.add((holder.name_full, fc.data_path))
        return expr, f"driver:{holder.name}.{fc.data_path}[{fc.array_index}]"

    def _over_said(self, text: str, variables: Sequence[Any], said: Dict[str, Dict[str, Any]]) -> Optional[str]:
        """A driver's *text* over its *variables* in the graph's grammar over *said*, which they
        join (:meth:`_influence`); ``None`` where that has no word for it."""
        sources = self._read_by(text, variables)
        expr = ptk.RigExpr.from_python(text, list(sources)) if None not in sources.values() else None
        if expr is None:
            return None
        expr = self._over_plugs(expr, variables)
        for var in variables:
            if "plug" in sources[var.name]:
                self._flags.update([sources[var.name]["plug"]] if self._is_flag(var) else [])
                self._read_at[sources[var.name]["plug"]] = self._number_read(var)
        renamed: Dict[str, str] = {}
        for name, source in sources.items():
            same = next((held for held, given in said.items() if given == source), None)
            if same is None:
                same = name
                while same in said:
                    same += "_"
                said[same] = source
            renamed[name] = same
        return ptk.RigExpr.reduce(ptk.RigExpr.inlined(expr, renamed))

    @classmethod
    def _number_read(cls, var: Any) -> Tuple[Any, str]:
        """``(block, data path)`` of the number the driver variable *var*, which reads a plug,
        reads."""
        target = var.targets[0]
        if var.type != "TRANSFORMS":
            return target.id, RigUtils._target_path(target)
        path, index = _RigGraphNetworksInternal._CHANNEL_PATH[cls._VAR_CHANNEL[str(target.transform_type)]]
        bone = getattr(target, "bone_target", "")
        return target.id, f'{f"{target.id.pose.bones[bone].path_from_id()}." if bone else ""}{path}[{index}]'

    @staticmethod
    def _is_flag(var: Any) -> bool:
        """Whether the driver variable *var* reads a switch: a true or false of a person's own,
        or of Blender's."""
        try:
            return var.type == "SINGLE_PROP" and isinstance(var.targets[0].id.path_resolve(var.targets[0].data_path), bool)
        except (AttributeError, ValueError):
            return False

    @staticmethod
    def _stands_by(held: Any) -> Any:
        """The object whose constraints' numbers *held* is there to hold
        (``RigGraphBuilder._own_stand``); ``None`` for anything else."""
        made = _RigGraphNetworksInternal
        return held.get(made.OF) if held.get("rig_graph") == made.PLUGS else None

    def _own_node(self, own: str) -> str:
        """Declare *own*, the node a constraint is in its source: one under what it moves."""
        self._nodes.setdefault(own, {"id": own, "path": own.rsplit("/", 1)[-1], "kind": "transform"})
        return own

    def _moved_by(self, plug: str) -> str:
        """The node that the constraint whose number *plug* is moves: the one that holds it, or the one above the
        constraint's own (:meth:`_own_node`)."""
        node_id = ptk.RigGraph.split_plug(plug)[0]
        return node_id if node_id in self._by_id else node_id.rpartition("/")[0]

    def _told(self, expr: str, said: Dict[str, Dict[str, Any]], plug: str, provenance: Sequence[str]) -> Any:
        """How strongly a constraint acts, *expr* over *said*, as the graph states one: a
        number, one keyed in time (itself, or a property of what the constraint moves that
        holds it, :meth:`weighs`), the plug it reads as it is, else *plug*, the constraint's
        own (``w<index>`` a weight, of the node under what it drives where Maya keeps one),
        driven by the record of what *expr* computes.

        Raises:
            RigRefusal: More than one keyed number says it, and they are no one constraint's
                strength and whether it works (:attr:`_shared`)."""
        fit = ptk.RigExpr.affine(expr)
        if fit is not None and not fit[0]:
            return fit[2]
        read = ptk.RigExpr.names(expr)
        curves = {keys for keys, _over in ptk.RigExpr.lifted(expr)[1].values()}  # a word of it reads, by a number of its own
        keyed = {name for name in read if "keys" in said[name] and name not in curves}
        if keyed:
            if fit is not None:
                return {"keys": ptk.KeyCurve.from_dict(said[fit[0]]["keys"]).with_values_mapped(fit[1], fit[2]).to_dict()}
            if expr not in self._shared:
                raise ptk.RigRefusal("a strength more than one keyed influence says")
        if fit is not None and fit[1:] == (1.0, 0.0) and "plug" in said[fit[0]]:
            read = said[fit[0]]["plug"]
            if read in self._named:
                self._homed.setdefault(read, plug)
            holder = self._weighing.get(read)
            return self._own_weight(*holder) if holder and self._moved_by(read) == self._moved_by(plug) else {"plug": read}
        self._own_node(ptk.RigGraph.split_plug(plug)[0])
        drivers = [label for label in provenance if label.startswith("driver:")]
        if fit is not None:
            role, scale, offset = fit
            self._emit("channel", "linear", plug, [dict(said[role], role="a")], {"scale": scale, "offset": offset}, drivers)
        else:
            sources = [{"weight": said[name], "role": name} if name in keyed else dict(said[name], role=name) for name in said if name in read]
            self._emit("channel", "expr", plug, sources, {"expr": expr}, drivers)
        return {"plug": plug}

    @staticmethod
    @functools.lru_cache(maxsize=1 << 16)  # asked of each bone above each bone
    def _spelled(name: str) -> str:
        return ptk.UsdLayers.spelled(name)

    def _derived_id(self, leaf: str) -> str:
        """The id of a node the graph derives and no object holds: ``#`` and *leaf*, numbered
        where another has that (two landings of one file each have theirs)."""
        taken = {*self._nodes, *self._derived_ids.values()}
        return next(name for name in (f"#{leaf}", *(f"#{leaf}_{at}" for at in range(2, len(taken) + 3))) if name not in taken)

    @classmethod
    def _label(cls, owner: Any) -> str:
        """What a record's provenance calls *owner*, an object or a pose bone, which holds
        constraints: an object's name (a builder's twin's: that of what it stands for),
        ``armature:bone``."""
        block = owner.id_data
        return f"{block.name}:{owner.name}" if owner != block else (cls._twin_of(owner) or owner).name

    @classmethod
    def said_of(cls, thing: Any) -> str:
        """The word a record's ``provenance`` names *thing* by, where a record took it in:
        a constraint, a driver (its curve), an object that wears a program's tree; ``""``
        for anything else. What a link to one of them is followed by on the way to a file
        (``ptk.MaLanding.stands``: the nodes made of that record)."""
        import bpy

        block = thing.id_data
        if isinstance(thing, bpy.types.Constraint):
            holder = thing.path_from_id().rpartition(".constraints[")[0]
            return f"{thing.type}:{cls._label(block.path_resolve(holder) if holder else block)}.{thing.name}"
        if isinstance(thing, bpy.types.FCurve):
            if block.is_embedded_data:  # a material's own tree: said by the material
                name = NodeUtils.link_to(block)[NodeUtils.LINK_PART[0]].name_full
            else:  # an object's, or its data's: said by the object
                name = next((obj for obj in bpy.data.objects if block in (obj, obj.data)), block).name
            return f"driver:{name}.{thing.data_path}[{thing.array_index}]"
        return f"program:{thing.name}" if isinstance(thing, bpy.types.Object) else ""

    @staticmethod
    def _said(con: Any) -> str:
        """What a constraint's maker called it (:meth:`_unnumbered`: a record's ``name``);
        empty where it holds Blender's own name for its type."""
        import bpy

        own = "IK" if con.type == "IK" else bpy.types.Constraint.bl_rna.properties["type"].enum_items[con.type].name
        name = _RigGraphExtractorInternal._unnumbered(con)
        return "" if name == own else name

    @staticmethod
    def _unnumbered(con: Any) -> str:
        """The name of the constraint *con*, less the number at its end where Blender gives it
        that one again: made after those before it in its stack, one of which has the rest."""
        bare = CoreUtils.strip_dup_suffix(con.name)
        if bare == con.name:
            return bare
        holder = con.path_from_id().rpartition(".constraints[")[0]
        stack = (con.id_data.path_resolve(holder) if holder else con.id_data).constraints
        before = {other.name for other in itertools.takewhile(lambda other: other != con, stack)}
        again = next(name for number in itertools.count() for name in [f"{bare}.{number:03d}" if number else bare] if name not in before)
        return bare if again == con.name else con.name

    #: The channels each copy constraint holds: the builder's, read back.
    _COPIED = _RigGraphNetworksInternal._COPIED

    @classmethod
    def _held_unsized(cls, con: Any, owner: Any) -> Any:
        """Where the Child Of *con*, which takes no size, holds the root object *owner* from its
        target: a place in that one's size, as a parent constraint of Maya's holds it, and a
        turn. Blender takes the place and the turn of each matrix, and the size of neither."""
        from mathutils import Matrix

        inverse, own = (Matrix.LocRotScale(*held.decompose()[:2], None) for held in (con.inverse_matrix, RigUtils.sized_basis(owner, 1.0)))
        node, frame = cls._held_by(con), inverse @ own
        world = node.matrix_world if node == node.id_data else node.id_data.matrix_world @ node.matrix
        for axis, size in enumerate(world.to_scale()):
            frame[axis][3] /= size or 1.0
        return frame

    @classmethod
    def _said_as_maya(cls, owner: Any, con: Any) -> bool:
        """Whether a Maya constraint says what the Child Of *con* on *owner* takes of its
        target: every axis of its turn, and of its place every axis but those it leaves its
        owner's own, as a constraint that skips them does (:meth:`_skipped`), where its
        inverse holds no place along them (measured in both apps). Blender drops a place its
        inverse holds along an axis it leaves, and takes none of the target's turn about
        one, where Maya keeps the rest of that turn. Its size is never Maya's to say (a
        parent constraint sizes nothing) and is left as it was. It puts its target's motion
        over what moves its owner, itself or by what it hangs under, where Maya's stands its
        owner on its target alone."""
        skip = {"translate": cls._skipped(owner, con)}
        if RigUtils.moves_itself(owner, ("translate", "rotate"), skip) or RigUtils.moved_above(owner):
            return False
        if not all(getattr(con, f"use_rotation_{axis}") for axis in "xyz"):
            return False
        off = [index for index, axis in enumerate("xyz") if not getattr(con, f"use_location_{axis}")]
        held = con.inverse_matrix.translation
        return not off or all(abs(held[index]) < 1e-6 for index in off) and len(cls._skipped(owner, con)) == len(off)

    @classmethod
    def _skipped(cls, owner: Any, con: Any) -> List[str]:
        """The channels of *owner* (an object or a pose bone) the copy constraint *con*
        leaves it, an axis it does not copy, as the graph names them: each axis of its
        space it leaves, against the axes the owner's channels move along
        (``RigUtils.channel_axes``), as Blender's builder lays them. Empty where it copies every axis, or where what it
        leaves is no one channel: a space not both sides are read in, an axis between two,
        or a turn its channels hold in other axes."""
        apart = cls._apart(con)
        if apart is not None and cls._taken_as(con) == "COPY_ROTATION":  # each angle is one of its own channels
            return ["xyz"[axis] for axis, share in enumerate(apart[0]) if share is None]
        if con.type == "COPY_SCALE" and cls._is_stand(con.target):  # and so is each size
            return [axis for axis in "xyz" if not getattr(con, f"use_{axis}")]
        if con.type == "CHILD_OF":  # a place it leaves its owner (:meth:`_said_as_maya`)
            off = [axis for axis in range(3) if not getattr(con, f"use_location_{'xyz'[axis]}")]
        elif apart is not None:
            off = [axis for axis, share in enumerate(apart[0]) if share is None]
        else:
            off = [axis for axis in range(3) if con.type in cls._COPIED and not getattr(con, f"use_{'xyz'[axis]}", True)]
        channel = cls._channel_rows(owner, con) if off else {}
        return sorted("xyz"[channel[axis]] for axis in off) if off and channel.keys() >= set(off) else []

    @classmethod
    def _channel_rows(cls, owner: Any, con: Any) -> Dict[int, int]:
        """``{an axis of the space the constraint *con* works in: the channel of *owner* that moves it
        along that}`` (``RigUtils.channels_along``), of the channels *con* gives: none where the two sides
        are read in spaces of their own."""
        from mathutils import Matrix

        if con.owner_space != con.target_space or con.owner_space not in ("WORLD", "CUSTOM"):
            return {}
        space = Matrix.Identity(4)
        if con.owner_space == "CUSTOM":
            if con.space_object is None:
                return {}
            space = con.space_object.matrix_world
            pose = getattr(con.space_object, "pose", None)
            if con.space_subtarget and pose is not None and con.space_subtarget in pose.bones:
                space = space @ pose.bones[con.space_subtarget].matrix
        if getattr(owner, "bone", None) is not None:
            above = owner.id_data.matrix_world @ (owner.parent.matrix if owner.parent is not None else Matrix.Identity(4))
        else:
            above = Matrix.Identity(4) if owner.parent is None else owner.parent.matrix_world
            if owner.parent is not None and owner.parent_type == "BONE" and owner.parent_bone in owner.parent.pose.bones:
                above = above @ owner.parent.pose.bones[owner.parent_bone].matrix
        family = {"COPY_ROTATION": "rotate", "COPY_SCALE": "scale"}.get(con.type, "translate")
        axes = space.to_3x3().normalized().inverted_safe() @ above.to_3x3().normalized() @ RigUtils.channel_axes(owner, family)
        return {axis: index for index, axis in RigUtils.channels_along(axes, family).items()}

    @classmethod
    def _rest_spelled(cls, stand: Any) -> Dict[str, List[float]]:
        """``{"angles": the rotates its node rests at}`` where *stand* holds them (``RESTS``)."""
        held = stand.get(_RigGraphNetworksInternal.RESTS)
        return {} if held is None else {"angles": [float(v) for v in held]}

    @classmethod
    def _adds(cls, con: Any) -> bool:
        """Whether *con* adds what a stand holds to its owner's own channels, or multiplies its
        size by that, as a build has it (``RigGraphBuilder._add_place``, ``RigGraphBuilder._build_size``,
        ``RigGraphBuilder._turn_apart``)."""
        if con.type in ("COPY_LOCATION", "COPY_SCALE") and cls._is_stand(con.target):
            return con.use_offset
        apart = cls._apart(con)
        return apart is not None and apart[1]

    @classmethod
    def _taken_as(cls, con: Any) -> str:
        """The type of copy the constraint *con* of what a stand holds is: of a turn, where it takes
        that angle by angle, and of a place, axis by axis (:meth:`_apart`)."""
        return con.type if cls._apart(con) is None else "COPY_LOCATION" if con.type == "TRANSFORM" and con.map_to == "LOCATION" else "COPY_ROTATION"

    @classmethod
    def _apart(cls, con: Any) -> Optional[Tuple[List[Optional[str]], bool]]:
        """``(shares, adds)`` of the constraint *con* that turns its owner by a stand's angles one by
        one (``RigGraphBuilder._turn_apart``), or moves it by its place axis by axis
        (``RigGraphBuilder._place_apart``): how much of each it gives, as its driver says it, None
        for one it leaves its owner's; and whether they add to its owner's own, or leave those
        the rest, if any. ``None`` for any other, a person's edit of one among them."""
        con = RigUtils.angles_copied(con)
        if con.type != "TRANSFORM" or not cls._is_stand(con.target) or con.mute or con.influence != 1.0:
            return None
        shares, adding, root = [], set(), con.path_from_id()
        drivers = {fc.data_path: fc for fc in (con.id_data.animation_data.drivers if con.id_data.animation_data else ())}
        if con.map_to == "LOCATION":
            if any(getattr(con, name) != value for name, value in NodeTail.STAND.items()):
                return None
            for axis in "xyz":
                fc = drivers.get(f"{root}.to_min_{axis}")
                try:
                    said = ast.parse(cls._worded(fc.driver)[0] or "", mode="eval").body if fc is not None else None
                except SyntaxError:
                    return None
                if said is None:
                    shares.append(None)
                    continue
                names = {node.id for node in ast.walk(said) if isinstance(node, ast.Name)}
                part = isinstance(said, ast.BinOp) and isinstance(said.op, ast.Mult) and not re.match("place|own_", ast.unparse(said.right))
                shares.append(ast.unparse(said.right) if part else "1.0")
                adding.add(not any(name.startswith("own_") for name in names))
            return (shares, adding.pop()) if len(adding) == 1 else None
        for axis in "xyz":
            fc = drivers.get(f"{root}.to_min_{axis}_rot")
            text, variables = cls._worded(fc.driver) if fc is not None else (None, [])
            try:
                said = re.fullmatch(r"fmod\((.*) \+ 100[12] \* pi, 2 \* pi\) - pi", ast.unparse(ast.parse(text or "", mode="eval")))
            except SyntaxError:
                return None
            if said is None:
                return None
            if not any(var.targets[0].id == con.target for var in variables):
                shares.append(None)
                continue
            both = ast.parse(said[1], mode="eval").body
            while isinstance(both, ast.UnaryOp):  # an axis turned back, or one its owner's mirror does (``_turn_by``)
                both = both.operand
            nearest = isinstance(both, ast.BinOp) and ptk.RigMatrix.number(ast.unparse(both.right)) is not None  # ``ptk.RigExpr.TURN_NEAREST`` ends in a number
            if isinstance(both, ast.IfExp) or nearest:  # the angle alone
                shares.append("1.0")
                adding.add(False)
                continue
            if not isinstance(both, ast.BinOp) or not isinstance(both.op, ast.Add):
                return None
            theirs, own = ((side if isinstance(side, ast.BinOp) and isinstance(side.op, ast.Mult) else None) for side in (both.left, both.right))
            share = "1.0" if theirs is None else ast.unparse(theirs.right)
            if own is not None and ast.unparse(own.right) != f"1 - {share}" and ast.unparse(own.right) != f"1 - ({share})":
                return None
            shares.append(share)
            adding.add(own is None)
        return (shares, adding.pop()) if len(adding) == 1 else None

    def _share_read(self, owner: Any, con: Any, said: Dict[str, Dict[str, Any]]) -> Tuple[Dict[str, str], str]:
        """``({axis: share}, label)``: how much of each channel of *owner* the constraint *con* gives it off
        a stand (:meth:`_apart`), as :meth:`_influence` says how much of a copy it takes.

        Raises:
            RigRefusal: One is given by what the graph has no word for, or its places by several, along
                axes that are none of its channels'."""
        con = RigUtils.angles_copied(con)
        apart, turns = self._apart(con)[0], self._taken_as(con) == "COPY_ROTATION"
        root, holder, label, out = con.path_from_id(), con.id_data, "", {}
        channel = {axis: axis for axis in range(3)} if turns else self._channel_rows(owner, con)
        for fc in holder.animation_data.drivers:
            if not fc.data_path.startswith(f"{root}.to_min_"):
                continue
            self._consumed.add((holder.name_full, fc.data_path))
            axis = "xyz".index(fc.data_path[len(f"{root}.to_min_")])
            if apart[axis] is None:
                continue
            read = {*ptk.RigExpr.names(apart[axis])}
            expr = self._over_said(apart[axis], [var for var in self._worded(fc.driver)[1] if var.name in read], said)
            if expr is None:
                raise ptk.RigRefusal("a share the graph has no word for")
            label = label or (f"driver:{holder.name}.{fc.data_path}[{fc.array_index}]" if read else "")
            out[axis] = expr
        self._count("driver")
        if None in apart or len(set(out.values())) > 1:
            if not channel.keys() >= out.keys():
                raise ptk.RigRefusal("a place taken by several shares, along none of its channels")
            return {"xyz"[channel[axis]]: share for axis, share in out.items()}, label
        return dict.fromkeys("xyz", next(iter(out.values()))), label

    @staticmethod
    def _is_space(node: Any) -> bool:
        """Whether *node* is the helper a built blend copies its space off."""
        return node.get("rig_graph") in (_RigGraphNetworksInternal.SPACE, _RigGraphNetworksInternal.TURN)

    @staticmethod
    def _is_stand(node: Any) -> bool:
        """Whether *node* is the helper that holds the whole of a constraint its owner takes in
        part (``RigGraphBuilder._whole_stand``)."""
        return node is not None and node.get("rig_graph") == _RigGraphNetworksInternal.MIX

    #: How far a frame may stand from its space and still be that space's own: single
    #: precision through the products that place it, a share of its reach and radians.
    SAME_FRAME = 1e-6

    @classmethod
    def holds(cls, frame: Any, reach: float = 1.0, parts: Sequence[str] = ("move", "turn", "size")) -> bool:
        """Whether *frame*, told from its space, is an offset at all: a move, a turn or a
        size (*parts*: which of them count). A space that holds none is read as the space
        itself, so a writer states no offset and measures none (``RigGraphBuilder._ride``).
        *reach*: how far the frames it was made of stand from their origin, which single
        precision's error grows by."""
        move, turn, size = frame.decompose()
        near = cls.SAME_FRAME
        # the angle by the quaternion's vector (its half sine): an arc cosine near 1 loses half its digits
        angle = 2.0 * math.sqrt(turn.x * turn.x + turn.y * turn.y + turn.z * turn.z)
        return (
            "move" in parts
            and move.length > near * max(1.0, reach)
            or "turn" in parts
            and angle > 4.0 * near
            or "size" in parts
            and max(abs(abs(v) - 1.0) for v in size) > 4.0 * near  # turned over is no size (``RigGraphBuilder._handed``)
        )

    @classmethod
    def _stated(cls, held: Any) -> Dict[str, List[float]]:
        """The frame *held* as a source's ``offset``: where the owner stands in the source's
        own frame (``translate``) and how it is turned there (``rotate``, XYZ), each left
        out where it is none (:meth:`holds`). Read off what the scene stores, not off where
        the two stand: a pose's error is no part of it."""
        out: Dict[str, List[float]] = {}
        if cls.holds(held, parts=("move",)):
            out["translate"] = [float(v) for v in held.translation]
        if cls.holds(held, parts=("turn",)):
            out["rotate"] = cls._turn_of(held)
        return out

    @staticmethod
    def _turn_of(held: Any) -> List[float]:
        """The turn of the frame *held* as XYZ angles, in radians, off its own numbers in
        double precision: the app's quaternion and Euler types hold single precision, so a
        quarter turn read through them is 1e-7 off and no longer the swap of axes it was
        stored as. Its size is taken out as the app's own decompose takes it (each axis to
        length, all three turned about where they mirror)."""
        axes = [[float(held[row][col]) for row in range(3)] for col in range(3)]
        axes = [[v / (math.sqrt(sum(n * n for n in axis)) or 1.0) for v in axis] for axis in axes]
        (a, b, c), (d, e, f), (g, h, i) = axes
        if a * (e * i - f * h) - b * (d * i - f * g) + c * (d * h - e * g) < 0.0:
            axes = [[-v for v in axis] for axis in axes]
        rows = [[axes[col][row] for col in range(3)] for row in range(3)]
        return [math.radians(v) for v in ptk.Quaternion.matrix_euler("xyz", rows)]

    #: What each constraint takes of the frame it copies (:meth:`holds`' parts); any
    #: other, all of it.
    _TAKES = {"COPY_LOCATION": ("move",), "COPY_ROTATION": ("turn",), "COPY_SCALE": ("size",)}

    def _hand_holds(self, owner: Any, con: Any, whole: bool) -> bool:
        """Whether a hand has moved *owner* off where the space helper *con* copies puts
        it. A copy of a helper that adds the owner's own channels is how a hand still
        moves what is held (``RigGraphBuilder._hand_moves``), so the adding itself says no
        offset: the channels do, where they stand off none. *whole*: the helper holds its
        place and its turn both (a parent constraint's pair, read at its first)."""
        adds = bool(getattr(con, "use_offset", False)) or getattr(con, "mix_mode", "REPLACE") != "REPLACE"
        if not adds or not hasattr(owner, "matrix_parent_inverse"):
            return adds  # nothing added, or a bone, which no hand-move is made on
        return self.holds(RigUtils.rest_under(owner) @ owner.matrix_basis @ RigUtils.own_signs(owner), parts=("move", "turn") if whole else self._TAKES.get(con.type, ("move", "turn")))

    @staticmethod
    def _held_frame(helper: Any) -> Any:
        """Where a space *helper* stands from what it rides: from a bone's head, where the
        joint is, Blender hanging a bone's child at its tail."""
        from mathutils import Matrix

        frame = helper.matrix_parent_inverse @ helper.matrix_basis
        if helper.parent_type == "BONE":
            frame = Matrix.Translation((0.0, helper.parent.data.bones[helper.parent_bone].length, 0.0)) @ frame
        return frame

    @classmethod
    def _turned_over(cls, helper: Any) -> bool:
        """Whether *helper* rides its node with every axis the other way, for a turn that is
        copied of one that stands mirrored (``RigGraphBuilder._turned_alike``)."""
        from mathutils import Matrix

        held, own = helper, Matrix.Identity(4)
        while RigRoot.above(held) is not None and held.get("rig_graph") == _RigGraphNetworksInternal.FRAME:
            if held.parent_type == "BONE":
                own = NodeUtils.joint_frame(held.parent.data.bones[held.parent_bone])
            held = held.parent
        return held is not helper and (cls._stands_in(helper) @ own).determinant() < 0.0

    @classmethod
    def _stands_in(cls, helper: Any) -> Any:
        """Where *helper* stands by its own channels in the frame of the node it rides, past
        that bone's own frame helper; in the world where it rides none, or its file's root."""
        held, above = (helper.matrix_basis if helper.parent is None else cls._held_frame(helper)), RigRoot.above(helper)
        while above is not None and above.get("rig_graph") == _RigGraphNetworksInternal.FRAME:
            held, above = (above.matrix_basis if above.parent is None else cls._held_frame(above)) @ held, RigRoot.above(above)
        return held

    def _chain(self, solved: Sequence[Any]) -> Tuple[List[str], Dict[str, Any]]:
        """The joints of the pose bones *solved* a solver turns, first to last, and the one that
        stands where they end whatever moves; where none does, ``{"tip": the end in the last
        joint's own axes}``: a chain ends at its last bone's tail, wherever the bone at it goes."""
        armature = solved[-1].id_data
        chain = [self._ensure_bone(armature, held.bone) for held in solved]
        bone = solved[-1].bone
        near = bone.length * RigUtils.BONE_NEAR
        ends = [kid for kid in solved[-1].children if (kid.bone.head_local - bone.tail_local).length <= near and self._keeps_place(kid)]
        if ends:
            return [*chain, self._ensure_bone(armature, ends[0].bone)], {}
        return chain, {"tip": [0.0, float(bone.length), 0.0]}

    @staticmethod
    def _keeps_place(bone: Any) -> bool:
        """Whether the pose *bone* stands where it rests on its parent whatever plays: joined to
        it, or with no location, key, driver or constraint that would move it off there."""
        if RigUtils.joined(bone):
            return True
        placed = bone.location.length > bone.bone.length * 1e-4 or RigUtils.moves_itself(bone, ("translate",))
        return not placed and all(map(StackProgram.stays, bone.constraints))

    # ---- drivers ----------------------------------------------------------
    def _read_focus(self, obj: Any) -> None:
        """The object the camera *obj* is focused on, as what sets the distance it is focused
        at: how far that stands down the camera's own view (``RigGraphBuilder._focus_on``
        reads it back). That counts in the camera's size, and no plug says one that plays: it is keyed."""
        dof = obj.data.dof
        if dof.focus_object is None or self._data_owner(obj.data) is not obj:
            return
        word, times = _RigGraphNetworksInternal.numbers_of(obj)[obj.data]["dof.focus_distance"]
        place = {"measure": "place", "id": self._anchor_id(dof.focus_object, dof.focus_subtarget), "space": self._ensure_node(obj), "part": "tz", "role": "a"}
        size = obj.matrix_world.to_scale().z  # the view is Blender's to measure, whatever size the camera stands at
        self._count("focus")
        plug = f"{place['space']}.{ptk.RigNode.STATED}.{word}"
        if RigUtils.size_moves(obj):
            self._opaque("focus", f"{obj.name}, whose size plays", plug)
            return
        self._emit("channel", "linear", plug, [place], {"scale": -size * times, "offset": 0.0}, [f"focus:{obj.name}"])

    def _fold_beneath(self, objects: Sequence[Any]) -> None:
        """What drivers give a node beneath its own channels, on a hidden empty each (``Beneath``):
        read with the node, as drivers of the channels they are beneath."""
        self._beneath, self._beneath_of, self._adding, self._over_own = {}, {}, set(), {}
        for obj in objects:
            if self._is_stand(obj):
                continue  # what a bone copies the sums off (``RigUtils.angles_copied``)
            for owner in (obj, *(obj.pose.bones if obj.pose else ())):
                for stand, cons in Beneath.of(owner).items():
                    self._beneath[stand.name_full] = owner
                    self._beneath_of.setdefault(obj.name_full, []).append(stand)
                    self._unseen.add(stand.name_full)
                    self._adding.update((con.id_data.name_full, f"{con.path_from_id()}.to_min_{axis}") for con in cons for axis in ("x", "y", "z", "x_rot", "y_rot", "z_rot"))

    def _drivers_of(self, obj: Any) -> Tuple[List[Tuple[Any, Any]], List[Any]]:
        """``([(what holds it, its F-curve)], the material trees)``: each driver read with *obj*
        that is not muted (:meth:`_read_drivers`): its own, those of the data, the shape keys and
        the materials it is read for, and those beneath its own channels, or its bones'
        (:meth:`_fold_beneath`), but what adds those."""
        held = [obj, *self._beneath_of.get(obj.name_full, ())]
        if obj.type == "ARMATURE" and self._data_owner(obj.data) is obj:
            held.append(obj.data)
        elif obj.type != "ARMATURE" and self._drawn_by(obj.data) is not None and self._data_owner(obj.data) is obj:
            held += filter(None, (obj.data, getattr(obj.data, "shape_keys", None)))
        trees, keys = self._worn_trees(obj), ShapeWeights.of(obj)
        between = ShapeWeights.played(keys) if keys in held else ()

        def told(holder: Any, fc: Any) -> bool:  # of what an object draws: a property, or a light's or camera's own number
            if (holder.name_full, fc.data_path) in self._adding:
                return False
            if getattr(holder, "id_type", "") == "KEY":
                return fc.data_path not in between
            drawn = holder is obj.data and obj.type != "ARMATURE"
            return not drawn or fc.data_path.startswith('["') or self._own_number(holder, fc.data_path) is not None

        drivers = [
            (holder, fc)
            for holder in held + trees
            if getattr(holder, "animation_data", None) is not None
            for fc in holder.animation_data.drivers
            if not fc.mute and told(holder, fc)
        ]
        return drivers, trees

    def _read_drivers(self, obj: Any) -> None:
        """Each driver of *obj* as the record of what it computes: a ``curve`` where its
        F-curve remaps one variable, a ``linear`` where it scales and offsets one, else an
        ``expr`` in the graph's grammar (``ptk.RigExpr.from_python``), each value in
        the scene's own units (the graph's) and radians, a constant among them. What the grammar cannot say,
        or a variable no plug names, is ``opaque``. An armature's drivers on its data (a
        bone's own hide flag) are read with it, and so is each driver of a material it
        wears (:meth:`_worn_trees`), on a property of its data (:meth:`_drawn_by`) or on its
        shape keys, but the ones that play its in-betweens (``ShapeWeights``): on a
        map's gain, a record on the material's plug,
        the places that hold a color's gain besides read with the first where their
        drivers compute alike; any other, ``opaque`` on the material."""
        drivers, trees = self._drivers_of(obj)
        self._trees_read.update((tree.as_pointer(), obj) for tree in trees)
        # The viewport's flag and the render's, driven alike, are one visibility.
        flags = [fc for holder, fc in drivers if holder is obj and fc.data_path in NodeSwitches.FLAGS]
        alike = len(flags) == 2 and self._driven_by(flags[0]) == self._driven_by(flags[1])
        shown = self._shown_by(obj, [fc for holder, fc in drivers if holder is obj])
        # A gain's other places, driven as its first is: said with the first.
        placed = {(holder.as_pointer(), self._by_place(holder, fc.data_path), fc.array_index): fc for holder, fc in drivers if holder in trees}
        besides = {
            key: first
            for key, first in self._besides.items()
            if key in placed and first in placed and self._driven_by(placed[key]) == self._driven_by(placed[first])
        }

        def read(holder: Any, fc: Any) -> None:
            if (obj.name_full, fc.data_path) in self._consumed:
                return  # a weight, its constraint's record says it
            flagged = self._flagged(holder, fc.data_path)
            if flagged is not None and NodeSwitches.reads(*flagged, driver=fc) is not None:
                return  # hidden with what it reads: each of those says its own
            if ControlColors.drives(fc):
                return  # a color, by Maya's settings of it: those say their own
            if (Carried.driven(fc) or (None,))[0] == obj:
                return  # what shows the shear it carries: its own channels say it
            if SettingPlugs.follows(holder, fc.data_path):
                return  # a setting whose number a property beside it holds: what sets that says it
            if holder is obj and ShapeWeights.leads(fc):
                return  # a shape that is another mesh: its key's value says it
            besides_it, apart = shown.get(fc.data_path, ((), False)) if holder is obj else ((), False)
            if besides_it is None and apart:
                return  # shown by another of its flags for good: it makes no odds
            self._count("driver")
            if alike and fc.data_path == "hide_render" or besides_it is None:
                return  # in the provenance of the viewport's
            key = (holder.as_pointer(), self._by_place(holder, fc.data_path) if holder in trees else fc.data_path, fc.array_index)
            if holder in trees and key in besides:
                return  # in the provenance of its gain's first place
            label = f"{(holder if holder.name_full in self._beneath else obj).name}.{fc.data_path}[{fc.array_index}]"
            # A render that is hidden another way than the viewport is, by what plays that, has no switch of its own there.
            apart_too = fc.data_path == "hide_render" and NodeSwitches.plays(holder, "hide_viewport") is not None
            target_plug = None if apart_too else self._plug_at(holder, fc.data_path, fc.array_index)
            if holder in trees:  # the material's own: said by its name, and no part of the object
                mat = self._trees[holder.as_pointer()]
                label = f"{mat.name_full}.{fc.data_path}[{fc.array_index}]"
            labels = [f"driver:{label}"]
            if alike and fc.data_path == "hide_viewport":
                labels.append(f"driver:{obj.name}.hide_render[0]")
            labels += [f"driver:{obj.name}.{path}[0]" for path in besides_it]
            if holder in trees:
                labels += [f"driver:{mat.name_full}.{placed[other].data_path}[{other[2]}]" for other, first in besides.items() if first == key]
            text, variables, points, past = self._curved(fc)
            sources = self._read_by(text, variables)
            expr = ptk.RigExpr.from_python(text, list(sources)) if target_plug is not None and text is not None and None not in sources.values() else None
            if apart:
                expr = None
            if expr is None:
                unread = [name for name, source in sources.items() if source is None]
                why = f"it reads {', '.join(unread)} as no node of Maya's does" if unread else "no node of Maya's computes it so"
                why = "a modifier shown in the view by one and in a render by another is one node state there" if apart else why
                target = target_plug or (f"{self._material_id(mat)}.{ptk.UsdLayers.spelled(fc.data_path)}" if holder in trees else self._unplugged(obj, fc.data_path))
                if target_plug is None and isinstance(target, str):
                    self._numberless[label] = target.rpartition(".")[2]
                else:
                    self.notices.append(f"The driver of {label} is none Maya can be given ({why}): what it sets is keyed.")
                self._opaque("driver", label, target, labels[1:])
                return
            expr, sources = _RigGraphNetworksInternal.told_apart(self._over_plugs(expr, variables), sources)
            gives = self._held_at.get(key, (None, "", 1.0, 0.0))[2:]
            kind = WholeNumbers.HIDES if flagged is not None else WholeNumbers.kind(holder, fc.data_path, fc.array_index)
            slides = ShapeWeights.slides(holder, fc.data_path) or Properties.slides(holder, fc.data_path)
            if points:
                self._read_remap(fc, expr, points, past, kind, target_plug, sources, labels, label, gives, slides)
                return
            expr = WholeNumbers.stated(kind, expr, {var.name: WholeNumbers.read(var) for var in variables})
            expr = expr if slides is None else ptk.RigExpr.held(expr, *slides)
            expr = ptk.RigExpr.in_unit("expr", {"expr": ptk.RigExpr.reduce(expr)}, gives)["expr"]
            fit = ptk.RigExpr.affine(expr)
            if fit is not None and fit[0] and "weight" not in sources[fit[0]]:
                role, scale, offset = fit
                self._emit("channel", "linear", target_plug, [dict(sources[role], role="a")], {"scale": scale, "offset": offset}, labels)
            else:
                read = ptk.RigExpr.names(expr)
                self._emit("channel", "expr", target_plug, [dict(sources[name], role=name) for name in sources if name in read], {"expr": expr}, labels)

        def told_whole(holder: Any, fc: Any) -> None:
            """The driver read, and said of each other number the one property is."""
            count = len(self._records)
            read(holder, fc)
            last = self._records[-1] if len(self._records) > count else None
            for other in self._limit_plugs(holder, fc.data_path)[1:] if last is not None and last["op"] != "opaque" else ():
                plug = f"{ptk.RigGraph.split_plug(last['target'])[0]}.{other[1]}"
                self._emit(last["shape"], last["op"], plug, last["sources"], last["params"], last["provenance"])

        for holder, fc in drivers:
            owner = (holder.as_pointer(), fc.data_path, fc.array_index)
            said = f"The driver of {holder.name}.{fc.data_path}[{fc.array_index}] could not be read: what it sets is keyed"
            self.faults.step(owner, said, told_whole, holder, fc, instead=lambda *held, owner=owner: self._leave_driver(obj, *held, owner))

    def _shown_by(self, obj: Any, drivers: Collection[Any]) -> Dict[str, Tuple[Optional[List[str]], bool]]:
        """``{the path of a flag that shows a modifier of *obj* (``DeformNumbers.FLAGS``) and one of *drivers*
        drives: (the others its record says too, whether no one record is them all)}``: the flags of the
        modifiers that are one deformer (``DeformNumbers.steps``) are one node state, which works where any is
        on. ``None`` in place of the others: another's record says it, or, with the second, none need."""
        by, out = {fc.data_path: fc for fc in drivers}, {}
        for step in DeformNumbers.steps(obj) if any(path.rpartition(".")[2] in DeformNumbers.FLAGS for path in by) else ():
            one, every = DeformNumbers.lead(step), [path for path in DeformNumbers.flags(step) if path in by]
            keyed = {path for modifier in one for flag in DeformNumbers.showing(modifier) for path in (f"{modifier.path_from_id()}.{flag}",) if path not in by}
            driven = [path for path in DeformNumbers.flags(one) if path in by]
            needed = driven and not any(path not in by and path not in keyed and obj.path_resolve(path) for path in DeformNumbers.flags(one))
            out.update((path, (None, not needed)) for path in every)
            if needed:
                alike = not keyed and all(self._driven_by(by[path]) == self._driven_by(by[driven[0]]) for path in driven)
                out[driven[0]] = [path for path in every if path != driven[0]], not alike
        return out

    def _leave_drivers(self, obj: Any) -> None:
        """State each driver read with *obj* that no constraint's record says as ``opaque``."""
        for holder, fc in self._drivers_of(obj)[0]:
            if (obj.name_full, fc.data_path) not in self._consumed:
                self._leave_driver(obj, holder, fc, ("the drivers of", self._label(obj)))

    def _leave_driver(self, obj: Any, holder: Any, fc: Any, owner: Any) -> None:
        """State the driver *fc* of *holder*, read with *obj*, as ``opaque``: one the fault at
        *owner* leaves out."""
        mat = self._trees.get(holder.as_pointer())
        target = self._plug_at(holder, fc.data_path, fc.array_index)
        target = target or (f"{self._material_id(mat)}.{ptk.UsdLayers.spelled(fc.data_path)}" if mat is not None else self._unplugged(obj, fc.data_path))
        self._count("driver")
        self._opaque("driver", f"{holder.name}.{fc.data_path}[{fc.array_index}]", target, unread=self.faults.left[owner])

    def _read_remap(
        self, fc: Any, expr: str, points: List[Tuple[float, ...]], past: Sequence[str], kind: str, target_plug: str,
        sources: Dict[str, Dict[str, Any]], labels: List[str], label: str, gives: Tuple[float, float] = (1.0, 0.0),
        slides: Optional[Tuple[float, float]] = None,
    ) -> None:
        """A driver whose F-curve remaps what its expression gives: a ``curve`` over the one
        variable that expression scales and offsets, each key's place and slope read back
        through them, its values told in the plug's unit (*gives*, ``ptk.RigExpr.in_unit``),
        its ends' repeats *past* them (``RigUtils._driver_curve``), the whole within what the
        property *slides* between (``ptk.RigCurve.within``); an ``expr`` where it reads more,
        or where points do not say the curve (:meth:`_by_points`). *kind*: what the property
        the driver is on holds (``WholeNumbers.kind``)."""
        fit, held = ptk.RigExpr.affine(expr), list(fc.keyframe_points)
        cut = WholeNumbers.stated_keys(kind, [y for _x, y in points], Fcurves.get_key_curves([fc])[0].reach())
        if fit is None or not fit[0] or not fit[1] or cut is None or not self._by_points(held):
            read = ptk.RigExpr.names(expr)
            expr, (keys,) = self._through(fc, expr, (), taken=sources)
            told = {**{name: source for name, source in sources.items() if name in read}, keys.name: {"keys": keys.keys}}
            expr = WholeNumbers.stated(kind, expr, {})
            expr = expr if slides is None else ptk.RigExpr.held(expr, *slides)
            expr = ptk.RigExpr.in_unit("expr", {"expr": expr}, gives)["expr"]
            self._emit("channel", "expr", target_plug, [dict(source, role=name) for name, source in told.items()], {"expr": expr}, labels)
            return
        role, scale, offset = fit
        # The last key's own way sets no span, only how the curve goes on past it.
        interp = "linear" if all(k.interpolation == "LINEAR" for k in held[:-1]) else "bezier"
        values, way = cut  # what shows is what hides, upside down
        def read(angle: float, by: float) -> float:  # a slope over the expression's value, over the variable's
            return by * math.degrees(math.atan(math.tan(math.radians(angle)) * scale))

        tangents, last = self._tangents(fc), len(points) - 1
        within = 0.0 if interp == "linear" else way  # a straight span's is its own
        keys = [
            [(x - offset) / scale, y, read(into, way if i == 0 else within), read(out, way if i == last else within)]
            for i, ((x, _y), y, (into, out)) in enumerate(zip(points, values, tangents))
        ]
        # Blender carries both ends on one way, along each end key's tangent past it: an end
        # that goes on along a flat one holds, and is said only where it moves.
        ends = [
            repeat or ("linear" if fc.extrapolation == "LINEAR" and key.interpolation != "CONSTANT" and abs(angle) > 1e-9 else "constant")
            for repeat, key, angle in ((past[0], held[0], tangents[0][0]), (past[1], held[-1], tangents[-1][1]))
        ]
        if scale < 0.0:  # the variable runs the other way: its keys in its own order
            keys = [[x, y, out, into] for x, y, into, out in reversed(keys)]
            ends.reverse()
        params = {"points": keys, "interp": interp, **{side: end for side, end in zip(("pre", "post"), ends) if end != "constant"}}
        if slides is not None:
            try:
                params = ptk.RigCurve.within(params, *slides, self._rate())
            except ValueError:  # it repeats, past an end of the slider
                self._opaque("driver", label, target_plug, labels[1:])
                return
        self._emit("channel", "curve", target_plug, [dict(sources[role], role="a")], ptk.RigExpr.in_unit("curve", params, gives), labels)

    @staticmethod
    def _through(fc: Any, text: str, variables: Sequence[Any], taken: Iterable[str] = ()) -> Tuple[str, List[Any]]:
        """*text* over *variables* as a word of it reads it through the driver *fc*'s own keys
        (:class:`_Keys`, by a name none of them nor of *taken* has)."""
        name, taken = "keys", {*taken, *(var.name for var in variables)}
        while name in taken:
            name += "_"
        return f"keyed({name}, {text})", [*variables, _Keys(name, Fcurves.get_key_curves([fc])[0])]

    @staticmethod
    def _by_points(keys: Sequence[Any]) -> bool:
        """Whether a ``curve`` record's points say all of a driver's *keys*: straight spans, and
        ones whose handles stand a third of the way along them."""

        def third(at: Any, handle: Any, span: float) -> bool:
            return abs(abs(handle[0] - at[0]) - span / 3.0) <= 1e-3 * span

        return all(
            a.interpolation == "LINEAR"
            or a.interpolation == "BEZIER" and third(a.co, a.handle_right, b.co[0] - a.co[0]) and third(b.co, b.handle_left, b.co[0] - a.co[0])
            for a, b in zip(keys, keys[1:])
        )

    @staticmethod
    def _rate() -> float:
        """The scene's frames a second."""
        import bpy

        render = bpy.context.scene.render
        return float(render.fps / (render.fps_base or 1.0))

    @staticmethod
    def _spoken(driver: Any, names: Sequence[str]) -> Optional[str]:
        """What *driver* computes over its variables *names*, as a Python expression."""
        kind = str(driver.type)
        if kind == "SCRIPTED":
            return driver.expression.strip() or None
        if not names:
            return None
        joined = " + ".join(names)
        return {
            "SUM": joined,
            "AVERAGE": f"({joined}) / {len(names)}",
            "MIN": f"min({', '.join(names)})",
            "MAX": f"max({', '.join(names)})",
        }.get(kind)

    @classmethod
    def _worded(cls, driver: Any, depth: int = 0) -> Tuple[Optional[str], List[Any]]:
        """``(expression, variables)``: what *driver* computes (:meth:`_spoken`), over what
        it reads, each piece of its math that the builder set apart (``_express``) taken
        back in, through the key curve that gives it (``_keys_apart``, :class:`_Keys`), and
        what holds a channel within its limits left out (:meth:`_unlimited`). No expression
        where two of its pieces call two things by one name."""
        read = {var.name: var for var in driver.variables}
        text, pieces = cls._spoken(driver, list(read)), {}
        text = cls._unlimited(text, driver.variables) if text else text
        for name, var in list(read.items()) if text else ():
            target = var.targets[0]
            if var.type != "SINGLE_PROP" or getattr(target.id, "bl_rna", None) is None or target.id.get("rig_graph") != _RigGraphNetworksInternal.MATH:
                continue
            anim = target.id.animation_data
            held = anim.drivers.find(target.data_path) if anim is not None else None
            keyed = [held] if held is not None else [fc for fc in Fcurves.get_fcurves([target.id]) if fc.data_path == target.data_path]
            curves = Fcurves.get_key_curves(keyed)
            if held is None and not curves or depth >= 64:  # a number, or pieces read in a ring
                continue
            piece, over = cls._worded(held.driver, depth + 1) if held is not None else (_RigGraphNetworksInternal.NOW, [])
            if piece is not None and curves:
                piece, over = f"keyed({name}, {piece})", [*over, _Keys(name, curves[0])]
            del read[name]
            if piece is None or any(cls._reads(read.setdefault(v.name, v)) != cls._reads(v) for v in over):
                return None, list(driver.variables)
            pieces[name] = f"({piece})"
        return (ptk.RigExpr.inlined(text, pieces) if pieces else text), list(read.values())

    @classmethod
    def _played_by(cls, var: Any) -> Any:
        """The driver variable *var*, or, where it reads a channel of the empty that plays the own channels
        of a node, one that reads that channel of the node's."""
        read = cls._channel_of(var)
        owner = cls._twin_of(read[0]) if read is not None and read[0] == read[0].id_data and read[0].get("rig_graph") == _RigGraphNetworksInternal.HEAD else None
        if owner is None:
            return var
        stem = "" if owner == owner.id_data else f"{owner.path_from_id()}."
        target = SimpleNamespace(id=owner.id_data, id_type="OBJECT", data_path=f"{stem}{read[1]}[{read[2]}]", bone_target="", transform_type="", transform_space="", rotation_mode="")
        return SimpleNamespace(name=var.name, type=var.type, targets=[target])

    @classmethod
    def _evened(cls, text: Optional[str], variables: Sequence[Any]) -> Tuple[Optional[str], List[Any]]:
        """*text* over *variables*, each that reads an *Average Scale* worked out of the three sizes it is
        of (``ptk.RigExpr.mean_size``). Blender tells it by the volume of the matrix read, whose sign
        it has, but for what hangs under nothing read in *Local Space* (measured in 5.1). One that reads
        an own channel of a node off the empty that plays it (``RigGraphBuilder._play_own``) reads that node's."""
        named, held, said = {var.name for var in variables}, [], {}
        for var in map(cls._played_by, variables):
            target = var.targets[0] if var.type == "TRANSFORMS" else None
            if text is None or getattr(target, "transform_type", "") != "SCALE_AVG" or target.id is None:
                held.append(var)
                continue
            axes = [_Axis(next(name for name in (f"{var.name}_{axis.lower()}{at or ''}" for at in itertools.count()) if name not in named), var, axis) for axis in "XYZ"]
            named.update(axis.name for axis in axes)
            held += axes
            mean = ptk.RigExpr.mean_size(*(axis.name for axis in axes))
            alone = target.transform_space == "LOCAL_SPACE" and not target.bone_target and target.id.parent is None
            said[var.name] = f"abs({mean})" if alone else f"({mean})"
        return (ptk.RigExpr.inlined(text, said) if said else text), held

    @classmethod
    def _curved(cls, fc: Any) -> Tuple[Optional[str], List[Any], List[Tuple[float, ...]], Tuple[str, str]]:
        """``(expression, variables, points, past)``: what the driver *fc* computes
        (:meth:`_worded`), what its F-curve's modifiers make of that taken in, and the keys that
        is mapped through still (``RigUtils._driver_curve``). No expression where one of them
        does what none says."""
        text, variables = cls._evened(*cls._worded(fc.driver))
        curve = RigUtils._driver_curve(fc)
        if curve is None or text is None:
            return None, variables, [], ("", "")
        math_of, points, past = curve
        return (text if math_of == "{0}" else math_of.format(f"({text})")), variables, points, past

    @classmethod
    def _unlimited(cls, text: str, variables: Sequence[Any]) -> str:
        """*text* less how it holds what it reads within the limits of the channel it reads
        (``RigUtils.within``): the channel's own say it, in the other app too."""
        for var in variables:
            read = cls._channel_of(var)
            held = SettingPlugs.within(var, *read, variables) if read is not None else var.name
            if held != var.name:
                text = ptk.RigExpr.swapped(text, held, var.name)
        return text

    @classmethod
    def _channel_of(cls, var: Any) -> Optional[Tuple[Any, str, int]]:
        """``(owner, path, index)`` of the own channel, of an object or a pose bone, the driver
        variable *var* reads by its property: as it is set. ``None`` where it reads none."""
        target = var.targets[0] if var.type == "SINGLE_PROP" else None  # what words read beside the variables has none
        held = re.match(r"^(?:(.*)\.)?(location|rotation_euler|scale)\[(\d)\]$", RigUtils._target_path(target)) if target is not None else None
        if held is None or getattr(target, "id", None) is None:
            return None
        in_bone = cls._IN_BONE.match(f"{held[1]}.") if held[1] else None
        owner = target.id.pose.bones.get(in_bone[1]) if in_bone and getattr(target.id, "pose", None) else None if held[1] else target.id
        return (owner, held[2], int(held[3])) if owner is not None and hasattr(owner, "constraints") else None

    @classmethod
    def read_past(cls, driver: Any) -> List[Tuple[Any, str, int]]:
        """``(owner, path, index)`` of each own channel *driver* reads as it is set, held by no
        limits, where the owner's own hold it (``RigUtils.within``): another app's, which hold
        what a reader is given too, let it read no further than they reach."""
        out = []
        for var in driver.variables:
            read = cls._channel_of(var)
            held = SettingPlugs.within(var, *read, driver.variables) if read is not None else var.name
            if held != var.name and (driver.type != "SCRIPTED" or ptk.RigExpr.swapped(driver.expression, held, var.name) == driver.expression):
                out.append(read)
        return out

    @staticmethod
    def _reads(var: Any) -> Tuple[Any, ...]:
        """What a driver variable reads, as comparable data."""
        return var.name, var.type, var.keys if var.type == _Keys.type else None, [(t.id, t.bone_target, RigUtils._target_path(t), t.transform_type, t.transform_space) for t in var.targets]

    def _read_by(self, text: Optional[str], variables: Sequence[Any]) -> Dict[str, Optional[Dict[str, Any]]]:
        """``{name: the graph's source}`` of all that a driver's words *text* read: each of
        its *variables* (:meth:`_var_source`), and the frame its scene stands at
        (``ptk.RigGraph.CLOCK``), Blender's own word where no variable is called that."""
        sources = {var.name: self._var_source(var) for var in variables}
        now = _RigGraphNetworksInternal.NOW
        if text and now not in sources and re.search(rf"\b{now}\b", text):
            sources[now] = dict(ptk.RigGraph.CLOCK)
        return sources

    #: What of a scene is the frame it stands at.
    _NOW = ("frame_current", "frame_current_final", "frame_float")

    def _var_source(self, var: Any) -> Optional[Dict[str, Any]]:
        """The graph source a driver variable reads: a plug, the distance two points stand
        apart (or the ``turn`` between two nodes, which ``told_apart`` tells the graph), or
        where a node stands (:meth:`_read_place`); ``None`` for
        what no plug names. A scene's own frame is the clock's (``ptk.RigGraph.CLOCK``)."""
        if var.type == _Keys.type:
            return {"keys": var.keys}
        if var.type == "CONTEXT_PROP" or getattr(var.targets[0], "id_type", "") == "SCENE":
            return dict(ptk.RigGraph.CLOCK) if var.targets[0].data_path in self._NOW else None
        if getattr(var.targets[0].id, "bl_rna", None) is not None and var.targets[0].id.get("rig_graph") == _RigGraphNetworksInternal.PLACE:
            return self._stood_place(var)
        counted = self._counted.get(getattr(var.targets[0].id, "name_full", ""))
        if counted is not None and var.type == "TRANSFORMS":
            return dict(counted) if var.targets[0].transform_type == "LOC_X" else None
        if var.type == "TRANSFORMS" and not self._reads_channel(var.targets[0]):
            return self._read_place(var.targets[0])
        if var.type in ("LOC_DIFF", "ROTATION_DIFF"):
            turned = var.type == "ROTATION_DIFF"  # which Blender reads in the world whatever its space
            ends = [self._anchor_id(t.id, getattr(t, "bone_target", "")) for t in var.targets[:2]]
            if not all(ends) or not turned and not all(map(self._in_world, var.targets[:2])):
                return None
            return {"measure": "turn" if turned else "distance", "id": ends[0], "to": ends[1]}
        if var.type == "SINGLE_PROP":  # a number of a matrix
            number = self._MATRIX.match(str(var.targets[0].data_path))
            if number is not None:
                return self._read_number(var.targets[0].id, number)
            if str(var.targets[0].data_path).endswith(f'.{_RigGraphNetworksInternal._BESIDE}"]'):  # the driver's own keyed number
                keyed = self._keyed(var.targets[0].id, str(var.targets[0].data_path))
                if keyed is not None:
                    return {"weight": keyed}
        plug = self._var_plug(var)
        return {"plug": plug} if plug else None

    @staticmethod
    def _tangents(fc: Any) -> List[Tuple[float, float]]:
        """The way *fc* goes into and out of each of its keys, as a ``curve`` states one:
        an angle whose tangent is the slope over the frames in a second."""
        import bpy

        render, keys = bpy.context.scene.render, fc.keyframe_points
        fps = render.fps / (render.fps_base or 1.0)

        def angle(a: Any, b: Any) -> float:
            return math.degrees(math.atan((b[1] - a[1]) / (b[0] - a[0]) / fps)) if b[0] != a[0] else 0.0

        spans = [
            (angle(a.co, b.co),) * 2 if a.interpolation == "LINEAR" else (angle(a.co, a.handle_right), angle(b.handle_left, b.co))
            for a, b in zip(keys, keys[1:])
        ]
        if not spans:
            return [(0.0, 0.0)] * len(keys)

        def past(key: Any, near: Any, handle: Any, span: float) -> float:
            """The way the curve goes past an end key: along its outer handle, or a straight
            key's end span; a stepped key holds."""
            return {"CONSTANT": 0.0, "LINEAR": span}.get(key.interpolation, angle(*sorted((key.co, handle), key=lambda p: p[0])))

        first = past(keys[0], keys[1], keys[0].handle_left, spans[0][0])
        final = past(keys[-1], keys[-2], keys[-1].handle_right, angle(keys[-2].co, keys[-1].co))
        return list(zip([first, *(into for _out, into in spans)], [*(out for out, _into in spans), final]))

    @staticmethod
    def _driven_by(fc: Any) -> Tuple[Any, ...]:
        """What a driver computes, as comparable data."""
        cls = _RigGraphExtractorInternal
        text, variables, _points, past = cls._curved(fc)
        return (
            fc.driver.type,
            text,
            [cls._reads(var) for var in variables],
            [(tuple(k.co), k.interpolation) for k in fc.keyframe_points],
            past,
        )

    # ---- deformer bindings --------------------------------------------------
    def _read_skin(self, obj: Any) -> None:
        """An ARMATURE modifier -> one ``points/skin`` record: the BINDING
        (which bones deform this object -- the deform bones its vertex groups
        name, or every deform bone when it has none), never the weights, which
        travel with the carrier. Mirror of the Maya extractor's skinCluster
        reader: the deformer edge is a graph edge, so a rig whose skin did not
        travel is incomplete rather than "complete" at its controls (schema
        15.6)."""
        for mod in getattr(obj, "modifiers", ()):
            if mod.type != "ARMATURE" or mod.object is None:
                continue
            self._count("armature_modifier")
            armature = mod.object
            groups = {g.name for g in getattr(obj, "vertex_groups", ())}
            bones = [
                b
                for b in armature.data.bones
                if b.use_deform and (not groups or b.name in groups)
            ]
            label = f"{obj.name}.{mod.name}"
            if not bones:
                self._opaque("armature_modifier", label, [self._ensure_node(obj)])
                continue
            self._emit(
                "points",
                "skin",
                {"id": self._ensure_node(obj), "points": "all"},
                [
                    {"id": self._ensure_bone(arm, arm.data.bones[name]), "role": "influence"}
                    for arm, name in (StandIns.joint(armature, b.name) for b in bones)
                ],
                {"geometry": self._GEOMETRY_KIND.get("SURFACE" if NurbsCage.of(obj) is not None else obj.type, "mesh")},
                [f"armature_modifier:{label}"],
            )

    def _var_plug(self, var: Any) -> Optional[str]:
        """``<id>.<channel>`` for a one-target driver variable, or None. A transform
        variable reads its target's matrix, so it names the node's channel only where
        that matrix is told as the channels are (:meth:`_in_own_space`)."""
        target = var.targets[0]
        source = getattr(target, "id", None)
        if source is None:
            return None
        if var.type == "TRANSFORMS":
            carried = self._outputs.get(getattr(source, "name_full", ""))
            if carried is not None and target.transform_type in self._CARRIED:  # a program's output
                return f"{carried[0]}.O[{3 * carried[1] + self._CARRIED[target.transform_type]}]"
            channel = self._VAR_CHANNEL.get(str(target.transform_type))
            node_id = self._anchor_id(source, getattr(target, "bone_target", ""))
            return f"{node_id}.{channel}" if channel and node_id and self._reads_channel(target) else None
        if var.type == "SINGLE_PROP":
            path = RigUtils._target_path(target)
            indexed = re.match(r"^(.*)\[(\d+)\]$", path)
            if indexed:
                return self._plug_at(source, indexed.group(1), int(indexed.group(2)), declare=True)
            return self._plug_at(source, path, None, declare=True)
        return None

    def _stood_place(self, var: Any) -> Optional[Dict[str, Any]]:
        """The ``place`` measure *var* reads off a builder's empty that stands there
        (``_RigGraphNetworksInternal._place_stand``): the node it copies, in the space it
        copies it in, the constants between told in each one's own frame."""
        target, stand = var.targets[0], var.targets[0].id
        number = self._MATRIX.match(str(target.data_path)) if var.type == "SINGLE_PROP" else None
        if number is not None:
            part = self._numbered(number)
            if part is None:
                return None
        elif var.type == "SINGLE_PROP" and str(target.data_path).startswith(f'["{_RigGraphNetworksInternal.ANGLES}"]['):
            return self._angle_stood(stand, int(str(target.data_path)[-2]))
        elif var.type == "SINGLE_PROP":  # a number of a turn, a shear or a size, which an empty beside it holds
            held, anim = re.match(r'^\["(\w+)\.([rqhs][xyzw])"\]$', str(target.data_path)), stand.animation_data
            read = [one.targets[0].id for fc in (anim.drivers if anim else ()) for one in fc.driver.variables if one.targets[0].id != stand]
            if held is None or not read:
                return None
            part, stand = {"part": held[2], **({"order": held[1]} if held[2][0] == "r" else {})}, self._taken_apart(read[0])
        else:
            part, stand = self._part_read(target), self._taken_apart(stand)
            if part is None:
                return None
        held = next((con for con in stand.constraints if con.type == "COPY_TRANSFORMS"), None)
        if held is None or held.target is None:
            return None
        if var.type == "TRANSFORMS" and self._told_in_bone(held):
            channel = self._VAR_CHANNEL.get(str(target.transform_type))
            node = self._anchor_id(held.target)
            return {"plug": f"{node}.{channel}"} if channel and node else None
        node, within = self._stands_for(held.target, held.subtarget)
        frame, space = stand.matrix_parent_inverse if RigRoot.above(stand) is not None else None, {}
        if held.target_space == "CUSTOM":
            space["space"], beside = self._stands_for(held.space_object, held.space_subtarget)
            frame = beside.inverted() if frame is None else frame @ beside.inverted()
        return {"measure": "place", "id": node, **space, **self._besides_of(within, frame), **part}

    @staticmethod
    def _taken_apart(stand: Any) -> Any:
        """The empty that *stand* is turned as Maya takes its turn from
        (``_RigGraphNetworksInternal._place_told``); *stand* itself where it is no such one."""
        anim = stand.animation_data
        turned = next((fc for fc in anim.drivers if fc.data_path == "rotation_euler"), None) if anim else None
        return stand if turned is None else turned.driver.variables[0].targets[0].id

    @staticmethod
    def _told_in_bone(held: Any) -> bool:
        """Whether an empty stands, by its constraint *held*, where the channels of the object it
        copies say that stands in the bone it hangs on (``_RigGraphNetworksInternal._told_in_bone``)."""
        from mathutils import Matrix

        obj, over = held.target, held.space_object
        if held.subtarget or held.target_space != "CUSTOM" or over is None or obj.parent_type != "BONE" or over.get("rig_graph") != _RigGraphNetworksInternal.FRAME:
            return False
        if (over.parent, over.parent_bone) != (obj.parent, obj.parent_bone):
            return False
        counts = RigUtils.rest_under(over).inverted() @ RigUtils.rest_under(obj) @ Matrix.Translation(obj.delta_location)
        return ptk.RigVerify.worst(abs(a - float(i == j)) for i, row in enumerate(counts) for j, a in enumerate(row)) < 1e-5

    def _angle_stood(self, holder: Any, index: int) -> Optional[Dict[str, Any]]:
        """The plug of the angle about the axis *index* that a builder's empty *holder* tells of a
        node a constraint turns (``RigGraphBuilder._angle_held``)."""
        turned = (NodeUtils.linked(holder.get(_RigGraphNetworksInternal.OF)) or (False, {}))[1].get("0")
        if turned is None:
            return None
        plug = self._plug_at(turned.id_data, "rotation_euler" if turned == turned.id_data else f"{turned.path_from_id()}.rotation_euler", index)
        return {"plug": plug} if plug else None

    #: A number of where an object stands, or of where a bone does in its armature.
    _MATRIX = re.compile(r'^(?:matrix_world|pose\.bones\["((?:[^"\\]|\\.)*)"\]\.matrix)\[(\d)\]\[(\d)\]$')

    @staticmethod
    def _numbered(number: Any) -> Optional[Dict[str, str]]:
        """The part of a ``place`` a path to one number of a matrix (:attr:`_MATRIX`) reads:
        of one of its axes, or of where it stands; ``None`` for one that never changes."""
        own, axis = int(number[2]), int(number[3])
        return {"part": ("t" if own == 3 else f"m{'xyz'[own]}") + "xyz"[axis]} if axis < 3 else None

    @staticmethod
    def _bone_named(number: Any) -> str:
        """The bone whose matrix a path to one number (:attr:`_MATRIX`) is of; "" for none."""
        return (number[1] or "").replace('\\"', '"').replace("\\\\", "\\")

    def _read_number(self, source: Any, number: Any) -> Optional[Dict[str, Any]]:
        """One *number* of the matrix of *source* (or of a bone of its) as the graph's
        ``place`` measure: in the world, a bone's in its armature."""
        bone, part = self._bone_named(number), self._numbered(number)
        node = self._anchor_id(source, bone) if part is not None else None
        space = {"space": self._anchor_id(source)} if bone else {}
        return {"measure": "place", "id": node, **space, **part} if node and all(space.values()) else None

    def _stands_for(self, target: Any, bone: str) -> Tuple[Optional[str], Any]:
        """``(node, constant)``: the node *target* (its *bone*) stands for, and where it stands
        in that one's own frame: a builder's frame's, else none."""
        from mathutils import Matrix

        within = Matrix.Identity(4)
        while target.get("rig_graph") == _RigGraphNetworksInternal.FRAME and RigRoot.above(target) is not None:
            within = self._held_frame(target) @ within
            target, bone = RigUtils.hangs_on(target)
        return self._anchor_id(target, bone), within

    def _stood_at(self, held: Any) -> Tuple[Any, str]:
        """``(object, bone)``: what an object given by name alone (a socket's) stands at: *held*, or
        of a builder's helper the bone that one is held at. A derived node (``#name``) is itself,
        whatever holds it."""
        first = next(iter(held.constraints), None) if held is not None and held.get("rig_graph") == _RigGraphNetworksInternal.HELPER else None
        if held is None or held.name_full in self._derived_ids or getattr(first, "subtarget", None) is None:
            return held, ""
        return first.target, first.subtarget

    def _reads_channel(self, target: Any) -> bool:
        """Whether a transform variable's *target* reads a channel as its node holds it: in the
        space the channels are told in (:meth:`_in_own_space`), and of a turn the node's own
        angles, which Blender tells nearest them where the variable's mode is *Auto* (one that
        turns by a quaternion, or about an axis, has none); a program's output is read as it is.
        A derived node (``#name``) holds none: it is where it stands. So is one that a constraint
        or an IK moves beside its channels, where the variable reads it so moved."""
        source = getattr(target, "id", None)
        if source is None or getattr(source, "name_full", "") in self._outputs:
            return True
        bone = getattr(target, "bone_target", "")
        if str(self._anchor_id(source, bone)).startswith("#"):
            return False
        if str(target.transform_type).startswith("ROT_") and (str(target.rotation_mode) != "AUTO" or len(_RigGraphNetworksInternal._mode_of(source, bone)) != 3):
            return False
        if str(target.transform_space) != "TRANSFORM_SPACE" and self._moved_beside(source, bone) and self._read_place(target) is not None:
            return False
        return self._in_own_space(source, target)

    @staticmethod
    def _moved_beside(source: Any, bone: str) -> bool:
        """Whether a constraint, or an IK, moves *source* (its *bone*) beside its own channels."""
        held = source.pose.bones[bone] if bone else source
        return any(not con.mute for con in RigUtils.rig_constraints(held)) or bool(bone) and RigUtils.in_ik(source, bone)

    def _part_read(self, target: Any) -> Optional[Dict[str, Any]]:
        """The part of a ``place`` a transform variable's *target* reads: an angle in the order it
        says, by Blender's own pick of its spelling (``ptk.RigProgram.PICKS``), nearest the
        node's own where the order is that node's (*Auto*); a quaternion's number; or the turn's
        twist about the axis it names. ``None`` for what no part says (an average size, the
        swing beside a twist)."""
        read, mode = str(target.transform_type), str(target.rotation_mode)
        head, _under, axis = read.rpartition("_")
        axis = axis.lower()
        if len(axis) != 1:
            return None
        if head != "ROT":
            return {"part": {"LOC": "t", "SCALE": "s"}[head] + axis}
        if mode == "QUATERNION":
            return {"part": f"q{axis}", "pick": ptk.RigGraph.WRAPPED}
        if mode.startswith("SWING_TWIST_"):
            return {"part": f"a{axis}"} if mode[-1].lower() == axis else None
        if axis == "w":
            return None
        own = _RigGraphNetworksInternal._mode_of(target.id, getattr(target, "bone_target", "")) if mode == "AUTO" else ""
        order = own if len(own) == 3 else "XYZ" if own else mode  # one that turns by a quaternion is told in XYZ
        return {"part": f"r{axis}", "order": order.lower(), "pick": ptk.RigGraph.NEAR if len(own) == 3 else ptk.RigGraph.WRAPPED}

    def _read_place(self, target: Any) -> Optional[Dict[str, Any]]:
        """A transform variable's *target* that reads no channel of its node as the graph's
        ``place`` measure of it: where it stands in the world (the graph's is Blender's here, so
        no ``frame`` stands between), or, of a turn alone, in what it hangs under, less how it
        rests there. ``None`` where no measure says it."""
        source, bone, space = getattr(target, "id", None), getattr(target, "bone_target", ""), str(target.transform_space)
        rest = getattr(getattr(source, "data", None), "bones", {}).get(bone) if bone else None
        part = self._part_read(target) if source is not None and (rest is not None or not bone) else None
        if part is None:
            return None
        place = {"measure": "place", "id": self._anchor_id(source, bone)}
        if space == "WORLD_SPACE" or not bone and RigRoot.above(source) is None and space == "TRANSFORM_SPACE" and not RigUtils.rig_constraints(source):
            return {**place, **part} if place["id"] else None
        held = source.pose.bones[bone] if bone else source
        if part["part"][0] not in "rqa" or space == "TRANSFORM_SPACE" and any(not con.mute for con in RigUtils.rig_constraints(held)):
            return None
        if bone:
            if not rest.use_inherit_rotation:
                return None
            above = self._anchor_id(source, rest.parent.name if rest.parent else "")
            hung = rest.matrix_local if rest.parent is None else rest.parent.matrix_local.inverted() @ rest.matrix_local
        elif RigRoot.above(source) is not None and source.parent_type == "OBJECT":
            above, hung = self._anchor_id(source.parent), source.matrix_parent_inverse
        else:
            return None
        if not place["id"] or not above:
            return None
        return {**place, "space": above, **self._besides_of(None, hung.to_3x3().normalized().to_4x4().inverted()), **part}

    @staticmethod
    def _in_own_space(source: Any, target: Any) -> bool:
        """Whether a transform variable reads *source* where its own channels are told:
        in its parent's space, which is the world for an object under nothing. A bone, or
        an object under a parent, read in the world is no channel of its node; nor is a
        parentless object's local space where it is turned (Blender takes its own turn
        out of that one, which leaves its size)."""
        space, alone = str(target.transform_space), not getattr(target, "bone_target", "") and getattr(source, "parent", None) is None
        if space == "WORLD_SPACE":
            return alone
        sized = str(target.transform_type).startswith("SCALE_")
        return not (space == "LOCAL_SPACE" and alone and not sized and source.matrix_world.to_quaternion().angle > 1e-6)

    @staticmethod
    def _in_world(target: Any) -> bool:
        """Whether the place a distance variable's *target* reads is where it stands in the world:
        in its own space too, for an object under nothing that no constraint moves."""
        source, space = target.id, str(target.transform_space)
        if space == "WORLD_SPACE":
            return True
        moved = space == "LOCAL_SPACE" and any(not con.mute for con in source.constraints)
        return not getattr(target, "bone_target", "") and RigRoot.above(source) is None and not moved and not any(source.delta_location)

    def _var_apart(self, var: Any) -> float:
        """How far what a transform variable reads stands from its node's translate: an
        object's Delta Location is in the place such a variable reads and none of its
        Location (the pivot a node from Maya stands at, RIG_GRAPH_SCHEMA 15.25)."""
        target = var.targets[0] if var.type == "TRANSFORMS" else None
        source, read = getattr(target, "id", None), str(getattr(target, "transform_type", ""))
        if source is None or getattr(target, "bone_target", "") or not read.startswith("LOC_"):
            return 0.0
        if getattr(source, "name_full", "") in self._outputs or not hasattr(source, "delta_location"):
            return 0.0
        return float(source.delta_location["XYZ".index(read[-1])])

    def _over_plugs(self, expr: str, variables: Sequence[Any]) -> str:
        """*expr* over what each variable's plug holds, where a variable reads more than
        its plug does (:meth:`_var_apart`), holds it in another unit, or is a hide flag, whose
        plug says what shows."""
        apart = {var.name: (1.0, -self._var_apart(var)) for var in variables if abs(self._var_apart(var)) > 1e-12}
        flags = [var.name for var in variables if var.type == "SINGLE_PROP" and self._flagged(var.targets[0].id, str(var.targets[0].data_path)) is not None]
        apart.update(dict.fromkeys(flags, (-1.0, 1.0)))
        for var in variables if any(var.type == "SINGLE_PROP" for var in variables) else ():
            held = self._own_number(var.targets[0].id, str(var.targets[0].data_path)) if var.type == "SINGLE_PROP" else None
            held = held or (self._held_at.get((var.targets[0].id.as_pointer(), RigUtils._target_path(var.targets[0]), 0)) if var.type == "SINGLE_PROP" else None)
            if held is not None and held[2:] != (1.0, 0.0):  # held here in another unit than it is told in
                apart[var.name] = held[2:]
        return ptk.RigExpr.through(expr, apart) if apart else expr

    #: A path into one of an armature's pose bones: the bone's name, then the rest.
    _IN_BONE = re.compile(r'^pose\.bones\["((?:[^"\\]|\\.)*)"\]\.?(.*)$')
    #: A slot of a vector property: ``["name"][k]``, or ``["name"]`` with its index apart.
    _SLOT = re.compile(r'^\["((?:[^"\\]|\\.)*)"\](?:\[(\d+)\])?$')

    def _data_owner(self, data: Any) -> Any:
        """The first object holding *data*: the one its node is read as, of those read if
        any is. The scene is walked once per extract, not once per driver."""
        import bpy

        if self._owners is None:
            self._owners = {}
            read = set(self._scope)
            for obj in sorted(bpy.data.objects, key=lambda obj: obj not in read):
                if obj.data is not None:
                    self._owners.setdefault(obj.data, obj)
        return self._owners.get(data)

    def _own_number(self, data: Any, path: str) -> Optional[Tuple[Any, str, float, float]]:
        """``(the first object that draws it, its plug's channel, what its number is times there,
        what it is more)`` of the property *path* of *data*: a light's or a camera's, a mesh's
        ``Key``, or an object by what deforms it, that is a number of its own
        (``ptk.RigNode.STATED``); ``None`` for any other."""
        if not hasattr(data, "as_pointer"):
            return None
        ends = self._limit_plugs(data, path)
        if ends:
            return ends[0]
        if data not in self._numbered_data:
            self._numbered_data.add(data)
            kind = getattr(data, "id_type", "")
            obj = data if kind == "OBJECT" else self._data_owner(data.user if kind == "KEY" else data)
            for at, (word, times) in _RigGraphNetworksInternal.numbers_of(obj).get(data, {}).items():
                self._held_at[data.as_pointer(), at, 0] = obj, f"{ptk.RigNode.STATED}.{word}", times, 0.0
        return self._held_at.get((data.as_pointer(), path, 0))

    def _limit_plugs(self, data: Any, path: str) -> List[Tuple[Any, str, float, float]]:
        """As :meth:`_own_number`, each plug (``ptk.RigNode.LIMIT``) that the property *path* of
        *data* is of the object, or the pose bone, whose own channels it limits: both of a
        switch of the two ends of a turn."""
        found = SettingPlugs.at(data, path) if "constraints[" in path or path.endswith('"]') and "." in path else None
        out = []
        for channel, index, end, switch in RigUtils.limit_ends(*found) if found is not None else ():
            _con, _setting, times, plus = RigUtils.limit_setting(found[0], channel, index, end, switch)
            out.append((found[0], ptk.RigGraph.limit_on(self._CHANNEL_OF[channel, index], end, switch), 1.0 / times, -plus / times))
        for held in out[:1]:
            self._held_at[data.as_pointer(), path, 0] = held
        return out

    def _drawn_by(self, data: Any) -> Optional[Tuple[Any, str]]:
        """``(object, bone name)`` of the node that draws *data*, whose properties are that
        node's plugs ``drawn.<attribute>`` (``ptk.RigNode.DRAWN``): the first object holding
        it, or the first bone that object is the shape of; ``None`` where nothing does."""
        import bpy

        owner = self._data_owner(data) if data is not None else None
        if owner is None:
            return None
        if self._wearers is None:
            self._wearers = {}
            for obj in bpy.data.objects:
                for pose in obj.pose.bones if obj.pose else ():
                    if pose.custom_shape is not None:
                        self._wearers.setdefault(pose.custom_shape, (obj, pose.name))
        return self._wearers.get(owner, (owner, ""))

    def _flagged(self, held: Any, path: str) -> Optional[Tuple[Any, str]]:
        """``(object, bone name)`` of the node that *path* of the object *held* hides, where
        it is one of the node's hide flags (``NodeSwitches.flags``); ``None`` for any other
        path, or what is no object."""
        named = self._IN_BONE.match(path)
        bone = named.group(1).replace('\\"', '"').replace("\\\\", "\\") if named else ""
        if not hasattr(held, "constraints") or bone and getattr(getattr(held, "data", None), "bones", {}).get(bone) is None:
            return None
        return (held, bone) if path in NodeSwitches.flags(held, bone)[1] else None

    def _flag_plug(self, node: Tuple[Any, str]) -> Optional[str]:
        """The switch the hide flags of *node* are: its own, or that of what it draws where
        they hide that alone (``NodeSwitches.alone``). ``None`` where they read more than one
        thing: no one switch says that."""
        obj, bone = node
        if NodeSwitches.reads(obj, bone) is not None:
            return None
        if self._kids is None:
            self._kids = NodeSwitches.kids()
        node_id = self._ensure_bone(obj, obj.data.bones[bone]) if bone else self._ensure_node(obj)
        return f"{node_id}.{f'{ptk.RigNode.DRAWN}.' if NodeSwitches.alone(obj, bone, self._kids) else ''}{ptk.MaNodes.SHOWN}"

    #: What moves a node by no channel a plug names: a constraint's own setting, a turn held
    #: another way, a change kept apart, a limit of a solve.
    _MOVES = re.compile(r"(?:constraints\[|location|rotation|scale|delta_|ik_|lock_)")

    def _unplugged(self, obj: Any, path: str) -> Union[str, List[str]]:
        """What the data *path* of *obj*, which no plug names (:meth:`_plug_at`), is a setting
        of: the id of the bone or the object it moves, or a number of it."""
        bone, rest = self._IN_BONE.match(path), path
        held = obj.data.bones.get(bone.group(1).replace('\\"', '"').replace("\\\\", "\\")) if bone is not None else None
        if held is not None:
            rest = bone.group(2)
        node_id = self._ensure_bone(obj, held) if held is not None else self._ensure_node(self._stands_by(obj) or obj)
        return [node_id] if self._MOVES.match(rest) else f"{node_id}.{ptk.UsdLayers.spelled(rest)}"

    def _plug_at(self, obj: Any, path: str, index: Optional[int], declare: bool = False) -> Optional[str]:
        """``<id>.<channel>`` the data *path* (and array *index*) of *obj* names: a transform
        channel or a property of its own, of the object or of one of its bones; None for
        anything else. *declare* states the property on its node: it is read there, so a number
        held in another unit than its plug's is none. A hide flag is what
        :meth:`_flag_plug` says."""
        owner = self._beneath.get(obj.name_full) if Beneath.is_one(obj) else None
        if owner is not None:  # the same channel of its node, which holds more there
            share = Beneath.share(owner, obj, path, index or 0)
            if share is None:  # its node takes nothing of it
                return None
            plug = self._plug_at(owner.id_data, path if owner == owner.id_data else f"{owner.path_from_id()}.{path}", index)
            if plug is not None:
                self._over_own[plug] = {"blend": share, "blend_adds": 1.0 if path == "scale" else 0.0}
            return plug
        flagged = self._flagged(obj, path)
        if flagged is not None:
            return self._flag_plug(flagged)
        if getattr(obj, "id_type", None) == "ARMATURE":
            return None
        if getattr(obj, "bl_idname", None) == "ShaderNodeTree":  # a material's (``MatManifest.plugs``)
            held = self._held_at.get((obj.as_pointer(), self._by_place(obj, path), index or 0))
            return f"{self._material_id(held[0])}.{held[1]}" if held and not (declare and held[2:] != (1.0, 0.0)) else None
        holder, node_id, rest, drawn = obj, None, path, ""
        limits = self._limit_plugs(obj, path)
        if limits:  # an end of a limit of its own, or of its bone's
            owner = limits[0][0]
            return f"{self._ensure_node(obj) if owner == obj else self._ensure_bone(owner.id_data, owner.bone) if getattr(owner, 'bone', None) is not None else self._ensure_node(owner)}.{limits[0][1]}"
        if "constraints[" in path:  # a number of a constraint, which something else reads
            return self._number_plug(obj, path) if declare else None
        held = self._own_number(obj, path) if path.startswith("modifiers[") or not hasattr(obj, "constraints") else None
        if held:  # a light's, a camera's or a mesh's own number, or one of what deforms it
            return f"{self._ensure_node(held[0])}.{held[1]}"
        if not hasattr(obj, "constraints"):  # an object's data: what its node draws
            by = self._drawn_by(obj) if path.startswith('["') else None
            if by is None:
                return None
            node_id, drawn = self._ensure_bone(by[0], by[0].data.bones[by[1]]) if by[1] else self._ensure_node(by[0]), f"{ptk.RigNode.DRAWN}."
        bone = self._IN_BONE.match(path)
        if bone is not None:
            name = bone.group(1).replace('\\"', '"').replace("\\\\", "\\")
            held = getattr(getattr(obj, "data", None), "bones", None)
            if held is None or held.get(name) is None:
                return None
            holder, node_id, rest = obj.pose.bones[name], self._ensure_bone(obj, held[name]), bone.group(2)
        slot = self._SLOT.match(rest)
        held = holder.get(slot.group(1)) if slot is not None else None
        if held is not None and not isinstance(held, str) and hasattr(held, "__len__") and not hasattr(held, "keys"):
            at = slot.group(2) if slot.group(2) is not None else index
            if at is None or not 0 <= int(at) < len(held):
                return None  # the vector whole: a plug names one slot
            said = Properties.about(holder, slot.group(1))
            plug = ptk.MaText.parts_of(Properties.attr(holder, slot.group(1)), len(held), bool(said.get("color")))[int(at)]
            self._ensure_attr(holder, slot.group(1), node_id, slot=(plug, int(at)))  # read or set: another app calls the part its own way
            return f"{node_id or self._ensure_node(obj)}.{drawn}{plug}"
        if rest == NodeSwitches.DRAWS:  # a locator's
            return f"{node_id or self._ensure_node(obj)}.{NodeUtils.LOCATOR_SHOWN}"
        if rest.startswith('["') and rest.endswith('"]'):
            name = slot.group(1).replace('\\"', '"').replace("\\\\", "\\") if slot is not None else rest[2:-2]
            moved = self._stands_by(holder)
            of = name.rpartition(".")[0] if moved is not None else self.weighs(holder).get(name) if hasattr(holder, "constraints") else None
            if of or moved is not None:  # a constraint's own number: its node's plug, not the holder's
                own = node_id or self._ensure_node(moved or obj)
                called = self._held_at.get((obj.as_pointer(), path, 0), (None, name))[1]  # by another axis there
                plug = f"{self._own_node(f'{own}/{self._spelled(of)}') if of else own}.{called[len(of) + 1 if of else 0:]}"
                self._weighing[plug] = holder, name
                return plug
            if declare:
                self._ensure_attr(holder, name, node_id)
            return f"{node_id or self._ensure_node(obj)}.{drawn}{Properties.attr(holder, name)}"
        channel = self._CHANNEL_OF.get((rest, index))
        if channel is None and bone is not None:  # how it bends, which its joint has by the same name
            name, _bracket, slot = rest.partition("[")
            at = int(slot[:-1]) if slot[:-1].isdigit() else index
            channel = next((said for said, (held, part) in RigUtils.bends().items() if held == name and part in (None, at)), None)
            if channel is not None and declare:
                value = getattr(holder, name)
                self._nodes[node_id].setdefault("attrs", {})[channel] = {"type": "float", "keyable": True, "default": float(value if RigUtils.bends()[channel][1] is None else value[at])}
        if channel is None:
            return None
        return f"{node_id or self._ensure_node(obj)}.{channel}"


class RigGraphExtractor(_RigGraphExtractorInternal, ptk.HelpMixin):
    """Extract a Blender scene's rig logic into a RigGraph document (plain dict).

    Example:
        >>> data = RigGraphExtractor().extract()
        >>> graph = ptk.RigGraph.from_dict(data)
        >>> graph.problems(), graph.coverage()["unaccounted"]
        ([], 0)
    """

    def extract(self, objects: Optional[Sequence[Any]] = None) -> Dict[str, Any]:
        """Read the scene's constraints and drivers into a RigGraph envelope.

        Parameters:
            objects: The objects to read; every object of the scene when
                omitted (a driver outside a selection still moves what is
                inside it, and a partial census cannot promise coverage).

        Returns:
            dict: A ``RigGraph`` document whose ``source.census`` counts every
                constraint type and driver read, each of which appears in some
                record's ``provenance``. One that a fault nobody foresaw left unread is
                ``opaque``, ``unread`` its fault (``ptk.Containment``): what it moves is
                keyed, and the rest is a rig.
        """
        self.faults.left.clear()
        with NodeGroup.unchanged(), RigUtils.read_once():
            return self.faults.whole(lambda: self._read_scene(objects))

    def _read_scene(self, objects: Optional[Sequence[Any]]) -> Dict[str, Any]:
        """:meth:`extract`, read once from the start."""
        import bpy

        self._nodes.clear()
        self._by_id.clear()
        self._records.clear()
        self._census = {}
        self._consumed = set()
        self._twins, self._stood_for, self._bent = {}, {}, {}
        self._ranks, self._parted, self._covered, self._unplayed, self._sharing, self._waited = {}, {}, set(), set(), set(), {}
        self._turners = NodeUtils.turners()
        self._scope: List[Any] = []
        self._spent, self._unseen, self._outputs, self._derived_ids, self._offsets, self._counted = set(), set(), {}, {}, {}, {}
        self._owners = self._wearers = self._kids = self._own_told = None
        objects = list(objects) if objects is not None else self._of_scene()
        objects = [obj for obj in objects if NodeUtils.turned_for(obj) == obj]
        objects += [self._turners[obj] for obj in objects if obj in self._turners]  # each read with what it turns for
        self._scope = objects
        self._held_at, self._besides, self._trees, self._trees_read, self._material_ids = {}, {}, {}, {}, {}
        self._numbered_data: Set[Any] = set()
        self._object_ids = None
        self.notices = []
        self._foreign, self._chords = {}, {}
        self._lets_go, self._numberless, self._weighing, self._numbers, self._rolls, self._played_rolls = {}, {}, {}, {}, {}, None
        self._influences, self._homed, self._named, self._unnamed = {}, {}, set(), {}
        self._flags, self._shared, self._read_at, self._halves = set(), set(), {}, {}
        self._fold_beneath(objects)
        self._fold_characters(objects)  # before its limbs' programs, which it takes in
        self._fold_programs(objects)
        self._fold_stands(objects)  # which a tree may read
        self._fold_matrices(objects)
        self._fold_numbers(objects)
        self._fold_offsets(objects)

        def seen(obj: Any) -> None:  # an aim's up holder is read with the aim
            for holder in (obj, *(obj.pose.bones if obj.pose else ())):
                for con in holder.constraints:
                    if con.type == "TRACK_TO" and con.use_target_z and self._holds_up(con.target) is not None:
                        self._unseen.add(con.target.name_full)
                    self._unseen.update(held.name_full for held in self._ridden_helpers(con))
                    mean = self._aimed_mean(con)  # and the mean of an aim's targets
                    if mean is not None:
                        self._unseen.add(mean.name_full)
                    for stand in (self._pole_stand(con), IkFold.twisted(con)):  # and an IK's stand for a direction, or for its twist
                        if stand is not None:
                            self._unseen.update(held.name_full for held in stand[:2])
                    self._unseen.update(held.name_full for held in IkFold.rolled(con))

        self._one_by_one(objects, "what is held by", seen)
        for obj in objects:  # a mechanism first: what it is made of is read as it
            if obj.type == "ARMATURE":
                self._one_by_one([obj], "the bent chains of", self._fold_bends)
                self._one_by_one([obj], "the laid chains of", self._fold_laid)
                self._one_by_one([obj], "the spline chains of", self._fold_splines)
                self._one_by_one([obj], "the solves that share bones of", self._rank_solves)
                self._one_by_one([obj], "the switched chains of", self._fold_switches)
                self._one_by_one([obj], "the one-bone solves of", self._fold_lone)
                self._one_by_one([obj], "the spline handles of", self._fold_ends)
            elif obj.type == "CURVE":
                self._one_by_one([obj], "the skin of", self._fold_curve_skin)
        solvers = []

        def read(obj: Any) -> None:
            if obj.type == "CAMERA":
                self._one_by_one([obj], "the focus of", self._read_focus)
            if obj.name_full in self._unseen:
                return  # a part of a mechanism read whole
            if NodeUtils.turned_for(obj) != obj:  # what turns an object: its constraints are read as that one's
                drivers(obj)
                return
            if obj.get("rig_graph") == _RigGraphNetworksInternal.MATH:
                return  # pieces of one driver's math: read with it (:meth:`_worded`)
            if obj.type == "ARMATURE" and obj.get("rig_graph") == _RigGraphNetworksInternal.HELPER:
                return  # a builder's curve skin: what it blends is the curve's, stated there
            if self._is_space(obj) or self._is_stand(obj) or self._stands_off(obj) or obj.get("rig_graph") in (_RigGraphNetworksInternal.PLACE, _RigGraphNetworksInternal.FRAME):
                return  # read with what copies it
            stood = self._twin_of(obj)
            if obj.get("rig_graph") == _RigGraphNetworksInternal.HEAD:
                return  # what places the node is on it: read with the node's own (:meth:`_holding`)
            if stood is not None:  # what turns the object is on its twin, in a file of 0.33: read as the object's
                self._twins[self._ensure_node(stood)] = obj
                self._read_held(obj, list(obj.constraints)[1:], self._ensure_node(stood), self._label(obj))
                return
            turner = self._turners.get(obj)
            moving = [*obj.constraints, *(() if turner is None else turner.constraints)]
            if moving:
                owner_id = self._ensure_node(obj)
                if turner is not None:
                    self._twins[owner_id] = turner
                self._read_held(obj, self._unspent(obj), owner_id, self._label(obj))
            if obj.type == "ARMATURE":
                for pb in obj.pose.bones:
                    if pb.bone.get("rig_graph") == _RigGraphNetworksInternal.DRAWN:
                        continue  # where a control is drawn: no part of the rig
                    if StandIns.joint(obj, pb.name) != (obj, pb.name):
                        continue  # a joint of another armature, told of there
                    held = self._unspent(pb)
                    if held or self._takes_part(pb):
                        self._read_held(pb, held, self._ensure_bone(obj, pb.bone), self._label(pb))
            if any(mod.type == "NODES" for mod in obj.modifiers):
                solvers.append(obj)
            else:
                drivers(obj)
            self._one_by_one([obj], "what bends", self._read_skin)

        def drivers(obj: Any) -> None:
            self._one_by_one([obj], "the drivers of", self._read_drivers, self._leave_drivers)

        self._one_by_one(objects, "the rig of", read)
        for obj in solvers:  # last: a network another reads whole is unseen by now, its drivers told with it
            if obj.name_full not in self._unseen:
                drivers(obj)
        self._fold_handles()
        self._say_numbers()
        self._say_halves()
        if self._numberless:
            self.notices.append(ptk.MaUnread.told(self._numberless, "driver stays", "drivers stay", "behind, on a setting Maya has none of"))
        if self._foreign:
            self.notices.append(ptk.MaUnread.told(self._foreign, "node is keyed:", "nodes are keyed:", "placed by Geometry Nodes this version makes otherwise, an older one's or changed by hand"))
        if self._chords:
            self.notices.append(ptk.MaUnread.told(self._chords, "curve runs", "curves run", "rounder in Maya than here, where what follows one goes in straight steps, up to this far beside it: a higher Resolution U is nearer"))
        scene = bpy.context.scene
        return {
            "version": 1,
            "source": {
                "app": "blender",
                "app_version": bpy.app.version_string,
                "up_axis": "z",
                "linear_unit": self.world.to_unit,
                "angular_unit": "rad",
                "fps": self._rate(),
                "frame_range": list(map(float, CoreUtils.played_range(scene))),
                "rest_frame": float(scene.frame_current),
                "census": dict(self._census),
            },
            "nodes": list(self._nodes.values()),
            "records": list(self._records),
        }

    def _say_halves(self) -> None:
        """Say of what turns a node by angles told of its turn alone which way a half turn of them is told
        (``half_turns``), where one stands there as a mix reads its side (``_MatrixTree.mixed``) and that is not
        the way one unsaid is."""
        for record in self._records:
            halves = self._halves.get(record["target"]["id"]) if record["shape"] == "transform" and record["op"] in ptk.RigGraph.SPELLS else None
            obj, bone = self._by_id[record["target"]["id"]] if halves else (None, None)
            order = obj.rotation_mode.lower() if halves and not bone else ""
            said = {axis: way for axis, way in (halves or {}).items() if axis in order[::2] and way != ptk.RigExpr.half_turn(order)}
            if said:
                record["params"]["half_turns"] = said

    @staticmethod
    def _of_scene() -> List[Any]:
        """Every object of the scene, in the order the file holds them: not those that stand in
        none, as what a library override was made of, nor another scene's."""
        import bpy

        held = set(bpy.context.scene.objects)
        return [obj for obj in bpy.data.objects if obj in held]

    def has_rig_logic(self, scope: Optional[Sequence[Any]] = None) -> bool:
        """Whether rig logic moves anything in *scope* (default: the scene): an
        unmuted constraint, on an object or a bone, or a driver, one on the node tree
        of a material an object wears too (a map's gain), or on its shape keys but one that
        plays an in-between (``ShapeWeights``). A skin alone is not
        rig logic: every file holds it. The cheap question a send asks before it
        offers to transfer the rig. Twin of mayatk's."""
        if scope is not None:
            scope = NodeUtils.with_turners(scope)
        for obj in self._of_scene() if scope is None else scope:
            trees = [getattr(slot.material, "node_tree", None) for slot in getattr(obj, "material_slots", ())]
            for holder in (obj, *trees):
                anim = getattr(holder, "animation_data", None)
                if anim is not None and any(not curve.mute for curve in anim.drivers):
                    return True
            keys = ShapeWeights.of(obj)
            driven = {curve.data_path for curve in keys.animation_data.drivers if not curve.mute} if keys is not None and keys.animation_data else set()
            if driven and driven - ShapeWeights.played(keys):
                return True
            for holder in (obj, *(obj.pose.bones if obj.pose else ())):
                if self._takes_part(holder) or any(not con.mute and not self._holds_own(holder, con) for con in holder.constraints):
                    return True
        return False

    def _of_sent(self, records: Sequence[Dict[str, Any]], sent: Sequence[Any]) -> List[Dict[str, Any]]:
        """Those of *records* that set something of the objects *sent*, and those that make what
        these read and no object holds (a program, a point derived of others). What sets another
        object alone has nothing to be built on in a file that does not hold it."""
        held = set(NodeUtils.with_turners(sent))
        worn = {slot.material.name_full for obj in held for slot in getattr(obj, "material_slots", ()) if slot.material is not None}
        away = {node_id for node_id, (obj, _bone) in self._by_id.items() if obj not in held}
        away |= {node_id for name, node_id in self._material_ids.items() if name not in worn}
        away |= {node_id for node_id in self._nodes if node_id not in self._by_id and ptk.RigGraph.parent_of(node_id) in away}  # a constraint's own, under what it moves
        made = {node_id for node_id, node in self._nodes.items() if node.get("kind") in ("program", "derived")}
        rows = [(row, ptk.RigRecord.from_dict(row)) for row in records]
        sets = {record.id: set(record.target_ids() or record.named_ids()[:1]) for _row, record in rows}  # an idle one's: whose it is
        kept = {name for name, ids in sets.items() if not ids or ids - away - made}
        while True:
            read = {node_id for _row, record in rows if record.id in kept for node_id in record.node_ids()}
            more = {name for name, ids in sets.items() if ids & made & read} - kept
            if not more:
                return [row for row, record in rows if record.id in kept]
            kept |= more

    def section(self, frames: Sequence[float], sent: Optional[Sequence[Any]] = None) -> Dict[str, Any]:
        """The rig (schema 15.3) of a write that samples *frames*: what a
        consumer builds this scene's rig from, and verifies it against. Twin of
        ``MaRigReading.section`` (pythontk's ``ma_rig_reading``), which says what each part is for.

        Parameters:
            frames: The frames the write samples: its range's ends, or the frame a
                static write is made at.
            sent: The objects the write holds, whose rig alone it states: by default every
                one of the scene. All the scene is read, since what is not sent may move what is.

        Returns:
            dict: ``graph``, ``coverage``, ``verify_samples`` (``{node id: {frame:
            [x, y, z]}}``), ``verify_axes`` (``{node id: {frame: [x axis, y axis,
            z axis]}}``), ``verify_stood`` (the frame the scene stands at, sampled too) and
            ``verify_landed`` (``{node id: {"point", "axes"}}``, there: :meth:`_landed`),
            in Blender's world axes and units.
        """
        import bpy

        of_scene, sent = self._of_scene(), None if sent is None else set(sent)
        # What is sent is read first: it has the first say of a name no object holds.
        data = self.extract(sorted(of_scene, key=lambda obj: obj not in sent) if sent is not None else None)
        coverage = ptk.RigGraph.from_dict(data).coverage()
        if sent is not None and not sent.issuperset(of_scene):
            data["records"] = self._of_sent(data["records"], sent)
        graph = ptk.RigGraph.from_dict(data)
        targets = {i for record in graph.records for i in record.target_ids()}
        mixed, stacked = ptk.RigTransfer.mixed({"graph": data}), ptk.RigTransfer.stacked({"graph": data})
        # A node a record only reads is sampled where the scene stands alone: what each
        # node's landing is measured against (schema 15.14), one that stands still until
        # its rig is built too.
        read = {i for record in graph.records for i in (*record.node_ids(), *record.hung_ids(), *record.seen_ids())} - targets
        found = {
            node_id: (obj, obj.pose.bones[bone] if bone else None) for node_id, (obj, bone) in self._by_id.items() if node_id in targets | read
        }
        found.update({node_id: (twin, None) for node_id, twin in self._twins.items() if node_id in found})
        samples: Dict[str, Dict[str, List[float]]] = {}
        axes: Dict[str, Dict[str, List[List[float]]]] = {}
        landed: Dict[str, Dict[str, Any]] = {}
        # A hidden object is not evaluated, and a rig's own are routinely hidden: the frame comes back
        # while they are still seen, or they are left standing where the last frame put them. What
        # follows a curve plays along the curve, as another app has it, and past an end of it as
        # Blender goes on.
        seen, every = list(dict.fromkeys(obj for obj, _bone in found.values())), bpy.context.scene.objects
        with CoreUtils.evaluable_override(set(seen)), self.drawn_fine(self.ways(seen)) as drawn, CoreUtils.preserved_frame(), self.gone_on(every, drawn) as stand:
            go, scene = CoreUtils.frame_player(), bpy.context.scene
            stands, now = (scene.frame_current, scene.frame_subframe), float(scene.frame_current_final)
            for frame in dict.fromkeys((*frames, now)):  # as each was asked for: 2 and 2.0 are one
                go(*stands if frame == now else (int(round(frame)),))
                stand()
                for node_id, (obj, bone) in sorted(found.items()):
                    if frame != now and node_id in read:
                        continue
                    matrix = obj.matrix_world @ bone.matrix if bone else Carried.world(obj)
                    if node_id in targets:
                        samples.setdefault(node_id, {})[str(frame)] = list(matrix.translation)
                    axes.setdefault(node_id, {})[str(frame)] = [list(matrix.col[i][:3]) for i in range(3)]
                if frame == now:
                    landed = self._landed({node_id: held for node_id, held in found.items() if node_id in targets}, mixed, stacked)
        return {"graph": data, "coverage": coverage, "verify_samples": samples, "verify_axes": axes, "verify_landed": landed, "verify_stood": now}

    @classmethod
    def _landed(cls, found: Dict[str, Tuple[Any, Any]], mixed: AbstractSet[str] = frozenset(), stacked: AbstractSet[str] = frozenset()) -> Dict[str, Dict[str, Any]]:
        """``{node id: {"point", "axes"}}``: where its own channels, its place within its
        limits, stand each bone of *found* (``{node id: (object, pose bone or None)}``) now,
        where that is not where it plays: a bone a switch turns (``RigUtils.own_poses``), one of the nodes *mixed*,
        which take a constraint in part, and all under either, which a write states by its
        own keys; of those a program places (*stacked*), one that takes less of its parent than a joint does under the
        whole of it (``ScenePlaces._told_whole``). An object with a size of 0, or under one, has no axes where it plays: its own channels
        tell which way they go, each such one the least there is."""
        out: Dict[str, Dict[str, Any]] = {}
        parts = {(obj, bone.name if bone else "") for node_id, (obj, bone) in found.items() if node_id in mixed}
        whole = {(obj, bone.name) for node_id, (obj, bone) in found.items() if node_id in stacked and bone and RigUtils.takes_part(bone)}
        parts |= {(turned, "") for turned in (cls._twin_of(obj) for obj, bone in parts if not bone) if turned is not None}  # its place is the object's own
        owns: Dict[Any, Dict[str, Any]] = {}
        moves: Dict[Any, Any] = {}

        def posed(arm: Any, name: str) -> Any:  # a bone, in its armature's space
            if arm not in owns:
                owns[arm] = RigUtils.own_poses(arm, mixed={bone for obj, bone in parts if obj == arm and bone}, within=True, whole={bone for obj, bone in whole if obj == arm})
            return owns[arm].get(name)

        def moved(obj: Any) -> Any:  # what moves an object from where it plays, in the world; None where nothing does
            if obj not in moves:
                over, parent = None, obj.parent
                if parent is not None:
                    over = moved(parent)
                    own = posed(parent, obj.parent_bone) if obj.parent_type == "BONE" and parent.pose else None
                    if own is not None:
                        world = parent.matrix_world
                        turn = world @ own @ (world @ parent.pose.bones[obj.parent_bone].matrix).inverted_safe()
                        over = turn if over is None else over @ turn
                frame = RigUtils.own_frame(obj) if (obj, "") in parts else None
                if frame is not None:
                    turn = frame @ NodeTail.past(obj, RigUtils.own_basis(obj)) @ obj.matrix_world.inverted_safe()
                    over = turn if over is None else over @ turn
                moves[obj] = over
            return moves[obj]

        def flat(matrix: Any) -> bool:
            return not all(matrix.col[at].to_3d().length for at in range(3))

        def told(obj: Any) -> Any:  # where its own channels stand an object, or None
            frame, parent = RigUtils.own_frame(obj), obj.parent
            if parent is not None and obj.parent_type == "OBJECT" and flat(parent.matrix_world):
                above = told(parent)
                frame = None if above is None else above @ obj.matrix_parent_inverse
            return None if frame is None else frame @ RigUtils.sized_basis(obj, ptk.MaMatrix.LEAST)

        for node_id, (obj, bone) in sorted(found.items()):
            plays = obj.matrix_world @ bone.matrix if bone else Carried.world(obj)
            turned = told(obj) if bone is None and flat(plays) else None
            if turned is not None:
                out[node_id] = {"point": list(plays.translation), "axes": [list(turned.col[i][:3]) for i in range(3)]}
                continue
            own, over = posed(obj, bone.name) if bone else None, moved(obj)
            if own is None and over is None:
                continue
            matrix = obj.matrix_world @ own if own is not None else plays
            matrix = matrix if over is None else over @ matrix
            stands, played = ((list(held.translation), [list(held.col[i][:3]) for i in range(3)]) for held in (matrix, plays))
            if ptk.RigLanding.elsewhere(stands, played):
                out[node_id] = dict(zip(("point", "axes"), stands))
        return out

    @staticmethod
    def _twin_of(obj: Any) -> Optional[Any]:
        """The object, or the pose bone, that *obj* carries constraints for, where a builder
        broke a cycle Blender reads a step late (``RigGraphBuilder._break_cycles``): the node
        whose origin the empty stands at (``HEAD``), what an empty beneath it turns for
        (``TURNER``), and what a twin of 0.33 copies whole by its first constraint. None for any
        other object."""
        made = _RigGraphNetworksInternal
        if obj is None or getattr(obj, "get", None) is None or obj.get("rig_graph") not in (made.HEAD, made.TWIN, made.TURNER):
            return None
        if obj["rig_graph"] == made.TURNER:
            return obj.parent
        if obj["rig_graph"] == made.HEAD:
            held, bone = obj.get(made.OF), obj.get(made.BONE, "")
            return held.pose.bones.get(bone) if held is not None and bone else held
        copy = next(iter(obj.constraints), None)
        return copy.target if copy is not None and copy.type == "COPY_TRANSFORMS" else None
