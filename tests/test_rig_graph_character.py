"""blendertk ``RigGraphBuilder``'s HumanIK character (``_RigGraphCharacterInternal``): the
transfer matrix's walking character landed from its ``.ma`` and built of Blender's own
constraints, held against the solve's keys (``ptk.MaHumanIk``) at every frame.

Run: blender --background --factory-startup --python blendertk/tests/test_rig_graph_character.py

Added: 2026-12-20 (humanik_design.md 10). The fixtures are pythontk's
(``tests/fixtures/humanik_walk.ma.gz``: its hips and both ankles reach; a copy keys its
FK controls, a forearm bent back past HumanIK's hinge among them;
``humanik_hips.ma.gz``: its hips reach part way, by place and by turn apart;
``humanik_fingers.ma.gz``: every finger and toe bent every way, past their hinges;
``humanik_head.ma.gz`` and ``humanik_necks.ma.gz``: the head reaching part way, by place
and by turn over one neck joint, by turn over three; ``humanik_toes.ma.gz``: the toes
turning toward their effectors on reaching legs; ``humanik_shoulders``,
``humanik_shoulders_wrists``, ``humanik_hips_sides`` and ``humanik_knees_elbows``: the
shoulder, hip, knee and elbow effectors reaching, a shoulder aiming while its wrist reaches;
``humanik_limbs.ma.gz``: every effector of the arms and legs reaching at once, by place and by
turn, its reach keyed; ``humanik_chest.ma.gz``: the chest's two reaching by turn while the hips
hold; both also written home).
"""

import gzip
import logging
import os
import shutil
import sys
import tempfile
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
MONO = os.path.dirname(REPO)
for p in (REPO, os.path.join(MONO, "pythontk")):
    if p not in sys.path:
        sys.path.insert(0, p)

import bpy  # noqa: E402
import numpy as np  # noqa: E402
from mathutils import Vector  # noqa: E402
import pythontk as ptk  # noqa: E402 -- after the sibling paths above

from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge  # noqa: E402
from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport  # noqa: E402
from blendertk.core_utils._core_utils import CoreUtils  # noqa: E402

lines = []
tmp = tempfile.mkdtemp(prefix="btk_character_")
FRAMES = range(1, 25)
#: Maya's world, in centimeters and y up, as Blender's: meters, z up.
LAID = np.array([[0.01, 0, 0], [0, 0, -0.01], [0, 0.01, 0]])
#: Keys on the walk's FK controls: an arm, a forearm bent back past the hinge and on, the
#: spine and the head (their effectors reach nothing).
FK_KEYS = """createNode animCurveTA -n "fk_arm_rz";
	setAttr -s 2 ".ktv[0:1]"  1 0 24 40;
createNode animCurveTA -n "fk_forearm_rz";
	setAttr -s 2 ".ktv[0:1]"  1 -30 24 60;
createNode animCurveTA -n "fk_forearm_ry";
	setAttr -s 2 ".ktv[0:1]"  1 10 24 -15;
createNode animCurveTA -n "fk_spine_rx";
	setAttr -s 2 ".ktv[0:1]"  1 0 24 20;
createNode animCurveTA -n "fk_head_ry";
	setAttr -s 2 ".ktv[0:1]"  1 0 24 30;
connectAttr "fk_arm_rz.o" "c_Ctrl_LeftArm.rz";
connectAttr "fk_forearm_rz.o" "c_Ctrl_LeftForeArm.rz";
connectAttr "fk_forearm_ry.o" "c_Ctrl_LeftForeArm.ry";
connectAttr "fk_spine_rx.o" "c_Ctrl_Spine.rx";
connectAttr "fk_head_ry.o" "c_Ctrl_Head.ry";
"""


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if str(detail) else ''}")


class Told(logging.Handler):
    """What the import says, kept."""

    def __init__(self):
        super().__init__()
        self.said = []

    def emit(self, record):
        self.said.append(record.getMessage())


def holding(bone):
    """The armature that holds *bone*."""
    return next(o for o in bpy.data.objects if o.type == "ARMATURE" and bone in o.data.bones)


def landed(path):
    """``(where each joint stands at each frame, in meters, what the import said)``."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    importer = MayaSceneImport()
    told = Told()
    importer.logger.addHandler(told)
    try:
        importer.import_scene(path, rig_mode="rig", use_cache=False)
    finally:
        importer.logger.removeHandler(told)
    arm = holding("c_Hips")
    places = {}
    for frame in FRAMES:
        bpy.context.scene.frame_set(frame)
        places[frame] = {b.name: np.array(arm.matrix_world @ b.head) for b in arm.pose.bones if not b.bone.get("rig_graph")}
    return places, told.said


def solved(path):
    """Where Maya's solve stands each joint at each frame (``ptk.MaEval``), in Blender's world."""
    values = ptk.MaReading(path).nodes.values
    places = {}
    for frame in FRAMES:
        values.go(float(frame))
        places[frame] = {}
        for node in values.scene.nodes.values():
            if node.type == "joint":
                places[frame][node.name] = LAID @ np.array(values.world(node)[12:15])
    return places


def stated(path):
    """What the file *path* says of its character: its nodes by type and name, and what each
    number of an effector that is keyed plays, frame by frame."""
    text = ptk.MaText.load(path)
    values = ptk.MaEval(text)
    kept, cameras = ("joint", "transform", "locator", "controller"), ("persp", "top", "front", "side")  # Maya's own, of every scene
    nodes = sorted((node.type, node.name) for node in text.nodes.values() if node.type in kept and node.name not in cameras or node.type.startswith(("HIK", "hik", "nurbs", "bezier")))
    keyed = [(node, plug) for node in text.nodes.values() if node.type == "hikIKEffector" for plug in node.sources if values.keyed(node, plug) is not None]
    plays = {f"{node.name}.{plug}": [] for node, plug in keyed}
    for frame in FRAMES:
        values.go(float(frame))
        for node, plug in keyed:
            plays[f"{node.name}.{plug}"].append(values.number(node, plug))
    return nodes, plays


def apart(a, b):
    """The farthest any joint stands from where it should, in meters, and where."""
    return max((ptk.RigVerify.worst([float(np.abs(a[f][n] - b[f][n]).max())]), f, n) for f in a for n in a[f] if n in b[f])


try:
    walk = os.path.join(tmp, "walk.ma")
    with gzip.open(os.path.join(MONO, "pythontk", "tests", "fixtures", "humanik_walk.ma.gz"), "rb") as packed, open(walk, "wb") as plain:
        plain.write(packed.read())
    keyed = os.path.join(tmp, "keyed.ma")
    with open(walk, encoding="utf-8") as held, open(keyed, "w", encoding="utf-8", newline="\n") as out:
        out.write(held.read() + FK_KEYS)
    part_way = os.path.join(tmp, "hips.ma")
    with gzip.open(os.path.join(MONO, "pythontk", "tests", "fixtures", "humanik_hips.ma.gz"), "rb") as packed, open(part_way, "wb") as plain:
        plain.write(packed.read())

    fingers = os.path.join(tmp, "fingers.ma")
    with gzip.open(os.path.join(MONO, "pythontk", "tests", "fixtures", "humanik_fingers.ma.gz"), "rb") as packed, open(fingers, "wb") as plain:
        plain.write(packed.read())

    heads = []
    for name in ("humanik_head", "humanik_necks", "humanik_toes", "humanik_shoulders", "humanik_shoulders_wrists", "humanik_hips_sides", "humanik_knees_elbows", "humanik_limbs", "humanik_chest"):
        heads.append(os.path.join(tmp, name + ".ma"))
        with gzip.open(os.path.join(MONO, "pythontk", "tests", "fixtures", name + ".ma.gz"), "rb") as packed, open(heads[-1], "wb") as plain:
            plain.write(packed.read())

    for name, path in (("the head reaching over one neck joint", heads[0]), ("the head reaching by turn over three neck joints", heads[1]), ("the toes turning on reaching legs", heads[2]), ("the shoulders reaching by place and by turn", heads[3]), ("the shoulders aiming while the wrists reach", heads[4]), ("the hips' sides turning", heads[5]), ("the knees and elbows reaching by place", heads[6]), ("each limb's effectors reaching together", heads[7]), ("the chest reaching by turn", heads[8]), ("the fingers and toes bent every way", fingers), ("the hips reaching part way", part_way), ("the walk", walk), ("the walk with its FK controls keyed", keyed)):
        solve = solved(path)
        built, said = landed(path)
        reported = next((line for line in said if "record(s) built" in line), "")
        check(f"{name}: the character is built, nothing left to the bake", "0 node(s) left to the bake" in reported and "0 demoted" in reported, reported)
        # no joint plays the solve's keys: each moves live, by its control or its part's program
        arm = holding("c_Hips")
        moving = sorted(
            f"{fc.data_path}[{fc.array_index}]" for fc in CoreUtils.animating_fcurves(arm)
            if fc.data_path.startswith('pose.bones["') and "_Ctrl_" not in fc.data_path
            and not arm.pose.bones[fc.data_path.split('"')[1]].bone.get("rig_graph")
            and len({round(k.co[1], 6) for k in fc.keyframe_points}) > 1
        )  # fmt: skip
        check(f"{name}: no key moves a joint of the character", moving == [], moving[:8])
        # a slot of a vector the import keeps whole (an effector's pivotOffsetX) is read in
        # it, never made a property of its own that holds no key
        slots = {(node.get("path", "").rpartition("|")[2], attr) for node in ptk.MaReading(path).graph()["nodes"] for attr, entry in (node.get("attrs") or {}).items() if "of" in entry}
        doubled = sorted(f"{obj}.{attr}" for obj, attr in slots if obj in bpy.data.objects and attr in bpy.data.objects[obj].keys())
        check(f"{name}: each slot of a vector is read where it landed", doubled == [], doubled[:6])
        # Blender evaluates a rig in single precision: a leg straight to 0.03 degrees
        # (frame 1) is told by a reach 3e-8 m short of full, below a float's step at a
        # meter (6e-8 m), so it lands straight, the knee 0.115 mm off; elsewhere 0.002 mm. Where
        # the leg is at its full reach (the hips' frames 17 and 20) one such step moves it 0.214 mm.
        worst = apart(solve, built)
        check(f"{name}: every joint stands where the solve does, every frame", worst[0] < 2.5e-4, worst)
        if path not in heads[7:]:
            continue
        # 2026-12-22: the keys of an effector's reach were not in the file its character was
        # held to, so it came home as its parts; and what draws its controls is no curve of the file's.
        home = os.path.join(tmp, "home.ma")
        MayaBridge().write_transfer(home, params={"RIG_MODE": "rig"})
        worst = apart(solve, solved(home))
        check(f"{name}: and in the file written home", worst[0] < 2e-4, worst)
        (was, played), (nodes, plays) = stated(path), stated(home)
        check(f"{name}: with no node of the character more or less", nodes == was, sorted({*nodes} ^ {*was})[:8])
        other = [plug for plug in {*played, *plays} if len(plays.get(plug, ())) != len(played.get(plug, ())) or ptk.RigVerify.worst(abs(a - b) for a, b in zip(plays[plug], played[plug])) > 1e-3]
        check(f"{name}: every number of its effectors keyed as it was", other == [], other[:8])

    # what drives each joint: its control's turn, its part's program, or the solve's keys
    arm, ctl = holding("c_Hips"), holding("c_Ctrl_Hips")
    cons = {name: [c.type for c in arm.pose.bones[name].constraints] for name in ("c_HipsTranslation", "c_Hips", "c_Spine", "c_Spine1", "c_LeftForeArm", "c_LeftLeg")}
    check(
        "FK joints copy their control's turn; the hips, the body, the legs and the elbows are their programs'",
        cons == {name: [*(["COPY_ROTATION"] if name == "c_Spine1" else []), "COPY_SCALE"] for name in cons},
        cons,
    )
    # 2026-12-26: and each is sized as Maya sizes it, by the reference, the hips by their control.
    sized = {name: next(((c.target.name, c.subtarget) for c in arm.pose.bones[name].constraints if c.type == "COPY_SCALE"), None) for name in cons}
    check(
        "each joint takes its size from the reference, the hips from their control",
        sized == {name: (ctl.name, "c_Ctrl_Hips" if "Hips" in name else "") for name in cons},
        sized,
    )
    def at(frame, name):
        bpy.context.scene.frame_set(frame)
        return np.array(arm.matrix_world @ arm.pose.bones[name].matrix)

    # 2026-12-20 (humanik_design.md 9): a control is drawn where Maya draws it, its own
    # turn on its parent's joint as solved: at its joint, so a leg's controls ride the leg
    # its effector moved.
    def drawn_apart(frame):
        bpy.context.scene.frame_set(frame)
        worst = (0.0, "")
        for pb in ctl.pose.bones:
            role, above = pb.name.replace("c_Ctrl_", "c_", 1), pb.parent.name.replace("c_Ctrl_", "c_", 1) if pb.parent else ""
            if pb.bone.get("rig_graph") or role not in arm.pose.bones or above not in arm.pose.bones:
                continue
            shown = np.array((ctl.matrix_world @ (pb.custom_shape_transform or pb).matrix).translation)
            worst = max(worst, (ptk.RigVerify.worst([float(np.linalg.norm(shown - np.array(arm.matrix_world @ arm.pose.bones[role].head)))]), pb.name))
        return worst

    worst = max(drawn_apart(f) for f in FRAMES)
    check("each control is drawn at its joint as solved, every frame", worst[0] < 2e-4, worst)
    # 2026-12-22: Blender sets where a bone is drawn aside while it wears no custom shape.
    bare = [pb.name for pb in ctl.pose.bones if pb.custom_shape_transform is not None and pb.custom_shape is None]
    check("each control drawn elsewhere wears a shape, without which it is not", bare == [], bare[:6])

    # 2026-12-20 (humanik_design.md 11): a reaching leg is turned by its solve's program,
    # live: no key turns it, and its foot follows its effector moved by hand, keyed or not.
    leg = ("c_LeftUpLeg", "c_LeftLeg", "c_LeftFoot")
    driven = {fc.data_path for fc in arm.animation_data.drivers}
    turned_by = {name: [p for p in driven if p.startswith(f'pose.bones["{name}"].rotation')] for name in leg}
    check("the reaching leg's joints are turned by drivers", all(turned_by[name] for name in leg), turned_by)
    rotate_keys = [
        fc.data_path for fc in CoreUtils.animating_fcurves(arm)
        if any(fc.data_path.startswith(f'pose.bones["{name}"].rotation') for name in leg)
    ]  # fmt: skip
    check("no key turns the reaching leg", rotate_keys == [], rotate_keys)
    effector = bpy.data.objects["c_Ctrl_LeftAnkleEffector"]
    foot = lambda: at(12, "c_LeftFoot")[:3, 3]
    before, held = foot(), np.array(effector.matrix_world.translation)
    above = effector.parent.matrix_world @ effector.matrix_parent_inverse if effector.parent else effector.matrix_parent_inverse
    effector.delta_location = above.to_3x3().inverted() @ Vector((0.0, 0.0, 0.03))  # 3 cm up toward the hip, unkeyed
    after, moved = foot(), np.array(effector.matrix_world.translation)
    effector.delta_location = (0.0, 0.0, 0.0)
    check(
        "the foot follows its effector moved by hand",
        float(np.linalg.norm(moved - held)) > 0.02 and float(np.linalg.norm((after - before) - (moved - held))) < 0.005,
        (moved - held, after - before),
    )
    # 2026-12-22: a control stands by its own channels and is drawn on the leg its effector
    # turned: turned about its own axis, it turns so where it is drawn (about the drawn axes,
    # which stand off the ones its turn counts from, it would turn another way).
    toe, window = ctl.pose.bones["c_Ctrl_LeftToeBase"], bpy.context.window_manager.windows[0]
    area = next(a for a in window.screen.areas if a.type == "VIEW_3D")
    stood = effector.delta_rotation_euler.copy()  # its orient
    effector.delta_rotation_euler.x += 0.5
    bpy.context.view_layer.objects.active = ctl
    bpy.ops.object.mode_set(mode="POSE")
    for pb in ctl.pose.bones:
        pb.select = pb == toe
    ctl.data.bones.active = toe.bone
    bpy.context.view_layer.update()
    was, own = (pb.matrix.to_3x3().normalized() for pb in (toe.custom_shape_transform, toe))
    with bpy.context.temp_override(window=window, area=area, region=next(r for r in area.regions if r.type == "WINDOW")):
        bpy.ops.transform.rotate(value=0.5, orient_axis="X", orient_type="LOCAL")
    bpy.context.view_layer.update()
    turn = (toe.custom_shape_transform.matrix.to_3x3().normalized() @ was.transposed()).to_quaternion()
    leans = float(np.degrees((own @ was.transposed()).to_quaternion().angle))
    check("a control turned about its own axis turns so where it is drawn", leans > 5.0 and abs(abs(turn.axis.dot(was.col[0])) - 1.0) < 1e-4 and abs(turn.angle - 0.5) < 1e-3, (leans, turn.axis.dot(was.col[0]), turn.angle))
    bpy.ops.object.mode_set(mode="OBJECT")
    effector.delta_rotation_euler = stood
    # 2026-12-20 (humanik_design.md 2 d): the hips are their program's too, whole reach a
    # case of it: the joint taking their place moved, the hips and the body turned, live.
    hips_driven = {name: sorted({p.rpartition(".")[2] for p in driven if p.startswith(f'pose.bones["{name}"].')}) for name in ("c_HipsTranslation", "c_Hips", "c_Spine")}
    check("the hips' place and the hips' and body's turns are drivers", hips_driven == {"c_HipsTranslation": ["location"], "c_Hips": ["rotation_quaternion"], "c_Spine": ["rotation_quaternion"]} or all(hips_driven.values()), hips_driven)
    hips_keys = [
        fc.data_path for fc in CoreUtils.animating_fcurves(arm)
        if fc.data_path in ('pose.bones["c_HipsTranslation"].location', 'pose.bones["c_Hips"].rotation_quaternion', 'pose.bones["c_Hips"].rotation_euler', 'pose.bones["c_Spine"].rotation_quaternion', 'pose.bones["c_Spine"].rotation_euler')
    ]  # fmt: skip
    check("no key moves what the hips' program writes", hips_keys == [], hips_keys)
    hips_effector = bpy.data.objects["c_Ctrl_HipsEffector"]
    hips_at = lambda: at(12, "c_Hips")[:3, 3]  # noqa: E731
    before, held = hips_at(), np.array(hips_effector.matrix_world.translation)
    above = hips_effector.parent.matrix_world @ hips_effector.matrix_parent_inverse if hips_effector.parent else hips_effector.matrix_parent_inverse
    hips_effector.delta_location = above.to_3x3().inverted() @ Vector((0.02, 0.0, 0.0))  # 2 cm aside, unkeyed
    after, moved = hips_at(), np.array(hips_effector.matrix_world.translation)
    hips_effector.delta_location = (0.0, 0.0, 0.0)
    check(
        "the hips follow their effector moved by hand",
        float(np.linalg.norm(moved - held)) > 0.015 and float(np.linalg.norm((after - before) - (moved - held))) < 0.001,
        (moved - held, after - before),
    )
    helpers = [b.name for b in arm.data.bones if b.get("rig_graph")]
    check("the skeleton holds no bone of the build's", helpers == [], helpers)

    turned = np.degrees(np.arccos(np.clip((np.trace(at(1, "c_LeftForeArm")[:3, :3].T @ at(24, "c_LeftForeArm")[:3, :3] / np.linalg.norm(at(1, "c_LeftForeArm")[:3, :3], axis=0).prod() ** (2 / 3)) - 1) / 2, -1, 1)))
    check("the keyed forearm turns with its control", turned > 10.0, turned)
    # 2026-12-20 (humanik_design.md a'): the elbow bends one way by its hinge's program, as
    # HumanIK splits its control's turn (no Euler limit of Blender's, which splits a wide
    # twist otherwise): a driver turns it, and nothing limits its control.
    elbow = [p for p in {fc.data_path for fc in arm.animation_data.drivers} if p.startswith('pose.bones["c_LeftForeArm"].rotation')]
    limits = [c.type for c in ctl.pose.bones["c_Ctrl_LeftForeArm"].constraints]
    check("the elbow is turned by its hinge's program, its control unlimited", bool(elbow) and limits == [], (elbow, limits))

    # 2026-12-20 (humanik_design.md 10, step 1g): the character the build made reads back as
    # one record of its roles, as Maya's file states it, and none of its parts is read alone.
    from blendertk.rig_utils.rig_graph_extract import RigGraphExtractor

    maya = ptk.MaReading(keyed).graph()
    sent = next(r for r in maya["records"] if r["op"] == "character")
    sent_named = {n["id"]: n.get("path", "").rpartition("|")[2] for n in maya["nodes"]}
    extractor = RigGraphExtractor()
    graph = extractor.extract()
    found = [r for r in graph["records"] if r["op"] == "character"]
    check("the built character reads back as one record", len(found) == 1 and not extractor.notices, (len(found), extractor.notices))
    back = found[0] if found else {"target": {}, "sources": [], "params": {}}
    named = {n["id"]: n.get("path", "").rpartition(":")[2] for n in graph["nodes"]}
    roles = lambda r, names: (list(zip(r["target"].get("parts", []), map(names.get, r["target"].get("chain", [])))), sorted((s["role"], s["part"], names.get(s["id"])) for s in r["sources"]))  # noqa: E731
    check("its roles are the file's: each joint, control and effector", roles(back, named) == roles(sent, sent_named), [x for x in roles(back, named)[1] if x not in roles(sent, sent_named)[1]][:4])
    held = {key: back["params"].get(key) for key in ("name", "keying", "settings")}
    check("its name, keying and solver settings are the file's", held == {key: sent["params"].get(key) for key in held}, held.get("name"))
    defined = back["params"].get("definition") or {}
    check(
        "its definition is the file's",
        set(defined) == set(sent["params"]["definition"]) and all(abs(float(defined[k]) - float(v)) < 1e-9 for k, v in sent["params"]["definition"].items()),
        len(defined),
    )
    chain = set(back["target"].get("chain", []))
    alone = [r["op"] for r in graph["records"] if r is not back and chain & set(ptk.RigGraph.from_dict({"version": 1, "nodes": graph["nodes"], "records": [r]}).records[0].target_ids())]
    check("no part of it is read alone", alone == [], alone[:6])
    check("every constraint and driver it holds is accounted for", ptk.RigGraph.from_dict(graph).coverage().get("unaccounted", 0) == 0, ptk.RigGraph.from_dict(graph).coverage())

    # a part changed from what the build makes: the character is read as its parts, and said
    spine = arm.pose.bones["c_Spine1"].constraints[0]
    was, spine.subtarget = spine.subtarget, "c_Ctrl_Head"
    extractor = RigGraphExtractor()
    graph = extractor.extract()
    spine.subtarget = was
    check(
        "a part changed: the character arrives as its parts, and the change is said",
        not [r for r in graph["records"] if r["op"] == "character"] and any("c_Spine1" in notice for notice in extractor.notices),
        extractor.notices,
    )
except Exception as e:
    traceback.print_exc()
    check("test raised", False, repr(e))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

passed = sum(1 for line in lines if line.startswith("OK"))
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if all(ln.startswith('OK') for ln in lines) else 'FAIL'}=== ({passed}/{len(lines)})")
