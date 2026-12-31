"""blendertk.rig_utils._rig_graph_undo -- headless test.
Run: blender --background --factory-startup --python blendertk/tests/test_rig_graph_undo.py

A rig is built record by record, and one that does not play as its source did is taken back
while the others stay: every edit is of a kind the table says the way back of, a way back that
fails is said by name, and what two records share stays while one of them does.
"""

import math
import os
import sys
import traceback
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

    from mathutils import Matrix, Vector

    from blendertk.anim_utils._anim_utils import AnimUtils
    from blendertk.rig_utils._rig_graph_paths import MOTION_PATH
    from blendertk.rig_utils._rig_utils import RigUtils
    from blendertk.rig_utils.rig_graph_build import RigGraphBuilder

    SOURCE = {"app": "maya", "linear_unit": "m", "up_axis": "z", "census": {}}

    def scene(*names):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        made = []
        for at, name in enumerate(names):
            made.append(bpy.data.objects.new(name, None))
            bpy.context.scene.collection.objects.link(made[-1])
            made[-1].location = (at, 0.0, 0.0)
        bpy.context.view_layer.update()
        return made

    def built(objects, *records):
        builder = RigGraphBuilder()
        graph = {"version": 1, "source": SOURCE, "policy": {"fallback": "bake"}, "nodes": [{"id": f"/{o.parent.name}/{o.name}" if o.parent else f"/{o.name}"} for o in objects], "records": list(records)}
        return builder, builder.build(graph, objects)

    def number(record_id, target, *sources):
        return {"id": record_id, "shape": "channel", "op": "linear", "target": target, "sources": [{"role": "a", **source} for source in sources], "params": {"scale": 1.0, "offset": 0.0}}

    # ---- every edit is of a kind that can be undone, and one that cannot be is named ------
    (cube,) = scene("cube")
    builder = RigGraphBuilder()
    builder._current = "one"
    try:
        builder._track("whim", cube, None)
        said = "told"
    except KeyError as error:
        said = str(error)
    check("an edit of a kind nothing undoes cannot be told", "whim" in said, said)

    unnamed = []
    for kind, method in getattr(RigGraphBuilder, "UNDO", {}).items():
        builder = RigGraphBuilder()
        builder._current = "one"
        builder._track(kind, cube, cube.driver_add("location", 0) if kind == "driver" else cube)
        builder._track("attrs", cube, {"hide_render": True})  # one more, which can be
        cube.hide_render = False
        with mock.patch.object(RigGraphBuilder, method, side_effect=RuntimeError("no way back")) if kind != "attrs" else mock.patch.object(RigGraphBuilder, "_undo_attrs", side_effect=RuntimeError("no way back")):
            builder.remove("one")
        result = {"built": [], "report": []}
        builder.settle(result)
        left = [(e["record"], e["kind"], e["severity"], e["reason"], e["detail"]["left"]) for e in result["report"]]
        named = f"{kind} of cube: RuntimeError: no way back"
        if [row[:4] for row in left] != [("one", "failed", "error", "not_undone")] or named not in left[0][4] or not (cube.hide_render or kind == "attrs"):
            unnamed.append((kind, left))
    check("each kind whose undo fails is said by name, and the rest is undone all the same", hasattr(RigGraphBuilder, "UNDO") and unnamed == [], unnamed)

    # ---- what two rigs share stays while one of them does ---------------------------------
    # Bug, fixed 2026-12-24: of a place two rigs read, the empty that stands there was held by
    # both and the constraint that stands it was the first's alone: with that one taken back,
    # the other read a still empty.
    lead, over, one, two = scene("lead", "over", "one", "two")
    for obj in (one, two):
        obj["grip"] = 0.0
    place = {"measure": "place", "id": "/lead", "space": "/over", "part": "tx"}
    builder, result = built([lead, over, one, two], number("r_one", "/one.grip", place), number("r_two", "/two.grip", {**place, "part": "ty"}))
    stands = [o for o in bpy.data.objects if o.name.endswith(".place")]
    first, other = result["built"][0], {"r_one": two, "r_two": one}[result["built"][0]]
    builder.remove(first)
    left = [[c.type for c in o.constraints] for o in bpy.data.objects if o.name.endswith(".place")]
    lead.location = (5.0, 7.0, 0.0)
    bpy.context.view_layer.update()
    bpy.context.view_layer.update()
    wanted = {"one": 4.0, "two": 7.0}[other.name]
    check(
        "a place two rigs read is still stood where it is when the first is taken back",
        sorted(result["built"]) == ["r_one", "r_two"] and len(stands) == 1 and left == [["COPY_TRANSFORMS"]] and abs(other["grip"] - wanted) < 1e-5,
        f"built={result['built']} left={left} reads={other['grip']} of {wanted}",
    )
    builder.remove(result["built"][1])
    check("and goes with the last", [o.name for o in bpy.data.objects] == ["lead", "one", "over", "two"], [o.name for o in bpy.data.objects])

    # So are the number a turn is worked out as, and the empty that rides a node by a constant.
    aside = [*(float(at % 5 == 0) for at in range(12)), 1.0, 2.0, 3.0, 1.0]
    for what, place, wanted in (("turn", {"part": "ry", "order": "xyz"}, math.degrees(0.4)), ("place beside a node", {"part": "tx", "within": aside}, 4.0 + math.cos(0.4) + 3.0 * math.sin(0.4))):
        lead, over, one, two = scene("lead", "over", "one", "two")
        builder, result = built([lead, over, one, two], *(number(f"r_{name}", f"/{name}.grip", {"measure": "place", "id": "/lead", "space": "/over", **place}) for name in ("one", "two")))
        first, last = result["built"]
        builder.remove(first)
        lead.location, lead.rotation_euler = (5.0, 7.0, 0.0), (0.0, 0.4, 0.0)
        bpy.context.view_layer.update()
        bpy.context.view_layer.update()
        reads = {"r_one": one, "r_two": two}[last]["grip"]
        builder.remove(last)
        left = [(o.name, *o.keys()) for o in bpy.data.objects]
        check(f"a {what} two rigs read is still told when the first is taken back, and all made for them goes with the last", abs(reads - wanted) < 1e-4 and left == [("lead",), ("one",), ("over",), ("two",)], f"reads={reads} of {wanted} left={left}")

    # Bug, fixed 2026-12-24: each rig on one curve noted the curve's settings as it found them,
    # and put those back: with the first taken back the curve was no path, so the second stood
    # still; with both, first to last, it stayed one.
    for order in ((0, 1), (1, 0)):
        rides = scene("one", "two")
        data = bpy.data.curves.new("way", "CURVE")
        data.dimensions = "3D"
        spline = data.splines.new("NURBS")
        spline.points.add(3)
        for at, point in enumerate(spline.points):
            point.co = (0.0, float(at), 0.0, 1.0)
        spline.use_endpoint_u, spline.order_u = True, 4
        way = bpy.data.objects.new("way", data)
        bpy.context.scene.collection.objects.link(way)
        for obj in rides:
            obj.location = (0.0, 0.0, 0.0)
        bpy.context.view_layer.update()
        was = data.use_path, data.resolution_u
        paths = [
            {"id": f"r_{o.name}", "shape": "transform", "op": "path", "target": {"id": f"/{o.name}", "channels": ["translate"]}, "sources": [{"id": "/way", "role": "curve"}], "params": {"u": 0.5, "follow": False}}
            for o in rides
        ]
        builder, result = built([*rides, way], *paths)
        meant = data.use_path, data.resolution_u
        builder.remove(result["built"][order[0]]) if len(result["built"]) == 2 else None
        between = data.use_path, data.resolution_u
        builder.remove(result["built"][order[1]]) if len(result["built"]) == 2 else None
        check(
            f"a curve two rigs ride is a path while one does, and what it was after, taken back {'first to last' if order == (0, 1) else 'last to first'}",
            len(result["built"]) == 2 and meant != was and between == meant and (data.use_path, data.resolution_u) == was,
            f"built={result['built']} {result['report'] if len(result['built']) != 2 else ''} was={was} meant={meant} between={between} after={(data.use_path, data.resolution_u)}",
        )

    # ---- what a record leaves behind it ----------------------------------------------------
    # Bug, fixed 2026-12-24: Blender makes a curve a path when a Spline IK is pointed at it, an
    # edit no line of the build makes; and a chain turned to run along the curve got its rest
    # back but not how it stood, told in the axes of the rest it had left.
    for lies in ("across the curve", "along it"):
        scene()
        arm = RigUtils.create_armature("skel", collection=bpy.context.scene.collection)
        names = RigUtils.add_bone_chain(arm, [(0.0, float(y), 0.0) for y in range(5)], prefix="j")
        with RigUtils._active_mode(arm, "EDIT"):
            for name in names if lies == "across the curve" else ():  # as Maya's joints do, their X down the chain
                arm.data.edit_bones[name].use_connect = False
            for name in names if lies == "across the curve" else ():
                bone = arm.data.edit_bones[name]
                bone.tail = bone.head + Vector((-1.0, 0.0, 0.0))
        line = bpy.data.curves.new("way", "CURVE")
        line.dimensions = "3D"
        spline = line.splines.new("NURBS")
        spline.points.add(3)
        spline.use_endpoint_u = True
        for point, co in zip(spline.points, [(0, 0, 0), (0, 1.5, 0), (0, 3, 0), (0, 4, 0)]):
            point.co = (*co, 1.0)
        way = bpy.data.objects.new("way", line)
        bpy.context.scene.collection.objects.link(way)
        for name in names:
            arm.pose.bones[name].rotation_mode = "XYZ"
            arm.pose.bones[name].rotation_euler = (0.1, 0.2, 0.3)
        arm.pose.bones[names[0]].location = (0.4, 0.5, 0.6)
        bpy.context.view_layer.update()

        def stands():
            return {
                "path": line.use_path,
                **{b.name: (b.rotation_mode, *(round(v, 5) + 0.0 for v in (*b.location, *b.rotation_euler, *b.scale))) for b in arm.pose.bones},
                **{f"{b.name} rests": [round(v, 5) + 0.0 for row in b.matrix_local for v in row] for b in arm.data.bones},
            }

        was = stands()
        ids = ["/skel/" + "/".join(names[: i + 1]) for i in range(4)]
        nodes = [{"id": "/skel"}, {"id": "/way", "kind": "curve"}, *({"id": i, "kind": "joint", "rest": {"preferred_angle": [10.0, 20.0, 30.0], "rotate_order": "xyz"}} for i in ids)]
        chain = {"id": "r_chain", "shape": "transform", "op": "spline_ik", "target": {"chain": ids, "channels": ["rotate"]}, "sources": [{"id": "/way", "role": "curve"}], "params": {}}
        builder = RigGraphBuilder()
        landing = ptk.RigLanding({i: {"1": [list(axis) for axis in arm.pose.bones[name].matrix.to_3x3().col]} for i, name in zip(ids, names)}, source_up_axis="z")
        result = builder.build({"version": 1, "source": SOURCE, "policy": {"fallback": "bake"}, "nodes": nodes, "records": [chain]}, [arm, way], landing=landing)
        meant, kept = stands(), [dict(landing.before)]
        builder.remove("r_chain")
        after = stands()
        off = {k: (was[k], v) for k, v in after.items() if v != was[k]}
        kept += [dict(landing.before), landing.axes_before(builder.sample_axes, landing.axes)]
        apart = [max(abs(a - b) for i in ids for one, other in zip(held[i][1], kept[2][i][1]) for a, b in zip(one, other)) for held in kept[:2]]
        turned = [name for name in names[:4] if meant[name] != was[name]]
        check(
            f"a chain that lies {lies}, taken back, stands as it stood, and the curve is no path",
            result["built"] == ["r_chain"] and meant["path"] and turned == names[:4] and (meant[f"{names[0]} rests"] != was[f"{names[0]} rests"]) == (lies == "across the curve") and not off,
            f"built={result['built']} {result['report'] if not result['built'] else ''} turned={turned} off={off}",
        )
        # Bug, fixed 2026-12-24: how the check had each joint stand before the build stayed told in
        # the axes of a rest that was given back.
        check(f"and is held to how it stood by its own axes again ({lies})", apart[0] > 0.1 and apart[1] < 1e-4, apart)

    # What a hand moves beneath a constraint is set to nothing while the constraint holds it.
    for size in ((1.0, 1.0, 1.0), (1.0, -2.0, 1.0)):  # one that mirrors too: a matrix never says along which axis
        lead, over, one = scene("lead", "over", "one")
        lead.location, lead.rotation_euler, one.parent = (4.0, 0.0, 0.0), (0.0, 0.5, 0.0), over  # under a parent it takes two copies, not a Child Of
        one.location, one.rotation_euler, one.scale = (1.0, 2.0, 3.0), (0.0, 0.0, 7.0), size  # past a whole turn: a matrix would not give it back
        bpy.context.view_layer.update()
        was = tuple(one.location), tuple(one.rotation_euler), tuple(one.scale)
        hold = {"id": "r_hold", "shape": "transform", "op": "blend", "target": {"id": "/over/one", "channels": ["translate", "rotate"]}, "sources": [{"id": "/lead", "role": "space", "weight": 1.0}], "params": {"maintain_offset": True}}
        builder, result = built([lead, over, one], hold)
        meant = tuple(one.location), tuple(one.rotation_euler), tuple(one.scale)
        builder.remove("r_hold")
        after = tuple(one.location), tuple(one.rotation_euler), tuple(one.scale)
        check(
            f"an object sized {size}, taken back from its constraint, stands by the numbers it stood by",
            result["built"] == ["r_hold"] and meant[0] == (0.0, 0.0, 0.0) and after == was,
            f"built={result['built']} {result['report'] if not result['built'] else ''} was={was} meant={meant} after={after}",
        )

    # Bug, fixed 2026-12-24: what hung on a node went to what was made in the node's place, or
    # beneath it, with its parent inverse cleared: it jumped, and stayed there once that was taken back.
    def faces(record_id, owner, target, way):
        params = {"aim_axis": [0.0, way, 0.0], "up_axis": [1.0, 0.0, 0.0], "up_ref": {"kind": "axis", "vector": [0.0, 0.0, 1.0]}}
        return {"id": record_id, "shape": "transform", "op": "aim", "target": {"id": owner, "channels": ["rotate"]}, "sources": [{"id": target, "role": "target", "weight": 1.0}], "params": params}

    bends = {
        "id": "r_bends",
        "shape": "points",
        "op": "skin",
        "target": {"id": "/one", "points": "all"},
        "sources": [{"id": "/skel/j_0", "role": "influence"}],
        "params": {"geometry": "curve", "weights": [[1.0]] * 4, "bind": [[float(row == column) for row in range(4) for column in range(4)]]},
    }
    for made, records in (("a curve built for it", [bends]), ("an empty that turns for it", [faces("r_one", "/one", "/two", 1.0), faces("r_two", "/two", "/one", -1.0)])):
        one, two, kid = scene("one", "two", "kid")
        arm = RigUtils.create_armature("skel", collection=bpy.context.scene.collection)
        joint = RigUtils.add_bone_chain(arm, [(0.0, 0.0, 0.0), (0.0, 1.0, 0.0)], prefix="j")[0]
        bends["sources"][0]["id"] = f"/skel/{joint}"
        kid.parent, kid.matrix_parent_inverse = one, Matrix.Translation((1.0, 2.0, 3.0)) @ Matrix.Rotation(0.7, 4, "Z")
        bpy.context.view_layer.update()
        was = kid.matrix_parent_inverse.copy(), kid.matrix_world.copy()
        shape = {"degree": 3, "knots": [0.0, 0.0, 0.0, 1.0, 1.0, 1.0], "cvs": [[0.0, float(at), 0.0] for at in range(4)]}
        nodes = [{"id": "/one", "shape": shape}, {"id": "/two"}, {"id": "/one/kid"}, {"id": "/skel"}, {"id": f"/skel/{joint}"}]
        builder = RigGraphBuilder()
        result = builder.build({"version": 1, "source": SOURCE, "policy": {"fallback": "bake"}, "nodes": nodes, "records": records}, [one, two, kid, arm])
        bpy.context.view_layer.update()
        above, hung = kid.parent, kid.matrix_parent_inverse.copy()
        apart = max(abs(a - b) for u, v in zip(kid.matrix_world, above.matrix_world @ was[0] @ kid.matrix_basis) for a, b in zip(u, v))
        for record_id in result["built"]:
            builder.remove(record_id)
        bpy.context.view_layer.update()
        moved = max(abs(a - b) for u, v in zip(kid.matrix_world, was[1]) for a, b in zip(u, v))
        check(
            f"what hangs on a node by an offset of its own hangs so on {made}, and on the node again",
            len(result["built"]) == len(records) and above not in (None, one) and hung == was[0] and apart < 1e-6 and kid.parent == one and kid.matrix_parent_inverse == was[0] and moved < 1e-6,
            f"built={result['built']} {result['report'] if not result['built'] else ''} above={above} apart={apart} moved={moved}",
        )

    # Bug, fixed 2026-12-24: a plug a record reads and the import left out was made on its node
    # as a property, and stayed there when nothing read it any more.
    lead, one, two = scene("lead", "one", "two")
    for obj in (one, two):
        obj["grip"] = 0.0
    builder, result = built([lead, one, two], number("r_one", "/one.grip", {"plug": "/lead.amount"}), number("r_two", "/two.grip", {"plug": "/lead.amount"}))
    held = [list(lead.keys())]
    for record_id in result["built"]:
        builder.remove(record_id)
        held.append(list(lead.keys()))
    check("a property made for a plug is there while a record reads it, and goes with the last", len(result["built"]) == 2 and held == [["amount"], ["amount"], []], f"built={result['built']} {held}")

    # A curve's length is worked out once, for all that read it.
    for order in (("r_one", "r_two"), ("r_two", "r_one")):
        lead, one, two = scene("lead", "one", "two")
        for obj in (one, two):
            obj["grip"] = 0.0
        stood = [[0.0, float(at), 0.0] for at in range(4)]
        skin = {"id": "r_way", "shape": "points", "op": "skin", "target": {"id": "/way", "points": "all"}, "sources": [{"id": "/lead", "role": "influence"}]}
        skin["params"] = {"geometry": "curve", "weights": [[1.0]] * 4, "bind": [list(ptk.MaMatrix.IDENTITY)], "rest_points": stood}
        length = {"measure": "arc_length", "id": "/way"}
        nodes = [{"id": "/lead"}, {"id": "/one"}, {"id": "/two"}, {"id": "/way", "kind": "curve", "shape": {"form": "open", "degree": 3, "knots": [0, 0, 0, 1, 1, 1], "cvs": stood}}]
        builder = RigGraphBuilder()
        result = builder.build({"version": 1, "source": SOURCE, "policy": {"fallback": "bake"}, "nodes": nodes, "records": [skin, number("r_one", "/one.grip", length), number("r_two", "/two.grip", length)]}, [lead, one, two])
        way, held = bpy.data.objects.get("way"), []
        for record_id in [None, *order]:
            builder.remove(record_id) if record_id else None
            held.append(sorted(o.name for o in bpy.data.objects if ".arc_length" in o.name) if way else None)
        builder.remove("r_way")
        check(
            f"a curve's length is there while a record reads it, and goes with the last ({order[1]})",
            len(result["built"]) == 3 and held == [["way.arc_length", "way.arc_length_solve"]] * 2 + [[]] and len(bpy.data.objects) == 3,
            f"built={result['built']} {[e for e in result['report'] if e['kind'] == 'failed']} {held} {[o.name for o in bpy.data.objects]}",
        )

    # Bug, fixed 2026-12-24: the action made to hold what a record keyed stayed in the file.
    (one,) = scene("one")
    data = bpy.data.curves.new("way", "CURVE")
    data.dimensions = "3D"
    data.splines.new("NURBS").points.add(3)
    for at, point in enumerate(data.splines[0].points):
        point.co = (0.0, float(at), 0.0, 1.0)
    way = bpy.data.objects.new("way", data)
    bpy.context.scene.collection.objects.link(way)
    one.location = (0.0, 0.0, 0.0)
    bpy.context.view_layer.update()
    keyed = {"keys": {"times": [1.0, 10.0], "values": [0.0, 1.0], "in": [[-3.0, 0.0]] * 2, "out": [[3.0, 0.0]] * 2}}
    ride = {"id": "r_ride", "shape": "transform", "op": "path", "target": {"id": "/one", "channels": ["translate"]}, "sources": [{"id": "/way", "role": "curve"}], "params": {"u": keyed, "follow": False}}
    builder, result = built([one, way], ride)
    meant, stood = len(bpy.data.actions), getattr(builder.stands_for("r_ride"), "type", None)
    builder.remove("r_ride")
    check("a record stands for the constraint it made, and for nothing once taken back", stood == "FOLLOW_PATH" and builder.stands_for("r_ride") is None, stood)
    check("the action a record's keys were put in goes with it", result["built"] == ["r_ride"] and meant == 1 and not bpy.data.actions, f"built={result['built']} {result['report'] if not result['built'] else ''} meant={meant} after={[a.name for a in bpy.data.actions]}")

    def curve(name):
        """A curve a path may run down, four points of it straight up Y."""
        data = bpy.data.curves.new(name, "CURVE")
        data.dimensions = "3D"
        spline = data.splines.new("NURBS")
        spline.points.add(3)
        for at, point in enumerate(spline.points):
            point.co = (0.0, float(at), 0.0, 1.0)
        spline.use_endpoint_u, spline.order_u = True, 4
        made = bpy.data.objects.new(name, data)
        bpy.context.scene.collection.objects.link(made)
        return made

    def keyed(*values):
        return {"keys": {"times": [1.0, 10.0], "values": list(values), "in": [[-3.0, 0.0]] * 2, "out": [[3.0, 0.0]] * 2}}

    def played(thing):
        """What is keyed of *thing*: ``{path: how many keys}``."""
        return {fc.data_path: len(fc.keyframe_points) for fc in AnimUtils.get_fcurves(thing)}

    def ride(name, **params):
        return {"id": f"r_{name}", "shape": "transform", "op": "path", "target": {"id": f"/{name}", "channels": ["translate"]}, "sources": [{"id": "/way", "role": "curve"}], "params": {"u": 0.5, "follow": False, **params}}

    # Bug, fixed 2026-12-24: of what follows one curve by the curve's own clock, the first alone
    # held the clock and its keys: with that one taken back, the other stood still.
    for order in ((0, 1), (1, 0)):
        rides = scene("one", "two")
        for obj in rides:
            obj.location = (0.0, 0.0, 0.0)
        way = curve("way")
        was = way.data.path_duration, way.data.eval_time, played(way.data)
        clock = [{"type": "FOLLOW_PATH", "clock": {"duration": 50, "moves": "eval_time", "at": 0.0}}]
        builder, result = built([*rides, way], *(ride(obj.name, u=keyed(0.0, 1.0), constraints=clock) for obj in rides))
        stands = [(way.data.path_duration, played(way.data))]
        for at in order if len(result["built"]) == 2 else ():
            builder.remove(result["built"][at])
            stands.append((way.data.path_duration, played(way.data)))
        check(
            f"the clock two rigs follow one curve by runs while one does, taken back {'first to last' if order == (0, 1) else 'last to first'}",
            stands[:2] == [(50, {"eval_time": 2})] * 2 and (way.data.path_duration, way.data.eval_time, played(way.data)) == was,
            f"built={result['built']} {result['report'] if len(result['built']) != 2 else ''} was={was} {stands}",
        )

    # Bug, fixed 2026-12-24: what keyed a constraint was looked for by the name that had when it
    # was keyed, before it took its source's: on a node with keys of its own it stayed.
    lead, over, one = scene("lead", "over", "one")
    one.keyframe_insert("scale", frame=1)
    was = played(one)
    hold = {"id": "r_hold", "name": "hold", "shape": "transform", "op": "blend", "target": {"id": "/one", "channels": ["translate"]}, "params": {"maintain_offset": False}}
    hold["sources"] = [{"id": f"/{name}", "role": "space", "weight": weight} for name, weight in (("lead", keyed(1.0, 0.0)), ("over", keyed(0.0, 1.0)))]
    builder, result = built([lead, over, one], hold)
    meant = played(one)
    builder.remove("r_hold")
    check("the keys of a constraint go with it, whatever it was named since", result["built"] == ["r_hold"] and len(meant) == len(was) + 1 and played(one) == was, f"built={result['built']} {result['report'] if not result['built'] else ''} meant={meant} after={played(one)}")

    # Bug, fixed 2026-12-24: a weight worked out of a number that is keyed drives the copy of a
    # place and that of a turn: each made one property for the keys, the second failed the record.
    lead, over, one = scene("lead", "over", "one")
    lead["grip"] = 0.5
    hold = {"id": "r_hold", "name": "hold", "shape": "transform", "op": "blend", "target": {"id": "/one", "channels": ["translate", "rotate"]}, "params": {"maintain_offset": False, "interp": "shortest"}}
    hold["sources"] = [{"id": "/lead", "role": "space", "weight": 1.0}, {"id": "/over", "role": "space", "weight": {"plug": "/one/hold.overW1"}}]
    weigh = {"id": "r_weigh", "shape": "channel", "op": "expr", "target": "/one/hold.overW1", "sources": [{"role": "k", "weight": keyed(0.2, 0.7)}, {"role": "x", "plug": "/lead.grip"}], "params": {"expr": "k * x + 0.1"}}
    builder = RigGraphBuilder()
    nodes = [{"id": "/lead"}, {"id": "/over"}, {"id": "/one"}, {"id": "/one/hold", "kind": "constraint"}]
    result = builder.build({"version": 1, "source": SOURCE, "policy": {"fallback": "bake"}, "nodes": nodes, "records": [hold, weigh]}, [lead, over, one])
    meant, reads = played(one), {(v.targets[0].id, v.targets[0].data_path) for fc in (one.animation_data.drivers if one.animation_data else ()) for v in fc.driver.variables}
    for record_id in result["built"]:
        builder.remove(record_id)
    check(
        "a keyed number a weight is worked out of is one property, which each copy of its constraint reads",
        sorted(result["built"]) == ["r_hold", "r_weigh"] and len(meant) == 1 and {(one, path) for path in meant} < reads and not played(one) and not one.keys(),
        f"built={result['built']} {[e.get('detail') for e in result['report']]} meant={meant} reads={reads} after={played(one)} {list(one.keys())}",
    )

    # Bug, fixed 2026-12-24: a constraint, and a node group, were told once all of it was made:
    # what failed on the way there left it in the scene.
    one, up = scene("one", "up")
    one.location = (0.0, 0.0, 0.0)
    turned = ride("one", follow=True, front_axis=[0.0, 1.0, 0.0], up_axis=[0.0, 0.0, 1.0], up_ref={"kind": "object", "role": "up"})
    turned["target"]["channels"], turned["sources"] = ["translate", "rotate"], [*turned["sources"], {"id": "/up", "role": "up"}]
    way = curve("way")
    builder = RigGraphBuilder()
    result = builder.build({"version": 1, "source": SOURCE, "policy": {"fallback": "bake"}, "nodes": [{"id": "/one"}, {"id": "/up"}, {"id": "/way"}], "records": [turned]}, [one, way])
    said = [e["detail"].get("error", "") for e in result["report"] if e.get("kind") == "failed"]
    check("a path whose up is nowhere leaves nothing on what it moves", not result["built"] and len(said) == 1 and "up" in said[0] and not one.constraints, f"built={result['built']} said={said} left={[c.type for c in one.constraints]}")
    one, way = *scene("one"), curve("way")
    # Outside a run of tests a fault costs its record: here it would stop the suite.
    unstrict = mock.patch.object(ptk.Containment, "strict", False)
    with unstrict, mock.patch.object(MOTION_PATH, "arrange", side_effect=RuntimeError("no room")):
        builder, result = built([one, way], ride("one", parametric=[0.0, 1.0]))
    said = [e["detail"].get("error", "") for e in result["report"] if e.get("kind") == "failed"]
    check("a node group that could not be made whole is not left behind", said == ["RuntimeError: no room"] and not bpy.data.node_groups, f"said={said} left={[g.name for g in bpy.data.node_groups]}")

    # Two that aim at each other: one is parted before any record is built, and held by that one's.
    one, two, kid = scene("one", "two", "kid")
    kid.parent, parted = one, []
    aims = [
        {"id": f"r_{name}", "shape": "transform", "op": "aim", "target": {"id": f"/{name}", "channels": ["rotate"]}, "sources": [{"id": f"/{other}", "role": "target"}], "params": {"aim_axis": [0.0, way, 0.0], "up_axis": [1.0, 0.0, 0.0], "up_ref": {"kind": "axis", "vector": [0.0, 0.0, 1.0]}}}
        for name, other, way in (("one", "two", 1.0), ("two", "one", -1.0))
    ]
    with unstrict, mock.patch.object(RigGraphBuilder, "_build_aim", side_effect=lambda *_: parted.append(kid.parent.name) or {}["no way"]):
        builder, result = built([one, two, kid], *aims)
    left = [obj.name for obj in bpy.data.objects]
    check("a node parted for a record that then fails is whole again", not result["built"] and parted[:1] == ["one.turn"] and left == ["kid", "one", "two"] and kid.parent == one, f"built={result['built']} parted={parted} left={left} {kid.parent}")

    # Bug, fixed 2026-12-24: the order a bone turns in, set for the first of the records that
    # drive its turn, was never set back.
    (lead,) = scene("lead")
    arm = RigUtils.create_armature("skel", collection=bpy.context.scene.collection)
    (name, *_rest) = RigUtils.add_bone_chain(arm, [(0.0, 0.0, 0.0), (0.0, 1.0, 0.0)], prefix="j")
    lead["amount"] = 1.0
    pose = arm.pose.bones[name]
    was = pose.rotation_mode
    graph_node = {"id": f"/skel/{name}", "kind": "joint", "rest": {"rotate_order": "zxy"}}
    builder = RigGraphBuilder()
    drives = [number(f"r_{axis}", f"/skel/{name}.rotate.{axis}", {"plug": "/lead.amount"}) for axis in "xy"]
    result = builder.build({"version": 1, "source": SOURCE, "policy": {"fallback": "bake"}, "nodes": [{"id": "/lead"}, {"id": "/skel"}, graph_node], "records": drives}, [lead, arm])
    turns = [pose.rotation_mode]
    for record_id in result["built"]:
        builder.remove(record_id)
        turns.append(pose.rotation_mode)
    check("a bone turns in its joint's order while a record drives it, and then as it did", len(result["built"]) == 2 and turns[0] == turns[1] != was == turns[2], f"built={result['built']} was={was} {turns}")
    # Bug, fixed 2026-12-24: a bone's settings were told on the bone itself, which Blender makes
    # anew as Edit Mode ends (a later record cuts a twin chain there): the way back wrote into
    # what was gone, and the bone kept the setting.
    scene()
    arm = RigUtils.create_armature("skel", collection=bpy.context.scene.collection)
    names = RigUtils.add_bone_chain(arm, [(0.0, float(at), 0.0) for at in range(5)], prefix="j")
    for name in names:
        arm.data.bones[name].use_local_location = False
    bpy.context.view_layer.update()
    builder = RigGraphBuilder()
    builder._current = "slides"
    for name in names:
        builder._slide_own((arm, name))
    builder._current = "twins"
    builder._twin_chain(arm, names)
    builder._current = None
    during = [arm.data.bones[name].use_local_location for name in names]
    builder.remove("twins")
    builder.remove("slides")
    after = [arm.data.bones[name].use_local_location for name in names]
    check("a bone's setting goes back though Edit Mode was entered since", all(during) and not any(after) and not builder._stuck, f"{during} -> {after} {builder._stuck}")
    builder._current = "gone"
    builder._slide_own((arm, names[-1]))
    held = builder._track("bone_constraint", arm.pose.bones[names[-1]], RigUtils.add_bone_constraint(arm, names[-1], "COPY_LOCATION", target=arm))
    builder._track("attrs", held, {"influence": 0.5})
    builder._current = None
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="EDIT")
    arm.data.edit_bones.remove(arm.data.edit_bones[names[-1]])
    bpy.ops.object.mode_set(mode="OBJECT")
    # Bug, fixed 2026-12-29: the place of its pose, and a setting of its constraint, were written
    # into the memory Blender had freed, and it fell over a while later, now and then.
    undone = builder.remove("gone")
    check("a bone taken away since is no edit to give back", undone == 0 and not builder._stuck, f"undone={undone} {builder._stuck}")

    # Bug, fixed 2026-12-24: what a record drove stayed at the last value its driver gave.
    for what, plug in (("a channel", "/one.translate.x"), ("a property of a person's", "/one.reach")):
        lead, one = scene("lead", "one")
        lead["amount"], one["reach"], one.location = 5.0, 0.25, (0.5, 0.0, 0.0)
        bpy.context.view_layer.update()
        reads = lambda: tuple(round(value, 4) for value in (one.location[0], one["reach"]))
        was = reads()
        builder, result = built([lead, one], number("r_drives", plug, {"plug": "/lead.amount"}))
        bpy.context.view_layer.update()
        driven = reads()
        builder.remove("r_drives")
        bpy.context.view_layer.update()
        check(f"{what} a record drove stands where it stood", result["built"] == ["r_drives"] and driven != was == reads(), f"built={result['built']} {was} -> {driven} -> {reads()}")

    # Bug, fixed 2026-12-24: a driver whose node had gone with another record was still read, and
    # Blender fell over what was no longer there.
    lead, one = scene("lead", "one")
    builder = RigGraphBuilder()
    builder._current = "r_one"
    builder._track("object", None, one)
    builder._current = "r_two"
    fcurves = [builder._track("driver", one, RigUtils._driver_add(one, "location", axis)) for axis in range(3)]
    builder._current = None
    builder.remove("r_one")
    reads = []

    class Gone:
        """The curve of a driver, by whether it is read."""

        def __getattr__(self, name):
            reads.append(name)
            return "location" if name == "data_path" else 0

    builder._created["r_two"] = [edit._replace(made=Gone()) for edit in builder._created["r_two"]]
    builder.remove("r_two")
    check("a driver that went with its node is not read again", reads == [] and not builder._stuck, f"read={reads} {builder._stuck}")

    # Bug, fixed 2026-12-24: a slider whose old range lay over the new one came back cut by it,
    # and its shape at the value its driver gave last.
    lead = scene("lead")[0]
    lead["amount"] = 0.75
    data = bpy.data.meshes.new("face")
    data.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
    face = bpy.data.objects.new("face", data)
    bpy.context.scene.collection.objects.link(face)
    face.shape_key_add(name="Basis")
    block = face.shape_key_add(name="smile")
    block.slider_max, block.slider_min, block.value = 3.0, 2.0, 2.5
    bpy.context.view_layer.update()
    reads = lambda: tuple(round(getattr(block, name), 4) for name in ("slider_min", "slider_max", "value"))
    was = reads()
    says = {"id": "r_smile", "shape": "channel", "op": "expr", "target": "/face.stated.blendShapeWeights:smile", "sources": [{"role": "a", "plug": "/lead.amount"}], "params": {"expr": "clamp(a, 0.0, 1.0)"}}
    builder, result = built([lead, face], says)
    bpy.context.view_layer.update()
    driven = reads()
    builder.remove("r_smile")
    bpy.context.view_layer.update()
    check("a shape and its slider stand as they stood", result["built"] == ["r_smile"] and was == (2.0, 3.0, 2.5) == reads() and driven == (0.0, 1.0, 0.75), f"built={result['built']} {result['report'] if not result['built'] else ''} {was} -> {driven} -> {reads()}")

    # Bug, fixed 2026-12-25: a limit with a turn order of its own stayed on the axis a build had pointed
    # its bone by, once that build was taken back.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    skel = RigUtils.create_armature("skel")
    with RigUtils._active_mode(skel, "EDIT"):
        above = None
        for at, name in enumerate(("j1", "j2", "j3", "j4")):  # each stands off the chain, its X down it
            bone = skel.data.edit_bones.new(name)
            bone.head, bone.tail = (2.0 * at, 0.0, 0.5 * (at == 3)), (2.0 * at, 0.0, 0.5 + 0.5 * (at == 3))
            bone.align_roll(Vector((0.0, -1.0, 0.0)))
            bone.parent, above = above, bone
    knee = skel.pose.bones["j2"]
    knee.rotation_mode = "XYZ"
    RigUtils.limit(knee, "rotation_euler", {0: (math.radians(-10), math.radians(40))}, "XYZ")
    goal = bpy.data.objects.new("goal", None)
    bpy.context.scene.collection.objects.link(goal)
    goal.location = (6.0, 0.0, 0.5)
    chain = ["/skel/j1", "/skel/j1/j2", "/skel/j1/j2/j3", "/skel/j1/j2/j3/j4"]
    limit = next(con for con in knee.constraints if con.type == "LIMIT_ROTATION")
    reads = lambda: (limit.euler_order, *((axis, round(math.degrees(getattr(limit, f"min_{axis}"))), round(math.degrees(getattr(limit, f"max_{axis}")))) for axis in "xyz" if getattr(limit, f"use_limit_{axis}")))
    was = reads()  # its plane comes of the goal, which a chain that rests straight cannot say: the build raises once it has pointed the bones
    result = RigGraphBuilder().build(
        {
            "version": 1, "source": SOURCE, "policy": {"fallback": "bake"}, "nodes": [{"id": "/skel"}, {"id": "/goal"}, *({"id": one, "kind": "joint"} for one in chain)],
            "records": [{"id": "r_ik", "shape": "transform", "op": "ik", "target": {"chain": chain, "channels": ["rotate"]}, "sources": [{"id": "/goal", "role": "goal"}], "params": {"pole_ref": {"kind": "goal"}}}],
        },
        [skel, goal],
    )  # fmt: skip
    check("a limit with an order of its own is back on its axis", was == ("XYZ", ("x", -10, 40)) == reads() and "these rest straight" in str(result["report"]), f"was={was} back={reads()} {result['report']}")
except Exception as e:
    traceback.print_exc()
    check("test raised", False, repr(e))

passed = sum(1 for line in lines if line.startswith("OK"))
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if all(ln.startswith('OK') for ln in lines) else 'FAIL'}=== ({passed}/{len(lines)})")
