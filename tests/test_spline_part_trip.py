# coding=utf-8
"""A spline chain taken in part (Maya's ``ikBlend``), there and back: its joints keep their own
keys under the solve, and nothing is baked.

The scene is one Maya wrote, held to where Maya put each joint and handle
(``pythontk/tests/fixtures/ma_spline_part.ma.gz`` and ``.json.gz``): a share that stands still,
is keyed, or is set by a dial; joints keyed whole, about one axis or not at all; a first joint
on its curve or off it; a chain that twists, and one whose joints stretch.

Run: blender -b --factory-startup --python blendertk/tests/test_spline_part_trip.py
"""

import gzip
import json
import os
import shutil
import sys
import tempfile
import traceback
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
for _repo in ("pythontk", "uitk", "blendertk"):
    sys.path.insert(0, os.path.join(ROOT, _repo))

lines = []


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}" + (f" -- {detail}" if detail != "" and not cond else ""))


tmp = tempfile.mkdtemp(prefix="btk_spline_part_")
try:
    import bpy
    import pythontk as ptk
    from pythontk.file_utils.ma_file.ma_rig_reading import MaRigReading

    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport
    from blendertk.rig_utils.rig_graph_extract import RigGraphExtractor

    CHAINS = ("still", "part", "keyed", "dialed", "rootoff", "twisted", "sized")
    LAID = "rootoff"  # Blender's solver takes no chain onto a curve its first bone stands off: a node group lays it
    fixture = os.path.join(ROOT, "pythontk", "tests", "fixtures", "ma_spline_part")
    source = os.path.join(tmp, "spline_part.ma")
    ENDS = {"effector2": "wave_end", "effector6": "tail_end"}  # two a person named: one copies a twin, one a twin's twin
    with gzip.open(fixture + ".ma.gz", "rt", encoding="utf-8", newline="") as packed, open(source, "w", encoding="utf-8", newline="") as plain:
        text = packed.read()
        for was, now in ENDS.items():
            text = text.replace(f'"{was}', f'"{now}')
        plain.write(text)
    with gzip.open(fixture + ".json.gz", "rt", encoding="utf-8") as held:
        truth = {int(frame): nodes for frame, nodes in json.load(held).items()}

    def records(path):
        reading = MaRigReading(ptk.MaTextScene(ptk.MaText.load(path)))
        return {record["target"]["chain"][0].rsplit("/", 1)[-1][: -len("_j0")]: record for record in reading.graph()["records"] if record["op"] == "spline_ik"}

    def curves(path):
        text = ptk.MaText.load(path)
        return sum(node.type.startswith("animCurveT") for node in text.nodes.values())

    said, keyed = records(source), curves(source)
    check("the scene says every chain in part", sorted(said) == sorted(CHAINS) and all("blend" in record["params"] for record in said.values()), {k: v["params"] for k, v in said.items()})
    for trip in ("once", "twice"):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(source)
        bones = {bone.name: (arm, bone.name) for arm in bpy.data.objects if arm.type == "ARMATURE" for bone in arm.pose.bones}
        solvers = [con for arm in bpy.data.objects if arm.type == "ARMATURE" for bone in arm.pose.bones for con in bone.constraints if con.type == "SPLINE_IK"]
        laid = [obj.name for obj in bpy.data.objects for made in obj.modifiers if made.type == "NODES" and made.node_group.name == "Spline Handle"]
        check(f"{trip}: each chain is solved live", len(solvers) == len(CHAINS) - 1 and len(laid) == 1 and LAID in laid[0], (len(solvers), laid))
        off, turned = {}, {}
        for frame, nodes in truth.items():
            bpy.context.scene.frame_set(frame)
            deps = bpy.context.evaluated_depsgraph_get()
            for name, matrix in nodes.items():
                want = (matrix[12] / 100, -matrix[14] / 100, matrix[13] / 100)
                if name.endswith("_ik"):
                    obj = bpy.data.objects.get(name)
                    got = obj.evaluated_get(deps).matrix_world.translation if obj is not None else want
                    if obj is not None:
                        turn = obj.evaluated_get(deps).matrix_world.to_3x3().normalized()
                        axes = [(matrix[4 * i], -matrix[4 * i + 2], matrix[4 * i + 1]) for i in range(3)]
                        turned[name] = ptk.RigVerify.worst((turned.get(name, 0.0), *(abs(turn[row][i] - axes[i][row]) for row in range(3) for i in range(3))))
                else:
                    arm, bone = bones[name]
                    held = arm.evaluated_get(deps)
                    got = held.matrix_world @ held.pose.bones[bone].head
                kind = name.replace("_j", "_ik").split("_ik")[0] + ("_ik" if name.endswith("_ik") else "")
                far = ptk.RigVerify.worst(abs(a - b) for a, b in zip(got, want))
                off[kind] = max(off.get(kind, (0.0,)), (far, frame, name))
        check(f"{trip}: each handle is turned as Maya turns it", all(v < 2e-3 for v in turned.values()), turned)
        for kind, worst in sorted(off.items()):
            check(f"{trip}: {kind} stands where Maya put it", worst[0] < 5e-4, worst)
        source = os.path.join(tmp, f"{trip}.ma")
        MayaBridge().write_transfer(source, params={"RIG_MODE": "rig"})
        again = records(source)
        for name in CHAINS:
            was, now = (held.get(name, {}).get("params", {}) for held in (said, again))
            check(f"{trip}: {name} is said as it was", (now.get("blend") == was["blend"] or isinstance(was["blend"], float) and abs(now.get("blend", 9) - was["blend"]) < 1e-6) and now.get("whole") == was["whole"] and now.get("root_on_curve") == was.get("root_on_curve"), (was, now))
        check(f"{trip}: with the keys it had, and no other", curves(source) == keyed, (keyed, curves(source)))
        text = ptk.MaText.load(source)
        ends = {n.name for n in text.nodes.values() if n.type == "ikEffector" and not n.name.startswith("effector")}
        check(f"{trip}: each effector a person named keeps its name", ends == set(ENDS.values()), ends)
        values, off = ptk.MaEval(text), {}
        for frame, nodes in truth.items():
            values.go(float(frame))
            for name, matrix in nodes.items():
                node = text.find(name)
                if node:
                    got = values.world(node[0])
                    off[name] = max(off.get(name, (0.0,)), (ptk.RigVerify.worst(abs(a - b) for a, b in zip(got[12:15], matrix[12:15])), frame))
        wrong = {name: worst for name, worst in off.items() if worst[0] > 0.02}
        check(f"{trip}: each stands where it did, home", not wrong, wrong)
    # Bug, fixed 2026-12-29: a chain laid by a group hidden in the view alone, or some of the time, was
    # keyed for not standing as it should, its eye never named.
    heard = []
    bpy.ops.wm.read_factory_settings(use_empty=True)
    MayaSceneImport().import_scene(source)
    held = next(held for obj in bpy.data.objects for held in obj.modifiers if held.type == "NODES" and held.node_group.name == "Spline Handle")
    held.show_viewport = False
    with mock.patch.object(MayaBridge().logger, "warning", side_effect=lambda line, *_args, **_more: heard.append(str(line))):
        MayaBridge().write_transfer(source, params={"RIG_MODE": "rig"})
    check("a group hidden in the view alone: its chain alone is keyed", sorted(records(source)) == sorted({*CHAINS} - {LAID}), sorted(records(source)))
    check("and the log says why, by the chain's name", any("Spline Handle" in line and f"{LAID}_j0" in line and "is hidden in the view" in line for line in heard), heard[:6])
    text, off = ptk.MaText.load(source), {}
    values = ptk.MaEval(text)
    for frame, nodes in truth.items():
        values.go(float(frame))
        off[frame] = ptk.RigVerify.worst(abs(a - b) for a, b in zip(values.world(text.find(f"{LAID}_j2")[0])[12:15], nodes[f"{LAID}_j2"][12:15]))
    check("and it stands where a render has it", all(far < 0.02 for far in off.values()), off)
    # Bug, fixed 2026-12-29: one that a driver hides by what another data-block plays was told to be as it is on this frame.
    dial = bpy.data.objects.new("dial", bpy.data.meshes.new("dial"))
    bpy.context.scene.collection.objects.link(dial)
    held.show_viewport = dial.data["on"] = True
    dial.data.keyframe_insert('["on"]', frame=1)
    for eye in ("show_viewport", "show_render"):
        driver = held.driver_add(eye).driver
        driver.type, reads = "SUM", driver.variables.new().targets[0]
        reads.id, reads.data_path = dial, 'data["on"]'
    reads = RigGraphExtractor()
    told = {record["op"] for record in reads.extract()["records"] if f"{LAID}_j0" in json.dumps(record["target"])}
    check("a group that a driver hides by what plays: its chain is no live one, and it says why", told == {"opaque"} and any("by a driver" in line and f"{LAID}_j0" in line for line in reads.notices), (told, reads.notices))
except Exception as e:  # noqa: BLE001 - reported as a failed suite
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

ok = all(line.startswith("OK") for line in lines)
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
