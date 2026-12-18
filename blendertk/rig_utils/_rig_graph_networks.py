# !/usr/bin/python
# coding=utf-8
"""Utility-node networks in Blender: the RigGraph records a Maya rig's math is
stated in, built from constraints, drivers and helper empties.

Four record kinds a stock Blender has no single equivalent for, each built
from primitives whose result is EXACT, not approximate:

- ``transform/matrix`` (schema 7.4): a product of world matrices, inverses,
  constants and weighted blends, in the source's row order. Compiled into a
  chain of helper empties: the rightmost factor by ``COPY_TRANSFORMS``, each
  factor to its left by ``CHILD_OF`` (which left-multiplies its target's world
  and a constant), each inverse by ``COPY_TRANSFORMS`` into a custom space, a
  blend by a ``COPY_TRANSFORMS`` pair whose influence is driven. The source's
  axes and units enter as ONE constant, ``G`` (Blender world = G @ source
  world), canceled where it meets its inverse.
- ``channel/expr`` (schema 7.2): a Blender driver per plug, in Blender's SIMPLE
  expression subset (no Python, so no script trust): the grammar's ``select``,
  ``**``, ``%`` and ``//`` are rewritten to ``if``/``pow``/``fmod``/``floor``.
- measures: a ``distance`` is a ``LOC_DIFF`` variable; an ``arc_length`` is a
  property on the curve, driven by the sum of its sampled segments.
- ``points/skin`` on a CURVE (schema 15.6): no carrier ships a curve skin (the
  FBX importer lands a curve as an empty), so the curve is rebuilt from the
  record: an empty per CV that an ``ARMATURE`` constraint deforms as the skin
  does (linear or dual quaternion), over a hidden armature posed by each
  influence's ``joint @ bind``; then a BEZIER curve, which a NURBS of degree 3
  or less is span by span, each of its points hooked to a ``COPY_LOCATION``
  stack over the CVs' empties, by the weights that make it that curve.

``import bpy`` and ``mathutils`` are deferred into the call bodies.
"""

from __future__ import annotations

import ast
import math
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import pythontk as ptk


class _ExprToBlender(ast.NodeTransformer):
    """The schema's grammar -> Blender's simple-expression subset, with each
    variable wrapped as the record's source needs (``degrees(a)``, ``a / g``)."""

    def __init__(self, wrap: Dict[str, str]) -> None:
        self.wrap = wrap

    def visit_Name(self, node: ast.Name) -> ast.AST:
        template = self.wrap.get(node.id)
        if template is None:
            return node
        return ast.parse(template.format(node.id), mode="eval").body

    def visit_Call(self, node: ast.Call) -> ast.AST:
        self.generic_visit(node)
        name = getattr(node.func, "id", None)
        if name == "select" and len(node.args) == 3:
            return ast.IfExp(test=node.args[0], body=node.args[1], orelse=node.args[2])
        if name == "remap" and len(node.args) == 5:
            x, lo, hi, out_lo, out_hi = node.args
            return ast.parse(
                "({3}) + (({0}) - ({1})) * (({4}) - ({3})) / (({2}) - ({1}))".format(
                    *(ast.unparse(a) for a in (x, lo, hi, out_lo, out_hi))
                ),
                mode="eval",
            ).body
        return node

    def visit_BinOp(self, node: ast.BinOp) -> ast.AST:
        self.generic_visit(node)
        call = {ast.Pow: "pow", ast.Mod: "fmod"}.get(type(node.op))
        if call:
            return ast.Call(
                func=ast.Name(id=call, ctx=ast.Load()),
                args=[node.left, node.right],
                keywords=[],
            )
        if isinstance(node.op, ast.FloorDiv):
            return ast.Call(
                func=ast.Name(id="floor", ctx=ast.Load()),
                args=[ast.BinOp(left=node.left, op=ast.Div(), right=node.right)],
                keywords=[],
            )
        return node


class _RigGraphNetworksInternal:
    """The builders for matrix networks, expressions, measures and curve
    skins. Mixed into the RigGraph builder, whose resolution and tracking
    (``_object``, ``_bone``, ``_anchor``, ``_track``) they use."""

    #: Source linear unit -> meters.
    _METERS: Dict[str, float] = {
        "mm": 0.001,
        "cm": 0.01,
        "m": 1.0,
        "km": 1000.0,
        "in": 0.0254,
        "ft": 0.3048,
        "yd": 0.9144,
    }
    #: Points a rebuilt curve's length is measured over: their chord sum is the
    #: arc length within 2e-4 of the NURBS on a hose bending to a radius of a
    #: third of its length (measured).
    CURVE_SAMPLES = 48
    #: Pieces Blender evaluates a rebuilt curve in, all its spans together: a
    #: chain is laid along them, and where a joint's up vector runs nearly down
    #: the chain what its aim is off turns it ten times as far (a hose's first
    #: joint, 3 degrees at 48).
    CURVE_PIECES = 512
    #: Blender refuses a driver expression longer than this.
    _EXPR_MAX = 256
    _ANGLE_CHANNELS = ("rotate.x", "rotate.y", "rotate.z")
    #: A node's visibility here: a flag for the viewport and one for a render,
    #: each saying HIDDEN where the source says shown.
    HIDE_FLAGS = ("hide_viewport", "hide_render")
    #: What such a flag is driven by: Maya reads a number as shown from a half
    #: on, either side of zero (measured on 2025).
    HIDDEN = "abs({}) < 0.5"

    def _networks_reset(self, rig: Any) -> None:
        self._rig = rig
        self._source = dict(rig.source or {})
        self._derived: Dict[str, Any] = {}
        self._channel_owner: Dict[str, Any] = {}
        self._curves: Dict[str, Tuple[Any, List[Any]]] = {}
        self._measures: Dict[Tuple[str, Optional[str]], Tuple[Any, str]] = {}
        self._identity_obj: Optional[Any] = None
        self._axis_map: Dict[Tuple[Any, str], Dict[str, int]] = {}
        #: ``(armature, bone) -> helper`` holding a re-oriented bone's SOURCE
        #: frame (``_orient_chain``): what every record reading the bone reads.
        self._frames: Dict[Tuple[Any, str], Any] = {}
        #: ``(armature, bone) -> matrix``, the joint's axes in the bone's own, of
        #: each bone the import pointed at its children and the records leave so
        #: (``_turn_back``).
        self._pointed: Dict[Tuple[Any, str], Any] = {}
        #: Top-level objects whose rotation is the source's own (:meth:`_own_rotation`).
        self._owned: List[Any] = []
        #: ``node id -> empty`` holding the plugs of a node that arrived as no
        #: object or bone (:meth:`_stand_in`).
        self._stand_ins: Dict[str, Any] = {}

    # ------------------------------------------------------------- frames
    def _g(self) -> Any:
        """Blender world = G @ source world (column vectors): the source's up
        axis turned onto +Z and its unit scaled to meters -- what the carrier's
        importer applied at the payload's roots."""
        from mathutils import Matrix

        scale = self._METERS.get(str(self._source.get("linear_unit", "cm")), 0.01)
        up = str(self._source.get("up_axis", "y")).lower()
        turn = (
            Matrix.Rotation(math.radians(90.0), 4, "X")
            if up == "y"
            else Matrix.Identity(4)
        )
        return turn @ Matrix.Scale(scale, 4)

    def _g_scale(self) -> float:
        return self._METERS.get(str(self._source.get("linear_unit", "cm")), 0.01)

    def _carried(self, obj: Any, channel: str, node_id: Optional[str] = None) -> Tuple[str, float]:
        """``(channel, factor)``: where a source transform channel of *obj*
        (the node *node_id*) lands in Blender, and what its value is
        multiplied by there. Under another object the carrier left the
        channels in source units (the same channel, 1). A top-level object
        holds the import's frame (:meth:`_g`) in its own channels: a translate
        lands on the axis the frame turns it onto, in meters, and a scale is
        multiplied by the frame's factor. Its rotation mixes with the frame's
        turn until :meth:`_own_rotation` moves the turn out of it, after which
        each rotation channel is the source's own."""
        from mathutils import Vector

        if obj is None or obj.parent is not None:
            return channel, 1.0
        kind, _, axis = channel.partition(".")
        if kind == "scale":
            return channel, self._g_scale()
        turn = self._g().to_3x3().normalized()
        if kind == "rotate":
            self._own_rotation(obj, node_id)
            return channel, 1.0
        if kind != "translate" or axis not in "xyz":
            return channel, 1.0
        landed = turn @ Vector([1.0 if a == axis else 0.0 for a in "xyz"])
        index = max(range(3), key=lambda i: abs(landed[i]))
        return f"translate.{'xyz'[index]}", math.copysign(self._g_scale(), landed[index])

    def _own_rotation(self, obj: Any, node_id: Optional[str] = None) -> None:
        """Make a top-level object's rotation channels the source's own (once):
        the import's turn (:meth:`_g`) moves into its delta rotation, which
        Blender composes before them in one order (``delta @ rotation``), and
        its rotation, each key included, becomes what is left, in the source's
        rotate order. A driver then writes a channel as the source states it,
        and one reading it reads the raw channel (an euler variable does). The
        object stands where it stood at every frame, so the edit outlives the
        build: a demoted record leaves it, and :meth:`build` states it."""
        from mathutils import Euler

        from blendertk.anim_utils._anim_utils import AnimUtils

        if any(obj == owned for owned in self._owned):
            return
        turn = self._g().to_3x3().normalized()
        if self._is_identity(turn.to_4x4()):
            return
        if obj.rotation_mode in ("QUATERNION", "AXIS_ANGLE"):
            raise ValueError(
                f"{obj.name} is top-level and turns by {obj.rotation_mode}: its "
                "rotation holds the import's turn, so no channel is its own"
            )
        rest = dict(getattr(self._rig.node(node_id), "rest", None) or {}) if node_id else {}
        order = str(rest.get("rotate_order") or obj.rotation_mode).upper()
        was = obj.rotation_mode
        before = obj.delta_rotation_euler.to_matrix()
        undo = turn.inverted()
        curves = {
            fc.array_index: fc
            for fc in AnimUtils.get_fcurves(obj)
            if fc.data_path == "rotation_euler"
        }

        def own(values: Sequence[float], near: Optional[Any]) -> Any:
            left = undo @ before @ Euler(values, was).to_matrix()
            return left.to_euler(order, near) if near is not None else left.to_euler(order)

        still = own(list(obj.rotation_euler), None)
        near = None
        rewritten = []
        for time in sorted({kp.co[0] for fc in curves.values() for kp in fc.keyframe_points}):
            values = [
                curves[i].evaluate(time) if i in curves else obj.rotation_euler[i]
                for i in range(3)
            ]
            near = own(values, near)
            rewritten.append((time, near))
        for index, fc in curves.items():
            keys = {kp.co[0]: kp for kp in fc.keyframe_points}
            for time, euler in rewritten:
                kp = keys.get(time)
                if kp is None:
                    fc.keyframe_points.insert(time, euler[index], options={"FAST"})
                    continue
                shift = euler[index] - kp.co[1]
                kp.co[1] = euler[index]
                kp.handle_left[1] += shift
                kp.handle_right[1] += shift
            fc.update()
        obj.rotation_mode = order
        obj.delta_rotation_euler = turn.to_euler(order)
        obj.rotation_euler = still
        self._owned.append(obj)

    @staticmethod
    def _row_matrix(values: Sequence[float]) -> Any:
        """A source matrix as 16 row-major floats -> its ROW-convention Matrix."""
        from mathutils import Matrix

        v = [float(x) for x in values]
        return Matrix([v[0:4], v[4:8], v[8:12], v[12:16]])

    @staticmethod
    def _is_identity(matrix: Any, tolerance: float = 1e-9) -> bool:
        return all(
            abs(matrix[i][j] - (1.0 if i == j else 0.0)) <= tolerance
            for i in range(4)
            for j in range(4)
        )

    # ------------------------------------------------------------ helpers
    def _helper_collection(self) -> Any:
        import bpy

        name = "Rig helpers"
        coll = bpy.data.collections.get(name)
        if coll is None:
            coll = bpy.data.collections.new(name)
            bpy.context.scene.collection.children.link(coll)
        return coll

    @staticmethod
    def is_helper(node: Any) -> bool:
        """Whether *node* (an object, or a bone of an armature's data) is one a rig
        build made for itself: no part of the scene it was built from."""
        return bool(node.get("rig_graph"))

    @staticmethod
    def _undrawn(helper: Any) -> None:
        """Draw the empty *helper* too small to see, as a Maya group is here: the
        scene it was built from shows nothing there."""
        from blendertk.node_utils._node_utils import NodeUtils

        helper.empty_display_type = "PLAIN_AXES"
        helper.empty_display_size = NodeUtils.MAYA_GROUP_DISPLAY_SIZE

    def _helper(self, name: str, parent: Any = None) -> Any:
        """An empty holding one step of a built network; tagged, tracked."""
        import bpy

        obj = bpy.data.objects.new(name, None)
        self._undrawn(obj)
        obj["rig_graph"] = "helper"
        obj.hide_select = True
        self._helper_collection().objects.link(obj)
        if parent is not None:
            obj.parent = parent
        self._track("object", None, obj)
        self._unread.add(obj.name)
        return obj

    def _identity(self) -> Any:
        """One empty at the world origin: the target of a constraint whose job
        is to apply a constant (``CHILD_OF``) or read a space (``COPY_*``)."""
        if self._identity_obj is not None:
            try:
                self._identity_obj.name
                return self._identity_obj
            except ReferenceError:
                pass
        self._identity_obj = self._helper("rig_graph.identity")
        return self._identity_obj

    def _stand_in(self, node_id: str, channel: str) -> Optional[Any]:
        """The empty holding the plugs of a node the graph lists that arrived
        as no object or bone -- a constraint, which arrives as the constraints
        its record builds -- as properties, so a record driving one of its
        plugs (a constraint's weight through a ``reverse``) and the record
        reading it (that constraint's influence) meet there. None for a node
        the graph does not list, for a transform channel and for visibility: a
        node that never arrived has no place of its own to move, and nothing
        to show."""
        if channel in self._CHANNEL_PATH or channel == "visibility" or self._rig.node(node_id) is None:
            return None
        stand = self._stand_ins.get(node_id)
        if stand is not None:
            try:
                stand.name
                return stand
            except ReferenceError:  # taken back with a demoted record
                pass
        stand = self._helper(f"{node_id.rsplit('/', 1)[-1]}.plugs")
        self._stand_ins[node_id] = stand
        return stand

    def _ref(self, term: Tuple[str, Any]) -> Tuple[Any, Optional[str]]:
        """``(object, bone)`` a matrix term reads: a helper, or a node id
        (an object, a bone, or a derived node's helper)."""
        kind, value = term
        if kind == "node":
            return value, None
        if isinstance(value, str) and value.startswith("#"):
            helper = self._derived.get(value)
            if helper is None:
                raise LookupError(f"derived node {value!r} was not built")
            return helper, None
        return self._anchor(value)

    def _copy(self, owner: Any, term: Tuple[str, Any], space: Any = None) -> Any:
        target, bone = self._ref(term)
        con = owner.constraints.new("COPY_TRANSFORMS")
        con.target = target
        if bone:
            con.subtarget = bone
        if space is not None:
            space_obj, space_bone = self._ref(space)
            con.target_space = "CUSTOM"
            con.space_object = space_obj
            if space_bone:
                con.space_subtarget = space_bone
        return con

    def _child_of(self, owner: Any, term: Tuple[str, Any], constant: Any) -> Any:
        target, bone = self._ref(term)
        con = owner.constraints.new("CHILD_OF")
        con.target = target
        if bone:
            con.subtarget = bone
        con.set_inverse_pending = False
        con.inverse_matrix = constant
        return con

    # ---------------------------------------------------- matrix expression
    def _matrix_terms(self, expr: str, record: Any) -> List[Tuple]:
        """A ``transform/matrix`` expression -> its factors, row order:
        ``("world", id)``, ``("inv", id)``, ``("const", row Matrix)``,
        ``("blend", factors, factors, scalar expr)``."""
        roles = {s.get("role"): s for s in record.sources}
        constants = record.params.get("constants") or []

        def invert(term: Tuple) -> Tuple:
            if term[0] == "world":
                return ("inv", term[1])
            if term[0] == "inv":
                return ("world", term[1])
            if term[0] == "const":
                return ("const", term[1].inverted())
            raise ValueError("the inverse of a blend has no constraint form")

        def walk(node: ast.AST) -> List[Tuple]:
            if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mult):
                return walk(node.left) + walk(node.right)
            if isinstance(node, ast.Name):
                if re.fullmatch(r"k\d+", node.id):
                    return [("const", self._row_matrix(constants[int(node.id[1:])]))]
                source = roles.get(node.id) or {}
                if isinstance(source.get("id"), str) and "measure" not in source:
                    return [("world", source["id"])]
            if isinstance(node, ast.Call):
                name = getattr(node.func, "id", None)
                if name == "inverse" and len(node.args) == 1:
                    return [invert(t) for t in reversed(walk(node.args[0]))]
                if name == "blend" and len(node.args) == 3:
                    return [
                        (
                            "blend",
                            walk(node.args[0]),
                            walk(node.args[1]),
                            ast.unparse(node.args[2]),
                        )
                    ]
            raise ValueError(f"no matrix form for {ast.unparse(node)!r}")

        return walk(ast.parse(expr, mode="eval").body)

    @staticmethod
    def _cancel(terms: List[Tuple]) -> List[Tuple]:
        """Drop each adjacent ``X^-1 * X`` / ``X * X^-1``: exact, and it keeps a
        chain from reading the node it is about to replace."""
        out: List[Tuple] = []
        for term in terms:
            if (
                out
                and term[0] in ("world", "inv")
                and out[-1][0] in ("world", "inv")
                and out[-1][0] != term[0]
                and out[-1][1] == term[1]
            ):
                out.pop()
                continue
            out.append(term)
        return out

    def _column(self, terms: List[Tuple], record: Any) -> List[Tuple]:
        """Row-order source factors -> the column-order Blender factors whose
        product is ``G @ (product)^T``: a Blender world matrix."""
        G = self._g()
        Gi = G.inverted()
        out: List[Tuple] = [("const", G)]
        for term in reversed(terms):
            if term[0] == "world":
                out += [("const", Gi), ("world", term[1])]
            elif term[0] == "inv":
                out += [("inv", term[1]), ("const", G)]
            elif term[0] == "const":
                out.append(("const", term[1].transposed()))
            else:
                out += [("const", Gi), ("node", self._realize_blend(term, record))]
        merged: List[Tuple] = []
        for term in out:
            if term[0] == "const" and merged and merged[-1][0] == "const":
                merged[-1] = ("const", merged[-1][1] @ term[1])
            else:
                merged.append(term)
        return [t for t in merged if not (t[0] == "const" and self._is_identity(t[1]))]

    def _realize(self, terms: List[Tuple], name: str) -> Any:
        """A helper whose WORLD matrix is the column product *terms*, built
        right to left (constraints apply in stack order to the owner's own
        matrix, so a factor joins on the left)."""
        from mathutils import Matrix

        terms = list(terms)
        helper = self._helper(name)
        pending = Matrix.Identity(4)
        last = terms.pop() if terms else ("const", Matrix.Identity(4))
        if last[0] == "const":
            helper.matrix_basis = last[1]
        elif last[0] == "inv":
            self._copy(helper, ("node", self._identity()), space=("world", last[1]))
        else:
            self._copy(helper, last)
        while terms:
            term = terms.pop()
            if term[0] == "const":
                pending = term[1] @ pending
            elif term[0] in ("world", "node"):
                self._child_of(helper, term, pending)
                pending = Matrix.Identity(4)
            else:  # an inverse on the left: a new step reads the last in its space
                if not self._is_identity(pending):
                    self._child_of(helper, ("node", self._identity()), pending)
                    pending = Matrix.Identity(4)
                step = self._helper(name)
                self._copy(step, ("node", helper), space=("world", term[1]))
                helper = step
        if not self._is_identity(pending):
            self._child_of(helper, ("node", self._identity()), pending)
        return helper

    def _realize_blend(self, term: Tuple, record: Any) -> Any:
        """``blend(a, b, t)``: from a toward b by t, the way a matrix blend
        decomposes (translation and scale linear, rotation slerp) -- which is
        what a ``COPY_TRANSFORMS`` influence does."""
        _kind, first, second, weight = term
        label = record.id
        start = self._realize(self._column(first, record), f"{label}.blend_a")
        end = self._realize(self._column(second, record), f"{label}.blend_b")
        helper = self._helper(f"{label}.blend")
        self._copy(helper, ("node", start))
        con = self._copy(helper, ("node", end))
        self._scalar_driver(con, "influence", None, weight, record.sources)
        return helper

    # --------------------------------------------------- the local frame
    def _local_matrix(self, node_id: str) -> Any:
        """The source node's LOCAL matrix from its rest channels, column
        order, source units: ``T @ JO @ R @ S`` (a joint's orient inside its
        translate, the rotation in its own order)."""
        from mathutils import Euler, Matrix

        node = self._rig.node(node_id)
        rest = dict(getattr(node, "rest", None) or {})
        translate = rest.get("translate") or [0.0, 0.0, 0.0]
        rotate = [math.radians(v) for v in rest.get("rotate") or [0.0, 0.0, 0.0]]
        order = str(rest.get("rotate_order", "xyz")).upper()
        scale = rest.get("scale") or [1.0, 1.0, 1.0]
        orient = [math.radians(v) for v in rest.get("joint_orient") or [0.0, 0.0, 0.0]]
        matrix = Matrix.Translation(translate)
        matrix = matrix @ Euler(orient, "XYZ").to_matrix().to_4x4()
        matrix = matrix @ Euler(rotate, order).to_matrix().to_4x4()
        return matrix @ Matrix.Diagonal((*scale, 1.0))

    def _build_matrix(self, record: Any, params: Dict[str, Any]) -> None:
        """``transform/matrix``: a derived node's WORLD, or a node's
        ``offset_parent``. The latter is the whole of what places the node --
        ``local * offset * parent`` in the source -- so the node is re-homed
        under a helper holding ``offset * parent`` and keeps its own channels:
        an object by parenting, a bone by copying a local-frame helper (whose
        channels then carry any driver the record set names for the bone)."""
        from mathutils import Matrix

        target_id = record.target["id"]
        channel = (record.target.get("channels") or ["offset_parent"])[0]
        terms = self._matrix_terms(params["expr"], record)
        leaf = target_id.rsplit("/", 1)[-1].lstrip("#")
        if channel == "world":
            self._derived[target_id] = self._realize(
                self._column(terms, record), f"{leaf}.world"
            )
            return
        if channel != "offset_parent":
            raise ValueError(f"no matrix target channel {channel!r}")
        parent = ptk.RigGraph.parent_of(target_id)
        if parent:
            terms = terms + [("world", parent)]
        frame = self._realize(self._column(self._cancel(terms), record), f"{leaf}.offset")
        local = self._local_matrix(target_id)
        obj = self._own_object(target_id)
        if obj is not None:
            ad = getattr(obj, "animation_data", None)
            if ad and ad.action and any(
                fc.data_path in ("location", "rotation_euler", "scale")
                for fc in getattr(ad.action, "fcurves", ())
            ):
                raise ValueError(
                    f"{obj.name} is keyed: its keys hold the carrier's local, "
                    "which folded the offset in"
                )
            self._track(
                "reparent",
                obj,
                (obj.parent, obj.matrix_parent_inverse.copy(), obj.matrix_basis.copy()),
            )
            obj.parent = frame
            obj.matrix_parent_inverse = Matrix.Identity(4)
            obj.matrix_basis = local
            return
        if self._bone(target_id) is None:
            raise LookupError(f"no imported object or bone for {target_id!r}")
        proxy = self._helper(f"{leaf}.local", parent=frame)
        proxy.matrix_basis = local
        rest = dict(getattr(self._rig.node(target_id), "rest", None) or {})
        proxy.rotation_mode = str(rest.get("rotate_order", "xyz")).upper()
        if any(rest.get("joint_orient") or ()):
            # The orient sits between translate and rotate: its own step, so a
            # driven rotation stays in the proxy's channels.
            orient = self._helper(f"{leaf}.orient", parent=frame)
            orient.matrix_basis = local @ self._rotation_scale(rest).inverted()
            proxy.parent = orient
            proxy.matrix_basis = self._rotation_scale(rest)
        bone, shown = self._bone(target_id), proxy
        if bone in self._pointed:
            # The helper stands as the joint does; the bone copies one turned
            # under it, and so keeps pointing down its chain.
            shown = self._helper(f"{leaf}.bone", parent=proxy)
            shown.matrix_basis = self._pointed[bone].inverted()
            self._frames[bone] = proxy
        self._constrain_to(target_id, "COPY_TRANSFORMS", shown)
        self._channel_owner[target_id] = proxy

    @staticmethod
    def _rotation_scale(rest: Dict[str, Any]) -> Any:
        from mathutils import Euler, Matrix

        rotate = [math.radians(v) for v in rest.get("rotate") or [0.0, 0.0, 0.0]]
        order = str(rest.get("rotate_order", "xyz")).upper()
        scale = rest.get("scale") or [1.0, 1.0, 1.0]
        return Euler(rotate, order).to_matrix().to_4x4() @ Matrix.Diagonal(
            (*scale, 1.0)
        )

    # ------------------------------------------------------- expressions
    def _build_expr(self, record: Any, params: Dict[str, Any]) -> None:
        """``channel/expr``: one driver on the target plug (a visibility: one
        on each flag, :attr:`HIDE_FLAGS`)."""
        if self._split(record.target)[1] == "visibility":
            owner, hidden = self._shown(record.target), self.HIDDEN.format(params["expr"])
            for flag in self.HIDE_FLAGS:
                self._scalar_driver(owner, flag, None, hidden, record.sources)
            return
        owner, path, index, factor = self._channel_target(record.target)
        expr = params["expr"] if factor == 1.0 else f"({params['expr']}) * {factor!r}"
        self._scalar_driver(owner, path, index, expr, record.sources)

    def _shown(self, plug: str) -> Any:
        """The object a visibility *plug* shows: the node itself, wherever a
        matrix record re-homed its channels. A joint has none, a bone holding
        no flag a render reads."""
        obj = self._own_object(self._split(plug)[0])
        if obj is None:
            raise LookupError(f"no object to show or hide for {plug!r}")
        return obj

    def _channel_target(self, plug: str) -> Tuple[Any, str, Optional[int], float]:
        """``(owner, data path, index, factor)`` a channel plug is driven at,
        and what a source value is multiplied by there: the node's
        local-frame helper when a matrix record re-homed it, an object's
        channel (a top-level one's through the import's frame,
        :meth:`_carried`) or custom property, a pose bone's channel (on the
        axis of the bone its joint's lies along, :meth:`_landed_axis`; on a
        bone a spline chain re-oriented, through its axis map), or the
        property of a node that arrived as neither (:meth:`_stand_in`)."""
        from blendertk.rig_utils._rig_utils import RigUtils

        node_id, channel = self._split(plug)
        holder = self._channel_owner.get(node_id)
        obj = self._own_object(node_id)
        factor = 1.0
        if holder is None and obj is not None:
            holder = obj
            if channel in self._CHANNEL_PATH:
                channel, factor = self._carried(obj, channel, node_id)
        if holder is None and obj is None and self._bone(node_id) is None:
            holder = self._stand_in(node_id, channel)
        if holder is not None:
            if channel in self._CHANNEL_PATH:
                path, index = self._CHANNEL_PATH[channel]
                return holder, path, index, factor
            RigUtils.ensure_custom_prop(holder, channel, 0.0)
            return holder, f'["{channel}"]', None, 1.0
        bone = self._bone(node_id)
        if bone is None or channel not in self._CHANNEL_PATH:
            raise LookupError(f"no drivable channel for {plug!r}")
        armature, name = bone
        path, index = self._CHANNEL_PATH[channel]
        mapped = self._axis_map.get((armature, name))
        if mapped is not None:
            if not channel.startswith("scale."):
                raise ValueError(f"{plug}: only scale maps onto a re-oriented bone")
            index = mapped[channel[-1]]
        else:
            index, factor = self._landed_axis(bone, index)
        if path == "rotation_euler":
            self._turn_in_order(node_id, bone)
        elif path == "scale":  # a size has no sign of its axis
            factor = 1.0
        return armature, f'pose.bones["{name}"].{path}', index, factor

    def _landed_axis(self, bone: Tuple[Any, str], axis: int) -> Tuple[int, float]:
        """The axis of *bone* that its joint's axis *axis* lies along, and the
        sign it has there: the joint's own, unless the bone stays pointed
        another way (:attr:`_pointed`)."""
        turn = self._pointed.get(bone)
        if turn is None:
            return axis, 1.0
        along = turn.col[axis]
        index = max(range(3), key=lambda i: abs(along[i]))
        return index, math.copysign(1.0, along[index])

    def _turn_in_order(self, node_id: str, bone: Tuple[Any, str]) -> None:
        """Have *bone* turn about its axes in the order its joint does (as the
        graph states it, else as the bone landed)."""
        pose = bone[0].pose.bones[bone[1]]
        rest = getattr(self._rig.node(node_id), "rest", None) or {}
        order = rest.get("rotate_order") or ("" if len(pose.rotation_mode) == 3 else "xyz")
        if order:
            pose.rotation_mode = "".join(
                "XYZ"[self._landed_axis(bone, "xyz".index(a))[0]] for a in str(order).lower()
            )

    def _scalar_driver(
        self,
        owner: Any,
        path: str,
        index: Optional[int],
        expr: str,
        sources: Sequence[Dict[str, Any]],
        bind: Optional[Any] = None,
    ) -> Any:
        """A driver on ``owner.<path>[index]`` computing *expr* over
        *sources* (a record's): plugs, distances and arc lengths, each one
        variable in source units. An angle target is driven in radians.

        Parameters:
            bind: Called with the driver's F-curve before *expr* is set, to add
                the variables no record source states (a measured turn
                between two of the build's own helpers)."""
        from blendertk.rig_utils._rig_utils import RigUtils

        fc = RigUtils._driver_add(owner, path, index)
        holder = getattr(owner, "id_data", None) or owner
        self._drivers.append(holder)
        self._track("driver", holder, fc)
        if bind is not None:
            bind(fc)
        wrap: Dict[str, str] = {}
        used = {n.id for n in ast.walk(ast.parse(expr, mode="eval")) if isinstance(n, ast.Name)}
        for source in sources:
            role = source.get("role")
            if role not in used:
                continue
            wrap.update(self._bind_var(fc, role, source))
        tree = _ExprToBlender(wrap).visit(ast.parse(expr, mode="eval"))
        text = ast.unparse(tree)
        if path.endswith("rotation_euler"):
            text = f"radians({text})"
        if len(text) > self._EXPR_MAX:
            raise ValueError(f"expression is {len(text)} characters; Blender takes {self._EXPR_MAX}")
        fc.driver.type = "SCRIPTED"
        fc.driver.expression = text
        if getattr(fc.driver, "is_simple_expression", True) is False:
            raise ValueError(f"{text!r} is not a simple expression (it would need script trust)")
        return fc

    def _bind_var(self, fc: Any, name: str, source: Dict[str, Any]) -> Dict[str, str]:
        """Bind variable *name* to *source*; returns how the expression must
        wrap it to read in source units (``{name: template}``)."""
        from blendertk.rig_utils._rig_utils import RigUtils

        measure = source.get("measure")
        if measure == "distance":
            var = fc.driver.variables.new()
            var.name, var.type = name, "LOC_DIFF"
            for slot, node_id in zip(var.targets, (source["id"], source["to"])):
                target, bone = self._ref(("world", node_id))
                slot.id = target
                if bone:
                    slot.bone_target = bone
                slot.transform_space = "WORLD_SPACE"
            return {name: "({} / %r)" % self._g_scale()}
        if measure == "arc_length":
            holder, prop = self._arc_length(source)
            RigUtils.add_prop_var(fc, name, holder, f'["{prop}"]')
            return {}
        if measure is not None:
            raise ValueError(f"no measure {measure!r}")
        node_id, channel = self._split(source["plug"])
        if channel == "visibility":
            RigUtils.add_prop_var(fc, name, self._shown(source["plug"]), self.HIDE_FLAGS[0])
            return {name: "(1 - {})"}
        holder = self._channel_owner.get(node_id)
        obj = holder or self._own_object(node_id)
        if obj is None and self._bone(node_id) is None:
            obj = holder = self._stand_in(node_id, channel)
        if obj is None:
            bone = self._bone(node_id)
            if bone is None or channel not in self._TRANSFORM_VAR:
                raise LookupError(f"no readable plug {source['plug']!r}")
            var = fc.driver.variables.new()
            var.name, var.type = name, "TRANSFORMS"
            var.targets[0].id, var.targets[0].bone_target = bone[0], bone[1]
            var.targets[0].transform_type = self._TRANSFORM_VAR[channel]
            var.targets[0].transform_space = "LOCAL_SPACE"
        elif channel in self._TRANSFORM_VAR:
            factor = 1.0
            if holder is None:  # a re-homed node's helper reads in source units
                channel, factor = self._carried(obj, channel, node_id)
            if channel in self._ANGLE_CHANNELS and obj.rotation_mode not in ("QUATERNION", "AXIS_ANGLE"):
                # The channel itself, as Maya reads it: an object's rotation
                # variable decomposes its whole local matrix (a top-level
                # one's delta rotation in it, 270 degrees read as -90).
                RigUtils.add_prop_var(fc, name, obj, f"rotation_euler[{'xyz'.index(channel[-1])}]")
            else:
                # Its parent's space, constraints included. With no parent
                # that is the world: Blender's local space of a parentless
                # object takes its own rotation out (the import's turn on every
                # top-level control), so a car moving along Z read as still.
                space = "LOCAL_SPACE" if obj.parent is not None else "WORLD_SPACE"
                RigUtils.add_transform_var(
                    fc, name, obj, self._TRANSFORM_VAR[channel], space
                )
            if factor != 1.0:
                return {name: "({} / %r)" % factor}
        else:
            self._number_prop(obj, node_id, channel)
            RigUtils.add_prop_var(fc, name, obj, f'["{channel}"]')
            return {}
        return {name: "degrees({})"} if channel in self._ANGLE_CHANNELS else {}

    def _number_prop(self, obj: Any, node_id: str, attr: str) -> None:
        """The custom property a driver reads, as a NUMBER: a carrier writes
        an enum as its name (measured on FBX), so it becomes the enum's index
        again, its names kept in the property's description."""
        from blendertk.rig_utils._rig_utils import RigUtils

        node = self._rig.node(node_id)
        entry = dict((getattr(node, "attrs", None) or {}).get(attr) or {})
        value = obj.get(attr, entry.get("value", entry.get("default", 0.0)))
        if isinstance(value, str):
            names = entry.get("enum") or {}
            if value not in names:
                raise ValueError(f"{obj.name}[{attr!r}] is {value!r}, not one of {sorted(names)}")
            del obj[attr]
            obj[attr] = int(names[value])
            try:
                obj.id_properties_ui(attr).update(
                    min=min(names.values()),
                    max=max(names.values()),
                    description=", ".join(f"{v}: {k}" for k, v in sorted(names.items(), key=lambda kv: kv[1])),
                )
            except (TypeError, AttributeError):
                pass
            return
        RigUtils.ensure_custom_prop(obj, attr, float(value))

    def _weight_driver(
        self, con: Any, record: Any, index: int, turn: Optional[Sequence[Any]] = None
    ) -> None:
        """A blend source's driven weight: its constraint's influence is
        ``w_k / (w_1 + ... + w_k)``, the sequential lerp a weighted mean is.

        Parameters:
            turn: The two space helpers of a rotation blend that averages
                (Maya's ``average``: the normalized weighted sum of their
                quaternions). The influence is then the slerp factor that lands
                where that sum does: ``atan2(w1 sin(d/2), w0 + w1 cos(d/2)) / (d/2)``
                for the angle ``d`` between them, which a variable measures.
        """
        names = [f"w{i}" for i in range(index + 1)]
        sources = []
        for i, name in enumerate(names):
            weight = record.sources[i].get("weight", 1.0)
            if isinstance(weight, dict):
                sources.append({"plug": weight["plug"], "role": name})
            else:
                sources.append({"literal": float(weight), "role": name})
        literal = {s["role"]: s["literal"] for s in sources if "literal" in s}
        terms = [repr(literal[n]) if n in literal else n for n in names]
        total = " + ".join(terms)
        expr = f"select(({total}) > 0, {terms[-1]} / ({total}), 0)"
        bind = None
        if turn is not None:
            first, second = terms
            expr = (
                f"select(d > 1e-6, atan2({second} * sin(d / 2), {first} + {second} * cos(d / 2))"
                f" / (d / 2), {expr})"
            )

            def bind(fc: Any) -> None:
                var = fc.driver.variables.new()
                var.name, var.type = "d", "ROTATION_DIFF"
                for slot, helper in zip(var.targets, turn):
                    slot.id = helper

        self._scalar_driver(
            con, "influence", None, expr, [s for s in sources if "plug" in s], bind=bind
        )

    # ------------------------------------------------------------ chains
    #: What a re-oriented chain's bone still plays of its own keys (the solve
    #: turns it).
    _PLACED_CHANNELS: Tuple[str, ...] = ("location", "scale")

    def _orient_chain(
        self, armature: Any, names: Sequence[str], tip: bool = True, bend: Optional[Any] = None
    ) -> None:
        """Point each bone of a chain at the next one's head -- Blender's
        spline IK lays bones head to tail along the curve, and its IK puts a
        bone's tail on the goal, while the carrier lands each joint's own axes
        -- keeping each bone's Z (its roll) and its posed frame. A bone whose
        source X ran down the chain then has Blender Y there: its scale
        channels are remapped (``_axis_map``), its own keys with them, and a
        helper on it keeps the
        joint's source frame (``_frames``), which the records reading the bone
        read: a constraint holding a node on the turned bone turned that node
        with it (a hose's skin joints, each 90 degrees about the hose).

        Parameters:
            tip: Turn the last bone too (along the one before it). False leaves
                it as it arrived: an IK's end joint, which the solve places.
            bend: An armature-space direction each turned bone's X is laid
                along instead (the normal of the plane an IK chain bends in).
        """
        from mathutils import Matrix, Vector

        from blendertk.rig_utils._rig_utils import RigUtils

        posed = {n: armature.pose.bones[n].matrix.copy() for n in names}
        before = {n: armature.data.bones[n].matrix_local.copy() for n in names}
        with RigUtils._active_mode(armature, "EDIT"):
            edit = armature.data.edit_bones
            length = None
            for i, name in enumerate(names):
                bone = edit[name]
                roll_axis, run = bone.z_axis.copy(), bone.x_axis.copy()
                if i + 1 < len(names):
                    tail = edit[names[i + 1]].head.copy()
                    length = (tail - bone.head).length
                else:
                    tail = bone.head + run * (length or bone.length)
                # every bone, the one left as it was too: its connection changes
                self._track("orient", armature, (name, bone.matrix.copy(), bone.length, bone.use_connect))
                if i + 1 == len(names) and not tip:
                    continue
                bone.tail = tail
                if bend is not None:
                    roll_axis = bend.cross((tail - bone.head).normalized())
                bone.align_roll(roll_axis)
            for parent, child in zip(names, names[1:]):
                if edit[child].parent == edit[parent]:
                    edit[child].use_connect = True
        turned = []
        moves: Dict[str, List[Tuple[int, float]]] = {}
        # Each bone's new pose from its parent's NEW pose, passed in: setting
        # ``PoseBone.matrix`` reads the parent's evaluated pose, which took a
        # whole-scene update per bone (2.7 s a chain on a production module).
        wanted: Dict[str, Any] = {}
        for name in names:
            turn = before[name].inverted() @ armature.data.bones[name].matrix_local
            wanted[name] = posed[name] @ turn
            bone = armature.data.bones[name]
            parent = bone.parent
            basis = bone.convert_local_to_pose(
                wanted[name],
                bone.matrix_local,
                parent_matrix=(
                    Matrix()
                    if parent is None
                    else wanted[parent.name]
                    if parent.name in wanted
                    else armature.pose.bones[parent.name].matrix
                ),
                parent_matrix_local=parent.matrix_local if parent else Matrix(),
                invert=True,
            )
            armature.pose.bones[name].matrix_basis = basis
            axes = [turn.col[k].xyz for k in range(3)]
            if (
                axes[1].dot(Vector((1, 0, 0))) > 0.999
                and abs(axes[0].dot(Vector((0, 1, 0)))) > 0.999
            ):
                self._axis_map[(armature, name)] = {"x": 1, "y": 0, "z": 2}
                moves[name] = [
                    (old, 1.0 if axes[new][old] > 0.0 else -1.0)
                    for new, old in enumerate((1, 0, 2))
                ]
            if not self._is_identity(turn, 1e-6):
                frame = self._helper(f"{name}.frame", parent=armature)
                frame["rig_graph"] = "frame"  # the extractor reads the bone it rides
                frame.parent_type, frame.parent_bone = "BONE", name
                turned.append((frame, armature.matrix_world @ posed[name]))
                self._frames[(armature, name)] = frame
        if moves:
            self._relabel_keys(armature, moves, self._PLACED_CHANNELS)
            # 0 and 1 change places: the inverse takes their signs crosswise
            back = {n: [(1, m[1][1]), (0, m[0][1]), m[2]] for n, m in moves.items()}
            self._track("keys", armature, back)
        self._evaluate()
        for frame, source in turned:
            frame.matrix_parent_inverse = self._hold(armature, frame.parent_bone).inverted_safe()
            frame.matrix_basis = source
            self._unread.add(frame.name)

    @staticmethod
    def _spline_turns(params: Dict[str, Any]) -> bool:
        """Whether a ``spline_ik`` record turns its joints: an up reference, or
        a roll or twist that is driven or not zero."""
        twist = params.get("twist") or {}
        values = [twist.get(key, 0.0) for key in ("roll", "start", "end")]
        return bool(params.get("up_ref")) or any(
            isinstance(v, dict) or abs(float(v)) > 1e-9 for v in values
        )

    def _spline_mechanism(
        self, record: Any, armature: Any, names: Sequence[str], curve: Any, params: Dict[str, Any]
    ) -> None:
        """A spline chain whose joints TURN as the record says. Blender's
        Spline IK keeps its own minimal twist and solves after every constraint
        on its bones, so nothing can turn them after it: a hidden twin chain
        (``<bone>.spline``) carries the IK, and each solved bone copies its
        twin, aims its up axis at a ``<bone>.up`` helper whose Z is the up
        vector slerped from the start reference to the end one at
        ``t = i / (n - 1)`` (Maya's rule, measured on a tube rig), then rolls
        by ``roll + start + (end - start) * t`` about the chain. A re-oriented
        bone's frame helper rides the turned bone, so every record reading the
        joint reads the turn."""
        from mathutils import Matrix, Vector

        from blendertk.rig_utils._rig_utils import RigUtils

        solved = list(names[:-1])
        self._evaluate()
        joint_axes = {}  # the source joint's axes in each bone's own frame
        for name in solved:
            frame = self._frames.get((armature, name))
            bone = (armature.matrix_world @ armature.pose.bones[name].matrix).to_3x3()
            joint_axes[name] = (
                bone.normalized().inverted() @ frame.matrix_world.to_3x3().normalized()
                if frame is not None
                else Matrix.Identity(3)
            )
        twins: List[str] = []
        with RigUtils._active_mode(armature, "EDIT"):
            edit = armature.data.edit_bones
            parent = edit[solved[0]].parent
            for name in solved:
                source = edit[name]
                twin = edit.new(f"{name}.spline")
                twin.head, twin.tail, twin.roll = source.head.copy(), source.tail.copy(), source.roll
                twin.parent, twin.use_connect = parent, bool(twins)
                twin.use_deform, twin.inherit_scale = False, source.inherit_scale
                twins.append(twin.name)
                parent = twin
        for twin in twins:
            RigUtils.hide_bone(armature, twin)
            armature.data.bones[twin]["rig_graph"] = "helper"
        self._track("bones", armature, twins)
        # The IK reads its bones' own scale (a stretching chain's drivers set
        # it on the real bones): each twin reads its bone's scale CHANNELS, a
        # property, not the bone's result, which reads the twin.
        for name, twin in zip(solved, twins):
            for axis in range(3):
                fc = RigUtils._driver_add(armature.pose.bones[twin], "scale", axis)
                fc.driver.type = "SCRIPTED"
                fc.driver.expression = "s"
                RigUtils.add_prop_var(fc, "s", armature, f'pose.bones["{name}"].scale[{axis}]')
                self._track("driver", armature, fc)
        con = RigUtils.add_spline_ik(
            armature,
            twins[-1],
            curve,
            chain_count=len(twins),
            y_scale_mode="BONE_ORIGINAL",
            xz_scale_mode="NONE",
            use_curve_radius=False,
        )
        self._track("bone_constraint", armature.pose.bones[twins[-1]], con)

        up_ref = params.get("up_ref") or {}
        frames = self._up_frames(record, up_ref, solved[0]) if up_ref else (None, None)
        up_axis = Vector(params.get("up_axis") or (0.0, 1.0, 0.0))
        aim_axis = params.get("aim_axis")
        twist = params.get("twist") or {}
        for i, (name, twin) in enumerate(zip(solved, twins)):
            t = i / (len(solved) - 1) if len(solved) > 1 else 0.0
            pose_bone = armature.pose.bones[name]
            con = RigUtils.add_bone_constraint(
                armature, name, "COPY_TRANSFORMS", target=armature, subtarget=twin
            )
            self._track("bone_constraint", pose_bone, con)
            axes = joint_axes[name]
            sense = 1.0
            if aim_axis:
                along = axes @ Vector(aim_axis)
                if abs(along.y) < 0.999:
                    raise LookupError(f"{name}'s aim axis does not run down its bone")
                sense = 1.0 if along.y > 0 else -1.0
            flip = 0.0
            if frames[0] is not None:
                facing = axes @ up_axis
                k = max((0, 2), key=lambda a: abs(facing[a]))
                if abs(facing[k]) < 0.999:
                    raise LookupError(f"{name}'s up axis lies on neither its bone's X nor Z")
                flip = 0.0 if facing[k] > 0 else 180.0
                aim = self._helper(f"{name}.up")
                RigUtils._constraint(aim, "COPY_LOCATION", armature, subtarget=twin, head_tail=1.0)
                RigUtils._constraint(aim, "COPY_ROTATION", frames[0])
                if frames[1] is not None and t > 0.0:
                    RigUtils._constraint(aim, "COPY_ROTATION", frames[1], influence=t)
                con = RigUtils.add_bone_constraint(
                    armature,
                    name,
                    "TRACK_TO",
                    target=aim,
                    track_axis="TRACK_Y",
                    up_axis="UP_X" if k == 0 else "UP_Z",
                    use_target_z=True,
                )
                self._track("bone_constraint", pose_bone, con)
            self._spline_roll(armature, name, twist, t, sense, flip)

    def _spline_roll(
        self, armature: Any, name: str, twist: Dict[str, Any], t: float, sense: float, flip: float
    ) -> None:
        """Roll bone *name* about its own Y by ``roll + start + (end - start) * t``
        degrees (times *sense*, plus *flip*): a TRANSFORM constraint applied
        after the rest, its angle a constant or a driver over the plugs."""
        from blendertk.rig_utils._rig_utils import RigUtils

        values = {key: twist.get(key, 0.0) for key in ("roll", "start", "end")}
        sources = [
            {"plug": value["plug"], "role": key}
            for key, value in values.items()
            if isinstance(value, dict)
        ]
        angle = None
        if not sources:
            roll, start, end = (float(values[k]) for k in ("roll", "start", "end"))
            angle = sense * (roll + start + (end - start) * t) + flip
            if abs(angle) < 1e-9:
                return
        terms = {
            key: key if isinstance(value, dict) else repr(float(value))
            for key, value in values.items()
        }
        expr = (
            f"{sense!r} * ({terms['roll']} + {terms['start']}"
            f" + ({terms['end']} - {terms['start']}) * {t!r}) + {flip!r}"
        )
        con = RigUtils.add_bone_constraint(
            armature,
            name,
            "TRANSFORM",
            target=self._identity(),
            map_from="LOCATION",
            map_to="ROTATION",
            map_to_y_from="X",
            from_max_x=1.0,
            mix_mode_rot="AFTER",
            owner_space="LOCAL",
        )
        self._track("bone_constraint", armature.pose.bones[name], con)
        if angle is not None:
            con.to_min_y_rot = math.radians(angle)
        else:
            self._scalar_driver(con, "to_min_y_rot", None, f"radians({expr})", sources)

    def _up_frames(self, record: Any, up_ref: Dict[str, Any], leaf: str) -> Tuple[Any, Optional[Any]]:
        """The helpers whose Z is the record's up vector at the start and, for
        a start/end reference, at the end; the end one is the start's frame
        turned the SHORTEST way onto its vector, so blending the two by ``t``
        slerps the vector itself. An ``object_axis`` frame rides its object (its
        whole matrix, as Maya multiplies the up vector by it); an ``axis`` one
        is a world vector through the import's turn (``_g``)."""
        from mathutils import Matrix, Vector

        from blendertk.rig_utils._rig_utils import RigUtils

        kind = up_ref.get("kind")
        if kind not in ("axis", "object_axis"):
            raise LookupError(f"spline_ik builds no up reference of kind {kind!r}")
        refs = [up_ref] + ([up_ref["end"]] if up_ref.get("end") else [])
        z = Vector((0.0, 0.0, 1.0))
        frames: List[Any] = []
        first = None  # the start frame's rotation, for a constant end frame
        for index, ref in enumerate(refs):
            helper = self._helper(f"{leaf}.{'up_end' if index else 'up_start'}")
            if kind == "axis":
                vector = (self._g().to_3x3() @ Vector(ref.get("vector") or (0.0, 1.0, 0.0))).normalized()
                rotation = (
                    z.rotation_difference(vector).to_matrix()
                    if first is None
                    else (first @ z).rotation_difference(vector).to_matrix() @ first
                )
                first = rotation if first is None else first
                helper.matrix_world = rotation.to_4x4()
                frames.append(helper)
                continue
            source = next(
                (s for s in record.sources if s.get("role") == ref.get("role")), None
            )
            if source is None:
                raise LookupError(f"spline_ik's up reference names role {ref.get('role')!r}, no source has it")
            world = self._world_matrix(source["id"])
            vector = (world.to_3x3() @ Vector(ref.get("axis") or (0.0, 1.0, 0.0))).normalized()
            origin = Matrix.Translation(world.translation)
            if not frames:
                self._ride([(helper, source["id"], origin @ z.rotation_difference(vector).to_matrix().to_4x4())])
            else:
                # Rides the end object's origin; turned the shortest way from
                # the start frame onto a point riding at the end's vector.
                point = self._helper(f"{leaf}.up_end.point")
                self._ride([(helper, source["id"], origin), (point, source["id"], Matrix.Translation(world.translation + vector))])
                RigUtils._constraint(helper, "COPY_ROTATION", frames[0])
                RigUtils._constraint(helper, "DAMPED_TRACK", point, track_axis="TRACK_Z")
            frames.append(helper)
        return frames[0], (frames[1] if len(frames) > 1 else None)

    # ----------------------------------------------------------- curves
    def _build_curve_skin(self, record: Any, params: Dict[str, Any]) -> None:
        """``points/skin`` on a curve: the curve rebuilt as the BEZIER curve
        the source NURBS is (:meth:`_bezier_weights`), its CVs deformed as
        the skin deforms them (``params.method``, in ``ptk.FbxFile``'s words:
        dual quaternion, or the weighted sum a record without one means).
        Replaces the empty the carrier landed, under its name."""
        import bpy

        target_id = record.target["id"]
        node = self._rig.node(target_id)
        shape = dict(getattr(node, "shape", None) or {})
        weights = params.get("weights") or []
        bind = params.get("bind") or []
        rest = params.get("rest_points") or shape.get("cvs") or []
        if shape.get("form", "open") != "open" or not weights or len(weights) != len(rest):
            raise ValueError("a curve skin needs an open curve, its CVs and their weights")
        influences = [s["id"] for s in record.sources]
        if len(bind) != len(influences):
            raise ValueError("a curve skin needs one bind matrix per influence")
        degree = int(shape.get("degree", 3))
        knots = [float(k) for k in shape.get("knots") or []]
        knots = [knots[0], *knots, knots[-1]]  # Maya stores n + d - 1 knots
        geom = self._row_matrix(params.get("geom_matrix") or self._IDENTITY16).transposed()
        params_u = self._arc_samples(rest, knots, degree, self.CURVE_SAMPLES)
        leaf = target_id.rsplit("/", 1)[-1]
        # One empty per CV, where the skin puts it: an Armature constraint over
        # the influences' deforms, which blends them as a modifier does.
        from mathutils import Matrix, Vector

        # Deformed about the curve's own middle, not the world's origin: a
        # deform holds in single precision, and drops a scale near 1, over the
        # distance its points stand from where it turns them.
        stand = [(geom @ Vector((*point, 1.0))).xyz for point in rest]
        middle = sum(stand, Vector()) / len(stand)
        deforms = self._influence_deforms(leaf, influences, bind, middle)
        cvs: List[Any] = []
        for c, (point, row) in enumerate(zip(stand, weights)):
            if abs(sum(row) - 1.0) > 1e-3:
                raise ValueError(f"CV {c}'s weights sum to {sum(row):.4f}, not 1")
            empty = self._helper(f"{leaf}.cv{c}")
            empty.matrix_basis = Matrix.Translation(point - middle)
            con = empty.constraints.new("ARMATURE")
            con.use_deform_preserve_volume = params.get("method") == "dualQuaternion"
            for bone, weight in zip(deforms.data.bones, row):
                if weight > 1e-9:
                    target = con.targets.new()
                    target.target, target.subtarget, target.weight = deforms, bone.name, weight
            cvs.append(empty)

        def between(name: str, stack: Iterable[Tuple[int, float]]) -> Any:
            """An empty held at the CVs' weighted mean."""
            point, total = self._helper(name), 0.0
            for c, weight in stack:
                if weight > 1e-9:
                    total += weight
                    con = point.constraints.new("COPY_LOCATION")
                    con.target = cvs[c]
                    con.influence = weight / total
            return point

        samples = [
            between(f"{leaf}.s{s}", self._basis(knots, degree, u, len(rest)))
            for s, u in enumerate(params_u)
        ]
        controls = [
            between(f"{leaf}.b{b}", weights.items())
            for b, weights in enumerate(self._bezier_weights(knots, degree))
        ]
        self._evaluate()
        old = self._object(target_id)
        # The curve keeps the frame its node landed in (the import's unit scale
        # included): Spline IK measures a curve's length in the curve's own
        # space against bone lengths in the armature's, so a curve in world
        # meters under a centimeter rig fit its chain 100 times too long.
        frame = old.matrix_world.copy() if old is not None else Matrix.Identity(4)
        into = frame.inverted_safe()
        data = bpy.data.curves.new(leaf, "CURVE")
        data.dimensions = "3D"
        spline = data.splines.new("BEZIER")
        spline.bezier_points.add(len(controls) // 3)
        data.resolution_u = min(1024, math.ceil(self.CURVE_PIECES / (len(controls) // 3)))
        hooked: List[Tuple[Any, List[int]]] = []  # a control -> the curve's own points
        for index, point in enumerate(spline.bezier_points):
            point.handle_left_type = point.handle_right_type = "FREE"
            for side, attr in enumerate(("handle_left", "co", "handle_right")):
                # an end's outer handle stands on its point
                at = min(max(3 * index + side - 1, 0), len(controls) - 1)
                setattr(point, attr, into @ controls[at].matrix_world.translation)
                if hooked and hooked[-1][0] == controls[at]:
                    hooked[-1][1].append(3 * index + side)
                else:
                    hooked.append((controls[at], [3 * index + side]))
        curve = bpy.data.objects.new(leaf, data)
        (old.users_collection[0] if old is not None and old.users_collection else self._helper_collection()).objects.link(curve)
        if old is not None:
            self._stand_for(curve, old, leaf)
        curve.matrix_world = frame
        for control, indices in hooked:
            hook = curve.modifiers.new(control.name, "HOOK")
            hook.object = control
            hook.vertex_indices_set(indices)
            hook.matrix_inverse = control.matrix_world.inverted() @ frame
        if old is None:
            self._track("object", None, curve)
        self._unread.add(curve.name)
        self._by_leaf[leaf] = [curve]
        self._told[target_id] = (curve, "")
        self._curves[target_id] = (curve, samples)

    def _stand_for(self, obj: Any, old: Any, name: str) -> None:
        """Put the new *obj* where *old* is in the scene: under its parent, over what hangs
        under it, as hidden, with its keys and its *name*."""
        self._track("attrs", old, {"name": old.name})
        self._track("object", None, obj)
        old.name = f"{name}.carrier"
        obj.name = name
        obj.parent, obj.parent_type, obj.parent_bone = old.parent, old.parent_type, old.parent_bone
        obj.matrix_parent_inverse = old.matrix_parent_inverse
        obj.rotation_mode = old.rotation_mode
        self._stood[obj.name] = (obj, old)  # as hidden as it, once the build no longer shows it
        self._evaluable.append(obj)
        played = old.animation_data
        if played is not None and played.action is not None:
            own = obj.animation_data_create()
            own.action = played.action
            if getattr(played, "action_slot", None) is not None:
                own.action_slot = played.action_slot
        for child in list(old.children):
            self._track("reparent", child, (old, child.matrix_parent_inverse.copy(), child.matrix_basis.copy()))
            child.parent = obj

    def _influence_deforms(
        self, leaf: str, influences: Sequence[str], bind: Sequence[Sequence[float]], middle: Any
    ) -> Any:
        """A hidden armature of one bone per influence, resting at the origin
        and posed by that influence's deform of points given from *middle*
        (the way there, its bind matrix, then its world): what an Armature
        constraint needs to blend influences of any kind, a bone's own rest
        being no skin's bind."""
        from mathutils import Matrix

        from blendertk.rig_utils._rig_utils import RigUtils

        armature = RigUtils.create_armature(f"{leaf}.influences", collection=self._helper_collection())
        armature["rig_graph"] = "helper"
        armature.hide_select = armature.hide_viewport = armature.hide_render = True
        self._track("object", None, armature)
        with RigUtils._active_mode(armature, "EDIT"):
            for index, _influence in enumerate(influences):
                bone = armature.data.edit_bones.new(f"influence{index}")
                bone.head, bone.tail, bone.roll = (0.0, 0.0, 0.0), (0.0, 1.0, 0.0), 0.0
        for bone, influence, matrix in zip(armature.pose.bones, influences, bind):
            bone.bone["rig_graph"] = "helper"
            self._child_of(
                bone,
                ("world", influence),
                self._row_matrix(matrix).transposed() @ Matrix.Translation(middle),
            )
        return armature

    _IDENTITY16 = [1.0, 0, 0, 0, 0, 1.0, 0, 0, 0, 0, 1.0, 0, 0, 0, 0, 1.0]

    @staticmethod
    def _basis(knots: Sequence[float], degree: int, u: float, count: int) -> List[Tuple[int, float]]:
        """``[(cv index, N(u))]`` -- the nonzero B-spline basis at *u*
        (Cox-de Boor, the clamped end included)."""
        last = len(knots) - degree - 2
        span = degree
        while span < last and u >= knots[span + 1]:
            span += 1
        values = [1.0]
        left, right = [0.0] * (degree + 1), [0.0] * (degree + 1)
        for j in range(1, degree + 1):
            left[j] = u - knots[span + 1 - j]
            right[j] = knots[span + j] - u
            saved = 0.0
            next_values = []
            for r in range(j):
                denom = right[r + 1] + left[j - r]
                temp = values[r] / denom if denom else 0.0
                next_values.append(saved + right[r + 1] * temp)
                saved = left[j - r] * temp
            next_values.append(saved)
            values = next_values
        return [(span - degree + k, v) for k, v in enumerate(values) if 0 <= span - degree + k < count]

    @staticmethod
    def _bezier_weights(knots: Sequence[float], degree: int) -> List[Dict[int, float]]:
        """The control points of the cubic Bezier curve a NURBS (of degree 3
        or less, unweighted) is, end to end, each ``{cv index: its weight}``:
        three a span and one more. A span's point ``k`` is the curve's blossom
        at ``degree - k`` times its start and ``k`` times its end, raised to
        a cubic where the curve is of less."""
        if not 1 <= degree <= 3:
            raise ValueError(f"a curve skin rebuilds degree 1 to 3, not {degree}")

        def mix(*terms: Tuple[float, Dict[int, float]]) -> Dict[int, float]:
            out: Dict[int, float] = {}
            for factor, weights in terms:
                for c, weight in weights.items():
                    out[c] = out.get(c, 0.0) + factor * weight
            return out

        points: List[Dict[int, float]] = []
        for k in range(degree, len(knots) - degree - 1):
            lo, hi = knots[k], knots[k + 1]
            if hi <= lo:
                continue
            span = []
            for ends in range(degree + 1):
                at = [lo] * (degree - ends) + [hi] * ends
                row = {j: {j: 1.0} for j in range(k - degree, k + 1)}
                for r in range(1, degree + 1):
                    for j in range(k, k - degree + r - 1, -1):
                        a = (at[r - 1] - knots[j]) / (knots[j + degree - r + 1] - knots[j])
                        row[j] = mix((1.0 - a, row[j - 1]), (a, row[j]))
                span.append(row[k])
            for d in range(degree, 3):  # degree elevation: the same curve, one point more
                span = (
                    [span[0]]
                    + [
                        mix((i / (d + 1.0), span[i - 1]), (1.0 - i / (d + 1.0), span[i]))
                        for i in range(1, d + 1)
                    ]
                    + [span[d]]
                )
            points += span[1:] if points else span
        return points

    def _arc_samples(self, cvs: Sequence[Sequence[float]], knots: Sequence[float], degree: int, count: int) -> List[float]:
        """*count* parameters, evenly spaced along the rest curve's length."""
        lo, hi = knots[degree], knots[len(knots) - degree - 1]
        fine = [lo + (hi - lo) * k / 1000.0 for k in range(1001)]
        points = []
        for u in fine:
            p = [0.0, 0.0, 0.0]
            for c, n in self._basis(knots, degree, u, len(cvs)):
                for a in range(3):
                    p[a] += n * cvs[c][a]
            points.append(p)
        lengths = [0.0]
        for a, b in zip(points, points[1:]):
            lengths.append(lengths[-1] + math.dist(a, b))
        out, j = [], 0
        for s in range(count):
            want = lengths[-1] * s / (count - 1)
            while j < len(lengths) - 2 and lengths[j + 1] < want:
                j += 1
            span = lengths[j + 1] - lengths[j]
            t = (want - lengths[j]) / span if span else 0.0
            out.append(min(hi, fine[j] + (fine[j + 1] - fine[j]) * t))
        return out

    def _arc_length(self, source: Dict[str, Any]) -> Tuple[Any, str]:
        """``(object, property)`` holding a curve's arc length in the measure's
        space: the sum of the rebuilt curve's segments over the space's scale."""
        from blendertk.rig_utils._rig_utils import RigUtils

        key = (source["id"], source.get("space"))
        if key in self._measures:
            return self._measures[key]
        if source["id"] not in self._curves:
            raise LookupError(f"curve {source['id']!r} was not rebuilt (no curve skin built)")
        curve, samples = self._curves[source["id"]]
        prop = "arc_length" + (
            "_" + source["space"].rsplit("/", 1)[-1] if source.get("space") else ""
        )
        RigUtils.ensure_custom_prop(curve, prop, 0.0)
        fc = RigUtils._driver_add(curve, f'["{prop}"]')
        self._drivers.append(curve)
        self._track("driver", curve, fc)
        names = []
        for index, (a, b) in enumerate(zip(samples, samples[1:])):
            var = fc.driver.variables.new()
            var.name, var.type = f"v{index}", "LOC_DIFF"
            var.targets[0].id, var.targets[1].id = a, b
            names.append(var.name)
        if source.get("space"):
            target, bone = self._ref(("world", source["space"]))
            var = fc.driver.variables.new()
            var.name, var.type = "s", "TRANSFORMS"
            var.targets[0].id = target
            if bone:
                var.targets[0].bone_target = bone
            var.targets[0].transform_type = "SCALE_X"
            var.targets[0].transform_space = "WORLD_SPACE"
            divisor = "s"
        else:
            divisor = repr(self._g_scale())
        fc.driver.type = "SCRIPTED"
        fc.driver.expression = f"({'+'.join(names)}) / {divisor}"
        self._measures[key] = (curve, prop)
        return self._measures[key]
