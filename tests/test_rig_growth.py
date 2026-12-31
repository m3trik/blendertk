"""What one part of a scene costs does not grow with what stands beside it -- headless test.
Run: blender --background --factory-startup --python blendertk/tests/test_rig_growth.py

Bug, fixed 2026-12-30: a scene of many rigs took far longer than its rigs one at a time (46 of the converter's
test scenes joined: 919 seconds against 390; all 182 did not end), as each step for one of them went over, or
had Blender work out, all the others. What is done is counted here, never timed: a busy machine counts the same.
"""

import os
import sys
import traceback
from collections import Counter
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
MONO = os.path.dirname(REPO)
for p in (REPO, os.path.join(MONO, "pythontk")):
    if p not in sys.path:
        sys.path.insert(0, p)

lines = []


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail else ''}")


try:
    import bpy
    import pythontk as ptk

    from blendertk.core_utils._core_utils import CoreUtils
    from blendertk.rig_utils._own_limits import OwnLimits
    from blendertk.rig_utils._rig_utils import RigUtils
    from blendertk.rig_utils.rig_graph_build import RigGraphBuilder

    FEW, MANY = 2, 12

    def empty(name, loc=(0.0, 0.0, 0.0)):
        obj = bpy.data.objects.new(name, None)
        obj.location = loc
        bpy.context.scene.collection.objects.link(obj)
        return obj

    def aim(record_id, target, source, axis):
        return {
            "id": record_id, "shape": "transform", "op": "aim", "target": {"id": target, "channels": ["rotate"]},
            "sources": [{"id": source, "role": "target", "weight": 1.0}], "params": {"aim_axis": list(axis), "up_axis": [1.0, 0.0, 0.0], "up_ref": {"kind": "axis", "vector": [0.0, 0.0, 1.0]}},
        }  # fmt: skip

    def pistons(count):
        """The graph of *count* pairs that aim at each other, which are parted each by itself."""
        bpy.ops.wm.read_factory_settings(use_empty=True)
        pairs = [(empty(f"a{i}", (i, 0.0, 0.0)), empty(f"b{i}", (i, 2.0, 0.0))) for i in range(count)]
        return {
            "version": 1, "source": {"app": "maya", "linear_unit": "m", "up_axis": "z", "census": {}}, "policy": {"fallback": "bake"},
            "nodes": [{"id": f"/{obj.name}"} for pair in pairs for obj in pair],
            "records": [aim(f"r_{a.name}", f"/{a.name}", f"/{b.name}", (0.0, 1.0, 0.0)) for a, b in pairs] + [aim(f"r_{b.name}", f"/{b.name}", f"/{a.name}", (0.0, -1.0, 0.0)) for a, b in pairs],
        }  # fmt: skip

    # ---- loops are parted each by the records that make it ----
    read, players = {}, {}
    for count in (FEW, MANY):
        graph, looked = pistons(count), []
        told, builder = RigGraphBuilder._object_edges, RigGraphBuilder()

        def counted(self, rig, record_ids, *among):
            looked.append(len(record_ids))
            return told(self, rig, record_ids, *among)

        with mock.patch.object(RigGraphBuilder, "_object_edges", counted):
            result = builder.build(graph, list(bpy.data.objects))
        parted = [obj.name for obj in bpy.data.objects if obj.name.endswith(".turn")]
        check(f"{count} pairs that aim at each other are built, one of each parted", len(result["built"]) == 2 * count and len(parted) == count, (len(result["built"]), parted, result["report"][:1]))
        read[count] = sum(looked) / count
        # ---- a rig is taken from frame to frame by one player ----
        with builder.scope(), mock.patch.object(CoreUtils, "_settler", side_effect=CoreUtils._settler) as settler:
            for frame in (3, 5, 8, 13):
                for i in range(count):
                    builder.sample_world(f"/a{i}", frame)
            players[count] = settler.call_count
    check("a loop is looked at by the records that make it, however many loops there are", read[MANY] <= read[FEW], read)
    check("a rig is taken from frame to frame by one player", set(players.values()) == {1}, players)

    # ---- what is settled at a frame is so apart while a rig is checked ----
    graph, evaluated = pistons(FEW), []
    driven = empty("driven")
    driven["own"] = 0.0
    for path, index in (('["own"]', -1), ("location", 0)):
        driven.driver_add(path, index).driver.expression = "frame"
    bpy.context.view_layer.update()
    there = {f"/{obj.name}": {str(frame): list(obj.matrix_world.translation) for frame in range(3, 9)} for obj in bpy.data.objects if obj is not driven}
    whole = bpy.context.scene.name

    def counted_frame(scene, _depsgraph=None):
        evaluated.append((scene.name, scene.frame_current))

    bpy.app.handlers.frame_change_post.append(counted_frame)
    try:
        result = ptk.RigTransfer.apply({"graph": graph, "verify_samples": there}, RigGraphBuilder(), list(bpy.data.objects))
    finally:
        bpy.app.handlers.frame_change_post.remove(counted_frame)
    at = Counter(frame for name, frame in evaluated if name == whole)
    check("a rig is checked", len(result["built"]) == 2 * FEW, result)
    check("the scene is evaluated once at each frame it is checked at", {at[frame] for frame in range(3, 9)} == {1}, dict(at))

    # ---- what a record moves is worked out for it, not the scene ----
    noted = (bpy.app.handlers.depsgraph_update_post, bpy.app.handlers.frame_change_post)

    def worked(call):
        """How often the scene is worked out, whole, or gone to a frame of, while *call* runs."""
        scene_worked, whole = [], bpy.context.scene.name
        note = lambda at, *_: scene_worked.append(at.name) if at.name == whole else None  # noqa: E731
        for handlers in noted:
            handlers.append(note)
        try:
            call()
        finally:
            for handlers in noted:
                handlers.remove(note)
        return len(scene_worked)

    def graph_of(nodes, records):
        return {"version": 1, "source": {"app": "maya", "linear_unit": "m", "up_axis": "z", "census": {}}, "policy": {"fallback": "bake"}, "nodes": nodes, "records": records}

    def laid(count):
        """*count* nodes, each laid on the one sheet, with one that hangs under each."""
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.ops.mesh.primitive_plane_add(size=50.0)
        bpy.context.object.name = "sheet"
        for i in range(count):
            empty(f"under{i}", (0.0, 0.0, 1.0)).parent = empty(f"on{i}", (i, 0.0, 3.0))
        records = [{"id": f"r{i}", "shape": "transform", "op": "surface", "target": {"id": f"/on{i}", "channels": ["translate"]}, "sources": [{"id": "/sheet", "role": "surface", "weight": 1.0}], "params": {}} for i in range(count)]
        return graph_of([{"id": "/sheet", "kind": "mesh"}, *({"id": each} for i in range(count) for each in (f"/on{i}", f"/on{i}/under{i}"))], records)

    def lines_laid(count):
        """*count* chains, each along a curve of its own."""
        bpy.ops.wm.read_factory_settings(use_empty=True)
        nodes, records = [], []
        for i in range(count):
            arm = RigUtils.create_armature(f"skel{i}", location=(i, 0.0, 0.0))
            names = RigUtils.add_bone_chain(arm, [(0.0, float(y), 0.0) for y in range(5)], prefix=f"s{i}_")
            data = bpy.data.curves.new(f"way{i}", "CURVE")
            data.dimensions = "3D"
            line = data.splines.new("NURBS")
            line.points.add(3)
            line.use_endpoint_u = True
            for point, co in zip(line.points, [(0, 0, 0), (0, 1.5, 0), (1, 3, 0), (1, 4, 0)]):
                point.co = (*co, 1.0)
            way = bpy.data.objects.new(f"way{i}", data)
            way.location.x = i
            bpy.context.scene.collection.objects.link(way)
            handle = empty(f"handle{i}", (i, 4.0, 0.0))
            ids = [f"/{arm.name}/" + "/".join(names[: at + 1]) for at in range(4)]
            nodes += [{"id": f"/{arm.name}"}, *({"id": each, "kind": "joint"} for each in ids), {"id": f"/{way.name}", "kind": "curve"}, {"id": f"/{handle.name}"}]
            records.append({
                "id": f"r{i}", "shape": "transform", "op": "spline_ik", "target": {"chain": ids, "channels": ["rotate"]},
                "sources": [{"id": f"/{way.name}", "role": "curve"}, {"id": f"/{handle.name}", "role": "handle"}],
                "params": {"twist": {"distribution": "linear", "start": 0.0, "end": 0.0}, "root_on_curve": True},
            })  # fmt: skip
        return graph_of(nodes, records)

    for what, told in {"nodes laid on a mesh": laid, "chains laid along curves": lines_laid}.items():
        took, again, stood = {}, {}, {}
        for count in (FEW, MANY):
            graph, builder = told(count), RigGraphBuilder()
            bpy.context.view_layer.update()
            took[count] = worked(lambda: stood.update({count: builder.build(graph, list(bpy.data.objects))["built"]}))
            if told is lines_laid:
                ids = [f"r{i}" for i in range(count)]
                again[count] = worked(lambda: stood.update({f"{count} again": sorted(builder.again(ids), key=ids.index)}))
        check(f"{what} are built", [len(held) for held in stood.values()] == [count for count in (FEW, MANY) for _ in range(len(stood) // 2)], stood)
        check(f"the scene is worked out as often for a few {what} as for many", took[FEW] == took[MANY], took)
        if again:
            check("and as often to lay them all another way", again[FEW] == again[MANY], again)

    # ---- the bones of many skeletons are turned back onto their joints' axes at one go ----
    # Bug, fixed 2026-12-30: the whole scene was worked out after each skeleton.
    turned, said = {}, {}
    for count in (FEW, MANY):
        graph, builder, axes = lines_laid(count), RigGraphBuilder(), {}
        bpy.context.view_layer.update()
        for i, record in enumerate(graph["records"]):
            record["params"]["twist"]["end"] = 30.0  # so its joints turn about their own axes
            for node_id, pose in zip(record["target"]["chain"], bpy.data.objects[f"skel{i}"].pose.bones):
                x, y, z = (list(column[:3]) for column in list(pose.matrix.col)[:3])
                axes[node_id] = {"1": [y, z, x]}  # the joint runs along its x, its bone along its y
        turned[count] = worked(lambda: said.update({count: builder.build(graph, list(bpy.data.objects), landing=ptk.RigLanding(axes, source_up_axis="z"))}))
    check("the bones of each skeleton are turned back", all(len(said[count]["built"]) == count and any("turned back" in edit for edit in said[count]["edits"]) for count in said), [(held["built"], held["edits"], held["report"][:1]) for held in said.values()])
    check("the scene is worked out as often to turn the bones of a few as of many", turned[FEW] == turned[MANY], turned)

    # ---- a number is told a node's socket where it holds another alone ----
    # Bug, fixed 2026-12-30: each of a matrix's sixteen numbers was set, at each of which Blender goes over every
    # node tree of the file.
    from mathutils import Matrix

    from blendertk.rig_utils._rig_graph_matrices import _MatrixTree

    writer = _MatrixTree(bpy.data.node_groups.new("told", "GeometryNodeTree"))
    whole_of = Matrix.Translation((1.0, 2.0, 0.0))
    whole_of[0][1] = -0.0
    with mock.patch.object(_MatrixTree, "_set", side_effect=_MatrixTree._set) as put:
        inputs = writer.constant(whole_of).node.inputs
    check("a matrix is told its node by the numbers that are not there already, a nothing below zero too", put.call_count == 3, put.call_args_list)
    check("and stands there whole", [str(held.default_value) for held in inputs] == [str(value) for column in whole_of.col for value in column], [held.default_value for held in inputs])

    # ---- a group is made once to be known ----
    from blendertk.node_utils._node_groups import NodeGroup

    bpy.ops.wm.read_factory_settings(use_empty=True)
    group = NodeGroup("one", (), lambda w: w.give(w.given["Geometry"]))
    with mock.patch.object(NodeGroup, "_made", autospec=True, side_effect=NodeGroup._made) as made:
        tree = group.tree()
        check("a group just made is known for what it is", group.is_one(tree) and group.tree() == tree and made.call_count == 1, made.call_count)

    # ---- how far an IK bends its chain is measured on that chain ----
    from blendertk.rig_utils._ik_reach import IkReach

    stepped = {}
    for count in (FEW, MANY):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        arm, goal = RigUtils.create_armature("arm"), empty("goal", (1.0, 1.0, 0.0))
        names = RigUtils.add_bone_chain(arm, [(0.0, 0.0, 0.0), (0.1, 1.0, 0.0), (0.0, 2.0, 0.0)], prefix="c")
        for i in range(count):
            for name in RigUtils.add_bone_chain(arm, [(5.0 + i, 0.0, 0.0), (5.0 + i, 1.0, 0.0), (5.0 + i, 2.0, 0.0)], prefix=f"b{i}_"):
                arm.pose.bones[name].constraints.new("COPY_LOCATION").target = goal
        bone = arm.pose.bones[names[-1]]
        con = bone.constraints.new("IK")
        con.target, con.chain_count = goal, 2
        bpy.context.view_layer.update()
        steps, tracing = [0], sys.gettrace()

        def step(_frame, event, _arg):
            steps[0] += event == "line"
            return step

        sys.settrace(step)
        try:
            turn = IkReach.twist(bone, con)
        finally:
            sys.settrace(tracing)
        stepped[count] = steps[0], round(turn, 9)
    check("an IK is measured in as many steps, however many bones are beside its chain", stepped[FEW] == stepped[MANY], stepped)

    # ---- what a driver sets of a limit is read by what drives it alone ----
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.frame_set(2)
    held, by = empty("held"), empty("by")
    by.keyframe_insert("location", frame=1)
    by.location.x = 24.0
    by.keyframe_insert("location", frame=25)
    RigUtils.limit(held, "rotation_euler", {0: (-0.5, 0.5)}, "XYZ")
    limit = held.constraints[0]
    RigUtils.add_prop_var(RigUtils._driver_add(limit, "max_x"), "v", by, "location.x")
    held.animation_data.drivers[0].driver.expression = "v / 100"
    scene.frame_set(2)
    beside = empty("beside")
    beside.driver_add("location", 0).driver.expression = "frame"
    stood, went, frames = float(limit.max_x), [], range(1, 26)
    limits = OwnLimits(held, [(frames, CoreUtils.animating_fcurves(held))])
    went_to = lambda at, *_: went.append(at.name)  # noqa: E731
    bpy.app.handlers.frame_change_post.append(went_to)
    try:
        OwnLimits.read_driven([limits])
    finally:
        bpy.app.handlers.frame_change_post.remove(went_to)
    rows = next(iter(limits._takes[0].settings.values()), [])
    by_curve = [CoreUtils.animating_fcurves(by)[0].evaluate(frame) / 100.0 for frame in frames]
    check("what a driver sets of a limit is read at every frame", len(rows) == 25 and max(abs(a - b) for a, b in zip(rows, by_curve)) < 1e-6, (list(rows)[:3], by_curve[:3]))
    check("no frame of the scene is gone to for it", scene.name not in went, f"{went.count(scene.name)} for {len(frames)} frames")
    check("and the scene stands as it did", (scene.frame_current, float(limit.max_x)) == (2, stood) and len(bpy.data.scenes) == 1, (scene.frame_current, limit.max_x, stood))

    # ---- what one rig misses is no round of the others ----
    # Bug, fixed 2026-12-30: a file was stated again whole for whatever any part of its rig missed, once after another
    # (46 scenes joined: three rounds of all they hold for five of them, each needing two or three alone).

    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge

    def hold(obj, by, share):
        con = obj.constraints.new("COPY_LOCATION")
        con.target, con.influence = by, share

    path = ptk.TempArtifacts("rig_growth", policy="session").path(extension=".ma")

    def rounds(whole):
        """``({a node's name: how often its record is built, the odd one's refused}, the file)``, by
        whole rounds alone where *whole* says so."""
        bpy.ops.wm.read_factory_settings(use_empty=True)
        for i in range(MANY):
            by = empty(f"by{i}", (i, 0.0, 0.0))
            by.keyframe_insert("location", frame=1)
            by.location.y = 3.0
            by.keyframe_insert("location", frame=9)
            hold(empty(f"held{i}", (i, 0.0, 1.0)), by, 0.5)
        over = bpy.data.objects["held1"]
        odd, reads = empty("odd", (0.0, 5.0, 0.0)), empty("reads")
        odd.parent = over
        hold(odd, bpy.data.objects["by2"], 0.5)
        hold(reads, odd, 1.0)
        bpy.context.view_layer.update()
        builds, build = Counter(), ptk.MaRigBuilder._build_blend

        def counted(self, record, params):
            name = record.target["id"].rpartition("/")[2]
            builds[name] += 1
            if name == "odd":
                raise ptk.RigRefusal("none here builds it")
            return build(self, record, params)

        standing = ptk.RigGraph.standing
        every = lambda graph, ids: [record.id for record in graph.records] if list(ids) else []  # noqa: E731
        with mock.patch.object(ptk.MaRigBuilder, "_build_blend", counted), mock.patch.object(ptk.RigGraph, "standing", every if whole else standing):
            MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
        with open(path, encoding="utf-8") as told:
            return builds, told.read()

    (all_built, said), (built, told) = rounds(True), rounds(False)
    check("the odd one needs three rounds or more, and what it hangs under is built in each", built["held1"] >= 3 and built["held1"] == built["reads"] == all_built["held1"], (dict(built), dict(all_built)))
    others = {name: count for name, count in built.items() if name not in ("odd", "reads", "held1")}
    check("the others are built twice, however often it is", len(others) == MANY - 1 and set(others.values()) == {2}, others)
    check("the file says the same as by whole rounds", told == said, next((pair for pair in zip(told.splitlines(), said.splitlines()) if pair[0] != pair[1]), ""))

    # ---- a scene is played once, however often its file is stated ----
    # Bug, fixed 2026-12-30: each round read the scene at every frame anew, and sampled its shapes (182 scenes joined,
    # 8,195 objects: some 300 seconds of each of four rounds), though nothing of it is another then. Which frame it is
    # measured at was looked for in each round too, with each of those it plays evaluated until it was settled (270 more).
    from blendertk.env_utils.ma_file.ma_stating import MaStating

    def played(refused):
        """``(the rounds a file takes, how often each frame of its scene is gone to in runs of them, its keys)``, the
        records of the nodes *refused* built by none."""
        bpy.ops.wm.read_factory_settings(use_empty=True)
        scene = bpy.context.scene
        scene.frame_start, scene.frame_end = 1, 9
        lead = empty("lead")
        for frame, at in ((1, 0.0), (9, 3.0)):
            lead.location.x = at
            lead.keyframe_insert("location", frame=frame)
        for name in ("one", "other"):
            hold(empty(name, (0.0, 1.0, 0.0)), lead, 0.5)
        empty("goes").driver_add("scale", 0).driver.expression = "frame < 5"  # so where it is measured is looked for by playing it
        bpy.ops.mesh.primitive_grid_add(x_subdivisions=4, y_subdivisions=4)
        sheet = bpy.context.object
        sheet.modifiers.new("ripples", "WAVE").speed = 0.5  # which no node of the file's is
        laid = empty("laid", (0.2, 0.2, 5.0)).constraints.new("SHRINKWRAP")  # what no record says
        laid.target, laid.shrinkwrap_type, laid.project_axis = sheet, "PROJECT", "NEG_Z"
        bpy.context.view_layer.update()
        gone, stated, build, player = Counter(), [], ptk.MaRigBuilder._build_blend, CoreUtils._player

        def counted(self, record, params):
            if record.target["id"].rpartition("/")[2] in refused:
                raise ptk.RigRefusal("none here builds it")
            return build(self, record, params)

        def going(scene_played, *given):
            go = player(scene_played, *given)
            return lambda frame, *at, **more: (gone.update([frame] if scene_played == scene else ()), go(frame, *at, **more))[1]

        def state(self):
            stated.append(self)
            return told_once(self)

        told_once = MaStating._state
        with mock.patch.object(ptk.MaRigBuilder, "_build_blend", counted), mock.patch.object(CoreUtils, "_player", going), mock.patch.object(MaStating, "_state", state):
            MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
        text = ptk.MaText.load(path)
        values = ptk.MaEval(text)
        curves = {f"{node.name}.{plug}": text.nodes[source[0]] for name in ("lead", "one", "other", "laid") for node in text.find(name) for plug, source in node.sources.items()}
        keys = {plug: sorted(values.run(curve, "keyTimeValue", 2).items()) for plug, curve in curves.items() if curve.is_time_curve}
        return len(stated), {frame: gone[frame] for frame in range(2, 10)}, keys

    whole, again = played(()), played(("one",))
    check("a file whose rig is all built is stated once", whole[0] == 1 and "one.translateX" not in whole[2] and len(whole[2]["laid.translateY"]) == 9, whole)
    check("one a part of whose rig is not, more often", again[0] >= 3 and len(again[2]["one.translateX"]) == 9 and "other.translateX" not in again[2], again)
    check("the scene is played no oftener for it", again[1] == whole[1], (again[1], whole[1]))
    check("and what plays by itself is told the same", again[2]["laid.translateY"] == whole[2]["laid.translateY"], (again[2]["laid.translateY"], whole[2]["laid.translateY"]))

    # ---- what hangs under what is asked of the file once ----
    # Bug, fixed 2026-12-30: Blender goes over every object of a file for the children of one, and was asked for
    # those of each Empty made and of each object sent.
    from blendertk.env_utils.handoff_export import BlenderExportMixin
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport

    gone_over, sent = {}, {}
    for count in (FEW, MANY):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        with open(path, "w", encoding="utf-8") as out:
            nodes = [f'createNode transform -n "over{i}";\ncreateNode transform -n "in{i}" -p "over{i}";\ncreateNode transform -n "under{i}" -p "in{i}";\n' for i in range(count)]
            out.write('//Maya ASCII 2025 scene\nrequires maya "2025";\ncurrentUnit -l centimeter -a degree -t film;\n' + "".join(nodes))
        asked_of, kinds = [], bpy.types.Object
        own = {name: getattr(kinds, name).fget for name in ("children", "children_recursive")}
        counting = [mock.patch.object(kinds, name, property(lambda obj, name=name: asked_of.append(name) or own[name](obj))) for name in own]
        with counting[0], counting[1]:
            MayaSceneImport().import_scene(path)
            tops = [bpy.data.objects[f"over{i}"] for i in range(count)]
            closed = BlenderExportMixin.scope_closure([bpy.data.objects["under1"], *tops])
        gone_over[count] = len(asked_of)
        sent[count] = [obj.name for obj in closed]
    check("what hangs under each is asked as often, however many are made and sent", gone_over[FEW] == gone_over[MANY], gone_over)
    check(
        "and what is sent is what was named, what it hangs under, then what hangs under it",
        all(names[: count + 1] == ["under1", *(f"over{i}" for i in range(count))] and names[count + 1 :] == ["in1", *(name for i in range(count) if i != 1 for name in (f"in{i}", f"under{i}"))] for count, names in sent.items()),
        sent[FEW],
    )

    # ---- a joint is written by itself and what it touches ----
    # Bug, fixed 2026-12-30: each joint went through every node written for the bones that hang under it, and through
    # its whole rig's records and keys anew.
    steps, asked = {}, {}
    for count in (FEW, FEW, MANY):  # the first knows nothing yet that a run keeps
        bpy.ops.wm.read_factory_settings(use_empty=True)
        arm, goal = RigUtils.create_armature("arm"), empty("goal", (1.0, 1.0, 0.0))
        goal.keyframe_insert("location", frame=1)
        for i in range(count):
            names = RigUtils.add_bone_chain(arm, [(i, 0.0, 0.0), (i, 1.0, 0.0), (i, 2.0, 0.0)], prefix=f"b{i}_")
            hold(arm.pose.bones[names[-1]], goal, 1.0)
        bpy.context.view_layer.update()
        most = Counter()

        def by_steps(name):
            does = getattr(MaStating, name)

            def stepping(self, node):
                taken, tracing = [0], sys.gettrace()

                def step(_frame, event, _arg):
                    taken[0] += event == "line"
                    return step

                sys.settrace(step)
                try:
                    return does(self, node)
                finally:
                    sys.settrace(tracing)
                    most[name] = max(most[name], taken[0])

            return mock.patch.object(MaStating, name, stepping)

        with by_steps("_bone_length"), by_steps("_bone_axes"), mock.patch.object(MaStating, "runs", side_effect=MaStating.runs) as runs:
            MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
        steps[count], asked[count] = dict(most), sum(call.args[0] is not None and call.args[0].name == "arm" for call in runs.call_args_list)
    check("a joint is written in as many steps, however many are beside it", len(steps[FEW]) == 2 and steps[FEW] == steps[MANY], steps)
    check("whether an armature plays by the frame alone is asked as often, however many joints it has", asked[FEW] == asked[MANY] > 0, asked)

    # ---- what holds each object is asked of the collections, once ----
    # Bug, fixed 2026-12-30: each object asked every collection for all it holds, twice (8,195 objects: 17 seconds a round).
    asked, homes = {}, bpy.types.Object.users_collection
    for count in (FEW, MANY):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        for i in range(count):
            group = bpy.data.collections.new(f"group{i}")
            bpy.context.scene.collection.children.link(group)
            group.objects.link(bpy.data.objects.new(f"in{i}", None))
        reads = []
        with mock.patch.object(bpy.types.Object, "users_collection", property(lambda self: reads.append(self) or homes.fget(self))):
            MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
        asked[count] = len(reads)
    check("what holds each object is asked as often, however many are written", asked[FEW] == asked[MANY], asked)

    # ---- how far the scene is keyed is asked once ----
    # Bug, fixed 2026-12-30: each path something runs along asked all that is keyed how far it goes, four times over.
    from blendertk.rig_utils.rig_graph_extract import RigGraphExtractor

    asked = {}
    for count in (FEW, MANY):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        for i in range(count):
            data = bpy.data.curves.new(f"track{i}", "CURVE")
            data.dimensions = "3D"
            data.splines.new("NURBS").points.add(3)
            for point, co in zip(data.splines[0].points, [(0, 0, 0), (0, 2, 0), (1, 4, 0), (1, 6, 0)]):
                point.co = (*co, 1.0)
            track = bpy.data.objects.new(f"track{i}", data)
            bpy.context.scene.collection.objects.link(track)
            con = empty(f"runs{i}").constraints.new("FOLLOW_PATH")
            con.target, con.use_fixed_location = track, True
            for frame, con.offset_factor in ((1, 0.0), (9, 1.0)):
                con.keyframe_insert("offset_factor", frame=frame)
        bpy.context.view_layer.update()
        arm = RigUtils.create_armature("arm")
        for name in RigUtils.add_bone_chain(arm, [(0.0, float(y), 0.0) for y in range(count + 1)], prefix="b"):
            hold(arm.pose.bones[name], bpy.data.objects["runs0"], 0.5)
        bpy.context.view_layer.update()
        with mock.patch.object(CoreUtils, "keyed_range", side_effect=CoreUtils.keyed_range) as reads, mock.patch.object(RigGraphExtractor, "ways", side_effect=RigGraphExtractor.ways) as ways:
            section = RigGraphExtractor().section([1, 9])
        asked[count] = len(section["graph"]["records"]), reads.call_count, [[obj.name for obj in call.args[0]].count("arm") for call in ways.call_args_list]
    check("what runs along a path is read", [asked[count][0] >= count for count in (FEW, MANY)] == [True, True], asked)
    check("how far the scene is keyed is asked as often, however many run along one", asked[FEW][1] == asked[MANY][1] > 0, asked)
    check("and an armature is looked through once for what its bones run along, however many are read", asked[FEW][2] == asked[MANY][2] == [1], asked)
except Exception as e:
    traceback.print_exc()
    check("test raised", False, repr(e))

passed = sum(1 for line in lines if line.startswith("OK"))
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if all(ln.startswith('OK') for ln in lines) else 'FAIL'}=== ({passed}/{len(lines)})")
