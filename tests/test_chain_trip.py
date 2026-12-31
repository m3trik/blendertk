# coding=utf-8
"""A solved chain there and back, each way a file in and a file out: a Maya chain whose bones
run off their joints' axes, or whose joints hold a rotate axis, comes back as it was, and so
does an IK/FK switch made in Blender.

Run: blender -b --factory-startup --python blendertk/tests/test_chain_trip.py
"""

import math
import os
import shutil
import sys
import tempfile
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
for _repo in ("pythontk", "uitk", "blendertk"):
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(HERE)), _repo))

lines = []


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}" + (f" -- {detail}" if detail != "" and not cond else ""))


tmp = tempfile.mkdtemp(prefix="btk_chain_trip_")
try:
    import bpy
    import pythontk as ptk

    from blendertk.anim_utils._anim_utils import AnimUtils
    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport
    from blendertk.node_utils._node_utils import NodeUtils
    from blendertk.rig_utils._rig_utils import RigUtils
    from blendertk.rig_utils.rig_graph_build import RigGraphBuilder

    def near(a, b, within=1e-3):
        return ptk.RigVerify.worst(abs(x - y) for x, y in zip(a, b)) <= within

    def convert(name):
        """The scene, stated as a file: ``(its nodes, what they hold)``."""
        blend, out = os.path.join(tmp, f"{name}.blend"), os.path.join(tmp, f"{name}_back.ma")
        bpy.ops.wm.save_as_mainfile(filepath=blend)
        MayaBridge().convert_scene(blend, out, params={"RIG_MODE": "rig", "INCLUDE_ANIMATION": True})
        text = ptk.MaText.load(out)
        return out, text, ptk.MaEval(text)

    def bones():
        return {bone.name: (obj, bone) for obj in bpy.data.objects if obj.type == "ARMATURE" for bone in obj.pose.bones}

    # ---- made in Maya -------------------------------------------------------------------------
    AXIS, BY = (20.0, -10.0, 40.0), (0.0, 30.0, 0.0)
    HINGE = (0.0, 35.0, 0.0)  # about what the chain bends about, so Maya bends it in its plane
    #: Each chain: the rotate axis of its first two joints, and whether an IK or a constraint leads it.
    CHAINS = {"off": (None, "ik"), "tilted": (HINGE, "ik"), "skewed": (AXIS, "ik"), "held": (AXIS, "orient"), "keyed": (AXIS, "keys"), "still": (AXIS, "")}

    def three(plug, values):
        return '    setAttr ".{}" -type "double3" {} {} {};\n'.format(plug, *values)

    def chain(name, axis, led, z):
        said = ""
        for at, place in enumerate(((0, 0, z), (20, 0, 3), (20, 0, -3))):
            said += f'createNode joint -n "{name}{at}"' + (f' -p "{name}{at - 1}"' if at else "") + ";\n" + three("t", place)
            if axis and at < 2:
                said += three("ra", axis)
            if axis and at == 1 and not led:
                said += three("r", (5, 15, 25))
            if name == "skewed":
                said += '    setAttr ".ro" 2;\n'
        if led == "ik":
            said += f'createNode ikEffector -n "{name}_end" -p "{name}1";\n'
            said += f'createNode ikHandle -n "{name}_ik";\n' + three("t", (24, 12, z + 6)) + three("pv", (0, 20, 5))
            for source, into in ((f"{name}0.msg", "hsj"), (f"{name}_end.hp", "hee"), ("solver.msg", "hsv")):
                said += f'connectAttr "{source}" "{name}_ik.{into}";\n'
            said += "".join(f'connectAttr "{name}2.t{x}" "{name}_end.t{x}";\n' for x in "xyz")
        elif led == "orient":
            said += f'createNode orientConstraint -n "{name}_oc" -p "{name}1";\n'
            for source, into in (("lead.r", "tg[0].tr"), ("lead.pm", "tg[0].tpm"), (f"{name}1.pim", "cpim"), (f"{name}1.jo", "cjo"), (f"{name}1.ro", "cro")):
                said += f'connectAttr "{source}" "{name}_oc.{into}";\n'
            said += "".join(f'connectAttr "{name}_oc.cr{x}" "{name}1.r{x}";\n' for x in "xyz")
        elif led == "keys":
            said += f'createNode animCurveTA -n "{name}_rz";\n    setAttr ".tan" 18;\n    setAttr -s 2 ".ktv[0:1]"  1 0 10 50;\nconnectAttr "{name}_rz.o" "{name}1.rz";\n'
        return said

    source = os.path.join(tmp, "chains.ma")
    with open(source, "w", encoding="utf-8", newline="\n") as file:
        file.write('//Maya ASCII 2025 scene\nrequires maya "2025";\ncurrentUnit -l centimeter -a degree -t film;\n')
        file.write('createNode ikRPsolver -n "solver";\ncreateNode transform -n "lead";\n' + three("r", BY))
        file.write('createNode transform -n "tilted_group";\n' + three("r", (5, 15, 25)) + three("ra", AXIS))
        file.write("".join(chain(name, axis, led, 40 * at) for at, (name, (axis, led)) in enumerate(CHAINS.items())))
    was = ptk.MaText.load(source)
    held = ptk.MaEval(was)
    held.go(1)

    bpy.ops.wm.read_factory_settings(use_empty=True)
    MayaSceneImport().import_scene(source)
    here = bones()
    for name in ("off", "tilted", "skewed"):
        kinds = [con.type for at in range(3) for con in here[f"{name}{at}"][1].constraints]
        check(f"an IK of the chain '{name}' is an IK here, bent by Maya's own fold", kinds == ["IK", "TRANSFORM"], kinds)
    check("a constraint leads a joint with a rotate axis", len(here["held1"][1].constraints) == 1)
    arm, bone = here["off0"]
    check("a bone a solve aims off its joint's axes says the whole turn", NodeUtils.JOINT_AXES_PROP in arm.data.bones["off0"].keys(), dict(arm.data.bones["off0"].items()))
    check("one along its joint's says none", NodeUtils.JOINT_AXES_PROP not in here["keyed1"][0].data.bones["keyed1"].keys())
    arm, bone = here["tilted0"]
    check("a joint a rig turns rests turned by its rotate axis", ptk.MaNodes.AXIS in arm.data.bones["tilted0"].keys() and ptk.MaNodes.AXIS not in bone.keys())
    arm, bone = here["keyed1"]
    curve = [fc for fc in AnimUtils.get_fcurves(arm) if '"keyed1"' in fc.data_path and len({round(k.co[1], 6) for k in fc.keyframe_points}) > 1]
    check("a keyed one does not, so its key is about its own axis", [len(fc.keyframe_points) for fc in curve] == [2] and ptk.MaNodes.AXIS in bone.keys(), [(fc.data_path, len(fc.keyframe_points)) for fc in curve])

    _path, back, now = convert("chains")
    now.go(1)
    for name in CHAINS:
        for at in range(3):
            a, b = was.find(f"{name}{at}")[0], back.find(f"{name}{at}")[0]
            for plug, within in (("translate", 1e-3), ("jointOrient", 1e-4), ("rotateAxis", 1e-5), ("rotate", 1e-3)):
                check(f"{name}{at} returns with its {plug}", near(held.three(a, plug), now.three(b, plug), within), (held.three(a, plug), now.three(b, plug)))
            # A bone turned by no axis of its joint's holds that turn as a quaternion, which says no order. Bug, fixed 2026-12-30.
            check(f"{name}{at} returns with the order it turns in", held.number(a, "rotateOrder") == now.number(b, "rotateOrder"), now.number(b, "rotateOrder"))
    group = back.find("tilted_group")[0]
    check("a group returns with its rotate axis", near([math.degrees(v) for v in now.three(group, "rotateAxis")], AXIS) and near([math.degrees(v) for v in now.three(group, "rotate")], (5, 15, 25)), now.three(group, "rotate"))
    check("and each handle and constraint is back", sorted(n.type for n in back.nodes.values() if n.type in ("ikHandle", "orientConstraint")) == ["ikHandle", "ikHandle", "ikHandle", "orientConstraint"])
    ends = sorted(n.name for n in back.nodes.values() if n.type == "ikEffector")
    check("and each effector by its name", ends == ["off_end", "skewed_end", "tilted_end"], ends)
    twists = [now.number(back.find(f"{name}_ik")[0], "twist") for name in ("off", "tilted", "skewed")]
    check("with no twist Maya's own solve makes", twists == [0.0, 0.0, 0.0], twists)

    # ---- joints with keys of their own under a solve that is not built here ----------------------
    # They landed on those keys alone, which the solve plays over: baked, or refused, the chain
    # stood where neither Maya's keys nor its solve stands it. Fixed: 2026-12-21.
    source = os.path.join(tmp, "mixed.ma")
    TURNED = {"mixed0": (10, 20, 5), "mixed1": (0, -35, 15)}
    for share in (0.5, 1):
        with open(source, "w", encoding="utf-8", newline="\n") as file:
            file.write('//Maya ASCII 2025 scene\nrequires maya "2025";\ncurrentUnit -l centimeter -a degree -t film;\n')
            file.write('createNode script -n "sceneConfigurationScriptNode";\n    setAttr ".b" -type "string" "playbackOptions -min 1 -max 11 -ast 1 -aet 11 ";\n')
            file.write('createNode ikRPsolver -n "solver";\n' + chain("mixed", None, "ik", 0) + f'setAttr "mixed_ik.ikb" {share};\n')
            for name, turns in TURNED.items():
                for x, turn in zip("xyz", turns):
                    file.write(f'createNode animCurveTA -n "{name}_r{x}";\n    setAttr ".tan" 18;\n    setAttr -s 2 ".ktv[0:1]"  1 {turn} 11 {turn / 2};\nconnectAttr "{name}_r{x}.o" "{name}.r{x}";\n')
        was = ptk.MaText.load(source)
        maya = ptk.MaEval(was)
        for how in ("rig", "refused", "raw"):
            bpy.ops.wm.read_factory_settings(use_empty=True)
            real = RigGraphBuilder._build_ik
            if how == "refused":
                RigGraphBuilder._build_ik = lambda *_args: (_ for _ in ()).throw(ptk.RigRefusal("refused"))
            try:
                MayaSceneImport(log_level="ERROR").import_payload(source, rig_mode="raw" if how == "raw" else "rig", scene_settings=True, reduce_keys=False)
            finally:
                RigGraphBuilder._build_ik = real
            solved = [con.type for _obj, bone in bones().values() for con in bone.constraints]
            check(f"a chain at {share}, {how}: solved here or not", bool(solved) == (how == "rig"), solved)
            off = 0.0
            for frame in (1, 6, 11):
                bpy.context.scene.frame_set(frame)
                maya.go(float(frame))
                for name in ("mixed1", "mixed2"):
                    obj, bone = bones()[name]
                    x, y, z = maya.world(was.find(name)[0])[12:15]
                    off = ptk.RigVerify.worst((off, *(abs(a - b) for a, b in zip(obj.matrix_world @ bone.head, (x / 100, -z / 100, y / 100)))))
            check(f"a chain at {share}, {how}: stands where Maya plays it", off < 1e-3, off)

    # ---- an IK/FK switch made in Blender -------------------------------------------------------
    PLACES = [(0, 0, 0), (1, 0, 0.2), (2, 0, 0), (2.4, 0, 0)]
    TURNS = {"b0": (0.2, 0.1, 0.3), "b1": (0.0, -0.4, 0.2)}

    def switched(name, share, pole):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        arm = RigUtils.create_armature("mix", collection=bpy.context.collection)
        with RigUtils._active_mode(arm, "EDIT"):
            for suffix in ("", "_ik"):
                above = None
                for at in range(3):
                    bone = arm.data.edit_bones.new(f"b{at}{suffix}")
                    bone.head, bone.tail, bone.parent = PLACES[at], PLACES[at + 1], above
                    above = bone
            goal = arm.data.edit_bones.new("goal")
            goal.head, goal.tail = (1.5, 0.6, 0.5), (1.5, 0.6, 0.8)
        for bone, turn in TURNS.items():
            arm.pose.bones[bone].rotation_mode = "XYZ"
            arm.pose.bones[bone].rotation_euler = turn
        con = RigUtils.add_bone_constraint(arm, "b1_ik", "IK", target=arm, subtarget="goal", chain_count=2)
        if pole:
            con.pole_target = bpy.data.objects.new("pole", None)
            bpy.context.collection.objects.link(con.pole_target)
            con.pole_target.location, con.pole_angle = (1, -0.5, 3), -1.2
        for bone in TURNS:
            RigUtils.add_bone_constraint(arm, bone, "COPY_ROTATION", target=arm, subtarget=f"{bone}_ik", target_space="LOCAL_OWNER_ORIENT", owner_space="LOCAL", mix_mode="REPLACE").influence = share
        return arm

    def stands():
        bpy.context.view_layer.update()
        here = bones()
        return [v for name in ("b1", "b2") for v in (here[name][0].matrix_world @ here[name][1].matrix).to_translation()]

    # Refused, or sent with no rig, its bones are keyed as they stand, not left on their own
    # turns under it. Fixed: 2026-12-21.
    switched("refused", 0.5, False)
    arm = bones()["b1"][0]
    for name, turn in TURNS.items():
        for frame, by in ((1, 1.0), (11, 0.5)):
            arm.pose.bones[name].rotation_euler = [v * by for v in turn]
            arm.pose.bones[name].keyframe_insert("rotation_euler", frame=frame)
    bpy.context.scene.frame_start, bpy.context.scene.frame_end = 1, 11
    want = {}
    for frame in (1, 6, 11):
        bpy.context.scene.frame_set(frame)
        want[frame] = stands()
    for how in ("refused", "bake"):
        out = os.path.join(tmp, f"{how}_back.ma")
        real = ptk.MaRigBuilder._build_ik
        ptk.MaRigBuilder._build_ik = lambda *_args: (_ for _ in ()).throw(ptk.RigRefusal("refused"))
        try:
            MayaBridge().write_transfer(out, params={"RIG_MODE": "bake" if how == "bake" else "rig"})
        finally:
            ptk.MaRigBuilder._build_ik = real
        back = ptk.MaText.load(out)
        now = ptk.MaEval(back)
        check(f"a switch, {how}: is no handle", [node.name for node in back.nodes.values() if node.type == "ikHandle"] == [])
        off = 0.0
        for frame, there in want.items():
            now.go(float(frame))
            got = [v / 100.0 for bone in ("b1", "b2") for v in (lambda p: (p[12], -p[14], p[13]))(now.world(back.find(bone)[0]))]
            off = ptk.RigVerify.worst((off, *(abs(a - b) for a, b in zip(there, got))))
        check(f"a switch, {how}: its bones stand where Blender plays them", off < 2e-3, off)

    for name, share, pole in (("half", 0.5, False), ("half_pole", 0.5, True), ("full_pole", 1.0, True)):
        switched(name, share, pole)
        want = stands()
        path, back, now = convert(name)
        handle = [node for node in back.nodes.values() if node.type == "ikHandle"]
        check(f"{name}: the switch is one handle's share", len(handle) == 1 and now.number(handle[0], "ikBlend", 1.0) == share, [now.number(node, "ikBlend", 1.0) for node in handle])
        knee = back.find("b1")[0]
        check(f"{name}: what nothing keyed is held, and says so", all(now.holds(knee, f"rotate{a}") for a in "XYZ"))
        now.go(1)
        if pole:  # Maya bends no chain off a hinge: the knee's rest is split so that it has one
            check(f"{name}: a knee whose axes stand off its bend says its rest is one", now.whole(knee) is not None)
            got = [v / 100.0 for bone in ("b1", "b2") for v in (lambda p: (p[12], -p[14], p[13]))(now.world(back.find(bone)[0]))]
            check(f"{name}: and Maya stands it where Blender does", near(want, got, 2e-3), (want, got))
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(path)
        here = bones()
        got = {bone: tuple(here[bone][1].rotation_euler) for bone in TURNS}
        check(f"{name}: each bone holds its own turn under the solve", all(near(got[bone], TURNS[bone], 1e-4) for bone in TURNS), got)
        check(f"{name}: and takes its share of it", [[round(c.influence, 4) for c in here[bone][1].constraints] for bone in TURNS] == [[share], [share]])
        check(f"{name}: standing where it stood", near(want, stands()), (want, stands()))
        curves = [fc.data_path for obj in bpy.data.objects for fc in AnimUtils.get_fcurves(obj)]
        check(f"{name}: with no key on any part of it", curves == [], curves)
except Exception as e:  # noqa: BLE001 - reported as a failed suite
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

ok = all(line.startswith("OK") for line in lines)
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
