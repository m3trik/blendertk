# !/usr/bin/python
# coding=utf-8
"""A rig graph's ``transform/spline_ik`` record where Blender's own Spline IK cannot say it, both
ways (schema 15.88).

A chain lies along its curve by Blender's Spline IK wherever that plays as its source does. It
measures the bones in the curve's own space, though, takes the whole curve along to a first joint
that stands off it, and turns the bone that crosses the curve's end only in part: Maya strides
along the curve a bone at a time, as the frame the chain turns in sees it. That is one Geometry
Nodes group of no Python, *Spline Handle* (:data:`SPLINE_HANDLE`): the inputs Maya's own handle has, on
one hidden object, which gives a point a joint. Each bone takes its own.

``import bpy`` and ``mathutils`` are deferred into the call bodies.
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Sequence, Tuple

import pythontk as ptk

from blendertk.core_utils._core_utils import CoreUtils
from blendertk.node_utils._node_groups import NodeInputs, PlacingGroup
from blendertk.rig_utils._rig_graph_paths import _PathWiring, _RigGraphPathsInternal
from blendertk.rig_utils._rig_utils import RigUtils


class _HandleWiring(_PathWiring):
    """The formula of the *Spline Handle* node group (``ptk.MaIk``'s spline).

    It is worked out in what the chain hangs in, where the object that wears it stands: there a
    bone is as long as it is, however what holds the chain or the curve is sized. That object's
    mesh is the chain laid out straight, a point a joint and one at its end, a bone's length from
    one to the next."""

    #: The point's attribute that holds how a joint of it stands, and those it is given: how each
    #: joint's bone is turned off the one before by no turn of its own (at the chain's end: its
    #: last joint off that one's bone), the axes that joint has in its bone, and its share of a ramp.
    MADE, REST, AXES, RAMP = "joint", "rest", "axes", "ramp"
    #: The axis of a bone that runs along the curve.
    DOWN = (0.0, 1.0, 0.0)
    #: How near a right angle an up is to a bone's own for the nearer sign to be the plus, by its cosine:
    #: what single precision tells from one.
    SQUARE = 1e-6

    def handle(self) -> None:
        """Wire the group: the points of its mesh, each holding where its joint stands."""
        given, one, each = self.given, self.one, self.each
        chain = given["Geometry"]
        bones = one("SUBTRACT", self.node("GeometryNodeAttributeDomainSize", chain, component="MESH"), 1.0)
        rail, last, lined = self._rail()
        out = self._runs_out(rail, last, lined)
        root = self.pick(given["Root on Curve"], (0.0, 0.0, 0.0), self._at(rail, 0), "VECTOR")
        start, stop = self.repeat(
            bones, Chain=("GEOMETRY", chain), Place=("VECTOR", root), Along=("FLOAT", 0.0), On=("BOOLEAN", given["Root on Curve"]), Turn=("ROTATION", None)
        )  # fmt: skip
        turn = start.outputs
        at, here = turn["Iteration"], turn["Place"]
        length = one("ABSOLUTE", one("SUBTRACT", self._down(chain, one("ADD", at, 1.0)), self._down(chain, at)))
        there, along, on = self._stride(rail, last, lined, out, here, length, turn["Along"], turn["On"])
        way = each("SUBTRACT", there, here)
        turned = self._turned(chain, at, one("SUBTRACT", bones, 1.0), here, way, turn["Turn"])
        index = self.node("GeometryNodeInputIndex")
        mine, on_from = (self.node("FunctionNodeCompare", index, at, data_type="INT", operation=how) for how in ("EQUAL", "GREATER_EQUAL"))
        # the chain's end: where its last bone ends, turned as that one's joint, for what is held there
        ends = self.turned(turned, self.node("GeometryNodeInputNamedAttribute", self.REST, data_type="QUATERNION"))
        stands = self.node("FunctionNodeCombineTransform", self.pick(mine, there, here, "VECTOR"), self.pick(mine, ends, turned, "ROTATION"))
        held = self.node("GeometryNodeStoreNamedAttribute", turn["Chain"], on_from, self.MADE, stands, data_type="FLOAT4X4", domain="POINT")
        self.feed(stop, held, there, along, on, turned)
        made = self.node("GeometryNodeInputNamedAttribute", self.MADE, data_type="FLOAT4X4")
        self.give(self.node("GeometryNodeSetPosition", stop.outputs["Chain"], None, self.node("FunctionNodeSeparateTransform", made)))  # each drawn at its joint

    def _rail(self) -> Tuple[Any, Any, Any]:
        """``(the curve as a line of points, the number of its last, whether it is a polyline)``."""
        drawn, count, _closed, steps, lined, _curved = self._drawn("RELATIVE")
        line = self.node("GeometryNodeMeshLine", self.one("ADD", steps, 1.0))
        return self.node("GeometryNodeSetPosition", line, None, self._point(drawn, count, self.node("GeometryNodeInputIndex"))), steps, lined

    def _at(self, geometry: Any, index: Any) -> Any:
        """Where the point *index* of *geometry* stands."""
        return self.node("GeometryNodeSampleIndex", geometry, self.node("GeometryNodeInputPosition"), index, data_type="FLOAT_VECTOR", domain="POINT", clamp=True)

    def _down(self, chain: Any, index: Any) -> Any:
        """How far down the straight *chain* its joint *index* stands."""
        return self.parts(self._at(chain, index))[0]

    def _about(self, rail: Any, last: Any, lined: Any, index: Any) -> Tuple[Any, Any, Any, Any]:
        """The parabola of the curve about its point *index*, one with a point to each side of it:
        which that is, where it stands, the step there and how that changes, by nothing on a polyline."""
        index = self.node("ShaderNodeClamp", index, 1.0, self.one("SUBTRACT", last, 1.0))
        before, here, after = (self._at(rail, self.one("ADD", index, by)) for by in (-1.0, 0.0, 1.0))
        bent = self.each("SUBTRACT", self.each("ADD", before, after), self.each("SCALE", here, 2.0))
        return index, here, self.each("SCALE", self.each("SUBTRACT", after, before), 0.5), self.pick(lined, bent, (0.0, 0.0, 0.0), "VECTOR")

    def _nearest(self, rail: Any, last: Any, lined: Any, here: Any) -> Tuple[Any, Any]:
        """``(where the curve is nearest to *here*, how far along it that is)``: about its nearest
        point, for the straight steps it is drawn by turn at each of theirs alone."""
        one, each = self.one, self.each
        near = self.node("GeometryNodeSampleNearest", rail, here, domain="POINT")
        index, stands, step, bent = self._about(rail, last, lined, near)
        off = each("SUBTRACT", stands, here)
        share = one("DIVIDE", self.dot(off, step), one("ADD", self.dot(step, step), self.dot(off, bent)))
        share = one("SUBTRACT", self.node("ShaderNodeClamp", one("SUBTRACT", index, share), 0.0, last), index)
        moved = each("SCALE", each("ADD", step, each("SCALE", bent, one("MULTIPLY", share, 0.5))), share)
        on_line = self.node("GeometryNodeProximity", rail, None, here, target_element="EDGES")
        return self.pick(lined, each("ADD", stands, moved), on_line, "VECTOR"), self.pick(lined, one("ADD", index, share), near)

    def _runs_out(self, rail: Any, last: Any, lined: Any) -> Tuple[Any, Any]:
        """Where the curve ends, and the way it goes there."""
        end = self._at(rail, last)
        step = self.each("SUBTRACT", end, self._at(rail, self.one("SUBTRACT", last, 1.0)))
        return end, self.each("NORMALIZE", self.each("ADD", step, self.each("SCALE", self._about(rail, last, lined, last)[3], 0.5)))

    def _stride(self, rail: Any, last: Any, lined: Any, out: Tuple[Any, Any], here: Any, length: Any, along: Any, on: Any) -> Tuple[Any, Any, Any]:
        """``(where a bone of *length* from *here* ends, how far along the curve that is, whether it
        is on it)``: at the first place past *along* that is so far off, straight on past the curve's
        end; from off the curve, toward its nearest point until that is within reach."""
        one, each = self.one, self.each
        off, near = self._nearest(rail, last, lined, here)
        gap = each("LENGTH", each("SUBTRACT", off, here))
        lands = self.node("FunctionNodeBooleanMath", on, self.node("FunctionNodeCompare", gap, length, data_type="FLOAT", operation="LESS_THAN"), operation="OR")
        begins = self.pick(on, near, along)
        index = self.node("GeometryNodeInputIndex")
        ahead = self.node("FunctionNodeCompare", index, begins, data_type="FLOAT", operation="GREATER_THAN")
        beyond = each("LENGTH", each("SUBTRACT", self.node("GeometryNodeInputPosition"), here))
        beyond = self.node("FunctionNodeCompare", beyond, length, data_type="FLOAT", operation="GREATER_EQUAL")
        first = self.node("GeometryNodeAttributeStatistic", rail, self.node("FunctionNodeBooleanMath", ahead, beyond, operation="AND"), index, out=3, data_type="FLOAT", domain="POINT")
        runs = self.node("FunctionNodeCompare", first, 0.5, data_type="FLOAT", operation="GREATER_THAN")
        # on the straight step that ends there, then as the curve bends over it
        before = one("SUBTRACT", first, 1.0)
        begin = self._at(rail, before)
        step, lead = each("SUBTRACT", self._at(rail, first), begin), each("SUBTRACT", begin, here)
        slow, pace = self.dot(lead, step), self.dot(step, step)
        short = one("SUBTRACT", self.dot(lead, lead), one("MULTIPLY", length, length))
        root = one("SQRT", one("MAXIMUM", one("SUBTRACT", one("MULTIPLY", slow, slow), one("MULTIPLY", pace, short)), 0.0))
        share = one("DIVIDE", one("SUBTRACT", root, slow), pace)
        bends = one("MULTIPLY", one("MULTIPLY", share, one("SUBTRACT", share, 1.0)), 0.5)
        meets = each("ADD", each("ADD", begin, each("SCALE", step, share)), each("SCALE", self._about(rail, last, lined, first)[3], bends))
        # past the end: straight on, as far as the bone still reaches
        end, on_way = out
        left = each("SUBTRACT", end, here)
        down = self.dot(left, on_way)
        far = one("SQRT", one("MAXIMUM", one("ADD", one("SUBTRACT", one("MULTIPLY", down, down), self.dot(left, left)), one("MULTIPLY", length, length)), 0.0))
        past = each("ADD", end, each("SCALE", on_way, one("SUBTRACT", far, down)))
        strides = self.pick(runs, past, meets, "VECTOR")
        reaches = each("ADD", here, each("SCALE", each("SUBTRACT", off, here), one("DIVIDE", length, gap)))
        now = self.pick(runs, one("ADD", last, 1.0), one("ADD", before, share))
        return self.pick(lands, reaches, strides, "VECTOR"), self.pick(lands, along, now), lands

    def _turned(self, chain: Any, at: Any, last: Any, here: Any, way: Any, over: Any) -> Any:
        """How the bone of joint *at*, *last* that of the chain's last, is turned to go its *way*
        from *here*, *over* how the one before it is: swung there from no turn of its own, then
        rolled about its way, to have its up as the twist controls say where they are on."""
        given, one = self.given, self.one
        share = one("DIVIDE", at, one("MAXIMUM", last, 1.0))
        past = self.node("FunctionNodeCompare", at, 0, data_type="INT", operation="GREATER_THAN")
        rest, axes = (self.node("GeometryNodeSampleIndex", chain, self.node("GeometryNodeInputNamedAttribute", name, data_type="QUATERNION"), at, data_type="QUATERNION", domain="POINT") for name in (self.REST, self.AXES))
        swung = self.node("FunctionNodeAlignRotationToVector", self.turned(over, rest), 1.0, way, axis="Y")
        kind = given["Twist Value Type"]
        kinds = [self.node("FunctionNodeCompare", kind, number, data_type="INT", operation="EQUAL") for number in (1, 2)]
        begins, ends = self.pick(kinds[0], 0.0, given["Twist Start"]), self.pick(kinds[1], given["Twist End"], 0.0)
        ramp = self.node("GeometryNodeSampleIndex", chain, self.node("GeometryNodeInputNamedAttribute", self.RAMP, data_type="FLOAT"), at, data_type="FLOAT", domain="POINT")
        ramp = self.pick(kinds[1], 0.0, one("MULTIPLY", ramp, given["Twist Ramp Multiplier"]))
        turn = one("ADD", begins, one("MULTIPLY", one("SUBTRACT", ends, begins), share))
        turn = one("ADD", given["Roll"], self.pick(past, 0.0, one("ADD", turn, ramp)))
        even = self.pick(past, given["Roll"], one("DIVIDE", given["Twist End"], one("MAXIMUM", last, 1.0)))
        turn = self.pick(given["Enable Twist Controls"], even, one("ADD", turn, self._faces(self.turned(swung, axes), self._upward(here, share))))
        return self.node("FunctionNodeRotateRotation", swung, self.about(self.each("NORMALIZE", way), turn), rotation_space="GLOBAL")

    def _faces(self, stands: Any, up: Any) -> Any:
        """The angle, about the forward axis of a joint that *stands* so, from its own up to *up*,
        by the nearer of its signs where that is asked."""
        given, one, each = self.given, self.one, self.each
        front, own = (self.node("FunctionNodeRotateVector", given[name], stands) for name in ("Forward Axis", "Up Axis"))
        along, across = self.dot(own, up), self.dot(front, each("CROSS_PRODUCT", own, up))
        away = self.node("FunctionNodeCompare", along, -self.SQUARE, data_type="FLOAT", operation="LESS_THAN")
        sign = self.pick(self.node("FunctionNodeBooleanMath", given["Closest Up Axis"], away, operation="AND"), 1.0, -1.0)
        return one("ARCTAN2", one("MULTIPLY", across, sign), one("MULTIPLY", along, sign))

    def _upward(self, here: Any, share: Any) -> Any:
        """The way up at *here*, the *share* of the chain from its start: the start's, or swept in
        the world from the start's to the end's."""
        given, each, one = self.given, self.each, self.one
        stands = self.node("GeometryNodeObjectInfo", self.node("GeometryNodeSelfObject"), transform_space="ORIGINAL")

        def faced(of: str) -> Any:
            vector, by = given[f"World Up Vector{of}"], given[f"World Up Object{of}"]
            frame = self.node("GeometryNodeObjectInfo", by, transform_space="RELATIVE")
            place = self.node("GeometryNodeObjectInfo", by, out=1, transform_space="RELATIVE")
            out = vector
            for number, told in ((1, each("SUBTRACT", place, here)), (2, self.node("FunctionNodeTransformDirection", vector, frame))):
                told = self.node("FunctionNodeTransformDirection", told, stands)
                out = self.pick(self.node("FunctionNodeCompare", given["World Up Type"], number, data_type="INT", operation="EQUAL"), out, told, "VECTOR")
            return each("NORMALIZE", out)

        start, end = faced(""), faced(" End")
        across = each("CROSS_PRODUCT", start, end)
        angle = one("ARCTAN2", each("LENGTH", across), self.dot(start, end))
        swept = self.node("FunctionNodeRotateVector", start, self.about(across, one("MULTIPLY", angle, share)))
        up = self.pick(given["Start and End"], start, swept, "VECTOR")
        return self.node("FunctionNodeTransformDirection", up, self.node("FunctionNodeInvertMatrix", stands))


class _SplineHandle(PlacingGroup):
    """The *Spline Handle* node group, its inputs named as Maya names those of its handle."""

    WIRING, STANDS, WITHIN = _HandleWiring, _HandleWiring.MADE, True
    #: ``World Up Type``, by its number.
    UPS = ("axis", "object", "object_axis")
    #: ``Twist Value Type``, by its number.
    TWISTS = ("linear", "start_end", "ramp")
    _TURN = {"subtype": "ANGLE"}
    INPUTS = (
        ("Curve", "NodeSocketObject", None),
        ("Root on Curve", "NodeSocketBool", True),
        ("Roll", "NodeSocketFloat", 0.0, _TURN),
        ("Twist Start", "NodeSocketFloat", 0.0, _TURN),
        ("Twist End", "NodeSocketFloat", 0.0, _TURN),
        ("Twist Ramp Multiplier", "NodeSocketFloat", 0.0, _TURN),
        ("Twist Value Type", "NodeSocketInt", 0),
        ("Enable Twist Controls", "NodeSocketBool", False),
        ("Forward Axis", "NodeSocketVector", (1.0, 0.0, 0.0)),
        ("Up Axis", "NodeSocketVector", (0.0, 1.0, 0.0)),
        ("Closest Up Axis", "NodeSocketBool", False),
        ("World Up Type", "NodeSocketInt", 0),
        ("Start and End", "NodeSocketBool", False),
        ("World Up Object", "NodeSocketObject", None),
        ("World Up Vector", "NodeSocketVector", (0.0, 0.0, 1.0)),
        ("World Up Object End", "NodeSocketObject", None),
        ("World Up Vector End", "NodeSocketVector", (0.0, 0.0, 1.0)),
    )

    def __init__(self) -> None:
        super().__init__("Spline Handle", self.INPUTS, _HandleWiring.handle)


SPLINE_HANDLE = _SplineHandle()


class _RigGraphSplinesInternal(_RigGraphPathsInternal):
    """The builder's half: a chain laid along its curve by the group."""

    def _lay_by_handle(self, record: Any, params: Dict[str, Any], armature: Any, solved: Sequence[str], curve: Any) -> Any:
        """Lay the bones *solved* of *armature*, which run head to tail, along *curve* by the
        *Spline Handle* group (:data:`SPLINE_HANDLE`), as the ``spline_ik`` *record* says: each
        value of it an input there, on one hidden object that stands where the chain's first joint
        does by its own place; each bone takes its own point of that, and keeps its own size.

        Returns:
            (Object): That object.

        Raises:
            RigRefusal: What the group has no input for, or a bone that takes the size of the
                one before it.
        """

        if params.get("carried") or (params.get("stretch") or {}).get("enabled"):
            raise ptk.RigRefusal("a chain that fits its curve, or takes it along, is laid by no node group here")
        bones = armature.data.bones
        for above, name in zip(solved, solved[1:]):
            if bones[name].inherit_scale == "FULL" and self._own_sized(armature, above):
                raise ptk.RigRefusal(f"{name} takes the size of the joint before it")
        named = f"{record.name or self._leaf_of(record)}.{record.op}"
        chain = record.target["chain"]
        host = self._host(named, self._straight(named, armature, chain, solved, params.get("twist") or {}))
        self._stand_at_root(host, armature, solved[0])
        for at, name in enumerate(solved):  # a joint's own size draws its bone longer, and moves all past it
            fc = RigUtils._driver_add(host.data.shape_keys.key_blocks[at + 1], "value")
            self._reads_channel(fc, "s - 1.0", armature, {"s": (name, "scale", 1)})
        modifier = host.modifiers.new(record.name or SPLINE_HANDLE.name, "NODES")
        modifier.node_group = self._shared_group(SPLINE_HANDLE)
        inputs, (given, numbers) = NodeInputs(modifier), self._handle_said(record, params, curve)
        for what, value in given.items():
            inputs[what] = value
        for what, value in numbers.items():
            if not self._put_number(host, inputs.path(what), value, math.radians(1.0)):
                inputs[what] = math.radians(float(value))
        host.update_tag()
        for at, name in enumerate(solved):
            con = RigUtils.add_bone_constraint(armature, name, "GEOMETRY_ATTRIBUTE", host, sample_index=at, **self._placed_by(host))
            self._track("bone_constraint", armature.pose.bones[name], con)
        self._end_named(armature.pose.bones[solved[-1]], params)
        if params.get("blend") is None:  # as Blender's own solver leaves them (:meth:`_lay_along`)
            self._prefer(armature, chain, solved)
            if self._roots(params):
                first = armature.pose.bones[solved[0]]
                self._track("attrs", first, {"location": tuple(first.location)})
                first.location = (0.0, 0.0, 0.0)
        return host

    @staticmethod
    def _placed_by(host: Any) -> Dict[str, Any]:
        """What has a constraint take a point of the group on *host* for the place and the turn of
        its owner, as what *host* hangs in sees them: its owner's size is its own."""
        return {**SPLINE_HANDLE.held(), "owner_space": "CUSTOM", "space_object": host, "apply_target_transform": False, "mix_scl": False}

    def _hold_there(self, record: Any, params: Dict[str, Any], host: Any, count: int) -> bool:
        """Hold the handle of the chain of *record*, of *count* bones laid by the group on *host*,
        at the point that has for the chain's end: whether it hangs where that chain does, and so
        turns as its last joint."""
        handle = next((s["id"] for s in record.sources if s.get("role") == "handle"), None)
        first, above = record.target["chain"][0], ptk.RigGraph.parent_of
        if handle is None or params.get("blend") is not None or above(handle) != above(first):
            return False
        if self._sets_aside(first) and not self._sized_evenly(above(first)):
            return False
        self._constrain_to(handle, "GEOMETRY_ATTRIBUTE", host, sample_index=count, **self._placed_by(host))
        return True

    def _own_sized(self, armature: Any, name: str) -> bool:
        """Whether the bone *name* has a size of its own, now or as it plays; a twin plays one where the
        bone it follows does."""
        size, plays = armature.pose.bones[name].scale, self._follows.get((armature, name), name)
        return any(abs(part - 1.0) > 1e-6 for part in size) or self._driven_or_keyed(armature, f'pose.bones["{plays}"].scale')

    def _straight(self, named: str, armature: Any, chain: Sequence[str], solved: Sequence[str], twist: Dict[str, Any]) -> Any:
        """The mesh the group reads: the bones *solved* laid out straight, a point a joint and one
        at the end, with a shape each that draws its bone as long again; at each, how the bone
        is turned off the one before by no turn of its joint's own, the axes of that joint in it, and
        its share of a ramp; at the end, how the last joint is turned off its bone."""
        import bpy
        from mathutils import Matrix

        bones, runs = armature.data.bones, [0.0]
        for name in solved:
            runs.append(runs[-1] + bones[name].length)
        mesh = bpy.data.meshes.new(named)
        mesh.from_pydata([(run, 0.0, 0.0) for run in runs], [], [])
        axes = [self._axes_beneath(armature, node_id, name).to_quaternion() for node_id, name in zip(chain, solved)]
        for held, turn in zip(mesh.attributes.new(_HandleWiring.AXES, "QUATERNION", "POINT").data, axes):
            held.value = turn
        rest = mesh.attributes.new(_HandleWiring.REST, "QUATERNION", "POINT").data
        for at, (node_id, name) in enumerate(zip(chain, solved)):
            above = bones[name].parent
            stands = (above.matrix_local.inverted() if above else Matrix.Identity(4)) @ bones[name].matrix_local
            rest[at].value = (stands.to_3x3() @ Matrix(self._joint_turn(armature, node_id, name)((0.0, 0.0, 0.0)).tolist())).to_quaternion()
        rest[len(solved)].value = (bones[solved[-1]].matrix_local.to_3x3().normalized().inverted() @ self._joint_frame(armature, solved[-1]).to_3x3().normalized()).to_quaternion()
        turns = twist.get("turns") or ()
        if turns:
            if len(turns) != len(solved):
                raise ptk.RigRefusal("a twist's ramp turns other joints than its chain has")
            for held, turn in zip(mesh.attributes.new(_HandleWiring.RAMP, "FLOAT", "POINT").data, turns):
                held.value = float(turn)
        carrier = bpy.data.objects.new(named, mesh)  # a shape is an object's to give
        carrier.shape_key_add(name="Basis")
        for at, name in enumerate(solved):
            shape = carrier.shape_key_add(name=name, from_mix=False)
            shape.slider_min, shape.slider_max = -10.0, 10.0
            for past in range(at + 1, len(runs)):
                shape.data[past].co.x += bones[name].length
        bpy.data.objects.remove(carrier)
        return mesh

    def _stand_at_root(self, host: Any, armature: Any, first: str) -> None:
        """Hang *host* in what the chain of the bone *first* hangs in, where that bone stands by
        its own channels, its axes those of what it hangs in: less that one's own size, where the
        joint sets it aside."""
        from mathutils import Matrix

        bone = armature.data.bones[first]
        above = bone.parent
        stands = bone.matrix_local.copy()
        host.parent = armature
        if above is not None:
            host.parent_type, host.parent_bone = "BONE", above.name
            host.matrix_parent_inverse = Matrix.Translation((0.0, -above.length, 0.0))
            stands = above.matrix_local.inverted() @ stands
            if bone.inherit_scale != "FULL":
                for axis in range(3):
                    self._reads_channel(RigUtils._driver_add(host, "scale", axis), "1.0 / s", armature, {"s": (above.name, "scale", axis)})
        runs = RigUtils.location_axes(bone)
        if above is not None:
            runs = above.matrix_local.to_3x3().normalized().inverted() @ runs
        for axis in range(3):
            parts = [(at, runs[axis][at]) for at in range(3) if abs(runs[axis][at]) > 1e-6]
            text = " + ".join([repr(float(stands.translation[axis])), *(f"{by!r} * {'xyz'[at]}" for at, by in parts)])
            self._reads_channel(RigUtils._driver_add(host, "location", axis), text, armature, {"xyz"[at]: (first, "location", at) for at, _by in parts})

    def _reads_channel(self, fc: Any, text: str, armature: Any, reads: Dict[str, Tuple[str, str, int]]) -> None:
        """Have the driver *fc* work out *text* of own channels of *armature*'s bones: *reads*,
        ``{name: (bone, channel, axis)}``. A property, never the bone's result, which the chain is."""
        fc.driver.type = "SCRIPTED"
        fc.driver.expression = text
        for name, (bone, channel, axis) in reads.items():
            RigUtils.add_prop_var(fc, name, armature, f'pose.bones["{bone}"].{channel}[{axis}]')

    def _handle_said(self, record: Any, params: Dict[str, Any], curve: Any) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        """``(what the group is given, its angles in degrees: numbers, keys or plugs)`` for what
        *params* say of a chain."""
        twist, ref = params.get("twist") or {}, params.get("up_ref") or {}
        kind = twist.get("distribution", "linear")
        if kind not in SPLINE_HANDLE.TWISTS or kind == "linear" and twist.get("start"):
            raise ptk.RigRefusal(f"a {kind} twist that begins at its start")
        given: Dict[str, Any] = {"Curve": curve, "Root on Curve": self._roots(params), "Twist Value Type": SPLINE_HANDLE.TWISTS.index(kind)}
        numbers = {"Roll": twist.get("roll", 0.0), "Twist End": twist.get("end", 0.0), "Twist Start": twist.get("start", 0.0), "Twist Ramp Multiplier": twist.get("scale", 0.0)}
        if ref:
            given.update({"Enable Twist Controls": True, "Closest Up Axis": bool(params.get("up_axis_closest")), "Start and End": bool(ref.get("end")), **self._solved_up(record, ref)})
            if ref.get("end"):
                ends = self._solved_up(record, {**ref["end"], "kind": ref.get("kind")})
                given.update({f"{name} End": value for name, value in ends.items() if name != "World Up Type"})
            given.update({"Forward Axis": tuple(params.get("aim_axis") or (1.0, 0.0, 0.0)), "Up Axis": tuple(params.get("up_axis") or (0.0, 1.0, 0.0))})
        return given, numbers

    def _axes_beneath(self, armature: Any, node_id: str, name: str) -> Any:
        """The axes the joint *node_id* has under its Rotate Axis, in its bone *name* (3x3): what a handle's
        Forward and Up Axis are of."""
        from mathutils import Matrix

        rest = getattr(self._rig.node(node_id), "rest", None) or {}
        beneath = self._by_angles([math.radians(v) for v in rest.get("rotate_axis") or (0.0, 0.0, 0.0)])
        stands = armature.data.bones[name].matrix_local.to_3x3().normalized().inverted() @ self._joint_frame(armature, name).to_3x3().normalized()
        return stands @ Matrix(beneath.T.tolist())


class _RigGraphSplineReading:
    """The reader's half: what the group lays along a curve, as one ``transform/spline_ik``."""

    def _fold_laid(self, armature: Any) -> None:
        """Read each chain of *armature* a *Spline Handle* group lays along its curve: each of its
        bones at the point of its place there, a chain, and nothing else. What it reads is spent."""
        laid: Dict[Any, Dict[int, Tuple[Any, Any]]] = {}
        for bone in armature.pose.bones:
            for con in bone.constraints:
                if con.type == "GEOMETRY_ATTRIBUTE" and con.target is not None and con.space_object == con.target and con.owner_space == "CUSTOM" and con.influence == 1.0:
                    laid.setdefault(con.target, {})[con.sample_index] = bone, con
        for held in laid.values():
            modifier = SPLINE_HANDLE.modifier(next(iter(held.values()))[1])  # asked once: a group is known by all its nodes
            if modifier is None:
                continue
            solved = [held[at][0] for at in sorted(held)]
            count = len(modifier.id_data.data.vertices) - 1
            if sorted(held) != list(range(count)) or any(after.parent != bone for bone, after in zip(solved, solved[1:])):
                continue  # a person's own: read by its parts
            try:
                self._read_laid(armature, modifier, solved, [held[at][1] for at in range(count)])
            except ptk.RigRefusal:
                continue

    def _read_laid(self, armature: Any, modifier: Any, solved: Sequence[Any], cons: Sequence[Any]) -> None:
        """One ``spline_ik`` for the chain *solved*, or for the one that takes a share of it
        (:meth:`_taken`), that the group on *modifier* lays by *cons*; opaque where that is at work
        some of the time (``NodeGroup.half_seen``)."""
        host, inputs = modifier.id_data, NodeInputs(modifier)
        curve = inputs["Curve"]
        if curve is None or curve.type != "CURVE":
            raise ptk.RigRefusal("it lies along no curve")
        taken = self._taken(armature, solved, cons[-1], self._turned(armature))
        chain, tip = self._chain(solved) if taken is None else self._chain_beside(armature, solved, taken[0])
        half_seen = SPLINE_HANDLE.half_seen(modifier)
        params, sources, unseen = self._laid_said(host, inputs, chain[0], len(solved)) if not half_seen else ({}, [], [])
        provenance = [f"{con.type}:{armature.name}:{bone.name}.{con.name}" for bone, con in zip(solved, cons)]
        if taken is not None:
            provenance += self._spend(armature, solved, *taken[:3])
            params.update(taken[3])
            for key in {"aim_axis", "up_axis"} & set(params):  # told in its first joint's own axes, not its twin's
                params[key] = self._in_axes_of(taken[0][0], solved[0], params[key])
        self._spent.update((armature.name_full, bone.name, con.name) for bone, con in zip(solved, cons))
        self._unseen.update((host.name_full, *(held.name_full for held in unseen)))
        for kind in [entry.split(":", 1)[0] for entry in provenance]:
            self._count(kind)
        target = {"chain": chain, "channels": [*(["translate"] if taken is None else []), "rotate"]}
        sources = [{"id": self._anchor_id(curve), "role": "curve"}, *sources]
        for obj in self._scope:
            held = [con for con in obj.constraints if not con.mute]
            if held and held[-1].type == "GEOMETRY_ATTRIBUTE" and held[-1].target == host and held[-1].sample_index == len(solved):  # over what else holds it
                sources.append({"id": self._ensure_node(obj), "role": "handle"})
                self._spent.add((obj.name_full, "", held[-1].name))
                provenance.append(f"{held[-1].type}:{obj.name}.{held[-1].name}")
        if half_seen:
            self.notices.append(f"The {SPLINE_HANDLE.name} of {self._nodes[chain[0]]['path']} {half_seen}: what it moves is keyed.")
            (kind, _colon, said), *more = provenance[0].partition(":"), *provenance[1:]
            self._opaque(kind, said, [*chain, *(source["id"] for source in sources if source["role"] == "handle")], more)
            return
        made = self._emit("transform", "spline_ik", target, sources, {**params, **tip, **self._end_said(solved[-1])}, provenance)
        named = CoreUtils.strip_dup_suffix(modifier.name)
        if named != SPLINE_HANDLE.name:
            made["name"] = named
        if taken is not None:
            self._take_handle(made, armature, solved[-1], taken[0][-1])

    def _laid_said(self, host: Any, inputs: NodeInputs, first: str, count: int) -> Tuple[Dict[str, Any], List[Dict[str, Any]], List[Any]]:
        """``(params, the sources of its ups, the helpers those are read through)`` as the inputs
        of the group on *host* say them, of a chain of *count* bones from the node *first*."""
        from mathutils import Quaternion, Vector

        def turn(name: str, attr: str) -> Any:
            return self._number_at(host, inputs.path(name), inputs[name], f"{first}/spline.{attr}", math.degrees(1.0))

        kind = SPLINE_HANDLE.TWISTS[min(max(int(inputs["Twist Value Type"]), 0), 2)]
        twist: Dict[str, Any] = {"distribution": kind, "roll": turn("Roll", "roll"), "start": 0.0, "end": 0.0}
        if kind == "ramp":
            held = host.data.attributes.get(_HandleWiring.RAMP)
            twist.update(scale=turn("Twist Ramp Multiplier", "scale"), turns=[round(float(part.value), 9) + 0.0 for part in held.data[:count]] if held is not None else [0.0] * count)
        else:
            twist.update(end=turn("Twist End", "end"), **({"start": turn("Twist Start", "start")} if kind == "start_end" else {}))
        params: Dict[str, Any] = {"twist": twist}
        if not inputs["Root on Curve"]:
            params["root_on_curve"] = False
        sources: List[Dict[str, Any]] = []
        unseen: List[Any] = []
        if not inputs["Enable Twist Controls"]:
            return params, sources, unseen
        held = host.data.attributes.get(_HandleWiring.AXES)  # told in the first bone's own
        axes = Quaternion(held.data[0].value) if held is not None and len(held.data) else Quaternion()
        params["aim_axis"], params["up_axis"] = (self._rounded(axes @ Vector(inputs[name])) for name in ("Forward Axis", "Up Axis"))
        if inputs["Closest Up Axis"]:
            params["up_axis_closest"] = True
        kind = SPLINE_HANDLE.UPS[min(max(int(inputs["World Up Type"]), 0), 2)]

        def upward(of: str, role: str) -> Dict[str, Any]:
            vector, above = self._rounded(inputs[f"World Up Vector{of}"]), inputs[f"World Up Object{of}"]
            if kind == "axis":
                return {"vector": vector}
            if above is None:
                raise ptk.RigRefusal("its up is told by no object")
            stood, bone = self._stood_at(above)
            if stood is not above:
                unseen.append(above)
            sources.append({"id": self._anchor_id(stood, bone), "role": role})
            return {"role": role, **({"axis": vector} if kind == "object_axis" else {})}

        params["up_ref"] = {"kind": kind, **upward("", "up_start")}
        if inputs["Start and End"]:
            params["up_ref"]["end"] = upward(" End", "up_end")
        return params, sources, unseen
