# !/usr/bin/python
# coding=utf-8
"""In-between shapes for a shape key, which has none of its own: driven corrective keys
(:class:`Correctives`). Blender's alone; Maya's blendShape has in-between targets.

**How Maya's blendShape in-between targets work**: a single blendShape target attribute can
carry several sculpted "in-between" shapes at different weights (0..1); Maya interpolates
*piecewise-linearly between consecutive in-between shapes* (not just linearly from base to
target), so scrubbing the one weight attribute follows a custom, hand-sculpted curve.

**Blender has no built-in equivalent** — a shape key's ``value`` blends linearly between its
own ``relative_key`` and itself; there is no per-key "multiple sculpted stops" mechanism. The
idiomatic Blender substitute (a well-known rigging technique, not invented for this port) is
**additive corrective shape keys driven by "tent" (triangular) drivers**: one extra, purely
additive shape key per tween, each driven by the *same* master value through a
``SINGLE_PROP`` scripted driver that peaks at the tween's own weight and decays linearly to
zero at its neighbors. This reproduces Maya's piecewise-linear in-between interpolation
exactly:

Let ``P(v) = Basis + v * (Target - Basis)`` be the plain two-point master-key mix (the target's
part weighed for each vertex by the key's vertex group, and taken off the key it is relative to,
where a person set either), and for
each tween at weight ``w_i`` let its stored corrective delta be
``corrective_i = sculpted_i - P(w_i)`` (the amount the user's sculpt differs from the
uncorrected linear blend at that weight). Give ``corrective_i`` a driver
``tent_i(v)`` that is ``1`` at ``v = w_i``, ramps linearly to ``0`` at the neighboring control
weights (using the virtual endpoints ``0`` / ``1`` — Basis / Target — when there is no closer
neighbor), and ``0`` outside that span. Then for any ``v`` between two adjacent control
points ``w_k`` and ``w_(k+1)``:

    ``P(v) + tent_k(v)*corrective_k + tent_(k+1)(v)*corrective_(k+1)``
    ``== lerp(sculpted_k, sculpted_(k+1), (v - w_k)/(w_(k+1) - w_k))``

— algebraically identical to Maya's piecewise-linear in-between blend (``P`` is itself affine
in ``v``, so interpolating its argument commutes with interpolating its value; expand and the
``P`` terms cancel to exactly the lerp of the two sculpted shapes). Verified in
``tests/test_blendshape_animator.py``. Every corrective's tent must be rebuilt whenever the set
of applied weights changes (adding/removing a tween shifts its neighbors' spans) — see
:meth:`Correctives.rebuild`, called once per batch applied.

Reuses ``blendertk.rig_utils.RigUtils.add_prop_var`` / ``refresh_drivers`` for driver
plumbing rather than re-deriving it (the "script-built driver needs a forced recompile"
gotcha documented there applies here too).

**Known Blender 5.1 limitation — multiple independently-keyed master keys sharing one mesh.**
Confirmed by direct investigation (see ``tests/test_blendshape_animator.py``'s cross-session
section): once a SECOND master shape key gets its own keyframed ``value`` on the same base
mesh's ``Key`` ID (a normal multi-blend-shape rig — e.g. "Smile" + "Frown" on one face mesh),
Blender's dependency graph can silently stop re-evaluating EITHER key's own mix contribution
once that key has a driver-based corrective — even though every relevant RNA value
(``key_blocks[...].value``, a corrective's own driven ``value``) reads back correct at every
step. Only the FINAL baked mesh geometry (``Object.to_mesh()`` under a depsgraph) is affected,
and *which* key ends up wrong is not a stable "first" or "last" rule — it was observed to shift
between repro runs depending on apply order, sometimes affecting one key, sometimes both. This
reproduces regardless of scripted-driver vs. plain two-key (no driver, which is fine) setups, of
value-poke vs. real ``frame_set`` scrubbing, of key ordering/index/creation/apply order, and
survives every standard "settle the depsgraph" mitigation tried (``view_layer.update()`` incl.
repeated/staggered calls, forcing ``update_tag()``, moving the frame away and back, toggling
edit/object mode, fully removing+re-adding a driver, adding a redundant dummy driver variable,
rebuilding a sibling key's tents after the fact) — it is not something this module's Python-level
API usage can route around. Only the single-master-key-per-mesh case (by far the common
single-morph authoring flow, and the one the rest of this test suite exercises end-to-end,
including the full piecewise in-between playback proof above) is confirmed reliable.
The host's ``bind`` logs a warning when binding a master key on a base mesh that already
carries another animated one, so this is surfaced to the artist rather than
silently producing a frozen shape in the viewport. A production mitigation (e.g. syncing
correctives via a ``depsgraph_update_post``/``frame_change_post`` handler instead of a native
scripted driver, sidestepping the depsgraph ordering entirely) is a viable follow-up but adds
handler-lifecycle scope (registration/undo/reload) beyond what could be verified here.
"""

import hashlib
import re
import zlib
from collections import defaultdict
from typing import Any, Callable, Collection, Dict, List, NamedTuple, Optional, Sequence, Tuple


class Corrective(NamedTuple):
    """One corrective key, as :meth:`Correctives.read` finds it.

    Attributes:
        weight: The weight it is the sculpt of, or ``None`` where nothing says: an older
            version named and drove it by a name that Blender had cut.
        block: The key block.
        said: The master in its name, or ``None`` in a name a person gave it.
        reads: The key whose value its driver reads, or ``None``.
        master: The key it corrects: the one its driver reads, which Blender keeps through a
            rename, and the one its name says only where the driver reads none.
        plays: Whether its driver plays: there is one, and it is not muted.
        left: Whether it is left as it is: a person's copy, or one that nothing drives, which
            may be (:meth:`Correctives.read`).
        how: What drives it: an expression, or what else its driver makes of what it reads.
        theirs: Whether its driver is a person's own: a muted one, or one that is neither the
            tool's nor gives the value it reads as that is, as *Paste Driver* leaves it.
    """

    weight: Optional[float]
    block: Any
    said: Optional[str]
    reads: Optional[str]
    master: Optional[str]
    plays: bool
    left: bool
    how: Optional[str] = None
    theirs: bool = False

    @property
    def driver(self) -> str:
        """What drives it, in words."""
        if self.how is None:
            return "no driver"
        return repr(self.how) if self.plays else "a muted one"


class Sculpt(NamedTuple):
    """A tween's shape, as :meth:`Correctives.write` takes it.

    Attributes:
        weight: The weight it is the shape of.
        points: Its points (numpy, ``(n, 3)``), one a vertex of the base.
        made: The mark (:meth:`Correctives.mark`) of the corrective's shape that the scene
            says was this tween's own before, or ``None``.
        guessed: Whether that it is of this master is a guess.
    """

    weight: float
    points: Any
    made: Optional[str] = None
    guessed: bool = False


class Correctives:
    """The corrective keys of one master shape key: written from its tweens, each
    driven by the master's value. *setup* is a
    :class:`~.blendshape_host.ShapeKeySetup` throughout."""

    #: What a corrective's name has between its master's and its weight: saved in scenes.
    INFIX = "_tween_w"
    #: How many bytes of its master's name a corrective's has at most: Blender cuts a key's
    #: at 63, and the infix and the weight stand at its end.
    _MASTER_BYTES = 63 - len(INFIX) - len("1000")
    #: The name of a corrective: its master, and its weight in thousandths; then the number
    #: Blender gives one whose name another has.
    _NAME = re.compile(rf"(.+){INFIX}(\d{{3,4}})(\.\d{{3,}})?", re.DOTALL)
    #: The expression :meth:`_set_tent_driver` writes, with the weight it peaks at.
    _TENT = re.compile(r"0 if \(m < \S+ or m > \S+\) else \(.+ if m <= (\S+) else .+\)")

    @classmethod
    def read(cls, key_id: Any, noted: Collection[str] = ()) -> List[Corrective]:
        """Every corrective among the keys of *key_id*, by weight, all read in one pass: a
        face has hundreds of keys, and to ask Blender which one a driver reads is to go
        through them all.

        It is a key a tent driver plays, whatever it is called, or that has a corrective's
        name and a driver reading another key. It is a person's copy where that driver is
        theirs, and the name is numbered, as *Duplicate Shape Key* leaves it, or a tent
        driver plays another in that place: it is ``left``, and so is its driver.

        One with the name alone lost its driver, or never had one: a person may have made it.
        It is ``left`` too, till :meth:`write` finds that it is a tween's own. It is no
        corrective where its master is gone, where it is a morph itself (keyed, or *noted*),
        or a copy. (``ShapeWeights`` in ``rig_utils`` reads any rig's in-betweens, by playing
        each driver through: too slow to ask at every undo.)

        Parameters:
            key_id: The ``Key`` datablock, or ``None``.
            noted: The keys that the scene says are morphs.
        """
        if key_id is None:
            return []
        paths = {block.path_from_id("value"): block.name for block in key_id.key_blocks}
        animation = key_id.animation_data
        drivers = {d.data_path: d for d in animation.drivers} if animation else {}
        by_name = {said: name for name in paths.values() for said in cls._sayings(name)}
        found, loose = [], []
        for block in key_id.key_blocks:
            if block == key_id.reference_key:
                continue
            driver = drivers.get(block.path_from_id("value"))
            named = cls._NAME.fullmatch(block.name)
            if driver is None:
                loose.append((block, None if named and named[3] else named))
                continue
            tent = cls._TENT.fullmatch(driver.driver.expression)
            reads = next(
                (
                    paths[target.data_path]
                    for variable in driver.driver.variables
                    for target in variable.targets
                    if target.data_path in paths
                ),
                None,
            )
            if not tent and not (named and reads and block.name not in noted):
                continue
            said, weight = (named[1], int(named[2]) / 1000.0) if named else (None, None)
            if tent:
                weight = None if cls._is_cut(block.name) else round(float(tent[1]), 3)
            master = reads or by_name.get(said)
            plays, how = not driver.mute, driver.driver.expression
            if driver.driver.type != "SCRIPTED":
                how = driver.driver.type
            key = key_id.key_blocks[reads] if reads else None
            theirs = not plays or not (cls._TENT.fullmatch(how) or cls._hands_on(driver, key))
            found.append(
                Corrective(weight, block, said, reads, master, plays, not tent, how, theirs)
            )
        ours = {(one.master, one.weight) for one in found if not one.left}
        for i, one in enumerate(found):
            numbered = one.left and cls._NAME.fullmatch(one.block.name)[3]
            if one.left and not numbered and (one.master, one.weight) not in ours:
                found[i] = one._replace(left=False)  # it alone is there
        driven = {(one.master, one.weight) for one in found if not one.left}
        lone = cls._without_drivers(key_id, loose, noted, by_name)
        found += [one for one in lone if (one.master, one.weight) not in driven]
        return sorted(found, key=lambda one: (one.weight is None, one.weight or 0.0))

    @classmethod
    def _without_drivers(
        cls,
        key_id: Any,
        loose: Sequence[Tuple[Any, Any]],
        noted: Collection[str],
        by_name: Dict[str, str],
    ) -> List[Corrective]:
        """Those of :meth:`read` that nothing drives. *loose* is each key without a driver
        and its name's match, *by_name* each key by what a corrective may say it is called."""
        import blendertk as btk

        names = key_id.key_blocks.keys()
        long = [name for name in names if len(name.encode()) > cls._MASTER_BYTES]
        found, keyed = [], None
        for block, named in loose:
            master, weight = by_name.get(named[1]) if named else None, None
            if master:
                weight = int(named[2]) / 1000.0
            elif long and not named:
                master = cls._cut_from(block.name, long)
            if master is None or block.name in noted:
                continue
            if keyed is None:
                keyed = {curve.data_path for curve in btk.get_fcurves([key_id])}
            if block.path_from_id("value") in keyed:
                continue
            said = named[1] if weight is not None else None
            left = weight is not None
            found.append(Corrective(weight, block, said, None, master, False, left))
        return found

    @staticmethod
    def _hands_on(curve: Any, key: Any) -> bool:
        """Whether the driver of *curve* gives the value of *key* as that is. *Add Driver* writes
        it with a ``+ 0.0``."""
        from blendertk.rig_utils._rig_utils import RigUtils

        if key is None or RigUtils._driver_curve(curve) != ("{0}", [], ("", "")):
            return False
        driver, path = curve.driver, key.path_from_id("value")
        read = [[target.data_path for target in one.targets] == [path] for one in driver.variables]
        if driver.type != "SCRIPTED":
            return read == [True]
        said = re.fullmatch(r"\s*(\w+)\s*(\+\s*0(\.0*)?\s*)?", driver.expression)
        return bool(said) and said[1] in [
            one.name for one, its in zip(driver.variables, read) if its
        ]

    @classmethod
    def _is_cut(cls, name: str) -> bool:
        """Whether *name* is a corrective's that Blender cut within the weight."""
        return len(name.encode()) == 63 and bool(re.search(rf"{cls.INFIX}\d{{1,2}}$", name))

    @classmethod
    def _cut_from(cls, name: str, masters: Sequence[str]) -> Optional[str]:
        """The one of *masters*, as they are listed, a corrective of which got *name* when
        Blender cut its own before the weight, and numbered it where another had that."""
        from blendertk.core_utils._core_utils import CoreUtils

        if len(name.encode()) < 60:  # it cuts at 63 bytes, and no letter in two
            return None
        stem = CoreUtils.strip_dup_suffix(name)
        for master in masters:
            if name == master:
                return None  # listed before its correctives
            longer = stem != name or len(name) > len(master)
            if longer and f"{master}{cls.INFIX}".startswith(stem):
                return master
        return None

    @classmethod
    def write(
        cls, setup, sculpts: Sequence[Sculpt], keep: Callable[[Any, Any], None]
    ) -> List[Optional[Any]]:
        """Hold in the corrective at the weight of each of *sculpts* what it adds to the plain
        mix there. One that reads another key is that one's, whatever it is called, and one
        that is ``left`` may be a person's: neither is written nor deleted, and a new one
        takes a free name beside it. One of those that lost its driver gets it back where it
        has the sculpt's shape, or the one it had before; at another weight, where it is
        :meth:`lost`.

        **No shape is lost to it**, whichever master a tween was matched with: that match can
        be wrong, and of a finished sculpt the corrective is the only copy. Where the shape
        there is another's (:meth:`others`), a guess is not written, and one that is certain
        only once *keep* was given that shape. One beside it would add its own, and is removed;
        *keep* is given any shape it has that is not the one written, the sculpt's own from
        before too: a person may have made it as a backup of that. At a weight of no sculpt
        that is owed to a double alone (:meth:`_beside`), and the one that plays by the tool's
        driver stays, of two the one that has the corrective's name.

        Parameters:
            setup: The setup.
            sculpts: The shapes, each at a weight of its own.
            keep: Called with a corrective whose shape is about to go, and that shape as it
                is drawn at its weight (numpy, ``(n, 3)``); as its key has it, where its driver
                reads no key: the morph it was made of may be gone, and this one be another.

        Returns:
            The corrective each is in, or ``None`` for one that was not written.
        """
        sculpted = [sculpt.weight for sculpt in sculpts]
        for one in cls.lost(setup):
            if one.weight not in sculpted:
                cls._set_tent_driver(setup, one.block, one.weight, 0.0, 1.0)
        part, held = cls.part(setup.base, setup.key_block), cls._by_weight(setup)
        undriven = {one.weight: one.block for one in cls.undriven(setup)}

        def goes(one, weight, shape):  # one that reads no key plays with no other
            its = cls.points(one.block)
            if not cls.alike(its, shape):
                keep(one.block, its + (weight * part if one.reads else 0))

        written = []
        for weight, points, made, guessed in sculpts:
            name, there = cls._name(setup.morph, weight), [one.block for one in held[weight]]
            # relative to the rest: rest + (points - mix), the mix rest + weight * the master's part
            shape = points - weight * part
            others = cls.others(there, shape, made)
            if others and guessed:
                written.append(None)
                continue
            if not there:
                own = undriven.get(weight)
                if own is None or cls.others([own], shape, made):
                    own = setup.base.shape_key_add(name=name, from_mix=False)
                there = [own]
                # another key may have the name: the driver tells what this one is
                cls._set_tent_driver(setup, own, weight, 0.0, 1.0)
            # it goes in one that plays, there in its own from before, and there in the one of
            # its name
            there.sort(
                key=lambda block: (bool(cls._held_back([block])), block in others, block.name != name)
            )
            corrective, *doubles = there
            for one in held[weight]:
                if one.block in others or one.block in doubles:
                    goes(one, weight, shape)
            for block in doubles:  # a rename of the master once made one
                cls._remove(setup, block)
            # by identity, not the name "Basis": an imported mesh calls its reference key anything
            corrective.relative_key = setup.key_id.reference_key
            corrective.vertex_group = ""
            corrective.data.foreach_set("co", shape.ravel())
            written.append(corrective)
        for weight in [w for w in held if w is not None and w not in sculpted]:
            named = cls._name(setup.morph, weight)
            there = cls._beside(held[weight], any(block is not None for block in written))
            there.sort(key=lambda one: (one.theirs, one.block.name != named))
            for one in there[1:]:
                goes(one, weight, cls.points(there[0].block))
                cls._remove(setup, one.block)
        return written

    @classmethod
    def _beside(cls, there: Sequence[Corrective], theirs: bool) -> List[Corrective]:
        """Those of *there*, all at one weight, that would add to one another: none whose key a
        person muted, cut the range of or masked with a vertex group, and one that a driver of
        their own plays only where the tool's takes its place (*theirs*)."""
        return [
            one
            for one in there
            if one.reads
            and (theirs or not one.theirs)
            and not one.block.vertex_group
            and not cls._held_back([one.block])
        ]

    @staticmethod
    def _remove(setup, block: Any) -> None:
        """Delete the key *block* with its driver, which goes first: that tells the dependency
        graph, as ``shape_key_remove`` does not, and it would play a driver that is gone."""
        block.driver_remove("value")
        setup.base.shape_key_remove(block)

    @classmethod
    def others(cls, blocks: Sequence[Any], shape: Any, made: Optional[str]) -> List[Any]:
        """Those of *blocks* whose shape is neither *shape* nor the one *made* marks."""
        return [
            block
            for block in blocks
            if cls.mark(block) != made and not cls.alike(cls.points(block), shape)
        ]

    @classmethod
    def mark(cls, block: Any) -> str:
        """What tells the shape of the key *block* from any other, short enough to save."""
        return hashlib.blake2b(cls.points(block).tobytes(), digest_size=8).hexdigest()

    @staticmethod
    def alike(points: Any, others: Any) -> bool:
        """Whether two shapes (numpy, ``(n, 3)``, or ``None``) are the same one."""
        import numpy as np

        if points is None or others is None or points.shape != others.shape:
            return False
        return np.allclose(points, others, atol=1e-5)

    @classmethod
    def holds(cls, setup, shapes: Sequence[Tuple[float, Any]]) -> List[bool]:
        """Whether the corrective at the weight of each of *shapes* is what :meth:`write` makes
        of its points, and is played whole. None is while :meth:`cut_off` names a key: that
        plays too."""
        part, held = cls.part(setup.base, setup.key_block), cls._by_weight(setup)
        found = []
        for weight, points in shapes:
            there = held[weight][0] if len(held[weight]) == 1 else None
            shape = cls.points(there.block) if there and not held[None] else None
            found.append(
                shape is not None
                and shape.shape == points.shape
                and not there.block.vertex_group
                and there.plays
                and there.reads == setup.morph
                and cls._held_back([setup.key_block, there.block]) is None
                and cls.alike(shape, points - weight * part)
            )
        return found

    @classmethod
    def held_back(cls, setup, weight: Optional[float] = None) -> Optional[str]:
        """What a person set that keeps the master, or its corrective at *weight*, from being
        played whole, in words, or ``None``. It is theirs to take off."""
        there = [] if weight is None else cls._by_weight(setup)[weight]
        return cls._held_back([setup.key_block, *(one.block for one in there)])

    @staticmethod
    def _held_back(blocks: Sequence[Any]) -> Optional[str]:
        """:meth:`held_back`, of each of *blocks*."""
        for block in blocks:
            if block.mute:
                return f"shape key '{block.name}' is muted: unmute it"
            if block.slider_min > 0.0 or block.slider_max < 1.0:
                return (
                    f"shape key '{block.name}' stops at a value of {block.slider_min:g} to "
                    f"{block.slider_max:g}: set its range to 0 to 1"
                )
        return None

    @classmethod
    def part(cls, base: Any, key: Any) -> Any:
        """What the shape key *key* of *base* moves each vertex by at 1 (numpy, ``(n, 3)``)."""
        plain = cls.points(key) - cls.points(key.relative_key)
        return cls._share(base, key) * plain

    @staticmethod
    def _share(base: Any, block: Any) -> Any:
        """How much of what the shape key *block* moves each vertex by the mix takes: the
        vertex's weight in the key's vertex group (numpy, ``(n, 1)``). All of it, ``1.0``,
        where Blender reads no weights: the key names no group of *base*, or no vertex of the
        mesh was ever put in one."""
        import bmesh
        import numpy as np

        group = base.vertex_groups.get(block.vertex_group)
        if group is None:
            return 1.0
        held = bmesh.new()
        try:
            held.from_mesh(base.data)
            weights = held.verts.layers.deform.active  # none, unlike a vertex in no group
            if weights is None:
                return 1.0
            index = group.index
            share = [[vertex[weights].get(index, 0.0)] for vertex in held.verts]
            return np.array(share, dtype=np.float32)
        finally:
            held.free()

    @staticmethod
    def points(block: Any) -> Any:
        """The points of the shape key *block* (numpy, ``(n, 3)``)."""
        import numpy as np

        points = np.empty(3 * len(block.points), dtype=np.float32)
        block.points.foreach_get("co", points)  # its data is the same, read 100 times slower
        return points.reshape(-1, 3)

    @classmethod
    def of(cls, setup) -> List[Corrective]:
        """Every corrective of *setup*'s master key, by weight, but those that are ``left``."""
        held = cls.read(setup.key_id, setup.noted)
        return [one for one in held if one.master == setup.morph and not one.left]

    @classmethod
    def undriven(cls, setup) -> List[Corrective]:
        """The keys with the name of a corrective of *setup*'s master that nothing drives, and
        that are ``left`` for it."""
        held = cls.read(setup.key_id, setup.noted)
        return [one for one in held if one.master == setup.morph and one.left and not one.reads]

    @classmethod
    def lost(cls, setup) -> List[Corrective]:
        """Those :meth:`undriven` that lost their driver with every other of the master: a file
        that came through FBX, glTF or USD holds none. Not one that is listed before the
        master, which it was not made of."""
        held = [one for one in cls.read(setup.key_id, setup.noted) if one.master == setup.morph]
        if any(one.how for one in held):
            return []
        names = setup.key_id.key_blocks.keys()
        made = names[names.index(setup.morph) :]
        return [one for one in held if one.left and one.block.name in made]

    @classmethod
    def keyed(cls, setup) -> List[str]:
        """The keys with the name of a corrective of *setup*'s master that play by keys of
        their own, and so are morphs (:meth:`read`), whoever made them."""
        import blendertk as btk

        paths = {curve.data_path for curve in btk.get_fcurves([setup.key_id])}
        known = {*setup.noted, *(one.block.name for one in cls.of(setup))}
        found = []
        for block in setup.key_id.key_blocks:
            named = cls._NAME.fullmatch(block.name)
            if (
                named
                and not named[3]
                and named[1] in cls._sayings(setup.morph)
                and block.name not in known
                and block.path_from_id("value") in paths
            ):
                found.append(block.name)
        return found

    @classmethod
    def amiss(cls, setup) -> Dict[str, str]:
        """The correctives of *setup*'s master that do not play as :meth:`write` and
        :meth:`rebuild` have them, by name: each with what is amiss, in words. Not one whose
        driver reads a key that is gone: the master may only have the name of that."""
        found = {one.block.name: f"had {one.driver}" for one in cls.lost(setup)}
        held = cls._by_weight(setup)
        for weight, span in cls._spans(held).items():
            beside = cls._beside(held[weight], False)
            for one in [one for one in held[weight] if one.reads]:
                if one.theirs or not cls._TENT.fullmatch(one.how):
                    found[one.block.name] = f"had {one.driver}"
                elif len(beside) > 1 and one in beside:
                    found[one.block.name] = "played beside another"
                elif one.how != cls._tent(*span):
                    found[one.block.name] = "had the span of other weights"
        return found

    @classmethod
    def _by_weight(cls, setup) -> "defaultdict[Optional[float], List[Corrective]]":
        """:meth:`of`, those at each weight."""
        found = defaultdict(list)
        for one in cls.of(setup):
            found[one.weight].append(one)
        return found

    @classmethod
    def cut_off(cls, setup) -> List[str]:
        """The correctives of *setup*'s master that nothing says the weight of
        (:class:`Corrective`), by name. Each plays its shape at a wrong one, or always: with
        them there the morph is not what its tweens are, so none is applied."""
        return [one.block.name for one in cls._by_weight(setup)[None]]

    @classmethod
    def _name(cls, master: str, weight: float) -> str:
        return f"{cls._sayings(master)[-1]}{cls.INFIX}{round(weight * 1000):03d}"

    @classmethod
    def _sayings(cls, master: str) -> List[str]:
        """What the name of a corrective may say its master is called: *master*, and where
        that is too long, its start with a mark of the whole, for two may start alike. The
        last is the one written."""
        whole = master.encode()
        if len(whole) <= cls._MASTER_BYTES:
            return [master]
        mark = f"~{zlib.crc32(whole) & 0xFFFF:04x}"
        start = whole[: cls._MASTER_BYTES - len(mark)].decode(errors="ignore")
        return [master, start + mark]

    @classmethod
    def read_by(
        cls, correctives: Sequence[Corrective], name: str, weight: Optional[float] = None
    ) -> Optional[str]:
        """The key that those of *correctives* read whose name says their master is called
        *name*, at *weight* if one is given: the one of that name first, or ``None`` with no
        such corrective."""
        sayings = cls._sayings(name)
        read = [
            one.reads
            for one in correctives
            if one.said in sayings and weight in (None, one.weight)
        ]
        return name if name in read else next(filter(None, read), None)

    @classmethod
    def rename(
        cls, key_id: Any, correctives: Sequence[Corrective], begin: Callable[[], None]
    ) -> None:
        """Give each of *correctives*, those of *key_id*, the name its master has now. One that
        another has that keeps it is numbered after it, a double till :meth:`write` removes it:
        under its old name it would claim the tweens of the morph that gets that name next. One
        that a person named is theirs. *begin* is called before the first is written, if any."""
        wanted = [
            (one.block, cls._name(one.master, one.weight))
            for one in correctives
            if one.said and one.master
        ]
        wanted = [(block, name) for block, name in wanted if block.name != name]
        names = set(key_id.key_blocks.keys()) if wanted else set()
        asked = None
        while wanted != asked:  # one that stays keeps its own from another
            asked, held = wanted, names - {block.name for block, _name in wanted}
            wanted = []
            for block, name in asked:
                if name not in held:
                    held.add(name)
                    wanted.append((block, name))
        named = [block for block, _name in wanted]
        numbered = [  # by Blender, for another has the name
            (one.block, cls._name(one.master, one.weight))
            for one in correctives
            if one.said and one.master and one.block not in named
            and one.said not in cls._sayings(one.master)
        ]
        if wanted or numbered:
            begin()
        for i, block in enumerate(named):  # two masters may have swapped names
            block.name = f"{i}{cls.INFIX}"
        for block, name in wanted + numbered:
            block.name = name

    @classmethod
    def rebuild(cls, setup, leave: Collection[str] = ()) -> None:
        """Span every corrective's tent between the weights beside it, as they are now, but
        for those to *leave*, by name.

        Owed after any apply: a weight added or taken away shifts its neighbors' spans, as
        Maya works the curve out again whenever an in-between target is added or removed.
        """
        import blendertk as btk

        controls = [one for one in cls.of(setup) if one.weight is not None]
        spans = cls._spans([one.weight for one in controls])
        for one in controls:
            if one.block.name not in leave:
                cls._set_tent_driver(setup, one.block, *spans[one.weight])
        if controls:
            # refresh_drivers' view_layer.update() applies every f-curve on this Key at the
            # current frame, not only the drivers it recompiles
            with setup.keeping_values():
                btk.RigUtils.refresh_drivers([setup.key_id])

    @staticmethod
    def _spans(weights: Collection[Optional[float]]) -> Dict[float, Tuple[float, float, float]]:
        """Each of *weights* with the one before it and the one after."""
        weights = sorted(set(weights) - {None})
        spans = zip(weights, [0.0, *weights], [*weights[1:], 1.0])
        return {span[0]: span for span in spans}

    @classmethod
    def _set_tent_driver(
        cls, setup, corrective, w: float, w_prev: float, w_next: float
    ) -> None:
        """Drive the key *corrective* by :meth:`_tent` of the master's value."""
        import blendertk as btk

        try:
            corrective.driver_remove("value")
        except Exception:
            pass
        fc = btk.RigUtils._driver_add(corrective, "value")
        drv = fc.driver
        drv.type = "SCRIPTED"
        btk.RigUtils.add_prop_var(
            fc, "m", setup.key_id, setup.value_path, id_type="KEY"
        )
        drv.expression = cls._tent(w, w_prev, w_next)

    @staticmethod
    def _tent(w: float, w_prev: float, w_next: float) -> str:
        """An expression of ``m``: 1.0 at ``w``, linearly decaying to 0.0 at ``w_prev`` and
        ``w_next``."""
        left = "1" if w == w_prev else f"(m - {w_prev!r}) / {(w - w_prev)!r}"
        right = "1" if w == w_next else f"({w_next!r} - m) / {(w_next - w)!r}"
        # Strict outer bounds: a control sitting exactly at a virtual endpoint (first
        # control at w==w_prev==0.0, or last control at w==w_next==1.0) has no decay on
        # that side at all, so m==w must reach the inner (peak-valued) branch rather than
        # the outer "outside the span" guard short-circuiting it to 0. Every non-degenerate
        # boundary (w_prev < w < w_next) still evaluates to 0 at m==w_prev/w_next via the
        # ramp formula itself (0/span), so this is purely a same-value refactor there.
        return (
            f"0 if (m < {w_prev!r} or m > {w_next!r}) else "
            f"({left} if m <= {w!r} else {right})"
        )
