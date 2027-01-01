# !/usr/bin/python
# coding=utf-8
"""A constraint's setting as a plug, in Blender, both ways: a limit's bound and what puts it in
force (``ptk.RigNode.LIMIT``), keyed, driven, and read by a driver.

A setting is read, driven and keyed where it stands. But a driver on a node's own channel, or on a
constraint of it, that reads a setting of that same node is a loop to Blender (both are the
node's *Transform*; a custom property is a thing of its own), which plays the frame before. There
the number is a property's beside it, called ``<constraint>.<setting>``, on its bone, or for an
object on the empty that holds its constraints' numbers (``RigGraphBuilder._own_stand``); what sets
the number sets that, the setting follows it, and both read it.

A limit that goes by a channel of the very node it limits is no such loop where its own driver reads
that as a *Transform Channel*, which Blender lets a node's drivers read of itself; any other way, it
reads the empty that plays the node's keys and its drivers (:meth:`_RigGraphSettingsInternal._inward_read`).

``import bpy`` is deferred into the call bodies.
"""

from __future__ import annotations

import math
import re
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

import pythontk as ptk

from blendertk.core_utils._core_utils import CoreUtils
from blendertk.core_utils.fcurves import Fcurves
from blendertk.rig_utils._rig_utils import RigUtils


class SettingPlugs:
    """Where Blender says a setting of a constraint, and what sets it."""

    @staticmethod
    def path(con: Any, setting: str) -> str:
        """The data path of *setting* of the constraint *con*, from the data-block that holds it."""
        return f"{con.path_from_id()}.{setting}"

    #: Bytes a Blender name holds.
    NAMED = 63

    @classmethod
    def beside(cls, con: Any, setting: str) -> str:
        """What the property is called that holds *setting* of *con* beside it: of a constraint's name
        that leaves the setting's no room, the end, which tells two of one name apart."""
        return f"{con.name.encode()[len(setting) + 1 - cls.NAMED :].decode(errors='ignore')}.{setting}"

    @classmethod
    def path_beside(cls, con: Any, setting: str) -> str:
        """The data path of that property, from what holds it."""
        from bpy.utils import escape_identifier

        return f'["{escape_identifier(cls.beside(con, setting))}"]'

    @staticmethod
    def alone(word: str) -> Tuple[str, Optional[int]]:
        """``(what the property is called, its part)`` that is the end *word* (``ptk.RigNode.LIMIT``) of its
        node's own limits where no constraint here holds that: the setting it is there, by its name
        (``ptk.MaNodes.limit_notes``), a bound one of three, a switch by itself (None)."""
        said = ptk.RigGraph.limit_of(word)
        name = next(name for name, held in ptk.MaEval.LIMITS.items() if held == said)
        axis = "xyz".index(said[0][-1])
        return (name, None) if said[2] else (name.replace(f"{'XYZ'[axis]}Limit", "Limit"), axis)

    #: A path to a constraint's setting: what holds the constraint, its name, the setting.
    _AT = re.compile(r'^(?:(pose\.bones\["(?:[^"\\]|\\.)*"\])\.)?constraints\["((?:[^"\\]|\\.)*)"\]\.(\w+)$')
    #: A path to a property that may hold one beside it (:meth:`beside`).
    _BESIDE = re.compile(r'^(pose\.bones\["(?:[^"\\]|\\.)*"\])?\["((?:[^"\\]|\\.)*)\.(\w+)"\]$')

    @classmethod
    def at(cls, block: Any, path: str) -> Optional[Tuple[Any, Any, str]]:
        """``(the object or the pose bone, its constraint, the setting)`` whose number the data
        *path* of *block* is: the setting's own, or the property's beside it. ``None`` for any other."""
        held, beside = cls._AT.match(path), cls._BESIDE.match(path)
        found = held or beside
        if found is None or getattr(block, "id_type", "") != "OBJECT":
            return None
        stem, name, setting = (word and word.replace('\\"', '"').replace("\\\\", "\\") if at else word for at, word in enumerate(found.groups()))
        try:
            owner = block.path_resolve(stem) if stem else block if held else block.get("of")
        except ValueError:
            return None
        among = getattr(owner, "constraints", {})
        con = among.get(name) if held else next((one for one in among if cls.beside(one, setting) == f"{name}.{setting}"), None)
        if con is None or not hasattr(con, setting) or beside and cls.held_at(owner, con, setting) != (block, path):
            return None
        return owner, con, setting

    @classmethod
    def held_at(cls, owner: Any, con: Any, setting: str) -> Tuple[Any, str]:
        """``(the data-block, the data path)`` that holds the number of *setting* of *owner*'s
        constraint *con*: its own, or the property's beside it that it follows."""
        block, path = owner.id_data, cls.path(con, setting)
        anim = block.animation_data
        led = anim.drivers.find(path) if anim is not None else None
        if led is not None and len(led.driver.variables) == 1:
            var = led.driver.variables[0]
            target = var.targets[0]
            if var.type == "SINGLE_PROP" and led.driver.expression == var.name and str(target.data_path).endswith(cls.path_beside(con, setting)):
                return target.id, str(target.data_path)
        return block, path

    @classmethod
    def follows(cls, block: Any, path: str) -> bool:
        """Whether the data *path* of *block* is a constraint's setting that a property beside it leads."""
        found = cls.at(block, path) if "constraints[" in path else None
        return found is not None and cls.held_at(*found) != (block, path)

    @classmethod
    def keys(cls, owner: Any, con: Any, setting: str) -> Optional["ptk.KeyCurve"]:
        """The keys a person set *setting* of *owner*'s constraint *con* with; ``None`` where none do."""
        block, path = cls.held_at(owner, con, setting)
        return next(iter(Fcurves.get_key_curves([fc for fc in Fcurves.get_fcurves(block) if fc.data_path == path])), None)

    @classmethod
    def lift(cls, block: Any, places: Iterable[Tuple[str, Optional[int]]]) -> Dict[Tuple[str, int], Any]:
        """Take the drivers of *block* off each of *places*, ``(a data path, which part of it)``, which is about to
        be made anew: a constraint that goes takes its drivers along. Returns them by where they were (:meth:`move`)."""
        places, anim = {(path, part or 0) for path, part in places}, block.animation_data
        found = {(fc.data_path, fc.array_index): fc for fc in (anim.drivers if anim is not None and places else ()) if (fc.data_path, fc.array_index) in places}
        for at, fc in enumerate(found.values()):
            fc.data_path, fc.array_index = f'["lifted {at}"]', 0
        return found

    @classmethod
    def move(cls, block: Any, moves: Sequence[Tuple[Sequence[Any], Sequence[Any]]], curves: Iterable[Any], lifted: Optional[Dict[Tuple[str, int], Any]] = None) -> None:
        """Have what plays a setting of *block*, and each driver that reads it, go on where that is by now.

        Parameters:
            moves: ``(where it was, where it is)`` of each: ``(its data path, which part of it, a factor, a shift)``,
                what is held there of its number by the two. One that is two by now is read at the first.
            curves: The keys that may play it.
            lifted: Its drivers, where they are off it already (:meth:`lift`).
        """
        import bpy

        lifted = cls.lift(block, [was[:2] for was, _now in moves]) if lifted is None else lifted
        to: Dict[Tuple[str, Optional[int]], Dict[Tuple[str, Optional[int]], Tuple[float, float]]] = {}
        for (path, part, scale, shift), (now, at, times, plus) in moves:
            to.setdefault((path, part), {}).setdefault((now, at), (times / scale, plus - shift * times / scale))
        played = {(path, part or 0): list(now.items()) for (path, part), now in to.items()}
        playing = [(fc, played[fc.data_path, fc.array_index]) for fc in curves if (fc.data_path, fc.array_index) in played]
        for at, fc in lifted.items():
            playing += [(fc if not turn else block.animation_data.drivers.from_existing(src_driver=fc), [now]) for turn, now in enumerate(played.get(at, ()))]
        for fc, (((path, part), unit), *_more) in playing:
            fc.data_path, fc.array_index = path, part or 0
            if unit == (1.0, 0.0):
                continue
            if fc.driver is None:
                Fcurves.map_values(fc, *unit)
            else:
                fc.driver.expression = cls.through(fc.driver, {}, unit)
        said = lambda path, part: path if part is None else f"{path}[{part}]"  # noqa: E731
        read = {said(*was): (said(*now), unit) for was, places in to.items() for now, unit in [next(iter(places.items()))] if (now, unit) != (was, (1.0, 0.0))}
        users = {block, *bpy.data.user_map(subset=[block])[block]} if read else ()
        for user in (held for user in users for held in (user, getattr(user, "node_tree", None))):
            anim = getattr(user, "animation_data", None)
            for driver in [fc.driver for fc in anim.drivers] if anim is not None else ():
                units = {}
                for var in driver.variables:
                    at = str(var.targets[0].data_path) if var.type == "SINGLE_PROP" and var.targets[0].id == block else None
                    if at in read:
                        var.targets[0].data_path, units[var.name] = read[at]
                if any(unit != (1.0, 0.0) for unit in units.values()):
                    driver.expression = cls.through(driver, units)

    @staticmethod
    def through(driver: Any, reads: Mapping[str, Tuple[float, float]], gives: Tuple[float, float] = (1.0, 0.0)) -> str:
        """The expression of *driver* where each of its variables of *reads* holds what it did times the one plus
        the other, and what it sets takes what it gave so (*gives*)."""
        said = ptk.RigExpr.from_python(driver.expression, [var.name for var in driver.variables])
        if said is not None:
            return ptk.RigExpr.to_python(ptk.RigExpr.through(said, reads, gives))
        text = ptk.RigExpr.inlined(driver.expression, {name: f"(({name} - {offset!r}) / {scale!r})" for name, (scale, offset) in reads.items()})
        return text if gives == (1.0, 0.0) else f"({text}) * {gives[0]!r} + {gives[1]!r}"

    @classmethod
    def limits_play(cls, owner: Any) -> Dict[Tuple[str, int], Dict[Tuple[int, bool], Tuple[float, Any]]]:
        """``{(path, index): {(end, whether it is its switch): (what it holds now, its keys)}}`` of what
        plays of the limits of *owner*'s own channels, as those have it (``RigUtils.limits_of``), no keys (None)
        where a driver sets it, and the bound each switch that plays puts in force, which may stand still (``()``)."""
        out: Dict[Tuple[str, int], Dict[Tuple[int, bool], Tuple[float, Any]]] = {}
        for con in owner.constraints:
            for setting in sorted(RigUtils.settings_that_move(con) & RigUtils.BOUNDS):
                for path, index, end, switch in RigUtils.limit_ends(owner, con, setting):
                    _con, _setting, times, plus = RigUtils.limit_setting(owner, path, index, end, switch)
                    keys = cls.keys(owner, con, setting)
                    keys = keys and keys.with_values_mapped(1.0 / times, -plus / times)
                    ends = out.setdefault((path, index), {})
                    ends[end, switch] = (float(getattr(con, setting)) - plus) / times, keys
                    if switch:
                        _con, bound, times, plus = RigUtils.limit_setting(owner, path, index, end)
                        ends.setdefault((end, False), ((float(getattr(con, bound)) - plus) / times, ()))
        return out

    @classmethod
    def numbers_read(cls, objects: Iterable[Any]) -> List[Tuple[Any, str]]:
        """``[(the data-block, the data path)]`` of each number of a constraint (:meth:`is_number`)
        that a driver of *objects*, of what they draw or of what that wears reads, one that works
        out a number of another among them."""
        found: Dict[Tuple[Any, str], None] = {}
        seen: Set[Any] = set()
        for obj in objects:
            worn = (getattr(slot.material, "node_tree", None) for slot in getattr(obj, "material_slots", ()))
            for block in (obj, obj.data, getattr(obj.data, "shape_keys", None), *worn):
                anim = getattr(block, "animation_data", None)
                if anim is None or not len(anim.drivers) or block in seen:
                    continue
                seen.add(block)
                for var in (var for fc in anim.drivers if not fc.mute for var in fc.driver.variables if var.type == "SINGLE_PROP"):
                    path = str(var.targets[0].data_path)
                    held = cls._AT.match(path) and var.targets[0].id is not None and cls.at(var.targets[0].id, path)
                    if held and cls.is_number(*held[1:]):
                        found[var.targets[0].id, path] = None
        return list(found)

    @staticmethod
    def is_number(con: Any, setting: str) -> bool:
        """Whether *setting* of *con* is one number: how strongly it acts, a length, a switch of one
        of its axes; not whether it works at all (its ``mute``), which its strength is told by."""
        prop = con.bl_rna.properties.get(setting)
        return prop is not None and prop.type in ("FLOAT", "INT", "BOOLEAN") and not prop.is_array and not prop.is_readonly and setting not in ("mute", "enabled", "active", "show_expanded")

    @staticmethod
    def read(scale: float, offset: float) -> str:
        """How a driver reads by a variable what a setting holds *scale* times and *offset* more."""
        if abs(scale - math.radians(1.0)) < 1e-12 and not offset:
            return "degrees({})"
        said = "({} - %r)" % offset if offset else "{}"
        return said if scale == 1.0 else "(%s / %r)" % (said, scale)

    @classmethod
    def within(cls, var: Any, owner: Any, path: str, index: int, variables: Iterable[Any]) -> str:
        """How a driver reads by its variable *var* the *path* channel *index* of *owner* as that
        one's limits leave it (``RigUtils.within``), over *variables*, all it reads, by which
        it reads each end that plays."""
        said = {}
        for other in variables:
            target = other.targets[0]
            if other.type == "SINGLE_PROP" and getattr(target, "id", None) is not None:
                said[target.id, str(target.data_path)] = other.name

        def called(end: int, switch: bool) -> str:
            con, setting, *unit = RigUtils.limit_setting(owner, path, index, end, switch)
            return cls.read(*unit).format(said.get(cls.held_at(owner, con, setting), "unread"))

        return RigUtils.within(owner, path, index, called).format(var.name)


class _RigGraphSettingsInternal:
    """What a ``RigGraphBuilder`` does with the settings of the constraints a landed node came with."""

    def _settings_none(self) -> None:
        """No build, so no node read where it stands."""
        #: ``{(an object, a bone of it or ""): its node}`` of each whose limits something that sets that
        #: same node goes by (:meth:`_come_back`).
        self._looped: Dict[Tuple[Any, str], str] = {}
        #: ``{(a record, a channel it reads, as its plug)}`` of each that a limit of the very node that is
        #: a channel of goes by, however many between.
        self._inward: Set[Tuple[str, str]] = set()
        #: The channels a record drives, by their plugs.
        self._led_plugs: Set[str] = set()
        #: ``{(an object, a bone of it or ""): those of them that are of its limits}``.
        self._led_limits: Dict[Tuple[Any, str], List[str]] = {}

    def _come_back(self, rig: Any, records: Sequence[Any]) -> Dict[Tuple[Any, str], str]:
        """The nodes of *rig* whose limits, or a channel of theirs within limits that play, one of
        *records* reads that sets the same node, however many between; and, in :attr:`_inward`, what
        a limit of its own node goes by."""
        holders = {node.id: self._limited_owner(node.id) for node in rig.nodes if node.kind not in ptk.RigNode.NOWHERE}
        driven = {node_id for record in records if isinstance(record.target, str) for node_id, channel in [ptk.RigGraph.split_plug(record.target)] if ptk.RigGraph.limit_of(channel)}
        plays = {node_id for node_id, owner in holders.items() if owner is not None and (node_id in driven or self._limits_play(owner))}
        readers = self._readers(records)
        self._led_plugs, self._led_limits = {record.target for record in records if isinstance(record.target, str)}, {}
        for plug in sorted(self._led_plugs):
            node_id, channel = ptk.RigGraph.split_plug(plug)
            if ptk.RigGraph.limit_of(channel) and holders.get(node_id) is not None:
                self._led_limits.setdefault(self._owner_key(holders[node_id]), []).append(plug)
        out: Dict[Tuple[Any, str], str] = {}
        for record in records:
            for plug in self._plugs_read(record):
                node_id, channel = ptk.RigGraph.split_plug(plug)
                owner = holders.get(node_id)
                if owner is None or not (ptk.RigGraph.limit_of(channel) or node_id in plays and ptk.RigGraph.on_axes(channel)):
                    continue
                led, above = self._led_to(record, readers), self._way_up(node_id)
                if ptk.RigGraph.on_axes(channel) and any(ptk.RigGraph.limit_of(own) and held in above for held, own in led):
                    self._inward.add((record.id, plug))
                elif not above.isdisjoint(held for held, _own in led):
                    out[self._owner_key(owner)] = node_id
        return out

    @staticmethod
    def _readers(records: Iterable[Any]) -> Dict[str, List[Any]]:
        """``{a part of the graph: those of *records* that read it}``."""
        readers: Dict[str, List[Any]] = {}
        for record in records:
            for part in record.read_parts():
                readers.setdefault(part, []).append(record)
        return readers

    @staticmethod
    def _way_up(node_id: str) -> Set[str]:
        """The node *node_id* and all it hangs under: Blender has a setting of a node follow from
        where each of those stands."""
        out = set()
        while node_id:
            out.add(node_id)
            node_id = ptk.RigGraph.parent_of(node_id)
        return out

    @staticmethod
    def _led_to(record: Any, readers: Dict[str, List[Any]]) -> Set[Tuple[str, str]]:
        """``{(a node, what of it)}`` of what *record* sets, and all that is set by what goes by it
        (*readers*, by what each reads)."""
        going, seen, out = [record], {record.id}, set()
        while going:
            for part in going.pop().driven_parts():
                out.add(ptk.RigGraph.split_plug(part))
                fresh = [other for other in readers.get(part, ()) if other.id not in seen]
                seen.update(other.id for other in fresh)
                going += fresh
        return out

    @staticmethod
    def _plugs_read(record: Any) -> Iterable[str]:
        yield from (source["plug"] for source in record.sources if isinstance(source.get("plug"), str))
        yield from (plug for _path, plug in record.plug_paths())

    def _limited_owner(self, node_id: str) -> Any:
        """The object, or the pose bone, that is the node *node_id* here, where limits hold it."""
        obj, bone = self._own_object(node_id), None
        if obj is None:
            bone = self._bone(node_id)
        owner = obj if obj is not None else bone[0].pose.bones[bone[1]] if bone is not None else None
        return owner if owner is not None and any(con.type in RigUtils.LIMITS.values() for con in owner.constraints) else None

    @staticmethod
    def _limits_play(owner: Any) -> bool:
        return any(con.type in RigUtils.LIMITS.values() and RigUtils.settings_that_move(con) for con in owner.constraints)

    @staticmethod
    def _owner_key(owner: Any) -> Tuple[Any, str]:
        """*owner*, an object or a pose bone, as what outlives a change of its armature."""
        return owner.id_data, owner.name if getattr(owner, "bone", None) is not None else ""

    # ---------------------------------------------------------- a constraint's own number
    def _hold_own(self, holder: Any, node_id: str, name: str) -> None:
        """Have the property *name* of *holder* hold, where it is a number of a constraint's own
        beside the node *node_id* (``_homes_of``) and no record sets that, what the graph states of
        it (``RigGraph.held``): its keys, held by each record that asks for it, or itself."""
        plug = next((plug for plug, at in self._homes.items() if at == (node_id, name)), None)
        held = None if plug is None else self._rig.held(plug)
        if held is None:
            return
        block, path = holder.id_data, f'{"" if holder == holder.id_data else holder.path_from_id()}["{name}"]'
        keyed = next((fc for fc in Fcurves.get_fcurves(block) if fc.data_path == path), None)
        if keyed is not None:
            if self._held_elsewhere("action", keyed.id_data):
                self._share(keyed.id_data, "action", block)
            self._share(keyed, "curve", block)
        elif ptk.RigGraph.is_keyed(held):
            self._key(block, path, held)
        else:
            holder[name] = float(held)

    def _give_back(self, built: Iterable[str]) -> None:
        """Give each number of a constraint's own that the graph states (``RigGraph.held``), and that
        one setting is, in whatever unit (:meth:`_follows_one`), back to that setting, its keys
        with it, and have the drivers that read the number read that: a person finds it where
        they set it. One whose readers come back to the node it is of stays a property's (this
        module's reason)."""
        stated = {plug: (*at, held) for plug, at, held in ((plug, at, self._rig.held(plug)) for plug, at in self._homes.items()) if held is not None}
        if not stated:
            return
        records = [self._rig.record(record_id) for record_id in built]
        readers, asked = self._readers(records), {}
        for block in dict.fromkeys(self._drivers):
            anim = getattr(self._alive(block), "animation_data", None)
            for fc in anim.drivers if anim is not None else ():
                for var in fc.driver.variables:
                    if var.type == "SINGLE_PROP" and var.targets[0].id is not None:
                        asked.setdefault((var.targets[0].id, str(var.targets[0].data_path)), []).append((block, fc, var))
        for plug, (node_id, name, held) in stated.items():
            bone, stand = self._bone(node_id), self._alive(self._stand_ins.get(node_id))
            block, path = (stand, f'["{name}"]') if bone is None else (bone[0], f'pose.bones["{bone[1]}"]["{name}"]')
            read = asked.get((block, path), [])
            led = [(there, fc, unit, SettingPlugs.at(there, fc.data_path)) for there, fc, var in read for unit in [self._follows_one(fc, var)] if unit]
            led = [each for each in led if each[3]]
            if len(led) > 1:  # another node's may follow it too: its own is the one it is of
                holder = self._own_object(node_id) if bone is None else bone[0].pose.bones[bone[1]]
                led = [each for each in led if each[3][0] == holder]
            if len(led) != 1:
                continue
            ((there, fc, (share, *unit), (_owner, con, setting)),) = led
            own = next((record_id for record_id, made in self._created.items() if any(edit.made == fc for edit in made)), None)
            back = [record for record in records if record.id != own and plug in self._plugs_read(record)]
            if any(curve != fc and any(edit.made == curve for edit in self._created.get(own, ())) for _there, curve, _var in read):
                continue  # its own node goes by it in another way too
            above = self._way_up(node_id)
            if any(held in above for record in back for held, _own in self._led_to(record, readers)):
                continue
            others, to = [(curve.driver, var) for _there, curve, var in read if curve != fc], fc.data_path
            if unit != [1.0, 0.0]:
                held = {"keys": ptk.KeyCurve.from_dict(held["keys"]).with_values_mapped(*unit).to_dict()} if ptk.RigGraph.is_keyed(held) else held * unit[0] + unit[1]
            told = [(driver, SettingPlugs.through(driver, {var.name: tuple(unit) for by, var in others if by == driver}) if unit != [1.0, 0.0] else driver.expression) for driver in dict.fromkeys(driver for driver, _var in others)]
            if self._goes_past(held, con, setting, share) or any(len(text) > self._EXPR_MAX for _driver, text in told):
                continue
            there.animation_data.drivers.remove(fc)
            if ptk.RigGraph.is_keyed(held):
                self._key(there, to, held)
            else:
                setattr(con, setting, type(getattr(con, setting))(held))
            for _driver, var in others:
                var.targets[0].id, var.targets[0].data_path = there, to
            for driver, text in told:
                driver.expression = text
            for curve in [curve for curve in Fcurves.get_fcurves(block) if curve.data_path == path]:
                CoreUtils.bag_of(block).fcurves.remove(curve)
            del (block if bone is None else block.pose.bones[bone[1]])[name]
            if bone is None and not {*stand.keys()} - {"rig_graph", self.OF}:
                self._drop_stand(node_id, stand)

    @staticmethod
    def _follows_one(fc: Any, var: Any) -> Optional[Tuple[bool, float, float]]:
        """``(whether it is held from none to all, a scale, an offset)`` by which what the driver
        *fc* sets is the number its variable *var* reads; ``None`` where it is more than that."""
        said = ptk.RigExpr.from_python(fc.driver.expression, [var.name]) if len(fc.driver.variables) == 1 else None
        free = said and ptk.RigExpr.unheld(said)
        by = free and ptk.RigExpr.affine(free)
        return (free != said, *by[1:]) if by and by[0] == var.name else None

    @staticmethod
    def _goes_past(held: Any, con: Any, setting: str, share: bool = False) -> bool:
        """Whether the number *held*, keyed or still, goes past what *setting* of *con* holds: a
        *share*, as an influence is, none to all."""
        prop, keyed = con.bl_rna.properties[setting], ptk.RigGraph.is_keyed(held)
        if share or setting == "influence":
            return RigUtils.goes_past("held", {}, {"held": ptk.KeyCurve.from_dict(held["keys"])}) if keyed else not 0.0 <= held <= 1.0
        said = [key.value for key in ptk.KeyCurve.from_dict(held["keys"]).keys] if keyed else [held]
        least, most = (0, 1) if prop.type == "BOOLEAN" else (prop.hard_min, prop.hard_max)
        return not all(least <= value <= most for value in said)

    def _drop_stand(self, node_id: str, stand: Any) -> None:
        """Drop the empty *stand* of the node *node_id*, which holds nothing any more."""
        import bpy

        action = getattr(stand.animation_data, "action", None)
        self._drivers = [held for held in self._drivers if held is not stand]
        del self._stand_ins[node_id]
        bpy.data.objects.remove(stand, do_unlink=True)
        if action is not None and not action.users:
            bpy.data.actions.remove(action)
        RigUtils.clear_helper_collection()

    # ---------------------------------------------------------- a limit's
    def _limit_at(self, plug: str, node_id: str, channel: str) -> Optional[Tuple[Any, Any, str, float, float]]:
        """``(the object or the pose bone, its constraint, the setting, a scale, an offset)`` that is
        the *plug* ``limit.<...>`` of the node *node_id* here, its number the setting's by the
        two; no constraint, and the property's path, where none holds that end (``SettingPlugs.alone``);
        ``None`` for any other *channel*."""
        said = ptk.RigGraph.limit_of(channel)
        if said is None:
            return None
        own, end, switch = said
        holder, path, index, factor, rest = self._channel_target(f"{node_id}.{own}")
        stem, _dot, name = path.rpartition(".")
        owner = holder.path_resolve(stem) if stem else holder
        found = RigUtils.limit_setting(owner, name, index, end if factor > 0.0 else 1 - end, switch, due=True)
        if found is None:
            alone, at = SettingPlugs.alone(channel)
            if alone not in owner.keys():
                raise ptk.RigRefusal(f"{plug}: no limit of {owner.name} holds it")
            return owner, None, f'["{alone}"]{"" if at is None else f"[{at}]"}', 1.0, 0.0
        con, setting, times, plus = found
        if switch:
            return owner, con, setting, 1.0, 0.0
        times *= factor * (math.radians(1.0) if name == "rotation_euler" else 1.0)
        return owner, con, setting, times, plus - rest * times

    def _limit_place(self, plug: str, node_id: str, channel: str) -> Optional[Tuple[Any, List[Tuple[str, Optional[int], float, float]]]]:
        """Where the *plug* of a limit (:meth:`_limit_at`) is driven, as :meth:`_past` says it."""
        held = self._limit_at(plug, node_id, channel)
        if held is None:
            return None
        block, path = self._setting_place(*held[:3])
        path, part = (path[:-3], int(path[-2])) if held[1] is None and path[-2].isdigit() else (path, None)
        return block, [(path, part, *held[3:])]

    def _limits_read(self, fc: Any, name: str, owner: Any, path: str, index: int) -> str:
        """How the driver *fc* reads by its variable *name* the *path* channel *index* of *owner* as
        its limits leave it (``RigUtils.within``), each end that plays, or that a record is to drive yet, by a
        variable of its own."""
        led = [self._limit_at(plug, *ptk.RigGraph.split_plug(plug))[1:3] for plug in self._led_limits.get(self._owner_key(owner), ())]

        def called(end: int, switch: bool) -> str:
            con, setting, *unit = RigUtils.limit_setting(owner, path, index, end, switch, due=True)
            said = f"{name}_{ptk.RigNode.ENDS[end]}{'_on' if switch else ''}"
            return self._setting_var(fc, said, owner, con, setting, *unit).get(said, "{}").format(said)

        return RigUtils.within(owner, path, index, called, led)

    def _channel_read(self, fc: Any, name: str, node_id: str, channel: str, owner: Any, path: str, index: int) -> str:
        """Bind the variable *name* of the driver *fc* to the *channel* of the node *node_id*, the *path*
        channel *index* of *owner*, its own; returns how that is read, as its limits leave it."""
        if (self._current, f"{node_id}.{channel}") in self._inward:
            return self._inward_read(fc, name, node_id, channel, owner, path, index)
        stem = "" if owner == owner.id_data else f"{owner.path_from_id()}."
        RigUtils.add_prop_var(fc, name, owner.id_data, f"{stem}{path}[{index}]")
        return self._limits_read(fc, name, owner, path, index)

    def _inward_read(self, fc: Any, name: str, node_id: str, channel: str, owner: Any, path: str, index: int) -> str:
        """As :meth:`_channel_read`, for a limit of that very node, which goes by the channel as it is
        set, past any limit of that (measured in Maya 2025). The driver of a setting of the node's
        own constraint reads a place, or a turn that tells its angles, as a *Transform Channel* of itself, a hand's move
        with it; what a driver sets, or another node stands between, is an object's to read
        off the empty that plays its keys and its drivers (:meth:`_play_own`).

        Raises:
            RigRefusal: It is a bone's own keys, which no empty can play."""
        block, bone = owner.id_data, "" if owner == owner.id_data else owner.name
        stem = f"{owner.path_from_id()}." if bone else ""
        own, kind = fc.id_data == block and fc.data_path.startswith(f"{stem}constraints["), {"location": "LOC", "rotation_euler": "ROT"}.get(path)
        led, upright = f"{node_id}.{channel}" in self._led_plugs, self._none(RigUtils.own_signs(owner)) and (bone or not any(owner.delta_rotation_euler))
        if own and not led and (kind == "LOC" or kind == "ROT" and upright and self._tells_turn(owner, node_id, False)):
            RigUtils.add_transform_var(fc, name, block, f"{kind}_{'XYZ'[index]}", "TRANSFORM_SPACE").targets[0].bone_target = bone
            apart = 0.0 if bone or kind == "ROT" else float(owner.delta_location[index])
            return "({} - %r)" % apart if apart else "{}"
        if bone and not led:
            raise ptk.RigRefusal(f"{node_id}: a limit goes by its own {channel}, which Blender lets no bone read of itself this way")
        RigUtils.add_prop_var(fc, name, self._play_own(node_id, owner, path), f"{path}[{index}]")
        return "{}"

    # ---------------------------------------------------------- any setting
    def _setting_var(self, fc: Any, name: str, owner: Any, con: Any, setting: str, scale: float = 1.0, offset: float = 0.0) -> Dict[str, str]:
        """Bind variable *name* of the driver *fc* to *setting* of *owner*'s constraint *con*, which
        holds a number times *scale* plus *offset*; returns how it is read, as :meth:`_bind_var` does."""
        RigUtils.add_prop_var(fc, name, *self._setting_place(owner, con, setting))
        read = SettingPlugs.read(scale, offset)
        return {name: read} if read != "{}" else {}

    def _setting_place(self, owner: Any, con: Any, setting: str) -> Tuple[Any, str]:
        """``(the data-block, the data path)`` *setting* of *owner*'s constraint *con* is set and
        read at: its own, or the property beside it where a driver of the same node reads it
        (:attr:`_looped`)."""
        block, node_id = owner.id_data, self._looped.get(self._owner_key(owner))
        if con is None:
            return block, f'{"" if owner == block else owner.path_from_id()}{setting}'
        return (block, SettingPlugs.path(con, setting)) if node_id is None else self._setting_beside(node_id, owner, con, setting)

    def _setting_beside(self, node_id: str, owner: Any, con: Any, setting: str) -> Tuple[Any, str]:
        """The property that holds *setting* of *owner*'s constraint *con* beside it, the setting
        driven by it as it is and its keys moved onto it."""
        block, at, name = owner.id_data, SettingPlugs.path(con, setting), SettingPlugs.beside(con, setting)
        holder = owner if block != owner else self._own_stand(node_id)
        path = f'{holder.path_from_id() if block != owner else ""}{SettingPlugs.path_beside(con, setting)}'
        made = name not in holder.keys()
        self._ensure_prop(holder, name)
        if made:
            holder[name] = getattr(con, setting)
            keyed = next((fc for fc in Fcurves.get_fcurves(block) if fc.data_path == at), None)
            if keyed is not None:
                keys = Fcurves.get_key_curves([keyed])[0].to_dict()
                self._unkey(block, at, -1)
                self._key(holder.id_data, path, {"keys": keys})
            self._scalar_driver(block, at, None, "a", [{"role": "a", "at": (holder.id_data, path)}])
        return holder.id_data, path
