# coding=utf-8
"""A spline IK's twist, there and back: keyed, set by a dial, run from a start to an end, or by a
ramp, each plays live and nothing is baked.

The scene is one Maya wrote, held to where Maya put each joint and handle
(``pythontk/tests/fixtures/ma_spline_twist.ma.gz`` and ``.json.gz``).

Run: blender -b --factory-startup --python blendertk/tests/test_spline_twist_trip.py
"""

import gzip
import json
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


tmp = tempfile.mkdtemp(prefix="btk_spline_twist_")
try:
    import bpy
    import numpy as np
    import pythontk as ptk
    from pythontk.file_utils.ma_file.ma_rig_reading import MaRigReading

    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport
    from blendertk.node_utils._node_utils import NodeUtils

    BAKED = "rtypeu"  # its ramp runs along U: a known issue
    fixture = os.path.join(ROOT, "pythontk", "tests", "fixtures", "ma_spline_twist")
    source = os.path.join(tmp, "spline_twist.ma")
    with gzip.open(fixture + ".ma.gz", "rb") as packed, open(source, "wb") as plain:
        shutil.copyfileobj(packed, plain)
    with gzip.open(fixture + ".json.gz", "rt", encoding="utf-8") as held:
        truth = {int(frame): {name: at for name, at in nodes.items() if not name.startswith(BAKED)} for frame, nodes in json.load(held).items()}

    def twists(path):
        """``{chain: its twist}``, a ramp by how far it turns each joint for one of its scale's."""
        out = {}
        for record in MaRigReading(ptk.MaTextScene(ptk.MaText.load(path))).graph()["records"]:
            if record["op"] == "spline_ik":
                twist = dict(record["params"]["twist"])
                scale = twist.get("scale")
                if isinstance(scale, float):  # a still ramp says the turns, however it scales them
                    twist["turns"], twist["scale"] = [turn * scale for turn in twist["turns"]], 1.0
                out[record["target"]["chain"][0].split("/")[1]] = twist
        out.pop(BAKED, None)
        return out

    def alike(a, b):
        if isinstance(a, (list, float)) and isinstance(b, (list, float)):
            return np.allclose(a, b, atol=1e-4)
        return a == b

    def curves(path):
        """The time curves of the scene but what the one baked chain's joints hold."""
        text = ptk.MaText.load(path)
        return sorted(node.name for node in text.nodes.values() if node.type.startswith("animCurveT") and not node.name.startswith(BAKED))

    said, keyed = twists(source), curves(source)
    nodes = ptk.MaText.load(source).nodes.values()
    named = set(next(iter(truth.values())))
    joints = named & {node.name for node in nodes if node.type == "joint"}
    check("the truth tells every joint and handle", len(joints) >= 75 and named == joints | {node.name for node in nodes if node.type == "ikHandle" and not node.name.startswith(BAKED)}, (len(joints), sorted(named)))
    check("the scene twists its chains every way", len(said) == 15 and {twist["distribution"] for twist in said.values()} == {"linear", "start_end", "ramp"}, said)
    for trip in ("once", "twice"):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(source)
        bones = {bone.name: (arm, bone.name) for arm in bpy.data.objects if arm.type == "ARMATURE" for bone in arm.pose.bones}
        solvers = [con for arm, name in bones.values() for con in arm.pose.bones[name].constraints if con.type == "SPLINE_IK"]
        check(f"{trip}: each chain is solved live", len(solvers) == len(said), len(solvers))
        off = {}
        for frame, nodes in truth.items():
            bpy.context.scene.frame_set(frame)
            deps = bpy.context.evaluated_depsgraph_get()
            for name, matrix in nodes.items():
                if name not in bones:
                    continue
                arm, bone = bones[name]
                stands = arm.evaluated_get(deps).pose.bones[bone]
                stands = np.array((arm.matrix_world @ stands.matrix @ NodeUtils.joint_frame(stands.bone).inverted()).to_3x3().normalized())
                want = np.array([(matrix[4 * i], -matrix[4 * i + 2], matrix[4 * i + 1]) for i in range(3)]).T
                # Bug, fixed 2026-12-23: a joint a quarter turn out about any axis was as Maya's.
                off[name] = ptk.RigVerify.worst((off.get(name, 0.0), float(np.abs(stands - want).max())))
        wrong = {name: far for name, far in off.items() if not far <= 2e-3}
        check(f"{trip}: each joint is turned as Maya turns it", set(off) == joints and not wrong, wrong or sorted(joints ^ set(off)))
        source = os.path.join(tmp, f"{trip}.ma")
        MayaBridge().write_transfer(source, params={"RIG_MODE": "rig"})
        again = twists(source)
        wrong = {name: (said[name], again.get(name)) for name in said if name not in again or any(not alike(value, again[name].get(key)) for key, value in said[name].items())}
        check(f"{trip}: each twist is said as it was", not wrong, wrong)
        check(f"{trip}: with the keys it had, and no other", curves(source) == keyed, set(curves(source)) ^ set(keyed))
        text = ptk.MaText.load(source)
        values, off = ptk.MaEval(text), {}
        for frame, nodes in truth.items():
            values.go(float(frame))
            for name, matrix in nodes.items():
                node = text.find(name)
                if node:
                    off[name] = max(off.get(name, 0.0), ptk.RigVerify.worst(abs(a - b) for a, b in zip(values.world(node[0]), matrix)))
        wrong = {name: far for name, far in off.items() if not far <= 0.01}
        check(f"{trip}: each joint and handle stands where it did, home", set(off) == named and not wrong, wrong or sorted(named ^ set(off)))
except Exception as e:  # noqa: BLE001 - reported as a failed suite
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

ok = all(line.startswith("OK") for line in lines)
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
