"""blendertk ``MaMaking`` test: a ``.ma`` made into Blender's objects with no Maya, and what
it made held against what the text says (``ptk.MaReading``).

Run: blender --background --factory-startup --python blendertk/tests/test_ma_making.py

Added: 2026-12-16. What Maya itself makes of such files is the transfer matrix's
(``m3trik/tests/rig_transfer``).
"""

import os
import shutil
import sys
import tempfile
import traceback
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
MONO = os.path.dirname(REPO)
for p in (REPO, os.path.join(MONO, "pythontk")):
    if p not in sys.path:
        sys.path.insert(0, p)

import bpy  # noqa: E402
import numpy as np  # noqa: E402
import pythontk as ptk  # noqa: E402 -- after the sibling paths above

from blendertk.anim_utils._anim_utils import AnimUtils  # noqa: E402
from blendertk.env_utils._node_landing import _NodeLanding  # noqa: E402
from blendertk.env_utils.ma_file.ma_making import MaMaking  # noqa: E402
from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport  # noqa: E402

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
    # A size keyed about a pivot off the node moves it along one axis, so its place is refit
    # there. A key that holds on another axis is on the channel that axis lands on: Maya's
    # up is its Y, and Blender's its Z.
    land(
        "held",
        RANGE
        + """createNode transform -n "top";
    setAttr ".t" -type "double3" 0 3 0 ;
    setAttr ".sp" -type "double3" 5 0 0 ;
createNode animCurveTU -n "wide";
    setAttr ".tan" 2;
    setAttr -s 2 ".ktv[0:1]"  1 1 11 2;
createNode animCurveTL -n "high";
    setAttr ".tan" 2;
    setAttr -s 2 ".ktv[0:1]"  1 3 11 3;
connectAttr "wide.o" "top.sx";
connectAttr "high.o" "top.ty";
""",
    )
    keys = {c.array_index: len(c.keyframe_points) for c in AnimUtils.get_fcurves(bpy.data.objects["top"]) if c.data_path == "location"}
    check("a key that holds beside a place that is refit is on the axis the file plays it on", keys == {0: 2, 2: 2}, keys)

    # ---- what was made of each node
    paths = {}
    land("paths", 'createNode transform -n "over";\ncreateNode transform -n "kid" -p "over";\n', made=paths)
    check("each node's path tells the object made of it", paths == {"|over": ("over", ""), "|over|kid": ("kid", "")}, paths)
    paths = {}
    land("bones", 'createNode joint -n "hip";\ncreateNode joint -n "knee" -p "hip";\n', made=paths)
    held = {path: (bpy.data.objects[obj].type, bone) for path, (obj, bone) in paths.items()}
    check("and a joint's, the bone it is and the armature that holds it", held == {"|hip": ("ARMATURE", "hip"), "|hip|knee": ("ARMATURE", "knee")}, held)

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
    land("bare", 'createNode transform -n "two";\n    addAttr -ci true -sn "word" -ln "word" -dt "string";\n    setAttr ".word" -type "string" "left";\n', properties=False)
    check("and are left out where they are not asked for", "word" not in bpy.data.objects["two"])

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
        and still["manifest"].present,
        (still["nodes"], list(bpy.data.actions)),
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
    kinds = {parent: obj.get("maya_node_type") for parent, obj in under.items()}
    check("each is the kind its own node is", kinds == {"group": "locator", "other": "group"}, kinds)
    shown = {parent: not obj.hide_viewport for parent, obj in under.items()}
    check("what the screen hides of one hides that one", shown == {"group": True, "other": False}, shown)
    check(
        "an object the scene held under that name is not taken for either",
        mine.get("maya_node_type") is None and not mine.hide_viewport,
        (mine.get("maya_node_type"), mine.hide_viewport),
    )

    # ---- a landing that fails leaves nothing of itself
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.collection.objects.link(bpy.data.objects.new("mine", bpy.data.meshes.new("mine")))
    before = {(type(data).__name__, data.name) for data in bpy.data.user_map()}
    with mock.patch.object(_NodeLanding, "play", side_effect=RuntimeError("halfway")):
        try:
            MaMaking.land(ptk.MaReading(source).nodes)
            failed = ""
        except RuntimeError as error:
            failed = str(error)
    after = {(type(data).__name__, data.name) for data in bpy.data.user_map()}
    check("a landing that fails leaves the scene as it was", failed == "halfway" and after == before, (failed, after ^ before))

except Exception as e:
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

ok = all(line.startswith("OK") for line in lines)
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
