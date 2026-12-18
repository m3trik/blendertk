# !/usr/bin/python
# coding=utf-8
"""The scene written as a ``.ma``: no Maya runs (``MaStating``)."""

import contextlib
import math
from typing import Any, Dict, Iterable, Iterator, List, Mapping, Optional, Set, Tuple

import numpy as np
import pythontk as ptk

from blendertk.anim_utils.deformation import Deformation
from blendertk.core_utils._core_utils import CoreUtils
from blendertk.env_utils.ma_file._places import ScenePlaces, Stated
from blendertk.env_utils.ma_file.ma_making import MaMaking
from blendertk.rig_utils.rig_graph_build import RigGraphBuilder


class _MaStatingInternal(ScenePlaces):
    """What each node draws, what moves it and what it wears, as Maya's nodes."""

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
    ):
        """
        Parameters:
            objects, span, units, up: As :class:`ScenePlaces`.
            logger: As ``ptk.MaLanding``.
            triangulate: Cut each face into triangles.
            materials: State what each face wears; off, all wear Maya's own.
            known: ``{the name an object is written under: the one a person knows it
                by}``, where a write renamed it first.
        """
        super().__init__(objects, span, units, up)
        self.triangulate, self.materials = triangulate, materials
        render = self.scene.render
        self.logger, self.known = logger, dict(known or {})
        #: What else is said of the scene (:meth:`MaStating.state`).
        self.sections: Dict[str, Any] = {}
        self._told: Optional[Dict[str, str]] = None  # what the file holds each object by
        #: The sections the file does not state, or not whole: a receiver's to land.
        self.left: Dict[str, Any] = {}
        #: What was left out, each a sentence.
        self.notices: List[str] = []
        #: The scene being written.
        self.ma = ptk.MaText.new(linear="centimeter", angle="degree", time=ptk.VidUtils.get_frame_rate(render.fps / render.fps_base))
        #: ``{node: its node of the file}``.
        self.made: Dict[Stated, Any] = {}
        self._kept: Any = None  # what works out where a node of the file stands
        #: ``{what draws: its shape}``: the instances of one share it.
        self._shapes: Dict[Any, Any] = {}
        self._worn: Dict[int, Any] = {}  # which of its materials each face of a shape wears
        self._groups: Dict[Any, Any] = {}  # each material's shading group
        self._shading = ptk.MaShading(self.ma)
        self.parts = ptk.MaParts(self.ma)
        self._frames: List[int] = []
        self._values: Dict[Any, Any] = {}
        self._poses: Dict[Any, Any] = {}  # each armature's bind pose
        #: ``{object's name: (each shape's way from the mesh as it stands, how much of it
        #: plays at each frame of the span)}`` of what a modifier reshapes as it plays.
        self._reshaped: Dict[str, Tuple[Any, Any]] = {}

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
                leaf = bare if bare and bare not in taken else ptk.MaText.spelled(node.name)
                stem, count = leaf.rstrip("0123456789"), 0
                while leaf in taken:
                    leaf, count = f"{stem}{count + 1}", count + 1
                node.leaf = leaf
                taken.add(leaf)

    def _bare(self, node: Stated) -> str:
        """The name of the object *node* less the number Blender gave it, as Maya can hold
        it; ``""`` where Blender gave it none, and for a bone."""
        if node.shown or node.bone:
            return ""
        known = self.known.get(node.name, node.name)
        bare = CoreUtils.strip_dup_suffix(known)
        return ptk.MaText.spelled(bare) if bare != known else ""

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
                self._told[(node.obj.name, node.name) if node.bone else node.name] = "|".join(next(apart, ("",) + chain))
        return self._told.get((name, bone) if bone else name, bone or name)

    def gather(self) -> Tuple[List[int], Dict[Any, Any]]:
        """Find the nodes to state, and where each stands."""
        self.find()
        stated = self._stated()
        played = self.play(stated)
        idle = {node.name for node in self.nodes.values()}
        self.nodes = {key: node for key, node in self.nodes.items() if node in stated}
        idle -= {node.name for node in self.nodes.values()}
        shown = self.sections.get(ptk.HandoffManifest.VISIBILITY) or {}
        self.sections[ptk.HandoffManifest.VISIBILITY] = {name: state for name, state in shown.items() if name not in idle}
        self._kept = ptk.MaEval(self.ma)
        self._kept.saved_frame = math.nan
        self._stand()
        return played

    @staticmethod
    def _helps(node: Stated) -> bool:
        """Whether a rig's build made *node* for itself (``RigGraphBuilder.is_helper``): no
        node of the scene it was built from."""
        return not node.shown and RigGraphBuilder.is_helper(node.bone or node.obj)

    def _stated(self) -> Set[Stated]:
        """The nodes to state: each of the scene's own, and what it hangs under, is skinned
        to and is rigged by. Of the rig, the records that touch one of them."""
        own = {node for node in self.nodes.values() if not self._helps(node)}
        taken = {ptk.UsdLayers.spelled(node.name) for node in own}
        held = {ptk.UsdLayers.spelled(node.name) for node in self.nodes.values() if node not in own} - taken
        rig = ptk.RigTransfer.without(self.sections.pop(ptk.HandoffManifest.RIG, None), held)
        named = ptk.RigTransfer.named(rig)
        if named:
            self.sections[ptk.HandoffManifest.RIG] = rig
        going = [*own, *(node for node in self.nodes.values() if ptk.UsdLayers.spelled(node.name) in named)]
        stated: Set[Stated] = set()
        while going:
            node = going.pop()
            if node is None or node in stated:
                continue
            stated.add(node)
            going.append(node.above)
            for arm in self._arms(node):
                bones = [self.nodes[arm, bone.name] for bone in arm.data.bones]
                going += [bone for bone in bones if not self._helps(bone) or bone.name in node.obj.vertex_groups]
        return stated

    def _stands(self, made: Any) -> Any:
        """Where a node of the file stands now."""
        return np.array(self._kept.world(made)).reshape(4, 4).T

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

    # ------------------------------------------------------------------ nodes
    def _node(self, node: Stated) -> None:
        ma, above = self.ma, self.made.get(node.above)
        made = self.made[node] = ma.make("joint" if node.bone else "transform", node.leaf, above)
        stands = node.bone or not ptk.SceneStoreBase.is_carrier(node.name)  # one that holds records alone does not
        for (_name, short, _curve, _parts, rest), rows, held in zip(self.CHANNELS, node.place, self._held(node)) if stands else ():
            if (np.abs(rows[0] - rest) > held).any():
                ma.put(made, short, *map(float, rows[0]), kind="double3")
        if stands and node.order != "xyz":
            ma.put(made, "ro", ptk.MaMatrix.ORDERS.index(node.order))
        if stands and node.axis is not None:
            ma.put(made, "ra", *map(float, node.axis), kind="double3")
        if node.bone:
            if node.orient is not None and (np.abs(node.orient) > self.HELD[1]).any():
                ma.put(made, "jo", *map(float, node.orient), kind="double3")
            if not node.apart:
                ma.put(made, "ssc", False)
            ma.put(made, "radi", node.bone.head_radius)
            if above is not None:  # one at the file's root has no size over it to set aside
                ma.wire(above, "s", made, "is")
            self._own(made, node.bone)
            self._own(made, node.obj.pose.bones[node.name])
            return
        self._own(made, node.obj)

    def _own(self, made: Any, held: Any) -> None:
        """What a person, or a tool, gave *held*, as attributes of *made*."""
        for name, value in self.own(held):
            name = ptk.UsdLayers.spelled(name)
            if self.ma.long(made, name):
                continue  # its other half was given too
            try:
                self.ma.give(made, name, value)
            except ValueError as error:
                self.notices.append(f"{held.name}.{name}: {error}")

    # ------------------------------------------------------------------ what a node draws
    def _draw(self, node: Stated, made: Any) -> None:
        obj = node.obj
        if obj.type == "CAMERA":
            self._camera(obj, made)
        elif obj.type == "CURVE" and self._drawn(obj):
            self._splines(obj, made)
        elif obj.type in self.MESHED:
            self._mesh(node, made)

    def _shape(self, node_type: str, made: Any, *said: str) -> Any:
        return self.ma.make(node_type, f"{made.name}Shape", made, 'setAttr -k off ".v"', *said)

    @staticmethod
    def _drawn(obj: Any) -> bool:
        """Whether *obj* is a curve as it was drawn, no surface made of it, each of its
        splines one Maya has."""
        data = obj.data
        solid = data.bevel_depth or data.extrude or data.bevel_object or data.bevel_mode == "PROFILE" and data.bevel_depth
        filled = data.dimensions == "2D" and data.fill_mode != "NONE" and any(line.use_cyclic_u for line in data.splines)
        played = data.shape_keys or any(m.show_viewport for m in obj.modifiers)
        known = all(line.type != "NURBS" or line.order_u in (2, 3, 4, 6) and not line.use_bezier_u for line in data.splines)
        return bool(data.splines) and known and not (solid or filled or played)

    def _splines(self, obj: Any, made: Any) -> None:
        """*obj*'s splines, each a ``nurbsCurve``; a Bezier's handles are points of one that
        stops at each of its own."""
        if obj.data in self._shapes:
            for shape in self._shapes[obj.data]:
                self.ma.hang(shape, made)
            return
        self._shapes[obj.data] = [self._spline(line, made) for line in obj.data.splines]

    def _spline(self, line: Any, made: Any) -> Any:
        closed, shares = line.use_cyclic_u, None
        if line.type == "BEZIER":
            degree = 3
            rows = [tuple(at) for point in line.bezier_points for at in (point.handle_left, point.co, point.handle_right)]
            rows = [*rows[1:], *rows[:2]] if closed else rows[1:-1]
            knots = [stop for stop in range((len(rows) - 1) // 3 + 1) for _ in range(3)]
        else:
            degree = 1 if line.type == "POLY" else min(line.order_u, len(line.points)) - 1
            rows, shares = [tuple(point.co[:3]) for point in line.points], [point.co[3] for point in line.points]
            if closed:
                rows, shares = [*rows, *rows[:degree]], [*shares, *shares[:degree]]
            knots = list(range(len(rows) + degree - 1))
            if line.use_endpoint_u and not closed:
                knots = [min(max(knot - degree + 1, 0), len(rows) - degree) for knot in knots]
        uneven = line.type == "NURBS" and len(set(shares)) > 1
        rows = [(*(v * share for v in row), share) for row, share in zip(rows, shares)] if uneven else rows
        form = 0 if not closed else 2 if line.type == "NURBS" else 1
        shape = self._shape("nurbsCurve", made)
        words = [degree, len(rows) - degree, form, uneven, 3, len(knots), *knots, len(rows), *(v for row in rows for v in row)]
        self.ma.put(shape, "cc", *words, kind="nurbsCurve")
        return shape

    @contextlib.contextmanager
    def mesh(self, obj: Any) -> Iterator[Any]:
        """As :meth:`ScenePlaces.mesh`, its faces cut where they are asked to be."""
        import bpy

        with super().mesh(obj) as mesh:
            if not self.triangulate or not len(mesh.polygons):
                yield mesh
                return
            cut = mesh.copy()
            try:
                MaMaking.cut(cut)
                yield cut
            finally:
                bpy.data.meshes.remove(cut)

    def _mesh(self, node: Stated, made: Any) -> None:
        obj, ma = node.obj, self.ma
        arms = self._arms(node)
        key = obj if self.shaped(obj) or arms else obj.data
        shape = self._shapes.get(key)
        if shape is None:
            with self.mesh(obj) as mesh:
                shape = self._shapes[key] = self._shape("mesh", made, 'setAttr ".vir" yes', 'setAttr ".vif" yes')
                keyed = mesh.shape_keys and len(mesh.shape_keys.key_blocks) > 1
                reshaped = self._reshaped.pop(obj.name, None)
                held = shape
                if keyed or arms or reshaped:  # what its deformers read, and no one sees
                    held = ma.make("mesh", f"{shape.name}Orig", made, 'setAttr -k off ".v"', 'setAttr ".io" yes')
                    self._sets(shape, mesh)
                self._geometry(held, mesh, held is shape)
                self._own(shape, mesh)
                last = held, "w"
                if keyed:
                    last = self._keys(made, held, last, mesh, self._values.get(obj.data.shape_keys))
                if reshaped:
                    last = self.parts.shapes(held, last, made.name, *reshaped, range(self.span[0], self.span[1] + 1))
                for arm in arms:
                    last = self._skin(made, held, last, obj, mesh, arm)
                if last[0] is not held:
                    ma.wire(*last, shape, "i")
                self._worn[shape.id] = self.rows(mesh.polygons, "material_index", 1, "i4")
        else:
            ma.hang(shape, made)
        faces = self._worn[shape.id]
        self._wear(made, shape, [slot.material for slot in obj.material_slots] if self.materials else [], faces)
        if arms:  # its joints move it: moved by hand too, it would move twice
            self.parts.still(made)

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

    def _geometry(self, shape: Any, mesh: Any, normals: bool) -> None:
        """*mesh*'s points, edges, faces, UV sets, colors and creases, and its *normals*: a
        mesh that deforms has none of its own (``ptk.MaParts.mesh``)."""
        ma, rows = self.ma, self.rows
        ends = rows(mesh.edges, "vertices", 2, "i4").reshape(-1, 2)
        corners, sides = rows(mesh.loops, "vertex_index", 1, "i4"), rows(mesh.loops, "edge_index", 1, "i4")
        totals = rows(mesh.polygons, "loop_total", 1, "i4")
        self._sets(shape, mesh)
        hard = np.zeros(len(ends), bool)
        for name, of, width in (("sharp_edge", np.arange(len(ends)), 1), ("sharp_face", sides, totals)):
            sharp = mesh.attributes.get(name)
            if sharp is not None:
                hard[of[np.repeat(rows(sharp.data, "value", 1, "?"), width)]] = True
        used = np.unique(sides)  # an edge no face has is not one of a Maya mesh
        ends, sides, soft = ends[used], np.searchsorted(used, sides), ~hard[used]
        uvs = [rows(held.uv, "vector", 2, "f4").reshape(-1, 2) for held in mesh.uv_layers] if len(corners) else []
        uvs = [np.unique(held, axis=0, return_inverse=True) for held in uvs]
        colors = []
        for held in self._colors(mesh):
            values, at = np.unique(rows(held.data, "color_srgb", 4, "f4").reshape(-1, 4), axis=0, return_inverse=True)
            colors.append((values, at.ravel()[corners] if held.domain == "POINT" else at))
        turned = ends[sides, 0] != corners
        held = rows(mesh.corner_normals, "vector", 3, "f4") if normals and len(corners) else None
        self.parts.mesh(shape, rows(mesh.vertices, "co", 3, "f4"), ends, soft, np.where(turned, ~sides, sides), totals, uvs, colors, held)
        crease = mesh.attributes.get("crease_edge")
        if crease is not None:
            sharp = rows(crease.data, "value", 1, "f4")[used]
            at = np.flatnonzero(sharp)
            if len(at):  # Maya counts the levels that stay sharp, ten at most, where Blender has the root of their share
                said = " ".join(f"{i} {v:.9g}" for i, v in zip(at.tolist(), (sharp[at] ** 2 * 10.0).tolist()))
                ma.say(shape, f'setAttr ".cd" -type "dataPolyComponent" Index_Data Edge {len(at)} {said}')

    # ------------------------------------------------------------------ what moves a mesh
    def _keys(self, made: Any, held: Any, last: Tuple[Any, str], mesh: Any, played: Any) -> Tuple[Any, str]:
        """Each shape key as a target of one blend shape, *played* being the values of all."""
        blocks = mesh.shape_keys.key_blocks
        targets = (
            (key.name, at, moves, key.value, None if played is None else played[1:, blocks.find(key.name)])
            for key, at, moves in self.moves(mesh)
        )
        return self.parts.targets(held, last, f"{made.name}_shapes", targets, self._frames)

    def _reshape(self) -> None:
        """Sample each mesh something other than its joints and its keys reshapes."""
        stated = {node.obj for node in self.nodes.values()}
        if not stated:
            return
        moving, sample = Deformation.over(*self.span, [obj for obj in self.sent if obj in stated])
        still = {name: why for name, (_by, why) in moving.items() if why}
        sampled, refused = sample([name for name in moving if name not in still])
        still.update(refused)
        self.notices += [f"{name} is as it stands now, its {', '.join(moving[name][0])} left out: {why}" for name, why in still.items()]
        while sampled:
            name, held = sampled.popitem()
            rest = held["rest"]
            within = self.NEAR * float(np.linalg.norm(np.ptp(rest, axis=0))) if len(rest) else 0.0
            weights, shapes, off = ptk.PointMotion.shapes(held["points"] - rest, within)
            if len(shapes):
                self._reshaped[name] = shapes, weights
            if off > within:
                self.notices.append(f"{name} plays near the scene's, up to {off:.3g} of its units off")

    def _skin(self, made: Any, held: Any, last: Tuple[Any, str], obj: Any, mesh: Any, arm: Any) -> Tuple[Any, str]:
        """*obj* bound to every bone of *arm*, where both rest."""
        weights = self.weights(obj, mesh, arm)
        # A helper of a rig's build moves nothing, though Blender has every bone in a skin.
        held_by = {bone: self.nodes.get((arm, bone.name)) for bone in arm.data.bones}
        bones = [bone for bone, node in held_by.items() if node and (bone.name in weights or not self._helps(node))]
        rows: List[List[str]] = [[] for _ in mesh.vertices]
        for index, bone in enumerate(bones):
            for point, weight in zip(*weights.get(bone.name, ((), ()))):
                rows[point] += (str(index), f"{weight:.9g}")
        joints = [(self.made[held_by[bone]], np.linalg.inv(self._rest(arm, bone)).T) for bone in bones]
        stands = (self.upright @ np.array(obj.matrix_world)).T
        return self.parts.skin(held, last, f"{made.name}_skin", joints, rows, self._bound(arm), stands, self.volume(obj, arm))

    def _bound(self, arm: Any) -> Any:
        """*arm*'s bind pose, where its bones rest: one of every skin on it."""
        if arm not in self._poses:
            nodes = [(bone, self.nodes.get((arm, bone.name))) for bone in arm.data.bones]
            rests = {self.made[node].id: self._rest(arm, bone).T for bone, node in nodes if node}
            self._poses[arm] = self.parts.pose(rests, lambda node: self._stands(node).T)
        return self._poses[arm]

    # ------------------------------------------------------------------ materials
    def _wear(self, made: Any, shape: Any, slots: List[Any], faces: Any) -> None:
        """Put each material of *slots* on the faces that name its slot: a whole shape
        in its shading group, or a part of one through a group of its faces."""
        used = [slot for slot in np.unique(faces).tolist() if slot < len(slots)] if len(faces) else []
        worn = [(slots[slot], slot) for slot in used] if slots else [(None, 0)]
        groups = [(self.group(material), slot) for material, slot in worn]
        self.parts.wear(made, shape, groups, faces)
        for group, _slot in groups:
            self._shading.read_sets(group, shape)

    def group(self, material: Any) -> Any:
        """The shading group of *material*; Maya's own of a bare face."""
        ma = self.ma
        if material is None:
            return ma.find("initialShadingGroup")[0]
        held = self._groups.get(material)
        if held is None:
            entries = self.sections.get(ptk.HandoffManifest.MATERIALS) or ()
            entry = next((entry for entry in entries if entry.get("name") == material.name), None)
            held = self._groups[material] = self._shading.material(ptk.MaText.spelled(material.name), entry)
            self._own(ma.nodes[held.sources["surfaceShader"][0]], material)
        return held

    # ------------------------------------------------------------------ the rest
    def _camera(self, obj: Any, made: Any) -> None:
        ma, held = self.ma, obj.data
        shape = self._shape("camera", made)
        wide, high = held.sensor_width / 25.4, held.sensor_height / 25.4
        ma.put(shape, "cap", wide, high, kind="double2")
        ma.put(shape, "fio", wide * held.shift_x, wide * held.shift_y, kind="double2")
        ma.put(shape, "fl", held.lens)
        ma.put(shape, "ff", 1)
        ma.put(shape, "ncp", held.clip_start * self.scale)
        ma.put(shape, "fcp", held.clip_end * self.scale)
        ma.put(shape, "fd", held.dof.focus_distance * self.scale)
        ma.put(shape, "rnd", obj is self.scene.camera)
        if held.dof.use_dof:
            ma.put(shape, "dof", True)
            ma.put(shape, "fs", held.dof.aperture_fstop)
        if held.type == "ORTHO":  # the view's width, whichever side ortho_scale measures
            across = [corner.x for corner in held.view_frame(scene=self.scene)]
            ma.put(shape, "o", True)
            ma.put(shape, "ow", (max(across) - min(across)) * self.scale)
        self._own(shape, held)
        values = self._values.get(held)
        if values is not None:
            self._animate(shape, "fl", f"{shape.name}_focalLength", "animCurveTU", values[:, 0])
            self._animate(shape, "fd", f"{shape.name}_focusDistance", "animCurveTL", values[:, 1] * self.scale)

    # ------------------------------------------------------------------ motion
    def _play(self) -> None:
        """Key what moves, at each frame it does."""
        for node, made in self.made.items():
            for (name, short, curve, parts, _rest), rows, held in zip(self.CHANNELS, node.place, self._held(node)):
                for column in np.flatnonzero(np.ptp(rows, axis=0) > held).tolist():
                    part = parts[column]
                    self._animate(made, f"{short}{part.lower()}", f"{made.name}_{name}{part}", curve, rows[:, column])

    def _held(self, node: Stated) -> Tuple[float, ...]:
        """``HELD`` for *node*: the first in its parent's own units, as its place is stated,
        at the largest size the parent takes (one that grows is small as the file is written)."""
        over = 1.0 if node.above is None else np.linalg.norm(node.above.world[:, :3, :3], axis=1).max() or 1.0
        return (self.HELD[0] / over, *self.HELD[1:])

    def _animate(self, node: Any, plug: str, name: str, curve: str, values: Any) -> None:
        """Key *plug* by *values*, one now and one at each frame sampled, where they move."""
        if self._frames and len(values) - 1 == len(self._frames):
            self.parts.play(node, plug, self._frames, values[1:], curve, name)


class MaStating(_MaStatingInternal):
    """*objects* of the open scene, as the text of a ``.ma``.

    Example:
        >>> MaStating(objects, span=(1, 120)).write("O:/scene.ma")
    """

    def state(self, sections: Optional[Mapping[str, Any]] = None) -> "ptk.MaText":
        """The file, as a scene of text (``ptk.MaText``) that can be added to.

        Parameters:
            sections: What else is said of the scene, by the names of a hand-off
                (``ptk.HandoffManifest``): its materials, its lights, what shows. Each
                names a node as it is written under, or as the file holds it (:meth:`told`).
        """
        self.sections = dict(sections or {})
        self._frames, self._values = self.gather()
        self.ma.file_info[ptk.MaEval.UP] = self.up
        if self.span:
            self._reshape()
        for node in self._down():
            self._node(node)
        self._kept.forget(wires=True)
        for node, made in self.made.items():  # each after the joints that may move it
            if not node.bone:
                self._draw(node, made)
        if self.span:
            self._play()
        named: Dict[str, List[Any]] = {}
        for node, made in self.made.items():
            named.setdefault(node.name, []).append(made)
        landing = ptk.MaLanding(self.ma, named, self.logger)
        self.left.update(landing.land(self.sections))
        self._tidy()
        # The receiver is told of the materials the file holds, each by its shader's name
        # and its wearers as the file holds them.
        made = {material.name: self.ma.nodes[group.sources["surfaceShader"][0]].name for material, group in self._groups.items()}
        entries = self.left.pop(ptk.HandoffManifest.MATERIALS, None) or ()
        entries = [
            dict(entry, name=made[entry["name"]], **({"objects": [self.told(name) for name in entry["objects"]]} if entry.get("objects") else {}))
            for entry in entries
            if entry.get("name") in made
        ]
        if entries:
            self.left[ptk.HandoffManifest.MATERIALS] = entries
        self.notices += self._shading.notices + landing.notices
        return self.ma

    def write(self, path: str, sections: Optional[Mapping[str, Any]] = None) -> str:
        """Write the file to *path*, with what else is said of the scene (:meth:`state`),
        and return it."""
        self.state(sections)
        return self.ma.write(path)
