# coding=utf-8
"""A constraint taken in part, or let go, there and back: its strength crosses as the keys or
the dial that sets it, never baked, whichever app the scene was made in.

What was made in Maya is a scene Maya wrote, held to where Maya put each node
(``pythontk/tests/fixtures/ma_mixes.ma`` and ``.json``).

Run: blender -b --factory-startup --python blendertk/tests/test_mix_trip.py
"""

import gzip
import json
import math
import os
import shutil
import sys
import tempfile
import traceback
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
for _repo in ("pythontk", "uitk", "blendertk"):
    sys.path.insert(0, os.path.join(ROOT, _repo))

lines = []


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}" + (f" -- {detail}" if detail != "" and not cond else ""))


tmp = tempfile.mkdtemp(prefix="btk_mix_trip_")
try:
    import bpy
    import pythontk as ptk
    from mathutils import Matrix, Vector

    from blendertk.anim_utils._anim_utils import AnimUtils
    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport
    from blendertk.rig_utils._rig_utils import RigUtils
    from blendertk.rig_utils.rig_graph_extract import RigGraphExtractor

    CONSTRAINTS = ("pointConstraint", "orientConstraint", "parentConstraint", "aimConstraint")
    MIXES = CONSTRAINTS + ("pairBlend",)

    def counted(text):
        return Counter(node.type for node in text.nodes.values() if node.type in MIXES)

    def home(name):
        out = os.path.join(tmp, f"{name}.ma")
        MayaBridge().write_transfer(out, params={"RIG_MODE": "rig"})
        return out, ptk.MaText.load(out)

    def at(frame):
        bpy.context.scene.frame_set(int(frame))
        bpy.context.view_layer.update()

    def world(name):
        return bpy.data.objects[name].evaluated_get(bpy.context.evaluated_depsgraph_get()).matrix_world.copy()

    def keys_of(obj):
        """``{what is keyed: its keys, (frame, value) each}`` of *obj*."""
        return {fc.data_path: [tuple(round(v, 4) for v in key.co) for key in fc.keyframe_points] for fc in AnimUtils.get_fcurves([obj])}

    # ---- made in Maya -------------------------------------------------------------------------
    source = os.path.join(ROOT, "pythontk", "tests", "fixtures", "ma_mixes.ma")
    with open(source[:-3] + ".json", encoding="utf-8") as held:
        truth = json.load(held)
    was = ptk.MaText.load(source)
    STANDS = Matrix(((0.01, 0, 0, 0), (0, 0, -0.01, 0), (0, 0.01, 0, 0), (0, 0, 0, 1)))  # Maya's centimeters, Y up, here

    def apart(name, numbers):
        """How far *name* stands from Maya's *numbers*: ``(cm, the most of its axes)``."""
        here, there = world(name), STANDS @ Matrix([numbers[i : i + 4] for i in range(0, 16, 4)]).transposed()
        axes = ptk.RigVerify.worst((here.col[i].xyz.normalized() - there.col[i].xyz.normalized()).length for i in range(3))
        return (here.translation - there.translation).length * 100, axes

    bpy.ops.wm.read_factory_settings(use_empty=True)
    MayaSceneImport().import_scene(source)
    # Bug, fixed 2026-12-24: a turn Maya mixes angle by angle was mixed as Blender does, alike at none and all of it alone.
    for name in truth["1"]:
        off = {}
        for frame in truth:
            at(frame)
            off[frame] = apart(name, truth[frame][name])
        check(f"{name} plays where Maya puts it", ptk.RigVerify.worst(d for d, _a in off.values()) < 0.01 and ptk.RigVerify.worst(a for _d, a in off.values()) < 1e-3, off)

    at(1)
    objects = bpy.data.objects
    for name in ("sw_point", "sw_parent", "off_point_key", "off_aim_key", "mix_point", "mix_orient", "mix_up", "off_beside", "off_dials"):
        kinds = [con.type for con in objects[name].constraints]
        check(f"{name} is held by constraints here", bool(kinds), kinds)
        moved = [path for path in keys_of(objects[name]) if path in ("location", "rotation_euler", "rotation_quaternion")]
        check(f"{name} has no key it was not given", moved == {"mix_point": ["location"], "mix_orient": ["rotation_euler"], "mix_up": ["location"]}.get(name, []), keys_of(objects[name]))
    influence = [keys for path, keys in keys_of(objects["sw_point"]).items() if path.endswith(".influence")]
    check("two weights that share it are the second's influence, keyed as it was", influence == [[(1.0, 0.0), (12.0, 1.0), (24.0, 0.75)]], keys_of(objects["sw_point"]))
    weights = keys_of(objects["sw_parent"])
    check("a turn Maya averages keeps its weights, each a keyed property", sorted(weights) == [f'["sw_parent_parentConstraint1.{weight}"]' for weight in ("aW0", "bW1")], weights)
    driven = [curve.data_path for curve in objects["sw_parent"].animation_data.drivers]
    check("and an influence reads them", bool(driven) and all(path.endswith(".influence") for path in driven), driven)
    con = objects["off_point_key"].constraints[0]
    check("a weight that reaches nothing lets go", RigUtils.on_or_off(con))
    at(11)
    taken = con.influence
    at(12)
    check("whole till then", (taken, con.influence) == (1.0, 0.0), (taken, con.influence))
    check("an influence a person keyed is no such switch", not RigUtils.on_or_off(objects["sw_point"].constraints[-1]))

    at(1)
    _, back = home("mixes")
    check("home: the constraints and the mixes it had, no more", counted(back) == counted(was), (counted(back), counted(was)))
    values = ptk.MaEval(back)
    off = {}
    for frame, nodes in truth.items():
        values.go(float(frame))
        for name, want in nodes.items():
            got = values.world(back.find(name)[0])
            off[name] = ptk.RigVerify.worst((off.get(name, 0.0), *(abs(a - b) for a, b in zip(got, want))))
    check("home: each plays where it did", ptk.RigVerify.worst(off.values()) < 5e-3, {k: v for k, v in off.items() if v >= 5e-3})

    def keyed(text):
        """``{the plug a curve sets: its keys}`` of every weight and share."""
        found = {}
        for node in text.nodes.values():
            for plug, (uid, _out) in node.sources.items():
                curve = text.nodes[uid]
                if curve.type == "animCurveTU":
                    held = ptk.MaEval(text).key_curve(curve, 24.0).to_dict()
                    found[f"{node.name}.{plug}"] = [[round(v, 3) for v in held[row]] for row in ("times", "values")]
        return found

    had, has = keyed(was), keyed(back)
    # A share keyed on the blend itself comes home on the node, where Maya's own command keys it.
    had["mix_direct.blendPoint1"] = had.pop(next(plug for plug in had if plug.startswith("pairBlend")))
    check("home: every weight has the keys it had", has == had, {k: (has.get(k), had.get(k)) for k in {*has, *had} if has.get(k) != had.get(k)})

    # A light is built on the empty its node landed as, which goes: what the node holds beneath
    # its constraint was given to the empty, and no rig was built. Fixed: 2026-12-21.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    path = os.path.join(tmp, "aimed.ma")
    with open(path, "w", encoding="utf-8", newline="\n") as out:
        out.write(
            '//Maya ASCII 2025 scene\nrequires maya "2025";\ncurrentUnit -l centimeter -a degree -t film;\n'
            'createNode transform -n "spot";\n\tsetAttr ".t" -type "double3" 0 10 10 ;\n\tsetAttr ".s" -type "double3" 2 2 2 ;\n'
            'createNode spotLight -n "spotShape" -p "spot";\n'
            'createNode aimConstraint -n "spot_aim" -p "spot";\n\taddAttr -dcb 0 -ci true -sn "w0" -ln "lookW0" -dv 1 -at "double";\n'
            '\tsetAttr ".a" -type "double3" 0 0 -1 ;\n\tsetAttr ".wut" 0;\n'
            'createNode transform -n "look";\n'
            'createNode animCurveTL -n "look_tx";\n\tsetAttr ".tan" 18;\n\tsetAttr -s 2 ".ktv[0:1]"  1 0 24 8;\n'
            'connectAttr "look_tx.o" "look.tx";\nconnectAttr "look.t" "spot_aim.tg[0].tt";\nconnectAttr "look.pm" "spot_aim.tg[0].tpm";\n'
            'connectAttr "spot_aim.w0" "spot_aim.tg[0].tw";\nconnectAttr "spot.t" "spot_aim.ct";\nconnectAttr "spot.pim" "spot_aim.cpim";\n'
            'connectAttr "spot_aim.crx" "spot.rx";\nconnectAttr "spot_aim.cry" "spot.ry";\nconnectAttr "spot_aim.crz" "spot.rz";\n'
        )
    MayaSceneImport().import_scene(path)
    spot = bpy.data.objects["spot"]
    check("a light a constraint aims lands as a light, held by it", spot.type == "LIGHT" and [con.type for con in spot.constraints] == ["TRACK_TO"], (spot.type, list(spot.constraints)))
    at(24)
    aim, way = world("spot"), world("look").translation - world("spot").translation
    check("and looks where Maya's does", (aim.to_3x3() @ Vector((0, 0, -1))).normalized().dot(way.normalized()) > 1 - 1e-6, aim)
    check("as large as its node is", ptk.RigVerify.worst(abs(v - 0.02) for v in aim.to_scale()) < 1e-6, aim.to_scale())

    # ---- made in Blender ----------------------------------------------------------------------
    # Saved in the middle, where each stands apart from what it holds of its own: a node
    # landed where it played there was off at each other frame. Fixed: 2026-12-21.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, 24
    FRAMES = (1, 6, 12, 18, 24)

    def add(name, place, data=None):
        obj = bpy.data.objects.new(name, data)
        scene.collection.objects.link(obj)
        obj.location = place
        return obj

    def key(con):
        for frame, value in ((1, 0.0), (12, 1.0), (24, 0.25)):
            con.influence = value
            con.keyframe_insert("influence", frame=frame)

    lead = add("lead", (4, 0, 0))
    lead.rotation_euler = (0, 0, 1)
    first = add("first", (0, 0, 4))
    KINDS = {"COPY_LOCATION": "pointConstraint", "COPY_ROTATION": "orientConstraint", "CHILD_OF": "parentConstraint", "TRACK_TO": "aimConstraint"}
    for index, kind in enumerate(KINDS):
        con = add(kind.lower(), (index, 2, 0)).constraints.new(kind)
        con.target = lead
        for axis in "xyz" if kind == "CHILD_OF" else "":  # a size is none of a parent constraint's
            setattr(con, f"use_scale_{axis}", False)
        key(con)
    two = add("two", (0, -3, 0))
    for target in (first, lead):
        con = two.constraints.new("COPY_LOCATION")
        con.target = target
    key(con)
    # Shares a dial sets, as it is and worked out: the one of a pair is the other's rest.
    dial = add("dial", (0, 0, 0))
    dial["follow"] = 0.0
    for frame, value in ((1, 0.0), (12, 1.0), (24, 0.0)):
        dial["follow"] = value
        dial.keyframe_insert('["follow"]', frame=frame)
    for index, (name, said) in enumerate((("dialed", "follow"), ("undialed", "1 - follow"), ("stepped", "1 - follow > 0"))):
        con = add(name, (index, 4, 0)).constraints.new("COPY_LOCATION")
        con.target = lead
        fc = con.driver_add("influence")
        fc.driver.type, var = "SCRIPTED", fc.driver.variables.new()
        var.name = "follow"
        var.targets[0].id, var.targets[0].data_path = dial, '["follow"]'
        fc.driver.expression = said

    names = [kind.lower() for kind in KINDS] + ["two", "dialed", "undialed", "stepped"]

    def stands():
        held = {}
        for frame in FRAMES:
            at(frame)
            held.update({(name, frame): [v for row in world(name) for v in row] for name in names})
        at(6)
        return held

    objects = bpy.data.objects
    want, had = stands(), {name: keys_of(objects[name]) for name in names}
    out, back = home("strength")
    made = counted(back)
    check("there: a constraint each, and a mix for each over what the node holds", made == Counter({**{kind: 1 for kind in KINDS.values()}, "pointConstraint": 5, "pairBlend": 6}), made)
    moves = [node.name for node in back.nodes.values() if node.type in ("animCurveTL", "animCurveTA")]
    check("there: no key on any of them", moves == [], moves)

    bpy.ops.wm.read_factory_settings(use_empty=True)
    MayaSceneImport().import_scene(out)
    objects = bpy.data.objects
    got = stands()
    off = {f"{name}@{frame}": ptk.RigVerify.worst(abs(a - b) for a, b in zip(want[name, frame], got[name, frame])) for name, frame in want}
    check("back: each stands where it did", ptk.RigVerify.worst(off.values()) < 2e-3, {k: v for k, v in off.items() if v >= 2e-3})
    check("back: each influence has the keys it had", all(sorted(keys_of(objects[name]).values()) == sorted(had[name].values()) for name in names), ({name: keys_of(objects[name]) for name in names}, had))
    kinds = {name: [con.type for con in objects[name].constraints] for name in names}
    check("back: held as it was", kinds == {**{kind.lower(): [kind] for kind in KINDS}, "two": ["COPY_LOCATION"] * 2, **{name: ["COPY_LOCATION"] for name in ("dialed", "undialed", "stepped")}}, kinds)
    drivers = {name: [curve.driver.expression for curve in objects[name].animation_data.drivers] for name in ("dialed", "undialed", "stepped")}
    check("back: a share a dial sets is its driver, and no property", all(len(said) == 1 for said in drivers.values()) and not any(objects[name].keys() for name in drivers), (drivers, {name: list(objects[name].keys()) for name in drivers}))

    # An IK's strength worked out by a driver is its handle's share, the math beside it as nodes.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, 24
    goal, dial = add("goal", (1.2, 0.6, 0.2)), add("dial", (0, 0, 0))
    for frame, value in ((1, 0.0), (12, 0.25), (24, 1.0)):
        dial["follow"] = value
        dial.keyframe_insert('["follow"]', frame=frame)
    arm = RigUtils.create_armature("arm", collection=scene.collection)
    bones = RigUtils.add_bone_chain(arm, [(0, 0, 0), (1, 0, 0.3), (2, 0, 0)], prefix="b")
    con = arm.pose.bones[bones[-1]].constraints.new("IK")
    con.target, con.chain_count = goal, 2
    driver = con.driver_add("influence").driver
    driver.type, var = "SCRIPTED", driver.variables.new()
    var.name = "follow"
    var.targets[0].id, var.targets[0].data_path = dial, '["follow"]'
    driver.expression = "1 - follow"
    at(1)
    out, back = home("reach")
    handles = [node for node in back.nodes.values() if node.type == "ikHandle"]
    values, shares = ptk.MaEval(back), []
    for frame in (1, 12, 24):
        values.go(float(frame))
        shares += [round(values.number(node, "ikBlend", 1.0), 4) for node in handles]
    check("there: an IK's strength a driver works out is its handle's share", shares == [1.0, 0.75, 0.0], (shares, [node.name for node in handles]))

    # What of its own an object has keys on, but the axes left to it.
    held = add("held", (0, 0, 0))
    held.keyframe_insert("location", index=1, frame=1)
    asked = (RigUtils.own_keys(held, ("translate",)), RigUtils.own_keys(held, ("rotate",)), RigUtils.own_keys(held, ("translate",), {"translate": ["y"]}))
    check("own keys: on the channels asked, but the axes left to it", asked == (True, False, False), asked)

    # A bone mixed angle by angle whose own turn does not tell its angles copies a stand they are worked
    # out on: turned by hand it goes by them, and the copy changed by hand is no longer that mix.
    source = os.path.join(tmp, "ma_mixed_far.ma")
    with gzip.open(os.path.join(ROOT, "pythontk", "tests", "fixtures", "ma_mixed_far.ma.gz"), "rb") as packed, open(source, "wb") as handle:
        shutil.copyfileobj(packed, handle)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    MayaSceneImport().import_scene(source, use_cache=False)
    armature = next(obj for obj in bpy.data.objects if obj.type == "ARMATURE" and "joint_quarter" in obj.pose.bones)
    bone = armature.pose.bones["joint_quarter"]
    copy = next(con for con in bone.constraints if con.type == "COPY_ROTATION")
    at(8)  # its middle angle is a quarter turn there, where the two others are one to a matrix

    def turned(more):
        bone.rotation_euler = [angle + step for angle, step in zip(own, more)]
        bpy.context.view_layer.update()
        return copy.target.evaluated_get(bpy.context.evaluated_depsgraph_get()).matrix_world.to_3x3()

    own = list(bone.rotation_euler)
    still = turned((0, 0, 0))
    mixed = [math.degrees((still.inverted() @ turned([0.4 if one == index else 0.0 for one in range(3)])).to_quaternion().angle) for index in range(3)]
    turned((0, 0, 0))
    check("a bone's own angles, at a quarter turn: a hand's turn of each is mixed by its share", all(abs(angle - math.degrees(0.2)) < 0.01 for angle in mixed), mixed)

    def said():
        bpy.context.view_layer.update()
        records = RigGraphExtractor().extract(list(bpy.context.scene.objects))["records"]
        targets = [(record, record["target"]) for record in records if isinstance(record["target"], dict)]
        return [(record["op"], record["params"].get("blend_interp")) for record, target in targets if "/turned/joint_quarter" in (target.get("id"), *target.get("ids", ()))]

    told = {"made": said()}
    for name, value in (("influence", 0.5), ("invert_x", True), ("use_y", False), ("mix_mode", "AFTER")):
        was = getattr(copy, name)
        setattr(copy, name, value)
        told[name] = said()
        setattr(copy, name, was)
    check("and the copy of it changed by hand is no longer said as that mix", told.pop("made") == [("blend", "euler")] and all(said == [("opaque", None)] for said in told.values()), told)
except Exception as e:  # noqa: BLE001 - reported as a failed suite
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

ok = all(line.startswith("OK") for line in lines)
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
