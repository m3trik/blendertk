# !/usr/bin/python
# coding=utf-8
"""A stack of constraints one app has and another does not, both ways (``transform/stack``,
schema 15.44).

Blender solves an owner's constraints one after another, each on the matrix the last left.
Where one of them has no equal elsewhere (a Stretch To, a Limit Distance, a Transformation),
the whole stack is one record: what it computes, as a ``program`` of Blender's own math
(:class:`StackProgram`, step by step as its ``constraint.cc``), and what each constraint is,
by its own settings. An app without them builds the program and keeps the settings with it;
Blender makes the constraints again.

A number of a constraint that moves as the scene plays, or that something else reads, is an
input of the program as how strongly it acts is (:meth:`StackProgram._said`), and its settings
name the source that says it. A stack the program cannot say whole (an axis picked by keys, a
vertex group, a curved bone) is refused with its reason, never said nearly.

A constraint that moves nothing (switched off, or given nothing to act by) is kept by the
same words with no program (``idle/stack``, schema 15.55; :meth:`StackProgram.words`).

``import bpy`` is deferred into the call bodies.
"""

from __future__ import annotations

import math
from contextlib import nullcontext
from typing import Any, Callable, Dict, Iterator, List, Mapping, NamedTuple, Optional, Sequence, Tuple

import pythontk as ptk

from blendertk.core_utils.units import Units
from blendertk.node_utils._node_utils import NodeUtils
from blendertk.rig_utils._rig_root import RigRoot
from blendertk.rig_utils._rig_utils import RigUtils


class _Frame(NamedTuple):
    """A place as a program holds it: its three axes, each as long as it scales (a turn of
    ``RigProgramWriter``'s, its rows), and where it stands (a ``Vec`` local)."""

    axes: Any
    at: str


class _Space(NamedTuple):
    """What a constraint reads a place in: the ``frame``, and that ``undone``. Of a bone that
    takes only part of what its parent does, ``at`` holds the two for where it stands, which
    another frame tells than its axes; ``sizes`` how long each of those is made beside, and
    that undone (two ``Vec`` locals)."""

    frame: _Frame
    undone: _Frame
    at: Tuple[Optional[_Frame], Optional[_Frame]] = (None, None)
    sizes: Tuple[str, str] = ("", "")


class StackProgram:
    """The program of an owner's constraints, what it reads, and what each constraint is.

    :attr:`sources` are a record's: each constraint's influence (``weight``), then the
    numbers of each place it reads (``measure: place``: :attr:`PLACE`), the role ``I<k>`` of
    each its input; and among those each number of a constraint that moves, or that something
    else reads (``weight`` too). Outputs 0 to 11 are the owner's world, one axis after another, then where
    it stands. :attr:`stated` holds each constraint's settings, its targets said by the role
    of the first of their numbers, a number that is an input by its own (``RigGraph.settings_said``).
    """

    #: The constraints a program says, each by the method that writes its solve.
    SOLVES: Dict[str, str] = {
        "ARMATURE": "_armature",
        "CHILD_OF": "_child_of",
        "COPY_LOCATION": "_copy_location",
        "COPY_ROTATION": "_copy_rotation",
        "COPY_SCALE": "_copy_scale",
        "COPY_TRANSFORMS": "_copy_transforms",
        "DAMPED_TRACK": "_damped_track",
        "FLOOR": "_floor",
        "FOLLOW_PATH": "_follow_path",
        "LIMIT_DISTANCE": "_limit_distance",
        "LIMIT_LOCATION": "_limit_location",
        "LIMIT_ROTATION": "_limit_rotation",
        "LIMIT_SCALE": "_limit_scale",
        "LOCKED_TRACK": "_locked_track",
        "MAINTAIN_VOLUME": "_maintain_volume",
        "PIVOT": "_pivot",
        "STRETCH_TO": "_stretch_to",
        "TRACK_TO": "_track_to",
        "TRANSFORM": "_transformation",
    }
    #: Those that turn and size their owner alone, which stands where it stood; and a
    #: Transformation that maps to its turn or its size (:meth:`stays`).
    STAYING = frozenset(("COPY_ROTATION", "COPY_SCALE", "DAMPED_TRACK", "LIMIT_ROTATION", "LIMIT_SCALE", "LOCKED_TRACK", "MAINTAIN_VOLUME", "STRETCH_TO", "TRACK_TO"))
    #: Those that read of their target where it stands and nothing else, each with the setting
    #: that has it read the turn too (:meth:`_reads_place`).
    PLACED: Dict[str, str] = {
        "COPY_LOCATION": "", "DAMPED_TRACK": "", "FLOOR": "use_rotation", "LIMIT_DISTANCE": "",
        "LOCKED_TRACK": "", "PIVOT": "", "STRETCH_TO": "", "TRACK_TO": "use_target_z",
    }  # fmt: skip
    #: Those that solve with no target.
    ALONE = frozenset(("LIMIT_LOCATION", "LIMIT_ROTATION", "LIMIT_SCALE", "MAINTAIN_VOLUME", "PIVOT"))
    #: The parts of a place, in the order a program reads them: its three axes as they are sized
    #: and lean, and where it stands. No turn is told of one sized to nothing, its axes keep their ways.
    PLACE = (*(f"m{own}{way}" for own in "xyz" for way in "xyz"), "tx", "ty", "tz")
    #: What a constraint holds that is no setting of it: what it is, how it is shown, what it reads.
    _NO_SETTING = frozenset(
        (
            "rna_type", "name", "type", "active", "show_expanded", "influence", "mute", "enabled",
            "target", "subtarget", "space_object", "space_subtarget", "pole_target", "pole_subtarget",
        )
    )  # fmt: skip
    #: What a constraint names each thing it reads by: ``{a record's word for it
    #: (``RigGraph.READS``): (the object, the name of a bone or a vertex group of it)}``.
    ENDS: Dict[str, Tuple[str, str]] = {
        "target": ("target", "subtarget"),
        "space": ("space_object", "space_subtarget"),
        "pole": ("pole_target", "pole_subtarget"),
    }
    #: How far along its curve a Follow Path is: the path's own to say (``transform/path``).
    RUN = ("offset", "offset_factor", "use_fixed_location")

    #: ``{a type: each setting of a new constraint of it}``, once asked for.
    _fresh: Dict[str, Dict[str, Any]] = {}

    def __init__(self, owner: Any, name_of: Callable[[Any, str], Optional[str]], path_of: Optional[Callable[[Any], Tuple[str, List[float]]]] = None, number_of: Optional[Callable[..., Any]] = None):
        """*owner*: an object or a pose bone. *name_of*: the graph's id of an object, or of
        its bone by name (``""``: the object itself). *path_of*: that of the node that stands
        on a Follow Path's curve, and the frame it is read ``within``. *number_of*: what a source
        says of a constraint's setting by its name (of a vector, of the one at an index), given
        the input it would be: ``None`` for one that stands and that nothing else reads."""
        self.w = ptk.RigProgramWriter()
        self.owner, self._name_of, self._path_of = owner, name_of, path_of
        self.holder, self.bone = owner.id_data, getattr(owner, "bone", None)
        self.sources: List[Dict[str, Any]] = []
        self.stated: List[Dict[str, Any]] = []
        self._number_of = number_of
        self._asked: Dict[Tuple[str, str], Dict[Optional[int], str]] = {}  # the inputs of each setting read (:meth:`_said`)
        self._read: Dict[Tuple[str, bool, bool], Tuple[str, _Frame]] = {}
        self._spaces: Dict[Any, _Space] = {}
        self.order = self._ordered(owner.rotation_mode)

    @classmethod
    def of(
        cls, owner: Any, constraints: Sequence[Any], influences: Sequence[Any], name_of: Callable[[Any, str], Optional[str]], path_of: Optional[Callable[[Any], Tuple[str, List[float]]]] = None,
        number_of: Optional[Callable[..., Any]] = None,
    ) -> "StackProgram":  # fmt: skip
        """The program of *constraints* on *owner* in the order they are solved, each taken by
        its value of *influences* (a number, a plug or keys, as a source's ``weight`` is).

        Raises:
            RigRefusal: Some of it is nothing a program says; the reason."""
        said = cls(owner, name_of, path_of, number_of)
        said.sources = [{"role": f"I{k}", "weight": weight} for k, weight in enumerate(influences)]
        stands = said._place(said.holder, said.bone.name if said.bone is not None else "", own=True)[1]
        if said.bone is not None and RigUtils.takes_part(owner):
            stands = said._taken(stands)
        now = _Frame(said.w.turn(stands.axes.rows), said.w.let("Vec", stands.at))  # what each constraint is left
        for k, con in enumerate(constraints):
            if con.type not in cls.SOLVES:
                raise ptk.RigRefusal(f"no program says a {con.type}")
            targets, entry = said._targets(con)
            if con.is_valid and (con.type in cls.ALONE or targets):
                said._solved(con, k, now, targets)
            settings = {name: value for name, value in cls.settings(con).items() if con.type != "FOLLOW_PATH" or name not in cls.RUN}
            settings.update({name: cls._by_role(con, name, roles) for (of, name), roles in said._asked.items() if of == con.name and roles})
            stays = {"stays": True} if cls.stays(con) or RigUtils.joined(owner) else {}
            said.stated.append({"type": con.type, "name": con.name, "influence": f"I{k}", "settings": settings, **stays, **entry})
            said._still(con)  # last: a way to solve no program says is so whatever moves
        if said.stated and all(held.get("stays") for held in said.stated):  # a bone joined to its parent does, whatever they would have it do
            now = now._replace(at=stands.at)
        for r in range(3):
            for c, axis in enumerate("xyz"):
                said.w.out(3 * r + c, f"{now.axes.rows[r]}.{axis}")
        for c, axis in enumerate("xyz"):
            said.w.out(9 + c, f"{now.at}.{axis}")
        return said

    def text(self) -> str:
        """The program (:attr:`w`, what writes it)."""
        return self.w.text()

    @classmethod
    def settings(cls, con: Any) -> Dict[str, Any]:
        """``{name: value}`` of what *con* is set to, but for what a new one holds and what it
        reads (its targets, its influence). A length is told in meters: the scene these words
        come back to may count in another unit (its Unit Scale) than the one they left. A space
        told by the file's root (:class:`RigRoot`) is the world's, which no file has a node for."""
        fresh, out = cls._defaults(con.type), {}
        rooted = RigRoot.at_rest(getattr(con, "space_object", None))
        for prop in con.bl_rna.properties:
            name = prop.identifier
            if name in cls._NO_SETTING or prop.is_readonly or prop.type in ("POINTER", "COLLECTION"):
                continue
            value = cls._plain(getattr(con, name))
            value = "WORLD" if rooted and value == "CUSTOM" and name in ("owner_space", "target_space") else value
            if value != fresh.get(name):
                out[name] = cls._lengths(prop, value, Units.metres_per("internal"))
        return out

    @classmethod
    def _by_role(cls, con: Any, name: str, roles: Mapping[Optional[int], str]) -> Any:
        """The setting *name* of *con* as :meth:`settings` tells it, each number of it that is an
        input by its role, *roles* by which of a vector it is (``None``: the setting is one)."""
        if None in roles:
            return {"role": roles[None]}
        held = cls._lengths(con.bl_rna.properties[name], cls._plain(getattr(con, name)), Units.metres_per("internal"))
        return [{"role": roles[at]} if at in roles else value for at, value in enumerate(held)]

    @classmethod
    def metres(cls, con: Any, name: str) -> float:
        """Meters in one of what the setting *name* of *con* counts: 1 for one that is no length."""
        return Units.metres_per("internal") if con.bl_rna.properties[name].unit == "LENGTH" else 1.0

    @classmethod
    def numbers(cls, con: Any) -> Iterator[Tuple[str, Optional[int]]]:
        """``(name, which of a vector)`` of each number among the settings of *con*."""
        for prop in con.bl_rna.properties:
            if prop.identifier not in cls._NO_SETTING and not prop.is_readonly and prop.type in ("FLOAT", "INT", "BOOLEAN") and getattr(prop, "subtype", "") != "MATRIX":
                yield from ((prop.identifier, at) for at in (range(prop.array_length) if prop.is_array else (None,)))

    @classmethod
    def words(cls, con: Any, influence: str, role_of: Callable[[Any, str], str], number_of: Optional[Callable[[str, Optional[int]], Optional[str]]] = None) -> Dict[str, Any]:
        """A constraint that moves nothing, by its own words: as :attr:`stated` holds one, with
        its place among all its owner has (``at``), whether it is switched off (``mute``) and
        the name of any part it reads that is no bone (``parts``: a vertex group). *influence*:
        the role of the source that says how strongly it would act. *role_of*: that of an
        object, or of its bone by name (``""``: the object itself). *number_of*: that of a
        setting (of a vector, of the one at an index), ``None`` for one that stands."""
        among = RigUtils.constraints_beside(con)
        out = {"type": con.type, "name": con.name, "influence": influence, "settings": cls.settings(con), "at": among.find(con.name), "mute": con.mute}
        moving: Dict[str, Dict[Optional[int], str]] = {}
        for name, at in cls.numbers(con) if number_of is not None else ():
            role = number_of(name, at)
            if role is not None:
                moving.setdefault(name, {})[at] = role
        out["settings"].update({name: cls._by_role(con, name, roles) for name, roles in moving.items()})
        parts = {}
        for word, (end, part) in cls.ENDS.items():
            obj, name = getattr(con, end, None), getattr(con, part, "")
            if obj is not None:
                bone = name if obj.pose is not None and name in obj.pose.bones else ""
                out[word] = role_of(obj, bone)
                if name != bone:
                    parts[word] = name
        if con.type == "ARMATURE":
            for held in con.targets:
                obj, name = held.target, held.subtarget
                bone = name if obj is not None and obj.pose is not None and name in obj.pose.bones else ""
                row = [role_of(obj, bone) if obj is not None else "", float(held.weight)]
                out.setdefault("targets", []).append(row if name == bone else [*row, name])
        return {**out, "parts": parts} if parts else out

    @staticmethod
    def rides(con: Any) -> List[Tuple[Any, str, float]]:
        """``[(armature, bone, weight), ...]`` of what the *Armature* constraint *con* rides: nothing
        where one of its targets names no bone, which turns the whole of it off in Blender."""
        found = [(held.target, held.subtarget, float(held.weight)) for held in con.targets]
        return found if all(obj is not None and obj.type == "ARMATURE" and name in obj.pose.bones for obj, name, _weight in found) else []

    @classmethod
    def stays(cls, con: Any) -> bool:
        """Whether *con* turns and sizes its owner alone, which stands where it stood."""
        return con.type in cls.STAYING or con.type == "TRANSFORM" and con.map_to != "LOCATION"

    @classmethod
    def _left(cls, held: Any) -> bool:
        """Whether *held*, an object or a pose bone, is constrained, yet stands where its own
        channels stand it: each of its constraints :meth:`stays`, or it is joined to its parent."""
        hung = str(getattr(held, "parent_type", "")).startswith("VERTEX")  # which moves it as a constraint would
        return bool(held.constraints) and not hung and (RigUtils.joined(held) or all(map(cls.stays, held.constraints)))

    @staticmethod
    def restore(con: Any, settings: Mapping[str, Any]) -> None:
        """Set *con*, a new constraint, to *settings* (:meth:`settings`); one this Blender has
        no such setting of is left, as is a number a source says (``RigGraph.settings_said``)."""
        from mathutils import Matrix

        for name, value in settings.items():
            if not hasattr(con, name) or isinstance(value, dict):
                continue
            if isinstance(value, list) and any(isinstance(one, dict) for one in value):
                value = [now if isinstance(one, dict) else one for one, now in zip(value, StackProgram._lengths(con.bl_rna.properties[name], list(getattr(con, name)), Units.metres_per("internal")))]
            value = StackProgram._lengths(con.bl_rna.properties[name], value, 1.0 / Units.metres_per("internal"))
            if hasattr(getattr(con, name), "col"):
                value = Matrix([value[at : at + 4] for at in range(0, 16, 4)]).transposed()
            setattr(con, name, value)

    @staticmethod
    def _lengths(prop: Any, value: Any, by: float) -> Any:
        """*value*, plain data (:meth:`_plain`) of the setting *prop*, each length of it times
        *by*: the whole of what Blender calls one, and where a matrix stands."""
        if by == 1.0 or prop.type != "FLOAT":
            return value
        if prop.subtype == "MATRIX":
            return [v * by if at in (12, 13, 14) else v for at, v in enumerate(value)]
        if prop.unit != "LENGTH":
            return value
        return [v * by for v in value] if isinstance(value, (list, tuple)) else value * by

    @staticmethod
    def _plain(value: Any) -> Any:
        """An RNA value as plain data: a matrix its columns one after another."""
        if hasattr(value, "col"):
            return [float(v) for column in value.col for v in column]
        return list(value) if hasattr(value, "__len__") and not isinstance(value, str) else value

    @classmethod
    def _defaults(cls, kind: str) -> Dict[str, Any]:
        """What each setting of a new constraint of *kind* holds (:attr:`_fresh`): one Blender
        starts otherwise than its declared default is told by none."""
        import bpy

        if kind not in cls._fresh:
            held = bpy.data.objects.new("defaults", None)
            try:
                con = held.constraints.new(kind)
                cls._fresh[kind] = {prop.identifier: cls._plain(getattr(con, prop.identifier)) for prop in con.bl_rna.properties if prop.type not in ("POINTER", "COLLECTION")}
            finally:
                bpy.data.objects.remove(held)
        return cls._fresh[kind]

    def _said(self, con: Any, name: str, at: Optional[int] = None) -> str:
        """The number *name* of *con* (of a vector, the one at *at*) as the program reads it:
        itself, or the input it is, where it moves or something else reads it. A length is an
        input in meters, as :meth:`settings` tells one."""
        roles, by = self._asked.setdefault((con.name, name), {}), self.metres(con, name)
        if at not in roles:
            held = getattr(con, name)
            weight = None if self._number_of is None else self._number_of(con, name, at, len(self.sources))
            if not isinstance(weight, dict):
                return repr(float(held if at is None else held[at]) if weight is None else float(weight) / by)
            roles[at] = f"I{len(self.sources)}"
            self.sources.append({"role": roles[at], "weight": weight})
        read = f"I[{roles[at][1:]}]"
        return read if by == 1.0 else f"({read} / {by!r})"

    @staticmethod
    def _fixed(said: str) -> Optional[float]:
        """The number *said* is (:meth:`_said`); ``None`` for an input."""
        return None if "I[" in said else float(said)

    def _where_on(self, con: Any, name: str) -> Any:
        """What runs the statements within where the switch *name* of *con* is on; ``None`` where
        it is off for good. One that is an input is on from 1, as Blender takes a number for it."""
        said = self._said(con, name)
        fixed = self._fixed(said)
        return self.w.when(f"{said} >= 1.0") if fixed is None else nullcontext() if fixed else None

    def _still(self, con: Any) -> None:
        """Refuse a constraint some setting of which moves that its solve reads as no number
        (:meth:`_said`), but how strongly it acts: its influence, or whether it is switched off;
        and how far along its curve it is."""
        asked = {name for (of, name) in self._asked if of == con.name}
        moving = sorted({name.partition("[")[0] for name in RigUtils.settings_that_move(con)} - asked - {"influence", "mute", "enabled", *(self.RUN if con.type == "FOLLOW_PATH" else ())})
        if moving:
            raise ptk.RigRefusal(f"its {moving[0].rpartition('.')[2]} moves as the scene plays")

    # ------------------------------------------------------------------ places
    def _place(self, obj: Any, bone: str = "", own: bool = False, spot: bool = False) -> Tuple[str, _Frame]:
        """``(the role of its first number, its world)`` of *obj*, or of its *bone*; with *own*,
        where its own channels stand it under what it hangs under, no constraint of its counted;
        with *spot*, a frame of no axes, only where it stands is read. That is told by its own
        channels too where its constraints leave it there (:meth:`_left`): two that aim at each
        other, a piston's ends, then read nothing the other turns."""
        node = self._name_of(obj, bone)
        if not node:
            raise ptk.RigRefusal(f"{obj.name} is nothing the rig holds")
        return self._stands(node, own or spot and self._left(obj.pose.bones[bone] if bone else obj), spot=spot)

    def _holds(self, obj: Any) -> _Frame:
        """The world of *obj*, as what others are seen in. An armature that is no node of the
        other app (``NodeUtils.is_world``) is told by what it hangs on there, and by where it
        stands in that, for as long as nothing moves it."""
        if not NodeUtils.is_world(obj) or RigUtils.moves(obj):
            return self._place(obj)[1]
        above = None if RigRoot.at_rest(obj.parent) else obj.parent  # a root at rest is the world
        if above is None:
            return self._constant(obj.matrix_world)
        bone = RigUtils.hangs_on(obj)[1]
        return self._mul(self._place(above, bone)[1] if bone else self._holds(above), self._constant(RigUtils.world_of(above, bone).inverted() @ obj.matrix_world))

    def _stands(self, node: str, own: bool = False, within: Optional[Sequence[float]] = None, spot: bool = False) -> Tuple[str, _Frame]:
        """:meth:`_place` of the graph's *node*, read *within* a frame of its own."""
        if (node, own, spot) not in self._read:
            first, parts = len(self.sources), self.PLACE[9:] if spot else self.PLACE
            measure = {"measure": "place", "id": node, **({"own": True} if own else {}), **({"within": list(within)} if within else {})}
            self.sources += [{**measure, "part": part, "role": f"I{first + at}"} for at, part in enumerate(parts)]
            read = [f"Vec({', '.join(f'I[{first + at + k}]' for k in range(3))})" for at in range(0, len(parts), 3)]
            with self.w.ahead():
                axes = None if spot else self.w.turn(read[:3])
                self._read[node, own, spot] = f"I{first}", _Frame(axes, self.w.let("Vec", read[-1]))
        return self._read[node, own, spot]

    def _constant(self, matrix: Any) -> _Frame:
        """The Blender *matrix* as a frame: its columns the axes."""
        rows = [v for column in matrix.col for v in column]
        with self.w.ahead():
            return _Frame(self.w.constant(rows), self.w.let("Vec", "Vec({!r}, {!r}, {!r})".format(*rows[12:15])))

    def _mul(self, a: _Frame, b: _Frame, at: Optional[_Frame] = None, sizes: str = "") -> _Frame:
        """*a* times *b*, as Blender writes it: *b* seen in *a*. Where a space tells the two
        apart, *at* moves where *b* stands in *a*'s stead, and its axes are made *sizes* longer."""
        axes, at = self.w.held(self.w.mul(b.axes, a.axes)), at or a
        return _Frame(self._sized(axes, sizes) if sizes else axes, self.w.let("Vec", f"{self.w.apply(b.at, at.axes)} + {at.at}"))

    def _inverse(self, a: _Frame) -> _Frame:
        m = self.w.held(a.axes)
        x, y, z = (self.w.let("Vec", f"{m.rows[r - 2]} ^ {m.rows[r - 1]}") for r in range(3))
        size = self.w.let("float", f"{m.rows[0]} * {x}")
        with self.w.when(f"{size} == 0.0"):
            self.w.set(size, "1.0")
        axes = self.w.turn([f"Vec({x}.{c}, {y}.{c}, {z}.{c}) / {size}" for c in "xyz"])
        return _Frame(axes, self.w.let("Vec", f"-{self.w.apply(a.at, axes)}"))

    def _space(self, con: Any, kind: str, obj: Any, bone: Any) -> Optional[_Space]:
        """The space *kind* of *con* for *obj* or its *bone* (as its armature holds one), None
        for the world's, and for that of the file's root (:class:`RigRoot`), which is the world."""
        if kind == "WORLD" or kind == "CUSTOM" and RigRoot.at_rest(con.space_object):
            return None
        key = (kind, obj, bone.name if bone is not None else "") if kind != "CUSTOM" else (kind, con.name)
        if key not in self._spaces:
            with self.w.ahead():
                if kind == "LOCAL" and bone is not None:
                    self._spaces[key] = self._under(con, obj, bone)
                else:
                    frame = self._space_of(con, kind, obj, bone)
                    self._spaces[key] = _Space(frame, self._inverse(frame))
        return self._spaces[key]

    def _space_of(self, con: Any, kind: str, obj: Any, bone: Any) -> _Frame:
        if kind == "CUSTOM":
            if con.space_object is None:
                raise ptk.RigRefusal("its custom space names no object")
            return self._stood(con.space_object, con.space_subtarget)[1]
        if bone is None:
            if obj.parent is not None:
                hung = self._constant(obj.matrix_parent_inverse)
                return hung if RigRoot.at_rest(obj.parent) else self._mul(self._holds(obj.parent), hung)
            own = self._place(obj, own=True)[1]  # of no parent: its own turn alone
            return _Frame(self.w.turn([f"unit({own.axes.rows[r]})" for r in range(3)]), self.w.let("Vec", "Vec(0.0, 0.0, 0.0)"))
        arm = self._holds(obj)
        return arm if kind == "POSE" else self._mul(arm, self._constant(bone.matrix_local))

    def _under(self, con: Any, obj: Any, bone: Any) -> _Space:
        """What the channels of *bone* stand in: its rest under its parent, or as much of that
        as it is set to take (``BKE_bone_parent_transform_calc_from_matrices``)."""
        parent = bone.parent
        above = self._place(obj, parent.name)[1] if parent is not None else self._holds(obj)
        rest = self._constant(parent.matrix_local.inverted() @ bone.matrix_local if parent is not None else bone.matrix_local)
        whole = self._mul(above, rest)
        at = whole if bone.use_local_location else _Frame(above.axes, whole.at)
        frame, sizes = whole, ""
        if parent is not None and not (bone.use_inherit_rotation and bone.inherit_scale == "FULL"):
            rig = self._space(con, "POSE", obj, bone)  # its parent is taken in part as it stands in there
            axes, sizes = self._of_parent(bone, self.w.held(self.w.mul(above.axes, rig.undone.axes)))
            axes = self.w.held(self.w.mul(rest.axes, axes))
            if bone.inherit_scale == "FIX_SHEAR":
                self._square(axes)
            frame = _Frame(self.w.held(self.w.mul(axes, rig.frame.axes)), whole.at)
        undone = self._inverse(frame)
        if at is frame:
            return _Space(frame, undone)
        less = sizes and self.w.let("Vec", "Vec({})".format(", ".join(f"1.0 / {sizes}.{c} if {sizes}.{c} > {self.NONE!r} else 0.0" for c in "xyz")))
        return _Space(frame, undone, (at, self._inverse(at)), (sizes, less))

    def _taken(self, stands: _Frame) -> _Frame:
        """Where the owner, a bone that takes less of its parent than an app's joint does
        (``RigUtils.takes_part``), has the place its own channels give it, *stands* being
        where they stand it under the whole of that."""
        above, bone = self._place(self.holder, self.bone.parent.name)[1], self.bone
        whole = self._mul(above, self._constant(bone.parent.matrix_local.inverted() @ bone.matrix_local))
        at = self._inverse(whole if bone.use_local_location else _Frame(above.axes, whole.at))
        own = self._mul(self._inverse(whole), stands, at)
        space = self._under(None, self.holder, bone)
        return self._mul(space.frame, own, space.at[0], space.sizes[0])

    def _of_parent(self, bone: Any, axes: Any) -> Tuple[Any, str]:
        """``(what *bone* takes of its parent's *axes*, its sizes where it takes them along its
        own axes, else "")``, both as its rig sees them."""
        how, sizes = bone.inherit_scale, ""
        size = self.w.let("float", f"pow(abs({axes.rows[0]} * ({axes.rows[1]} ^ {axes.rows[2]})), {1.0 / 3.0!r})")
        if bone.use_inherit_rotation:
            made = self.w.turn(axes.rows)
            if how in ("NONE", "AVERAGE", "ALIGNED"):
                self._square(made, whole=how != "ALIGNED")
            if how == "ALIGNED":
                sizes = self._sizes(made)
            if how in ("ALIGNED", "NONE_LEGACY"):
                made = self.w.turn([f"unit({made.rows[r]})" for r in range(3)])
        else:
            made, long = self._constant(bone.parent.matrix_local).axes, self._sizes(axes)
            if how in ("FIX_SHEAR", "ALIGNED"):  # as long together as its parent is large
                each = self.w.let("float", f"pow({long}.x * {long}.y * {long}.z, {1.0 / 3.0!r})")
                with self.w.when(f"{each} != 0.0"):
                    self.w.set(long, f"{long} * ({size} / {each})")
            if how == "ALIGNED":
                sizes = long
            elif how in ("FULL", "FIX_SHEAR"):
                made = self._sized(made, long)
        return self.w.turn([f"{made.row(r)} * {size}" for r in range(3)]) if how == "AVERAGE" else made, sizes

    def _reads_place(self, con: Any) -> bool:
        """Whether *con* reads where its target stands and nothing else of it, as an aim does."""
        turned = self.PLACED.get(con.type)
        along = con.subtarget and (self._along(con) != repr(0.0) or getattr(con, "use_bbone_shape", False))
        return turned is not None and con.target_space == "WORLD" and not along and not (turned and getattr(con, turned))

    def _along(self, con: Any) -> str:
        """How far along the bone it reads *con* does (:meth:`_said`): from its head on."""
        said = self._said(con, "head_tail") if hasattr(con, "head_tail") else repr(0.0)
        fixed = self._fixed(said)
        return repr(0.0) if fixed is not None and fixed < 1e-6 else said

    def _stood(self, obj: Any, name: str, con: Any = None) -> Tuple[str, _Frame]:
        """``(the role of its first number, the world)`` of *obj*, or of its bone *name*, at how
        far along that *con* reads it, or where it stands alone (:meth:`_reads_place`)."""
        bone = obj.pose.bones.get(name) if name and obj.type == "ARMATURE" else None
        if name and bone is None:
            raise ptk.RigRefusal(f"{obj.name} is read by a group of its points")
        role, frame = self._place(obj, name, spot=con is not None and self._reads_place(con))
        along = self._along(con) if bone is not None else repr(0.0)
        fixed = self._fixed(along)
        if bone is not None and bone.bone.bbone_segments > 1 and (fixed != 0.0 or getattr(con, "use_bbone_shape", False)):
            raise ptk.RigRefusal(f"the bone {name} is read along its bend")
        if fixed != 0.0:
            far = f"({along} * {bone.bone.length!r})" if fixed is None else repr(fixed * bone.bone.length)
            with self.w.ahead():
                return role, _Frame(frame.axes, self.w.let("Vec", f"{frame.at} + {frame.axes.rows[1]} * {far}"))
        return role, frame

    def _targets(self, con: Any) -> Tuple[List[Tuple[Any, Any]], Dict[str, Any]]:
        """``(each target, as (what the solve reads, the target), what the record says of
        them)``: a frame in the space *con* reads it in, and the role of its place."""
        entry: Dict[str, Any] = {}
        if con.owner_space == "CUSTOM" or getattr(con, "target_space", "") == "CUSTOM":
            if con.space_object is not None and not RigRoot.at_rest(con.space_object):
                entry["space"] = self._place(con.space_object, con.space_subtarget)[0]
        if con.type == "FOLLOW_PATH":
            return self._ridden(con, entry)
        if con.type == "ARMATURE":
            found = self.rides(con)
            entry["targets"] = [[self._place(obj, name)[0], weight] for obj, name, weight in found]
            return [(obj, (name, weight)) for obj, name, weight in found], entry
        obj, name = getattr(con, "target", None), getattr(con, "subtarget", "")
        if obj is None or obj.type == "ARMATURE" and name and name not in obj.pose.bones:
            return [], entry
        entry["target"], frame = self._stood(obj, name, con)
        bone = obj.pose.bones[name].bone if name else None
        kind = con.target_space
        oriented = kind == "LOCAL_OWNER_ORIENT"
        space = self._space(con, "LOCAL" if oriented else kind, obj, bone)
        if space is not None:
            with self.w.ahead():
                frame = self._mul(space.undone, frame, space.at[1], space.sizes[1])
                if oriented and bone is not None:
                    turn = bone.matrix_local.to_3x3()
                    if self.bone is not None:
                        turn = self.bone.matrix_local.to_3x3().inverted() @ turn
                    there = self._constant(turn.to_4x4())
                    frame = self._mul(self._mul(there, frame), self._constant(turn.inverted().to_4x4()))
        return [(frame, obj)], entry

    def _ridden(self, con: Any, entry: Dict[str, Any]) -> Tuple[List[Tuple[Any, Any]], Dict[str, Any]]:
        """:meth:`_targets` of a Follow Path: where its path stands, and ``(how it turns its
        owner, how far it takes its owner's own place, how it sizes it)``."""
        from blendertk.rig_utils._rig_graph_paths import _RigGraphPathReading

        curve = con.target
        axes, size = curve.matrix_world.to_3x3(), abs(curve.matrix_world.determinant()) ** (1.0 / 3.0)
        square = axes.transposed() @ axes
        if axes.determinant() <= 0.0 or any(abs(square[r][c] - size * size * (r == c)) > 1e-5 * size * size for r in range(3) for c in range(3)):
            raise ptk.RigRefusal(f"its curve {curve.name} is sized unevenly")
        if con.owner_space != "WORLD" or con.target_space != "WORLD":
            raise ptk.RigRefusal("it follows its path in another space than the world's")
        radii = {round(point.radius, 6) for spline in curve.data.splines for point in (*spline.points, *spline.bezier_points)} if con.use_curve_radius else {1.0}
        if len(radii) != 1:
            raise ptk.RigRefusal(f"it is sized by its curve {curve.name}, whose radius varies")
        node, within = self._path_of(con)
        role, there = self._stands(node, within=within)
        radius, turn = radii.pop(), there.axes
        by = repr(radius if abs(size - 1.0) < 1e-6 else radius * size)
        if _RigGraphPathReading._curve_moves(con):
            held = self._place(curve)[1].axes
            with self.w.ahead():
                by = self.w.let("float", f"mag({held.rows[0]}) * {radius!r}")
                turn = turn if con.use_curve_follow else self.w.turn([f"unit({row})" for row in held.rows])
        elif not con.use_curve_follow:
            turn = self._constant(axes.normalized().to_4x4()).axes
        return [(there, (turn, by, by if con.use_curve_radius else "1.0"))], {**entry, "path": role}

    # ------------------------------------------------------------------ the solve
    def _solved(self, con: Any, k: int, now: _Frame, targets: Sequence[Tuple[Any, Any]]) -> None:
        """*con*, constraint *k*, solved on what the last left (*now*), which it sets: in its
        owner's space, then mixed in the world by its influence."""
        space = self._space(con, con.owner_space, self.holder, self.bone)
        with self.w.when(f"I[{k}] > 0.0"):
            seen = now if space is None else self._mul(space.undone, now, space.at[1], space.sizes[1])
            held = _Frame(self.w.turn(seen.axes.rows), self.w.let("Vec", seen.at))
            getattr(self, self.SOLVES[con.type])(con, held, targets)
            # A Child Of's result is the world's, whatever space it read its owner in.
            done = held if space is None or con.type == "CHILD_OF" else self._mul(space.frame, held, space.at[0], space.sizes[0])
            with self.w.when(f"I[{k}] < 1.0"):
                self._put(now, self._between_frames(now, done, f"I[{k}]"))
            with self.w.otherwise():
                self._put(now, done)

    def _put(self, now: _Frame, value: _Frame) -> None:
        for r in range(3):
            self.w.set(now.axes.rows[r], value.axes.row(r))
        self.w.set(now.at, value.at)

    def _put_axes(self, now: _Frame, rows: Sequence[str]) -> None:
        for r, row in enumerate([self.w.let("Vec", row) for row in rows]):
            self.w.set(now.axes.rows[r], row)

    def _between_frames(self, a: _Frame, b: _Frame, share: str) -> _Frame:
        """*a* to *b* by *share*: their turns the short way, what each does beside its turn and
        where they stand straight across (``interp_m4_m4m4``)."""
        (turned, was), (turn, will) = self._polar(a.axes), self._polar(b.axes)
        beside = self.w.turn([f"{was.rows[r]} + ({will.rows[r]} - {was.rows[r]}) * {share}" for r in range(3)])
        return _Frame(self.w.mul(beside, self.w.slerp(turned, turn, share)), self.w.let("Vec", f"{a.at} + ({b.at} - {a.at}) * {share}"))

    def _polar(self, m: Any) -> Tuple[Any, Any]:
        """``(the turn nearest the axes *m*, what they do before it)``: sizes along the axes
        themselves, or a shear's own (``mat3_polar_decompose``); both turned over where *m*
        mirrors."""
        turn = self.w.turn([f"unit({m.rows[r]})" for r in range(3)])
        x, y, z = turn.rows
        with self.w.when(f"abs({x} * {y}) + abs({y} * {z}) + abs({z} * {x}) > 1e-06 and abs({x} * ({y} ^ {z})) > 1e-09"):
            for r in range(3):
                self.w.set(turn.rows[r], m.rows[r])
            with self.w.turns(12):  # each the mean of the last and its inverse's transpose
                size = self.w.let("float", f"{x} * ({y} ^ {z})")
                back = self.w.turn([f"({y} ^ {z}) / {size}", f"({z} ^ {x}) / {size}", f"({x} ^ {y}) / {size}"])
                long = [" + ".join(f"{row} * {row}" for row in rows) for rows in (back.rows, turn.rows)]
                by = self.w.let("float", f"sqrt(sqrt(({long[0]}) / ({long[1]})))")
                for r in range(3):
                    self.w.set(turn.rows[r], f"({turn.rows[r]} * {by} + {back.rows[r]} / {by}) * 0.5")
        with self.w.when(f"{x} * ({y} ^ {z}) < 0.0"):
            for r in range(3):
                self.w.set(turn.rows[r], f"-{turn.rows[r]}")
        return turn, self.w.mul(m, self.w.transposed(turn))

    #: A size no longer than this is none: Blender holds one of 0, another app the least it makes a matrix of.
    NONE = 1e-10

    def _sizes(self, m: Any) -> str:
        """How long each axis of *m* is, a ``Vec`` (``mat4_to_size``)."""
        return self.w.let("Vec", "Vec({})".format(", ".join(f"mag({m.rows[r]})" for r in range(3))))

    def _parted(self, m: Any) -> Tuple[Any, str]:
        """``(its turn, its sizes)``, all three turned over where *m* mirrors
        (``mat4_to_loc_rot_size``)."""
        side = self.w.let("float", "1.0")
        with self.w.when(f"{m.rows[0]} * ({m.rows[1]} ^ {m.rows[2]}) < 0.0"):
            self.w.set(side, "-1.0")
        return self.w.turn([f"unit({m.rows[r]}) * {side}" for r in range(3)]), self.w.let("Vec", f"{self._sizes(m)} * {side}")

    def _sized(self, turn: Any, sizes: str) -> Any:
        return self.w.turn([f"{turn.row(r)} * {sizes}.{axis}" for r, axis in enumerate("xyz")])

    @classmethod
    def _ordered(cls, mode: Any) -> int:
        """The rotate order an owner's rotation mode reads its angles in: XYZ for one of none."""
        return ptk.RigProgramWriter.ORDERS.index(str(mode).lower()) if str(mode).lower() in ptk.RigProgramWriter.ORDERS else 0

    def _order_of(self, said: str) -> int:
        return self.order if said == "AUTO" else self._ordered(said)

    def _angles(self, m: Any, order: int, near: Optional[Sequence[str]] = None) -> List[str]:
        """The angles of the axes *m*, whole (``mat4_to_eulO``): the smaller of the two ways to
        spell them, or the one nearer to *near* (``mat4_to_compatible_eulO``)."""
        turn = self.w.held(m) if m.turn is not None else self.w.turn([f"unit({m.rows[r]})" for r in range(3)])
        one = [self.w.let("float", angle) for angle in self.w.euler(turn, order, gimbal=1.9e-06)]
        i, j, k = ("xyz".index(axis) for axis in ptk.RigProgramWriter.ORDERS[order])
        other = [self.w.let("float", value) for value in one]
        with self.w.when(f"hypot({turn.at(i, i)}, {turn.at(i, j)}) > 1.9e-06"):
            for at in (i, k):  # each half a turn on, as atan2 spells it
                self.w.set(other[at], f"{one[at]} - {math.pi!r} if {one[at]} > 0.0 else {one[at]} + {math.pi!r}")
            self.w.set(other[j], f"{math.pi!r} - {one[j]} if {one[j]} > 0.0 else -{math.pi!r} - {one[j]}")
        if near is not None:
            for held in (one, other):
                self._compatible(held, near)
        far = [" + ".join(f"abs({v}{f' - {near[at]}' if near is not None else ''})" for at, v in enumerate(held)) for held in (one, other)]
        with self.w.when(f"{far[0]} > {far[1]}"):
            for a, b in zip(one, other):
                self.w.set(a, b)
        return one

    def _compatible(self, angles: Sequence[str], near: Sequence[str]) -> None:
        """Whole turns taken off *angles* where they stand far from *near* (``compatible_eul``)."""
        whole = repr(2 * math.pi)
        for a, b in zip(angles, near):
            off = self.w.let("float", f"{a} - {b}")
            with self.w.when(f"abs({off}) > {math.pi!r}"):
                self.w.set(a, f"{a} - floor({off} / {whole} + 0.5) * {whole}")

    def _square(self, m: Any, whole: bool = False) -> None:
        """Take the shear out of the axes *m*, Y kept (``orthogonalize_m4_stable``); with
        *whole*, each made of length one."""
        x, y, z = m.rows
        size = self.w.let("float", f"{y} * {y}")
        with self.w.when(f"{size} > 0.0"):
            for row in (z, x):
                self.w.set(row, f"{row} - {y} * (({row} * {y}) / {size})")
        a, b = self.w.let("Vec", f"unit({z})"), self.w.let("Vec", f"unit({x})")
        long = self.w.let("float", f"mag({z})"), self.w.let("float", f"mag({x})")
        lean = self.w.let("float", f"{a} * {b}")
        with self.w.when(f"abs({lean}) > 0.0001 and abs({lean}) < 0.9999999"):
            angle = self.w.let("float", f"acos({lean})")
            aim = self.w.let("float", f"{angle} + ({math.pi / 2!r} - {angle}) / 2.0")
            self.w.set(a, f"{a} - {b} * {lean}")
            self.w.set(a, f"unit({a}) * sin({aim}) + {b} * cos({aim})")
            self.w.set(b, f"unit(({a} ^ {b}) ^ {a})")
            share = self.w.let("float", f"sqrt(sin({angle}))")
            self.w.set(z, f"{a} * {long[0]} * {share}")
            self.w.set(x, f"{b} * {long[1]} * {share}")
        if whole:
            for row in (x, y, z):
                self.w.set(row, f"unit({row})")

    @staticmethod
    def _signed(axis: str) -> Tuple[int, float]:
        """``(which, its side)`` of an axis a setting names (``TRACK_NEGATIVE_X``)."""
        return "XYZ".index(str(axis)[-1]), -1.0 if "NEGATIVE" in str(axis) else 1.0

    def _toward(self, held: _Frame, way: str, which: int, side: float, frame_axes: Optional[Any] = None) -> None:
        """Turn *held* the least way that points its axis *which* along *way*
        (``damptrack_do_transform``)."""
        aim = self.w.let("Vec", f"unit({way})")
        with self.w.when(f"{aim} * {aim} > 0.0"):
            base = [["1.0, 0.0, 0.0", "0.0, 1.0, 0.0", "0.0, 0.0, 1.0"][at] for at in range(3)]
            now = self.w.let("Vec", f"unit({held.axes.rows[which]}) * {side!r}")
            with self.w.when(f"{now} * {now} == 0.0"):
                self.w.set(now, f"Vec({base[which]}) * {side!r}")
            axis, turn = self.w.let("Vec", f"{now} ^ {aim}"), self.w.let("float", f"{now} * {aim}")
            sine = self.w.let("float", f"mag({axis})")
            with self.w.when(f"{sine} < 1.2e-07 and {turn} < 0.0"):  # the two oppose: about another of its axes
                following, other = (which + 1) % 3, side if which < 2 else -side
                self.w.set(axis, f"{now} ^ ({held.axes.rows[following]} * {other!r})")
            with self.w.when(f"{axis} * {axis} > 0.0"):
                by = self.w.about(self.w.let("Vec", f"unit({axis})"), f"atan2({sine}, {turn})")
                self._put_axes(held, [self.w.apply(held.axes.rows[r], by) for r in range(3)])

    # -- each constraint ---------------------------------------------------------------
    def _limit_location(self, con: Any, held: _Frame, _targets: Any) -> None:
        for axis in "xyz":
            for end, word in (("min", "max"), ("max", "min")):
                on = self._where_on(con, f"use_{end}_{axis}")
                if on is not None:
                    with on:
                        self.w.set(held.at, self._with(held.at, axis, f"{word}({held.at}.{axis}, {self._said(con, f'{end}_{axis}')})"))

    @staticmethod
    def _with(vec: str, axis: str, value: str) -> str:
        """*vec* with its part *axis* set to *value*."""
        return "Vec({})".format(", ".join(value if a == axis else f"{vec}.{a}" for a in "xyz"))

    def _limit_rotation(self, con: Any, held: _Frame, _targets: Any) -> None:
        self._square(held.axes)
        wanted = [axis for axis in "xyz" if self._fixed(self._said(con, f"use_limit_{axis}")) != 0.0]
        if not wanted:
            return
        order = self._order_of(con.euler_order)
        sizes, angles = self._sizes(held.axes), self._angles(held.axes, order)
        for axis in wanted:
            angle, low, high = angles["xyz".index(axis)], self._said(con, f"min_{axis}"), self._said(con, f"max_{axis}")
            still = None if None in (self._fixed(low), self._fixed(high)) else self._fixed(high) - self._fixed(low)
            with self._where_on(con, f"use_limit_{axis}"):
                if con.use_legacy_behavior:
                    self.w.set(angle, f"{low} if {angle} < {low} else ({high} if {angle} > {high} else {angle})")
                elif still is None:
                    with self.w.when(f"{high} <= {low}"):
                        self.w.set(angle, low)
                    with self.w.otherwise():
                        with self.w.when(f"{high} - {low} < {2 * math.pi!r}"):
                            self._folded(angle, low, high)
                elif still <= 0.0:
                    self.w.set(angle, low)
                elif still < 2 * math.pi:
                    self._folded(angle, low, high)
        self._put_axes(held, self._sized(self.w.rotation(angles, order), sizes).rows)

    def _folded(self, angle: str, low: str, high: str) -> None:
        """Hold *angle*, whole turns told apart from none, between *low* and *high*: at the nearer
        where it stands past them."""
        ends = []
        for end in (low, high):
            turns = self.w.let("float", f"({end} - {angle}) / {2 * math.pi!r} + 0.5")
            ends.append(self.w.let("float", f"({turns} - floor({turns}) - 0.5) * {2 * math.pi!r}"))
        first, last = ends
        with self.w.when(f"{first} < {last}"):
            self.w.set(angle, f"{angle} + min(max(0.0, {first}), {last})")
        with self.w.otherwise():
            with self.w.when(f"{last} < 0.0 and {first} > 0.0"):
                self.w.set(angle, f"{angle} + ({last} if abs({last}) < abs({first}) else {first})")

    def _limit_scale(self, con: Any, held: _Frame, _targets: Any) -> None:
        sizes = self._sizes(held.axes)
        for r, axis in enumerate("xyz"):
            said = f"{sizes}.{axis}"
            for end, word in (("min", "max"), ("max", "min")):
                on = self._said(con, f"use_{end}_{axis}")
                if self._fixed(on) != 0.0:
                    bound = f"{word}({said}, {self._said(con, f'{end}_{axis}')})"
                    said = bound if self._fixed(on) else f"({bound} if {on} >= 1.0 else {said})"
            self._resized(held, r, f"{sizes}.{axis}", said)

    def _resized(self, held: _Frame, r: int, was: str, size: str) -> None:
        with self.w.when(f"{was} > {self.NONE!r}"):
            self.w.set(held.axes.rows[r], f"{held.axes.rows[r]} * (({size}) / {was})")

    def _maintain_volume(self, con: Any, held: _Frame, _targets: Any) -> None:
        sizes, free = self._sizes(held.axes), "XYZ".index(con.free_axis[-1])
        kept = f"{sizes}.{'xyz'[free]}"
        total = self.w.let("float", {"STRICT": f"{sizes}.x * {sizes}.y * {sizes}.z", "UNIFORM": f"{kept} * {kept} * {kept}"}.get(con.mode, kept))
        with self.w.when(f"{total} > {self.NONE!r}"):
            by = self.w.let("float", f"sqrt({self._said(con, 'volume')} / {total})")
            for r in range(3):
                if r != free:
                    self.w.set(held.axes.rows[r], f"{held.axes.rows[r]} * {by}")

    def _limit_distance(self, con: Any, held: _Frame, targets: Any) -> None:
        there, limit = targets[0][0].at, self._said(con, "distance")
        if self._fixed(limit) == 0.0:
            raise ptk.RigRefusal("its distance is measured as it is first solved")
        moves = f" and {limit} != 0.0" if self._fixed(limit) is None else ""  # none is how far it stands then
        far = self.w.let("float", f"mag({held.at} - {there})")
        test = {"LIMITDIST_INSIDE": ">", "LIMITDIST_OUTSIDE": "<"}.get(con.limit_mode, "!=")
        with self.w.when(f"{far} {test} {limit} and {far} != 0.0{moves}"):
            self.w.set(held.at, f"{there} + ({held.at} - {there}) * ({limit} / {far})")

    def _copy_location(self, con: Any, held: _Frame, targets: Any) -> None:
        there, was = targets[0][0].at, self.w.let("Vec", held.at)
        said = []
        for axis in "xyz":
            taken = f"-{there}.{axis}" if getattr(con, f"invert_{axis}") else f"{there}.{axis}"
            taken += f" + {was}.{axis}" if con.use_offset else ""
            said.append(taken if getattr(con, f"use_{axis}") else f"{was}.{axis}")
        self.w.set(held.at, f"Vec({', '.join(said)})")

    def _copy_rotation(self, con: Any, held: _Frame, targets: Any) -> None:
        order = self._order_of(con.euler_order)
        turn, sizes = self._parted(held.axes)
        own = self._angles(held.axes, order)
        there = self.w.turn([targets[0][0].axes.row(r) for r in range(3)])
        self._square(there, whole=True)
        taken = self._angles(there, order, near=own)
        for at, axis in enumerate("xyz"):
            used = getattr(con, f"use_{axis}")
            if used and con.mix_mode == "OFFSET":  # its own angle about this axis, then what is taken so far
                first = self.w.rotation([own[at] if on == axis else 0.0 for on in "xyz"], order)
                for angle, on in zip(taken, self._angles(self.w.mul(first, self.w.rotation(taken, order)), order)):
                    self.w.set(angle, on)
            if not used:
                self.w.set(taken[at], own[at] if con.mix_mode in ("REPLACE", "OFFSET") else "0.0")
            elif getattr(con, f"invert_{axis}"):
                self.w.set(taken[at], f"-{taken[at]}")
            if con.mix_mode == "ADD":
                self.w.set(taken[at], f"{taken[at]} + {own[at]}")
        made = self.w.rotation(taken, order)
        if con.mix_mode in ("BEFORE", "AFTER"):  # a product reads its first turn first
            made = self.w.mul(turn, made) if con.mix_mode == "BEFORE" else self.w.mul(made, turn)
        self._put_axes(held, self._sized(made, sizes).rows)

    def _copy_scale(self, con: Any, held: _Frame, targets: Any) -> None:
        there, sizes = self.w.held(targets[0][0].axes), self._sizes(held.axes)
        used = [axis for axis in "xyz" if getattr(con, f"use_{axis}")]
        taken = self._sizes(there)
        if con.use_make_uniform:
            total = f"abs({there.rows[0]} * ({there.rows[1]} ^ {there.rows[2]}))" if len(used) == 3 else " * ".join(f"{taken}.{axis}" for axis in used) or "1.0"
            one = self.w.let("float", f"pow({total}, {1.0 / 3.0!r})")
            said = [one] * 3
            used = list("xyz")
        else:
            said = [f"{taken}.{axis}" for axis in "xyz"]
        for r, axis in enumerate("xyz"):
            power = self._said(con, "power")
            size = said[r] if self._fixed(power) == 1.0 else f"pow({said[r]}, {power})"
            if con.use_offset:
                size += f" + {sizes}.{axis} - 1.0" if con.use_add else f" * {sizes}.{axis}"
            if axis in used:
                self._resized(held, r, f"{sizes}.{axis}", size)

    def _copy_transforms(self, con: Any, held: _Frame, targets: Any) -> None:
        there = targets[0][0]
        if con.remove_target_shear:
            there = _Frame(self.w.turn([there.axes.row(r) for r in range(3)]), there.at)
            self._square(there.axes)
        how, _, kind = con.mix_mode.partition("_")
        if how == "REPLACE":
            self._put(held, there)
            return
        a, b = (there, held) if how == "BEFORE" else (held, there)
        if kind == "FULL":
            self._put(held, self._mul(a, b))
            return
        (one, size), (two, sized) = self._parted(self.w.held(a.axes)), self._parted(self.w.held(b.axes))
        at = self.w.let("Vec", f"{a.at} + {b.at}" if kind == "SPLIT" else f"{self.w.apply(b.at, self.w.held(a.axes))} + {a.at}")
        sizes = self.w.let("Vec", "Vec({})".format(", ".join(f"{size}.{c} * {sized}.{c}" for c in "xyz")))
        self._put_axes(held, self._sized(self.w.mul(two, one), sizes).rows)
        self.w.set(held.at, at)

    def _child_of(self, con: Any, held: _Frame, targets: Any) -> None:
        there, inverse = targets[0][0], self._constant(con.inverse_matrix)
        if con.set_inverse_pending:
            raise ptk.RigRefusal("its inverse is set as it is next solved")
        kinds = ("location", "rotation", "scale")
        used = {kind: [getattr(con, f"use_{kind}_{axis}") for axis in "xyz"] for kind in kinds}
        if not all(map(all, used.values())):
            order = self._ordered(targets[0][1].rotation_mode)
            if con.subtarget:
                order = self._ordered(targets[0][1].pose.bones[con.subtarget].rotation_mode)
            frames = []
            for frame, read in ((there, order), (inverse, self.order)):
                axes = self.w.held(frame.axes)
                angles, sizes = self._angles(axes, read), self._sizes(axes)
                for at in range(3):
                    if not used["rotation"][at]:
                        self.w.set(angles[at], "0.0")
                kept = ["Vec({})".format(", ".join(f"{of}.{axis}" if keep else rest for axis, keep in zip("xyz", used[kind]))) for kind, of, rest in (("scale", sizes, "1.0"), ("location", frame.at, "0.0"))]
                frames.append(_Frame(self._sized(self.w.rotation(angles, read), self.w.let("Vec", kept[0])), self.w.let("Vec", kept[1])))
            there, inverse = frames
        done = self._mul(there, self._mul(inverse, held))
        at = "Vec({})".format(", ".join(f"{(done if keep else held).at}.{axis}" for axis, keep in zip("xyz", used["location"])))
        self._put(held, _Frame(done.axes, self.w.let("Vec", at)))

    def _armature(self, con: Any, held: _Frame, targets: Any) -> None:
        if con.use_deform_preserve_volume or con.use_bone_envelopes:
            raise ptk.RigRefusal("it mixes its bones by their volume or their reach")
        moved, total = [], 0.0
        for obj, (name, weight) in targets:
            if weight <= 0.0:
                continue
            bone = obj.pose.bones[name].bone
            if bone.bbone_segments > 1 or bone.use_envelope_multiply:
                raise ptk.RigRefusal(f"the bone {name} moves it by its bend or its reach")
            space = self._space(con, "POSE", obj, bone)
            moved.append((weight, self._mul(self._mul(self._place(obj, name)[1], self._constant(bone.matrix_local.inverted())), space.undone)))
            total += weight
        if not total:
            return
        mean = lambda parts: " + ".join(f"{part} * {weight / total!r}" for part, (weight, _frame) in zip(parts, moved))  # noqa: E731
        whole = _Frame(self.w.turn([mean([frame.axes.row(r) for _w, frame in moved]) for r in range(3)]), self.w.let("Vec", mean([frame.at for _w, frame in moved])))
        self._put(held, self._mul(whole, held))

    def _floor(self, con: Any, held: _Frame, targets: Any) -> None:
        there, (which, side), off = targets[0][0], self._signed(con.floor_location), self._said(con, "offset")
        axis = "xyz"[which]
        seen = self._mul(self._inverse(there), held) if con.use_rotation else held
        ground = "0.0" if con.use_rotation else f"{there.at}.{axis}"
        below = f"{ground} > {seen.at}.{axis} - {off}" if side > 0.0 else f"{seen.at}.{axis} - {off} > {ground}"
        with self.w.when(below):
            at = self.w.let("Vec", self._with(seen.at, axis, f"{ground} + {off}"))
            self.w.set(held.at, f"{self.w.apply(at, self.w.held(there.axes))} + {there.at}" if con.use_rotation else at)

    def _pivot(self, con: Any, held: _Frame, targets: Any) -> None:
        test = "1.0 > 0.0"
        if con.rotation_range != "ALWAYS_ACTIVE":
            angle = self._angles(held.axes, self.order)["XYZ".index(con.rotation_range[-1])]
            test = f"{angle} <= 0.0" if con.rotation_range.startswith("N") else f"{angle} >= 0.0"
        off = f"Vec({', '.join(self._said(con, 'offset', at) for at in range(3))})"
        with self.w.when(test):
            base = f"{targets[0][0].at} + " if targets else f"{held.at} + " if con.use_relative_location else ""
            about = self.w.let("Vec", f"{base}{off}")
            turn = self.w.turn([f"unit({held.axes.rows[r]})" for r in range(3)])
            axis, _w = self.w.quaternion(turn)
            size = self.w.let("float", f"{axis} * {axis}")
            with self.w.when(f"{size} > 0.0"):
                self.w.set(about, f"{about} - {axis} * ((({about} - {held.at}) * {axis}) / {size})")
            way = self.w.let("Vec", f"{held.at} - {about}")
            self.w.set(held.at, f"{about} + {self.w.apply(way, turn)}")

    def _follow_path(self, con: Any, held: _Frame, targets: Any) -> None:
        there, (turn, by, size) = targets[0]
        sized = lambda vec, by: vec if by == "1.0" else f"{vec} * {by}"  # noqa: E731
        self.w.set(held.at, f"{sized(self.w.apply(held.at, turn), by)} + {there.at}")
        axes = self.w.held(self.w.mul(held.axes, turn))
        self._put_axes(held, [sized(row, size) for row in axes.rows])

    def _damped_track(self, con: Any, held: _Frame, targets: Any) -> None:
        self._toward(held, f"{targets[0][0].at} - {held.at}", *self._signed(con.track_axis))

    def _locked_track(self, con: Any, held: _Frame, targets: Any) -> None:
        (track, side), lock = self._signed(con.track_axis), "XYZ".index(con.lock_axis[-1])
        sizes = self._sizes(held.axes)
        fixed = self.w.let("Vec", f"unit({held.axes.rows[lock]})")
        way = self.w.let("Vec", f"{targets[0][0].at} - {held.at}")
        aimed = self.w.let("Vec", f"unit({way} - {fixed} * ({way} * {fixed})) * {side!r}")
        rows, third = {lock: fixed, track: aimed}, 3 - lock - track
        rows[third] = f"{rows[(third + 1) % 3]} ^ {rows[(third + 2) % 3]}"
        made = self.w.turn([rows[r] for r in range(3)])
        with self.w.when(f"{made.rows[0]} * ({made.rows[1]} ^ {made.rows[2]}) != 0.0"):  # none: it stays as it is
            self._put_axes(held, self._sized(made, sizes).rows)

    def _track_to(self, con: Any, held: _Frame, targets: Any) -> None:
        there, sizes = targets[0][0], self._sizes(held.axes)
        (track, side), up = self._signed(con.track_axis), "XYZ".index(con.up_axis[-1])
        aim = self.w.let("Vec", f"unit({held.at} - {there.at})")
        with self.w.when(f"{aim} * {aim} == 0.0"):
            self.w.set(aim, "Vec(0.0, 0.0, 1.0)")
        self.w.set(aim, f"{aim} * {-side!r}")
        top = self.w.let("Vec", there.axes.row(2) if con.use_target_z else "Vec(0.0, 0.0, 1.0)")
        self.w.set(top, f"unit({top} - {aim} * ({top} * {aim}))")
        with self.w.when(f"{top} * {top} == 0.0"):
            self.w.set(top, "Vec(0.0, 1.0, 0.0)")
        cross = 1.0 if (track - up) % 3 == 1 else -1.0
        rows = {track: aim, up: top, 3 - track - up: f"unit({top} ^ {aim}) * {cross!r}"}
        self._put_axes(held, self._sized(self.w.turn([rows[r] for r in range(3)]), sizes).rows)

    def _stretch_to(self, con: Any, held: _Frame, targets: Any) -> None:
        rest, bulges = self._said(con, "rest_length"), self._said(con, "bulge")
        if self._fixed(rest) == 0.0:
            raise ptk.RigRefusal("its rest length is measured as it is first solved")
        if con.keep_axis == "SWING_Y":
            self._square(held.axes)
        sizes = self._sizes(held.axes)
        self._put_axes(held, [f"unit({held.axes.rows[r]})" for r in range(3)])
        way = self.w.let("Vec", f"{targets[0][0].at} - {held.at}")
        far = self.w.let("float", f"mag({way})")
        self.w.set(way, f"unit({way})")
        self.w.set(far, f"{far} / {sizes}.y if {sizes}.y > {self.NONE!r} else 0.0")
        across = {"NO_VOLUME": None, "VOLUME_X": "x", "VOLUME_Z": "z"}.get(con.volume, "xz")
        if self._fixed(rest) is None:  # none is how far it stands then
            rest = self.w.let("float", f"{rest} if {rest} != 0.0 else ({far} if {far} != 0.0 else 1.0)")
        grown = {"y": f"{far} / {rest}"}
        if across:
            bulge = self.w.let("float", f"pow({rest} / {far}, {bulges}) if {far} != 0.0 else 1.0")
            for used, end, most in ((con.use_bulge_max, ">", max(float(con.bulge_max), 1.0)), (con.use_bulge_min, "<", min(max(float(con.bulge_min), 0.0), 1.0))):
                if used:
                    span = abs(most - 1.0)
                    sign, by = ("+", 1.0) if end == ">" else ("-", -1.0)
                    with self.w.when(f"{bulge} {end} 1.0"):
                        hard = self.w.let("float", f"{'min' if end == '>' else 'max'}({bulge}, {most!r})")
                        soft = f"(1.0 {sign} {span!r} * atan({by!r} * ({bulge} - 1.0) * {1.0 / span if span else 0.0!r}) / {math.pi / 2!r})"
                        self.w.set(bulge, f"{soft} * {float(con.bulge_smooth)!r} + {hard} * {1.0 - float(con.bulge_smooth)!r}")
            grown.update({axis: f"sqrt({bulge})" if len(across) == 2 else bulge for axis in across})
        size = self.w.let("Vec", "Vec({})".format(", ".join(f"{sizes}.{axis} * {grown[axis]}" if axis in grown else f"{sizes}.{axis}" for axis in "xyz")))
        if con.keep_axis == "SWING_Y":
            self._toward(held, way, 1, 1.0)
        else:
            kept = 0 if con.keep_axis == "PLANE_X" else 2
            side = self.w.let("Vec", f"unit({held.axes.rows[kept]} ^ {way})")
            again = self.w.let("Vec", f"unit({way} ^ {side})")
            self._put_axes(held, [again, way, side] if kept == 0 else [f"-{side}", way, again])
        self._put_axes(held, self._sized(held.axes, size).rows)

    def _transformation(self, con: Any, held: _Frame, targets: Any) -> None:
        there, axes = targets[0][0], self.w.held(targets[0][0].axes)
        tail = {"LOCATION": "", "ROTATION": "_rot", "SCALE": "_scale"}
        if con.map_from == "LOCATION":
            read = [f"{there.at}.{axis}" for axis in "xyz"]
        elif con.map_from == "ROTATION":
            if str(con.from_rotation_mode) not in ("AUTO", *(order.upper() for order in ptk.RigProgramWriter.ORDERS)):
                raise ptk.RigRefusal("it reads a turn by no order of its angles")
            read = self._angles(axes, self._order_of(con.from_rotation_mode))
        else:
            sized = self._sizes(axes)
            side = self.w.let("float", f"-1.0 if {axes.rows[0]} * ({axes.rows[1]} ^ {axes.rows[2]}) < 0.0 else 1.0")
            read = [f"{sized}.{axis} * {side}" for axis in "xyz"]
        turn, sizes = self._parted(held.axes)
        shares = []
        for axis, value in zip("xyz", read):
            low, high = (self._said(con, f"from_{end}_{axis}{tail[con.map_from]}") for end in ("min", "max"))
            still = None not in (self._fixed(low), self._fixed(high))
            if still and self._fixed(high) == self._fixed(low):
                shares.append("0.0")
                continue
            # as Blender clamps: below its least first, whichever way round the two stand
            said = value if con.use_motion_extrapolate else f"({low} if {value} < {low} else ({high} if {value} > {high} else {value}))"
            if still:
                shares.append(self.w.let("float", f"({said} - {low}) / {self._fixed(high) - self._fixed(low)!r}"))
                continue
            shares.append(self.w.let("float", "0.0"))
            with self.w.when(f"{high} != {low}"):
                self.w.set(shares[-1], f"({said} - {low}) / ({high} - {low})")
        given = []
        for axis in "xyz":
            low, high = (self._said(con, f"to_{end}_{axis}{tail[con.map_to]}") for end in ("min", "max"))
            share = shares["XYZ".index(getattr(con, f"map_to_{axis}_from"))]
            wide = f"({high} - {low})" if None in (self._fixed(low), self._fixed(high)) else repr(self._fixed(high) - self._fixed(low))
            given.append(self.w.let("float", f"{low} + {share} * {wide}"))
        if con.map_to == "LOCATION":
            self.w.set(held.at, f"Vec({', '.join(given)})" + (f" + {held.at}" if con.mix_mode == "ADD" else ""))
        elif con.map_to == "ROTATION":
            order = self._order_of(con.to_euler_order)
            if con.mix_mode_rot == "ADD":
                given = [self.w.let("float", f"{value} + {was}") for value, was in zip(given, self._angles(turn, order))]
            made = self.w.rotation(given, order)
            if con.mix_mode_rot in ("BEFORE", "AFTER"):
                made = self.w.mul(turn, made) if con.mix_mode_rot == "BEFORE" else self.w.mul(made, turn)
            turn = made
        else:
            said = [f"{value} * {sizes}.{axis}" if con.mix_mode_scale == "MULTIPLY" else value for axis, value in zip("xyz", given)]
            sizes = self.w.let("Vec", f"Vec({', '.join(said)})")
        self._put_axes(held, self._sized(turn, sizes).rows)
