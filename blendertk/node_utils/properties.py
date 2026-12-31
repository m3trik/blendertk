# !/usr/bin/python
# coding=utf-8
"""A custom property as its author described it (:class:`Properties`): what Blender keeps of one
beside its value, in plain words another app has too (``ptk.MaText.about``)."""

import json
import math
import re
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import pythontk as ptk

from blendertk.node_utils._node_utils import NodeUtils


class Properties:
    """Reads and sets a custom property with its limits, its default and its choices.

    Example:
        >>> Properties.give(obj, "space", 2, {"items": [(0, "world"), (2, "hip")]})
        'space'
        >>> Properties.about(obj, "space")["items"]
        [(0, 'world'), (2, 'hip')]
    """

    #: What Blender gives a number no one limited: this large, or larger, is no limit.
    ENDLESS = {int: 2**31 - 1, float: 1e37}
    #: The property subtypes that say three numbers are a color.
    COLORS = ("COLOR", "COLOR_GAMMA")
    #: What Maya says of one and Blender has no place for, each word with the mark of its holder that notes it.
    NOTED = {"keying": NodeUtils.MAYA_KEYING_PROP, "label": NodeUtils.MAYA_NICE_NAMES_PROP, "locked": NodeUtils.MAYA_LOCKED_PROP}

    #: ``ptk.MaClips.NODE``, restated so that an import stays light (it loads numpy); held to it by
    #: ``tests/test_restated_names.py``.
    ACTION_NODE = "timeEditorAnimSource"
    #: What each kind of thing that has properties is a node of in Maya, by its type there: an
    #: armature's data and its object are one. Of a kind that is none here nothing but a writer's
    #: own words is kept there.
    NODES = {
        "Object": "transform", "Armature": "transform", "PoseBone": "joint", "Bone": "joint", "Action": ACTION_NODE, "Collection": "objectSet",
        "Mesh": "mesh", "Curve": "nurbsCurve", "Camera": "camera", "Light": "light", "Lattice": "lattice", "Material": "standardSurface",
    }  # fmt: skip

    @classmethod
    def attr(cls, held: Any, name: str) -> str:
        """What another app has the property *name* of *held* as, a node there with names of its
        own (:attr:`NODES`, ``ptk.MaNodes.own_name``); one of those a landing carried stays it. Of
        several it would call alike the one so called here is, and each other has a ``_`` more."""
        own = cls._spelled(held, name)
        if own == name or name not in held.keys():
            return own
        names = list(held.keys())
        taken = {each for each in names if cls._spelled(held, each) == each}
        for each in names[: names.index(name) + 1]:
            if each not in taken:
                own = cls._spelled(held, each)
                while own in taken:
                    own += "_"
                taken.add(own)
        return own

    @classmethod
    def _spelled(cls, held: Any, name: str) -> str:
        """What another app would have the property *name* of *held* as, whatever else that holds."""
        if name in NodeUtils.given_properties([name]):
            return ptk.MaNodes.own_name(name, cls._kind(held), held.keys() if isinstance(held.get(name), str) else ())
        return ptk.UsdLayers.spelled(name)

    @classmethod
    def _kind(cls, held: Any) -> str:
        """The type of node another app has *held* as (:attr:`NODES`)."""
        return next((cls.NODES[of.__name__] for of in type(held).__mro__ if of.__name__ in cls.NODES), "")

    @classmethod
    def named(cls, held: Any, attr: str) -> Optional[str]:
        """The property of *held* another app has as *attr* (:meth:`attr`): the one of that
        name, else the first it calls so; ``None`` where it has none."""
        if attr in held.keys() and cls.attr(held, attr) == attr:
            return attr
        return next((name for name in held.keys() if cls.attr(held, name) == attr), None)

    @classmethod
    def ends(cls, held: Any, name: str) -> Tuple[float, float]:
        """What Blender holds the number *name* of *held* between, whatever plays it, keys, a driver
        or a layer: its hard ends (its soft ones only stop a drag), and nothing where it has none."""
        try:
            kept = held.id_properties_ui(name).as_dict()
        except (AttributeError, KeyError, TypeError):
            return -math.inf, math.inf
        endless = cls.ENDLESS[int if isinstance(kept.get("min"), int) else float]
        low, high = (kept.get(word) for word in ("min", "max"))
        return -math.inf if low is None or low <= -endless else float(low), math.inf if high is None or high >= endless else float(high)

    #: A custom property, by its data path from a data-block: of the pose bone it is on, its name,
    #: and of a vector which number.
    PATH = re.compile(r'^(pose\.bones\["(?:[^"\\]|\\.)*"\])?\["((?:[^"\\]|\\.)*)"\](?:\[\d+\])?$')

    @classmethod
    def slides(cls, block: Any, path: str) -> Optional[Tuple[float, float]]:
        """The ends (:meth:`ends`) of the custom property at the data *path* of *block*; ``None`` for
        any other property, and for one that has none."""
        said = cls.PATH.match(path)
        held = said and (block.path_resolve(said.group(1)) if said.group(1) else block)
        ends = cls.ends(held, re.sub(r"\\(.)", r"\1", said.group(2))) if said else ()
        return ends if any(map(math.isfinite, ends)) else None

    @classmethod
    def about(cls, held: Any, name: str) -> Dict[str, Any]:
        """What is said of the property *name* of *held* beside its value: ``label``, where
        another app cannot name it so or an artist calls it otherwise there (``NodeUtils.MAYA_NICE_NAMES_PROP``), ``default``, ``min``, ``max``, ``soft_min``,
        ``soft_max`` (an end it is played past by the one another app has: ``NodeUtils.MAYA_ENDS_PROP``), ``items`` (``[(number, word), ...]``), ``choices`` (what Blender holds of
        those beyond their words, :meth:`_rows`), ``color``, ``description``, ``keying``, where Maya keeps no keys on it (``NodeUtils.MAYA_KEYING_PROP``), and
        ``locked``, where it locks it (``NodeUtils.MAYA_LOCKED_PROP``). Only what is said."""
        said: Dict[str, Any] = {"label": name} if cls.attr(held, name) != name else {}
        for word, mark in cls.NOTED.items():
            noted = (held.get(mark) or {}).get(name)
            if noted:
                said.setdefault(word, noted)
        try:
            kept = held.id_properties_ui(name).as_dict()
        except (AttributeError, KeyError, TypeError):  # a text no one described, a link
            return said
        if kept.get("description"):
            said["description"] = kept["description"]
        value = held[name]
        if isinstance(value, str):
            return said
        endless = cls.ENDLESS[int if isinstance(value, int) else float]
        ends = {word: float(kept[word]) for word in ("min", "max", "soft_min", "soft_max") if abs(kept.get(word, endless)) < endless}
        for word, end in cls._past(held, name).items():
            stops = ends.get(f"soft_{word}")  # a person may have set another end since, or none
            if stops is not None:
                ends.setdefault(word, (min if word == "min" else max)(end, stops))
        said.update({word: end for word, end in ends.items() if word in ("min", "max") or end != ends.get(word[5:])})
        default = kept.get("default")
        listed = list(default) if hasattr(default, "__len__") and not isinstance(default, str) else [default]
        if any(isinstance(v, (int, float)) and v for v in listed):
            said["default"] = default if listed == [default] else [float(v) for v in listed]
        if kept.get("items"):
            said["items"] = [(int(item[4]), str(item[1] or item[0])) for item in kept["items"]]
            rows = [(*item[:4], int(item[4])) for item in kept["items"]]
            if rows != cls._rows(said["items"]):
                said["choices"] = json.dumps(rows, separators=(",", ":"))
        if kept.get("subtype") in cls.COLORS:
            said["color"] = True
        return said

    @staticmethod
    def _past(held: Any, name: str) -> Dict[str, float]:
        """The ends the property *name* of *held* is played past, by the word of each, as another
        app has them (:meth:`give`)."""
        noted = (held.get(NodeUtils.MAYA_ENDS_PROP) or {}).get(name) or {}
        return {word: float(end) for word, end in noted.items()}

    @staticmethod
    def _rows(items: Sequence[Tuple[int, str]], said: str = "") -> List[Tuple[str, str, str, int, int]]:
        """*items* (``[(number, word), ...]``) as Blender holds them: each known by its word, or
        where two share one, by its number too; or as *said* has it (``choices``, a JSON list of
        such rows) of that number and word, which Maya may have had to spell otherwise."""
        words = [str(word) for _number, word in items]
        rows = [(word if words.count(word) == 1 else f"{word} {number}", word, "", 0, int(number)) for (number, _word), word in zip(items, words)]
        held = {row[4]: tuple(row) for row in (json.loads(said) if said else ())}
        return [held[row[4]] if row[4] in held and row[1] in (held[row[4]][1], ptk.MaText.choice(held[row[4]][1])) else row for row in rows]

    @classmethod
    def carry(cls, held: Any, to: Any) -> None:
        """Give *to* each property a person or a tool gave *held*
        (``NodeUtils.given_properties``) that it has none of, as it is described there."""
        for name in sorted(NodeUtils.given_properties(held.keys()) - set(to.keys())):
            value = held[name]
            to[name] = value.to_dict() if hasattr(value, "to_dict") else value
            about = cls.about(held, name)
            if about:
                cls.give(to, name, to[name], {**about, "past": tuple(cls._past(held, name))})

    @classmethod
    def give(cls, held: Any, attr: str, value: Any, about: Optional[Mapping[str, Any]] = None) -> str:
        """Set the property another app has as *attr* of *held* to *value*, described as
        *about* says (:meth:`about`), under its own name where that one's is what another
        app makes of it. An end that what plays it goes past (``past``, the words of those:
        ``ptk.MaNodes.abouts``) holds nothing: a drag alone stops there, and it is noted as the
        end it is there. Returns the property's name."""
        about = dict(about or {})
        name = ptk.MaNodes.own_label(attr, str(about.get("label") or ""), cls._kind(held))
        held[name] = value
        whole = isinstance(value, int) and not isinstance(value, bool)
        number = int if whole else float
        kept: Dict[str, Any] = {}
        if not isinstance(value, (bool, str)):
            kept = {word: number(about[word]) for word in ("min", "max", "soft_min", "soft_max") if word in about}
        passed = {word: kept.pop(word) for word in about.get("past") or () if word in kept}
        kept.update({f"soft_{word}": kept.get(f"soft_{word}", end) for word, end in passed.items()})
        if about.get("default") is not None and not isinstance(value, str):
            rest = about["default"]
            kept["default"] = [number(v) for v in rest] if hasattr(rest, "__len__") else bool(rest) if isinstance(value, bool) else number(rest)
        if about.get("items") and whole:
            kept["items"] = cls._rows(about["items"], about.get("choices") or "")
        if about.get("color"):
            kept["subtype"] = "COLOR"
        if about.get("description"):
            kept["description"] = str(about["description"])
        if kept:
            held.id_properties_ui(name).update(**kept)
        notes: Dict[str, Any] = {mark: str(about[word]) for word, mark in cls.NOTED.items() if about.get(word) and about[word] != name}
        notes.update({NodeUtils.MAYA_ENDS_PROP: {word: float(end) for word, end in passed.items()}} if passed else {})
        for mark, note in notes.items():
            noted = held.get(mark)
            held[mark] = {**(noted.to_dict() if noted is not None else {}), name: note}
        return name
