# !/usr/bin/python
# coding=utf-8
"""Which object a landing made is the one a document names, and what it made of a node
that became no object.

What :class:`~blendertk.env_utils.maya_bridge._scene_import.MayaSceneImport` and its parts find objects by.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Tuple


class _LandedNames:
    """Finds what a landing made of the node a document names: by what the maker says it
    made of each node (``MaMaking.land(made=)``) and what the reading calls that node
    (``ptk.MaReading.spell``).

    No name is matched by its look. Blender numbers the second object of a name
    (``mark.001``), whether that is a second node of the file or an object the scene held
    already, and neither is ever taken for another."""

    def __init__(self, spell: Optional[Callable[[str], str]] = None):
        """
        Parameters:
            spell: What the document calls the node at a path of the file; by default the
                path's last name.
        """
        self._spell = spell or (lambda path: path.rsplit("|", 1)[-1])
        #: ``{a node's path: (the object made of it, its bone or "")}``, which the maker fills.
        self.made: Dict[str, Tuple[str, str]] = {}
        #: ``{a shader's name in its file: (the material made of it, the name it was given)}``,
        #: which the maker fills and a rebuild sets anew (:class:`~._material_landing._MaterialLanding`).
        self.shaders: Dict[str, Tuple[Any, str]] = {}
        #: ``{a node's name, as its file tells it from every other: the link to what a step
        #: made of it}`` (``NodeUtils.link_to``), of the nodes that became no object: a
        #: shader its material, a constraint or a math node what the rig's record of it
        #: stands as. The step that makes them fills it, and then calls :meth:`settle`.
        self.became: Dict[str, Any] = {}
        #: ``[(a node's name, point(link))]``: the links the maker could not point when it
        #: made their holders (``MaMaking.land(owed=)``), their nodes being no objects.
        self.owed: List[Tuple[str, Callable[[Any], None]]] = []
        self._read = -1
        self._landed: Dict[str, Tuple[str, str]] = {}
        self._paths: Dict[str, str] = {}

    @classmethod
    def as_named(cls, objects: Iterable[Any]) -> "_LandedNames":
        """Of *objects* no landing made: each is the node of its own name, under its parents."""
        names = cls()
        for obj in objects:
            try:
                steps, above = [obj.name], getattr(obj, "parent", None)
            except ReferenceError:
                continue  # replaced by a later step
            while above is not None:
                steps.append(above.name)
                above = getattr(above, "parent", None)
            names.made["|" + "|".join(reversed(steps))] = (obj.name, "")
            for slot in getattr(obj, "material_slots", ()):
                if slot.material is not None:
                    names.shaders[slot.material.name] = slot.material, slot.material.name
        return names

    @classmethod
    def of_paths(cls, paths: Mapping[str, str], spell: Optional[Callable[[str], str]] = None) -> "_LandedNames":
        """Of what :meth:`paths` gave: ``{an object's name: the path of the node it was made of}``."""
        names = cls(spell)
        names.made.update((path, (obj, "")) for obj, path in paths.items())
        return names

    def _index(self) -> Dict[str, Tuple[str, str]]:
        if self._read != len(self.made):
            self._landed = {self._spell(path): held for path, held in self.made.items()}
            self._paths = {obj: path for path, (obj, bone) in self.made.items() if not bone}
            self._read = len(self.made)
        return self._landed

    def settle(self) -> int:
        """Point each link still owed (:attr:`owed`) at what its node became since
        (:attr:`became`), and return how many that was. One whose node became nothing yet
        stays owed: a later step may make it, and a link to what no step makes is not kept."""
        still = [(name, point) for name, point in self.owed if name not in self.became]
        for name, point in self.owed:
            if name in self.became:
                point(self.became[name])
        settled, self.owed[:] = len(self.owed) - len(still), still
        return settled

    def landed(self, name: str) -> Tuple[str, str]:
        """``(the object, its bone or "")`` the document's *name* landed as; ``("", "")`` for
        a name of nothing made here."""
        return self._index().get(name, ("", ""))

    def resolve(self, name: str) -> Optional[str]:
        """The name of the object the document's *name* landed as, or of the material where it
        names a shader; None for a bone, and for a name of nothing made here."""
        obj, bone = self._index().get(name, ("", ""))
        if not obj and name in self.shaders:
            return self.shaders[name][0].name
        return obj if obj and not bone else None

    def stand_in(self, name: str) -> Optional[str]:
        """The armature that holds the bone the document's *name* landed as, else None."""
        obj, bone = self._index().get(name, ("", ""))
        return obj if bone else None

    def standing(self, objects: Iterable[Any]) -> Tuple[Callable[[str], Optional[str]], Callable[[str], Optional[str]]]:
        """:meth:`resolve` and :meth:`stand_in`, each answering only with what stands among
        *objects* still: a step after the maker may remove an object or a bone (a baked
        rig's controls), and what a document calls it is then nothing here."""
        left: Dict[str, Any] = {}
        for obj in objects:
            try:
                left[obj.name] = obj
            except ReferenceError:
                continue  # removed, or replaced by a later step

        def resolve(name: str) -> Optional[str]:
            found = self.resolve(name)
            return found if found in left or self._index().get(name) is None else None

        def stand_in(name: str) -> Optional[str]:
            obj, bone = self._index().get(name, ("", ""))
            bones = getattr(getattr(left.get(obj), "data", None), "bones", None)
            return obj if bone and obj in left and (bones is None or bone in bones) else None

        return resolve, stand_in

    def told(self, obj: Any) -> Optional[str]:
        """What the document calls the node *obj* was made of; None for an object made of none."""
        path = self.path(obj)
        return self._spell(path) if path else None

    def path(self, obj: Any) -> str:
        """The path of the node *obj* was made of, as its file has it; ``""`` for none."""
        self._index()
        return self._paths.get(obj.name, "")

    def paths(self) -> Dict[str, str]:
        """``{an object's name: the path of the node it was made of}``."""
        self._index()
        return dict(self._paths)

    def steps(self, obj: Any) -> List[str]:
        """:meth:`path` as its names, root to node."""
        return [step for step in self.path(obj).split("|") if step]
