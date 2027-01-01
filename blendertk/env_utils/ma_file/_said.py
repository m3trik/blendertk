# !/usr/bin/python
# coding=utf-8
"""What a scene says of its objects beside where they stand and what they draw.

A ``.ma`` holds all of it as Maya's own nodes: the statements of its nodes
(``ptk.MaLanding.STATEMENTS``: what an Empty is, what shows, the rig, the keys set by hand)
and the sections of the scene (``ptk.HandoffManifest``: its clock, its lights, its materials,
its records). :class:`SceneSaid` reads each off Blender; ``MaStating.save`` writes a file whole
with them.
"""

from __future__ import annotations

import contextlib
import os
import re
from typing import Any, Callable, Dict, Iterable, Iterator, List, Mapping, Optional, Sequence, Set, Tuple

import pythontk as ptk

from blendertk.core_utils._core_utils import CoreUtils
from blendertk.env_utils.ma_file._settings import Settings
from blendertk.node_utils._node_utils import NodeUtils
from blendertk.node_utils.properties import Properties


class SceneSaid:
    """The statements and the sections of *objects* of the open scene.

    Each names an object as the write does (``NodeUtils.sole_name``), so two that share a name
    here (one of the file, one of a library) are told apart.
    """

    #: Blender's ``file_format`` values Maya's file node opens as 0 x 0
    #: (measured on 2025): an image in one, on disk or stored, is named by a PNG of it.
    UNREADABLE = ("WEBP",)

    #: Each transform data path -> its ``ptk.MaLanding.KEY_FAMILIES`` family.
    KEYED_PATHS = {
        "location": "translate",
        "rotation_euler": "rotate",
        "scale": "scale",
        "rotation_quaternion": "quaternion",
        "rotation_axis_angle": "axisAngle",
    }

    def __init__(
        self, objects: Iterable[Any], logger: Any = None, media: str = "", told: Optional[Callable[..., str]] = None, world: Optional[ptk.SceneCrossing] = None, hooked: Optional[Callable[[Any], List[List[Any]]]] = None
    ):  # fmt: skip
        """
        Parameters:
            objects: The objects to read, each as it is written.
            logger: Told what a reading leaves out.
            media: The folder an image with no file Maya opens is written to (:meth:`image_file`).
            told: What the file holds each node by (``MaStating.told``).
            world: What takes the file's world to the scene's, for a rig that counts from it
                (``RigGraphExtractor``).
            hooked: Which hooks of a curve the file holds (``MaStating.hooked``).
        """
        self.objects, self.logger, self.media, self._told, self.world, self._hooked = list(objects), logger, media, told, world, hooked
        self.lit = True  #: Whether the lights are said.
        self.faults = ptk.Containment(logger, strict=True if logger is None else None)
        self._checked: List[float] = []  # the frames the rig is checked at
        self._warned: Set[str] = set()

    # ------------------------------------------------------------------ the whole
    def read(
        self,
        *,
        rig: Sequence[float] = (),
        keys: bool = True,
        lights: bool = True,
        records: bool = True,
        names: Optional[Mapping[str, str]] = None,
    ) -> Dict[str, Any]:
        """Everything the objects have to say, each word by its name; one that cannot be read
        is left out and said, and the rest still crosses. What a material states is asked for
        by what wears it (:meth:`worn`).

        Parameters:
            rig: The frames the scene's rig is checked at; none: no rig is said.
            keys, lights, records: Whether each is said.
            names: ``{the name a person knows an object by: the one it is written under}``:
                a record holds the first.
        """
        from blendertk.env_utils._env_utils import EnvUtils
        from blendertk.node_utils.data_nodes import DataNodes

        self.lit, self._checked = lights, list(rig)
        names = dict(names or {})
        known_as = {is_: was for was, is_ in names.items()}

        def spell(name: str) -> str:
            # A record may name what is not in the set, or gone: spelled alike.
            written = names.get(name) or (ptk.MaText.spelled(name) if names else name)
            return self._told(written) if self._told else written

        # By the name a record knows each by, and by the one it is found under now.
        known = list(dict.fromkeys(name for written, _obj in self._named() for name in (known_as.get(written, written), written)))
        said = ptk.HandoffManifest
        rows = (
            ("empties", True, "Empties", self.empties),
            ("shown", True, "What the screen hides", self.shown),
            (said.SCENE, True, "The time setup", EnvUtils.scene_settings),
            (said.LIGHTS, lights, "Lights", self.lights),
            ("keys", keys, "The keys set by hand", lambda: self.keys(self.objects, self._told)),
            ("rig", rig, "The rig", self.rig),
            # Sections of their own: the shots' and the other records'.
            (None, records, "Scene records", lambda: DataNodes.transfer_sections(spell=spell, objects=known)),
        )
        sections: Dict[str, Any] = {}
        for name, wanted, what, read in rows:
            got = self._tried(what, read) if wanted else None
            sections.update({name: got} if name else got or {})
        return {name: section for name, section in sections.items() if section}

    def beside(self, named: Iterable[Tuple[str, Any]], sections: Dict[str, Any], statements: Dict[str, Any]) -> None:
        """Add to *sections* and *statements* what is said of each of *named*, ``(its node's
        name in the file, the object)``, that stands in the scene only through one of the
        objects (a collection an Empty places): what light or Empty it is."""
        said, named = ptk.HandoffManifest, list(named)
        statements["empties"] = [*statements.get("empties", ()), *self.empties(named)]
        if self.lit:
            sections[said.LIGHTS] = [*sections.get(said.LIGHTS, ()), *self.lights(named)]

    def _tried(self, what: str, read: Callable[[], Any]) -> Any:
        """*read*'s answer; ``None``, and a line that says so, where it raises (``ptk.Containment``)."""
        return self.faults.step(what, f"{what} could not be read: sent without", read)

    def _warn(self, notices: Iterable[str]) -> None:
        for notice in [notice for notice in notices if notice not in self._warned] if self.logger is not None else ():
            self._warned.add(notice)
            self.logger.warning(notice)

    def _named(self) -> List[Tuple[str, Any]]:
        return [(NodeUtils.sole_name(obj), obj) for obj in self.objects]

    # ------------------------------------------------------------------ what each node is
    def empties(self, named: Optional[Iterable[Tuple[str, Any]]] = None) -> List[Dict[str, str]]:
        """``[{name, display_type}, ...]`` of each Empty.

        Maya tells a group from a locator, and an Empty is either. The display type
        carries the author's intent: ``PLAIN_AXES`` (Blender's default) reads as "structure" -- a
        parent becomes a Maya group, a leaf a locator -- while any OTHER
        display type is a deliberate marker and stays a locator even with
        children. A ``maya_node_type`` custom property
        (``NodeUtils.MAYA_NODE_TYPE_PROP``: stamped by the pull direction on
        round-tripped scenes, and by blendertk's own builders -- locator rigs,
        locators, groups) overrides both.

        Parameters:
            named: ``(the node's name in the file, the object it is)`` of each to read; the
                objects' own by default. So for :meth:`lights`.
        """
        empties = []
        for name, obj in self._named() if named is None else named:
            if obj.type != "EMPTY" and not (obj.type == "CURVES" and not len(obj.data.curves)):
                continue  # hair with no strand has no shape in the file: a node like an Empty's
            entry = {"name": name, "display_type": getattr(obj, "empty_display_type", "PLAIN_AXES")}
            node_type = obj.get(NodeUtils.MAYA_NODE_TYPE_PROP)
            if node_type == ptk.MaManyShapes.KIND:  # the one shape an Empty is
                node_type = "locator"
            if node_type:
                entry[ptk.HandoffManifest.NODE_TYPE_KEY] = str(node_type)
            empties.append(entry)
        return empties

    def shown(self) -> Dict[str, Any]:
        """``{name: state}`` of each object something plays the
        show/hide of (``NodeSwitches.state``: ``[[frame, 1|0], ...]``, 1 shows, or those of
        what it draws alone, or that it hides with what holds it too), and ``{name: 0}`` for
        one the screen does not show.

        Each says itself (:meth:`shows`). What an ancestor's keys already say is left out:
        Maya hides an object with what holds it and Blender does not, and a scene an older
        release imported has an ancestor's show/hide keyed onto each descendant. An object
        something plays is not stated hidden as well, which would pin it, and neither are the
        scene's data nodes, which every toolkit hides for itself, nor a bone's shape, which is
        no node (``ScenePlaces.drawn_by``). One hidden under a hidden one
        is stated too: the file's writer says it once (``MaLanding.show``)."""
        from blendertk.env_utils.ma_file._places import ScenePlaces
        from blendertk.node_utils.data_nodes import DataNodes
        from blendertk.rig_utils._node_switches import NodeSwitches

        shapes, kids = ScenePlaces.drawn_by(self.objects), NodeSwitches.kids()
        shown = {obj: self.shows(obj, kids) for obj in self.objects if obj not in shapes}
        tracks = {obj: keys for obj, keys in shown.items() if isinstance(keys, list) and keys}
        out: Dict[str, Any] = {}
        for obj, keys in tracks.items():
            above = obj.parent
            while above is not None and above not in tracks:
                above = above.parent
            if above is None or tracks[above] != keys:
                out[NodeUtils.sole_name(obj)] = keys
        for obj, state in shown.items():
            if isinstance(state, dict) or state == 0 and not DataNodes.is_carrier(obj.name):
                out[NodeUtils.sole_name(obj)] = state
        return out

    @staticmethod
    def shows(obj: Any, kids: Any = None) -> Any:
        """How the screen shows *obj*, in Maya's sense: what plays it
        (``NodeSwitches.state``), 0 where it is hidden for good (``{"drawn": 0}``: and nothing
        it holds with it), 1 for any other. *kids*: ``NodeSwitches.kids()``."""
        from blendertk.env_utils.usd import UsdUtils
        from blendertk.rig_utils._node_switches import NodeSwitches

        state = NodeSwitches.state(obj, kids=kids)
        if state is not None:
            return state
        played = any(NodeSwitches.plays(obj, flag) is not None for flag in NodeSwitches.FLAGS)
        if played or not UsdUtils.hidden_objects([obj]):
            return 1
        return {NodeSwitches.DRAWN: 0} if NodeSwitches.alone(obj, kids=kids) else 0

    def lights(self, named: Optional[Iterable[Tuple[str, Any]]] = None) -> List[Dict[str, Any]]:
        """The entry of each light (``LightStatements.entries``), by its node's name (*named*,
        as :meth:`empties`), ``hidden`` where it is hidden in renders alone: Maya has no such
        switch of a light, so it is its shape's. What else hides it is said as of any object
        (:meth:`shown`). An area's plate is as its data has it, for its node's size is its node's
        (*own*). What a light's reading reported is logged by name."""
        from blendertk.light_utils.light_statements import LightStatements
        from blendertk.rig_utils._node_switches import NodeSwitches

        def unrendered(obj: Any) -> bool:
            return obj.hide_render and self.shows(obj) == 1 and not any(NodeSwitches.plays(obj, flag) is not None for flag in NodeSwitches.FLAGS)

        out = []
        for name, obj in self._named() if named is None else named:
            if obj.type == "LIGHT":
                entries, notices = self._tried(f"The light {name}", lambda obj=obj: LightStatements.entries([obj], own=True)) or ((), ())
                for entry in entries:
                    entry.pop(ptk.LightTransfer.HIDDEN, None)
                    out.append({**entry, "path": [*entry["path"][:-1], name], **({ptk.LightTransfer.HIDDEN: True} if unrendered(obj) else {})})
                self._warn(notices)
        return out

    def rig_again(self) -> Dict[str, Any]:
        """:meth:`rig` as it is by now, said once before by :meth:`read`; ``{}`` where none was asked for."""
        return self._tried("The rig", self.rig) or {} if self._checked else {}

    def rig(self) -> Dict[str, Any]:
        """The rig of what is sent (``RigGraphExtractor.section``), checked at the frames :meth:`read` was
        given, which the file holds as Maya's own nodes where it can; the rest arrives as its keys."""
        from blendertk.rig_utils.rig_graph_extract import RigGraphExtractor

        extractor = RigGraphExtractor(self.world, self._hooked, self.logger)
        section = extractor.section(self._checked, self.objects) or {}
        self._warn(extractor.notices)
        records = (section.get("graph") or {}).get("records") or []
        if not records:
            return {}
        if self.logger is not None:
            self.logger.info(
                f"Rig: {len(records)} record(s) to build for Maya, "
                f"{section['coverage'].get('unaccounted', 0)} driver(s) unaccounted."
            )
        return section

    @staticmethod
    def rig_frames(played: bool) -> List[float]:
        """The frames the scene's rig is checked at: along its range and along what is keyed
        where the write is *played* (``ptk.RigVerify.frames``), else the one it stands at."""
        import bpy

        scene = bpy.context.scene
        if not played:
            return [float(scene.frame_current_final)]
        keyed = CoreUtils.keyed_range()
        return ptk.RigVerify.frames(scene.frame_start, scene.frame_end, *([keyed] if keyed else ()))

    # ------------------------------------------------------------------ keys
    @classmethod
    def keys(
        cls, objects: Optional[Iterable[Any]] = None, told: Optional[Callable[..., str]] = None
    ) -> Dict[str, Dict[str, Dict[str, Any]]]:
        """The hand-set keys the file states (``ptk.MaLanding.land``'s ``keys``):
        ``{node: {channel: curve}}``, each hand-set transform fcurve whole, and each of a
        custom property, an object's and each of its pose bones' (under the bone's name).

        What moves a node is stated as samples, one a frame where a curve is not
        plain; these go in the samples' place, so an author's keys, tangents and steps
        arrive as they were set (``ptk.KeyCurve.land``). *channel* is ``ptk.HandoffManifest``'s
        vocabulary (:attr:`KEYED_PATHS`), a bone's on the axis of its node that the bone's
        lies along (``NodeUtils.joint_turn``: a joint's Y for a bone's X, where the bone
        says no other; a transform's own), a property's the name Maya has it by, with the
        place of a part of a vector (``tint[1]``); *curve* is ``ptk.KeyCurve.to_dict``
        data in Blender's units (``AnimUtils.get_key_curves``). A curve keyed
        on every frame is a bake, whose samples say all its keys do: left out, but a
        property's, which no samples say, and none of a constraint's weight, which the rig
        states. A property's are within its ends, where Blender holds what they give and Maya
        plays it on (``Properties.ends``). A turn keyed by four numbers is said by all four, which play it together
        (:meth:`_four`); keys on a turn its rotation mode does not play say nothing.

        Parameters:
            objects: The objects to read; ``None`` -- every one in the scene.
            told: What a file holds each node by (``MaStating.told``: ``told(object)``,
                ``told(armature, bone)``); the section then names each so, the bones of
                two armatures that share a name apart.

        Returns:
            The section, ``{}`` when nothing listed is keyed by hand.
        """
        import bpy

        from blendertk.anim_utils._anim_utils import AnimUtils
        from blendertk.rig_utils.rig_graph_extract import RigGraphExtractor

        objects = list(bpy.context.scene.objects) if objects is None else list(objects)
        prefix = 'pose.bones["'
        given = re.compile(r'^(?:pose\.bones\["((?:[^"\\]|\\.)*)"\])?\["((?:[^"\\]|\\.)*)"\]$')

        def plain(quoted: Optional[str]) -> str:
            return (quoted or "").replace('\\"', '"').replace("\\\\", "\\")

        out: Dict[str, Dict[str, Dict[str, Any]]] = {}
        for obj in objects:
            sole = NodeUtils.sole_name(obj)
            lies: Dict[str, List[int]] = {}  # each bone's axes, the axis of its node each lies along
            fours: Dict[Tuple[str, str], Tuple[Any, Dict[int, Any]]] = {}  # {(node, path): (whose turn, its curves)}
            for fc in AnimUtils.get_fcurves([obj]):
                if fc.mute:
                    continue  # it plays nothing: ``Parked.muted``
                owner, path = sole, fc.data_path
                own = given.match(path)
                if own is not None:
                    bone, name = plain(own.group(1)), plain(own.group(2))
                    holder = obj.pose.bones.get(bone) if bone and obj.pose else None if bone else obj
                    if holder is None or name not in holder or name in RigGraphExtractor.weighs(holder):
                        continue
                    at = f"[{fc.array_index}]" if hasattr(holder[name], "__len__") else ""
                    node = (told(owner, bone) if bone else told(owner)) if told else bone or owner
                    for curve in AnimUtils.get_key_curves([fc]):
                        with contextlib.suppress(ValueError):  # one that climbs with each repeat is held in no range
                            curve = curve.within(*Properties.ends(holder, name))
                        out.setdefault(node, {})[Properties.attr(holder, name) + at] = curve.to_dict()
                    continue
                joint: Sequence[int] = (0, 1, 2)
                holder = obj
                if path.startswith(prefix):
                    owner, _, path = path[len(prefix) :].partition('"].')
                    holder = obj.pose.bones.get(plain(owner)) if obj.pose else None
                    if owner not in lies and owner in obj.data.bones:
                        turn = NodeUtils.joint_turn(obj.data.bones[owner])
                        lies[owner] = [max(range(3), key=lambda row: abs(turn[row][axis])) for axis in range(3)]
                        if any(abs(turn[row][axis]) < 1.0 - NodeUtils.A_QUARTER for axis, row in enumerate(lies[owner])):
                            lies[owner] = []  # along none of them: its samples alone say what its keys do there
                    joint = lies.get(owner, joint)
                    if not joint and path in cls.KEYED_PATHS and path not in NodeUtils.TURNED_BY.values():
                        continue
                    owner = told(sole, owner) if told else owner
                elif told:
                    owner = told(owner)
                setting = Settings.called("PoseBone", path) if fc.data_path.startswith(prefix) and holder is not None else ""
                if setting:  # which only Blender has: its node's own attribute, as a property's is
                    at = f"[{fc.array_index}]" if hasattr(holder.path_resolve(path), "__len__") else ""
                    for curve in AnimUtils.get_key_curves([fc]):
                        out.setdefault(owner, {})[setting + at] = curve.to_dict()
                    continue
                family = cls.KEYED_PATHS.get(path)
                axes = ptk.MaLanding.KEY_FAMILIES.get(family or "", "")
                if fc.array_index >= len(axes):
                    continue
                if path.startswith("rotation_"):
                    if holder is None or path != NodeUtils.TURNED_BY.get(holder.rotation_mode, "rotation_euler"):
                        continue
                    if path in NodeUtils.TURNED_BY.values():
                        curves = AnimUtils.get_key_curves([fc])
                        if curves:
                            fours.setdefault((owner, path), (holder, {}))[1][fc.array_index] = curves[0]
                        continue
                axis = fc.array_index
                if fc.data_path.startswith(prefix):
                    axis = joint[axis]
                for curve in AnimUtils.get_key_curves([fc]):
                    if not ptk.MathUtils.keyed_every_frame(curve.times(), [k.value for k in curve.keys]):
                        out.setdefault(owner, {})[family + axes[axis]] = curve.to_dict()
            for (owner, path), (holder, curves) in fours.items():
                for channel, curve in cls._four(holder, path, curves).items():
                    out.setdefault(owner, {})[channel] = curve.to_dict()
        return out

    @classmethod
    def _four(cls, holder: Any, path: str, curves: Mapping[int, "ptk.KeyCurve"]) -> Dict[str, "ptk.KeyCurve"]:
        """The four channels that turn *holder* by its *path*, of which *curves* are keyed: one
        with no key holds where it stands, and one a driver plays is not said. None where all
        that are keyed are keyed on every frame."""
        if all(ptk.MathUtils.keyed_every_frame(curve.times(), [k.value for k in curve.keys]) for curve in curves.values()):
            return {}
        anim, plug = holder.id_data.animation_data, holder.path_from_id(path)
        driven = {fc.array_index for fc in (anim.drivers if anim else ()) if fc.data_path == plug and not fc.mute}
        family, first = cls.KEYED_PATHS[path], min(curve.keys[0].time for curve in curves.values())
        out = {}
        for index, letter in enumerate(ptk.MaLanding.KEY_FAMILIES[family]):
            if index in curves:
                out[family + letter] = curves[index]
            elif index not in driven:
                out[family + letter] = ptk.KeyCurve([ptk.CurveKey(first, float(getattr(holder, path)[index]))])
        return out

    # ------------------------------------------------------------------ materials
    def worn(self, mat: Any) -> Optional[Dict[str, Any]]:
        """What *mat* states (:meth:`material`), asked for by what wears it, whatever kind of
        object that is and however it came by it (a slot, Geometry Nodes): never found by a
        name, which a library's material shares with the scene's own. None, and a line that
        says so, where it cannot be read.

        It names its own image files (one stored in the .blend, with none on disk, or in a
        format Maya cannot open, written out: :meth:`image_file`), those that never resolved
        (a broken link, a generated image) too: each must surface as a named warning in Maya."""

        def sent(image: Any) -> str:
            return self.image_file(image, self.media)

        def read() -> Dict[str, Any]:
            files, image_nodes = self.material_files(mat, sent)
            return self.material(mat, (), files, images=image_nodes, sent=sent)

        return self._tried(f"The material {mat.name}", read)

    @classmethod
    def material(cls, mat: Any, objects: Iterable[str] = (), files: Optional[List[str]] = None, images: Optional[int] = None, sent: Any = False) -> Dict[str, Any]:
        """*mat*'s entry: its reading (``MatManifest.reading``: one
        walk of the graph, shared with the delivery) and what binds it
        (``ptk.MaterialReading.entry``).

        Each map is stated by the channel it drives and how it reaches it (the
        output read, an inversion), so the Maya side builds a file whose name
        says no map type, or says another, as the graph has it; a channel two
        images are mixed into states nothing. Each file is spelled as Maya
        opens it: on disk as :meth:`material_files` spells one (a tile set by
        its first tile), and through the SYSTEM ANSI code page (an image in a
        folder that page cannot hold -- Cyrillic on cp1252 -- became a file
        node reading "???" with outSize 0, so it gets the 8.3 form; a name the
        page holds, which the filename classification reads, is kept). A map
        whose image is not on disk names it as this scene does; *sent*
        (``image -> path``) states one its own way (:meth:`image_file`).
        *files* (every image file of the material; read where not given) no
        map states are the entry's ``files``, placed Maya-side by name; images
        the entry states none of (*images*, the count of its image nodes) are
        said there too. Its ``shader_type`` is the Maya shader it landed from, where it
        did (``_MaterialLanding._became``), or the type of its own where that is another than
        the Principled BSDF or an Emission (``MatManifest.shader_of``), so it returns as that
        shader. One with no shader a reading reads is what a solid viewport draws it as.
        """
        from blendertk.mat_utils.mat_manifest import MatManifest

        maya_path = ptk.AppLauncher.ansi_safe_path

        def spell(file: Any) -> Optional[str]:
            path = cls.on_disk(file)
            return maya_path(path) if path else None

        if files is None:
            files = cls.material_files(mat)[0]
        reading = MatManifest.reading(mat, stored=sent)
        if not (reading["maps"] or reading.get("props")):
            reading["props"] = MatManifest.viewport(mat)
        return ptk.MaterialReading.entry(
            reading,
            files=[maya_path(path) for path in files],
            spell=spell,
            objects=objects,
            shader_type="emission" if reading.get("unlit") else MatManifest.shader_of(mat) or str(mat.get(NodeUtils.MAYA_NODE_TYPE_PROP) or "principled_bsdf"),
            images=images,
        )

    @classmethod
    def material_files(cls, mat: Any, sent: Optional[Callable[[Any], str]] = None) -> Tuple[List[str], int]:
        """``(files, image_node_count)`` -- every image-texture file feeding *mat*,
        each image's file by *sent* (``image -> path``; default: its own).

        Free-form walk of the whole node tree (node groups included): the manifest
        carries EVERYTHING; classification into map types happens Maya-side via the
        shared ``ptk.MapFactory`` filename taxonomy.
        """
        from blendertk.mat_utils._mat_utils import MatUtils, _MatUtilsInternal

        if sent is None:
            sent = _MatUtilsInternal._abspath
        files: List[str] = []
        node_count = 0

        def walk(tree: Any, seen: Any) -> None:
            nonlocal node_count
            if tree is None or tree in seen:
                return
            seen.add(tree)
            for node in tree.nodes:
                if node.bl_idname == "ShaderNodeTexImage":
                    if node.image is not None:
                        node_count += 1
                    path = cls.on_disk(sent(node.image)) if node.image is not None else None
                    if path and path not in files:
                        files.append(path)
                elif node.bl_idname == "ShaderNodeGroup":
                    walk(node.node_tree, seen)

        walk(MatUtils.get_node_tree(mat), set())
        return files, node_count

    @classmethod
    def image_file(cls, image: Any, media: str) -> str:
        """*image*'s file as Maya is given it: its own, or a copy written under
        *media* of one stored in the .blend with none on disk, and a PNG of one in a
        format Maya cannot open (:attr:`UNREADABLE`), on disk or stored."""
        from blendertk.mat_utils._mat_utils import _MatUtilsInternal

        return _MatUtilsInternal._stored_image_file(image, store=media, refuse=cls.UNREADABLE)

    @staticmethod
    def on_disk(path: Optional[str]) -> Optional[str]:
        """*path* as a file that is on disk, or None.

        UDIM/UVTILE sets flatten to their lowest existing tile: a material's entry
        names one file a slot, and one real tile beats an unresolvable token.
        """
        if not path:
            return None
        path = os.path.abspath(path)
        if ptk.TiledPath.has_token(path):
            tiles = ptk.TiledPath.tiles(path)
            return os.path.normpath(tiles[0]) if tiles else None
        return path if os.path.isfile(path) else None

    # ------------------------------------------------------------------ names
    @staticmethod
    @contextlib.contextmanager
    def maya_names(objects: Iterable[Any]) -> Iterator[Dict[str, str]]:
        """*objects* under names Maya can hold, for the block alone: yields ``{was: is}``
        of them, and puts every name back. A material keeps its own: the write spells it,
        and gives its shader the name it had (``ptk.MaNodes.GIVEN_NAME``).

        Maya reads no node whose name holds anything but letters, digits and
        underscores (``CABINET.001``), a namespace's ``:`` aside (``ptk.MaText.spelled``).
        A spelling already taken gets a number; a linked library's name is not this
        file's to change, and stays (``NodeUtils.sole_name`` tells it apart), and so does that of a
        rig's own empty or helper, which is no node of the file: its reader spells it, or reads
        by it that nobody named it (``RigGraphBuilder.INFLUENCES``). Data named as its
        object (as a landing names it) is renamed with it, so its shape is still Maya's own
        (``MaStating._shape``)."""
        import bpy

        from blendertk.rig_utils.rig_graph_build import RigGraphBuilder

        sent = set(objects)
        names: Dict[str, str] = {}
        changed: List[Tuple[Any, str]] = []
        try:
            taken = {item.name for item in bpy.data.objects}
            # A list first: the collection is ordered by name, so it reorders under a rename.
            # The file's own last: a record that names one of two that share a name means it.
            for item in sorted((item for item in bpy.data.objects if item in sent), key=lambda item: item.library is None):
                was = name = item.name
                if item.library is None and item.get("rig_graph") not in (RigGraphBuilder.RIDER, RigGraphBuilder.HELPER):
                    name = safe = ptk.MaText.spelled(was)
                    index = 1
                    while name != was and name in taken:
                        name, index = f"{safe}_{index}", index + 1
                if name != was:
                    taken.add(name)
                    changed.append((item, was))
                    item.name = name
                    data = getattr(item, "data", None)
                    if data is not None and data.library is None and data.name == was:
                        changed.append((data, was))
                        data.name = item.name
                names[was] = NodeUtils.sole_name(item)
            yield names
        finally:
            for item, was in changed:
                item.name = was
