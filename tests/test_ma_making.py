"""blendertk ``MaMaking`` test: a ``.ma`` made into Blender's objects with no Maya, and what
it made held against what the text says (``ptk.MaReading``).

Run: blender --background --factory-startup --python blendertk/tests/test_ma_making.py

Added: 2026-12-16. What Maya itself makes of such files is the transfer matrix's
(``m3trik/tests/rig_transfer``).
"""

import gzip
import logging
import math
import os
import shutil
import sys
import tempfile
import traceback
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
MONO = os.path.dirname(REPO)
for p in (REPO, os.path.join(MONO, "pythontk"), HERE):
    if p not in sys.path:
        sys.path.insert(0, p)

import bpy  # noqa: E402
import numpy as np  # noqa: E402
import pythontk as ptk  # noqa: E402 -- after the sibling paths above
import scene_states  # noqa: E402

from blendertk.anim_utils._anim_utils import AnimUtils  # noqa: E402
from blendertk.env_utils._node_landing import _NodeLanding  # noqa: E402
from blendertk.env_utils.ma_file.ma_making import MaMaking  # noqa: E402
from blendertk.node_utils._node_utils import NodeUtils  # noqa: E402
from blendertk.env_utils.maya_bridge._apparatus_landing import _ApparatusLanding  # noqa: E402
from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport  # noqa: E402
from blendertk.mat_utils._mat_utils import MatUtils  # noqa: E402
from blendertk.rig_utils._stand_ins import StandIns  # noqa: E402

lines = []
tmp = tempfile.mkdtemp(prefix="btk_ma_making_")
#: Maya's world, in centimeters and y up, as Blender's: meters, z up.
LAID = np.array([[0.01, 0, 0, 0], [0, 0, -0.01, 0], [0, 0.01, 0, 0], [0, 0, 0, 1.0]])
HEAD = """//Maya ASCII 2025 scene
requires maya "2025";
currentUnit -l centimeter -a degree -t film;
"""
RANGE = """createNode script -n "sceneConfigurationScriptNode";
    setAttr ".b" -type "string" "playbackOptions -min 1 -max 11 -ast 1 -aet 11 ";
"""
TRIANGLE = """    setAttr -s 3 ".vt[0:2]"  0 0 0 10 0 0 0 10 0;
    setAttr -s 3 ".ed[0:2]"  0 1 0 1 2 0 2 0 0;
    setAttr ".fc[0]" -type "polyFaces" f 3 0 1 2 ;
"""


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if str(detail) else ''}")


def near(a, b, within=1e-4):
    a, b = np.asarray(a, "f8"), np.asarray(b, "f8")
    return a.shape == b.shape and bool(np.abs(a - b).max() <= within)


def written(name, body):
    path = os.path.join(tmp, name + ".ma")
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(HEAD + body)
    return path


def land(name, body, **options):
    """*body* made in an empty scene."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    reading = ptk.MaReading(written(name, body))
    made = MaMaking.land(reading.nodes, **options)
    bpy.context.view_layer.update()
    return reading, made


def at(frame):
    bpy.context.scene.frame_set(frame)
    return bpy.context.evaluated_depsgraph_get()


def points(name, frame):
    """The world points of the mesh *name* as Blender draws it at *frame*."""
    obj = bpy.data.objects[name].evaluated_get(at(frame))
    out = np.array([v.co[:] for v in obj.data.vertices])
    return out @ np.array(obj.matrix_world)[:3, :3].T + np.array(obj.matrix_world)[:3, 3]


def laid(*places):
    """*places*, of Maya's world, in Blender's."""
    return np.array(places, "f8") @ LAID[:3, :3].T


def filed(reading, name, frame):
    """Where the points of the mesh *name* stand by the file *reading* at *frame*, in Blender's world."""
    reading.values.go(float(frame))
    node = reading.text.find(name)[0]
    shape = next(reading.text.nodes[uid] for uid in node.children if not reading.values.get(reading.text.nodes[uid], "intermediateObject"))
    world = np.reshape(reading.values.world(node), (4, 4))
    return laid(*(ptk.MaDeforms.points(reading.values, shape) @ world[:3, :3] + world[3, :3]))


def bends(reading, name, *frames):
    """Whether the mesh *name* bends as its skin does by the file *reading*, at each of *frames*."""
    return [round(float(np.abs(points(name, frame) - filed(reading, name, frame)).max()), 6) for frame in frames]


try:
    # ---- places, parents and motion
    _reading, made = land(
        "places",
        RANGE
        + """createNode transform -n "over";
    setAttr ".t" -type "double3" 10 20 30 ;
createNode transform -n "kid" -p "over";
    setAttr ".rp" -type "double3" 5 0 0 ;
    setAttr ".sp" -type "double3" 5 0 0 ;
createNode mesh -n "kidShape" -p "kid";
"""
        + TRIANGLE
        + """createNode animCurveTA -n "turn";
    setAttr ".tan" 2;
    setAttr -s 2 ".ktv[0:1]"  1 0 11 90;
createNode animCurveTU -n "seen";
    setAttr ".tan" 5;
    setAttr -s 2 ".ktv[0:1]"  1 1 6 0;
createNode transform -n "shut";
    setAttr ".v" no;
createNode transform -n "in" -p "shut";
createNode transform -n "lid";
createNode transform -n "under" -p "lid";
connectAttr "turn.o" "kid.ry";
connectAttr "seen.o" "lid.v";
""",
    )
    check("every node is made, under its own parent", {o.name: o.parent and o.parent.name for o in made} == {"over": None, "kid": "over", "shut": None, "in": "shut", "lid": None, "under": "lid"})
    check("the frame rate is the file's", bpy.context.scene.render.fps == 24, bpy.context.scene.render.fps)
    check("a mesh stands where Maya has it", near(points("kid", 1), laid((10, 20, 30), (20, 20, 30), (10, 30, 30))), points("kid", 1))
    check("and turns about its own pivot", near(points("kid", 11), laid((15, 20, 35), (15, 20, 25), (15, 30, 35))), points("kid", 11))
    seen = {frame: (at(frame), bpy.data.objects["under"].hide_viewport)[1] for frame in (5, 6)}
    check("what a parent's keys hide is hidden with it", seen == {5: False, 6: True}, seen)
    check("and what a parent hides, at rest", bpy.data.objects["in"].hide_viewport)

    # ---- a key that holds, beside ones that move its node
    # A size keyed about a pivot off the node moves it along one axis, so the place of a mirrored
    # one is refit there. A key that holds on another axis is on the channel that axis lands on:
    # Maya's up is its Y, and Blender's its Z. Any other is sized about that pivot itself. (Bug,
    # fixed 2026-12-27: its place was keyed too.)
    held = (
        RANGE
        + """createNode transform -n "top";
    setAttr ".t" -type "double3" 0 3 0 ;
    setAttr ".s" -type "double3" 1 1 -1 ;
    setAttr ".sp" -type "double3" 5 0 0 ;
createNode animCurveTU -n "wide";
    setAttr ".tan" 2;
    setAttr -s 2 ".ktv[0:1]"  1 1 11 2;
createNode animCurveTL -n "high";
    setAttr ".tan" 2;
    setAttr -s 2 ".ktv[0:1]"  1 3 11 3;
connectAttr "wide.o" "top.sx";
connectAttr "high.o" "top.ty";
"""
    )
    for what, body, wanted in (("refit", held, {0: 2, 2: 2}), ("its own", held.replace("1 1 -1 ;", "1 1 1 ;"), {2: 2})):
        land("held", body)
        keys = {c.array_index: len(c.keyframe_points) for c in AnimUtils.get_fcurves(bpy.data.objects["top"]) if c.data_path == "location"}
        check(f"a key that holds beside a place that is {what} is on the axis the file plays it on", keys == wanted, keys)

    # ---- the order a node turns in, keyed or not
    # Maya's own order (xyz) is Blender's default, a bone's quaternion included; another
    # is the node's rotation mode, as a keyed node's is.
    land(
        "orders",
        """createNode transform -n "holder";
createNode transform -n "spun" -p "holder";
    setAttr ".ro" 1;
createNode transform -n "plain" -p "holder";
createNode joint -n "j0";
createNode joint -n "j1" -p "j0";
    setAttr ".t" -type "double3" 4 0 0 ;
    setAttr ".ro" 2;
""",
    )
    arm = next(obj for obj in bpy.data.objects if obj.type == "ARMATURE")
    modes = {
        "spun": bpy.data.objects["spun"].rotation_mode,
        "plain": bpy.data.objects["plain"].rotation_mode,
        "j0": arm.pose.bones["j0"].rotation_mode,
        "j1": arm.pose.bones["j1"].rotation_mode,
    }
    check("a node at rest turns in its own order; Maya's own is Blender's default", modes == {"spun": "YZX", "plain": "XYZ", "j0": "QUATERNION", "j1": "ZXY"}, modes)

    # ---- which way is up: a node at the scene's root
    # Maya's up is Y and Blender's Z. The quarter turn between them stands in a root's delta
    # rotation, so its rotation is the node's own: its angles as they were set, in its own
    # order, a key on the channel it was set on. One whose rotate axis undoes the turn (as a
    # root made in Blender is stated) has no delta, and each of its channels is Blender's own.
    reading, _made = land(
        "up",
        RANGE
        + """createNode transform -n "rest";
createNode transform -n "turned";
    setAttr ".r" -type "double3" 10 20 30 ;
createNode transform -n "ordered";
    setAttr ".r" -type "double3" 10 20 30 ;
    setAttr ".ro" 3;
createNode transform -n "wound";
    setAttr ".r" -type "double3" 370 0 200 ;
createNode transform -n "native";
    setAttr ".r" -type "double3" 10 30 -20 ;
    setAttr ".ro" 3;
    setAttr ".ra" -type "double3" -90 0 0 ;
createNode transform -n "keyed";
createNode transform -n "under" -p "turned";
    setAttr ".r" -type "double3" 0 45 0 ;
createNode animCurveTA -n "spin";
    setAttr ".tan" 2;
    setAttr -s 2 ".ktv[0:1]"  1 0 11 90;
connectAttr "spin.o" "keyed.ry";
""",
    )
    quarter = (math.pi / 2, 0.0, 0.0)
    held = {name: bpy.data.objects[name] for name in ("rest", "turned", "ordered", "wound", "native", "keyed", "under")}
    said = {name: (obj.rotation_mode, [round(math.degrees(a), 3) for a in obj.rotation_euler], [round(a, 5) for a in obj.delta_rotation_euler]) for name, obj in held.items()}
    up = [round(a, 5) for a in quarter]
    check(
        "a root's rotation is its node's own, the up axis in its delta rotation",
        (said["rest"], said["turned"]) == (("XYZ", [0.0, 0.0, 0.0], up), ("XYZ", [10.0, 20.0, 30.0], up)),
        (said["rest"], said["turned"]),
    )
    check("in its node's own order", said["ordered"] == ("XZY", [10.0, 20.0, 30.0], up), said["ordered"])
    check("each angle as it was set, past a whole turn too", said["wound"] == ("XYZ", [370.0, 0.0, 200.0], up), said["wound"])
    check("one whose rotate axis undoes the turn has Blender's own channels, and no delta", said["native"] == ("XYZ", [10.0, 20.0, 30.0], [0.0, 0.0, 0.0]), said["native"])
    check("a node under another has no delta: its parent's axes are its own", said["under"] == ("XYZ", [0.0, 45.0, 0.0], [0.0, 0.0, 0.0]), said["under"])
    check("it stands up in a quaternion's delta too, should its mode be changed", near(held["rest"].delta_rotation_quaternion, (math.sqrt(0.5), math.sqrt(0.5), 0.0, 0.0)), list(held["rest"].delta_rotation_quaternion))
    keys = {c.array_index: [round(math.degrees(k.co[1]), 3) for k in c.keyframe_points] for c in AnimUtils.get_fcurves(held["keyed"]) if c.data_path == "rotation_euler"}
    check("a key on its Y is a key on its Y", keys == {1: [0.0, 90.0]}, keys)
    off = 0.0
    for frame in (1, 6, 11):
        at(frame)
        for uid, node in reading.nodes.nodes.items():
            obj = held.get(node.path.rsplit("|", 1)[-1])
            if obj is None:
                continue
            moves = {"rotate": np.array([[0.0, (frame - 1) * 9.0, 0.0]])} if obj.name == "keyed" else None
            local = reading.nodes.local(uid, moves)
            want = LAID @ (reading.nodes.world(node.parent) @ local if node.parent is not None else local).reshape(4, 4)
            off = ptk.RigVerify.worst((off, float(np.abs(np.array(obj.matrix_world) - want)[:3, :3].max()) / 0.01, float(np.abs(np.array(obj.matrix_world) - want)[:3, 3].max())))
    check("and each stands as Maya has it, at every frame", off < 1e-4, off)

    # ---- what a node turns about
    # Maya turns and sizes a node about its pivot; Blender, about its object's origin. So the
    # origin stands at the pivot: the location is the node's translate as it was set (a
    # frozen mesh's zero), the delta location holds the pivot, and what the node draws and
    # holds is measured from there. A turn about the pivot is then a turn alone: its keys
    # land as they were set, and move nothing.
    land(
        "pivots",
        RANGE
        + """createNode transform -n "frozen";
    setAttr ".rp" -type "double3" 0 12.5 0 ;
    setAttr ".sp" -type "double3" 0 12.5 0 ;
createNode mesh -n "frozenShape" -p "frozen";
"""
        + TRIANGLE
        + """createNode transform -n "door" -p "frozen";
    setAttr ".t" -type "double3" 1 2 3 ;
    setAttr ".rp" -type "double3" 5 0 0 ;
    setAttr ".sp" -type "double3" 5 0 0 ;
createNode mesh -n "doorShape" -p "door";
"""
        + TRIANGLE
        + """createNode transform -n "knob" -p "door";
    setAttr ".t" -type "double3" 4 1 0 ;
createNode mesh -n "knobShape" -p "knob";
"""
        + TRIANGLE
        + """createNode transform -n "moved";
    setAttr ".t" -type "double3" 3 0 0 ;
    setAttr ".rp" -type "double3" 5 0 0 ;
    setAttr ".rpt" -type "double3" 1 2 0 ;
    setAttr ".sp" -type "double3" 5 0 0 ;
createNode transform -n "slid" -p "frozen";
    setAttr ".t" -type "double3" 1 0 0 ;
    setAttr ".r" -type "double3" 0 0 90 ;
    setAttr ".rp" -type "double3" 2 0 0 ;
    setAttr ".rpt" -type "double3" -2 2 0 ;
    setAttr ".sp" -type "double3" 2 0 0 ;
createNode mesh -n "slidShape" -p "slid";
"""
        + TRIANGLE
        + """createNode animCurveTA -n "swing";
    setAttr ".tan" 2;
    setAttr -s 2 ".ktv[0:1]"  1 0 11 90;
connectAttr "swing.o" "door.ry";
""",
    )
    held = {name: bpy.data.objects[name] for name in ("frozen", "door", "knob", "moved")}
    said = {name: ([round(v, 5) for v in obj.location], [round(v, 5) for v in obj.delta_location]) for name, obj in held.items()}
    check("a frozen mesh's location is its zero, its pivot its delta location", said["frozen"] == ([0.0, 0.0, 0.0], [0.0, 0.0, 0.125]), said["frozen"])
    check("a node under another: its translate, and its pivot, in its parent's own axes", said["door"] == ([1.0, 2.0, 3.0], [5.0, 0.0, 0.0]), said["door"])
    check("a root's pivot that was moved stands in the delta location with it", said["moved"] == ([0.03, 0.0, 0.0], [0.06, 0.0, 0.02]), said["moved"])
    # Under a parent, how far a pivot was moved from where it turns (Maya's rotate pivot
    # translate, which keeps a turned node in place when its pivot is moved) is its
    # parent's inverse: the delta location is the pivot alone, the location the translate.
    slid = bpy.data.objects["slid"]
    told = ([round(v, 5) for v in slid.location], [round(v, 5) for v in slid.delta_location], [round(v, 5) for v in slid.matrix_parent_inverse.translation])
    check("a pivot moved under a parent: the pivot its delta location, the move its parent's inverse", told == ([1.0, 0.0, 0.0], [2.0, 0.0, 0.0], [-2.0, -10.5, 0.0]), told)
    check("and it stands as Maya has it", near(points("slid", 1), laid((1, 0, 0), (1, 10, 0), (-9, 0, 0)), 1e-4), points("slid", 1).round(4).tolist())
    check("what hangs under it keeps its translate: its parent's inverse holds the origin", (said["knob"], [round(v, 5) for v in held["knob"].matrix_parent_inverse.translation]) == (([4.0, 1.0, 0.0], [0.0, 0.0, 0.0]), [-5.0, 0.0, 0.0]), (said["knob"], list(held["knob"].matrix_parent_inverse.translation)))
    first = [round(v, 4) for v in held["frozen"].data.vertices[0].co]
    check("its points are measured from its origin", first == [0.0, -12.5, 0.0], first)
    keys = {(c.data_path, c.array_index): [round(math.degrees(k.co[1]), 3) for k in c.keyframe_points] for c in AnimUtils.get_fcurves(held["door"])}
    check("a turn about the pivot keys the turn alone, as it was set", keys == {("rotation_euler", 1): [0.0, 90.0]}, keys)
    stands = all(
        near(points(name, frame), laid(*want), 1e-4)
        for name, frame, want in (
            ("frozen", 1, ((0, 0, 0), (10, 0, 0), (0, 10, 0))),
            ("door", 1, ((1, 2, 3), (11, 2, 3), (1, 12, 3))),
            ("door", 11, ((6, 2, 8), (6, 2, -2), (6, 12, 8))),
            ("knob", 1, ((5, 3, 3), (15, 3, 3), (5, 13, 3))),
            ("knob", 11, ((6, 3, 4), (6, 3, -6), (6, 13, 4))),
        )
    )
    check("and each stands as Maya has it, turned about its pivot", stands, [points("door", 11).round(4).tolist(), points("knob", 11).round(4).tolist()])

    # A rig built on such a node is held to where that point stands: the file says where
    # the node's own frame stands, which is apart from the origin by the pivot. How far is
    # measured before the build (``ptk.RigLanding.stand``), so the driver stays live.
    paths = {}
    reading, made = land(
        "wheel",
        RANGE
        + """createNode transform -n "car";
createNode transform -n "wheel" -p "car";
    setAttr ".rp" -type "double3" 2 0 0 ;
    setAttr ".sp" -type "double3" 2 0 0 ;
createNode mesh -n "wheelShape" -p "wheel";
"""
        + TRIANGLE
        + """createNode unitConversion -n "to_turn";
    setAttr ".cf" 0.017453292519943295;
createNode animCurveTL -n "drive";
    setAttr ".tan" 2;
    setAttr -s 2 ".ktv[0:1]"  1 0 11 90;
connectAttr "drive.o" "car.tz";
connectAttr "car.tz" "to_turn.i";
connectAttr "to_turn.o" "wheel.rz";
""",
        made=paths,
    )
    from blendertk.rig_utils.rig_graph_build import RigGraphBuilder

    result = ptk.RigTransfer.apply(reading.rig(), RigGraphBuilder(paths), made, source_unit="cm", source_up_axis="y") or {}
    missed = [entry for entry in result.get("report", ()) if entry.get("kind") in ptk.ReportEntry.DEMOTED]
    check("a driver on a node that turns about its pivot is built and holds", bool(result.get("built")) and not missed, (result.get("built"), missed))
    wheel = bpy.data.objects["wheel"]
    live = [fc.data_path for fc in wheel.animation_data.drivers] if wheel.animation_data else []
    check("its turn is driven, about the pivot", live == ["rotation_euler"] and near(points("wheel", 11), laid((2, -2, 90), (2, 8, 90), (-8, -2, 90)), 1e-3), (live, points("wheel", 11).round(4).tolist()))

    # ---- what hangs under a bone
    # Blender hangs an object on a bone's end, and a bone runs along its own Y where a joint
    # runs along its X. Both are held by the object's parent inverse, as Blender's own
    # parenting to a bone holds them: the channels are then the node's as they were set.
    land(
        "under_a_joint",
        """createNode joint -n "hip";
    setAttr ".t" -type "double3" 0 5 0 ;
createNode joint -n "knee" -p "hip";
    setAttr ".t" -type "double3" 10 0 0 ;
createNode transform -n "prop" -p "hip";
    setAttr ".t" -type "double3" 1 2 3 ;
    setAttr ".r" -type "double3" 10 20 30 ;
createNode mesh -n "propShape" -p "prop";
"""
        + TRIANGLE,
    )
    prop = bpy.data.objects["prop"]
    told = (prop.parent_type, prop.parent_bone, [round(v, 4) for v in prop.location], [round(math.degrees(v), 3) for v in prop.rotation_euler], prop.rotation_mode)
    check("an object under a joint keeps its translate and its turn as they were set", told == ("BONE", "hip", [1.0, 2.0, 3.0], [10.0, 20.0, 30.0], "XYZ"), told)
    rx, ry, rz = (math.radians(v) for v in (10, 20, 30))
    turn = (
        np.array(((math.cos(rz), -math.sin(rz), 0), (math.sin(rz), math.cos(rz), 0), (0, 0, 1)))
        @ np.array(((math.cos(ry), 0, math.sin(ry)), (0, 1, 0), (-math.sin(ry), 0, math.cos(ry))))
        @ np.array(((1, 0, 0), (0, math.cos(rx), -math.sin(rx)), (0, math.sin(rx), math.cos(rx))))
    )
    want = np.array(((0, 0, 0), (10, 0, 0), (0, 10, 0)), "f8") @ turn.T + (1, 7, 3)
    check("and stands as Maya has it", near(points("prop", 1), laid(*want), 1e-4), points("prop", 1).round(4).tolist())

    # ---- what was made of each node
    paths = {}
    land("paths", 'createNode transform -n "over";\ncreateNode transform -n "kid" -p "over";\n', made=paths)
    check("each node's path tells the object made of it", paths == {"|over": ("over", ""), "|over|kid": ("kid", "")}, paths)
    paths = {}
    land("bones", 'createNode joint -n "hip";\ncreateNode joint -n "knee" -p "hip";\n', made=paths)
    held = {path: (bpy.data.objects[obj].type, bone) for path, (obj, bone) in paths.items()}
    check("and a joint's, the bone it is and the armature that holds it", held == {"|hip": ("ARMATURE", "hip"), "|hip|knee": ("ARMATURE", "knee")}, held)

    # ---- which of its joint's axes a bone runs along
    # A bone runs along its own Y; a joint's axes are free. Pointed at its children, a bone
    # says which of its joint's axes its Y and X are, in the FBX exporter's two words, where
    # they are not Maya's own (X down the chain, Y across): the statement back reads them.
    AXES = """createNode joint -n "a0";
createNode joint -n "a1" -p "a0";
    setAttr ".t" -type "double3" 10 0 0 ;
createNode joint -n "b0";
    setAttr ".t" -type "double3" 0 0 20 ;
    setAttr ".jo" -type "double3" 0 30 0 ;
createNode joint -n "b1" -p "b0";
    setAttr ".t" -type "double3" 0 10 0 ;
createNode joint -n "c0";
    setAttr ".t" -type "double3" 0 0 40 ;
createNode joint -n "c1" -p "c0";
    setAttr ".t" -type "double3" -10 0 0 ;
createNode transform -n "grp";
    setAttr ".t" -type "double3" 0 0 60 ;
    setAttr ".r" -type "double3" 0 0 90 ;
createNode joint -n "d0" -p "grp";
"""
    reading, _made = land("axes", AXES, align_bones=True)
    arms = [obj for obj in bpy.data.objects if obj.type == "ARMATURE"]
    held = {b.name: (arm, b) for arm in arms for b in arm.data.bones}
    said = {name: (b.get(NodeUtils.PRIMARY_BONE_AXIS_PROP), b.get(NodeUtils.SECONDARY_BONE_AXIS_PROP)) for name, (_arm, b) in held.items()}
    check("a bone whose joint's X runs down its chain says nothing, its end neither", said["a0"] == said["a1"] == (None, None), said)
    check("one whose joint's Y does says so, and its end as it does", said["b0"] == said["b1"] == ("Y", "X"), said)
    check("a mirrored joint's runs along its -X", said["c0"] == said["c1"] == ("-X", "Y"), said)
    check("a lone joint under a group says nothing, and no bone that stands for a transform does", said["d0"] == (None, None) and said.get("grp", (None, None)) == (None, None), said)
    off, aimed = 0.0, True
    for uid, node in reading.nodes.nodes.items():
        arm, bone = held.get(node.path.rsplit("|", 1)[-1], (None, None))
        if bone is None or not node.is_joint:
            continue
        joint = np.array(arm.matrix_world) @ np.array(bone.matrix_local) @ np.linalg.inv(np.array(NodeUtils.joint_turn(bone)))
        want = LAID @ reading.nodes.world(uid)
        off = ptk.RigVerify.worst((off, float(np.abs(joint[:3, :3] / 0.01 - want[:3, :3] / 0.01).max()), float(np.abs(joint[:3, 3] - want[:3, 3]).max())))
        for child in bone.children:
            way = np.array(child.head_local - bone.head_local)
            aimed = aimed and float(way @ np.array(bone.y_axis)) > 0.999 * float(np.linalg.norm(way))
    check("each bone points at its child", aimed)
    check("and its joint stands where the file has it, by the turn its words name", off < 1e-5, off)
    turns = {words: np.array(NodeUtils.axes_turn(*words)) for words in (("X", "Y"), ("Y", "X"), ("-X", "Y"), ("Z", "X"), ("-Z", "X"), ("-Y", "X"))}
    square = all(near(turn[:3, :3] @ turn[:3, :3].T, np.eye(3)) and abs(np.linalg.det(turn[:3, :3]) - 1.0) < 1e-9 for turn in turns.values())
    check("each pair of words names a quarter turn, Maya's own the one every joint crossed by", square and near(turns["X", "Y"], NodeUtils.JOINT_TURN) and near(turns["Y", "X"], np.eye(4)))
    check("and a turn reads back as its words", all(NodeUtils.turn_axes(turn) == words for words, turn in turns.items()), {w: NodeUtils.turn_axes(t) for w, t in turns.items()})

    # ---- a control's curve lands as the curve it is: Blender's spline of its order and points
    land(
        "curves",
        """createNode transform -n "ctrl";
createNode nurbsCurve -n "ctrlShape" -p "ctrl";
    setAttr ".cc" -type "nurbsCurve"
        3 1 0 no 3
        6 0 0 0 1 1 1
        4
        0 0 0
        100 0 0
        200 100 0
        300 100 0
        ;
createNode transform -n "ring";
createNode nurbsCurve -n "ringShape" -p "ring";
    setAttr ".cc" -type "nurbsCurve"
        3 8 2 no 3
        13 -2 -1 0 1 2 3 4 5 6 7 8 9 10
        11
        78 0 -78
        0 0 -110
        -78 0 -78
        -110 0 0
        -78 0 78
        0 0 110
        78 0 78
        110 0 0
        78 0 -78
        0 0 -110
        -78 0 -78
        ;
""",
    )
    ctrl, ring = bpy.data.objects["ctrl"], bpy.data.objects["ring"]
    drawn = [
        (obj.type, len(obj.data.splines), obj.data.splines[0].type, obj.data.splines[0].order_u, len(obj.data.splines[0].points), obj.data.splines[0].use_cyclic_u, obj.data.splines[0].use_endpoint_u)
        for obj in (ctrl, ring)
    ]
    check(
        "a control's curve lands as the curve it is: its order, its points (a periodic one's repeats left out), its ends",
        drawn == [("CURVE", 1, "NURBS", 4, 4, False, True), ("CURVE", 1, "NURBS", 4, 8, True, False)],
        drawn,
    )
    end = np.array(ctrl.matrix_world @ ctrl.data.splines[0].points[3].co.xyz)
    check("where Maya draws it, in meters", near(end, (3.0, 0.0, 1.0)), end)

    # ---- what a shape is named: Maya's own name for it is Blender's own for its data
    land(
        "named",
        """createNode transform -n "box";
createNode mesh -n "boxShape" -p "box";
createNode transform -n "crate";
createNode mesh -n "lid" -p "crate";
createNode transform -n "knob";
createNode nurbsCurve -n "dial" -p "knob";
    setAttr ".cc" -type "nurbsCurve" 1 1 0 no 3 2 0 1 2 0 0 0 1 0 0;
""",
    )
    named = {name: bpy.data.objects[name].data.name for name in ("box", "crate", "knob")}
    check(
        "a shape of Maya's own name lands as data of Blender's own (its object's); another keeps its name",
        named == {"box": "box", "crate": "lid", "knob": "dial"},
        named,
    )

    # ---- one shape at two places, a camera, a person's own properties
    _reading, made = land(
        "wares",
        RANGE
        + """createNode transform -n "one";
createNode mesh -n "shape" -p "one";
"""
        + TRIANGLE
        + """createNode transform -n "two";
    setAttr ".t" -type "double3" 50 0 0 ;
    addAttr -ci true -k true -sn "grade" -ln "grade" -at "double";
    addAttr -ci true -sn "word" -ln "word" -dt "string";
    setAttr ".word" -type "string" "left";
parent -s -nc -r -add "|one|shape" "two" ;
createNode animCurveTU -n "graded";
    setAttr ".tan" 2;
    setAttr -s 2 ".ktv[0:1]"  1 0 11 4;
createNode transform -n "eye";
    setAttr ".t" -type "double3" 0 0 100 ;
createNode camera -n "eyeShape" -p "eye";
    setAttr -k off ".v";
    setAttr ".fl" 50;
    setAttr ".cap" -type "double2" 1.41732 0.94488 ;
connectAttr "graded.o" "two.grade";
""",
    )
    one, two, eye = (bpy.data.objects[name] for name in ("one", "two", "eye"))
    check("a shape worn twice is one mesh", one.data is two.data and len(one.data.vertices) == 3)
    check("a property a person gave is kept", two.get("word") == "left", dict(two.items()))
    check("with its keys", (at(6), round(two["grade"], 4))[1] == 2.0, two["grade"])
    looks = np.array(eye.matrix_world.to_quaternion().to_matrix())[:, 2] * -1
    check("a camera keeps its lens and looks along Maya's -Z", abs(eye.data.lens - 50) < 1e-3 and near(looks, (0, 1, 0)), (eye.data.lens, looks))
    # What a person gave a shape is its data's: the way back states a data-block's own
    # properties on the shape (``MaStating``), so both ways are one rule.
    land(
        "shaped",
        'createNode transform -n "pot";\ncreateNode mesh -n "potShape" -p "pot";\n'
        + TRIANGLE
        + '    addAttr -ci true -sn "glaze" -ln "glaze" -dt "string";\n'
        '    setAttr ".glaze" -type "string" "blue";\n'
        '    addAttr -ci true -sn "rig_graph" -ln "rig_graph" -dt "string";\n'
        '    setAttr ".rig_graph" -type "string" "space";\n'
        'createNode transform -n "lens";\ncreateNode camera -n "lensShape" -p "lens";\n'
        '    addAttr -ci true -sn "stop" -ln "stop" -at "double";\n'
        '    setAttr ".stop" 2.8;\n'
        'createNode transform -n "mark";\ncreateNode locator -n "markShape" -p "mark";\n'
        '    addAttr -ci true -sn "kind" -ln "kind" -dt "string";\n'
        '    setAttr ".kind" -type "string" "left out";\n',
    )
    pot, lens, mark = (bpy.data.objects[name] for name in ("pot", "lens", "mark"))
    check(
        "a property a person gave a shape is its data's, a mark of the transfer's own is none",
        pot.data.get("glaze") == "blue" and "glaze" not in pot and "rig_graph" not in pot.data and abs(lens.data.get("stop", 0) - 2.8) < 1e-6,
        (dict(pot.data.items()), dict(pot.items()), dict(lens.data.items())),
    )
    check("an Empty has no data, so a locator shape's is left out", mark.data is None and "kind" not in mark, dict(mark.items()))
    land("bare", 'createNode transform -n "two";\n    addAttr -ci true -sn "word" -ln "word" -dt "string";\n    setAttr ".word" -type "string" "left";\n', properties=False)
    check("and are left out where they are not asked for", "word" not in bpy.data.objects["two"])
    # A mark of the transfer's own (``NodeUtils.TRANSFER_PROPS``) a statement once left as an
    # attribute is no property a person gave: one rule both ways (``NodeUtils.given_properties``).
    land(
        "marks",
        'createNode transform -n "three";\n'
        '    addAttr -ci true -sn "word" -ln "word" -dt "string";\n'
        '    setAttr ".word" -type "string" "left";\n'
        '    addAttr -ci true -sn "rig_graph" -ln "rig_graph" -dt "string";\n'
        '    setAttr ".rig_graph" -type "string" "space";\n'
        'createNode joint -n "hip";\n'
        '    addAttr -ci true -sn "primary_bone_axis" -ln "primary_bone_axis" -dt "string";\n'
        '    setAttr ".primary_bone_axis" -type "string" "Z";\n'
        '    addAttr -ci true -sn "grip" -ln "grip" -dt "string";\n'
        '    setAttr ".grip" -type "string" "kept";\n',
    )
    three = bpy.data.objects["three"]
    held = next((arm.pose.bones["hip"] for arm in bpy.data.objects if arm.type == "ARMATURE" and "hip" in arm.pose.bones), None)
    check(
        "a mark of the transfer's own lands as no property, what a person gave beside it does",
        held is not None
        and three.get("word") == "left"
        and "rig_graph" not in three
        and held.get("grip") == "kept"
        and NodeUtils.PRIMARY_BONE_AXIS_PROP not in held,
        (dict(three.items()), held and dict(held.items())),
    )

    # ---- a node's links to others (2026-12-20): a ``message`` attribute is a pointer property
    land(
        "links",
        """createNode transform -n "rig";
    addAttr -s false -ci true -sn "rigEnd" -ln "rigEnd" -at "message";
    addAttr -s false -ci true -sn "rigJoint" -ln "rigJoint" -at "message";
    addAttr -s false -ci true -sn "rigGone" -ln "rigGone" -at "message";
    addAttr -s false -ci true -m -sn "rigParts" -ln "rigParts" -at "message";
    addAttr -s false -ci true -m -sn "rigNone" -ln "rigNone" -at "message";
createNode transform -n "ctl_a" -p "rig";
createNode locator -n "ctl_aShape" -p "ctl_a";
createNode transform -n "box" -p "rig";
createNode mesh -n "boxShape" -p "box";
"""
        + TRIANGLE
        + """createNode joint -n "hip" -p "rig";
    addAttr -s false -ci true -sn "hipEnd" -ln "hipEnd" -at "message";
createNode joint -n "knee" -p "hip";
    setAttr ".t" -type "double3" 10 0 0 ;
createNode multiplyDivide -n "gear";
createNode objectSet -n "props_SET";
    setAttr ".ihi" 0;
createNode objectSet -n "bones_SET";
    setAttr ".ihi" 0;
connectAttr "ctl_a.iog" "props_SET.dsm" -na;
connectAttr "knee.iog" "bones_SET.dsm" -na;
connectAttr "ctl_a.msg" "rig.rigEnd";
connectAttr "hip.msg" "rig.rigJoint";
connectAttr "gear.msg" "rig.rigGone";
connectAttr "ctl_a.msg" "rig.rigParts[0]";
connectAttr "gear.msg" "rig.rigParts[1]";
connectAttr "knee.msg" "rig.rigParts[2]";
connectAttr "boxShape.msg" "rig.rigParts[3]";
connectAttr "props_SET.msg" "rig.rigParts[5]";
connectAttr "bones_SET.msg" "rig.rigParts[6]";
connectAttr "ctl_a.msg" "hip.hipEnd";
""",
    )
    rig, ctl, box = (bpy.data.objects[name] for name in ("rig", "ctl_a", "box"))

    def what(value):
        """What a link's property points at: a data-block, or the part its path names."""
        return value["id"].path_resolve(value["data_path"]) if hasattr(value, "keys") and not isinstance(value, bpy.types.ID) else value

    check("a link to an object is a pointer to it", rig.get("rigEnd") == ctl, rig.get("rigEnd"))
    part = rig.get("rigJoint")
    check(
        "a link to a bone names its armature and the bone's path from it",
        part is not None and sorted(part.keys()) == ["data_path", "id"] and part["id"] == rig and part["data_path"] == 'pose.bones["hip"]',
        part and dict(part),
    )
    check("a link to what nothing here stands for is none", "rigGone" not in rig, list(rig.keys()))
    many = rig.get("rigParts")
    check(
        "a link that takes many is a group of them, each by its place: an object, a bone, a shape's object, a set's grouping",
        many is not None
        and sorted(many.keys()) == ["0", "2", "3", "5", "6"]
        and [what(many[k]) for k in ("0", "2", "3")] == [ctl, rig.pose.bones["knee"], box]
        and what(many["5"]) == bpy.data.collections.get("props_SET")
        and what(many["6"]) == rig.data.collections_all.get("bones_SET"),
        many and {k: what(v) for k, v in many.items()},
    )
    none = rig.get("rigNone")
    check("one that takes many and links nothing is an empty group", none is not None and list(none.keys()) == [], none)
    check("a bone holds its node's links", rig.pose.bones["hip"].get("hipEnd") == ctl, dict(rig.pose.bones["hip"].items()))
    check("a link is one of what a link names, read back", [NodeUtils.linked(rig[name]) for name in ("rigEnd", "rigNone")] == [(False, {"0": ctl}), (True, {})])
    # A pointer whose target is gone reads None: it links nothing, and the rest stand.
    bpy.data.objects.remove(box)
    gone = NodeUtils.linked(rig["rigParts"])
    check("a group one of whose links is gone is still a group of links", gone is not None and gone[0] and sorted(gone[1]) == ["0", "2", "5", "6"], gone)
    # One to a part of a data-block that is gone (its data-block reads None) links nothing
    # too, and the rest of its group stand.
    spare = bpy.data.materials.new("spare")
    MatUtils.get_node_tree(spare, create=True)
    spare_out = next(node for node in spare.node_tree.nodes if node.bl_idname == "ShaderNodeOutputMaterial")
    rig["rigMixed"] = {"0": ctl, "1": NodeUtils.link_to(spare_out)}
    rig["rigPart"] = NodeUtils.link_to(spare_out)
    rig["rigOrder"] = {"10": ctl, "2": ctl}
    bpy.data.materials.remove(spare)
    check(
        "a link to a part of what is gone links nothing, and the rest of its group stand",
        (NodeUtils.linked(rig["rigMixed"]), NodeUtils.linked(rig["rigPart"])) == ((True, {"0": ctl}), (False, {})),
        (NodeUtils.linked(rig["rigMixed"]), NodeUtils.linked(rig["rigPart"])),
    )
    check("a group is read in the order of its places", list(NodeUtils.linked(rig["rigOrder"])[1]) == ["2", "10"], NodeUtils.linked(rig["rigOrder"]))
    bpy.data.objects.remove(ctl)
    check("a link to what is gone links nothing", NodeUtils.linked(rig.get("rigEnd")) == (False, {}), rig.get("rigEnd"))
    land("unlinked", 'createNode transform -n "rig";\n    addAttr -s false -ci true -sn "rigEnd" -ln "rigEnd" -at "message";\ncreateNode transform -n "a";\nconnectAttr "a.msg" "rig.rigEnd";\n', properties=False)
    check("and links are left out where properties are not asked for", "rigEnd" not in bpy.data.objects["rig"])

    # ---- a skin on two joints, and a shape that has an in-between
    _reading, made = land(
        "skin",
        RANGE
        + """createNode transform -n "rig";
createNode joint -n "root" -p "rig";
createNode joint -n "tip" -p "root";
    setAttr ".t" -type "double3" 10 0 0 ;
createNode transform -n "hide";
createNode mesh -n "hideShape" -p "hide";
    setAttr -k off ".v";
    setAttr ".io" yes;
"""
        + TRIANGLE.replace("10 0 0 0 10 0", "10 0 0 20 0 0")
        + """createNode mesh -n "hideShapeDeformed" -p "hide";
    setAttr -k off ".v";
createNode skinCluster -n "skin";
    setAttr -s 3 ".wl";
    setAttr ".wl[0].w[0]"  1;
    setAttr ".wl[1].w[1]"  1;
    setAttr ".wl[2].w[1]"  1;
    setAttr -s 2 ".pm";
    setAttr ".pm[0]" -type "matrix" 1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1;
    setAttr ".pm[1]" -type "matrix" 1 0 0 0 0 1 0 0 0 0 1 0 -10 0 0 1;
    setAttr ".gm" -type "matrix" 1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1;
createNode animCurveTA -n "bend";
    setAttr ".tan" 2;
    setAttr -s 2 ".ktv[0:1]"  1 0 11 90;
connectAttr "bend.o" "tip.rz";
connectAttr "root.wm" "skin.ma[0]";
connectAttr "tip.wm" "skin.ma[1]";
connectAttr "hideShape.w" "skin.ip[0].ig";
connectAttr "hideShape.o" "skin.orggeom[0]";
connectAttr "skin.og[0]" "hideShapeDeformed.i";
""",
    )
    rig = bpy.data.objects["rig"]
    check("joints are the bones of what they hang under", rig.type == "ARMATURE" and [b.name for b in rig.data.bones] == ["root", "tip"])
    check("a skin follows its joints", near(points("hide", 1), laid((0, 0, 0), (10, 0, 0), (20, 0, 0))) and near(points("hide", 11), laid((0, 0, 0), (10, 0, 0), (10, 10, 0))), points("hide", 11))
    worn = [(m.name, m.object.name) for m in bpy.data.objects["hide"].modifiers if m.type == "ARMATURE"]
    check("a skin a person named binds by a modifier of its name", worn == [("skin", "rig")], worn)
    with open(os.path.join(tmp, "skin.ma"), encoding="utf-8") as text:
        default = text.read().replace('-n "skin"', '-n "skinCluster1"').replace('"skin.', '"skinCluster1.')
    land("skin_default", default[len(HEAD):])
    worn = [m.name for m in bpy.data.objects["hide"].modifiers if m.type == "ARMATURE"]
    check("one Maya named itself binds by Blender's own name for one", worn == ["Armature"], worn)
    held = default.replace('createNode transform -n "hide";', 'createNode transform -n "props";\n    setAttr ".t" -type "double3" 0 5 0 ;\ncreateNode transform -n "hide" -p "props";')
    held = held.replace('".gm" -type "matrix" 1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1', '".gm" -type "matrix" 1 0 0 0 0 1 0 0 0 0 1 0 0 5 0 1')
    land("skin_held", held[len(HEAD):])
    hide = bpy.data.objects["hide"]
    check("a skinned mesh hangs under what the file hangs it under", hide.parent == bpy.data.objects.get("props") and hide.parent_type == "OBJECT", hide.parent)
    check(
        "and stands as bound there, its joints moving it",
        near(points("hide", 1), laid((0, 5, 0), (10, 5, 0), (20, 5, 0))) and near(points("hide", 11), laid((0, 5, 0), (5, 0, 0), (5, 10, 0))),
        points("hide", 11),
    )
    check("its channels are the file's own", near(np.array(hide.matrix_basis), np.eye(4)), np.array(hide.matrix_basis))
    own = np.array(hide.matrix_basis)  # what the later landings of this mesh are held to

    # ---- a group between the joints of a skin, bound turned, one of its angles keyed
    # Bug/Fixed 2026-12-19: its bone rests as bound, so no axis of it was its node's and its
    # turn was fitted: a quaternion with keys on every frame the fit needed (10 for the
    # file's 3 on the way back to Maya). Turned in its node's order from where it rests,
    # each angle is the node's less the one it rests at, and the file's keys are its keys.
    def turned(rx, ry, rz, move):
        """A Maya transform's matrix (rows, x first), *move* its translate."""
        cx, sx, cy, sy, cz, sz = (f(math.radians(v)) for v in (rx, ry, rz) for f in (math.cos, math.sin))
        about = np.array([[1, 0, 0], [0, cx, sx], [0, -sx, cx]]) @ np.array([[cy, 0, -sy], [0, 1, 0], [sy, 0, cy]]) @ np.array([[cz, sz, 0], [-sz, cz, 0], [0, 0, 1]])
        out = np.eye(4)
        out[:3, :3], out[3, :3] = about, move
        return out

    def tip_at(rx):
        return turned(0, 0, 0, (10, 0, 0)) @ turned(rx, 30, 10, (4, 0.5, 0))

    bound = np.linalg.inv(tip_at(0.0))
    between = default.replace('createNode joint -n "tip" -p "root";', 'createNode transform -n "mid" -p "root";\n    setAttr ".t" -type "double3" 4 0.5 0 ;\n    setAttr ".r" -type "double3" 0 30 10 ;\ncreateNode joint -n "tip" -p "mid";')
    between = between.replace('".pm[1]" -type "matrix" 1 0 0 0 0 1 0 0 0 0 1 0 -10 0 0 1', '".pm[1]" -type "matrix" ' + " ".join(repr(float(v)) for v in bound.flatten()))
    between = between.replace('connectAttr "bend.o" "tip.rz";', 'createNode animCurveTA -n "lean";\n    setAttr ".tan" 2;\n    setAttr -s 3 ".ktv[0:2]"  1 0 6 25 11 -10;\nconnectAttr "lean.o" "mid.rx";')
    land("skin_between", between[len(HEAD):])
    rig = bpy.data.objects["rig"]
    mid = rig.pose.bones.get("mid")
    curves = {(c.data_path.rpartition(".")[2], c.array_index): [round(math.degrees(k.co[1]), 3) for k in c.keyframe_points] for c in AnimUtils.get_fcurves(rig) if '"mid"' in c.data_path}
    check("a group between joints is a bone that turns in its node's order", mid is not None and mid.rotation_mode == "XYZ", mid and mid.rotation_mode)
    check("its one keyed angle is one curve, the file's keys its keys", curves == {("rotation_euler", 0): [0.0, 25.0, -10.0]}, curves)

    def moved(rx):
        """Where the two points bound to the tip stand, of Maya's world, with the group turned *rx*."""
        return (np.array([[10, 0, 0, 1], [20, 0, 0, 1.0]]) @ bound @ tip_at(rx))[:, :3]

    check(
        "and the skin under it follows the same",
        all(near(points("hide", frame)[1:], laid(*moved(rx))) for frame, rx in ((1, 0.0), (6, 25.0), (11, -10.0))),
        (points("hide", 6)[1:], laid(*moved(25.0))),
    )
    # A group that moves a skeleton and not its skinned mesh is a bone: Blender's modifier
    # takes an armature object's own motion out of a mesh not hung on it, where Maya's
    # joints carry what moves them into the skin. The mesh keeps its place in the scene.
    sized = default + 'createNode animCurveTU -n "rig_sx";\n    setAttr -s 2 ".ktv[0:1]"  1 1 11 2;\nconnectAttr "rig_sx.o" "rig.sx";\n'
    land("skin_sized", sized[len(HEAD):])
    hide, over = bpy.data.objects["hide"], bpy.data.objects["hide"].parent

    def lifted(arm):
        """Whether *arm* stands for Maya's world, the group ``rig`` a bone of it that holds the joints."""
        if arm is None or arm.type != "ARMATURE" or arm.get(NodeUtils.MAYA_NODE_TYPE_PROP) != MaMaking.WORLD:
            return False
        bones = arm.data.bones
        return "rig" in bones and bones["rig"].get(NodeUtils.MAYA_NODE_TYPE_PROP) == "transform" and bones["root"].parent == bones["rig"]

    check(
        "a keyed group over a skeleton, its skinned mesh beside it, is a bone of an armature over both",
        lifted(over) and "rig" not in bpy.data.objects,
        (over, sorted(o.name for o in bpy.data.objects)),
    )
    check(
        "which carries its motion to the mesh as Maya's joints do, the mesh where the file has it",
        near(points("hide", 11), laid((0, 0, 0), (20, 0, 0), (20, 10, 0))) and near(np.array(hide.matrix_basis), own),
        (np.round(points("hide", 11), 3).tolist(), np.round(np.array(hide.matrix_basis), 4).tolist()),
    )
    paths = sorted({fc.data_path for fc in AnimUtils.get_fcurves(over)})
    check("its keys are the group's own, on its bone", 'pose.bones["rig"].scale' in paths and not any(path.startswith("scale") for path in paths), paths)
    # But over a joint that sets a sized parent's size aside, which no bone passes such a skew on to,
    # an armature of its own stands for the group. The mesh beside it stands still in the one over both,
    # where a hidden bone stands in for each joint (``StandIns``).
    # Bug, fixed 2026-12-30: it hung on the group's armature, whose size its own node took.
    reading, _made = land("skin_skewed", sized[len(HEAD):] + 'setAttr "root.sx" 1.5;\nsetAttr "root.rz" 30;\nconnectAttr "root.s" "tip.is";\n')
    hide, over, group = bpy.data.objects["hide"], bpy.data.objects["hide"].parent, bpy.data.objects.get("rig")
    check("a group sized unevenly over a joint that sets its parent's size aside is an armature", group is not None and group.type == "ARMATURE" and [b.name for b in group.data.bones] == ["root", "tip"], (group, sorted(o.name for o in bpy.data.objects)))
    check("the mesh beside it is worn in the one over both", over.get(NodeUtils.MAYA_NODE_TYPE_PROP) == MaMaking.WORLD and group.parent is None and [m.object for m in hide.modifiers] == [over], (over, group.parent))
    follows = {bone.name: StandIns.joint(over, bone.name) for bone in over.data.bones}
    check("by a hidden bone for each of its joints", sorted(follows.values()) == [(group, "root"), (group, "tip")] and all(over.pose.bones[name].hide for name in follows), follows)
    at(11)
    check("its channels the file's own, whatever size the group has by then", near(np.array(hide.matrix_basis), own), np.round(np.array(hide.matrix_basis), 4).tolist())
    check("and it bends as Maya bends it", max(bends(reading, "hide", 1, 6, 11)) < 1e-3, bends(reading, "hide", 1, 6, 11))
    # A joint may be what gives such a joint its size: it stays a bone, and the joints under it are
    # an armature of their own, hung on that bone.
    leans = """createNode joint -n "over" -p "rig";
    setAttr ".s" -type "double3" 1 2.5 0.5 ;
createNode joint -n "mid" -p "over";
    setAttr ".t" -type "double3" 10 0 0 ;
    setAttr ".r" -type "double3" 10 40 30 ;
    setAttr ".s" -type "double3" 1.5 1.5 1.5 ;
    setAttr ".ssc" no;
createNode joint -n "low" -p "mid";
    setAttr ".t" -type "double3" 10 0 0 ;
    setAttr ".r" -type "double3" 50 20 80 ;
createNode transform -n "end" -p "low";
    setAttr ".t" -type "double3" 3 4 5 ;
connectAttr "over.s" "mid.is";
connectAttr "mid.s" "low.is";
"""
    reading, _made = land("joint_skewed", 'createNode transform -n "rig";\n' + leans)
    arms = {bone.name: (obj, obj.parent_bone) for obj in bpy.data.objects if obj.type == "ARMATURE" for bone in obj.data.bones}
    check("a joint sized unevenly over a joint that sets its parent's size aside holds an armature of those under it, on its bone", set(arms) >= {"over", "mid", "low"} and arms["mid"][1] == "over" and arms["low"] == arms["mid"] and arms["mid"][0].parent == arms["over"][0], arms)
    values = ptk.MaEval(reading.text)
    stands = laid(values.world(reading.text.find("end")[0])[12:15])[0]
    tip = bpy.data.objects.get("end")
    tip = np.array((tip or arms["low"][0]).matrix_world if tip else arms["low"][0].matrix_world @ arms["low"][0].pose.bones["end"].matrix)
    check("what hangs there stands where the file has it, lean and all", near(tip[:3, 3], stands), (np.round(tip[:3, 3], 4).tolist(), np.round(stands, 4).tolist()))
    # So where a skin has joints on both sides of it too: it is worn in the armature over them.
    # Bug, fixed 2026-12-30: they were one armature's, and stood unlike Maya's.
    both = default.replace('createNode joint -n "tip" -p "root";', 'createNode joint -n "tip" -p "low";')
    reading, _made = land("skin_joint_skewed", both[len(HEAD):].replace('createNode joint -n "tip"', leans.replace('-n "over" -p "rig"', '-n "over" -p "root"') + 'createNode joint -n "tip"'))
    check("each of its joints stands and bends it as Maya's", max(bends(reading, "hide", 1, 6, 11)) < 1e-3, bends(reading, "hide", 1, 6, 11))
    worn = bpy.data.objects["hide"].modifiers[0].object
    check("in one armature, by its own bones and those that stand in for the rest", {StandIns.joint(worn, group.name)[1] for group in bpy.data.objects["hide"].vertex_groups} == {"root", "tip"}, [group.name for group in bpy.data.objects["hide"].vertex_groups])
    # Bug, fixed 2026-12-26: a joint beside those that lean under such a one stayed its bone's and
    # was told as the armature's under it, as was that one itself: a skin of either and of a joint
    # in another group was split in two.
    beside = default.replace('createNode joint -n "tip" -p "root";', 'createNode transform -n "other";\n' + leans.replace('-n "over" -p "rig"', '-n "over" -p "other"') + 'createNode joint -n "tip" -p "over";')
    for name, body in (("beside", beside), ("itself", beside.replace('connectAttr "tip.', 'connectAttr "over.'))):
        reading, _made = land(f"skin_joint_{name}", body[len(HEAD):])
        arms = {bone.name: (obj.name, obj.parent_bone) for obj in bpy.data.objects if obj.type == "ARMATURE" for bone in obj.data.bones}
        check(f"those that take its size are an armature on its bone: {name}", arms["mid"] == arms["low"] == (arms["mid"][0], "over"), arms)
        check(f"and the skin bends as Maya bends it: {name}", max(bends(reading, "hide", 1, 6, 11)) < 1e-3, bends(reading, "hide", 1, 6, 11))
    # Bug, fixed 2026-12-26: under a node that is no bone the joints were made in two armatures.
    through = leans.replace('createNode joint -n "mid" -p "over";', 'createNode transform -n "cam" -p "over";\ncreateNode camera -n "camShape" -p "cam";\ncreateNode joint -n "mid" -p "cam";').replace('connectAttr "over.s" "mid.is";\n', "")
    land("joint_skewed_through", 'createNode transform -n "rig";\n' + through)
    bones = sorted(bone.name for obj in bpy.data.objects if obj.type == "ARMATURE" for bone in obj.data.bones)
    check("each joint under a camera under such a one is one bone, and the camera none", bones.count("mid") == bones.count("low") == 1 and "cam" not in bones, bones)
    # The same for a group put over the joints after the skin was bound, then moved: the bind
    # pose says the joints hung in the world then, so the group stood nowhere of its own.
    pose = """createNode dagPose -n "bindPose1";
    setAttr -s 2 ".wm";
    setAttr ".wm[0]" -type "matrix" 1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1;
    setAttr ".wm[1]" -type "matrix" 1 0 0 0 0 1 0 0 0 0 1 0 10 0 0 1;
    setAttr -s 2 ".m";
    setAttr -s 2 ".p";
    setAttr ".bp" yes;
connectAttr "bindPose1.msg" "skinCluster1.bp";
connectAttr "root.msg" "bindPose1.m[0]";
connectAttr "tip.msg" "bindPose1.m[1]";
connectAttr "bindPose1.w" "bindPose1.p[0]";
connectAttr "bindPose1.m[0]" "bindPose1.p[1]";
"""
    moved = default.replace('createNode transform -n "rig";', 'createNode transform -n "rig";\n    setAttr ".t" -type "double3" 0 5 0 ;') + pose
    land("skin_moved", moved[len(HEAD):])
    hide, over = bpy.data.objects["hide"], bpy.data.objects["hide"].parent
    check("a group that has moved a skeleton since its skin was bound is such a bone too", lifted(over), (over, sorted(o.name for o in bpy.data.objects)))
    check(
        "the mesh where the file has it, moved by its joints",
        near(np.array(hide.matrix_basis), own) and near(points("hide", 1), laid((0, 5, 0), (10, 5, 0), (20, 5, 0))) and near(points("hide", 11), laid((0, 5, 0), (10, 5, 0), (10, 15, 0))),
        (np.round(np.array(hide.matrix_basis), 4).tolist(), np.round(points("hide", 11), 3).tolist()),
    )
    if lifted(over):
        at(1)
        bones = over.pose.bones
        still = all(near(bones[name].location, (0, 0, 0)) and near(bones[name].rotation_quaternion, (1, 0, 0, 0)) and near(bones[name].rotation_euler, (0, 0, 0)) for name in ("root", "tip"))
        check("the group's channels are the file's, and each joint rests where it was bound", near(bones["rig"].location, (0, 5, 0)) and still, (bones["rig"].location[:], bones["root"].location[:]))
    # Such a group turns about its pivot, as any transform's bone does (Maya's own group
    # puts the pivot at the middle of what it holds): its bone rests there, so its channels
    # are the file's and a turn of it moves the skeleton about that point.
    pivoted = moved.replace('setAttr ".t" -type "double3" 0 5 0 ;', 'setAttr ".t" -type "double3" 0 5 0 ;\n    setAttr ".r" -type "double3" 0 0 90 ;\n    setAttr ".rp" -type "double3" 3 0 0 ;\n    setAttr ".sp" -type "double3" 3 0 0 ;')
    land("skin_pivoted", pivoted[len(HEAD):])
    over = bpy.data.objects["hide"].parent
    check("a group with a pivot over a skeleton is such a bone", lifted(over), (over, sorted(o.name for o in bpy.data.objects)))
    if lifted(over):
        at(1)
        bone = over.pose.bones["rig"]
        told = ([round(v, 4) for v in bone.location], [round(math.degrees(v), 3) for v in bone.rotation_euler], [round(v, 4) for v in over.data.bones["rig"].head_local])
        check("it rests at the point it turns about, its channels the file's", told == ([0.0, 5.0, 0.0], [0.0, 0.0, 90.0], [3.0, 0.0, 0.0]), told)
        still = all(near(over.pose.bones[name].location, (0, 0, 0)) and near(over.pose.bones[name].rotation_euler, (0, 0, 0)) for name in ("root", "tip"))
        check("each joint under it rests where it was bound, its channels the file's", still, [over.pose.bones[name].location[:] for name in ("root", "tip")])
        check("and the skin stands as Maya has it", near(points("hide", 1), laid((3, 2, 0), (3, 12, 0), (3, 22, 0))), np.round(points("hide", 1), 4).tolist())
    # A joint sets its parent joint's own size aside (segmentScaleCompensate), never the size a
    # group over the chain gives it: Blender's bone takes all of its parent's size or none.
    scaled = moved.replace('setAttr ".t" -type "double3" 0 5 0 ;', 'setAttr ".s" -type "double3" 2 2 2 ;')
    scaled = scaled.replace('createNode transform -n "hide";', 'createNode joint -n "end" -p "tip";\n    setAttr ".t" -type "double3" 10 0 0 ;\ncreateNode transform -n "hide";')
    scaled += 'connectAttr "root.s" "tip.is";\nconnectAttr "tip.s" "end.is";\n'
    land("skin_scaled", scaled[len(HEAD):])
    over = bpy.data.objects["hide"].parent
    at(1)
    sizes = {name: np.round(np.array((over.matrix_world @ over.pose.bones[name].matrix).to_scale()) * 100, 4).tolist() for name in ("root", "tip", "end")} if lifted(over) else {}
    check(
        "a group's size reaches every joint under it, each setting only its parent joint's own aside",
        bool(sizes) and all(near(size, (2, 2, 2)) for size in sizes.values()) and near(points("hide", 1), laid((0, 0, 0), (20, 0, 0), (40, 0, 0))),
        (sizes, np.round(points("hide", 1), 3).tolist()),
    )
    # Bug, fixed 2026-12-25: under a group a joint has no bone above whose size to set aside, and one
    # Maya still wires to the joint it hung on took none, which came home as a note it never had.
    land("joint_in_group", 'createNode joint -n "root";\ncreateNode transform -n "box";\ncreateNode joint -n "hung" -p "box";\n    setAttr ".t" -type "double3" 5 0 0 ;\nconnectAttr "root.s" "hung.is";\n')
    held = [bone.inherit_scale for obj in bpy.data.objects if obj.type == "ARMATURE" for bone in obj.data.bones if bone.name == "hung" and bone.parent is None]
    check("a joint taken from a joint to a group takes its size as any bone under none does", held == ["FULL"], held)
    # One that stands where its skin was bound, and is not keyed, is the armature as before.
    stood = default.replace('createNode transform -n "rig";', 'createNode transform -n "rig";\n    setAttr ".t" -type "double3" 0 5 0 ;')
    stood = stood.replace('".pm[0]" -type "matrix" 1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1', '".pm[0]" -type "matrix" 1 0 0 0 0 1 0 0 0 0 1 0 0 -5 0 1')
    stood = stood.replace('".pm[1]" -type "matrix" 1 0 0 0 0 1 0 0 0 0 1 0 -10 0 0 1', '".pm[1]" -type "matrix" 1 0 0 0 0 1 0 0 0 0 1 0 -10 -5 0 1')
    land("skin_stood", stood[len(HEAD):])
    rig = bpy.data.objects.get("rig")
    check("a group that stands where its skin was bound is the armature itself", rig is not None and rig.type == "ARMATURE" and "rig" not in rig.data.bones, sorted(o.name for o in bpy.data.objects))
    # An armature's origin is its group's pivot, as any object's is: its location the
    # translate, its delta location the pivot, and its bones measured from there.
    centered = stood.replace('setAttr ".t" -type "double3" 0 5 0 ;', 'setAttr ".t" -type "double3" 0 5 0 ;\n    setAttr ".rp" -type "double3" 3 0 0 ;\n    setAttr ".sp" -type "double3" 3 0 0 ;')
    land("skin_centered", centered[len(HEAD):])
    rig = bpy.data.objects.get("rig")
    held = rig is not None and rig.type == "ARMATURE" and "rig" not in rig.data.bones
    told = ([round(v, 5) for v in rig.location], [round(v, 5) for v in rig.delta_location], [round(v, 4) for v in rig.data.bones["root"].head_local]) if held else None
    check("an armature that stands for a group with a pivot has its origin there, its bones measured from it", told == ([0.0, 0.0, 0.05], [0.03, 0.0, 0.0], [-3.0, 0.0, 0.0]), told)
    check("and its skin stands as Maya has it", held and near(points("hide", 1), laid((0, 0, 0), (10, 0, 0), (20, 0, 0))) and near(points("hide", 11), laid((0, 0, 0), (15, 5, 0), (15, 15, 0))), np.round(points("hide", 11), 4).tolist() if held else None)
    # A group that had been moved when the skin was bound, and is a bone (it is keyed): a
    # bone's one rest is the point it turns about, so its translate is its location, counted
    # from where it hung. Each joint under it rests where it was bound, the move the group
    # had by then held back in the joint's own location.
    keyed = stood + 'createNode animCurveTL -n "rig_ty";\n    setAttr -s 2 ".ktv[0:1]"  1 5 11 8;\nconnectAttr "rig_ty.o" "rig.ty";\n'
    land("skin_bound_moved", keyed[len(HEAD):])
    over = bpy.data.objects["hide"].parent
    check("a keyed group that was moved when its skin was bound is a bone", lifted(over), (over, sorted(o.name for o in bpy.data.objects)))
    if lifted(over):
        told = {}
        for frame in (1, 11):
            at(frame)
            told[frame] = ([round(v, 4) for v in over.pose.bones["rig"].location], [round(v, 4) for v in (over.pose.bones["root"].matrix.translation)])
        check("it rests where its translate counts from, its location the translate", [round(v, 4) for v in over.data.bones["rig"].head_local] == [0.0, 0.0, 0.0] and told[1][0] == [0.0, 5.0, 0.0] and told[11][0] == [0.0, 8.0, 0.0], (over.data.bones["rig"].head_local[:], told))
        check("each joint under it where it was bound, and moved by the group since", [round(v, 4) for v in over.data.bones["root"].head_local] == [0.0, 5.0, 0.0] and told[1][1] == [0.0, 5.0, 0.0] and told[11][1] == [0.0, 8.0, 0.0], (over.data.bones["root"].head_local[:], told))
        check("and the skin stands as Maya has it", near(points("hide", 1), laid((0, 0, 0), (10, 0, 0), (20, 0, 0))) and near(points("hide", 11), laid((0, 3, 0), (15, 8, 0), (15, 18, 0))), np.round(points("hide", 11), 4).tolist())
    # A root joint that carries no weight is in no skin, so nothing states where it was
    # bound: moved and sized since (to place the character), it rests where the joint
    # bound under it says it stood, and its move and its size are its bone's own.
    rooted = default.replace('createNode transform -n "rig";', 'createNode joint -n "rig";\n    setAttr ".t" -type "double3" 3 2 1 ;\n    setAttr ".s" -type "double3" 1.5 1.5 1.5 ;')
    land("skin_rooted", rooted[len(HEAD):])
    over = bpy.data.objects["hide"].parent
    held = over is not None and over.type == "ARMATURE" and "rig" in over.data.bones and over.data.bones["root"].parent == over.data.bones["rig"]
    check("a root joint that carries no weight is a bone over the joints of its skin", held, (over, sorted(o.name for o in bpy.data.objects)))
    if held:
        at(1)
        rig, root = over.pose.bones["rig"], over.pose.bones["root"]
        told = ([round(v, 4) for v in over.data.bones["rig"].head_local], [round(v, 4) for v in rig.scale], round(float(np.linalg.norm(rig.location)), 4), [round(v, 4) for v in root.location])
        check("it rests where its skin's joint says it stood, its size and its move its own", told == ([0.0, 0.0, 0.0], [1.5, 1.5, 1.5], round(14 ** 0.5, 4), [0.0, 0.0, 0.0]), told)
        check("and the skin stands as Maya has it", near(points("hide", 1), laid((3, 2, 1), (18, 2, 1), (33, 2, 1))), np.round(points("hide", 1), 4).tolist())
    # A joint's rotate axis turns it after its own turn, and what hangs under it with it. A
    # bone has one rest: it rests at its joint's orient alone, so its channels are the
    # joint's rotate in the joint's order, and the file's keys land on them as set.
    spun = ptk.FbxNodes.turned((10, 20, 30))[0]
    bind = np.linalg.inv(ptk.FbxNodes.moved((10, 0, 0))[0] @ spun).T
    axised = default.replace('    setAttr ".t" -type "double3" 10 0 0 ;\ncreateNode transform -n "hide";', '    setAttr ".t" -type "double3" 10 0 0 ;\n    setAttr ".ro" 2;\n    setAttr ".ra" -type "double3" 10 20 30 ;\ncreateNode joint -n "end" -p "tip";\n    setAttr ".t" -type "double3" 10 0 0 ;\ncreateNode transform -n "hide";')
    axised = axised.replace('".pm[1]" -type "matrix" 1 0 0 0 0 1 0 0 0 0 1 0 -10 0 0 1', '".pm[1]" -type "matrix" ' + " ".join(repr(round(float(v), 12)) for v in bind.ravel()))
    axised += 'createNode animCurveTA -n "lean";\n    setAttr ".tan" 2;\n    setAttr -s 2 ".ktv[0:1]"  1 20 11 40;\nconnectAttr "lean.o" "tip.rx";\n'
    land("skin_axised", axised[len(HEAD):])
    over = bpy.data.objects.get("rig")
    held = over is not None and over.type == "ARMATURE" and "tip" in over.data.bones
    check("a joint with a rotate axis is a bone as any joint is", held, (over, sorted(o.name for o in bpy.data.objects)))
    if held:
        tip = over.pose.bones["tip"]
        keys = {c.array_index: [round(abs(math.degrees(k.co[1])), 3) for k in c.keyframe_points] for c in AnimUtils.get_fcurves(over) if c.data_path == 'pose.bones["tip"].rotation_euler'}
        check("it turns in its joint's order, about its joint's axes", tip.rotation_mode == "ZXY", tip.rotation_mode)
        check("and the file's keys are its keys, as set", sorted(keys.values()) == [[0.0, 90.0], [20.0, 40.0]], (keys, sorted({c.data_path for c in AnimUtils.get_fcurves(over)})))
        ends = {}
        for frame, turn in ((1, (20, 0, 0)), (11, (40, 0, 90))):
            at(frame)
            now = ptk.FbxNodes.moved((10, 0, 0))[0] @ ptk.FbxNodes.turned(turn, "ZXY")[0]
            ends[frame] = (np.array((over.matrix_world @ over.pose.bones["end"].matrix).translation), laid((now @ spun @ (10, 0, 0, 1))[:3])[0], now)
        check("what hangs under it stands where its rotate axis puts it", all(near(found, want) for found, want, _now in ends.values()), {frame: (np.round(found, 5).tolist(), np.round(want, 5).tolist()) for frame, (found, want, _now) in ends.items()})
        bent = (ends[11][2] @ (10, 0, 0, 1))[:3]
        check("and the skin stands as Maya has it", near(points("hide", 1), laid((0, 0, 0), (10, 0, 0), (20, 0, 0))) and near(points("hide", 11), laid((0, 0, 0), (10, 0, 0), bent)), (np.round(points("hide", 11), 4).tolist(), np.round(bent, 4).tolist()))
        # Pointed at what hangs under it, its Y is its joint's X: the order names its own axes.
        land("skin_axised_pointed", axised[len(HEAD):], align_bones=True)
        over = bpy.data.objects["rig"]
        tip = over.pose.bones["tip"]
        keys = {c.array_index: [round(abs(math.degrees(k.co[1])), 3) for k in c.keyframe_points] for c in AnimUtils.get_fcurves(over) if c.data_path == 'pose.bones["tip"].rotation_euler'}
        check("pointed at what hangs under it, it turns in that order about its own axes", tip.rotation_mode == "ZYX" and keys == {1: [20.0, 40.0], 2: [0.0, 90.0]}, (tip.rotation_mode, keys))
        check("its skin as Maya has it", near(points("hide", 11), laid((0, 0, 0), (10, 0, 0), bent)), np.round(points("hide", 11), 4).tolist())
    # A bay that moves holds both, the mesh taking nothing of it (inheritsTransform off), as
    # Maya keeps a skin from moving twice: it moves with its armature, under the bay.
    docked = default.replace('createNode transform -n "rig";', 'createNode transform -n "bay";\ncreateNode transform -n "rig" -p "bay";')
    docked = docked.replace('createNode transform -n "hide";', 'createNode transform -n "hide" -p "bay";\n    setAttr ".it" no;')
    docked += 'createNode animCurveTL -n "bay_ty";\n    setAttr -s 2 ".ktv[0:1]"  1 0 11 5;\nconnectAttr "bay_ty.o" "bay.ty";\n'
    land("skin_docked", docked[len(HEAD):])
    hide = bpy.data.objects["hide"]
    check(
        "one under a moving node its armature hangs under too hangs under it, moved by its joints alone",
        hide.parent == bpy.data.objects["bay"] and near(points("hide", 1), laid((0, 0, 0), (10, 0, 0), (20, 0, 0))) and near(points("hide", 11), laid((0, 5, 0), (10, 5, 0), (10, 15, 0))),
        (hide.parent, np.round(points("hide", 11), 3).tolist()),
    )
    from blendertk.env_utils.ma_file.ma_stating import MaStating

    # Where nothing moves, what each node takes of its parent is its author's to say, and it
    # returns as they had it: on or off, on the mesh or on the group it lies in, beside its
    # joints or apart from them. Once something moves the mesh here, it takes nothing there.
    # Added: 2026-12-24.
    still = default.replace('createNode transform -n "rig";', 'createNode transform -n "bay";\ncreateNode transform -n "rig" -p "bay";')
    beside = still.replace('createNode transform -n "hide";', 'createNode transform -n "hide" -p "bay";')
    within = still.replace('createNode transform -n "hide";', 'createNode transform -n "geo" -p "bay";\ncreateNode transform -n "hide" -p "geo";')
    aside = default.replace('createNode transform -n "hide";', 'createNode transform -n "geo";\ncreateNode transform -n "hide" -p "geo";')
    off = "\n    setAttr \".it\" no;"
    for said, text in (("beside", beside), ("within", within), ("aside", aside)):
        for name in ("none", "hide", "geo"):
            line = next((line for line in text.splitlines() if line.startswith(f'createNode transform -n "{name}"')), None)
            if name != "none" and line is None or (said, name) == ("aside", "geo"):  # at the root, it takes nothing either way
                continue
            land("skin_inherits", (text if line is None else text.replace(line, line + off))[len(HEAD):])
            mark = bpy.data.objects["hide"].get(NodeUtils.MAYA_INHERITS_PROP)
            other = {("beside", "none"): True, ("within", "none"): True, ("within", "hide"): False, ("aside", "hide"): False}  # than one made here
            check(f"{said}, off on {name}: it says so where one made here would be written otherwise", mark == other.get((said, name)), mark)
            for trip in ("as it lands", "once its rig moves"):
                back = ptk.MaReading(MaStating(list(bpy.context.scene.objects), (1, 11)).write(os.path.join(tmp, "skin_inherits_back.ma"), {}))
                told = {node.name: bool(back.values.get(node, "inheritsTransform")) for kind in ("geo", "hide", "rig") for node in back.text.find(kind)}
                hung = {node.name: back.text.nodes[node.parents[0]].name if node.parents else "" for kind in ("geo", "hide") for node in back.text.find(kind)}
                over = {"beside": {"hide": "bay"}, "within": {"geo": "bay", "hide": "geo"}, "aside": {"geo": "", "hide": "geo"}}[said]
                wanted = {node: node != name for node in told}
                if trip == "once its rig moves":
                    check(f"{said}, off on {name}: {trip}, it moves once", said == "aside" or not all(told.values()), told)
                else:
                    check(f"{said}, off on {name}: a skinned mesh takes of its parent what its author had it take", told == wanted, (told, wanted))
                check(f"{said}, off on {name}: {trip}, each hangs where it hung", hung == over, (hung, over))
                holder = bpy.data.objects.get("bay") or bpy.data.objects["rig"]
                for frame, move in ((1, 0.0), (11, 1.0)):
                    holder.location.x = move
                    holder.keyframe_insert("location", index=0, frame=frame)
    # A node may take nothing of its parent and stand in a still frame of its own as well (its
    # offset parent matrix), a skinned mesh or a group: it stands where that frame has it,
    # whatever its parent does, and goes home with both, its channels as they were.
    # Added: 2026-12-26.
    frame = '\n    setAttr ".opm" -type "matrix" 0 0 -1 0 0 1 0 0 1 0 0 0 -110 -18 227 1;'
    own = '\n    setAttr ".t" -type "double3" 4 21 110 ;\n    setAttr ".r" -type "double3" 0 -90 0 ;\n    setAttr ".s" -type "double3" 1 2 1 ;'
    framed = still.replace('createNode transform -n "bay";', 'createNode transform -n "bay";\n    setAttr ".s" -type "double3" 0.5 0.5 0.5 ;')
    framed = framed.replace('createNode transform -n "hide";', f'createNode transform -n "hide" -p "bay";{off}{frame}{own}')
    for name, above in (("stays", ' -p "bay"'), ("top", "")):
        framed += f'createNode transform -n "{name}"{above};{off if above else ""}{frame}{own}\ncreateNode locator -n "{name}Shape" -p "{name}";\n'
    framed += 'createNode animCurveTL -n "bay_tx";\n    setAttr -s 2 ".ktv[0:1]"  1 0 11 50;\nconnectAttr "bay_tx.o" "bay.tx";\n'
    # One whose channels play keeps their keys: an object at the top hangs, as nothing in the world
    # holds it, in the one empty that stands for it; a joint rests in the frame.
    for name, above in (("swing", ""), ("hub", ' -p "bay"')):
        kind = ("createNode joint", off) if name == "hub" else ("createNode transform", "")
        framed += f'{kind[0]} -n "{name}"{above};{kind[1]}{frame}{own.rpartition(chr(10))[0]}\n' + ("" if name == "hub" else f'createNode locator -n "{name}Shape" -p "{name}";\n')
        framed += f'createNode animCurveTL -n "{name}_tx";\n    setAttr -s 2 ".ktv[0:1]"  1 4 11 14;\nconnectAttr "{name}_tx.o" "{name}.tx";\n'
    reading, _made = land("framed_alone", framed[len(HEAD):])
    crossed = np.array(ptk.SceneCrossing().matrix)
    for name in ("stays", "top"):
        stood = []
        for played in (1, 11):
            at(played)
            reading.values.go(played)
            wanted = crossed @ np.reshape(reading.values.world(reading.text.find(name)[0]), (4, 4)).T
            stood.append(near(np.array(bpy.data.objects[name].matrix_world)[:3, 3], wanted[:3, 3]))
        check(f"{name}, in a still frame of its own, stands where Maya has it", all(stood), stood)
    sent = os.path.join(tmp, "framed_alone_back.ma")
    MaStating.save(sent)
    back = ptk.MaReading(sent)
    for name in ("swing", "hub"):
        keys = [back.values.keyed(back.text.find(name)[0], f"translate{axis}") for axis in "XYZ"]
        keys = [len(back.values.indices(curve, "keyTimeValue")) if curve is not None else 0 for curve in keys]
        check(f"{name}, keyed in a still frame of its own, comes home with the keys it left with", keys == [2, 0, 0], keys)
    root = bpy.data.objects["swing"].parent
    check("an object there hangs in the one empty that stands for the world", root is not None and root.type == "EMPTY" and bpy.data.objects["top"].parent is None, root)
    for held in (reading, back):
        held.values.go(1)
    for name in ("hide", "stays", "top", "swing", "hub"):
        for plug in ("translate", "rotate", "scale", "offsetParentMatrix", "inheritsTransform"):
            sent, home = (held.values.get(held.text.find(name)[0], plug) for held in (reading, back))
            check(f"{name}.{plug} comes home as it was", near(np.atleast_1d(sent), np.atleast_1d(home), 1e-3), (sent, home))
    # One that stands there where it was bound, as a rig leaves its mesh, hangs here under what the
    # file has it under where nothing moves that: its channels count from that frame alone.
    bound = framed.replace(f"{off}{frame}{own}", f'{off}{frame}\n    setAttr ".t" -type "double3" 227 18 110 ;\n    setAttr ".r" -type "double3" 0 -90 0 ;', 1)
    reading, _made = land("framed_still", bound[len(HEAD):].replace('\nconnectAttr "bay_tx.o" "bay.tx";', ""))
    check("a mesh hangs under the group the file has it under, where nothing moves that", bpy.data.objects["hide"].parent == bpy.data.objects["bay"], bpy.data.objects["hide"].parent)
    sent = os.path.join(tmp, "framed_still_back.ma")
    MaStating.save(sent)
    back = ptk.MaReading(sent)
    for plug in ("translate", "rotate", "scale", "offsetParentMatrix", "inheritsTransform"):
        was, home = (held.values.get(held.text.find("hide")[0], plug) for held in (reading, back))
        check(f"hide.{plug}, in a still frame under it, comes home as it was", near(np.atleast_1d(was), np.atleast_1d(home), 1e-3), (was, home))
    # And one whose pivot was moved there: its parent's inverse says where it was bound, so nothing here holds how far.
    pivoted = bound.replace('110 ;\n    setAttr ".r" -type "double3" 0 -90 0 ;', '110 ;\n    setAttr ".r" -type "double3" 0 -90 0 ;' + "".join(f'\n    setAttr ".{name}" -type "double3" {at} ;' for name, at in (("rp", "5 -3 14"), ("rpt", "-19 0 -9"), ("sp", "5 -3 14"))), 1)
    reading, _made = land("framed_still_pivot", pivoted[len(HEAD):].replace('\nconnectAttr "bay_tx.o" "bay.tx";', ""))
    sent = os.path.join(tmp, "framed_still_pivot_back.ma")
    MaStating.save(sent)
    back = ptk.MaReading(sent)
    for plug in ("translate", "rotate", "rotatePivot", "rotatePivotTranslate", "scalePivot", "offsetParentMatrix"):
        was, home = (held.values.get(held.text.find("hide")[0], plug) for held in (reading, back))
        check(f"hide.{plug}, its pivot moved there, comes home as it was", near(np.atleast_1d(was), np.atleast_1d(home), 1e-3), (was, home))
    # The same where a group between holds that switch, as a rig's geometry group does: the
    # group rides with the rig here (a skin is placed against its armature, so nothing moves
    # twice), its channels the file's and nothing keyed to hold it still.
    grouped = default.replace('createNode transform -n "rig";', 'createNode transform -n "bay";\ncreateNode transform -n "rig" -p "bay";')
    grouped = grouped.replace('createNode transform -n "hide";', 'createNode transform -n "geo" -p "bay";\n    setAttr ".it" no;\ncreateNode transform -n "hide" -p "geo";')
    grouped += 'createNode animCurveTL -n "bay_ty";\n    setAttr -s 2 ".ktv[0:1]"  1 0 11 5;\nconnectAttr "bay_ty.o" "bay.ty";\n'
    land("skin_grouped", grouped[len(HEAD):])
    hide, geo = bpy.data.objects["hide"], bpy.data.objects["geo"]
    check(
        "a skinned mesh in a group that takes nothing of the node moving its joints hangs in that group",
        hide.parent == geo and geo.parent == bpy.data.objects["bay"],
        (hide.parent, geo.parent),
    )
    rode, roots = [], []
    for frame in (1, 11):
        at(frame)
        rode.append(np.array(geo.matrix_world))
        roots.append(np.array(bpy.data.objects["bay"].matrix_basis))
    check(
        "the group's channels place it in the world as a root's do, and it stands there as it lands",
        near(np.array(geo.matrix_basis), roots[0]) and near(rode[0], np.array(geo.matrix_basis)),
        (np.round(np.array(geo.matrix_basis), 4).tolist(), np.round(rode[0], 4).tolist()),
    )
    check(
        "from there it rides with the rig, nothing keyed to hold it still",
        geo.animation_data is None and near(rode[1][:3, 3] - rode[0][:3, 3], (0, 0, 0.05)),
        (geo.animation_data, np.round(rode[1][:3, 3] - rode[0][:3, 3], 4).tolist()),
    )
    check(
        "and its joints alone move the mesh",
        near(points("hide", 1), laid((0, 0, 0), (10, 0, 0), (20, 0, 0))) and near(points("hide", 11), laid((0, 5, 0), (10, 5, 0), (10, 15, 0))),
        np.round(points("hide", 11), 3).tolist(),
    )
    # A group under that one with an offset of its own beside its channels goes home as it came.
    offset = 'setAttr ".t" -type "double3" 1 2 3 ;\n    setAttr ".opm" -type "matrix" 1 0 0 0 0 1 0 0 0 0 1 0 0 5 0 1;'
    under = grouped.replace('createNode transform -n "hide" -p "geo";', f'createNode transform -n "sub" -p "geo";\n    {offset}\ncreateNode transform -n "hide" -p "sub";')
    bind = '".gm" -type "matrix" 1 0 0 0 0 1 0 0 0 0 1 0 '
    under = under.replace(bind + "0 0 0 1", bind + "1 7 3 1")
    reading, _made = land("skin_offset_group", under[len(HEAD):])
    sent = os.path.join(tmp, "skin_offset_group_back.ma")
    MaStating.save(sent)
    back = ptk.MaReading(sent)
    for held in (reading, back):
        held.values.go(1)
    for name in ("geo", "sub", "hide"):
        for plug in ("translate", "rotate", "scale", "offsetParentMatrix", "inheritsTransform"):
            was, home = (held.values.get(held.text.find(name)[0], plug) for held in (reading, back))
            check(f"{name}.{plug}, in a rig's geometry group, comes home as it was", near(np.atleast_1d(was), np.atleast_1d(home), 1e-3), (was, home))
    # The mesh with a pivot of its own in a still frame that is turned: how far that stands off is
    # told in the frame, as its channels are, though its object holds the frame too.
    pivoted = '''createNode transform -n "hide" -p "sub";
    setAttr ".it" no;
    setAttr ".opm" -type "matrix" 0 0 -1 0 0 1 0 0 1 0 0 0 -48 111 203 1;
    setAttr ".r" -type "double3" 0 -90 0 ;
    setAttr ".rp" -type "double3" 5 -3 14 ;
    setAttr ".rpt" -type "double3" -19 0 -9 ;
    setAttr ".sp" -type "double3" 5 -3 14 ;'''
    reading, _made = land("skin_offset_pivot", under.replace('createNode transform -n "hide" -p "sub";', pivoted)[len(HEAD):])
    sent = os.path.join(tmp, "skin_offset_pivot_back.ma")
    MaStating.save(sent)
    back = ptk.MaReading(sent)
    for held in (reading, back):
        held.values.go(1)
    was, home = (np.reshape(held.values.world(held.text.find("hide")[0]), (4, 4)) for held in (reading, back))
    check("a skinned mesh turned about a pivot in a still frame of its own comes home where it stood", near(was, home, 1e-3), (was.round(3).tolist(), home.round(3).tolist()))
    was, home = (np.array(held.values.get(held.text.find("hide")[0], "rotatePivot")) for held in (reading, back))
    check("and turns about the point it did", near(was, home, 1e-3), (was, home))
    # So does an object at the top of the scene, which has nothing here to hold that frame.
    crate = pivoted.replace('"hide" -p "sub"', '"crate"').replace('setAttr ".it" no;', "")
    crate += '\ncreateNode mesh -n "crateShape" -p "crate";\n' + TRIANGLE
    reading, _made = land("top_offset_pivot", crate)
    sent = os.path.join(tmp, "top_offset_pivot_back.ma")
    MaStating.save(sent)
    back = ptk.MaReading(sent)
    for what, get in ("stood", lambda held, node: np.array(held.values.world(node))), ("and turns about", lambda held, node: np.array(held.values.get(node, "rotatePivot"))):
        was, home = (get(held, held.text.find("crate")[0]) for held in (reading, back))
        check(f"an object at the top in a still frame of its own comes home where it {what}", near(was, home, 1e-3), (was.round(3).tolist(), home.round(3).tolist()))
    # A group that also holds what no skin places keeps Maya's meaning: it stands still.
    mixed = grouped.replace('createNode transform -n "hide" -p "geo";', 'createNode transform -n "prop" -p "geo";\ncreateNode locator -n "propShape" -p "prop";\ncreateNode transform -n "hide" -p "geo";')
    land("skin_mixed", mixed[len(HEAD):])
    prop = bpy.data.objects["prop"]
    stays = []
    for frame in (1, 11):
        at(frame)
        stays.append(np.array(prop.matrix_world.translation))
    check(
        "a group that holds more than skinned meshes stands still under what moves, as in Maya",
        near(stays[0], stays[1], 1e-5) and near(points("hide", 11), laid((0, 5, 0), (10, 5, 0), (10, 15, 0))),
        (np.round(stays, 4).tolist(), np.round(points("hide", 11), 3).tolist()),
    )

    # ---- the importer: the same file through the panels' door, in one process
    def refuse(*_args, **_kwargs):
        raise AssertionError("no second program opens a .ma")

    bpy.ops.wm.read_factory_settings(use_empty=True)
    source = os.path.join(tmp, "places.ma")
    importer = MayaSceneImport()
    importer._run_script = importer._run_read_script = importer.require_mayapy = refuse
    made = importer.import_scene(source, use_cache=False)
    check("a .ma opens with no other program started", made and "kid" in bpy.data.objects and near(points("kid", 11), laid((15, 20, 35), (15, 20, 25), (15, 30, 35))), made)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    importer.import_scene(source, use_cache=False, include_animation=False)
    check("its animation left out on request", not bpy.data.actions and near(points("kid", 11), laid((10, 20, 30), (20, 20, 30), (10, 30, 30))), list(bpy.data.actions))

    # ---- a bake's landing: the scene still, with its materials, its nodes named as Maya names them
    bpy.ops.wm.read_factory_settings(use_empty=True)
    still = MayaSceneImport(log_level="WARNING").land_still(source, scale=100.0, ambient_occlusion=False)
    kid = bpy.data.objects.get("kid")
    check(
        "a bake's landing makes the scene still and says which Maya node each object is",
        kid is not None
        and kid in still["objects"]
        and not bpy.data.actions
        and still["nodes"].get("kid") == "|over|kid"
        and still["manifest"].present
        and still["notices"] == [],
        (still["nodes"], list(bpy.data.actions), still["notices"]),
    )
    check("at the scale asked", near(points("kid", 1), laid((10, 20, 30), (20, 20, 30), (10, 30, 30)) * 100.0), points("kid", 1))

    # ---- another frame rate: a scene that holds work keeps its own, and the motion its speed
    paced = written(
        "paced",
        """currentUnit -l centimeter -a degree -t ntsc;
createNode transform -n "lead";
    addAttr -ci true -k true -sn "gl" -ln "glow" -min 0 -max 1 -at "double";
createNode locator -n "leadShape" -p "lead";
createNode transform -n "tail";
createNode locator -n "tailShape" -p "tail";
createNode pointConstraint -n "tail_pointConstraint1" -p "tail";
    addAttr -ci true -k true -sn "w0" -ln "leadW0" -dv 1 -min 0 -at "double";
    setAttr -s 1 ".tg[0].tw" 1;
createNode animCurveTL -n "lead_tx";
    setAttr ".tan" 18;
    setAttr -s 3 ".ktv[0:2]"  0 0 15 800 45 200;
createNode animCurveTU -n "lead_glow";
    setAttr ".tan" 2;
    setAttr -s 2 ".ktv[0:1]"  15 0 30 1;
createNode script -n "sceneConfigurationScriptNode";
    setAttr ".b" -type "string" "playbackOptions -min 0 -max 45 -ast 0 -aet 45 ";
connectAttr "lead_tx.o" "lead.tx";
connectAttr "lead_glow.o" "lead.glow";
connectAttr "lead.t" "tail_pointConstraint1.tg[0].tt";
connectAttr "lead.rp" "tail_pointConstraint1.tg[0].trp";
connectAttr "lead.rpt" "tail_pointConstraint1.tg[0].trt";
connectAttr "lead.pm" "tail_pointConstraint1.tg[0].tpm";
connectAttr "tail_pointConstraint1.w0" "tail_pointConstraint1.tg[0].tw";
connectAttr "tail_pointConstraint1.ctx" "tail.tx";
connectAttr "tail_pointConstraint1.cty" "tail.ty";
connectAttr "tail_pointConstraint1.ctz" "tail.tz";
""",
    )

    def keyed(obj):
        return {fc.data_path: [round(k.co[0], 3) for k in fc.keyframe_points] for fc in AnimUtils.get_fcurves([obj]) if fc.array_index == 0}

    reading = ptk.MaReading(paced)
    (lead,) = [uid for uid, node in reading.nodes.nodes.items() if node.name == "lead"]
    plays = reading.nodes.curves()[lead]["translate"][0].sample(np.arange(0.0, 46.0, 5.0)) / 100.0
    for holds in (True, False):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        scene = bpy.context.scene
        scene.render.fps, scene.frame_end = 24, 77
        if holds:
            bpy.ops.mesh.primitive_cube_add()
            bpy.context.object.keyframe_insert("location", frame=10)
        importer.import_scene(paced, use_cache=False, rig_mode="rig")
        lead, tail = bpy.data.objects["lead"], bpy.data.objects["tail"]
        pace = 0.8 if holds else 1.0
        got = keyed(lead)
        check(
            f"a scene that holds {'work keeps its rate' if holds else 'nothing takes the file' + chr(39) + 's'}, its range with it",
            (scene.render.fps, scene.render.fps_base, scene.frame_end) == ((24, 1.0, 77) if holds else (30, 1.0, 45)),
            (scene.render.fps, scene.render.fps_base, scene.frame_end),
        )
        check(
            f"each key is at its own second there (holds work: {holds})",
            got["location"] == [0.0, 15 * pace, 45 * pace] and got['["glow"]'] == [15 * pace, 30 * pace],
            got,
        )
        stood, led = [], []
        for frame in np.arange(0.0, 46.0, 5.0) * pace:
            scene.frame_set(int(frame), subframe=float(frame % 1.0))
            stood.append(tail.matrix_world.translation.x)
            led.append(lead.matrix_world.translation.x)
        check(f"it plays as the file does (holds work: {holds})", near(led, plays, 2e-3), np.abs(np.array(led) - plays).max())
        check(
            f"a rig is built and held to it there (holds work: {holds})",
            [c.type for c in tail.constraints] == ["COPY_LOCATION"] and near(stood, led, 1e-4),
            ([c.type for c in tail.constraints], np.abs(np.array(stood) - led).max()),
        )

    told = []

    def stop(_done, _of, text):
        told.append(text)
        return False

    bpy.ops.wm.read_factory_settings(use_empty=True)
    try:
        importer.import_scene(source, use_cache=False, progress=stop)
        stopped = False
    except ptk.OperationCancelled:
        stopped = True
    check("a stop asked for while it reads is heeded, with nothing made", stopped and not bpy.data.objects, told)

    # ---- two nodes of one name: each lands, and what the file says of one finds that one
    bpy.ops.wm.read_factory_settings(use_empty=True)
    mine = bpy.data.objects.new("mark", None)
    bpy.context.collection.objects.link(mine)
    shared = written(
        "shared",
        """createNode transform -n "group";
createNode transform -n "mark" -p "group";
createNode locator -n "markShape" -p "mark";
createNode transform -n "other";
createNode transform -n "mark" -p "other";
    setAttr ".ove" yes;
    setAttr ".ovv" no;
""",
    )
    landed = MayaSceneImport(log_level="ERROR").import_payload(shared, reduce_keys=False)
    under = {obj.parent.name: obj for obj in landed if obj.parent is not None}
    check(
        "two nodes of one name both land, numbered by Blender alone",
        sorted(obj.name for obj in landed) == ["group", "mark.001", "mark.002", "other"],
        sorted(obj.name for obj in landed),
    )
    kinds = {parent: (NodeUtils.get_maya_node_type(obj), obj.get("maya_node_type")) for parent, obj in under.items()}
    check(
        "each is the kind its own node is, said on it only where its place would be read as another",
        kinds == {"group": ("locator", None), "other": ("group", "group")},
        kinds,
    )
    shown = {parent: not obj.hide_viewport for parent, obj in under.items()}
    check("what the screen hides of one hides that one", shown == {"group": True, "other": False}, shown)
    check(
        "an object the scene held under that name is not taken for either",
        mine.get("maya_node_type") is None and not mine.hide_viewport,
        (mine.get("maya_node_type"), mine.hide_viewport),
    )

    # ---- a rig's transforms: each one its records read or drive is a bone, its curves the bone's shape
    rig_body = """createNode transform -n "rig";
createNode joint -n "root" -p "rig";
createNode joint -n "tip" -p "root";
    setAttr ".t" -type "double3" 10 0 0 ;
createNode transform -n "ctrl_GRP" -p "rig";
    setAttr ".t" -type "double3" 0 5 0 ;
createNode transform -n "ctrl" -p "ctrl_GRP";
    setAttr ".t" -type "double3" 2 0 0 ;
createNode nurbsCurve -n "ctrlShape" -p "ctrl";
    setAttr ".cc" -type "nurbsCurve"
        1 1 0 no 3
        2 0 1
        2
        0 0 0
        10 0 0
        ;
createNode transform -n "spare_GRP" -p "rig";
createNode transform -n "far_GRP" -p "rig";
    setAttr ".t" -type "double3" 64.925 59.045 0 ;
    setAttr ".r" -type "double3" 0 0 15.00891375424319 ;
createNode transform -n "far" -p "far_GRP";
connectAttr "ctrl.rz" "root.rz";
connectAttr "far.rz" "root.ry";
"""
    reading = ptk.MaReading(written("rig_parts", rig_body))
    bpy.ops.wm.read_factory_settings(use_empty=True)
    MaMaking.land(reading.nodes, rigged=reading.rigs())
    bpy.context.view_layer.update()
    arm = bpy.data.objects["rig"]
    kinds = {b.name: b.get("maya_node_type") for b in arm.data.bones} if arm.type == "ARMATURE" else {}
    check(
        "a transform a rig record reads, and the group it hangs in, are bones marked as what they stand for",
        kinds == {"root": None, "tip": None, "ctrl_GRP": "transform", "ctrl": "transform", "far_GRP": "transform", "far": "transform"},
        kinds,
    )
    deforms = {b.name: b.use_deform for b in arm.data.bones} if arm.type == "ARMATURE" else {}
    check(
        "a joint's bone deforms; one that stands for a transform does not, as a Blender rig's controls do not",
        deforms == {"root": True, "tip": True, "ctrl_GRP": False, "ctrl": False, "far_GRP": False, "far": False},
        deforms,
    )
    bones = arm.data.bones if arm.type == "ARMATURE" else {}
    far = bones.get("far_GRP")
    rested = math.degrees(far.matrix_local.to_quaternion().angle) if far else None
    channel = math.degrees(arm.pose.bones["far_GRP"].rotation_euler.z) if far else None
    check(
        "a transform's bone rests where its channels count from, so its channels are the node's",
        rested is not None and rested < 1e-6 and abs(channel - 15.00891375424319) < 1e-5,
        (rested, channel),
    )
    def posed_hidden(name):  # where a rig is posed: Blender 5 keeps that on the pose bone
        posed = arm.pose.bones[name]
        return posed.hide if hasattr(posed, "hide") else posed.bone.hide

    check(
        "a group's bone is hidden, as Maya draws nothing for a group; a curve's is not",
        far is not None and posed_hidden("far_GRP") and posed_hidden("ctrl_GRP") and not posed_hidden("ctrl"),
        far and (posed_hidden("far_GRP"), posed_hidden("ctrl_GRP"), posed_hidden("ctrl")),
    )
    spare = bpy.data.objects.get("spare_GRP")
    check("a group no record touches stays an object", spare is not None and spare.parent == arm, spare and spare.parent)
    check("nothing of the rig's parts lands as an object", not ({"ctrl", "ctrl_GRP"} & set(bpy.data.objects.keys())), sorted(bpy.data.objects.keys()))
    pose = arm.pose.bones.get("ctrl") if arm.type == "ARMATURE" else None
    shape = pose.custom_shape if pose else None
    check(
        "its curves are its bone's shape, kept out of the view layer",
        shape is not None and shape.type == "CURVE" and shape.name == "WGT-ctrl" and not shape.visible_get(),
        shape,
    )
    if shape is not None:
        world = np.array(arm.matrix_world @ pose.matrix)
        axes = world[:3, :3] / np.linalg.norm(world[:3, :3], axis=0)
        check(
            "the bone stands where the transform does, along its axes",
            near(world[:3, 3], laid((2, 5, 0))[0]) and near(axes, LAID[:3, :3] / 0.01),
            (world[:3, 3], axes),
        )
        tip = world @ np.array([*shape.data.splines[0].points[1].co.xyz, 1.0])
        check(
            "and its shape is drawn where Maya draws the curve",
            not pose.use_custom_shape_bone_size and near(tip[:3], laid((12, 5, 0))[0]),
            tip,
        )

    # ---- a rig's armature stands for the node that holds its joints and the parts its records tie to them
    beside_body = """createNode transform -n "tube";
createNode transform -n "joints_GRP" -p "tube";
createNode joint -n "j0" -p "joints_GRP";
createNode joint -n "j1" -p "j0";
    setAttr ".t" -type "double3" 10 0 0 ;
createNode transform -n "space_GRP" -p "tube";
createNode transform -n "end_CTRL" -p "space_GRP";
createNode nurbsCurve -n "end_CTRLShape" -p "end_CTRL";
    setAttr ".cc" -type "nurbsCurve"
        1 1 0 no 3
        2 0 1
        2
        0 0 0
        10 0 0
        ;
createNode transform -n "dock";
createNode mesh -n "dockShape" -p "dock";
createNode transform -n "plug" -p "dock";
createNode transform -n "hose_GRP";
createNode joint -n "h0" -p "hose_GRP";
createNode joint -n "r0";
createNode joint -n "r1" -p "r0";
    setAttr ".t" -type "double3" 0 10 0 ;
createNode transform -n "ik_CTRL";
createNode transform -n "lead";
createNode transform -n "led";
connectAttr "end_CTRL.rz" "j1.rz";
connectAttr "ik_CTRL.tx" "r1.tx";
connectAttr "plug.ty" "h0.ty";
connectAttr "lead.rz" "led.rz";
"""
    reading = ptk.MaReading(written("rig_beside", beside_body))
    bpy.ops.wm.read_factory_settings(use_empty=True)
    # The rigs told are the ones to land as an armature's parts (the import tells those
    # that read a node while they move what holds it); `lead` and `led` are of none.
    MaMaking.land(reading.nodes, rigged=[rig for rig in reading.rigs() if "|lead" not in rig])
    held = {o.name: sorted(b.name for b in o.data.bones) for o in bpy.data.objects if o.type == "ARMATURE"}
    check(
        "a rig's armature stands for the node that holds its joints and the controls its records tie to them",
        held.get("tube") == ["end_CTRL", "j0", "j1", "joints_GRP", "space_GRP"],
        held,
    )
    check("joints at the root and a control there are the world's one armature", held.get("Armature") == ["ik_CTRL", "r0", "r1"], held)
    dock = bpy.data.objects.get("dock")
    check(
        "a node that draws geometry stands for no armature: a part under it stays an object",
        dock is not None and dock.type == "MESH" and held.get("hose_GRP") == ["h0"] and "plug" in bpy.data.objects,
        (dock and dock.type, held.get("hose_GRP")),
    )
    check("nodes of no rig told stay objects", {"lead", "led"} <= set(bpy.data.objects.keys()), sorted(bpy.data.objects.keys()))
    # Added: 2026-12-19. A rig told that holds no joint had no armature to be bones of.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    MaMaking.land(reading.nodes, rigged=reading.rigs())
    held = {o.name: sorted(b.name for b in o.data.bones) for o in bpy.data.objects if o.type == "ARMATURE"}
    check(
        "a rig told that holds no joint is bones of an armature over its parts",
        {"lead", "led"} <= set(held.get("Armature", ())) and not {"lead", "led"} & set(bpy.data.objects.keys()),
        held,
    )

    # Bug, fixed 2026-12-25: a control with no joint under it, in one that holds joints and stands off
    # its zero, rested where that one stands and not where its bone rests. Its location was no longer
    # its translate, and it went home with a pivot no one gave it, a constraint of it 2.2 cm off.
    reading, _made = land(
        "held_controls",
        'createNode transform -n "top";\ncreateNode joint -n "root" -p "top";\ncreateNode transform -n "main" -p "top";\n\tsetAttr ".t" -type "double3" 1 2 0 ;\n'
        'createNode joint -n "hip" -p "main";\n\tsetAttr ".t" -type "double3" 0 3 0 ;\n'
        'createNode transform -n "zero" -p "main";\n\tsetAttr ".t" -type "double3" 0 5 5 ;\n'
        'createNode transform -n "hand" -p "|top|main|zero";\n\tsetAttr ".t" -type "double3" 0 1 0 ;\n',
        rigged=[["|top|root", "|top|main", "|top|main|hip", "|top|main|zero", "|top|main|zero|hand"]],
    )
    posed = {bone.name: bone for o in bpy.data.objects if o.type == "ARMATURE" for bone in o.pose.bones}
    said = {name: (tuple(round(v, 4) for v in posed[name].location), tuple(round(v, 4) for v in posed[name].bone.head_local)) for name in ("main", "zero", "hand") if name in posed}
    check(
        "a control among a rig's joints holds its node's translate, resting where its parent does",
        said == {"main": ((1, 2, 0), (0, 0, 0)), "zero": ((0, 5, 5), (0, 0, 0)), "hand": ((0, 1, 0), (0, 0, 0))},
        said,
    )

    # ---- a landing that fails leaves the scene as it was ----------------------------------
    # Bug/Fixed 2026-12-28: what it had made went, and the scene kept the file's frame rate: each
    # key of the scene's own played at another second, with nothing landed.
    sources = {"with nothing new": source, "at a rate of its own": written("fast", RANGE.replace("-max 11", "-max 22") + 'createNode transform -n "one";\n')}
    with open(sources["at a rate of its own"], "r+", encoding="utf-8", newline="\n") as fh:
        body = fh.read().replace("-t film", "-t ntsc")
        fh.seek(0)
        fh.write(body)
    for name, path in sources.items():
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.context.collection.objects.link(mine := bpy.data.objects.new("mine", bpy.data.meshes.new("mine")))
        mine.keyframe_insert("location", frame=3)
        bpy.context.view_layer.objects.active = mine
        before = scene_states.scene_holds()
        with mock.patch.object(_NodeLanding, "play", side_effect=RuntimeError("halfway")):
            try:
                MaMaking.land(ptk.MaReading(path).nodes)
                failed = ""
            except RuntimeError as error:
                failed = str(error)
        off = scene_states.what_differs(before, scene_states.scene_holds())
        check(f"a landing that fails, of a file {name}, leaves the scene as it was", failed == "halfway" and not off, (failed, off[:8]))

    # ---- each influence of a skin is a vertex group, empty where it weighs nothing ---------
    # Bug/Fixed 2026-12-20: a joint a skin binds that weighs nothing got no group (57 of a
    # HumanIK body's), so the way back could not tell it was bound. Blender's own state of a
    # bone bound with no weight is an empty group (Armature Deform With Empty Groups).
    reading, made = land("weightless", """createNode transform -n "rig";
createNode joint -n "root" -p "rig";
createNode joint -n "mid" -p "root";
    setAttr ".t" -type "double3" 10 0 0 ;
createNode joint -n "tip" -p "mid";
    setAttr ".t" -type "double3" 10 0 0 ;
createNode transform -n "skinned";
createNode mesh -n "skinnedShape" -p "skinned";
    setAttr -k off ".v";
    setAttr ".io" yes;
""" + TRIANGLE + """createNode mesh -n "skinnedShapeDeformed" -p "skinned";
    setAttr -k off ".v";
createNode skinCluster -n "skin";
    setAttr -s 3 ".wl";
    setAttr ".wl[0].w[0]"  1;
    setAttr ".wl[1].w[0]"  1;
    setAttr ".wl[2].w[2]"  1;
    setAttr -s 3 ".pm";
    setAttr ".pm[0]" -type "matrix" 1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1;
    setAttr ".pm[1]" -type "matrix" 1 0 0 0 0 1 0 0 0 0 1 0 -10 0 0 1;
    setAttr ".pm[2]" -type "matrix" 1 0 0 0 0 1 0 0 0 0 1 0 -20 0 0 1;
connectAttr "root.wm" "skin.ma[0]";
connectAttr "mid.wm" "skin.ma[1]";
connectAttr "tip.wm" "skin.ma[2]";
connectAttr "skinnedShape.w" "skin.ip[0].ig";
connectAttr "skinnedShape.o" "skin.orggeom[0]";
connectAttr "skin.og[0]" "skinnedShapeDeformed.i";
""")
    skinned = bpy.data.objects["skinned"]
    groups = {group.name: sorted(vert.index for vert in skinned.data.vertices if any(g.group == group.index and g.weight for g in vert.groups)) for group in skinned.vertex_groups}
    check(
        "every joint a skin binds is a vertex group, in the skin's order, empty where it weighs nothing",
        list(groups) == ["root", "mid", "tip"] and groups == {"root": [0, 1], "mid": [], "tip": [2]},
        groups,
    )

    # ---- takes that hold a channel still ------------------------------------------------------
    # Bug/Fixed 2026-12-20: a channel a take holds still where its family is fitted (a node
    # sized about a pivot of its own) was set on the node by each take in turn, the parked ones
    # too, and kept by none: the take that plays showed the last parked take's value, and each
    # parked take had no curve of it. Now a parked take keys it once; the scene shows the
    # playing take's.
    from blendertk.env_utils import upstream_patches as fbx_fixtures
    from blendertk.env_utils.fbx_utils import FbxUtils

    sheet = fbx_fixtures._FbxSheet()
    spot = sheet.mesh("spot", ScalingPivot=(10.0, 0.0, 0.0))
    for take, held in (("one", 1.0), ("two", 2.0)):
        sheet.key(spot, "Lcl Translation", "Y", [(frame, held) for frame in range(1, 11)], take=take)
        sheet.key(spot, "Lcl Scaling", "X", [(frame, 1.0 + (frame - 1) / 9.0) for frame in range(1, 11)], take=take)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    (spot,) = [obj for obj in FbxUtils.import_fbx(sheet.write(os.path.join(tmp, "held_takes.fbx"))) if obj.name == "spot"]
    playing = spot.animation_data.action
    bpy.context.scene.frame_set(5)
    held = {}
    for action in bpy.data.actions:
        held[action.name] = {
            (fc.data_path, fc.array_index): round(fc.evaluate(5), 6)
            for layer in action.layers
            for strip in layer.strips
            for bag in strip.channelbags
            for fc in bag.fcurves
        }
    parked = [values for name, values in held.items() if name != playing.name and ("scale", 0) in values]
    check(
        "the scene shows the take that plays where it holds a channel still",
        abs(spot.location[2] - 0.01) < 1e-6 and ("location", 2) not in held[playing.name],
        (round(spot.location[2], 6), held),
    )
    check("and a parked take keys that channel once, at its own value", len(parked) == 1 and parked[0].get(("location", 2)) == 0.02, held)

    # ---- a switch its keys set is no switch left off ---------------------------------------------------
    # Bug/Fixed 2026-12-20: a group whose show and hide is keyed, saved at a frame it is hidden at,
    # was taken for one switched off for good: what it holds was hidden throughout, the keys it
    # plays by gone. What a keyed switch hides plays by those keys (found by the odd cases' table).
    land(
        "blinks",
        RANGE
        + """createNode transform -n "blink";
    setAttr ".v" no;
createNode transform -n "under" -p "blink";
createNode animCurveTU -n "blinks";
    setAttr ".tan" 5;
    setAttr -s 3 ".ktv[0:2]"  1 0 4 1 8 0;
connectAttr "blinks.o" "blink.v";
""",
    )
    seen = {frame: (at(frame), bpy.data.objects["under"].hide_viewport)[1] for frame in (2, 5, 9)}
    check("what a keyed switch holds plays by its keys, saved at a hidden frame or not", seen == {2: True, 5: False, 9: True}, seen)

    # ---- what a hidden joint holds is hidden with it --------------------------------------------------
    # Bug/Fixed 2026-12-20: Maya hides a joint with all it holds, a mesh hung on it included. Its bone
    # landed hidden and the mesh on that bone still showed: an object is hidden by its own switch and
    # by an object's above it (``hide_below``), and a bone is no object.
    land(
        "under_hidden_joint",
        """createNode transform -n "rig";
createNode joint -n "off" -p "rig";
    setAttr ".v" no;
createNode transform -n "worn" -p "off";
createNode mesh -n "wornShape" -p "worn";
"""
        + TRIANGLE
        + """createNode joint -n "on" -p "rig";
    setAttr ".t" -type "double3" 0 10 0 ;
createNode transform -n "kept" -p "on";
createNode mesh -n "keptShape" -p "kept";
"""
        + TRIANGLE,
    )
    hides = {name: (bpy.data.objects[name].hide_viewport, bpy.data.objects[name].hide_render) for name in ("worn", "kept")}
    check("a mesh on a hidden joint is hidden with it, on screen and in a render; one on a shown joint shows", hides == {"worn": (True, True), "kept": (False, False)}, hides)

    # ---- what the screen hides for a reason its own switch does not tell: a drawing
    # override on the node or above it, or every shape switched off (ptk.MaNodes.undrawn)
    land(
        "undrawn",
        """createNode transform -n "layered";
    setAttr ".ove" yes;
    setAttr ".ovv" no;
createNode mesh -n "layeredShape" -p "layered";
"""
        + TRIANGLE
        + """createNode transform -n "under" -p "layered";
createNode mesh -n "underShape" -p "under";
"""
        + TRIANGLE
        + """createNode transform -n "shape_off";
createNode mesh -n "shape_offShape" -p "shape_off";
    setAttr ".v" no;
"""
        + TRIANGLE
        + """createNode transform -n "kid" -p "shape_off";
createNode mesh -n "kidShape" -p "kid";
"""
        + TRIANGLE
        + """createNode transform -n "shown";
createNode mesh -n "shownShape" -p "shown";
"""
        + TRIANGLE,
    )
    hides = {name: (bpy.data.objects[name].hide_viewport, bpy.data.objects[name].hide_render) for name in ("layered", "under", "shape_off", "kid", "shown")}
    check(
        "a node a drawing override hides is hidden, with what hangs under it; one whose shapes are all off too, its child not",
        hides == {"layered": (True, True), "under": (True, True), "shape_off": (True, True), "kid": (False, False), "shown": (False, False)},
        hides,
    )

    # ---- a group or locator is the kind the file says, whatever it holds (ptk.MaNodes.node_type)
    land(
        "typed",
        """createNode transform -n "holding";
createNode transform -n "leaf_loc" -p "holding";
createNode locator -n "leaf_locShape" -p "leaf_loc";
createNode transform -n "bare_grp";
createNode transform -n "holding_loc";
createNode locator -n "holding_locShape" -p "holding_loc";
createNode transform -n "held" -p "holding_loc";
""",
    )
    marks = {name: NodeUtils.get_maya_node_type(bpy.data.objects[name]) for name in ("holding", "leaf_loc", "bare_grp", "holding_loc", "held")}
    stamped = {name: bpy.data.objects[name].get(NodeUtils.MAYA_NODE_TYPE_PROP) for name in marks}
    check("each lands as the node type the file states", marks == {"holding": "group", "leaf_loc": "locator", "bare_grp": "group", "holding_loc": "locator", "held": "group"}, marks)
    check(
        "and a mark is stamped only where Blender's own reading would say another",
        stamped == {"holding": None, "leaf_loc": None, "bare_grp": "group", "holding_loc": "locator", "held": "group"},
        stamped,
    )
    check(
        "a group that holds something draws as Maya draws one, the least Blender draws",
        abs(bpy.data.objects["holding"].empty_display_size - NodeUtils.MAYA_GROUP_DISPLAY_SIZE) < 1e-9
        and abs(NodeUtils.MAYA_GROUP_DISPLAY_SIZE - bpy.types.Object.bl_rna.properties["empty_display_size"].hard_min) < 1e-9,
        bpy.data.objects["holding"].empty_display_size,
    )

    # ---- a node placed as a joint is (HumanIK's effector, 2026-12-20): it rests at its orient in its
    # delta rotation, as a bone rests at its joint's, turns by its own channels keyed as set, and
    # returns as its type with that orient and the rotate axis HumanIK gives each of its kind
    def euler(degrees):
        x, y, z = np.radians(degrees)
        rx = np.array([[1, 0, 0], [0, np.cos(x), -np.sin(x)], [0, np.sin(x), np.cos(x)]])
        ry = np.array([[np.cos(y), 0, np.sin(y)], [0, 1, 0], [-np.sin(y), 0, np.cos(y)]])
        rz = np.array([[np.cos(z), -np.sin(z), 0], [np.sin(z), np.cos(z), 0], [0, 0, 1]])
        return rz @ ry @ rx

    jo, ra = (-90.00007, -64.200858, -89.999921), (154.200858, -89.999966, 0.0)
    reading, _made = land(
        "oriented",
        RANGE
        + f"""createNode transform -n "ref";
    setAttr ".t" -type "double3" 0 5 0 ;
createNode hikIKEffector -n "ankle_eff" -p "ref";
    setAttr ".t" -type "double3" 8.91 8.15 0 ;
    setAttr ".r" -type "double3" 10 20 30 ;
    setAttr ".ra" -type "double3" {ra[0]} {ra[1]} {ra[2]} ;
    setAttr ".jo" -type "double3" {jo[0]} {jo[1]} {jo[2]} ;
    setAttr ".pin" 3;
    setAttr ".radi" 8;
createNode animCurveTA -n "ankle_rx";
    setAttr ".tan" 18;
    setAttr -s 2 ".ktv[0:1]"  1 10 11 55;
connectAttr "ankle_rx.o" "ankle_eff.rx";
""",
    )
    eff = bpy.data.objects["ankle_eff"]
    sent = ptk.MaEval(reading.text)

    def maya_world(values, scene, frame):
        values.go(frame)
        return np.array(values.world(scene.find("ankle_eff")[0])).reshape(4, 4).T

    up = LAID[:3, :3] * 100.0

    def stood_at(frame):
        at(frame)
        return np.array(eff.matrix_world)

    def turn(matrix):
        """*matrix*'s turn alone, whatever its size (the scene's unit scales a root)."""
        return matrix[:3, :3] / np.linalg.norm(matrix[:3, :3], axis=0)

    check("a node placed as a joint is lands as its type", NodeUtils.stands_for(eff) == "hikIKEffector", NodeUtils.stands_for(eff))
    check("drawn as large as Maya draws it", eff.empty_display_size == 8.0, eff.empty_display_size)
    check("it rests at its orient, in its delta rotation", near(np.array(eff.delta_rotation_quaternion.to_matrix()), euler(jo)), np.array(eff.delta_rotation_quaternion.to_matrix()))
    check("its channels are its node's, as set", eff.rotation_mode == "XYZ" and near(np.degrees(eff.rotation_euler), (10, 20, 30)), (eff.rotation_mode, np.degrees(eff.rotation_euler)))
    curve = next((fc for fc in AnimUtils.get_fcurves(eff) if fc.data_path == "rotation_euler" and fc.array_index == 0), None)
    keyed = [(round(k.co[0]), round(math.degrees(k.co[1]), 4)) for k in curve.keyframe_points] if curve else None
    check("and keyed as set", keyed == [(1, 10.0), (11, 55.0)], keyed)
    for frame in (1, 11):
        here, there = stood_at(frame), maya_world(sent, reading.text, frame)
        check(f"it stands where Maya has it, at {frame}", near(here[:3, 3], laid(there[:3, 3])[0]), (here[:3, 3], laid(there[:3, 3])))
        # Its rotate axis is undone in what it draws: it is turned as Maya's node is, but for that.
        check(f"and is turned by all but its rotate axis, at {frame}", near(turn(here), up @ turn(there) @ euler(ra).T), turn(here))
    from blendertk.env_utils.ma_file.ma_stating import MaStating

    back = ptk.MaReading(MaStating(list(bpy.context.scene.objects), None).write(os.path.join(tmp, "oriented_back.ma"), {}))
    node = back.text.find("ankle_eff")[0]
    returned = ptk.MaEval(back.text)
    check("it returns as its type", node.type == "hikIKEffector", node.type)
    check("as large as it was", returned.number(node, "radius") == 8.0 and not [name for name in ptk.MaNodes.LOOK if name in node.added], (returned.number(node, "radius"), list(node.added)))
    check("with its orient", near(np.degrees(returned.three(node, "jointOrient")), jo, 1e-3), np.degrees(returned.three(node, "jointOrient")))
    stated_axis = ptk.MaMatrix.rotation(returned.three(node, "rotateAxis"))
    check("and HumanIK's rotate axis: the one that undoes its orient", near(np.array(stated_axis)[:3, :3] if np.ndim(stated_axis) == 2 else np.array(stated_axis).reshape(4, 4)[:3, :3], euler(ra).T, 1e-4), np.degrees(returned.three(node, "rotateAxis")))
    returned.go(11)
    check("and its keyed turn as set", near(np.degrees(returned.three(node, "rotate")), (55, 20, 30), 1e-3), np.degrees(returned.three(node, "rotate")))
    check("where Maya had it", near(turn(maya_world(returned, back.text, 11)), turn(maya_world(sent, reading.text, 11))), turn(maya_world(returned, back.text, 11)))

    # ---- a group whose rig parts the strip took stays a group (_ApparatusLanding._keep_kind)
    land(
        "stripped",
        """createNode transform -n "arm_rig_GRP";
createNode transform -n "arm_ik" -p "arm_rig_GRP";
createNode locator -n "arm_ikShape" -p "arm_ik";
createNode transform -n "arm_GRP";
createNode transform -n "arm_pole" -p "arm_GRP";
createNode locator -n "arm_poleShape" -p "arm_pole";
createNode transform -n "arm_geo" -p "arm_GRP";
createNode mesh -n "arm_geoShape" -p "arm_geo";
"""
        + TRIANGLE
        # Bug, fixed 2026-12-24: one whose part stands at the root here, taking nothing of it,
        # came home a locator.
        + """createNode transform -n "loose_GRP";
createNode transform -n "loose" -p "loose_GRP";
createNode locator -n "looseShape" -p "loose";
""",
    )
    loose, loose_grp = bpy.data.objects["loose"], bpy.data.objects["loose_GRP"]
    loose.parent, loose[NodeUtils.MAYA_PARENT_PROP] = None, loose_grp
    _ApparatusLanding(MayaSceneImport().logger).strip(
        {"|arm_rig_GRP|arm_ik": "ik", "|arm_GRP|arm_pole": "locator", "|loose_GRP|loose": "locator"},
        list(bpy.data.objects),
        {"|arm_rig_GRP|arm_ik": ("arm_ik", ""), "|arm_GRP|arm_pole": ("arm_pole", ""), "|loose_GRP|loose": ("loose", "")},
    )
    kinds = {name: NodeUtils.get_maya_node_type(bpy.data.objects[name]) for name in ("arm_rig_GRP", "arm_GRP", "loose_GRP") if name in bpy.data.objects}
    check(
        "a group the strip emptied stays a group, and one that still holds something keeps its own reading",
        kinds == {"arm_rig_GRP": "group", "arm_GRP": "group", "loose_GRP": "group"} and "loose" not in bpy.data.objects and "arm_ik" not in bpy.data.objects and "arm_pole" not in bpy.data.objects,
        (kinds, sorted(o.name for o in bpy.data.objects)),
    )

    # ---- a curve no Blender spline holds (degree 7) draws a ball as far as its points reach
    land(
        "high_degree",
        """createNode transform -n "wide";
createNode nurbsCurve -n "wideShape" -p "wide";
    setAttr ".cc" -type "nurbsCurve"
        7 1 0 no 3
        14 0 0 0 0 0 0 0 1 1 1 1 1 1 1
        8
        0 0 0
        1 0 0
        2 0 0
        3 0 0
        4 0 0
        5 0 0
        0 3 0
        0 0 4
        ;
""",
    )
    wide = bpy.data.objects["wide"]
    check(
        "a degree 7 curve lands as an Empty drawn as a ball of its points' reach",
        wide.type == "EMPTY" and wide.empty_display_type == "SPHERE" and abs(wide.empty_display_size - 5.0) < 1e-4,
        (wide.type, wide.empty_display_type, wide.empty_display_size),
    )

    # ---- a lock a person gave a channel (HumanIK's controls lock translate and scale, 2026-12-20):
    # each axis locks the channel it lands on, a channel locked whole all three, and the file
    # stated back locks what the file it came from locked
    reading, _made = land(
        "locked",
        """createNode transform -n "ctl";
    setAttr ".t" -type "double3" 1 2 3 ;
    setAttr -l on ".ty";
    setAttr -l on ".rx";
    setAttr -l on ".s";
createNode transform -n "kid" -p "ctl";
    setAttr ".r" -type "double3" 0 30 0 ;
    setAttr -l on ".r";
    setAttr -l on ".tz";
    setAttr -l on ".sx";
createNode joint -n "j1";
createNode joint -n "j2" -p "j1";
    setAttr ".t" -type "double3" 10 0 0 ;
    setAttr -l on ".tx";
    setAttr -l on ".rz";
createNode joint -n "j3" -p "j2";
    setAttr ".t" -type "double3" 10 0 0 ;
""",
    )

    def locks_of(target):
        return tuple(tuple(bool(v) for v in getattr(target, name)) for name in ("lock_location", "lock_rotation", "lock_scale"))

    ctl, kid = bpy.data.objects["ctl"], bpy.data.objects["kid"]
    arm = next(o for o in bpy.data.objects if o.type == "ARMATURE")
    j2 = arm.pose.bones["j2"]
    no = (False, False, False)
    check("a root's locked translate Y locks the location its up axis lands on, X its turn, a whole scale all three", locks_of(ctl) == ((False, False, True), (True, False, False), (True, True, True)), locks_of(ctl))
    check("a child's whole turn locks all three, translate Z and scale X their own channels", locks_of(kid) == ((False, False, True), (True, True, True), (True, False, False)), locks_of(kid))
    j2_locks = locks_of(j2)
    check("a joint's locked axes lock one channel each of its bone", sum(j2_locks[0]) == 1 and sum(j2_locks[1]) == 1 and j2_locks[2] == no, j2_locks)
    check("a joint with no lock locks nothing", locks_of(arm.pose.bones["j3"]) == (no, no, no), locks_of(arm.pose.bones["j3"]))
    from blendertk.env_utils.ma_file.ma_stating import MaStating

    back = ptk.MaReading(MaStating(list(bpy.context.scene.objects), None).write(os.path.join(tmp, "locked_back.ma"), {}))

    def file_locks(read, name):
        found = read.text.find(name)
        uid = next(uid for uid, node in read.nodes.nodes.items() if node.node is found[0])
        return read.nodes.locks(uid)

    for name in ("ctl", "kid", "j2", "j3"):
        check(f"{name} returns with the locks it was sent with", file_locks(back, name) == file_locks(reading, name), (file_locks(back, name), file_locks(reading, name)))


    # ---- Maya's default shader as Maya makes it is Blender's own default: no material
    # (2026-12-20: a mesh made in Blender with none came back from Maya wearing
    # standardSurface1, the default the write had given it).
    shaded = (
        """createNode transform -n "plain";
createNode mesh -n "plainShape" -p "plain";
"""
        + TRIANGLE
        + """createNode transform -n "painted";
createNode mesh -n "paintedShape" -p "painted";
"""
        + TRIANGLE
        + """createNode blinn -n "paint";
createNode shadingEngine -n "paintSG";
connectAttr "paint.oc" "paintSG.ss";
connectAttr "paintedShape.iog" "paintSG.dsm" -na;
connectAttr "plainShape.iog" ":initialShadingGroup.dsm" -na;
"""
    )
    land("default_shader", shaded)
    worn = {name: [m and m.name for m in bpy.data.objects[name].data.materials] for name in ("plain", "painted")}
    check("Maya's default shader lands as no material, a shader of the file's own as itself", worn == {"plain": [], "painted": ["paint"]}, worn)
    check("and makes no material", "standardSurface1" not in bpy.data.materials, list(bpy.data.materials.keys()))
    # A file Maya saved states the default's own values all the same: still the default.
    land("default_shader_saved", shaded + """select -ne :standardSurface1;
    setAttr ".bc" -type "float3" 0.40000001 0.40000001 0.40000001 ;
    setAttr ".sr" 0.5;
""")
    worn = [m and m.name for m in bpy.data.objects["plain"].data.materials]
    check("a default Maya saved with its own values is still the default", worn == [], worn)
    land("default_shader_changed", shaded + """select -ne :standardSurface1;
    setAttr ".bc" -type "float3" 1 0 0 ;
""")
    worn = [m and m.name for m in bpy.data.objects["plain"].data.materials]
    check("one a person changed is a material of its own", worn == ["standardSurface1"], worn)

    # 2026-12-21: a classic shader's look was a second rule here, which left the diffuse out.
    land(
        "classic",
        """createNode transform -n "painted";
createNode mesh -n "paintedShape" -p "painted";
"""
        + TRIANGLE
        + """createNode lambert -n "clay";
    setAttr ".c" -type "float3" 1 0.5 0;
    setAttr ".dc" 0.5;
    setAttr ".ic" -type "float3" 0 0.25 0;
    setAttr ".it" -type "float3" 0.25 0.25 0.25;
createNode shadingEngine -n "claySG";
connectAttr "clay.oc" "claySG.ss";
connectAttr "paintedShape.iog" "claySG.dsm" -na;
""",
    )
    clay = next(n for n in bpy.data.materials["clay"].node_tree.nodes if n.type == "BSDF_PRINCIPLED").inputs
    got = [*clay["Base Color"].default_value[:3], clay["Alpha"].default_value, *clay["Emission Color"].default_value[:3], clay["Emission Strength"].default_value, clay["Specular IOR Level"].default_value]
    check("a Lambert lands as Maya draws it: its color by its diffuse, its glow, how far it shows, no highlight", near(got, (0.5, 0.25, 0, 0.75, 0, 0.25, 0, 1, 0), 1e-6), got)

    # ---- a node that takes nothing of its parent ------------------------------------------------------
    # 2026-12-21: one that is no rig's geometry group was hung under its parent, placed whole, and so
    # moved with it. Blender has no such switch: it stands at the root, its channels the file's, the
    # parent named (``NodeUtils.MAYA_PARENT_PROP``); under a joint, the bone named too.
    land(
        "inherits_off",
        RANGE
        + """createNode transform -n "bay";
    setAttr ".t" -type "double3" 0 5 0 ;
createNode transform -n "stays" -p "bay";
    setAttr ".t" -type "double3" 2 0 0 ;
    setAttr ".it" no;
createNode transform -n "held" -p "stays";
    setAttr ".t" -type "double3" 0 1 0 ;
createNode joint -n "root";
createNode joint -n "tip" -p "root";
    setAttr ".t" -type "double3" 10 0 0 ;
createNode transform -n "loose" -p "tip";
    setAttr ".t" -type "double3" 0 3 0 ;
    setAttr ".it" no;
createNode animCurveTL -n "bay_ty";
    setAttr -s 2 ".ktv[0:1]"  1 5 11 9;
connectAttr "bay_ty.o" "bay.ty";
""",
    )
    stays, bay, held, loose = (bpy.data.objects[n] for n in ("stays", "bay", "held", "loose"))
    marked = (stays.parent, stays.get(NodeUtils.MAYA_PARENT_PROP), loose.parent, loose.get(NodeUtils.MAYA_PARENT_PROP), loose.get(NodeUtils.MAYA_PARENT_BONE_PROP))
    arm = bpy.data.objects["root"].parent if bpy.data.objects.get("root") else next((o for o in bpy.data.objects if o.type == "ARMATURE"), None)
    check("it stands at the root, what it hangs under named; a bone's armature and the bone", marked[:2] == (None, bay) and marked[2] is None and marked[3] is not None and marked[3].type == "ARMATURE" and marked[4] == "tip", marked)
    check("what it holds hangs under it", held.parent == stays, held.parent)
    stood = []
    for frame in (1, 11):
        at(frame)
        stood.append((np.array(stays.matrix_world)[:3, 3], np.array(held.matrix_world)[:3, 3]))
    check("its channels place it in the world, and its parent's motion moves it not", near(stood[0][0], laid((2, 0, 0))[0]) and near(stood[1][0], stood[0][0]), [s[0].round(4).tolist() for s in stood])
    check("what it holds stands under it", near(stood[0][1], laid((2, 1, 0))[0]), stood[0][1].round(4).tolist())
    check("under a joint too", near(np.array(loose.matrix_world)[:3, 3], laid((0, 3, 0))[0]), np.array(loose.matrix_world)[:3, 3].round(4).tolist())

    # ---- a shear ----------------------------------------------------------------------------------
    # 2026-12-21: a sheared node was placed whole, off its world, and what it draws lost the shear.
    # Its shear rides it by name (``ptk.MaNodes.CARRIED``), keys too, shown by a modifier
    # (``Carried``) and holding what it holds through it.
    reading, _made = land(
        "sheared",
        RANGE
        + """createNode transform -n "bent";
    setAttr ".t" -type "double3" 10 0 0 ;
    setAttr ".s" -type "double3" 2 1 1 ;
    setAttr ".sh" -type "double3" 0.5 0 0 ;
createNode mesh -n "bentShape" -p "bent";
"""
        + TRIANGLE
        + """createNode transform -n "rider" -p "bent";
    setAttr ".t" -type "double3" 0 10 0 ;
createNode animCurveTU -n "bent_shearYZ";
    setAttr -s 2 ".ktv[0:1]"  1 0 11 1;
connectAttr "bent_shearYZ.o" "bent.shyz";
""",
    )
    bent, rider = bpy.data.objects["bent"], bpy.data.objects["rider"]
    carried = {name: round(bent.get(name, -1), 4) for name in ptk.MaNodes.CARRIED}
    check("its shear rides it by name, a modifier showing it", carried == {"shearXY": 0.5, "shearXZ": 0.0, "shearYZ": 0.0} and bent.modifiers.get("shear") is not None, (carried, list(bent.modifiers)))
    keyed = [c.data_path for c in AnimUtils.get_fcurves([bent])]
    check("its keys too", '["shearYZ"]' in keyed, keyed)
    values = ptk.MaEval(reading.text)
    for frame in (1, 11):
        values.go(float(frame))
        world = np.array(values.world(reading.text.find("bent")[0])).reshape(4, 4).T
        maya = [(world @ np.array([*p, 1.0]))[:3] for p in ((0, 0, 0), (10, 0, 0), (0, 10, 0))]
        check(f"it draws as Maya does at frame {frame}", near(points("bent", frame), laid(*maya)), (np.round(points("bent", frame), 4).tolist(), np.round(laid(*maya), 4).tolist()))
    at(1)
    values.go(1.0)
    held = np.array(values.world(reading.text.find("rider")[0])).reshape(4, 4).T[:3, 3]
    check("what it holds stands beneath its shear", near(np.array(rider.matrix_world)[:3, 3], laid(held)[0]), (np.array(rider.matrix_world)[:3, 3].round(4).tolist(), laid(held)[0].round(4).tolist()))

    # ---- turned about one point and sized about another --------------------------------------------
    # Its size still, both are one turn and size about a third: the object lands about that,
    # its keys its node's own, and Maya's two pivots are back as they were. Added: 2026-12-21.
    from blendertk.env_utils.ma_file.ma_stating import MaStating

    PIVOTS = {"rotatePivot": [10.0, 0.0, 0.0], "rotatePivotTranslate": [0.0, 0.0, 2.0], "scalePivot": [0.0, 5.0, 0.0], "scalePivotTranslate": [0.0, 1.0, 0.0]}
    for case, sheared in (("sized", ""), ("sheared", '    setAttr ".sh" -type "double3" 0.4 -0.2 0.1 ;\n')):
        split, _made = land(
            f"split_{case}",
            'createNode transform -n "split";\n    setAttr ".t" -type "double3" 3 0 0 ;\n    setAttr ".s" -type "double3" 2 4 1 ;\n'
            + sheared
            + "".join(f'    setAttr ".{short}" -type "double3" {" ".join(map(str, value))} ;\n' for short, value in zip(("rp", "rpt", "sp", "spt"), PIVOTS.values()))
            + 'createNode mesh -n "splitShape" -p "split";\n'
            + TRIANGLE
            + 'createNode animCurveTA -n "split_rotateZ";\n    setAttr -s 2 ".ktv[0:1]"  1 0 11 90;\nconnectAttr "split_rotateZ.o" "split.rz";\n',
        )
        for lap in (1, 2):
            obj, values = bpy.data.objects["split"], ptk.MaEval(split.text)
            keyed = sorted({c.data_path for c in AnimUtils.get_fcurves([obj])})
            check(f"{case}, lap {lap}: a turn about one point and a size about another land about one, the turn alone keyed", keyed == ["rotation_euler"], keyed)
            for frame in (1, 6, 11):
                values.go(float(frame))
                world = np.array(values.world(split.text.find("split")[0])).reshape(4, 4).T
                maya = [(world @ np.array([*p, 1.0]))[:3] for p in ((0, 0, 0), (10, 0, 0), (0, 10, 0))]
                check(f"{case}, lap {lap}: it draws as Maya does at frame {frame}", near(points("split", frame), laid(*maya)), points("split", frame))
            at(1)
            split = ptk.MaReading(MaStating(list(bpy.context.scene.objects), (1, 11)).write(os.path.join(tmp, f"split_{case}_back{lap}.ma"), {}))
            node = split.text.find("split")[0]
            told = {name: [round(v, 4) for v in split.values.three(node, name)] for name in (*PIVOTS, "translate")}
            check(f"{case}, lap {lap}: and Maya's two pivots are its again", told == {**PIVOTS, "translate": [3.0, 0.0, 0.0]}, told)
            bpy.ops.wm.read_factory_settings(use_empty=True)
            MaMaking.land(split.nodes)
            bpy.context.view_layer.update()

    # ---- one mesh under nodes that turn about other points -------------------------------------------
    # Its points have one origin here, the first node's pivot; every node has its own four again, about
    # the points it drew: one whose moved pivot stands on its translate, one that turns about another
    # point than the first, one that has no pivot, and each of them still under a group that turns.
    # The points were moved and no pivot with them. Added: 2026-12-27.
    P, Q = (4.8514, 22.9629, 32.905), (1.0, 2.0, 3.0)
    away = lambda point: tuple(-v for v in point)
    ABOUT = {  # its rotate pivot and how far moved, its scale pivot and how far moved
        "first": (P, away(P), P, (0, 0, 0)),
        "other": (Q, away(Q), Q, (0, 0, 0)),
        "apart": ((2.5142, 14.787, 18.6294), (-17.9766, -17.9766, -34.0217), (3.6527, 21.0954, 25.6762), (-1.1385, -6.3084, -7.0468)),
        "swung": (Q, (0.5, 0, 0), Q, (0, 0, 0)),
        "bare": ((0, 0, 0),) * 4,
    }
    GROUPED = 'createNode transform -n "swings";\n    setAttr ".r" -type "double3" -90 90 0 ;\n    setAttr ".rp" -type "double3" 0.77 0.5 3 ;\n    setAttr ".sp" -type "double3" 0.77 0.5 3 ;\ncreateNode animCurveTA -n "swings_ry";\n    setAttr -s 2 ".ktv[0:1]"  1 0 11 77;\nconnectAttr "swings_ry.o" "swings.ry";\n'
    for case, names, under in (
        ("alone", ("first",), ""),
        ("shared", tuple(ABOUT), ""),
        ("shared, the bare one first", ("bare", *(name for name in ABOUT if name != "bare")), ""),
        ("shared under a group that turns", tuple(ABOUT), "swings"),
    ):
        file, text = case.replace(",", "").replace(" ", "_"), GROUPED if under else ""
        for place, name in enumerate(names):
            text += f'createNode transform -n "{name}"' + (f' -p "{under}"' if under else "") + f';\n    setAttr ".t" -type "double3" {place * 9 - 22.6719} 0.5762 -3.8128 ;\n    setAttr ".r" -type "double3" -180 0 -90 ;\n    setAttr ".s" -type "double3" 0.7071 0.7071 0.7071 ;\n'
            text += "".join(f'    setAttr ".{short}" -type "double3" {" ".join(map(str, value))} ;\n' for short, value in zip(("rp", "rpt", "sp", "spt"), ABOUT[name]))
            if not place:
                text += f'createNode mesh -n "sharedShape" -p "{name}";\n' + TRIANGLE
        top = f"|{under}" if under else ""
        text += "".join(f'parent -s -nc -r -add "{top}|{names[0]}|sharedShape" "{name}" ;\n' for name in names[1:])
        source, _made = land(file, text)
        for lap in (1, 2):
            home = ptk.MaReading(MaStating(list(bpy.context.scene.objects), (1, 11)).write(os.path.join(tmp, f"{file}_home{lap}.ma"), {}))
            off = {}
            for name in names:
                told = [[held.values.three(held.text.find(name)[0], channel) for channel in ("translate", *PIVOTS)] for held in (source, home)]
                drawn = [ptk.MaDeforms.points(held.values, held.text.nodes[held.text.find(name)[0].children[0]]) for held in (source, home)]
                off[name] = [round(float(np.abs(np.subtract(*pair)).max()), 4) for pair in (told, drawn)]
            check(f"{case}, lap {lap}: each node has its translate and its four pivots, about the points it drew", all(max(pair) < 2e-3 for pair in off.values()), off)
            bpy.ops.wm.read_factory_settings(use_empty=True)
            MaMaking.land(home.nodes)
            bpy.context.view_layer.update()

    # ---- a node that draws over a skeleton ---------------------------------------------------------
    # It is the object it draws as, its joints' armature under it standing for no node: it was
    # the armature, and lost what it draws. Added: 2026-12-21.
    DRAWN = {
        "meshTop": ("mesh", TRIANGLE, "MESH"),
        "camTop": ("camera", "", "CAMERA"),
        "lightTop": ("pointLight", "", "EMPTY"),  # the import's lights step makes it one
        "curveTop": ("nurbsCurve", '    setAttr ".cc" -type "nurbsCurve" 1 1 0 no 3 2 0 1 2 0 0 0 1 0 0 ;\n', "CURVE"),
    }
    text = ""
    for place, (top, (kind, data, _type)) in enumerate(DRAWN.items()):
        text += f'createNode transform -n "{top}";\n    setAttr ".t" -type "double3" {place * 10} 2 0 ;\n'
        text += f'createNode {kind} -n "{top}Shape" -p "{top}";\n    setAttr -k off ".v";\n{data}'
        text += f'createNode joint -n "{top}_a" -p "{top}";\n    setAttr ".t" -type "double3" 0 -2 0 ;\n'
        text += f'createNode joint -n "{top}_b" -p "{top}_a";\n    setAttr ".t" -type "double3" 3 0 0 ;\n'
        text += f'createNode animCurveTA -n "{top}_rz";\n    setAttr -s 2 ".ktv[0:1]"  1 0 11 90;\nconnectAttr "{top}_rz.o" "{top}.rz";\n'
    over, _made = land("over", text)
    for lap in (1, 2):
        # The light is an empty here, so by the second lap a group, which is its joints' armature.
        held = {name: bpy.data.objects.get(name) for name in DRAWN if lap == 1 or name != "lightTop"}
        types = {name: obj and obj.type for name, obj in held.items()}
        check(f"lap {lap}: what draws over a skeleton is what it draws", types == {name: DRAWN[name][2] for name in held}, types)
        for name in held:
            arm = next((obj for obj in bpy.data.objects if obj.type == "ARMATURE" and f"{name}_b" in obj.data.bones), None)
            check(f"lap {lap}: {name} holds its joints' armature", arm is not None and arm.parent == held[name], arm and (arm.name, arm.parent))
            for frame in (1, 11):
                at(frame)
                over.values.go(float(frame))
                maya = np.array(over.values.world(over.text.find(f"{name}_b")[0])).reshape(4, 4)[3, :3]
                head = np.array(arm.matrix_world @ arm.pose.bones[f"{name}_b"].head)
                check(f"lap {lap}: {name}'s joint stands as Maya's at frame {frame}", near(head, laid(maya)[0]), (head.round(4).tolist(), laid(maya)[0].round(4).tolist()))
        at(1)
        over = ptk.MaReading(MaStating(list(bpy.context.scene.objects), (1, 11)).write(os.path.join(tmp, f"over_back{lap}.ma"), {}))
        paths = {node.path for node in over.nodes.nodes.values()}
        want = {path for name in DRAWN for path in (f"|{name}", f"|{name}|{name}_a", f"|{name}|{name}_a|{name}_b")}
        check(f"lap {lap}: and the file has the nodes it had, none beside them", paths == want, sorted(paths ^ want))
        check(f"lap {lap}: each with its shape", not [name for name in DRAWN if name != "lightTop" and not over.text.find(f"{name}Shape")])
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MaMaking.land(over.nodes)
        bpy.context.view_layer.update()

    # A light shines from its node, wherever that turns about: the import's lights step makes
    # its lamp there, and it stood a pivot's reach off. Joints under it or none. Fixed: 2026-12-21.
    LAMP = (
        'createNode transform -n "lamp";\n    setAttr ".t" -type "double3" 3 0 0 ;\n    setAttr ".rp" -type "double3" 10 0 0 ;\n    setAttr ".sp" -type "double3" 10 0 0 ;\n'
        'createNode pointLight -n "lampShape" -p "lamp";\n'
        'createNode animCurveTA -n "lamp_rz";\n    setAttr -s 2 ".ktv[0:1]"  1 0 11 90;\nconnectAttr "lamp_rz.o" "lamp.rz";\n'
    )
    for case, under in (("alone", ""), ("over a joint", 'createNode joint -n "lit" -p "lamp";\n    setAttr ".t" -type "double3" 1 -2 0 ;\n')):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        path = written("lamp", RANGE + LAMP + under)
        MayaSceneImport(log_level="ERROR").import_payload(path, scene_settings=True, reduce_keys=False)
        lamp = bpy.data.objects["lamp"]
        for frame, maya in ((1, (3, 0, 0)), (11, (13, -10, 0))):
            at(frame)
            check(f"a light that turns about a pivot, {case}, shines from its node at frame {frame}", lamp.type == "LIGHT" and near(lamp.matrix_world.translation, laid(maya)[0]), (lamp.type, list(lamp.matrix_world.translation)))

    # A node that draws between two joints is no bone either: its mesh was lost. Fixed: 2026-12-21.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    PLANE = '    setAttr ".vt[0:2]" -type "float3" 0 0 0 1 0 0 0 1 0 ;\n    setAttr -s 3 ".ed[0:2]"  0 1 0 1 2 0 2 0 0;\n    setAttr -ch 3 ".fc[0]" -type "polyFaces" f 3 0 1 2;\n'
    between, _made = land(
        "between",
        'createNode joint -n "j0";\ncreateNode transform -n "prop" -p "j0";\n    setAttr ".t" -type "double3" 2 0 0 ;\n'
        f'createNode mesh -n "propShape" -p "prop";\n{PLANE}'
        'createNode joint -n "j1" -p "prop";\n    setAttr ".t" -type "double3" 0 3 0 ;\ncreateNode joint -n "j2" -p "j1";\n    setAttr ".t" -type "double3" 0 3 0 ;\n'
        'createNode animCurveTA -n "j0_rz";\n    setAttr -s 2 ".ktv[0:1]"  1 0 11 90;\nconnectAttr "j0_rz.o" "j0.rz";\n',
    )
    for lap in (1, 2):
        prop = bpy.data.objects.get("prop")
        check(f"lap {lap}: a mesh between two joints is that mesh, on its joint's bone", prop is not None and prop.type == "MESH" and prop.parent_bone == "j0", prop and (prop.type, prop.parent_bone))
        arm = next((obj for obj in bpy.data.objects if obj.type == "ARMATURE" and "j2" in obj.data.bones), None)
        check(f"lap {lap}: and holds the joints under it", arm is not None and arm.parent == prop and "j0" not in arm.data.bones, arm and (arm.name, arm.parent, arm.data.bones.keys()))
        for frame in (1, 11):
            at(frame)
            between.values.go(float(frame))
            maya = np.array(between.values.world(between.text.find("j2")[0])).reshape(4, 4)[3, :3]
            head = np.array(arm.matrix_world @ arm.pose.bones["j2"].head)
            check(f"lap {lap}: a joint past it stands as Maya's at frame {frame}", near(head, laid(maya)[0]), (head.round(4).tolist(), laid(maya)[0].round(4).tolist()))
        at(1)
        between = ptk.MaReading(MaStating(list(bpy.context.scene.objects), (1, 11)).write(os.path.join(tmp, f"between_back{lap}.ma"), {}))
        paths = sorted(node.path for node in between.nodes.nodes.values())
        check(f"lap {lap}: and each node is where it was", paths == ["|j0", "|j0|prop", "|j0|prop|j1", "|j0|prop|j1|j2"], paths)
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MaMaking.land(between.nodes)
        bpy.context.view_layer.update()

    # ---- a skinned mesh at the root, its joints under a node that draws and moves ----------------
    # Blender's modifier takes an armature object's own motion out of a mesh not hung on it, so
    # the mesh hangs on its armature here; it named nothing of where it hung in Maya, so it came
    # back under the node over its joints, taking nothing of it. Fixed: 2026-12-21.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    lamp, _made = land(
        "hung_skin",
        'createNode transform -n "lamp";\n    setAttr ".t" -type "double3" 0 2 0 ;\n'
        'createNode mesh -n "lampShape" -p "lamp";\n    setAttr -k off ".v";\n' + TRIANGLE +
        'createNode joint -n "root" -p "lamp";\n    setAttr ".t" -type "double3" 0 -2 0 ;\n'
        'createNode joint -n "tip" -p "root";\n    setAttr ".t" -type "double3" 10 0 0 ;\n'
        'createNode animCurveTA -n "lamp_rz";\n    setAttr -s 2 ".ktv[0:1]"  1 0 11 90;\nconnectAttr "lamp_rz.o" "lamp.rz";\n'
        'createNode transform -n "skinned";\n    setAttr ".t" -type "double3" 2 0 0 ;\n'
        'createNode mesh -n "skinnedShape" -p "skinned";\n    setAttr -k off ".v";\n    setAttr ".io" yes;\n' + TRIANGLE +
        'createNode mesh -n "skinnedShapeDeformed" -p "skinned";\n    setAttr -k off ".v";\n'
        'createNode skinCluster -n "skin";\n    setAttr -s 3 ".wl";\n    setAttr ".wl[0].w[0]"  1;\n    setAttr ".wl[1].w[0]"  1;\n    setAttr ".wl[2].w[1]"  1;\n'
        '    setAttr -s 2 ".pm";\n    setAttr ".pm[0]" -type "matrix" 1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1;\n'
        '    setAttr ".pm[1]" -type "matrix" 1 0 0 0 0 1 0 0 0 0 1 0 -10 0 0 1;\n'
        '    setAttr ".gm" -type "matrix" 1 0 0 0 0 1 0 0 0 0 1 0 2 0 0 1;\n'
        'connectAttr "root.wm" "skin.ma[0]";\nconnectAttr "tip.wm" "skin.ma[1]";\n'
        'connectAttr "skinnedShape.w" "skin.ip[0].ig";\nconnectAttr "skinnedShape.o" "skin.orggeom[0]";\nconnectAttr "skin.og[0]" "skinnedShapeDeformed.i";\n',
    )
    skinned = bpy.data.objects["skinned"]
    hung = (skinned.parent and skinned.parent.type, skinned.get(NodeUtils.MAYA_PARENT_PROP))
    check("a mesh beside what plays over its joints is worn in the world's armature, where Maya has it: at the root", hung == ("ARMATURE", None) and skinned.parent.get(NodeUtils.MAYA_NODE_TYPE_PROP) == MaMaking.WORLD, hung)
    at(1)
    back = ptk.MaReading(MaStating(list(bpy.context.scene.objects), (1, 11)).write(os.path.join(tmp, "hung_skin_back.ma"), {}))
    (node,) = [node for node in back.nodes.nodes.values() if node.path.endswith("skinned")]
    told = (node.path, back.values.get(back.text.find("skinned")[0], "inheritsTransform"), [round(v, 4) for v in back.values.three(back.text.find("skinned")[0], "translate")])
    check("and returns there, placed as it was", told == ("|skinned", True, [2.0, 0.0, 0.0]), told)
    keyed = sorted(plug for plug in back.text.find("skinned")[0].sources if plug.startswith(("translate", "rotate", "scale")))
    check("standing still, as its skin moves it", keyed == [], keyed)

    # ---- a control whose pivot stands off its origin, landed as a bone -----------------------------
    # Its bone rests at the pivot, so it turns and carries what it holds as Maya's does.
    # Added: 2026-12-21.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    lead = ptk.MaReading(
        written(
            "lead",
            'createNode transform -n "lead";\n    setAttr ".t" -type "double3" 10 2 0 ;\n    setAttr ".rp" -type "double3" 1 2 0 ;\n    setAttr ".sp" -type "double3" 1 2 0 ;\n'
            'createNode nurbsCurve -n "leadShape" -p "lead";\n    setAttr ".cc" -type "nurbsCurve" 1 1 0 no 3 2 0 1 2 0 0 0 1 0 0 ;\n'
            'createNode joint -n "led_a" -p "lead";\n    setAttr ".t" -type "double3" 0 -2 0 ;\n'
            'createNode joint -n "led_b" -p "led_a";\n    setAttr ".t" -type "double3" 3 0 0 ;\n'
            'createNode animCurveTA -n "lead_rz";\n    setAttr -s 2 ".ktv[0:1]"  1 0 11 90;\nconnectAttr "lead_rz.o" "lead.rz";\n'
            'createNode transform -n "beside";\n',  # a part no node of the rig's holds: one armature is over both
        )
    )
    MaMaking.land(lead.nodes, rigged=[["|beside", "|lead", "|lead|led_a", "|lead|led_a|led_b"]])
    arm = next(obj for obj in bpy.data.objects if obj.type == "ARMATURE")
    check("a rig's control is a bone", "lead" in arm.data.bones, sorted(bone.name for bone in arm.data.bones))
    for frame in (1, 6, 11):
        at(frame)
        lead.values.go(float(frame))
        world = np.array(lead.values.world(lead.text.find("lead")[0])).reshape(4, 4)
        maya = [(np.array([1.0, 2.0, 0.0, 1.0]) @ world)[:3], *(np.array(lead.values.world(lead.text.find(name)[0])).reshape(4, 4)[3, :3] for name in ("led_a", "led_b"))]
        stood = [np.array(arm.matrix_world @ arm.pose.bones[name].head) for name in ("lead", "led_a", "led_b")]
        check(f"a control's bone turns about its pivot at frame {frame}", near(stood, laid(*maya)), (np.round(stood, 4).tolist(), laid(*maya).round(4).tolist()))

    # ---- skins whose mesh its own transforms move too -----------------------------------------------
    # Maya moves such a mesh by its skin, then by its transforms: it hangs where the file hangs it,
    # keyed as its node, the group that says so on either side of its Armature modifier. It hung on
    # its armature, without that move. Added: 2026-12-23.
    from blendertk.env_utils.ma_file._own_moves import OwnMoves

    with gzip.open(os.path.join(MONO, "pythontk", "tests", "fixtures", "ma_moved_skins.ma.gz"), "rb") as packed:
        plain = packed.read()
    source = os.path.join(tmp, "ma_moved_skins.ma")
    with open(source, "wb") as out:
        out.write(plain)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    skins = ptk.MaReading(source)
    MaMaking.land(skins.nodes)
    bpy.context.view_layer.update()
    objects = bpy.data.objects
    worn = {obj.name: [m.name for m in obj.modifiers] for obj in objects if obj.type == "MESH"}
    pair = lambda name: ["Bind Place", f"{name}_skin", "Own Move"]  # noqa: E731
    check("one its transforms move too wears the pair about its Armature modifier", all(worn[name] == pair(name) for name in ("one", "two", "both", "put", "free", "other", "spaced", "parted")), worn)
    check("its shear past them, where the object stands", worn["own"] == [*pair("own"), "shear"], worn["own"])
    check("any other its Armature modifier alone", all(worn[name] == [f"{name}_skin"] for name in ("beside", "still", "cured", "joined")), worn)
    check("one group for them all", [tree.name for tree in bpy.data.node_groups if tree.name.startswith("maya_own")] == ["maya_own_move"], list(bpy.data.node_groups))
    hung = {name: objects[name].parent and objects[name].parent.name for name in ("one", "two", "both", "own", "put", "free", "parted")}
    check("each hangs where the file hangs it", hung == {"one": "geo", "two": "geo", "both": "char", "own": None, "put": None, "free": None, "parted": "over"}, hung)
    check("its channels its node's own", near(objects["put"].location, laid((31, 1, 2))[0]) and [c.data_path for c in AnimUtils.get_fcurves([objects["own"]])].count("location") == 3, objects["put"].location)
    known = {node.name for node in skins.nodes.nodes.values()} | {"Armature"}
    check("with no object the file has none of", {obj.name for obj in objects} <= known, {obj.name for obj in objects} - known)
    check("the joints of one skin are one armature's", objects["joined"].modifiers[0].object is objects["parted"].modifiers[1].object, worn["joined"])
    was, moved = points("other", 1), objects["other"]
    moved.location.x += 1.0
    check("moved by hand, its points move with it", near(points("other", 1), was + np.array([1.0, 0, 0])), points("other", 1)[:2])
    check("what the pair says is read back", OwnMoves.read(objects["spaced"]).space is objects["custom"] and OwnMoves.read(objects["one"]).space is None)
    # Bug, fixed 2026-12-30: asked of a mesh whose skin is off where the scene stands, before what plays that is
    # lifted (as a scene stated again asks it), it was none, for good: a NURBS surface went home as a mesh.
    for modifier in objects["one"].modifiers:
        for frame, on in ((1, False), (6, True)):
            modifier.show_viewport = modifier.show_render = on
            modifier.keyframe_insert("show_viewport", frame=frame)
            modifier.keyframe_insert("show_render", frame=frame)
    at(1)
    said = MaStating(list(objects), (1, 11))
    said.states.read(objects)
    check("one that is off at times has the pair wherever the scene stands", not objects["one"].modifiers["Own Move"].show_viewport and said.own_move(objects["one"]) is not None)
    objects["one"].animation_data_clear()
    for modifier in objects["one"].modifiers:
        modifier.show_viewport = modifier.show_render = True
    objects["one"].modifiers["Own Move"].show_viewport = False
    check("nothing of one half", OwnMoves.read(objects["one"]) is None and OwnMoves.read(objects["beside"]) is None)
    # A rig of two skeletons whose skins share no joint, no group of them moved, stays two armatures.
    with open(source, "wb") as out:
        out.write(b"\n".join(line for line in plain.splitlines() if not line.startswith(b'connectAttr "usual_')))
    bpy.ops.wm.read_factory_settings(use_empty=True)
    rig = ["|usual|still_root", "|usual|still_root|still_tip", "|usual|usual_geo|still", "|beside_root", "|beside_root|beside_tip", "|beside"]
    MaMaking.land(ptk.MaReading(source).nodes, rigged=[rig])
    arms = [bpy.data.objects[name].modifiers[0].object for name in ("still", "beside")]
    check("two skins of one rig that share no joint keep an armature each", arms[0] is not arms[1], arms)
    # A bone is no object to follow: what a skin counts from is held there, and that is told.
    with open(source, "wb") as out:
        out.write(plain.replace(b'connectAttr "custom.wm" "spaced_skin.rsmat"', b'connectAttr "spaced_tip.wm" "spaced_skin.rsmat"'))
    bpy.ops.wm.read_factory_settings(use_empty=True)
    held = ptk.MaReading(source)
    with unittest.TestCase().assertLogs("own_moves", "WARNING") as told:
        MaMaking.land(held.nodes, logger=logging.getLogger("own_moves"))
    check("a skin that counts from a joint is held where that stands, and told", OwnMoves.read(bpy.data.objects["spaced"]).space is None and any("spaced_tip" in line for line in told.output), told.output)

    # ---- a skinned mesh beside a rig group sized since the bind ----------------------------------------
    # Bug, fixed 2026-12-26: such a mesh took the group's place, turn and size into its own channels, so a
    # hand that moved it here moved another node at home, and one that moved the group left it behind.
    with gzip.open(os.path.join(MONO, "pythontk", "tests", "fixtures", "ma_sized_skins.ma.gz"), "rb") as packed:
        plain = packed.read()
    source, tubes = os.path.join(tmp, "ma_sized_skins.ma"), ("a_tube", "b_tube", "c_tube", "d_tube")
    with open(source, "wb") as out:
        out.write(plain)

    def set_to(held, name):
        node = held.text.find(name)[0]
        return [*held.values.three(node, "translate"), *np.degrees(held.values.three(node, "rotate")), *held.values.three(node, "scale")]

    was = ptk.MaReading(source)
    for hand, moved in (("nothing", None), ("the mesh", "tube"), ("the group its joints hang under", "rig")):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MaMaking.land(ptk.MaReading(source).nodes)
        for one in "ab" if moved else "":  # joints with keys, and joints with an IK
            held = bpy.data.objects[f"{one}_{moved}"]
            held.location.x += 0.03
            held.rotation_euler.y += 0.2
        drawn = {name: points(name, 12) for name in tubes}
        back = ptk.MaReading(MaStating(list(bpy.context.scene.objects), (1, 24)).write(os.path.join(tmp, "sized_back.ma"), {}))
        stands = {name: np.round(set_to(back, name), 4).tolist() for name in tubes}
        want = {name: [a + b for a, b in zip(set_to(was, name), (3, 0, 0, 0, 0, -math.degrees(0.2), 0, 0, 0) if moved == "tube" and name[0] in "ab" else [0.0] * 9)] for name in tubes}
        check(f"beside a group sized since the bind, {hand} moved by hand: each mesh is home by its own channels", all(near(stands[name], want[name], 1e-3) for name in tubes), stands)
        off = {name: round(float(np.abs(filed(back, name, 12) - drawn[name]).max()), 6) for name in tubes}
        check(f"beside a group sized since the bind, {hand} moved by hand: and bends there as here", max(off.values()) < 1e-4, off)

    # ---- what no bone holds of a size is told, each once, by the joint's name
    # Silent till 2026-12-30: each stood otherwise here than in Maya, and nothing said so.
    wide = ptk.MaMatrix.scaling((3.0, 1.0, 1.0))
    leans = ptk.MaMatrix.product(ptk.MaMatrix.rotation((0.0, 0.0, 0.7)), ptk.MaMatrix.translation((10.0, 0.0, 0.0)), wide)
    bound = "".join(f'    setAttr ".pm[{at}]" -type "matrix" {" ".join(map(repr, ptk.MaMatrix.inverse(matrix)))};\n' for at, matrix in enumerate((wide, leans)))
    heard = mock.Mock()
    land(
        "no_bone_holds",
        RANGE
        + f"""createNode joint -n "skewed";
    setAttr ".sh" -type "double3" 0.3 0 0 ;
createNode joint -n "flips";
    setAttr ".t" -type "double3" 0 0 20 ;
createNode joint -n "aside" -p "flips";
    setAttr ".t" -type "double3" 5 0 0 ;
createNode animCurveTU -n "past";
    setAttr ".tan" 2;
    setAttr -s 2 ".ktv[0:1]"  1 1 11 -1;
createNode transform -n "goal";
    setAttr ".t" -type "double3" 3 40 2 ;
createNode transform -n "flat";
    setAttr ".s" -type "double3" 1 0 1 ;
createNode joint -n "pinned" -p "flat";
createNode pointConstraint -n "pinned_pointConstraint1" -p "pinned";
    addAttr -ci true -k true -sn "w0" -ln "goalW0" -dv 1 -min 0 -at "double";
createNode joint -n "wide";
    setAttr ".s" -type "double3" 3 1 1 ;
createNode joint -n "leans" -p "wide";
    setAttr ".t" -type "double3" 10 0 0 ;
    setAttr ".r" -type "double3" 0 0 {math.degrees(0.7)!r} ;
    setAttr ".ssc" no;
createNode joint -n "foot" -p "leans";
    setAttr ".t" -type "double3" 10 0 0 ;
createNode ikEffector -n "eff" -p "leans";
createNode ikRPsolver -n "solver";
createNode ikHandle -n "leg";
    setAttr ".t" -type "double3" 30 12 0 ;
    setAttr ".pv" -type "double3" 0 20 5 ;
createNode transform -n "hide";
createNode mesh -n "hideShape" -p "hide";
    setAttr ".io" yes;
"""
        + TRIANGLE
        + f"""createNode mesh -n "hideShapeDeformed" -p "hide";
createNode skinCluster -n "skin";
    setAttr -s 3 ".wl";
    setAttr ".wl[0].w[0]"  1;
    setAttr ".wl[1].w[1]"  1;
    setAttr ".wl[2].w[1]"  1;
    setAttr -s 2 ".pm";
{bound}connectAttr "wide.msg" "leg.hsj";
connectAttr "eff.hp" "leg.hee";
connectAttr "solver.msg" "leg.hsv";
connectAttr "foot.t" "eff.t";
connectAttr "leans.s" "foot.is";
connectAttr "past.o" "flips.sx";
connectAttr "flips.s" "aside.is";
connectAttr "goal.t" "pinned_pointConstraint1.tg[0].tt";
connectAttr "goal.pm" "pinned_pointConstraint1.tg[0].tpm";
connectAttr "pinned.pim" "pinned_pointConstraint1.cpim";
connectAttr "pinned_pointConstraint1.w0" "pinned_pointConstraint1.tg[0].tw";
connectAttr "pinned_pointConstraint1.ctx" "pinned.tx";
connectAttr "pinned_pointConstraint1.cty" "pinned.ty";
connectAttr "pinned_pointConstraint1.ctz" "pinned.tz";
connectAttr "wide.wm" "skin.ma[0]";
connectAttr "leans.wm" "skin.ma[1]";
connectAttr "hideShape.w" "skin.ip[0].ig";
connectAttr "hideShape.o" "skin.orggeom[0]";
connectAttr "skin.og[0]" "hideShapeDeformed.i";
""",
        logger=heard,
    )
    said = [call.args[0] for call in heard.warning.call_args_list]
    for name, words in {"skewed": "without a shear of its own", "flips": "mirrored partway by its keys", "pinned": "free of its parent here", "leans": "bound turned in the uneven size"}.items():
        found = [text for text in said if words in text]
        check(f"what no bone holds of {name} is told once, by its name", len(found) == 1 and name in found[0], (found, said))

except Exception as e:
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

ok = all(line.startswith("OK") for line in lines)
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
