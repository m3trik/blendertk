# !/usr/bin/python
# coding=utf-8
"""A HumanIK character built of Blender's own constraints (``transform/character``).

Each joint a control stands for turns as its control does: a Copy Rotation of the
control's local turn, which carries one rest frame onto any other (measured to 1e-5). Each
stands at the size of the control it is solved by (:meth:`_RigGraphCharacterInternal._sized_by`).
The hips where their effector reaches, a limb where an effector of it does, and the joints
that bend one way (the knees and elbows, each digit's hinged joint) are moved by their
solve's program (the record's ``solves``, built as records of their own:
``ptk.RigGraph.solves_stated``), and every other joint plays the solve's keys. Which joint
is which is ``ptk.MaHumanIk.driven_by``'s, read off the effectors as the scene holds them
and the solver's settings (humanik_design.md 10, 11). A stock Blender plays what this builds.

What Blender has no word for (the character's name, its definition and solver settings
as HumanIK states them, each role's node) is a custom property of the skeleton's
armature (:attr:`_RigGraphCharacterInternal.MARK`); the extractor reads the character
back as one record where every part still is what this builds of it
(:class:`_RigGraphCharacterReading`), and Maya's HumanIK solves it again.
"""

from __future__ import annotations

from typing import Any, Collection, Dict, List, Mapping, Optional, Sequence, Tuple

import pythontk as ptk

from blendertk.core_utils._core_utils import CoreUtils
from blendertk.node_utils._node_utils import NodeUtils
from blendertk.rig_utils._rig_utils import RigUtils


class _RigGraphCharacterInternal:
    """The ``transform/character`` builder of a ``RigGraphBuilder``."""

    #: The settings of an effector a character's build reads, each by its long name.
    REACH = ("reachTranslation", "reachRotation", "pull")
    #: The custom property of a character's skeleton (its armature) that says what Blender
    #: has no word for: ``{"name", "keying", "definition", "settings", "roles": {"moves":
    #: {role: its joint}, "joint" | "control" | "effector": {part: its node}}}``, each node
    #: a link (``NodeUtils.link_to``), as the record names them.
    MARK = "humanik"
    #: How the build drives a joint of a character (:meth:`_drives`): moved by its part's
    #: program, left to the solve's keys, placed where the hips' control stands, or turned
    #: as its control is.
    PROGRAM, KEYS, PLACED, TURNED = "program", "keys", "place", "turned"
    #: A joint's channels, each written by a program or played from its keys.
    CHANNELS = ("translate", "rotate", "scale")

    @classmethod
    def _drives(cls, how: Mapping[str, str], programmed: Collection[str]) -> Dict[str, str]:
        """``{role: how the build drives its joint}``, of how each moves
        (``ptk.MaHumanIk.driven_by``) and the roles a part's program writes (*programmed*):
        what the build makes, and what the extractor holds a character to."""
        hik, out = ptk.MaHumanIk, {}
        for role, word in how.items():
            if word == hik.PROGRAM and role in programmed:
                out[role] = cls.PROGRAM
            elif word in (hik.SOLVE, hik.PROGRAM):  # a part with no program stated plays its keys
                out[role] = cls.KEYS
            elif role == hik.HIPS_PLACE:  # its turn its parent's: its place alone is driven
                out[role] = cls.PLACED
            else:  # its control's local turn, onto where it rests
                out[role] = cls.TURNED
        return out

    @staticmethod
    def _sized_by(role: str) -> str:
        """The role of the control whose size *role*'s joint stands at, as Maya has it (measured):
        the character's reference, by which HumanIK solves it, but the hips' own for what
        stands where they do. No other control of a character can be sized."""
        return "Hips" if role in ("Hips", ptk.MaHumanIk.HIPS_PLACE) else "Reference"

    def _build_character(self, record: Any, params: Dict[str, Any]) -> None:
        roles = list(record.target.get("parts") or ())
        joints = dict(zip(roles, record.target.get("chain") or ()))
        found: Dict[str, Dict[str, str]] = {"control": {}, "effector": {}}
        for source in record.sources:
            if source.get("role") in found:
                found[source["role"]][source.get("part")] = source["id"]
        controls, effectors = found["control"], found["effector"]
        reaching = {name: self._reaching(self._own_object(node_id)) for name, node_id in effectors.items()}
        how = ptk.MaHumanIk.driven_by(roles, controls, reaching, params.get("settings"))
        # the channels each part's program writes (its records, ``ptk.RigGraph.solves_stated``)
        written: Dict[str, set] = {}
        for solve in params.get("solves") or ():
            for plug in solve.get("writes") or ():
                node_id, attr = self._split(plug)
                written.setdefault(node_id, set()).add(attr.split(".")[0])
        drives = self._drives(how, [role for role, node_id in joints.items() if node_id in written])
        for role, node_id in joints.items():
            drive = drives[role]
            if drive == self.PROGRAM:  # moved by its part's solve, live; the rest its keys
                self._keep_keys(node_id, [channel for channel in self.CHANNELS if channel not in written[node_id]])
            elif drive == self.KEYS:
                self._keep_keys(node_id, self.CHANNELS)
            elif drive == self.PLACED:
                self._keep_keys(node_id, ("rotate", "scale"))
                target, bone = self._bone(controls["Hips"])
                self._constrain_to(node_id, "COPY_LOCATION", target, bone, target_space="WORLD", owner_space="WORLD")
            else:  # ``LOCAL_OWNER_ORIENT``: its control's local turn, onto where it rests
                self._keep_keys(node_id, ("translate", "scale"))
                armature, bone = self._bone(controls[role])
                self._constrain_to(
                    node_id, "COPY_ROTATION", armature, bone, target_space="LOCAL_OWNER_ORIENT", owner_space="LOCAL", mix_mode="REPLACE"
                )
            sized = controls.get(self._sized_by(role))
            if sized is not None:
                target, bone = self._anchor(sized, position=True)
                self._constrain_to(node_id, "COPY_SCALE", target, bone, target_space="WORLD", owner_space="WORLD")
        self._draw_controls(controls, joints)
        self._mark(record, params, joints)

    def _draw_controls(self, controls: Mapping[str, str], joints: Mapping[str, str]) -> None:
        """Draw each control where HumanIK draws it: its own turn on where its parent
        control's joint is solved (Maya's ``alternateGX``, humanik_design.md 9), so an FK
        control rides a limb its effector moved. A hidden bone holds that place for each
        control whose parent stands for a joint (``rig_graph`` :attr:`DRAWN`): it copies the
        control's own channels, and a Child Of carries it by the parent's joint, whatever the
        controls' own object stands at: a person who moves, turns or sizes the reference, or a
        group over the rig, has moved that joint too, and would carry it twice. The control is
        drawn and picked there; nothing reads it. Blender draws a bone at another only by a
        custom shape: a control of none takes :meth:`_outline`. A person turns it about its own
        axes, as Blender has it: about the drawn ones (``use_transform_at_custom_shape``) it
        would turn another way where the two differ."""
        from mathutils import Matrix

        upright = self._g().inverted()
        held = {role: self._bone(node_id) for role, node_id in controls.items()}
        role_of = {(at[0].name_full, at[1]): role for role, at in held.items() if at is not None}
        drawn: Dict[Any, List[Tuple[str, Tuple[Any, str], bool]]] = {}
        for role, at in held.items():
            if at is None:
                continue
            armature, name = at
            parent = armature.data.bones[name].parent
            above = role_of.get((armature.name_full, parent.name)) if parent is not None else None
            joint = self._bone(joints[above]) if above in joints else None
            if joint is not None:
                drawn.setdefault(armature, []).append((name, joint, self._sized_by(above) != self._sized_by(role)))
        outline: Optional[Any] = None
        for armature, pairs in drawn.items():
            made: List[str] = []
            with RigUtils._active_mode(armature, "EDIT"):
                edit = armature.data.edit_bones
                for name, _joint, _sized in pairs:
                    source, bone = edit[name], edit.new(f"{name}.drawn")
                    bone.head, bone.tail, bone.roll, bone.use_deform = source.head.copy(), source.tail.copy(), source.roll, False
                    made.append(bone.name)
            self._track("bones", armature, made)
            for (name, (skeleton, joint), sized), helper in zip(pairs, made):
                RigUtils.hide_bone(armature, helper)
                armature.data.bones[helper]["rig_graph"] = self.DRAWN
                pb, control = armature.pose.bones[helper], armature.pose.bones[name]
                con = RigUtils.add_bone_constraint(armature, helper, "COPY_TRANSFORMS", target=armature, subtarget=name, target_space="LOCAL", owner_space="LOCAL")
                self._track("bone_constraint", pb, con)
                # the joint as solved, times how the control stands from it at rest, times its own channels:
                # its owner told in POSE, a Child Of leaves out where the controls' own object stands (measured)
                at, turn, _size = (upright @ self._world(skeleton) @ skeleton.data.bones[joint].matrix_local).decompose()
                con = RigUtils.add_bone_constraint(armature, helper, "CHILD_OF", target=skeleton, subtarget=joint, owner_space="POSE")
                con.inverse_matrix = Matrix.LocRotScale(at, turn, None).inverted()
                self._track("bone_constraint", pb, con)
                if sized:  # on the hips, whose size is no other's
                    self._track("bone_constraint", pb, RigUtils.add_bone_constraint(armature, helper, "COPY_SCALE", target=armature, subtarget=name))
                self._track("attrs", control, {name: getattr(control, name) for name in ("custom_shape", "custom_shape_transform")})
                control.custom_shape_transform = pb
                if control.custom_shape is None:
                    control.custom_shape = outline = outline or self._outline()

    def _outline(self) -> Any:
        """The shape of a character's controls that have none of their own: the edges of a bone
        as Blender draws one, as long as the bone that wears it. In no collection: the bones
        alone show it. Tagged, tracked."""
        import bpy

        ring = [(0.1, 0.1, 0.1), (0.1, 0.1, -0.1), (-0.1, 0.1, -0.1), (-0.1, 0.1, 0.1)]
        mesh = bpy.data.meshes.new("control")
        mesh.from_pydata([*ring, (0.0, 0.0, 0.0), (0.0, 1.0, 0.0)], [*((k, (k + 1) % 4) for k in range(4)), *((k, end) for k in range(4) for end in (4, 5))], [])
        shape = bpy.data.objects.new(mesh.name, mesh)
        shape["rig_graph"] = self.HELPER
        return self._track("object", None, shape)

    def _mark(self, record: Any, params: Mapping[str, Any], joints: Mapping[str, str]) -> None:
        """Say on the skeleton's armature what Blender has no word for (:attr:`MARK`)."""
        def link(node_id: str) -> Any:
            obj = self._own_object(node_id)
            if obj is not None:
                return NodeUtils.link_to(obj)
            armature, name = self._bone(node_id)
            bone = armature.pose.bones[name]
            if NodeUtils.BONE_WORD_PROP not in bone:
                self._track("mark", bone, NodeUtils.BONE_WORD_PROP)
            return NodeUtils.link_to(bone)

        roles: Dict[str, Dict[str, Any]] = {"moves": {role: link(node_id) for role, node_id in joints.items()}}
        for source in record.sources:
            roles.setdefault(str(source["role"]), {})[str(source["part"])] = link(source["id"])
        armature = self._bone(next(iter(joints.values())))[0]
        armature[self.MARK] = {
            "name": str(params.get("name") or ""),
            "keying": bool(params.get("keying")),
            "definition": dict(params.get("definition") or {}),
            "settings": dict(params.get("settings") or {}),
            "roles": roles,
        }
        self._track("mark", armature, self.MARK)

    @classmethod
    def _reaching(cls, obj: Optional[Any]) -> List[Tuple[float, ...]]:
        """Each ``(reach, turn reach, pull)`` the effector *obj* takes over the scene's
        frames: its own settings, keyed or not; one it was never given is its type's
        default (``ptk.MaNodeTypes``)."""
        import bpy

        if obj is None:
            return []
        rows = ptk.MaNodeTypes.get().rows(NodeUtils.stands_for(obj) or "hikIKEffector")
        curves = {fc.data_path: fc for fc in CoreUtils.animating_fcurves(obj) if fc.data_path in {f'["{n}"]' for n in cls.REACH}}
        scene = bpy.context.scene
        frames = {float(scene.frame_current)}
        if curves:
            first, last = CoreUtils.played_range(scene)
            frames.update(float(f) for f in range(first, last + 1))
            frames.update(k.co[0] for fc in curves.values() for k in fc.keyframe_points)

        def value(name: str, frame: float) -> float:
            fc = curves.get(f'["{name}"]')
            if fc is not None:
                return float(fc.evaluate(frame))
            row = rows.get(name)
            return float(obj.get(name, row[4] if row and row[4] is not None else 0.0))

        return [tuple(value(name, frame) for name in cls.REACH) for frame in sorted(frames)]

    def _keep_keys(self, node_id: str, channels: Sequence[str]) -> None:
        """Leave the keys of *channels* of the joint *node_id* names playing: the solve's,
        where nothing the build makes drives them (:meth:`_mute_target_keys`)."""
        armature, name = self._bone(node_id)
        kept = self._kept.setdefault(self._current or "", [])
        for channel in channels:
            for path in self._KEY_PATHS[channel]:
                kept.extend((armature, f'pose.bones["{name}"].{path}', index) for index in range(4))


class _RigGraphCharacterReading:
    """The extractor's half (``RigGraphExtractor``): a character the build made, read back
    as one ``transform/character`` record where every part of it still is what the build
    makes of its mark (:meth:`_RigGraphCharacterInternal._drives`): each turned joint's one
    Copy Rotation from its control, each part's program.
    Where one is not, the character is read as its parts and ``notices`` says which."""

    def _fold_characters(self, objects: Sequence[Any]) -> None:
        mark = _RigGraphCharacterInternal.MARK

        def fold(obj: Any) -> None:
            try:
                self._fold_character(obj, obj[mark].to_dict())
            except ptk.RigRefusal as error:
                name = str(obj[mark].get("name") or obj.name)
                self.notices.append(f"The HumanIK character {name} arrives as its parts, not as HumanIK: {error}.")

        self._one_by_one((obj for obj in objects if obj.type == "ARMATURE" and mark in obj.keys()), "the HumanIK character", fold)

    def _fold_character(self, armature: Any, mark: Mapping[str, Any]) -> None:
        """Read the character *mark* says of *armature*; raises ``ptk.RigRefusal`` saying the
        first part that is not as the build makes it, having spent nothing."""
        import bpy

        built, hik = _RigGraphCharacterInternal, ptk.MaHumanIk
        nodes: Dict[str, Dict[str, Any]] = {}
        for group, held in (mark.get("roles") or {}).items():
            found = NodeUtils.linked(held)
            gone = sorted(set(held) - set(found[1] if found else ()))
            if gone:
                raise ptk.RigRefusal(f"its {group} {', '.join(gone)} no longer there")
            nodes[group] = found[1]
        moves, controls, effectors = (nodes.get(group, {}) for group in ("moves", "control", "effector"))
        if not moves or any(getattr(pb, "id_data", None) is not armature for pb in moves.values()):
            raise ptk.RigRefusal("its joints are no longer its skeleton's")
        reaching = {part: built._reaching(obj) for part, obj in effectors.items()}
        how = hik.driven_by(list(moves), list(controls), reaching, mark.get("settings"))
        drivers = [fc for fc in (armature.animation_data.drivers if armature.animation_data else ()) if not fc.mute]
        moved = lambda pb: [fc for fc in drivers if fc.data_path.startswith((f'pose.bones["{pb.name}"].rotation', f'pose.bones["{pb.name}"].location'))]  # noqa: E731
        drives = built._drives(how, [role for role, word in how.items() if word == hik.PROGRAM and moved(moves[role])])
        provenance: List[str] = []
        spent, consumed, hosts = [], [], {}  # each once, as they come

        def only(role: str, pb: Any, *types: str) -> List[Any]:
            held = [con for con in RigUtils.rig_constraints(pb) if not con.mute]
            sizes = [con for con in held if con.type == "COPY_SCALE"]  # none, as an older file landed
            if [con.type for con in held if con not in sizes] != list(types) or len(sizes) > 1:
                raise ptk.RigRefusal(f"{pb.name} holds {[con.type for con in held] or 'no constraint'} where its build holds {list(types) or 'none'}")
            for con in held:
                provenance.append(f"{con.type}:{pb.id_data.name}:{pb.name}.{con.name}")
                spent.append((pb.id_data.name_full, pb.name, con.name))
            for con in sizes:
                copies(pb, con, controls.get(built._sized_by(role)), ("WORLD", "WORLD"))
            return [con for con in held if con not in sizes]

        def copies(pb: Any, con: Any, target: Any, spaces: Tuple[str, str], mix: Optional[str] = None) -> None:
            obj, bone = (target.id_data, target.name) if isinstance(target, bpy.types.PoseBone) else (target, "")
            said = (con.target, con.subtarget, con.target_space, con.owner_space)
            if said != (obj, bone, *spaces) or abs(con.influence - 1.0) > 1e-9 or (mix and con.mix_mode != mix):
                got = con.subtarget or getattr(con.target, "name", "nothing")
                raise ptk.RigRefusal(f"{pb.name}'s {con.name} copies {got} otherwise than its build copies {bone or obj.name}")

        for role, pb in moves.items():
            drive = drives[role]
            if drive in (built.PROGRAM, built.KEYS):
                only(role, pb)
                for fc in moved(pb) if drive == built.PROGRAM else ():
                    held = [var.targets[0].id for var in fc.driver.variables]
                    lead = [self._program_host(obj) for obj in held]
                    if not held or None in lead:
                        raise ptk.RigRefusal(f"{pb.name} is moved by a driver no program of its build feeds")
                    hosts.update(dict.fromkeys(lead))
                    consumed.append((armature.name_full, fc.data_path))
                    provenance.append(f"driver:{armature.name}.{fc.data_path}[{fc.array_index}]")
            elif drive == built.PLACED:
                held = controls.get("Hips")
                if held is None:
                    raise ptk.RigRefusal(f"{pb.name} has no control of the hips to stand where")
                copies(pb, only(role, pb, "COPY_LOCATION")[0], held, ("WORLD", "WORLD"))
            else:
                control = controls.get(role)
                if control is None:
                    raise ptk.RigRefusal(f"{pb.name} has no control to turn as")
                copies(pb, only(role, pb, "COPY_ROTATION")[0], control, ("LOCAL_OWNER_ORIENT", "LOCAL"), "REPLACE")
        unseen = set()
        for host in hosts:
            carriers = [obj for obj in bpy.data.objects if any(c.type == "GEOMETRY_ATTRIBUTE" and c.target is host for c in obj.constraints)]
            unseen.update(obj.name_full for obj in (host, *carriers))
            provenance.append(f"program:{host.name}")
        # committed whole: nothing is spent of a character read as its parts
        self._spent.update(spent)
        self._consumed.update(consumed)
        self._unseen.update(unseen)
        for kind in [entry.split(":", 1)[0] for entry in provenance]:
            if kind != "program":
                self._count(kind)
        node = lambda thing: self._ensure_node(thing) if isinstance(thing, bpy.types.Object) else self._ensure_bone(thing.id_data, thing.bone)  # noqa: E731
        sources = [{"id": node(thing), "role": group, "part": part} for group in ("joint", "control", "effector") for part, thing in nodes.get(group, {}).items()]
        params = {key: mark.get(key) for key in ("name", "definition", "keying", "settings")}
        params["keying"] = bool(params["keying"])
        target = {"chain": [node(pb) for pb in moves.values()], "parts": list(moves), "channels": ["translate", "rotate", "scale"]}
        self._emit("transform", "character", target, sources, params, provenance)

    @staticmethod
    def _program_host(obj: Any) -> Optional[Any]:
        """The object whose program *obj* carries an output of (a Geometry Attribute
        constraint reading its points' ``O``), else ``None``."""
        con = next((c for c in getattr(obj, "constraints", ()) if c.type == "GEOMETRY_ATTRIBUTE" and not c.mute and c.attribute_name == "O"), None)
        return con.target if con is not None else None
