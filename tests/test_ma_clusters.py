"""blendertk clusters test (``_clusters.py``): Maya's ``cluster`` made as a node group, each point
where Maya has it, and stated as a ``cluster`` again; what a person changes of one here with it.

Run: blender --background --factory-startup --python blendertk/tests/test_ma_clusters.py

Added: 2026-12-24. Maya's truth is ``pythontk/tests/fixtures/ma_deforms.json.gz``.
"""

import gzip
import json
import logging
import os
import re
import shutil
import sys
import tempfile
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
MONO = os.path.dirname(os.path.dirname(HERE))
for _repo in ("pythontk", "uitk", "blendertk"):
    sys.path.insert(0, os.path.join(MONO, _repo))

import bpy  # noqa: E402
import numpy as np  # noqa: E402
import pythontk as ptk  # noqa: E402 -- after the sibling paths above

from blendertk.env_utils.ma_file._clusters import CLUSTER, _Cluster  # noqa: E402
from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge  # noqa: E402
from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport  # noqa: E402
from blendertk.node_utils._node_groups import NodeInputs  # noqa: E402

lines, heard = [], []
tmp = tempfile.mkdtemp(prefix="btk_ma_clusters_")


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail and not cond else ''}")


#: A curve a cluster bends, and a locator as long as it is, as a share of its rest.
LENGTH = """//Maya ASCII 2025 scene
requires maya "2025";
currentUnit -l centimeter -a degree -t film;
createNode transform -n "rule";
createNode nurbsCurve -n "ruleShape" -p "rule";
	setAttr -k off ".v";
	setAttr ".tw" yes;
createNode nurbsCurve -n "ruleShapeOrig" -p "rule";
	setAttr -k off ".v";
	setAttr ".io" yes;
	setAttr ".gtag[0].gtagnm" -type "string" "pull";
	setAttr ".gtag[0].gtagcmp" -type "componentList" 1 "cv[4:5]";
	setAttr ".cc" -type "nurbsCurve"
		3 3 0 no 3
		8 0 0 0 1 2 3 3 3
		6
		0 0 24
		3 1 26
		6 4 22
		9 3 27
		12 0 28
		15 1 24
		;
createNode transform -n "pullHandle";
	setAttr ".rp" -type "double3" 13.5 0.5 26 ;
	setAttr ".sp" -type "double3" 13.5 0.5 26 ;
createNode clusterHandle -n "pullHandleShape" -p "pullHandle";
	setAttr -k off ".v";
	setAttr ".or" -type "double3" 13.5 0.5 26 ;
createNode transform -n "gauge";
createNode locator -n "gaugeShape" -p "gauge";
	setAttr -k off ".v";
createNode cluster -n "pull";
	setAttr ".ip[0].gtg" -type "string" "pull";
	setAttr ".gm[0]" -type "matrix" 1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1;
createNode animCurveTL -n "pullHandle_translateX";
	setAttr ".tan" 18;
	setAttr -s 2 ".ktv[0:1]"  1 0 24 6;
createNode animCurveTA -n "pullHandle_rotateY";
	setAttr ".tan" 18;
	setAttr -s 2 ".ktv[0:1]"  1 0 24 40;
createNode curveInfo -n "rule_info";
createNode multiplyDivide -n "rule_share";
	setAttr ".op" 2;
	setAttr ".i2" -type "float3" 19.263792 1 1 ;
select -ne :time1;
	setAttr ".o" 1;
connectAttr "pull.og[0]" "ruleShape.cr";
connectAttr "ruleShapeOrig.ws" "pull.ip[0].ig";
connectAttr "ruleShapeOrig.l" "pull.orggeom[0]";
connectAttr "pullHandle.wm" "pull.ma";
connectAttr "pullHandleShape.x" "pull.x";
connectAttr "pullHandle_translateX.o" "pullHandle.tx";
connectAttr "pullHandle_rotateY.o" "pullHandle.ry";
connectAttr "ruleShape.ws" "rule_info.ic";
connectAttr "rule_info.al" "rule_share.i1x";
connectAttr "rule_share.ox" "gauge.sx";
"""
#: How long it is by Maya 2025, at four frames.
GAUGED = {1: 1.0, 7.5: 1.050286, 13: 1.138486, 24: 1.257376}


class Heard(logging.Handler):
    def emit(self, record):
        if record.levelno >= logging.WARNING:
            heard.append(record.getMessage())


def land(path):
    del heard[:]
    bpy.ops.wm.read_factory_settings(use_empty=True)
    MayaSceneImport().import_scene(path)


def home(name, up="y"):
    path = os.path.join(tmp, f"{name}.ma")
    MayaBridge().write_transfer(path, params={"RIG_MODE": "rig", "UP_AXIS": up})
    return path


def drawn(name, frame):
    """The points of *name* in its own space, as Blender works them out."""
    bpy.context.scene.frame_set(frame)
    held = bpy.data.objects[name].evaluated_get(bpy.context.evaluated_depsgraph_get())
    return np.array([vertex.co[:] for vertex in held.data.vertices], "f8")


def stated(path, name, frame):
    """The same as the file at *path* says them, by Maya's laws."""
    scene = ptk.MaText.load(path)
    values = ptk.MaEval(scene)
    values.go(float(frame))
    return np.array(ptk.MaDeforms.points(values, next(iter(ptk.MaMesh.under(values, scene.find(name)[0])))), "f8")


def off(at, truth):
    """How far the farthest point *at* tells (``at(mesh, frame)``) is from Maya's."""
    return max(float(np.abs(at(name, int(float(frame))) - np.reshape(want, (-1, 3))).max()) for frame, rows in truth.items() for name, want in rows.items())


def kinds(path):
    """What the file at *path* holds of a scene's own; a handle's shape is called by its node."""
    held = ("cluster", "clusterHandle", "transform", "mesh", "joint", "skinCluster", "blendShape", "animCurveTA", "animCurveTL", "animCurveTU")
    return sorted((node.type, "" if node.type == "clusterHandle" else node.name) for node in ptk.MaText.load(path).nodes.values() if node.type in held and node.name not in ("persp", "top", "front", "side"))


try:
    for logger in (MayaSceneImport().logger, MayaBridge().logger):
        logger.addHandler(Heard())
    with gzip.open(os.path.join(MONO, "pythontk", "tests", "fixtures", "ma_deforms.json.gz"), "rt", encoding="utf-8") as packed:
        scenes = json.load(packed)

    def held(name):
        path = os.path.join(tmp, f"{name}_sent.ma")
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(scenes[name]["ma"])
        return path, scenes[name]["truth"]

    # Moved, turned, each point by a share of its own, a part of the mesh, sized, under what moves,
    # relative, bound to a control, bound where it does not stand, two in a row, two meshes by one.
    # (Bug, fixed 2026-12-24: a cluster was left out, the mesh told of as before it.)
    for name in ("cl_move", "cl_turn", "cl_turns", "cl_part", "cl_scaled", "cl_parented", "cl_relative", "cl_wired_pre", "cl_node_unbound", "cl_weighted_node", "cl_two", "cl_two_meshes"):
        sent, truth = held(name)
        land(sent)
        check(f"{name}: each point stands where Maya has it", off(drawn, truth) < 1e-4, off(drawn, truth))
        check(f"{name}: and nothing is said of it", not heard, heard)
        first = home(f"{name}1")
        there = lambda mesh, frame: stated(first, mesh, frame)  # noqa: E731
        check(f"{name}: home, each does", off(there, truth) < 1e-3, off(there, truth))
        check(f"{name}: with the nodes it left with", kinds(first) == kinds(sent), set(kinds(first)) ^ set(kinds(sent)))
        land(first)
        second = home(f"{name}2")
        check(f"{name}: and the same again", kinds(second) == kinds(first) and off(lambda mesh, frame: stated(second, mesh, frame), truth) < 1e-3)

    # Bug, fixed 2026-12-30: a handle at the top of a file whose up axis is not the scene's stands turned by the
    # change of it, which was stated as its rotate axis; Maya turns a share by that share of it, so none was
    # stated: a mesh of a scene made Z-up went home bent by nothing.
    for name in ("cl_move", "cl_turn", "cl_turns", "cl_part", "cl_scaled", "cl_parented", "cl_relative", "cl_wired_pre", "cl_node_unbound", "cl_weighted_node", "cl_two", "cl_two_meshes"):
        sent, truth = held(name)
        land(sent)
        across = lambda path: sorted((kind, called[:-1] if kind in ("animCurveTA", "animCurveTL") else called) for kind, called in kinds(path))  # noqa: E731 -- what goes along Y in the one goes along Z in the other
        for lap, up in enumerate("zzyy"):  # a Y-up scene to a Z-up file, that one's to itself, it to a Y-up one, and that one's to itself
            path = home(f"{name}_{lap}", up)
            there = lambda mesh, frame: stated(path, mesh, frame)  # noqa: B023, E731
            check(f"{name}, lap {lap + 1} to {up} up: with the nodes it left with", across(path) == across(sent) if up == "z" else kinds(path) == kinds(sent), set(kinds(path)) ^ set(kinds(sent)))
            check(f"{name}, lap {lap + 1} to {up} up: each point stands where Maya has it", off(there, truth) < 1e-3, off(there, truth))
            land(path)
            check(f"{name}, lap {lap + 1} to {up} up: here too, and nothing is said of it", off(drawn, truth) < 1e-3 and not heard, (off(drawn, truth), heard))

    # Bug, fixed 2026-12-30: about a meter from the origin a relative cluster was none on its way home, what single
    # precision leaves of where it was bound told from nothing there and not from how far off that is.
    text = held("cl_relative")[0]
    with open(text, encoding="utf-8") as handle:
        text = handle.read()
    for stands in ((157.31, 0.0, 83.7), (1234.5, 77.7, -345.6)):
        point = " ".join(repr(at + by) for at, by in zip(stands, (0.0, -0.017007037997245789, 0.0)))
        sent = os.path.join(tmp, f"far{stands[0]}.ma")
        with open(sent, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(re.sub(r'(createNode transform -n "m";\n)', lambda found: found[1] + '\tsetAttr ".t" -type "double3" %r %r %r ;\n' % stands, text)
                         .replace("0 -0.017007037997245789 0 ;", f"{point} ;").replace("1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1;", "1 0 0 0 0 1 0 0 0 0 1 0 %r %r %r 1;" % stands))
        land(sent)
        truth = {frame: {"m": stated(sent, "m", frame)} for frame in (1, 12, 24)}
        path = home(f"far{stands[0]}_home")
        reach = 2e-6 * max(map(abs, stands))
        check(f"a relative cluster {stands[0]} cm off is one here", off(drawn, truth) < max(1e-4, 4.0 * reach) and np.abs(truth[24]["m"] - truth[1]["m"]).max() > 0.1, off(drawn, truth))
        check("and goes home as one", kinds(path) == kinds(sent) and off(lambda mesh, frame: stated(path, mesh, frame), truth) < max(1e-3, 4.0 * reach), (set(kinds(path)) ^ set(kinds(sent)), off(lambda mesh, frame: stated(path, mesh, frame), truth)))  # noqa: B023

    # Bug, fixed 2026-12-29: a hair from a quarter turn about its own Y, a handle under a turned group had each
    # point it takes a share of up to 0.016 cm off: its turn was read as three angles, of what rounding left there.
    hairs = (0.0, 1e-4, 5e-4, 1e-3, 5e-3)
    keyed = lambda rows: f'setAttr -s {len(rows)} ".ktv[0:{len(rows) - 1}]" ' + " ".join(f"{at + 1} {value!r}" for at, value in enumerate(rows)) + ";"  # noqa: E731
    quarter = held("cl_turns")[0]
    with open(quarter, encoding="utf-8") as handle:
        text = handle.read().replace('".ro" 2', '".ro" 0')
    group = 'createNode transform -n "g";\n\tsetAttr ".r" -type "double3" 33 21 47 ;\n\tsetAttr ".t" -type "double3" 3 1 2 ;\n'
    text = text.replace('createNode transform -n "pullHandle";', group + 'createNode transform -n "pullHandle" -p "g";')
    for axis, rows in {"X": [0.0] * len(hairs), "Y": [90.0 - by for by in hairs], "Z": [37.0] * len(hairs)}.items():
        text = re.sub(rf'(createNode animCurveTA -n "pullHandle_rotate{axis}";\n(?:\t.*\n){{2}}\t)setAttr -s 2 .*?;', lambda found: found[1] + keyed(rows), text)
    with open(quarter, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    land(quarter)
    far = {by: round(float(np.abs(drawn("m", at) - stated(quarter, "m", at)).max()), 5) for at, by in enumerate(hairs, 1)}
    check("a share of a turn a hair from a quarter about its own Y is Maya's", max(far.values()) < 1e-4, far)

    # ---- what no node group carries as Maya does is told of, and the mesh lands as before it --------
    for name in ("cl_all", "cl_angle", "cl_pivots", "cl_size"):
        land(held(name)[0])
        check(f"{name} is told of", any("cluster" in line for line in heard) and not any(map(_Cluster.worn_by, bpy.data.objects["m"].modifiers)), heard)

    # ---- what a person changes of one here goes home ---------------------------------------------------
    sent, truth = held("cl_part")
    land(sent)
    obj = bpy.data.objects["m"]
    (modifier,) = [modifier for modifier in obj.modifiers if CLUSTER.worn(modifier)]
    check("the points it takes are a vertex group of its name", obj.vertex_groups[0].name == modifier.name, [group.name for group in obj.vertex_groups])
    check("its handle is what the modifier points at", NodeInputs(modifier)["handle"].type == "EMPTY")
    was = drawn("m", 24)
    group = obj.vertex_groups[modifier.name]
    group.add([0, 1, 2], 0.25, "REPLACE")
    NodeInputs(modifier)["envelope"] = 0.5
    obj.update_tag()
    here = {frame: drawn("m", frame) for frame in (1, 12, 24)}
    check("points and an envelope set here move it", np.abs(here[24] - was).max() > 0.1)
    path = home("changed")
    gap = max(np.abs(stated(path, "m", frame) - here[frame]).max() for frame in here)
    check("and go home so", gap < 1e-3, gap)
    land(path)
    gap = max(np.abs(drawn("m", frame) - here[frame]).max() for frame in here)
    check("and come back so", gap < 1e-3, gap)

    # Bug, fixed 2026-12-25: the length of a curve clusters move, read in the world, came home keyed on
    # nothing, by 48 locators that stood along the curve.
    sent = os.path.join(tmp, "length.ma")
    with open(sent, "w", encoding="utf-8", newline="\n") as out:
        out.write(LENGTH)
    first = ptk.MaText.load(sent)
    said = ("transform", "cluster", "curveInfo", "multiplyDivide")  # the latter two are named by what they are for
    tree = lambda text: sorted((node.name if node.type in said[:2] else "", node.type) for node in text.nodes.values() if node.type in said and node.name not in ("persp", "top", "front", "side"))  # noqa: E731
    path = sent
    for lap in (1, 2):
        land(path)
        off = {}
        for frame, want in GAUGED.items():
            bpy.context.scene.frame_set(int(frame), subframe=frame % 1)
            got = bpy.data.objects["gauge"].evaluated_get(bpy.context.evaluated_depsgraph_get()).matrix_world.to_scale()[0]
            off[frame] = round(got / 0.01 - want, 4)
        check(f"lap {lap}: the length of a curve a cluster moves is what Maya measures", max(map(abs, off.values())) < 2e-3, off)
        path = home(f"length{lap}")
        text = ptk.MaText.load(path)
        check(f"lap {lap}: and goes home as what measures it, with nothing beside it", tree(text) == tree(first), tree(text))
        check(f"lap {lap}: no key more", sorted(node.name for node in text.nodes.values() if node.type.startswith("animCurve")) == ["pullHandle_rotateY", "pullHandle_translateX"], [node.name for node in text.nodes.values() if node.type.startswith("animCurve")])

    # A hook in part goes straight, a cluster by a share of each turn of its handle. One whose object stands
    # turned at the scene's root is one too, the axes of its handle the file's own (2026-12-30: it was sampled).
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, 24
    add = lambda name, data=None: (bpy.data.objects.new(name, data), scene.collection.objects.link(bpy.data.objects[name]))[0]  # noqa: E731
    over = add("over")
    over.location, over.scale = (1, 2, 0.5), (2, 2, 2)
    for name, above in (("under", over), ("alone", None)):
        data = bpy.data.curves.new(name, "CURVE")
        data.dimensions = "3D"
        line = data.splines.new("NURBS")
        line.points.add(4)
        line.order_u, line.use_endpoint_u = 4, True
        for at, point in enumerate(line.points):
            point.co = (at, at % 2, 0.3 * at, 1)
        way, grip = add(name, data), add(f"{name}_grip")
        grip.parent, grip.rotation_euler, grip.location = above, (0.5, 0.2, 1.1), (3, 0, 1)
        hook = way.modifiers.new("Hold", "HOOK")
        hook.object, hook.strength = grip, 0.4
        hook.vertex_indices_set([2, 3])
        bpy.context.view_layer.update()
        hook.matrix_inverse = grip.matrix_world.inverted()
        for frame, at, size in ((1, (3, 0, 1), 1), (24, (3, 2, 2), 1.5)):
            grip.location, grip.scale = at, (1, size, 1)
            grip.keyframe_insert("location", frame=frame)
            grip.keyframe_insert("scale", frame=frame)
    here = {}
    for frame in (1, 13, 24):
        scene.frame_set(frame)
        for name in ("under", "alone"):
            held = bpy.data.objects[name].evaluated_get(bpy.context.evaluated_depsgraph_get()).to_curve(bpy.context.evaluated_depsgraph_get(), apply_modifiers=True)
            here[name, frame] = np.array([point.co[:3] for point in held.splines[0].points])
    path = home("in_part")
    text = ptk.MaText.load(path)
    check("a hook in part whose object stands turned is a cluster, at the scene's root too", len([node for node in text.nodes.values() if node.type == "cluster"]) == 2, [node.name for node in text.nodes.values() if node.type == "cluster"])
    values = ptk.MaEval(text)
    far = {}
    for (name, frame), want in here.items():
        (drawn_by,) = [text.nodes[uid] for uid in text.find(name)[0].children if not text.nodes[uid].values.get("intermediateObject")]
        values.go(float(frame))
        world = np.array(ptk.MaCurveShape.of(values, drawn_by, "worldSpace[0]").points)
        far[name, frame] = round(float(np.abs(world * 0.01 - want @ [[1, 0, 0], [0, 0, -1], [0, 1, 0]]).max()), 6)
    check("each point as far as the hook takes it", max(far.values()) < 1e-5, far)

    def hooked(taken, splines=1):
        """A Bezier curve of three points, something riding it, and a hook of a keyed Empty for each of *taken*."""
        bpy.ops.wm.read_factory_settings(use_empty=True)
        put = lambda name, data=None: (bpy.data.objects.new(name, data), bpy.context.scene.collection.objects.link(bpy.data.objects[name]))[0]  # noqa: E731
        data = bpy.data.curves.new("way", "CURVE")
        data.dimensions = "3D"
        for at in range(splines):
            line = data.splines.new("BEZIER")
            line.bezier_points.add(2)
            for i, point in enumerate(line.bezier_points):
                point.handle_left_type = point.handle_right_type = "FREE"
                point.co = (2 * i, 2 * (i % 2) + 3 * at, 0)
                point.handle_left, point.handle_right = [(2 * i + by, 2 * (i % 2) + 3 * at, 0) for by in (-0.5, 0.5)]
        way, rider, grip = put("way", data), put("rider"), put("grip")
        con = rider.constraints.new("FOLLOW_PATH")
        con.target, con.use_fixed_location = way, True
        for frame, share in ((1, 0.0), (10, 1.0)):
            con.offset_factor = share
            con.keyframe_insert("offset_factor", frame=frame)
            grip.location = (share, 0, 0)
            grip.keyframe_insert("location", frame=frame)
        for at, rows in enumerate(taken):
            hook = way.modifiers.new(f"Hold{at}", "HOOK")
            hook.object = grip
            hook.vertex_indices_set(rows)
        bpy.context.scene.frame_start, bpy.context.scene.frame_end = 1, 10

    # Bug, fixed 2026-12-25: a hook the file states no cluster of was named in its rig, which failed.
    for name, taken, splines, clusters in (("of two splines", [[3, 4, 5]], 2, []), ("of an end's outer handle alone", [[8]], 1, []), ("of that beside one of a point", [[0], [3, 4, 5]], 1, ["Hold1"])):
        hooked(taken, splines)
        del heard[:]
        text = ptk.MaText.load(home("hooked"))
        check(f"a hook {name}: the rig names the clusters there are", not any("Rig failed" in line for line in heard) and [node.name for node in text.nodes.values() if node.type == "cluster"] == clusters, heard)

    # Bug, fixed 2026-12-25: stated with nothing asked of it before, what rides a hooked curve ran down its chords.
    from blendertk.env_utils.ma_file.ma_stating import MaStating

    rides = {}
    for taken in ((), ([0],)):  # that hook moves nothing
        hooked(taken)
        text = MaStating(list(bpy.context.scene.objects), (1, 10)).state()
        values = ptk.MaEval(text)
        rides[len(taken)] = []
        for frame in range(1, 11):
            values.go(float(frame))
            rides[len(taken)].append(np.array(values.world(text.find("rider")[0])).ravel())
    check("what rides a hooked curve runs as down one that is not", np.allclose(rides[0], rides[1], rtol=0.0, atol=1e-6), np.abs(np.subtract(rides[0], rides[1])).max())

except Exception as e:
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

ok = all(line.startswith("OK") for line in lines)
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
