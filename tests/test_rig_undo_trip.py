# coding=utf-8
"""Every rig a build makes, taken back, leaves the scene as it was: what no list of edits can
say of itself. A builder tells each edit it makes (``_rig_graph_undo``), Blender makes some no
line asks for (a curve a Spline IK runs on becomes a path), and one never told is left behind
in silence. So each scene is read whole, setting by setting, before its rig is built and after
all of it is taken back, the newest first and then the oldest first. And one a second rig plays
by, told as the first's alone, goes with the first: so every other rig is taken back before the
rest, and what the rest made is held to how it stood.

The Maya scenes were written by Maya (``pythontk/tests/fixtures``).

Run: blender -b --factory-startup --python blendertk/tests/test_rig_undo_trip.py [-- <scene> ...]
"""

import copy
import gzip
import os
import shutil
import sys
import tempfile
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
for _repo in ("pythontk", "uitk", "blendertk"):
    sys.path.insert(0, os.path.join(ROOT, _repo))
FIXTURES = os.path.join(ROOT, "pythontk", "tests", "fixtures")

#: One of each way a rig is made: constraints and their weights, paths, chains on curves, IK and
#: its pole, places and shears told by empties, drivers on joints, numbers, materials and what is shown.
#: From ``ma_laid`` on, the fewest that meet the edits the rest never make: pistons on one stand, bones
#: turned by an IK, a character's reach, a spline's twist, a pin, helpers sized by what they are bound
#: to, a loop of aims parted, turns mixed angle by angle, a shape's slider, a constraint's number that
#: several read; and what no file here has, made here (``made_here``).
SCENES = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else (
    "ma_shares ma_shared_path ma_paths ma_spline_part ma_stretches ma_z_up_pole ma_placed_reads ma_place_reads ma_sheared_places ma_matrix_sums "
    "ma_driven_joints ma_driven_numbers ma_driven_maps ma_driven_shader ma_shown ma_mirrored "
    "ma_laid ma_paths_over ma_pistons ma_units ma_turned_ik ma_pins ma_spline_twist ma_bound_sizes ma_facing ma_angles ma_driven_shapes "
    "ma_numbers_read ma_dials_read ma_own_reads ma_limits_played humanik_walk made_here"
).split()

lines = []


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}" + (f" -- {detail}" if detail != "" and not cond else ""))


tmp = tempfile.mkdtemp(prefix="btk_undo_trip_")
try:
    import bpy
    import pythontk as ptk
    from mathutils import Matrix

    from blendertk.anim_utils._anim_utils import AnimUtils
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport
    from blendertk.rig_utils._rig_graph_undo import HeldPart
    from blendertk.rig_utils._rig_utils import RigUtils
    from blendertk.rig_utils.rig_graph_build import RigGraphBuilder

    #: What Blender works out, or what says nothing of the scene.
    WORKED = frozenset(
        "rna_type name name_full original id_data preview asset_data library override_library library_weak_reference session_uid users tag use_extra_user is_active active active_index select "
        "select_head select_tail select_control_point is_evaluated is_valid is_runtime_data is_missing is_library_indirect is_from_instancer is_instancer is_editable is_embedded_data execution_time "
        "matrix_world matrix matrix_channel matrix_local matrix_basis bound_box dimensions head tail center length vector x_axis y_axis z_axis head_local tail_local head_radius tail_radius basename "
        "error_location error_rotation children children_recursive users_collection particle_systems show_expanded cycles motion_path animation_data node_warnings internal_links "
        "pose data bones edit_bones collections collections_all vertices edges loops polygons loop_triangles loop_triangle_polygons attributes uv_layers color_attributes vertex_normals polygon_normals corner_normals "
        "splines constraints modifiers nodes links inputs outputs node_tree material_slots vertex_groups bone child".split()
    )
    #: Words that say of a bone's turn what it said without them.
    SAME = ("joint_axes_turn", "primary_bone_axis", "secondary_bone_axis")

    def plain(value):
        if isinstance(value, (bool, int, float, str)) or value is None:
            return value
        if isinstance(value, bpy.types.bpy_struct):
            return f"<{getattr(value, 'name', '') or type(value).__name__}>"
        if isinstance(value, Matrix):
            return tuple(number for row in value for number in row)
        if hasattr(value, "to_dict"):
            return {key: plain(held) for key, held in value.items()}
        try:
            return [plain(held) for held in value]
        except TypeError:
            return type(value).__name__

    def alike(a, b):
        """Whether two settings are one, but for what single precision leaves of a number."""
        if isinstance(a, float) and isinstance(b, float):
            return abs(a - b) <= 1e-5 * max(1.0, abs(a), abs(b))
        if isinstance(a, tuple) and isinstance(b, tuple) and {*map(type, a + b)} == {float}:  # a matrix: its largest number says how fine the rest are
            return all(abs(x - y) <= 1e-5 * max(1.0, *map(abs, a)) for x, y in zip(a, b))
        if isinstance(a, (list, dict)) and type(a) is type(b) and len(a) == len(b):
            return all(alike(x, y) for x, y in zip(a, b)) if isinstance(a, list) else all(key in b and alike(held, b[key]) for key, held in a.items())
        return a == b

    def told(out, me, thing, depth=0):
        """Each setting of *thing*, and each property of its own."""
        for prop in thing.bl_rna.properties:
            name = prop.identifier
            if name in WORKED or name.startswith("bl_"):
                continue
            try:
                value = getattr(thing, name)
            except Exception:  # noqa: BLE001 -- one this kind of thing does not give
                continue
            if prop.type == "COLLECTION":
                for at, held in enumerate(value if depth < 2 else ()):
                    if isinstance(held, bpy.types.bpy_struct) and not isinstance(held, bpy.types.ID):
                        told(out, f"{me}.{name}[{at}]", held, depth + 1)
            elif prop.type != "POINTER" or value is None or isinstance(value, (bpy.types.ID, bpy.types.PoseBone, bpy.types.Bone)):
                out[f"{me}.{name}"] = plain(value)
            elif depth < 2:
                told(out, f"{me}.{name}", value, depth + 1)
        try:
            own = [key for key in thing.keys() if key not in SAME]
        except TypeError:  # it holds none
            own = []
        for key in own:
            out[f'{me}["{key}"]'] = plain(thing[key])
        for name in ("constraints", "modifiers"):
            for at, held in enumerate(getattr(thing, name, None) or ()):
                told(out, f"{me}.{name}[{at}:{held.type}]", held, depth + 1)

    def reads(fc):
        return [(v.name, v.type, [(plain(t.id), t.data_path, t.bone_target, t.transform_type) for t in v.targets]) for v in fc.driver.variables]

    def played(out, me, thing, read=None):
        """The keys and drivers of *thing*; but a number of its own nothing in *read* reads."""
        data = getattr(thing, "animation_data", None)
        unread = lambda fc: read is not None and fc.data_path[0] == "[" and (thing, fc.data_path) not in read  # noqa: E731
        for fc in AnimUtils.get_fcurves(thing) if data is not None else ():
            if not unread(fc):
                out[f"{me} keys {fc.data_path}[{fc.array_index}]"] = [fc.mute, *([plain(k.co), plain(k.handle_left), plain(k.handle_right), k.interpolation] for k in fc.keyframe_points)]
        for fc in data.drivers if data is not None else ():
            if not unread(fc):
                out[f"{me} driver {fc.data_path}[{fc.array_index}]"] = [fc.driver.expression, reads(fc)]

    def census():
        """The scene's every setting: ``{what it is: how it is set}``."""
        out = {}
        for kind in ("objects", "armatures", "meshes", "curves", "lights", "cameras", "materials", "node_groups", "actions", "collections", "shape_keys"):
            for data in getattr(bpy.data, kind):
                me = f"{kind[:-1]} {data.name}"
                told(out, me, data)
                played(out, me, data)
                tree = data if kind == "node_groups" else getattr(data, "node_tree", None)
                for node in tree.nodes if tree is not None else ():
                    told(out, f"{me} node {node.name}", node, 1)
                    for at, socket in enumerate(node.inputs):
                        if not socket.is_linked:
                            out[f"{me} node {node.name} in {at}"] = plain(getattr(socket, "default_value", None))
                for link in tree.links if tree is not None else ():
                    out[f"{me} link {link.from_node.name}.{link.from_socket.identifier} > {link.to_node.name}.{link.to_socket.identifier}"] = True
                if tree is not None and kind != "node_groups":
                    played(out, me, tree)
                if kind == "armatures":
                    for bone in data.bones:
                        told(out, f"{me}:{bone.name}", bone)
                        out[f"{me}:{bone.name} rests"] = [*(v for row in bone.matrix_local for v in row), bone.length]
                for block in data.key_blocks if kind == "shape_keys" else ():
                    told(out, f"{me}:{block.name}", block)
                if kind == "objects":
                    for bone in data.pose.bones if data.pose is not None else ():
                        told(out, f"{me}:{bone.name}", bone)
        return out

    def differ(before, after):
        return [f"{what}: {before.get(what)} -> {after.get(what)}" for what in {**before, **after} if what not in before or what not in after or not alike(before[what], after[what])]

    def held_by(builder, record_ids):
        """How all stands that the records *record_ids* made or set, and the numbers those read."""
        out, told_of = {}, {record_id: [edit[:3] for edit in builder._created.get(record_id, ())] for record_id in record_ids}
        read = {(t.id, t.data_path) for edits in told_of.values() for kind, _owner, made in edits if kind == "driver" for v in made.driver.variables for t in v.targets}
        for record_id, edits in told_of.items():
            for at, (kind, owner, made) in enumerate(edits):
                me = f"{record_id}'s {kind} {at}"
                try:
                    if kind == "attrs":
                        out.update({f"{me} {name}": plain(getattr(HeldPart.found(owner), name)) for name in made})
                    elif isinstance(made, bpy.types.bpy_struct):
                        told(out, me, made)
                        if isinstance(made, bpy.types.Object) and made.get("rig_graph") == "plugs":  # it holds several's numbers
                            for name in made.keys():
                                if (made, f'["{name}"]') not in read:
                                    out.pop(f'{me}["{name}"]', None)
                        played(out, me, made, read)
                        if kind == "driver":
                            out[f"{me} reads"] = reads(made)
                except ReferenceError:
                    out[me] = "gone"
        return out

    def unheld(builder, rigs):
        """The helpers a rig reads that only another holds: they go when that one is taken back."""
        edits, holds, off = [(at, *edit[:3]) for at, rig in enumerate(rigs) for record_id in rig for edit in builder._created.get(record_id, ())], {}, []
        for at, kind, _owner, made in edits:
            if kind == "object":
                holds.setdefault(made, set()).add(at)
        for at, kind, owner, made in edits:
            if kind == "driver":
                seen = [t.id for v in made.driver.variables for t in v.targets]
            else:
                seen = [getattr(made, name, None) for name in ("parent", "target", "space_object", "pole_target")] + [t.target for t in getattr(made, "targets", ())]
            off += [f"{kind} of rig {at} reads {thing.name}, held by {sorted(holds[thing])}" for thing in seen if thing in holds and at not in holds[thing]]
        return off

    def lost(builder, rig):
        """The nodes the builder holds to be a thing the scene no longer has: read, they raise."""
        off, held = [], [(node.id, builder._object(node.id)) for node in rig.nodes]
        for name, thing in (*held, *(("one shown to be read", thing) for thing in builder._evaluable)):
            try:
                if thing is not None and thing.name not in bpy.data.objects:
                    off.append(f"{name} is lost")
            except ReferenceError:
                off.append(f"{name} is lost")
        return off

    said = {}  # {the scene: [(what is held, how many records, what is off)]}
    build = RigGraphBuilder.build

    def taken_back(self, graph, imported, landing=None):
        """What ``build`` is, all it makes taken back at once: every other rig, then the rest."""
        bpy.context.scene.frame_set(bpy.context.scene.frame_current)  # a key just read has set nothing yet
        self._key_unbuilt = None  # each node stands as it landed: the keys one gets once its record goes are no edit of the build (``test_standing_rig.py``)
        before, result, rig = census(), None, ptk.RigGraph.from_dict(ptk.RigGraph.solves_stated(copy.deepcopy(graph)))
        for turn, way in enumerate(("the newest first", "the oldest first")):
            result = build(self, copy.deepcopy(graph), imported, landing=copy.deepcopy(landing))
            made, result["built"] = result["built"], []
            order, rigs = made if turn else made[::-1], list(rig.components(set(made)))
            if not turn:
                said.setdefault(scene, []).append(("each of its rigs holds the helpers it reads", made, unheld(self, rigs)))
            first = {record_id for part in rigs[turn::2] for record_id in part}
            stay = [record_id for record_id in made if record_id not in first]
            meant = held_by(self, stay)
            for record_id in [r for r in order if r in first]:
                self.remove(record_id)
            said[scene].append((f"with {len(first)} of its {len(made)} records taken back, {way}, what the rest made stands", made, differ(meant, held_by(self, stay))))
            for record_id in [r for r in order if r not in first]:
                self.remove(record_id)
            said[scene].append((f"with all {len(made)} taken back, {way}, each node is one of the scene's", made, lost(self, rig)))
            self.settle(result)
            bpy.context.view_layer.update()
            off = differ(before, census()) + [f"not undone: {entry['detail']['left']}" for entry in result["report"] if entry.get("reason") == "not_undone"]
            said[scene].append((f"with all {len(made)} taken back, {way}, the scene is as it was", made, off))
        return result

    def tried(self, graph, imported, landing=None):
        """``taken_back``, a raise in it told: the import skips a rig that raises, and says no more."""
        try:
            return taken_back(self, graph, imported, landing=landing)
        except Exception as error:
            said.setdefault(scene, []).append(("all of it is taken back", [scene], [repr(error)]))
            raise

    def made_here():
        """``(graph, objects)``: two numbers that read one curve's length, drawn where an empty that
        holds another stands, a camera focused on what it looks at, a number of what a node draws,
        chains turned to run along a curve (one's X ran down it, one stood aslant) with a bone on
        each that slides along its parent, an IK that sizes its bones, one whose first bone has
        limits, and such a sliding bone placed by a matrix."""
        coll = bpy.context.scene.collection
        rail, camera = bpy.data.curves.new("rail", "CURVE"), bpy.data.cameras.new("cam")
        rail.dimensions = "3D"
        line, stood = rail.splines.new("NURBS"), [(0.0, 0.0, 0.0), (0.0, 1.5, 0.0), (0.0, 3.0, 0.0), (0.0, 4.0, 0.0)]
        line.points.add(3)
        line.use_endpoint_u = True
        for point, at in zip(line.points, stood):
            point.co = (*at, 1.0)
        made = [bpy.data.objects.new(name, data) for name, data in (("goal", None), ("one", None), ("two", None), ("cam", camera), ("rail", rail), ("way", None), ("flag", None))]
        for obj in made:
            coll.objects.link(obj)
        goal, one, two, cam, held, way, flag = made
        goal.location, goal["amount"], two.location, flag.parent = (0.0, 1.0, -2.0), 0.5, (0.0, 1.0, 1.0), way
        skel = RigUtils.create_armature("skel", collection=coll)
        chains = {prefix: RigUtils.add_bone_chain(skel, [(0.0, float(y), 0.1 * (prefix in ("bent", "curb") and y % 2)) for y in range(4)], prefix=prefix) for prefix in ("down", "slant", "bent", "curb", "set")}
        sides = {prefix: chains[prefix][1] for prefix in ("down", "slant")}
        with RigUtils._active_mode(skel, "EDIT"):
            bones = skel.data.edit_bones
            for prefix, along in (("down", (-1.0, 0.0, 0.0)), ("slant", (0.6, 0.8, 0.0))):
                for name in chains[prefix]:
                    bones[name].use_connect = False
                for name in chains[prefix]:
                    bones[name].tail = [at + by for at, by in zip(bones[name].head, along)]
            for prefix, above in sides.items():
                side = bones.new(f"{prefix}_side")
                side.head, side.tail, side.parent, side.use_local_location = bones[above].head, bones[above].tail, bones[above], False
            bones[chains["set"][1]].use_connect = bones[chains["set"][1]].use_local_location = False
            bones[chains["set"][1]].roll = 0.7  # off its parent's axes
        skel.pose.bones[chains["set"][1]].location = (0.1, 0.2, 0.3)  # with no key, which would put it back
        skel.data.bones[chains["down"][1]].inherit_scale = "NONE"
        curbed = skel.pose.bones[chains["curb"][0]]
        curbed.use_ik_limit_x, curbed.ik_min_x, curbed.ik_max_x = True, -0.5, 0.5
        for name in ("down_side", "slant_side"):
            pose = skel.pose.bones[name]
            for frame in (1.0, 9.0):
                pose.location = (0.1 * frame, 0.2, 0.3)
                pose.keyframe_insert("location", frame=frame)
        for name in chains["bent"]:
            skel.pose.bones[name].scale = (1.0, 1.2, 1.0)
        ids = {prefix: ["/skel/" + "/".join(names[: at + 1]) for at in range(3)] for prefix, names in chains.items()}
        shape = {"form": "open", "degree": 3, "knots": [0, 0, 0, 1, 1, 1], "cvs": stood}
        skin = {"geometry": "curve", "weights": [[1.0]] * 4, "bind": [list(ptk.MaMatrix.IDENTITY)], "rest_points": stood}
        length, away = {"role": "a", "measure": "arc_length", "id": "/way"}, {"role": "a", "measure": "place", "id": "/goal", "space": "/cam", "part": "tz"}
        bend = {"bend": {"sizes": [[1.0, 1.0]] * 2}, "constraints": [{"type": "IK", "settings": {"chain_count": 2}, "target": "goal"}]}
        rows = [
            ("way", "points/skin", {"id": "/way", "points": "all"}, [{"role": "influence", "id": "/goal"}], skin),
            *((name, "channel/linear", f"/{name}.grip", [length], {"scale": 1.0, "offset": 0.0}) for name in ("one", "two")),
            ("focus", "channel/linear", "/cam.stated.focusDistance", [away], {"scale": -RigGraphBuilder.numbers_of(cam)[cam.data]["dof.focus_distance"][1], "offset": 0.0}),
            ("drawn", "channel/linear", "/cam.drawn.grip", [{"role": "a", "plug": "/goal.amount"}], {"scale": 2.0, "offset": 0.0}),
            *((prefix, "transform/spline_ik", {"chain": ids[prefix], "channels": ["rotate"]}, [{"role": "curve", "id": "/rail"}], {"root_on_curve": prefix != "slant", "stretch": {"enabled": prefix == "down"}}) for prefix in sides),
            ("bent", "transform/ik", {"chain": ids["bent"][:2], "channels": ["rotate"]}, [{"role": "goal", "id": "/goal"}], bend),
            ("curb", "transform/ik", {"chain": ids["curb"], "channels": ["rotate"]}, [{"role": "goal", "id": "/goal"}, {"role": "pole", "id": "/two"}], {}),
            ("set", "transform/matrix", {"id": ids["set"][1], "channels": ["offset_parent"]}, [{"role": "a", "id": "/goal"}, {"role": "b", "id": ids["set"][0]}], {"expr": "a * inverse(b)"}),
        ]  # fmt: skip
        nodes = [*({"id": f"/{obj.name}"} for obj in (goal, one, two, cam, held, skel)), {"id": "/way/flag"}, {"id": "/way", "kind": "curve", "shape": shape}, *({"id": i, "kind": "joint"} for held in ids.values() for i in held)]
        records = [{"id": f"r_{name}", "shape": key.split("/")[0], "op": key.split("/")[1], "target": target, "sources": sources, "params": params} for name, key, target, sources, params in rows]
        source = {"app": "maya", "linear_unit": "m", "up_axis": "z", "census": {}}
        return {"version": 1, "source": source, "policy": {"fallback": "bake"}, "nodes": nodes, "records": records}, [*made, skel]

    RigGraphBuilder.build = tried
    for scene in SCENES:
        bpy.ops.wm.read_factory_settings(use_empty=True)
        if scene == "made_here":
            graph, objects = made_here()
            baked = [entry for entry in RigGraphBuilder().build(graph, objects)["report"] if entry["kind"] != "native"]
            check("made_here: each of its records is built", len(said[scene][0][1]) == len(graph["records"]), baked)
        else:
            path = os.path.join(tmp, f"{scene}.ma")
            with gzip.open(os.path.join(FIXTURES, f"{scene}.ma.gz"), "rb") as packed, open(path, "wb") as plainly:
                shutil.copyfileobj(packed, plainly)
            try:
                MayaSceneImport().import_scene(path)
            except Exception as error:  # noqa: BLE001 -- what follows the build says nothing here
                print(scene, "after its build:", repr(error)[:200])
        for what, made, off in said.get(scene, [("nothing was built", [], [])]):
            check(f"{scene}: {what}", made and not off, f"{len(off)} off: {[line[:180] for line in off[:6]]}")
except Exception as e:
    traceback.print_exc()
    check("test raised", False, repr(e))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

passed = sum(1 for line in lines if line.startswith("OK"))
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if lines and passed == len(lines) else 'FAIL'}=== ({passed}/{len(lines)})")
