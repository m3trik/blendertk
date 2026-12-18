# !/usr/bin/python
# coding=utf-8
"""Read a Blender rig into a RigGraph -- the Blender side of phase 2.

The twin of ``ptk.MaReading.graph``, which reads a Maya rig from its file. Object constraints,
pose-bone constraints and drivers become records in the schema's five shapes
(``.claude/RIG_GRAPH_SCHEMA.md``); anything that drives the scene but has no
op is emitted as ``opaque`` rather than skipped, so ``RigGraph.coverage()`` --
not the plan's severity -- is what says the graph is complete.

Identity is the payload's prim path, ``UsdUtils.export_prim_path`` (the parent
chain, each name spelled the way Blender's USD exporter writes it); a bone's id
is its armature's path plus the bone name, which is what the Maya builder
resolves to a joint.

``import bpy`` is deferred into the call bodies (no import side effects), so
the surface resolves under headless ``--background`` and in plain-venv tests.
"""

from __future__ import annotations

import math
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import pythontk as ptk

from blendertk.rig_utils._rig_graph_networks import _RigGraphNetworksInternal


class _RigGraphExtractorInternal:
    """Readers: one per driver shape, plus identity and census helpers."""

    #: Blender constraint type -> the channels a ``blend`` record writes.
    _BLEND_TYPES: Dict[str, Tuple[str, ...]] = {
        "CHILD_OF": ("translate", "rotate"),
        "COPY_TRANSFORMS": ("translate", "rotate"),
        "COPY_LOCATION": ("translate",),
        "COPY_ROTATION": ("rotate",),
        "COPY_SCALE": ("scale",),
    }
    _AIM_TYPES: Tuple[str, ...] = ("TRACK_TO", "DAMPED_TRACK", "LOCKED_TRACK")
    #: Blender track / up enums -> the record's local axis vectors.
    _AXIS: Dict[str, List[float]] = {
        "X": [1.0, 0.0, 0.0],
        "Y": [0.0, 1.0, 0.0],
        "Z": [0.0, 0.0, 1.0],
        "NEGATIVE_X": [-1.0, 0.0, 0.0],
        "NEGATIVE_Y": [0.0, -1.0, 0.0],
        "NEGATIVE_Z": [0.0, 0.0, -1.0],
    }
    _CHANNEL_OF: Dict[Tuple[str, Optional[int]], str] = {
        ("location", 0): "translate.x",
        ("location", 1): "translate.y",
        ("location", 2): "translate.z",
        ("rotation_euler", 0): "rotate.x",
        ("rotation_euler", 1): "rotate.y",
        ("rotation_euler", 2): "rotate.z",
        ("scale", 0): "scale.x",
        ("scale", 1): "scale.y",
        ("scale", 2): "scale.z",
        ("hide_viewport", 0): "visibility",
    }
    _VAR_CHANNEL: Dict[str, str] = {
        "LOC_X": "translate.x",
        "LOC_Y": "translate.y",
        "LOC_Z": "translate.z",
        "ROT_X": "rotate.x",
        "ROT_Y": "rotate.y",
        "ROT_Z": "rotate.z",
        "SCALE_X": "scale.x",
        "SCALE_Y": "scale.y",
        "SCALE_Z": "scale.z",
    }
    _LINEAR_RE = re.compile(
        r"^\s*(?P<v>[A-Za-z_]\w*)\s*\*\s*(?P<k>-?\d+(?:\.\d+)?)\s*(?:\+\s*(?P<b>-?\d+(?:\.\d+)?))?\s*$"
    )

    #: ``params.geometry`` of a ``points/skin`` record, by object type.
    _GEOMETRY_KIND: Dict[str, str] = {
        "MESH": "mesh",
        "CURVE": "curve",
        "CURVES": "curve",
        "SURFACE": "surface",
        "LATTICE": "lattice",
    }

    def __init__(self) -> None:
        self._nodes: Dict[str, Dict[str, Any]] = {}
        self._records: List[Dict[str, Any]] = []
        self._census: Dict[str, int] = {}

    # ------------------------------------------------------------ identity
    def _id(self, obj: Any) -> str:
        from blendertk.env_utils.usd import UsdUtils

        return UsdUtils.export_prim_path(obj)

    def _bone_id(self, armature: Any, bone_name: str) -> str:
        from blendertk.env_utils.usd import UsdUtils

        return f"{self._id(armature)}/{UsdUtils.sanitize_prim_name(bone_name)}"

    def _anchor_id(self, target: Any, subtarget: str = "") -> Optional[str]:
        """The id a constraint's target names: an object, or one of an
        armature's bones when ``subtarget`` is set."""
        if target is None:
            return None
        if (
            subtarget
            and getattr(getattr(target, "data", None), "bones", None) is not None
        ):
            self._ensure_node(target)
            bone = target.data.bones.get(subtarget)
            if bone is not None:
                return self._ensure_bone(target, bone)
        return self._ensure_node(target)

    # ---------------------------------------------------------------- nodes
    def _ensure_node(self, obj: Any) -> str:
        node_id = self._id(obj)
        if node_id in self._nodes:
            return node_id
        if obj.parent is not None:
            self._ensure_node(obj.parent)
        kind = {
            "ARMATURE": "transform",
            "EMPTY": "locator",
            "CURVE": "curve",
            "MESH": "mesh",
            "LATTICE": "lattice",
        }.get(getattr(obj, "type", ""), "transform")
        rest = {
            "translate": [float(v) for v in obj.location],
            "rotate": [float(v) for v in obj.rotation_euler],
            "scale": [float(v) for v in obj.scale],
            "rotate_order": str(obj.rotation_mode).lower()
            if obj.rotation_mode in ("XYZ", "XZY", "YXZ", "YZX", "ZXY", "ZYX")
            else "xyz",
        }
        self._nodes[node_id] = {
            "id": node_id,
            "path": obj.name,
            "kind": kind,
            "rest": rest,
        }
        return node_id

    def _ensure_bone(self, armature: Any, bone: Any) -> str:
        node_id = self._bone_id(armature, bone.name)
        if node_id in self._nodes:
            return node_id
        self._ensure_node(armature)
        if bone.parent is not None:
            self._ensure_bone(armature, bone.parent)
        head = bone.head_local
        self._nodes[node_id] = {
            "id": node_id,
            "path": f"{armature.name}:{bone.name}",
            "kind": "joint",
            "rest": {
                "translate": [float(v) for v in head],
                "rotate": [0.0, 0.0, 0.0],
                "scale": [1.0, 1.0, 1.0],
                "rotate_order": "xyz",
            },
        }
        return node_id

    def _ensure_attr(self, obj: Any, name: str) -> None:
        node_id = self._ensure_node(obj)
        if name in ("location", "rotation_euler", "scale", "hide_viewport"):
            return
        value = obj.get(name)
        entry: Dict[str, Any] = {"type": "float", "keyable": True}
        if isinstance(value, (int, float)):
            entry["default"] = float(value)
        try:
            ui = obj.id_properties_ui(name).as_dict()
            for key in ("min", "max"):
                if key in ui:
                    entry[key] = ui[key]
        except (AttributeError, TypeError, KeyError):
            pass
        self._nodes[node_id].setdefault("attrs", {})[name] = entry

    # -------------------------------------------------------------- records
    def _emit(
        self,
        shape: str,
        op: str,
        target: Any,
        sources: List[Dict[str, Any]],
        params: Dict[str, Any],
        provenance: List[str],
    ) -> Dict[str, Any]:
        record = {
            "id": f"rec_{len(self._records) + 1:03d}",
            "shape": shape,
            "op": op,
            "target": target,
            "sources": sources,
            "params": params,
            "provenance": provenance,
        }
        self._records.append(record)
        return record

    def _opaque(self, node_type: str, node: str, target_ids: Iterable[str]) -> None:
        ids = [i for i in dict.fromkeys(target_ids) if i]
        if not ids:
            return
        self._emit(
            "opaque",
            "opaque",
            {"ids": ids},
            [],
            {"origin": {"app": "blender", "node_type": node_type, "node": node}},
            [f"{node_type}:{node}"],
        )

    def _count(self, node_type: str) -> None:
        self._census[node_type] = self._census.get(node_type, 0) + 1

    # ---- constraints ------------------------------------------------------
    def _read_constraints(
        self, owner: Any, constraints: Any, owner_id: str, owner_label: str
    ) -> None:
        """Every unmuted constraint on an object or pose bone."""
        blends: Dict[Tuple[str, ...], Dict[str, Any]] = {}
        stacked: List[Dict[str, Any]] = []
        constraints = [con for con in constraints if not con.mute]
        # A space helper both a place and a turn are copied off is one parent
        # constraint's space, read once.
        copied: Dict[Any, set] = {}
        for con in constraints:
            if getattr(con, "target", None) is not None and self._is_space(con.target):
                copied.setdefault(con.target, set()).add(con.type)
        both = {"COPY_LOCATION", "COPY_ROTATION"}
        whole = {helper for helper, kinds in copied.items() if both <= kinds}
        read: Dict[Any, Dict[str, Any]] = {}
        for con in constraints:
            self._count(con.type)
            provenance = [f"{con.type}:{owner_label}.{con.name}"]
            target, subtarget = (
                getattr(con, "target", None),
                getattr(con, "subtarget", ""),
            )
            helper, rides = target, False
            joined = helper in whole and con.type in both
            if joined and helper in read:
                read[helper]["provenance"].extend(provenance)
                continue
            offset = con.type == "CHILD_OF" or bool(getattr(con, "use_offset", False))
            stands = (
                next((c for c in target.constraints if c.type == "COPY_LOCATION"), None)
                if target is not None and self._is_space(target)
                else None
            )
            if stands is not None and stands.target is not None:
                # A builder POINT HELPER: the space is what it stands on.
                self._count(stands.type)
                provenance.append(f"{stands.type}:{target.name}.{stands.name}")
                subtarget, target, offset = stands.subtarget, stands.target, True
            # A builder SPACE HELPER (the Maya-semantics blend), or a re-pointed
            # bone's frame: the space is what it rides and the offset it holds is
            # the record's maintain_offset -- fold each back so the graph names the
            # rig, not the plumbing.
            while target is not None and target.get("rig_graph") in {"space", "frame"} and target.parent is not None:
                rides = rides or self._is_space(target)
                subtarget = target.parent_bone if target.parent_type == "BONE" else ""
                target, offset = target.parent, True
            target_id = self._anchor_id(target, subtarget)
            if con.type in self._BLEND_TYPES and target_id:
                # Maya says "one parentConstraint, N targets"; Blender says it as N
                # stacked constraints on the owner. Same intent: ONE blend record.
                channels = self._BLEND_TYPES["CHILD_OF" if joined else con.type]
                record = blends.get(channels)
                if record is None:
                    record = blends[channels] = self._emit(
                        "transform",
                        "blend",
                        {"id": owner_id, "channels": list(channels)},
                        [],
                        {
                            # What rides a space is placed by its turn too.
                            "compose": "matrix"
                            if con.type in ("CHILD_OF", "COPY_TRANSFORMS")
                            or rides and "translate" in channels
                            else "independent",
                            "maintain_offset": offset,
                        },
                        [],
                    )
                    if con.type != "CHILD_OF":
                        stacked.append(record)
                if joined:
                    read[helper] = record
                record["sources"].append(
                    {"id": target_id, "role": "space", "weight": float(con.influence)}
                )
                record["provenance"].extend(provenance)
            elif con.type in self._AIM_TYPES and target_id:
                params: Dict[str, Any] = {
                    "aim_axis": self._AXIS[str(con.track_axis).replace("TRACK_", "")],
                }
                if con.type == "TRACK_TO":
                    params["up_axis"] = self._AXIS[str(con.up_axis).replace("UP_", "")]
                    params["up_ref"] = {"kind": "axis", "vector": [0.0, 0.0, 1.0]}
                self._emit(
                    "transform",
                    "aim",
                    {"id": owner_id, "channels": ["rotate"]},
                    [
                        {
                            "id": target_id,
                            "role": "target",
                            "weight": float(con.influence),
                        }
                    ],
                    params,
                    provenance,
                )
            elif con.type == "FOLLOW_PATH" and target_id:
                self._emit(
                    "transform",
                    "path",
                    {"id": owner_id, "channels": ["translate", "rotate"]},
                    [{"id": target_id, "role": "curve"}],
                    {
                        "u": float(getattr(con, "offset_factor", 0.0)),
                        "follow": bool(con.use_curve_follow),
                        "front_axis": str(con.forward_axis)
                        .replace("FORWARD_", "")
                        .lower()[-1],
                        "up_axis": str(con.up_axis).replace("UP_", "").lower()[-1],
                        "bank": False,
                    },
                    provenance,
                )
            elif con.type == "SPLINE_IK" and target_id:
                chain, tip = self._chain(owner, int(con.chain_count))
                self._emit(
                    "transform",
                    "spline_ik",
                    {"chain": chain, "channels": ["rotate"]},
                    [{"id": target_id, "role": "curve"}],
                    # Blender's Spline IK turns nothing: no roll, no twist.
                    {"twist": {"distribution": "linear", "roll": 0.0, "start": 0.0, "end": 0.0}, **tip},
                    provenance,
                )
            elif con.type == "IK" and target_id:
                sources = [{"id": target_id, "role": "goal"}]
                pole = self._anchor_id(
                    getattr(con, "pole_target", None),
                    getattr(con, "pole_subtarget", ""),
                )
                if pole:
                    sources.append({"id": pole, "role": "pole"})
                chain, tip = self._chain(owner, int(con.chain_count))
                self._emit(
                    "transform",
                    "ik",
                    {"chain": chain, "channels": ["rotate"]},
                    sources,
                    {"solver": "rotate_plane", "twist": 0.0, **tip},
                    provenance,
                )
            else:
                self._opaque(con.type, f"{owner_label}.{con.name}", [owner_id])
        # Stacked copies lerp one onto the last: what each is left with is its
        # weight in the mean a record states.
        for record in stacked:
            left = 1.0
            for source in reversed(record["sources"]):
                source["weight"], left = source["weight"] * left, left * (1.0 - source["weight"])

    @staticmethod
    def _is_space(node: Any) -> bool:
        """Whether *node* is the helper a built blend copies its space off."""
        return node.get("rig_graph") == "space"

    def _chain(self, pose_bone: Any, count: int) -> Tuple[List[str], Dict[str, Any]]:
        """The joints a solver on *pose_bone* turns, ``count`` of them (0 = to the root),
        and the one that stands where it ends; where none does, ``{"tip": the end in the
        last joint's own axes}``."""
        armature = pose_bone.id_data
        chain, cur = [], pose_bone.bone
        while cur is not None and (count <= 0 or len(chain) < count):
            chain.append(self._ensure_bone(armature, cur))
            cur = cur.parent
        chain.reverse()
        bone = pose_bone.bone
        near = bone.length * 1e-4
        ends = [kid for kid in bone.children if (kid.head_local - bone.tail_local).length <= near]
        if ends:
            return [*chain, self._ensure_bone(armature, ends[0])], {}
        return chain, {"tip": [0.0, float(bone.length), 0.0]}

    # ---- drivers ----------------------------------------------------------
    def _read_drivers(self, obj: Any) -> None:
        anim = getattr(obj, "animation_data", None)
        if anim is None:
            return
        drivers = [fc for fc in anim.drivers if not fc.mute]
        # The viewport's flag and the render's, driven alike, are one visibility.
        flags = [fc for fc in drivers if fc.data_path in _RigGraphNetworksInternal.HIDE_FLAGS]
        alike = len(flags) == 2 and self._driven_by(flags[0]) == self._driven_by(flags[1])
        for fc in drivers:
            self._count("driver")
            if alike and fc.data_path == "hide_render":
                continue  # in the provenance of the viewport's
            label = f"{obj.name}.{fc.data_path}[{fc.array_index}]"
            labels = [f"driver:{label}"]
            if alike and fc.data_path == "hide_viewport":
                labels.append(f"driver:{obj.name}.hide_render[0]")
            channel = self._CHANNEL_OF.get((fc.data_path, fc.array_index))
            if channel is None and fc.data_path.startswith('["'):
                channel = fc.data_path[2:-2]
            target_plug = f"{self._ensure_node(obj)}.{channel}" if channel else None
            variables = list(fc.driver.variables)
            source_plug = self._var_plug(variables[0]) if len(variables) == 1 else None
            if target_plug is None or source_plug is None:
                self._opaque("driver", label, [self._ensure_node(obj)])
                continue
            role = variables[0].name
            points = [tuple(k.co) for k in fc.keyframe_points]
            # Blender 5.1 seeds every new driver F-curve with two IDENTITY
            # keyframes (measured); only a curve off the y = x line is a remap.
            if len(points) == 2 and all(abs(x - y) < 1e-9 for x, y in points):
                points = []
            expr = (
                fc.driver.expression.strip() if fc.driver.type == "SCRIPTED" else role
            )
            sign, base = 1.0, 0.0
            if channel == "visibility":
                expr, sign, base, points = self._as_shown(expr, points)
            if len(points) >= 2 and expr == role:
                interp = (
                    "linear"
                    if all(k.interpolation == "LINEAR" for k in fc.keyframe_points)
                    else "bezier"
                )
                # What shows is what hides, upside down.
                way = 0.0 if interp == "linear" else -1.0 if channel == "visibility" else 1.0
                tangents = [[way * angle for angle in ways] for ways in self._tangents(fc)]
                self._emit(
                    "channel",
                    "curve",
                    target_plug,
                    [{"plug": source_plug, "role": "a"}],
                    {
                        "points": [[float(x), float(y), *ways] for (x, y), ways in zip(points, tangents)],
                        "interp": interp,
                    },
                    labels,
                )
                continue
            match = self._LINEAR_RE.match(expr)
            if match and match.group("v") == role and not points:
                self._emit(
                    "channel",
                    "linear",
                    target_plug,
                    [{"plug": source_plug, "role": "a"}],
                    {
                        "scale": sign * float(match.group("k")),
                        "offset": sign * float(match.group("b") or 0.0) + base,
                    },
                    labels,
                )
                continue
            if expr == role and not points:
                self._emit(
                    "channel",
                    "linear",
                    target_plug,
                    [{"plug": source_plug, "role": "a"}],
                    {"scale": sign, "offset": base},
                    labels,
                )
                continue
            self._opaque("driver", label, [self._ensure_node(obj)])

    @staticmethod
    def _tangents(fc: Any) -> List[Tuple[float, float]]:
        """The way *fc* goes into and out of each of its keys, as a ``curve`` states one:
        an angle whose tangent is the slope over the frames in a second."""
        import bpy

        render, keys = bpy.context.scene.render, fc.keyframe_points
        fps = render.fps / (render.fps_base or 1.0)

        def angle(a: Any, b: Any) -> float:
            return math.degrees(math.atan((b[1] - a[1]) / (b[0] - a[0]) / fps)) if b[0] != a[0] else 0.0

        spans = [
            (angle(a.co, b.co),) * 2 if a.interpolation == "LINEAR" else (angle(a.co, a.handle_right), angle(b.handle_left, b.co))
            for a, b in zip(keys, keys[1:])
        ]
        return list(zip([0.0, *(into for _out, into in spans)], [*(out for out, _into in spans), 0.0]))

    @staticmethod
    def _driven_by(fc: Any) -> Tuple[Any, ...]:
        """What a driver computes, as comparable data."""
        return (
            fc.driver.type,
            fc.driver.expression,
            [
                (v.name, v.type, [(t.id, t.bone_target, t.data_path, t.transform_type, t.transform_space) for t in v.targets])
                for v in fc.driver.variables
            ],
            [(tuple(k.co), k.interpolation) for k in fc.keyframe_points],
        )

    @staticmethod
    def _as_shown(
        expr: str, points: List[Tuple[float, ...]]
    ) -> Tuple[str, float, float, List[Tuple[float, ...]]]:
        """A hide flag's driver as what SHOWS the object: ``(expression, scale,
        offset, remap points)``. What the builder wrote is undone as written
        (its test, :attr:`HIDDEN`; its curve, which passes 1 where the source's
        is under a half), and any other driver is 1 minus its value."""
        if points:
            whole = 1.5 if max(y for _x, y in points) > 1.0 else 1.0
            return expr, 1.0, 0.0, [(x, whole - y) for x, y in points]
        head, tail = _RigGraphNetworksInternal.HIDDEN.split("{}")
        if expr.startswith(head) and expr.endswith(tail):
            return expr[len(head) : -len(tail)], 1.0, 0.0, points
        return expr, -1.0, 1.0, points

    # ---- deformer bindings --------------------------------------------------
    def _read_skin(self, obj: Any) -> None:
        """An ARMATURE modifier -> one ``points/skin`` record: the BINDING
        (which bones deform this object -- the deform bones its vertex groups
        name, or every deform bone when it has none), never the weights, which
        travel with the carrier. Mirror of the Maya extractor's skinCluster
        reader: the deformer edge is a graph edge, so a rig whose skin did not
        travel is incomplete rather than "complete" at its controls (schema
        15.6)."""
        for mod in getattr(obj, "modifiers", ()):
            if mod.type != "ARMATURE" or mod.object is None:
                continue
            self._count("armature_modifier")
            armature = mod.object
            groups = {g.name for g in getattr(obj, "vertex_groups", ())}
            bones = [
                b
                for b in armature.data.bones
                if b.use_deform and (not groups or b.name in groups)
            ]
            label = f"{obj.name}.{mod.name}"
            if not bones:
                self._opaque("armature_modifier", label, [self._ensure_node(obj)])
                continue
            self._emit(
                "points",
                "skin",
                {"id": self._ensure_node(obj), "points": "all"},
                [
                    {"id": self._ensure_bone(armature, b), "role": "influence"}
                    for b in bones
                ],
                {"geometry": self._GEOMETRY_KIND.get(obj.type, "mesh")},
                [f"armature_modifier:{label}"],
            )

    def _var_plug(self, var: Any) -> Optional[str]:
        """``<id>.<channel>`` for a one-target driver variable, or None."""
        target = var.targets[0]
        source = getattr(target, "id", None)
        if source is None:
            return None
        if var.type == "TRANSFORMS":
            channel = self._VAR_CHANNEL.get(str(target.transform_type))
            return f"{self._ensure_node(source)}.{channel}" if channel else None
        if var.type == "SINGLE_PROP":
            path = str(target.data_path)
            if path.startswith('["') and path.endswith('"]'):
                name = path[2:-2]
                self._ensure_attr(source, name)
                return f"{self._ensure_node(source)}.{name}"
            parsed = re.match(r"^(location|rotation_euler|scale)\[(\d)\]$", path)
            if parsed:
                channel = self._CHANNEL_OF.get((parsed.group(1), int(parsed.group(2))))
                return f"{self._ensure_node(source)}.{channel}" if channel else None
        return None


class RigGraphExtractor(_RigGraphExtractorInternal, ptk.HelpMixin):
    """Extract a Blender scene's rig logic into a RigGraph document (plain dict).

    Example:
        >>> data = RigGraphExtractor().extract()
        >>> graph = ptk.RigGraph.from_dict(data)
        >>> graph.problems(), graph.coverage()["unaccounted"]
        ([], 0)
    """

    def extract(self, objects: Optional[Sequence[Any]] = None) -> Dict[str, Any]:
        """Read the scene's constraints and drivers into a RigGraph envelope.

        Parameters:
            objects: The objects to read; every object in ``bpy.data`` when
                omitted (a driver outside a selection still moves what is
                inside it, and a partial census cannot promise coverage).

        Returns:
            dict: A ``RigGraph`` document whose ``source.census`` counts every
                constraint type and driver read, each of which appears in some
                record's ``provenance``.
        """
        import bpy

        self._nodes.clear()
        self._records.clear()
        self._census = {}
        for obj in list(objects) if objects is not None else list(bpy.data.objects):
            if obj.type == "ARMATURE" and obj.get("rig_graph") == "helper":
                continue  # a builder's curve skin: what it blends is the curve's, stated there
            if self._is_space(obj):
                continue  # read with what copies it
            owner_id = None
            if obj.constraints:
                owner_id = self._ensure_node(obj)
                self._read_constraints(obj, obj.constraints, owner_id, obj.name)
            if obj.type == "ARMATURE":
                for pb in obj.pose.bones:
                    if pb.constraints:
                        self._read_constraints(
                            pb,
                            pb.constraints,
                            self._ensure_bone(obj, pb.bone),
                            f"{obj.name}:{pb.name}",
                        )
            self._read_drivers(obj)
            self._read_skin(obj)
        scene = bpy.context.scene
        return {
            "version": 1,
            "source": {
                "app": "blender",
                "app_version": bpy.app.version_string,
                "up_axis": "z",
                "linear_unit": "m",
                "angular_unit": "rad",
                "fps": float(scene.render.fps / (scene.render.fps_base or 1.0)),
                "frame_range": [float(scene.frame_start), float(scene.frame_end)],
                "rest_frame": float(scene.frame_current),
                "census": dict(self._census),
            },
            "nodes": list(self._nodes.values()),
            "records": list(self._records),
        }

    def has_rig_logic(self, scope: Optional[Sequence[Any]] = None) -> bool:
        """Whether rig logic moves anything in *scope* (default: the scene): an
        unmuted constraint, on an object or a bone, or a driver. A skin alone is not
        rig logic: the carrier ships it. The cheap question a send asks before it
        offers to transfer the rig. Twin of mayatk's."""
        import bpy

        for obj in bpy.data.objects if scope is None else scope:
            anim = getattr(obj, "animation_data", None)
            if anim is not None and any(not curve.mute for curve in anim.drivers):
                return True
            for holder in (obj, *(obj.pose.bones if obj.pose else ())):
                if any(not constraint.mute for constraint in holder.constraints):
                    return True
        return False

    def section(self, frames: Sequence[float]) -> Dict[str, Any]:
        """The ``rig`` section (schema 15.3) of a write that samples *frames*: what a
        consumer builds this scene's rig from, and verifies it against. Twin of
        mayatk's, which says what each part is for.

        Parameters:
            frames: The frames the write samples: its range's ends, or the frame a
                static write is made at.

        Returns:
            dict: ``graph``, ``coverage``, ``verify_samples`` (``{node id: {frame:
            [x, y, z]}}``) and ``verify_axes`` (``{node id: {frame: [x axis, y axis,
            z axis]}}``), in Blender's world axes and units.
        """
        import bpy

        from blendertk import AnimUtils

        data = self.extract()
        graph = ptk.RigGraph.from_dict(data)
        targets = {i for record in graph.records for i in record.target_ids()}
        # A node a record only reads is sampled at the first frame alone: what each
        # node's landing is measured against (schema 15.14).
        read = {i for record in graph.records for i in record.node_ids()} - targets
        found = {n["id"]: self._owner(n.get("path")) for n in data["nodes"] if n["id"] in targets | read}
        found = {node_id: owner for node_id, owner in found.items() if owner is not None}
        samples: Dict[str, Dict[str, List[float]]] = {}
        axes: Dict[str, Dict[str, List[List[float]]]] = {}
        scene = bpy.context.scene
        now, part = scene.frame_current, scene.frame_subframe
        # A hidden object is not evaluated, and a rig's own are routinely hidden.
        with AnimUtils.evaluable_override({obj for obj, _bone in found.values()}):
            try:
                for index, frame in enumerate(frames):
                    scene.frame_set(int(round(frame)))
                    for node_id, (obj, bone) in sorted(found.items()):
                        if index and node_id in read:
                            continue
                        matrix = obj.matrix_world @ bone.matrix if bone else obj.matrix_world
                        if node_id in targets:
                            samples.setdefault(node_id, {})[str(frame)] = list(matrix.translation)
                        axes.setdefault(node_id, {})[str(frame)] = [list(matrix.col[i][:3]) for i in range(3)]
            finally:
                scene.frame_set(now, subframe=part)
        return {"graph": data, "coverage": graph.coverage(), "verify_samples": samples, "verify_axes": axes}

    @staticmethod
    def _owner(path: Optional[str]) -> Optional[Tuple[Any, Any]]:
        """``(object, pose bone or None)`` of a node's *path* -- an object's name, or
        ``armature:bone`` -- or ``None`` when it is gone."""
        import bpy

        obj = bpy.data.objects.get(path or "")
        if obj is not None:
            return obj, None
        name, _sep, bone = (path or "").rpartition(":")
        obj = bpy.data.objects.get(name)
        bone = obj.pose.bones.get(bone) if obj is not None and obj.pose else None
        return (obj, bone) if bone is not None else None
