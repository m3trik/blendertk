# !/usr/bin/python
# coding=utf-8
"""Maya's bend, twist, flare, squash, sine and wave (``nonLinear``) both ways.

One whose handle is an axis of the object it hangs under, and that Blender's Simple Deform
moves alike (``ptk.MaNodes.nonlinears``), is a Simple Deform: that object its origin, the
handle no object of its own. So it is stated of a Simple Deform, and read back as the one it
was, with nothing noted on it.

Any other is a node group by Maya's formula (:data:`GROUPS`), its handle an Empty the
modifier points at, each setting an input by Maya's name: set, keyed and driven here as in
Maya, live with no Python.
"""

import math
from typing import Any, Dict, Iterable, List, Optional, Tuple

import numpy as np
import pythontk as ptk

from blendertk.env_utils.ma_file._shares import Shares
from blendertk.node_utils._node_groups import NodeGroup, NodeInputs, Wiring
from blendertk.rig_utils._deform_numbers import DeformNumbers


class _Bent(NodeGroup):
    """The node group of one kind of ``nonLinear``: ``ptk.MaNonLinear.deform`` as nodes."""

    def __init__(self, kind: str):
        self.kind = kind
        super().__init__(f"maya_deform{kind.capitalize()}", self._settings, self._wired)

    def _settings(self) -> Tuple[Tuple[Any, ...], ...]:
        """Its inputs, from the settings ``ptk`` declares."""
        settings = map(self._input, ptk.MaNonLinear.KINDS[self.kind])
        return ("handle", "NodeSocketObject", None), *settings, Shares.INPUT, ("envelope", "NodeSocketFloat", 1.0)

    def _input(self, name: str) -> Tuple[Any, ...]:
        _short, default, (low, high), _soft = ptk.MaNonLinear.setting(self.kind, name)
        if name in ptk.MaNonLinear.BOUNDS:  # Maya's limit is its tool's, not the deformer's
            low = high = None
        more = {"subtype": "ANGLE"} if name in ptk.MaNonLinear.ANGLES else {}
        more.update({at: float(value) for at, value in (("min_value", low), ("max_value", high)) if value is not None})
        return name, "NodeSocketFloat", default, more

    def _wired(self, w: Wiring) -> None:
        position, handle = w.node("GeometryNodeInputPosition"), w.placed("handle")
        into = w.node("FunctionNodeInvertMatrix", handle.outputs["Transform"])
        x, y, z = w.parts(w.node("FunctionNodeTransformPoint", position, into))
        if self.kind == "wave":
            bent = x, w.total(y, self._wave(w, x, z)), z
        else:
            low, high = w.given["lowBound"], w.given["highBound"]
            c = w.one("MINIMUM", w.one("MAXIMUM", y, low), high)
            share = w.one("DIVIDE", w.one("SUBTRACT", c, low), w.one("SUBTRACT", high, low))
            bent = getattr(self, f"_{self.kind}")(w, x, y, z, c, w.one("SUBTRACT", y, c), share)
        w.move(position, w.node("FunctionNodeTransformPoint", w.three(*bent), handle.outputs["Transform"]), w.times(w.given[Shares.INPUT[0]], w.given["envelope"]))

    @staticmethod
    def _along(w: Wiring, start: Any, end: Any, share: Any) -> Any:
        return w.total(start, w.times(w.one("SUBTRACT", end, start), share))

    @staticmethod
    def _turn(w: Wiring, a: Any, b: Any, angle: Any) -> Tuple[Any, Any]:
        """The point ``(a, b)`` turned by *angle*, from a toward b."""
        sin, cos = w.one("SINE", angle), w.one("COSINE", angle)
        return w.one("SUBTRACT", w.times(a, cos), w.times(b, sin)), w.total(w.times(a, sin), w.times(b, cos))

    def _bend(self, w: Wiring, x: Any, y: Any, z: Any, c: Any, e: Any, share: Any) -> Tuple[Any, Any, Any]:
        half = w.times(w.given["curvature"], c, 0.5)
        sin, cos = w.one("SINE", half), w.one("COSINE", half)
        # what is bent turns by the whole angle, the middle line reaches by half of it
        reach = w.times(c, w.where(w.one("COMPARE", half, 0.0, 1e-9), 1.0, w.one("DIVIDE", sin, half)))
        aside, up = self._turn(w, x, e, w.times(half, -2.0))
        return w.total(aside, w.times(reach, sin)), w.total(up, w.times(reach, cos)), z

    def _twist(self, w: Wiring, x: Any, y: Any, z: Any, c: Any, e: Any, share: Any) -> Tuple[Any, Any, Any]:
        turned = self._turn(w, x, z, self._along(w, w.given["startAngle"], w.given["endAngle"], share))
        return turned[0], y, turned[1]

    def _flare(self, w: Wiring, x: Any, y: Any, z: Any, c: Any, e: Any, share: Any) -> Tuple[Any, Any, Any]:
        bulge = w.total(1.0, w.times(w.given["curve"], w.one("SINE", w.times(share, math.pi))))
        wide, deep = (w.times(self._along(w, w.given[f"startFlare{a}"], w.given[f"endFlare{a}"], share), bulge) for a in "XZ")
        return w.times(x, wide), y, w.times(z, deep)

    def _squash(self, w: Wiring, x: Any, y: Any, z: Any, c: Any, e: Any, share: Any) -> Tuple[Any, Any, Any]:
        factor = w.given["factor"]
        tall = w.where(w.one("LESS_THAN", factor, 0.0), w.one("DIVIDE", 1.0, w.one("SUBTRACT", 1.0, factor)), w.total(1.0, factor))
        swell = w.times(2.0, w.given["expand"], w.one("SUBTRACT", w.one("SQRT", tall), 1.0), self._profile(w, share))
        size = w.one("DIVIDE", 1.0, w.total(1.0, swell))
        return w.times(x, size), w.total(w.times(c, tall), e), w.times(z, size)

    def _profile(self, w: Wiring, share: Any) -> Any:
        """``ptk.MaNonLinear.profile``: how much of the swell stands at *share* of the way up."""

        def root(held: Any) -> Any:
            return w.one("SQRT", w.one("MAXIMUM", held, 0.0))

        t = w.one("POWER", share, w.one("LOGARITHM", 0.5, w.given["maxExpandPos"]))
        off = w.one("SUBTRACT", w.times(t, 2.0), 1.0)
        smooth = w.where(w.one("LESS_THAN", off, 0.0), w.given["startSmoothness"], w.given["endSmoothness"])
        wide = w.total(1.0, smooth)
        square = w.times(wide, wide)
        inner = root(w.one("SUBTRACT", square, 1.0))
        arc = w.one("DIVIDE", w.one("SUBTRACT", root(w.one("SUBTRACT", square, w.times(off, off))), inner), w.one("SUBTRACT", wide, inner))
        cosine = w.one("COSINE", w.times(off, math.pi / 2.0))
        return self._along(w, arc, w.times(cosine, cosine), smooth)

    @staticmethod
    def _swing(w: Wiring, op: str, at: Any) -> Any:
        turn = w.times(w.one("DIVIDE", w.total(at, w.given["offset"]), w.given["wavelength"]), 2.0 * math.pi)
        return w.times(w.given["amplitude"], w.one(op, turn))

    def _sine(self, w: Wiring, x: Any, y: Any, z: Any, c: Any, e: Any, share: Any) -> Tuple[Any, Any, Any]:
        drop = w.given["dropoff"]
        reach = w.one("MAXIMUM", w.times(w.given["lowBound"], -1.0), w.given["highBound"])
        far = w.one("DIVIDE", w.one("ABSOLUTE", c), reach)
        up, down = w.total(1.0, w.times(drop, w.one("SUBTRACT", 1.0, far))), w.one("SUBTRACT", 1.0, w.times(drop, far))
        return w.total(x, w.times(self._swing(w, "SINE", c), w.where(w.one("LESS_THAN", drop, 0.0), up, down))), y, z

    def _wave(self, w: Wiring, x: Any, z: Any) -> Any:
        """How far a wave lifts a point."""
        low, peak, drop = w.given["minRadius"], w.given["dropoffPosition"], w.given["dropoff"]
        reach = w.one("MAXIMUM", w.one("SUBTRACT", w.given["maxRadius"], low), 0.0)
        out = w.one("SQRT", w.total(w.times(x, x), w.times(z, z)))
        q = w.one("MINIMUM", w.one("MAXIMUM", w.one("SUBTRACT", out, low), 0.0), reach)
        t = w.one("DIVIDE", q, reach)
        side = w.where(w.one("LESS_THAN", t, peak), peak, w.one("SUBTRACT", 1.0, peak))
        fallen = w.times(drop, w.one("DIVIDE", w.one("ABSOLUTE", w.one("SUBTRACT", t, peak)), side))
        fade = w.where(w.one("LESS_THAN", drop, 0.0), w.times(fallen, -1.0), w.one("SUBTRACT", 1.0, fallen))
        return w.times(self._swing(w, "COSINE", q), fade)


#: ``{which nonLinear: its node group}``.
GROUPS: Dict[str, _Bent] = {kind: _Bent(kind) for kind in ("bend", "twist", "flare", "squash", "sine", "wave")}


class Nonlinears:
    """The ``nonLinear`` deformers of one file as they are made here (:class:`MaMaking`'s part)."""

    def __init__(self, nodes: Any):
        """*nodes*: the scene's ``ptk.MaNodes``."""
        self.nodes, self.found = nodes, nodes.nonlinears
        self._worn: List[Tuple[Any, Any, Any]] = []  # [(a modifier made, its deformer, the deform along an axis it is)]

    def settle(self, bones: Iterable[int]) -> None:
        """Leave each whose object is one of *bones* the deformer it is, its handle a node of
        its own: a Simple Deform's origin is an object."""
        none = {None, *bones}
        for uid in [uid for uid in self.found.axes if self._about(self.found.held[uid]) in none]:
            del self.found.axes[uid]
            self.nodes.take(self.found.held[uid].handle)

    def _about(self, held: Any) -> Optional[int]:
        """The node whose axis *held* works along."""
        return self.nodes.of_node.get(self.found.about(held).id)

    def wear(self, obj: Any, step: Any, uid: int) -> None:
        """Give *obj* the modifier that moves it as the ``nonLinear`` *step* of the mesh node *uid*
        draws does, in its place among what deforms it."""
        node = self.nodes.nodes[uid]
        held, found = self.found.held.get(step.id), ptk.MaDeforms(self.nodes.values, node.shape, self.nodes.mesh(uid)).bends(step)
        if held is None or found is None:
            return
        settings, axis = held.settings(self.nodes.values), self.found.axes.get(step.id, {}).get(node.geometry_id)
        if axis is None:
            envelope = self.nodes.values.number(held.node, "envelope", 1.0)
            modifier = GROUPS[held.kind].wear(obj, step.name, {**settings, "envelope": envelope})
            Shares.wear(modifier, found[1])
        else:
            modifier = obj.modifiers.new(ptk.MaDeformNumbers.called(step.name), "SIMPLE_DEFORM")
            modifier.deform_method, modifier.deform_axis, modifier.limits = axis.method, axis.axis, axis.limits
            modifier.vertex_group = Shares.paint(obj, modifier.name, found[1])
            name, by, more = axis.played(held.kind, settings["lowBound"], settings["highBound"])
            still = isinstance(axis.factor, float)
            setattr(modifier, self.factor(modifier), axis.factor if still else settings[name] * by + more)
        self._worn.append((modifier, held, axis))

    @staticmethod
    def factor(modifier: Any) -> str:
        """What a Simple Deform calls how much it deforms by."""
        return "angle" if modifier.deform_method in ("TWIST", "BEND") else "factor"

    def tie(self, objects: Dict[int, Any], shapes: Dict[int, List[Tuple[Any, Any]]]) -> None:
        """Point each modifier at what places it, once every object is made (*objects*, by
        node), and say what each setting keys (*shapes*, by ``ptk.MaNodes.weighed``)."""

        for modifier, held, axis in self._worn:
            if axis is not None:
                about = objects.get(self._about(held))
                modifier.origin = None if about == modifier.id_data else about
                if isinstance(axis.factor, float):
                    continue
                settings = held.settings(self.nodes.values)
                name, by, more = axis.played(held.kind, settings["lowBound"], settings["highBound"])
                by *= math.radians(1.0) if name in ptk.MaNonLinear.ANGLES else 1.0  # keyed in the file's degrees
                shapes.setdefault(self.nodes.weighed(held.node, name), []).append(((modifier.id_data, modifier.path_from_id(self.factor(modifier))), (by, more)))
                continue
            NodeInputs(modifier)["handle"] = objects.get(self.nodes.of_node.get(held.handle.id))
            DeformNumbers.tie(modifier, held.node, self.nodes, shapes)


class Bent:
    """One modifier the file states as a ``nonLinear``.

    Parameters:
        modifier: The modifier.
        kind: Which ``nonLinear`` it is.
        about: Its handle, or the object a Simple Deform works along an axis of.
        after: Whether something deforms the mesh before it.
        shares: How much it takes of each point; ``None``: all of each.
    """

    caged = True  # beside a lattice's (``_lattices._Bend``): stated whatever it bends

    def __init__(self, modifier: Any, kind: str, about: Any, after: bool, shares: Optional[Any] = None):
        self.modifier, self.kind, self.about, self.after, self.shares = modifier, kind, about, after, shares

    @property
    def simple(self) -> bool:
        """Whether it is Blender's own Simple Deform."""
        return self.modifier.type == "SIMPLE_DEFORM"


class NonlinearStating:
    """The modifiers of the scene that are stated as ``nonLinear`` deformers (``Bends``'s
    part): a node group of :data:`GROUPS`, and a Simple Deform that twists, bends or tapers a
    whole mesh by an object that is sent, however it plays or what deforms the mesh before it:
    its bounds follow the mesh. One that stretches or locks an axis no ``nonLinear`` moves
    alike: it is sampled."""

    def __init__(self, places: Any, shares: Shares):
        """*places*: what states the scene (``ScenePlaces``, played); *shares*: what is painted."""
        self.places, self.shares = places, shares
        self._made: Dict[Any, Tuple[Any, List[Any]]] = {}  # {what one is: (the nonLinear, the meshes it deforms)}
        #: ``{a nonLinear stated of a Simple Deform: [(a setting, what it is times the factor of
        #: that, what it is more)]}``, where the part of the mesh it works over keeps its size.
        self.factors: Dict[Any, List[Tuple[str, float, float]]] = {}

    @staticmethod
    def _group(modifier: Any) -> Optional[_Bent]:
        return next((group for group in GROUPS.values() if group.worn(modifier)), None)

    @classmethod
    def placed(cls, modifier: Any) -> bool:
        """Whether *modifier* may be one."""
        return modifier.type == "SIMPLE_DEFORM" or cls._group(modifier) is not None

    def read(self, modifier: Any, after: bool) -> Optional[Bent]:
        """*modifier* as a ``nonLinear``, *after* something else that deforms its mesh or not;
        ``None`` where it is none, or the file cannot hold it."""
        nodes, group = self.places.nodes, self._group(modifier)
        if group is not None:
            handle = NodeInputs(modifier)["handle"]
            return Bent(modifier, group.kind, handle, after, Shares.read(modifier)) if handle in nodes else None
        if modifier.type != "SIMPLE_DEFORM" or modifier.deform_method not in ptk.AxisDeform.KINDS:
            return None
        held, about = self._axis(modifier), modifier.origin or modifier.id_data
        locks = (modifier.lock_x, modifier.lock_y, modifier.lock_z)
        locked = any(on and at != held.along for at, on in enumerate(locks))
        if locked or about not in nodes or not len(modifier.id_data.data.vertices):
            return None
        shares = Shares.of(modifier.id_data, modifier.vertex_group, modifier.invert_vertex_group) if modifier.vertex_group else None
        return Bent(modifier, held.kind, about, after, shares)

    @staticmethod
    def _axis(modifier: Any, factor: Any = 0.0) -> "ptk.AxisDeform":
        return ptk.AxisDeform(modifier.deform_method, modifier.deform_axis, factor)

    def _center(self, obj: Any) -> Any:
        """Where *obj*'s own point stands in its node's space (``ScenePlaces._pivot_of``)."""
        pivot = self.places.nodes[obj].pivot
        return np.zeros(3) if pivot is None else np.asarray(pivot[0], "f8")

    def _settings(self, bend: Bent, played: Any) -> Dict[str, Any]:
        """``{a setting: its value now, then at each frame played}`` of *bend*, whose modifier
        holds the numbers *played* (``DeformNumbers.reads``, a row each)."""
        if not bend.simple:
            return dict(zip((*ptk.MaNonLinear.KINDS[bend.kind], "envelope"), played.T))
        held = self._axis(bend.modifier, played[:, 0])
        low, high = self._reach(bend, held.along)
        first, last = (low + (high - low) * played[:, at] for at in (1, 2))
        return held.told(first, last)

    def _factors(self, bend: Bent, settings: Dict[str, Any]) -> List[Tuple[str, float, float]]:
        """:attr:`factors` of the Simple Deform *bend*, stated by *settings*."""
        first, last = (np.asarray(settings[name]) for name in ptk.MaNonLinear.BOUNDS)
        if max(np.ptp(first), np.ptp(last)) > ptk.AxisDeform.NEAR * float(np.max(last - first)):
            return []
        none, one = (self._axis(bend.modifier, factor).told(first.flat[0], last.flat[0]) for factor in (0.0, 1.0))
        return [(name, float(one[name] - none[name]), float(none[name])) for name in none if one[name] != none[name]]

    def _reach(self, bend: Bent, along: int) -> Tuple[Any, Any]:
        """How far *bend*'s mesh reaches along the axis of what it is about, as it comes to
        it: one number, or one now and one at each frame played."""
        obj, places = bend.modifier.id_data, self.places
        if bend.after:
            rows = [points @ place[along, :3] + place[along, 3] for points, place in places.bends.played(obj, bend.modifier, bend.about)]
            return np.array([row.min() for row in rows]), np.array([row.max() for row in rows])
        points = places.centered(obj.data, places.rows(obj.data.vertices, "co", 3, "f4").reshape(-1, 3))
        about = places.nodes[bend.about]
        over = places.under(about.world, places.nodes[obj].world, real=about.sized)
        rows = np.stack([points @ frame[along, :3] + frame[along, 3] for frame in over]) - self._center(bend.about)[along]
        return rows.min(axis=1), rows.max(axis=1)

    def _keys(self, bend: Bent, setting: str) -> List[Any]:
        """The keys set on what gives *setting* of *bend*."""
        modifier = bend.modifier
        path, _times = DeformNumbers.held(modifier)[DeformNumbers.FACTOR if bend.simple else setting]
        return self.places.replays.keys(modifier.id_data, path) if self.places.span else []

    def state(self, obj: Any, bend: Bent, held: Any, last: Tuple[Any, str]) -> Tuple[Any, str]:
        """As ``Bends.state``: by the ``nonLinear`` other meshes are deformed by alike too."""
        ma, modifier, places = self.places.ma, bend.modifier, self.places
        played = np.asarray(places.values["bend", obj, modifier.name], "f8")
        settings = self._settings(bend, played.reshape(len(played), -1))
        named = ptk.MaText.spelled(modifier.name)
        said = tuple((name, np.round(np.atleast_1d(rows), 9).tobytes()) for name, rows in settings.items())
        key = bend.about, bend.simple and modifier.deform_axis, named, said, DeformNumbers.driven(modifier), places.states.alike(modifier)
        node, deformed = self._made.get(key, (None, ()))
        if node is None or obj in deformed:
            node, deformed = self._made[key] = self._make(bend, named, settings), []
        at = len(deformed)
        deformed.append(obj)
        ma.wire(*last, node, f"ip[{at}].ig")
        ma.wire(held, self.places.parts.OWN[held.type][0], node, f"orggeom[{at}]")
        self.shares.state(held, named, node, at, bend.shares)
        return node, f"og[{at}]"

    def _make(self, bend: Bent, named: str, settings: Dict[str, Any]) -> Any:
        """The ``nonLinear`` *bend* is, called *named*, set and keyed by *settings*."""
        ma, places = self.places.ma, self.places
        name = ma.free_name(named, "nonLinear")
        node = ptk.MaNonLinear.make(ma, name, bend.kind, self._handle(bend, name), settings)
        if abs(np.ravel(settings.get("envelope", 1.0))[0] - 1.0) > 1e-7:
            ma.put(node, "en", float(settings["envelope"][0]))
        if bend.simple:
            self.factors[node.id] = self._factors(bend, settings)
        for setting, rows in settings.items():
            angle = setting in ptk.MaNonLinear.ANGLES
            short = "en" if setting == "envelope" else ptk.MaNonLinear.setting(bend.kind, setting)[0]
            if np.ndim(rows) and np.ptp(rows) > 1e-7 * max(1.0, float(np.abs(rows).max())):
                rows = np.degrees(rows) if angle else np.asarray(rows)
                places.animate(node, short, f"{node.name}_{setting}", "animCurveTA" if angle else "animCurveTU", rows, self._keys(bend, setting))
        return node

    def _handle(self, bend: Bent, name: str) -> Any:
        """The transform that places *bend*: its Empty's, or a turn to its axis under the
        object that is about."""
        ma, places = self.places.ma, self.places
        above = places.made[places.nodes[bend.about]]
        if not bend.simple:
            return above
        handle = ma.make("transform", f"{name}Handle", above)
        center, turned = self._center(bend.about), self._axis(bend.modifier).turned
        if np.abs(center).max() > 0.0:
            ma.put(handle, "t", *map(float, center), kind="double3")
        if any(turned):
            ma.put(handle, "r", *turned, kind="double3")
        return handle
