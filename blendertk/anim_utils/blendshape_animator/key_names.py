# !/usr/bin/python
# coding=utf-8
"""Which key of a base mesh its scene means by a name (:class:`KeyNames`): Blender's half of
the Blendshape Animator tells a morph by the name of its shape key, which takes no custom
property and which a person may change, or give to another key."""

import functools
import json
from collections import Counter
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

import pythontk as ptk

from blendertk.anim_utils.blendshape_animator.correctives import Correctives
from blendertk.node_utils._node_utils import NodeUtils
from blendertk.node_utils.held_blocks import HeldBlocks


class KeyNames:
    """The names of *base*'s keys, those its notes and its tweens have, and which key each is.

    What Blender itself keeps through a rename decides first: the key a corrective's driver
    reads. Then a shape, that of the mesh a key was made from. The name alone decides last.

    **A tween is certain while the key it is taken for has the shape that it was made of**
    (:attr:`KEY_TAG`), for a name can be given to another key, a shape cannot. Of any other
    it is a guess that a person settles (:meth:`is_guess`).

    The scene is read once, as this is made: one is for one pass, over a face of hundreds of
    keys too, and another is made once a key was added, deleted or renamed (:meth:`reads`).

    Parameters:
        host: The :class:`~.blendshape_host.BlenderBlendshapeHost` that reads the scene.
        base: The base mesh's object.

    Attributes:
        correctives: Its correctives, but those that are ``left`` as they are.
        masters: The keys that can be a morph: not the reference key, whatever it is called,
            and no corrective.
        notes: The name the mesh each key was made from has now, by the one the key had then.
        unclaimed: The names of the meshes a key was made from, where a key made from another
            has the name that one had.
    """

    #: What the base remembers of its setups: the key made last and the mesh it was made
    #: from, and that of every key (JSON, ``{key: mesh}``). Saved in scenes.
    KEY_PROP = "blendshape_animator_key"
    TARGET_PROP = "blendshape_animator_target"
    TARGETS_PROP = "blendshape_animator_targets"
    #: And what no key's name can say, :attr:`unclaimed`: a link to each mesh, by its place
    #: (:meth:`NodeUtils.linked`), for a person may rename it and call another so. Saved in
    #: scenes.
    UNCLAIMED_PROP = "blendshape_animator_unclaimed"
    #: And which mesh each name in those notes means, whatever it is called by now: the key it
    #: is held under (JSON, ``{mesh: key}``, :class:`HeldBlocks`), and that of the shape keys it is
    #: on, under ``""``. On those, for what is on the base goes into a GLB, an FBX and a USD file
    #: (measured in 5.1). Saved in scenes.
    HELD_PROP = "blendshape_animator_held"

    #: The tag that links a tween to its base, which no rename touches.
    LINK_TAG = "baseObject"
    #: The tag of a tween whose key is a guess: the name it had. Saved in scenes, till a
    #: person who sees that the guess is right, or puts it right, deletes it.
    GUESS_TAG = "keyBlockGuessedFrom"
    #: The tag of a tween that says which shape in the morph is its own from before: the mark
    #: (:meth:`Correctives.mark`) of the one it was applied as, or was made from. It may take
    #: that one's place; any other shape there is another's. Saved in scenes.
    MADE_TAG = "appliedShape"
    #: The tag of a tween that says which key it is of: the mark of the shape that one had when
    #: the tween was made, or last was known to be its. A guess has none, and one that is
    #: linked with neither is a person's word: they deleted the tag of the guess, or wrote the
    #: link. Saved in scenes.
    KEY_TAG = "keyBlockShape"

    def __init__(self, host: Any, base: Any):
        self._host, self._base = host, base
        self.key_id = getattr(base.data, "shape_keys", None)
        noted = self.notes_of(base)
        told = json.loads(self.key_id.get(self.HELD_PROP) or "{}") if self.key_id else {}
        blocks = HeldBlocks.by_key(self.key_id, told.pop("", None)) if told else {}
        now = {mesh: host.name(blocks.get(key)) for mesh, key in told.items()}
        self._held = {name: told[mesh] for mesh, name in now.items() if name}
        # a name whose mesh is gone tells nothing once another held one is called so
        self.notes = {
            key: now.get(mesh) or mesh for key, mesh in noted.items() if now.get(mesh) or mesh not in self._held
        }
        held = base.get(self.UNCLAIMED_PROP)
        _many, links = NodeUtils.linked(held) or (True, {})
        self.unclaimed: List[str] = list(filter(None, map(host.name, links.values())))
        deleted = held is not None and (not links or len(self.unclaimed) < len(links))
        correctives = Correctives.read(self.key_id, self.notes)
        self.correctives = [one for one in correctives if not one.left]
        last, all_notes = base.get(self.KEY_PROP), json.loads(base.get(self.TARGETS_PROP) or "{}")
        # an older version writes the one note alone, of a key it made since
        again = last in all_notes and all_notes[last] != noted[last]
        # so it is in a file from before that was held, and on a base that came from another
        loose = set(self.notes.values()) - self._held.keys()
        unheld = loose and self.key_id and base.data.is_editable and not base.data.override_library
        unheld = unheld and any(map(host.name, self._own(loose)))
        #: An older version noted the key made last alone, and so does not tell one that it
        #: makes under a name that another had.
        self._older = not base.get(self.TARGETS_PROP)
        #: Whether the notes say less than :meth:`write` does.
        self._stale = bool(again or deleted or unheld or (self.notes and self._older))
        blocks = self.key_id.key_blocks if self.key_id else ()
        self._names = [block.name for block in blocks]
        others = {one.block.name for one in correctives}
        if blocks:
            others.add(self.key_id.reference_key.name)
        self.masters = [block.name for block in blocks if block.name not in others]
        self._called: Dict[Optional[str], Optional[str]] = {}
        self._marks: Dict[str, str] = {}
        self._parts: Dict[str, Any] = {}
        self._moved: Dict[str, Any] = {}
        self._found: Dict[str, Any] = {}

    @classmethod
    def notes_of(cls, base: Any) -> Dict[str, str]:
        """:attr:`notes`. A base from before every key's was written has the last one's
        alone."""
        notes = json.loads(base.get(cls.TARGETS_PROP) or "{}")
        last = base.get(cls.KEY_PROP)
        if last:
            notes[last] = base.get(cls.TARGET_PROP) or notes.get(last)
        return notes

    @staticmethod
    def _own(names: Iterable[str]) -> List[Any]:
        """The file's own objects of those *names*, in one pass for however many are gone. A
        linked one goes by its name: a hold on it would keep its library in the file."""
        import bpy

        names = set(names)
        return [obj for obj in bpy.data.objects if obj.name in names and not obj.library]

    def reads(self, base: Any) -> bool:
        """Whether *base* has the very keys that were read, by the names they had then."""
        key_id = base.data.shape_keys
        same = base == self._base and key_id is not None and key_id == self.key_id
        return same and key_id.key_blocks.keys() == self._names

    def write(self, made_from: Dict[str, str], last: Optional[str]) -> None:
        """Note on the base what its keys are *made_from*, and which was made *last*."""
        made_from = self._in_order(made_from)
        unclaimed = {
            str(i): self._host.find(mesh) for i, mesh in enumerate(self.unclaimed_by(made_from))
        }
        mesh = self.notes.get(self._base.get(self.KEY_PROP))
        last = last or self._base.get(self.KEY_PROP)
        if last not in self.masters:  # gone: an older version loads the one its mesh is of
            same = [key for key in self.masters if mesh and made_from.get(key) == mesh]
            last = same[0] if same else last if last in made_from else None
        for name, note in (
            (self.KEY_PROP, last),
            (self.TARGET_PROP, made_from.get(last)),
            (self.TARGETS_PROP, json.dumps(made_from)),
            (self.UNCLAIMED_PROP, unclaimed or None),
        ):
            if note is not None:
                self._base[name] = note
            elif name in self._base:
                del self._base[name]
        if self.key_id:
            found = {obj.name: obj for obj in self._own(made_from.values()) if self._host.name(obj)}
            if found:
                found[""] = self.key_id
            keys = {block: key for key, block in HeldBlocks.by_key().items()}
            self._held = {mesh: keys.get(one) or HeldBlocks.hold(one) for mesh, one in found.items()}
            self.key_id[self.HELD_PROP] = json.dumps(self._held)

    def unclaimed_by(self, made_from: Dict[str, str]) -> List[str]:
        """What is :attr:`unclaimed` once the keys are noted to be *made_from* those meshes."""
        kept = {None, *made_from.values()}
        noted = dict.fromkeys([*self.notes.values(), *self.unclaimed])
        return [mesh for mesh in noted if mesh not in kept and self._host.find(mesh)]

    def are_noted(self, made_from: Dict[str, str]) -> bool:
        """Whether that the keys are *made_from* those meshes is what the base says, in the
        order the keys have (:meth:`settled`)."""
        same = not self._stale and list(self.notes.items()) == list(made_from.items())
        return same and self.unclaimed == self.unclaimed_by(made_from)

    @property
    def last(self) -> Optional[str]:
        """The key made last, by the name it has now."""
        return self.key_called(self._base.get(self.KEY_PROP))

    @functools.cached_property
    def made_from(self) -> Dict[str, str]:
        """:attr:`notes` by the name each key has now (:meth:`key_called`). Of two of one key,
        its is that of the name its correctives say, else of the one it has. Where they say
        both, it is the other name: Blender writes a rename into a driver, while a corrective
        that a deleted key left says the name that this one was given.

        A name can be given to another key, a shape cannot: a noted key that has not that of
        the mesh its name says is of the mesh whose shape it does have, where no other key
        has it (:meth:`_cast`). That mesh is no other key's then, whatever a name says. And one
        whose key by name turned out another's is that of the key with no note that has its
        shape. With no such key it is :attr:`unclaimed`: a copy that a person made of a key
        has the shape that the key had before they sculpted it, so a name still counts.

        In the order of the keys, those that are gone last. Every shape is compared for it,
        once: :meth:`target` is that of one key.
        """

        def later(name: str) -> Tuple[bool, bool]:
            key = self.key_called(name)
            said = Correctives.read_by(self.correctives, name) == key
            return not said, said == (key == name)

        made_from = {}
        for name in sorted(self.notes, key=later):
            made_from.setdefault(self.key_called(name) or name, self.notes[name])
        by_name = {key: made_from[key] for key in self.masters if made_from.get(key)}
        astray = [key for key, mesh in by_name.items() if not self._casts(key, [mesh])]
        sure = {mesh for key, mesh in by_name.items() if key not in astray}
        noted = dict.fromkeys(filter(None, [*self.notes.values(), *self.unclaimed]))
        meshes = [mesh for mesh in noted if mesh not in sure]
        proven = self._cast(astray, meshes)
        held = {mesh for key, mesh in by_name.items() if key not in proven}
        left = [mesh for mesh in meshes if mesh not in held.union(proven.values())]
        proven.update(self._cast([key for key in self.masters if key not in by_name], left))
        for name, mesh in list(made_from.items()):
            if mesh in proven.values():
                del made_from[name]
        made_from.update(proven)
        return self._in_order(made_from)

    def _in_order(self, made_from: Dict[str, str]) -> Dict[str, str]:
        """*made_from* in the order of the keys, then those that are gone: a tween may say the
        name of one."""
        return {key: made_from[key] for key in [*self.masters, *made_from] if key in made_from}

    def target(self, key: str) -> Optional[str]:
        """The mesh that the key called *key* was made from, as :attr:`made_from` says. This is
        asked at each click on a base, which may have hundreds of dense keys: where nothing
        raises a doubt, the notes say it."""
        return (self.notes if self.settled(key) else self.made_from).get(key)

    def settled(self, key: str) -> bool:
        """Whether nothing raises a doubt that the key called *key* is of the mesh the notes
        say, so that no other shapes have to be compared.

        The notes do till they are this version's, whole. A name does where a noted key is
        gone, or stands in another order than was noted, as two that exchanged names do; a
        driver where it reads another key than its corrective says. A shape does only where it
        is another's: *key*'s that of a mesh noted for another key, or the shape of *key*'s
        mesh, or of one that is no key's, that of another.
        """
        masters, noted = set(self.masters), [name for name in self.masters if name in self.notes]
        gone = [mesh for name, mesh in self.notes.items() if name not in masters]
        gone = [mesh for mesh in gone if self._host.find(mesh)]
        if (
            key not in masters
            or self._stale
            or noted != [name for name in self.notes if name in masters]
            or (gone and len(noted) < len(masters))  # one with no note may be it, renamed
            or any(
                one.said and one.reads and not Correctives.read_by([one], one.reads)
                for one in self.correctives
            )
        ):
            return False
        mesh, loose = self.notes.get(key), [*gone, *self.unclaimed]
        if not self._casts(key, [mesh]):
            if self._casts(key, [*self.notes.values(), *self.unclaimed]):
                return False
            loose.append(mesh)
        blocks = {one.name: one for one in self.key_id.key_blocks if one.name in masters}
        return not any(
            # one with no note is a copy a person made of the key, or had before
            self.notes.get(name) != astray and (name in self.notes or astray != mesh)
            for astray, own in self._meshes(loose).items()
            for name in self._fits(self._host._vertices(own), blocks)
        )

    def loose(self) -> List[Any]:
        """The noted meshes still in the scene that are no key's."""
        made_from = self.made_from
        held = {made_from.get(key) for key in self.masters}
        noted = dict.fromkeys([*self.notes.values(), *self.unclaimed])
        found = [self._host.find(mesh) for mesh in noted if mesh not in held]
        return [mesh for mesh in found if mesh is not None]

    def _cast(self, keys: Sequence[str], meshes: Sequence[str]) -> Dict[str, str]:
        """The one of *meshes* that each of *keys* has the shape of, where it has that of no
        other of them, and no other of *keys* has it too."""
        fits = {key: self._casts(key, meshes) for key in keys}
        sole = {key: found[0] for key, found in fits.items() if len(found) == 1}
        times = Counter(mesh for found in fits.values() for mesh in found)
        return {key: mesh for key, mesh in sole.items() if times[mesh] == 1}

    def _casts(self, key: str, meshes: Sequence[Optional[str]]) -> List[str]:
        """Those of *meshes*, by name, that the key has the very points of: their own, for what
        modifiers make of them takes a copy to read."""
        points = Correctives.points(self.key_id.key_blocks[key])
        return self._fits(points, self._meshes(meshes))

    def _meshes(self, names: Sequence[Optional[str]]) -> Dict[str, Any]:
        """The mesh datablocks of the objects called *names* that are in the scene."""
        for name in filter(None, set(names) - self._found.keys()):  # Blender goes through every object
            self._found[name] = self._host.find(name)
        found = {name: self._found[name] for name in names if name}
        return {name: obj.data for name, obj in found.items() if obj and obj.type == "MESH"}

    def _fits(
        self, shape: Any, others: Dict[str, Any], same: Optional[Callable[[Any, Any], bool]] = None
    ) -> List[str]:
        """The names of those of *others*, key blocks or meshes, whose points are *shape*
        (numpy, ``(n, 3)``): the very same ones, or as *same* tells. One vertex tells most
        apart, the one that *shape* has farthest from the rest: it is looked at first."""
        import numpy as np

        same, spot = same or np.array_equal, 0
        if not len(shape):
            return []
        if len(others) > 1:
            rest = Correctives.points(self.key_id.reference_key)
            off = shape - rest if shape.shape == rest.shape else shape
            spot = int(np.einsum("ij,ij->i", off, off).argmax())
        found, there = [], shape[spot].tolist()
        for name, other in others.items():
            is_key = hasattr(other, "relative_key")
            points = other.points if is_key else other.vertices
            if len(points) != len(shape):
                continue
            # roughly, as Correctives.alike has a tolerance too
            if all(abs(a - b) <= 1e-4 * (1 + abs(b)) for a, b in zip(points[spot].co, there)):
                whole = Correctives.points(other) if is_key else self._host._vertices(other)
                if same(whole, shape):
                    found.append(name)
        return found

    def key_called(self, name: Optional[str]) -> Optional[str]:
        """The master key that the notes call *name*: the one that had it when that was
        written, renamed since or not. ``None`` where nothing says, or two keys could be it.

        That is the key its correctives read, though another has the name by now. An older
        version gave a new key the name of a renamed one, told no one, and noted the new one
        alone: in its file that other is it, renamed since or not, if it alone has the shape of
        the mesh *name* was made from. With none driven it is the one of that name, else the
        one key no note is of that has the shape."""
        if name not in self._called:
            self._called[name] = self._find_called(name) if name and self.masters else None
        return self._called[name]

    def _find_called(self, name: str) -> Optional[str]:
        """:meth:`key_called`, looked for."""
        read = Correctives.read_by(self.correctives, name)
        named = name in self.masters
        if named and (read == name or read not in self.masters):
            return name
        if read and not self._older:
            return read if read in self.masters else None
        if named and self._made_from(name, [name]):
            return name
        fits = self._made_from(name, [key for key in self.masters if key not in self.notes])
        if len(fits) == 1:
            return fits[0]
        return read if read in self.masters else None

    def mark(self, key: str) -> str:
        """The mark (:meth:`Correctives.mark`) of the shape that the key called *key* has."""
        if key not in self._marks:
            self._marks[key] = Correctives.mark(self.key_id.key_blocks[key])
        return self._marks[key]

    def _made_from(self, name: str, keys: Sequence[str]) -> List[str]:
        """Those of *keys* that have the shape of the mesh the notes say *name* was made from,
        which is read once."""
        target = self._host.find(self.notes.get(name)) if keys else None
        shape = None if target is None else self._points(target)
        if shape is None:
            return []
        blocks = {key: self.key_id.key_blocks[key] for key in keys}
        return self._fits(shape, blocks, Correctives.alike)

    def key_of_tween(self, tween: Any) -> Optional[str]:
        """The master key that *tween*, one of the base's, is a tween of, or ``None`` where
        nothing says (:meth:`may_be`).

        Where the scene states it, that is it (:meth:`stated`). Else the tween is from before
        the link was written, and has a name alone. The older version told no one of a rename,
        and another key may have that name by now: it is that key's all the same, as it was
        there, unless another :meth:`may_be` and that one may not. With no key left that the
        name was, it is the only one it may be. Either is a guess (:meth:`is_guess`).
        """
        said, weight = self._said(tween)
        if not said or weight is None:
            return None
        stated = self.stated(tween)
        if stated or self._host.tag(tween, self.LINK_TAG) is not None:
            return stated
        key = said if said in self.masters else self.key_called(said)
        if key and self.may_be(tween, [key]):
            return key
        others = self.may_be(tween)
        if key:
            return None if others else key
        return others[0] if len(others) == 1 else None

    def stated(self, tween: Any) -> Optional[str]:
        """The master key that the scene states *tween* to be of: the one its own corrective
        reads, or, of a tween that has the link, :meth:`key_called` by the name it has. Where
        that tells none, a key was renamed and its target is gone or was sculpted: it is the
        one key no note is of that has the shape the tween was made of (:attr:`KEY_TAG`).

        A corrective keeps its name when its key is renamed, and then may be of a tween since
        deleted: it is this one's if it has its shape. So may one be whose key has the name of
        one since deleted, of a tween without the link that it cannot be of (:meth:`may_be`)."""
        said, weight = self._said(tween)
        own = Correctives.read_by(self.correctives, said, weight) if said else None
        linked = self._host.tag(tween, self.LINK_TAG) is not None
        if own in self.masters:
            named = own == said and (linked or bool(self.may_be(tween, [own])))
            if named or self._there(tween, own)[0]:
                return own
        called, made = self.key_called(said) if linked else None, self._host.tag(tween, self.KEY_TAG)
        if called or not linked or made is None:
            return called
        fits = [key for key in self.masters if key not in self.notes and self.mark(key) == made]
        return fits[0] if len(fits) == 1 else None

    def is_guess(self, tween: Any) -> bool:
        """Whether :meth:`key_of_tween` is a guess: unless that key has the shape that *tween*
        was made of (:attr:`KEY_TAG`), or *tween* still stands where that one, and no other,
        put it. Where a person made a copy of a key, and renamed either, the shape may be the
        copy's: a guess too.

        One with neither tag is what a person says it is, where it has the link. Where it has
        not, it is from before that was written: certain where a corrective states it
        (:meth:`stated`), and else only of the one morph there is, of the name it has, that it
        :meth:`may_be` of. One that was a guess is tagged so (:attr:`GUESS_TAG`), and stays
        one: what was written since is our own word."""
        if self._host.tag(tween, self.GUESS_TAG) is not None:
            return True
        said, key = self._said(tween)[0], self.key_of_tween(tween)
        made = self._host.tag(tween, self.KEY_TAG)
        if key is None:
            return True
        if made is None:
            if self._host.tag(tween, self.LINK_TAG) is not None or self.stated(tween):
                return False
            if self.masters != [said] or not self.may_be(tween, [said]):
                return True
        elif made == self.mark(key):
            bare = [name for name in self.masters if name not in self.notes]
            told = said == key or Correctives.read_by(self.correctives, said) == key
            return not told and len(bare) > 1
        return self._starts_from(tween) != [key]

    def _starts_from(self, tween: Any) -> List[str]:
        """The masters that *tween* still has a part of, as it was made: a tenth of the vertices
        that one moves, or more, are where it puts them at the tween's weight. Where two
        morphs overlap, a few in a hundred may be by chance. A vertex counts where it is moved
        a hundred times as far as single precision may be off, for one at rest is near where a
        small move puts it. None, where *tween* cannot be read."""
        import numpy as np

        points, weight = self._points(tween), self._said(tween)[1]
        if points is None:
            return []
        found, rest = [], Correctives.points(self.key_id.reference_key)
        off, reach = points - rest, abs(rest).max(axis=1)
        for key in self.masters:
            moved, far = self._moves(key)
            put, gap = weight * far, off[moved] - weight * self._part(key)[moved]
            near = 1e-6 * (1 + reach[moved] + put)
            tells = put > 100 * near
            there = np.einsum("ij,ij->i", gap, gap)[tells] <= near[tells] ** 2
            if there.any() and there.mean() >= 0.1:
                found.append(key)
        return found

    def there(self, tween: Any) -> Tuple[List[Any], List[Any]]:
        """The correctives of the key of *tween* at its weight: those that have its shape, or
        had it from it (:attr:`MADE_TAG`), and those that have another's."""
        return self._there(tween, self.key_of_tween(tween))

    def _there(self, tween: Any, key: Optional[str]) -> Tuple[List[Any], List[Any]]:
        """:meth:`there`, of *key*."""
        at = key, self._said(tween)[1]
        blocks = [one.block for one in self.correctives if (one.master, one.weight) == at]
        points = self._points(tween) if blocks and key else None
        if points is not None:
            points = points - at[1] * self._part(key)
        made = self._host.tag(tween, self.MADE_TAG)
        others = Correctives.others(blocks, points, made)
        return [block for block in blocks if block not in others], others

    def _points(self, tween: Any) -> Any:
        """The points of *tween* (numpy, ``(n, 3)``), or ``None`` where they cannot be read
        or are not as many as the base's."""
        try:
            points = self._host._points(tween)
        except RuntimeError:
            return None
        return points if len(points) == len(self.key_id.reference_key.points) else None

    def may_be(self, tween: Any, keys: Optional[Sequence[str]] = None) -> List[str]:
        """Those of *keys* (every master) that *tween* may have been made from: not one that
        moves a vertex which is at rest in it, nor one that moves none. How alike two shapes
        are says nothing: a person sculpted the one, and the older version made it of every
        morph that was on. A mesh that cannot be read, or has other vertices, rules none out.
        """
        import numpy as np

        keys = self.masters if keys is None else keys
        points = self._points(tween) if keys else None
        if points is None:
            return list(keys)
        weight, found = self._said(tween)[1], []
        off = points - Correctives.points(self.key_id.reference_key)
        rests = np.einsum("ij,ij->i", off, off) < 1e-10
        for key in keys:
            vertices, far = self._moves(key)
            if len(vertices) and not (rests[vertices] & (weight * far > 1e-4)).any():
                found.append(key)
        return found

    def _part(self, key: str) -> Any:
        """:meth:`Correctives.part` of *key*, once: a vertex group is read from the mesh, with
        every key it has."""
        if key not in self._parts:
            self._parts[key] = Correctives.part(self._base, self.key_id.key_blocks[key])
        return self._parts[key]

    def _moves(self, key: str) -> Tuple[Any, Any]:
        """The vertices that *key* moves, by index, and how far each at 1 (numpy)."""
        import numpy as np

        if key not in self._moved:
            part = self._part(key)
            far = np.sqrt(np.einsum("ij,ij->i", part, part))
            vertices = np.flatnonzero(far > 1e-4)
            self._moved[key] = vertices, far[vertices]
        return self._moved[key]

    def _said(self, tween: Any) -> Tuple[Optional[str], Optional[float]]:
        """The name of a key and the weight that *tween* is tagged with."""
        weight = ptk.BlendshapeTween.WEIGHT
        if self._host.tag(tween, weight) is None:
            return None, None
        said = self._host.tag(tween, self._host.MORPH_TAG)
        return said, ptk.BlendshapeTween(tween, self._host).weight
