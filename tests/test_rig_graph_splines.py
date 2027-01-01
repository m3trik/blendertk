# coding=utf-8
"""Spline chains built without Blender's own Spline IK (``rig_utils/_rig_graph_splines.py``), and how
long a curve is told to be.

Run: blender -b --factory-startup --python blendertk/tests/test_rig_graph_splines.py
"""

import gzip
import math
import os
import shutil
import sys
import tempfile
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
for _repo in ("pythontk", "uitk", "blendertk"):
    sys.path.insert(0, os.path.join(ROOT, _repo))

lines = []


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}" + (f" -- {detail}" if detail != "" and not cond else ""))


tmp = tempfile.mkdtemp(prefix="btk_rig_graph_splines_")
try:
    import bpy
    import pythontk as ptk
    from pythontk.file_utils.ma_file.ma_shapes import MaCurveShape

    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport
    from blendertk.node_utils._node_groups import NodeInputs
    from blendertk.rig_utils._rig_graph_splines import SPLINE_HANDLE
    from blendertk.rig_utils.rig_graph_build import RigGraphBuilder
    from blendertk.rig_utils.rig_graph_extract import RigGraphExtractor

    # Bug, fixed 2026-12-26: a curve's length was the sum of a few chords, up to a thousandth short: a
    # chain stretched by it fell short joint after joint, and one whose up runs nearly along it rolled
    # 3 degrees, so a rig of 188 parts came baked. One node group tells it now, whole and up to a place.
    points = [[0.0, 0.0, 0.0], [2.0, 3.0, 1.0], [5.0, 4.0, -1.0], [8.0, 1.0, 2.0], [11.0, 2.0, 0.0], [12.0, 5.0, 3.0]]
    knots = [0, 0, 0, 1, 2, 3, 3, 3]
    lead = bpy.data.objects.new("lead", None)
    one = bpy.data.objects.new("one", None)
    for name in ("grip", "part", "own"):
        one[name] = 0.0
    for obj in (lead, one):
        bpy.context.scene.collection.objects.link(obj)
    bpy.context.view_layer.update()
    skin = {"id": "r_way", "shape": "points", "op": "skin", "target": {"id": "/way", "points": "all"}, "sources": [{"id": "/lead", "role": "influence"}]}
    skin["params"] = {"geometry": "curve", "weights": [[1.0]] * len(points), "bind": [list(ptk.MaMatrix.IDENTITY)], "rest_points": points}
    spot = {"id": "r_spot", "shape": "transform", "op": "path", "target": {"id": "#spot", "channels": ["world"]}, "sources": [{"id": "/way", "role": "curve"}]}
    spot["params"] = {"kind": "point", "u": 1.3, "parametric": [0.0, 1.0, 2.0, 3.0], "follow": False}
    reads = {"/one.grip": {}, "/one.part": {"to": "#spot"}, "/one.own": {"space": "/lead"}}
    grips = [{"id": f"r_{to[5:]}", "shape": "channel", "op": "linear", "target": to, "sources": [{"role": "a", "measure": "arc_length", "id": "/way", **more}], "params": {"scale": 1.0, "offset": 0.0}} for to, more in reads.items()]
    nodes = [{"id": "/lead"}, {"id": "/one"}, {"id": "#spot", "kind": "derived"}, {"id": "/way", "kind": "curve", "shape": {"form": "open", "degree": 3, "knots": knots, "cvs": points}}]
    builder = RigGraphBuilder()
    result = builder.build({"version": 1, "source": {"app": "maya", "linear_unit": "m", "up_axis": "z", "census": {}}, "policy": {"fallback": "bake"}, "nodes": nodes, "records": [skin, spot, *grips]}, [lead, one])
    lead.scale = (2.0, 2.0, 2.0)
    bpy.context.view_layer.update()
    held = MaCurveShape(3, 0, knots, points)
    fine = [held.at(3.0 * at / 30000) for at in range(30001)]
    steps = [2.0 * math.dist(a, b) for a, b in zip(fine, fine[1:])]
    long = {"grip": sum(steps), "part": sum(steps[:13000]), "own": 0.5 * sum(steps)}
    way = bpy.data.objects.get("way")
    check("a curve is as long as Maya has it, whole, up to a place of it, and in a node's space", len(result["built"]) == 5 and all(abs(one[name] - long[name]) < 1e-5 * long[name] for name in long), (result["built"], [e for e in result["report"] if e["kind"] == "failed"], dict(one), long))
    solves = [obj.name for obj in bpy.data.objects if any(made.type == "NODES" for made in obj.modifiers)]
    check("a length up to a place is told by what places that", sorted(solves) == ["spot.path_solve", "way.arc_length_solve", "way.arc_length_solve.001"], solves)
    told = [record for record in RigGraphExtractor().extract([obj for obj in bpy.data.objects])["records"] if record["shape"] == "channel"]
    said = {record["target"][5:]: {key: value for key, value in record["sources"][0].items() if key != "role"} for record in told}
    way_said = {"measure": "arc_length", "id": "/way"}
    check("each is read as the measure it is", said == {"grip": way_said, "part": {**way_said, "to": "#spot"}, "own": {**way_said, "space": "/lead"}}, said)

    # Taken apart by hand: the curve each of the three reads, then what holds the stand of the place.
    def told_of():
        left = RigGraphExtractor().extract([obj for obj in bpy.data.objects])["records"]
        return [r for r in left if r["op"] == "path" or any(s.get("measure") == "arc_length" for s in r["sources"])]

    for host in [bpy.data.objects[name] for name in solves]:
        NodeInputs(next(made for made in host.modifiers if made.type == "NODES"))["Curve"] = None
    check("a place of a curve that is gone is no path, and no length", not told_of(), told_of())
    stand = bpy.data.objects["spot"]
    stand.constraints[0].target = None
    check("nor is one whose stand has lost what places it", not told_of(), told_of())
    stand.constraints.clear()
    check("or holds nothing at all", not told_of(), told_of())

    # Chains Blender's own solver matches stay its own; one group lays all the others.
    source = os.path.join(tmp, "apart.ma")
    with gzip.open(os.path.join(ROOT, "pythontk", "tests", "fixtures", "ma_splines_apart.ma.gz"), "rb") as packed, open(source, "wb") as plain:
        shutil.copyfileobj(packed, plain)
    for lap in ("landed", "landed again beside it"):
        if lap == "landed":
            bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(source)
        laid = [obj for obj in bpy.data.objects for made in obj.modifiers if made.type == "NODES" and made.node_group.name.startswith(SPLINE_HANDLE.name)]
        own = {bone.name.split("_")[0] for arm in bpy.data.objects if arm.type == "ARMATURE" for bone in arm.pose.bones for con in bone.constraints if con.type == "SPLINE_IK"}
        trees = [tree.name for tree in bpy.data.node_groups if tree.name.startswith(SPLINE_HANDLE.name)]
        times = 1 if lap == "landed" else 2
        check(f"{lap}: each chain has a solver, one group for all that Blender's own does not match", (len(laid), own, trees) == (13 * times, {"underjoint", "hose"}, [SPLINE_HANDLE.name]), (len(laid), own, trees))
    # What it draws is a dot at each joint, and nothing in a render.
    depsgraph, apart = bpy.context.evaluated_depsgraph_get(), []
    for obj in laid:
        arm, bones = obj.parent, sorted((con.sample_index, bone) for bone in obj.parent.pose.bones for con in bone.constraints if con.type == "GEOMETRY_ATTRIBUTE" and con.target == obj)
        shown, stands = obj.evaluated_get(depsgraph), arm.evaluated_get(depsgraph)
        apart += [(shown.matrix_world @ shown.data.vertices[at].co - stands.matrix_world @ stands.pose.bones[bone.name].head).length for at, bone in bones]
    check("what lays a chain is drawn as a dot at each joint", len(apart) > 26 and max(apart) < 1e-4 and all(obj.hide_render and not obj.data.edges for obj in laid), max(apart, default=None))
except Exception as e:  # noqa: BLE001 - reported as a failed suite
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

ok = all(line.startswith("OK") for line in lines)
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
