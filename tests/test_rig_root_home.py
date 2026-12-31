# coding=utf-8
"""A landed rig whose root a person moved, turned or sized goes home as the live rig it was, under a
group that stands where the root did (``RigRoot``, RIG_GRAPH_SCHEMA 15.82): not one node is keyed that
is not from a root at rest, and landed again it all stands, and is drawn, where it was. Under a root
sized unevenly some of it is keyed (a known issue): there the file holds each node where it was shown.

Run: blender -b --factory-startup --python blendertk/tests/test_rig_root_home.py [-- <scene>...]

A scene is any ``<name>.ma.gz`` of ``pythontk/tests/fixtures``; with none named, :data:`RIGS`.
"""

import gzip
import os
import shutil
import sys
import tempfile
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
for _repo in ("pythontk", "uitk", "blendertk"):
    sys.path.insert(0, os.path.join(ROOT, _repo))
FIXTURES = os.path.join(ROOT, "pythontk", "tests", "fixtures")
#: Each a bug, fixed 2026-12-26 or the day after, that keyed part of a rig or stood it elsewhere once its root was moved.
RIGS = (
    # Paths, under a group and at the top.
    "ma_hung_paths",
    "ma_lost_up",
    # The bank of a path was told for the size its curve had in the root.
    "ma_paths",
    # What a let-go aim leaves its node at was where it aimed on the first frame.
    "ma_shares",
    # So it was for one an empty turns for, which a node that only limits hold was written without.
    "ma_aims_apart",
    "ma_facing",
    # What a scale constraint is off its target by, under an uneven group.
    "ma_sizes",
    "ma_hung_sizes",
    # The clusters of a curve stayed in the world as their curve went along.
    "ma_clusters",
    # A pole, and a matrix put over a node's own, were told in the root and read in the world.
    "ma_driven_pole",
    "ma_ik_axes_held",
    "ma_matrix_nodes",
    # A turned group over groups of uneven sizes, whose joints leaned when they were bound.
    "ma_leaning",
    # Pins that ride skinned meshes came home a hundred times too large.
    "ma_rivets_deformed",
    # An offset, and an uneven or mirrored group, were counted in the world.
    "ma_rivets_under",
    # The empty that stands for a path's place took the root's turn and size.
    "ma_paths_over",
    # One axis copied in the space of a stretched bone: another angle with each size.
    "ma_stretches",
    # Nodes in still frames of their own, those that take nothing of their parent among them.
    "ma_still_frames",
    "ma_framed_controls",
    # The handle of a spline that solves over a turn of a mirrored group: half a turn round, 2026-12-28.
    "ma_hung_splines",
    # Not its root, but the frame it is saved at, the last read here: where a limit holds a turn, 2026-12-28.
    "ma_on_joints",
)
#: What is keyed under such a root alone, a known issue: what hangs in an uneven size that
#: plays, which no one number of a scale constraint is off its target by there.
KNOWN = {
    "ma_hung_sizes": ("ankle", "sized_by_joint", "sized_lets", "sized_live"),
}
#: What a Child Of holds takes no size of its target's: a spline's handle, which nothing reads.
SHORT = {"ma_clusters": ("hose_ik",), "ma_hung_splines": ("ikh_mis",)}
#: Those whose root is sized unevenly too. In the first, a constraint of sizes under a layer was written 37% too large, unsaid.
UNEVEN = ("ma_sizes", "ma_aims_apart", "ma_shares")
FRAMES = (1, 7, 16, 24)
lines = []


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}" + (f" -- {str(detail)[:700]}" if detail != "" and not cond else ""))


tmp = tempfile.mkdtemp(prefix="btk_rig_root_home_")
try:
    import bpy
    import numpy as np
    import pythontk as ptk
    from mathutils import Euler, Matrix

    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport
    from blendertk.node_utils._node_utils import NodeUtils
    from blendertk.rig_utils._rig_root import RigRoot

    def land(path):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(path)

    def shown():
        """The objects of the scene that are its own: no helper, no root."""
        return [obj for obj in bpy.data.objects if obj.users_scene and not obj.get("rig_graph") and not RigRoot.is_root(obj) and not obj.hide_viewport]

    def stands():
        """``{(frame, node): its world matrix}``, by the empty that turns for it where one does, a
        joint's where its bone stands for one (``NodeUtils.joint_frame``). None of a mesh that is
        skinned, nor of a group of nothing else: its bones pose it, wherever it hangs (:func:`drawn`)."""

        def worn(obj):
            if obj.type == "EMPTY" and obj.children:
                return all(map(worn, obj.children))
            return any(held.type == "ARMATURE" and held.object for held in obj.modifiers)

        out, turners = {}, NodeUtils.turners()
        for frame in FRAMES:
            bpy.context.scene.frame_set(frame)
            graph = bpy.context.evaluated_depsgraph_get()
            for obj in shown():
                live = obj.evaluated_get(graph)
                if obj.type != "ARMATURE" and not worn(obj):  # its bones are the nodes
                    out[frame, obj.name] = turners.get(obj, obj).evaluated_get(graph).matrix_world.copy()
                for bone in live.pose.bones if obj.type == "ARMATURE" else ():
                    held = obj.data.bones[bone.name]  # its marks: an evaluated copy has those of when it was made
                    if not held.get("rig_graph"):
                        out[frame, bone.name] = live.matrix_world @ bone.matrix @ NodeUtils.joint_frame(held).inverted()
        return out

    def stated(path):
        """What :func:`stands` gives, of the ``.ma`` *path* by itself."""
        text = ptk.MaText.load(path)
        values, out = ptk.MaEval(text), {}
        upright = Matrix(((0.01, 0, 0, 0), (0, 0, -0.01, 0), (0, 0.01, 0, 0), (0, 0, 0, 1)))  # Y up, in centimeters
        for frame in FRAMES:
            values.go(frame)
            for node in text.nodes.values():
                if text.is_a(node, "transform"):
                    out[frame, node.name] = upright @ Matrix(np.reshape(values.world(node), (4, 4)).T.tolist())
        return out

    def drawn():
        """``{(frame, shape): the points it draws, in the world}``."""
        out = {}
        for frame in FRAMES[::2]:
            bpy.context.scene.frame_set(frame)
            graph = bpy.context.evaluated_depsgraph_get()
            for obj in shown():
                live = obj.evaluated_get(graph) if obj.type in ("MESH", "CURVE") else None
                mesh = None if live is None else live.to_mesh()
                if mesh is None or not mesh.vertices:
                    continue
                points = np.empty(len(mesh.vertices) * 3)
                mesh.vertices.foreach_get("co", points)
                world = np.array(live.matrix_world)
                out[frame, obj.name] = points.reshape(-1, 3) @ world[:3, :3].T + world[:3, 3]
                live.to_mesh_clear()
        return out

    def off(got, meant, apart):
        """``{node: how far off}``, "gone" where it is not there."""
        out = {}
        for key, want in meant.items():
            now = got.get(key)
            far = "gone" if now is None else apart(now, want)
            if far == "gone" or far > 2e-3:
                out[key[1]] = far if far == "gone" else max(out.get(key[1], 0.0), round(far, 4))
        return out

    def posed(now, want):
        """How far apart two poses are, by the scene's reach and their axes' own lengths."""
        axes = [(now.col[i].xyz, want.col[i].xyz) for i in range(3)]
        return max((now.translation - want.translation).length / reach, *((a - b).length / max(b.length, 1e-6) for a, b in axes))

    def spread(now, want):
        """How far the points *now* are from *want*, one to one, else each from the nearest."""
        if len(now) == len(want):
            return float(np.linalg.norm(now - want, axis=1).max()) / reach
        return float(np.linalg.norm(want[:: max(1, len(want) // 200)][:, None] - now[:: max(1, len(now) // 1500)][None], axis=2).min(axis=1).max()) / reach

    def keyed(path):
        """The names of a file's key curves."""
        text = ptk.MaText.load(path)
        return {node.name for node in text.nodes.values() if text.is_a(node, "animCurve")}

    turn = Matrix.Translation((0.03, -0.01, 0.05)) @ Euler((0.4, 0.2, 0.9)).to_matrix().to_4x4()
    named = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else ()
    for rig in named or RIGS:
        plain, first = os.path.join(tmp, f"{rig}.ma"), None
        with gzip.open(os.path.join(FIXTURES, f"{rig}.ma.gz"), "rb") as packed, open(plain, "wb") as plainly:
            shutil.copyfileobj(packed, plainly)
        uneven = (("sized unevenly", turn @ Matrix.Diagonal((1.6, 0.8, 1.2, 1.0))),) if rig in UNEVEN else ()
        for act, by in (("at rest", None), ("moved", turn), ("sized", turn @ Matrix.Scale(1.7, 4)), *uneven):
            land(plain)
            one = next((obj for obj in bpy.data.objects if RigRoot.is_root(obj)), None)
            if one is None:
                check(f"{rig}: it has a root", False)
                break
            if by is not None:
                one.matrix_world = by
            meant, shapes = stands(), drawn()
            reach = max(matrix.translation.length for matrix in meant.values()) or 1.0
            path = os.path.join(tmp, f"{rig}_{act.replace(' ', '_')}.ma")
            MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
            if act == "sized unevenly":
                wrong = off(stated(path), meant, posed)
                check(f"{rig}, its root {act}: the file holds each node where it was shown", not wrong, wrong)
                continue
            keys = keyed(path)
            if by is None:
                first = keys
                continue
            more = sorted(name for name in keys - first if not name.startswith(tuple(f"{node}_" for node in KNOWN.get(rig, ()))))
            check(f"{rig}, its root {act}: no key more goes home than from a root at rest", not more, more)
            land(path)
            meant = {key: held for key, held in meant.items() if act != "sized" or key[1] not in SHORT.get(rig, ())}
            wrong = off(stands(), meant, posed)
            check(f"{rig}, its root {act}: landed again it stands where it stood", not wrong, wrong)
            wrong = off(drawn(), shapes, spread)
            check(f"{rig}, its root {act}: and is drawn there", not wrong, wrong)
except Exception:
    check("raised", False, traceback.format_exc().replace("\n", " | "))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\n".join(lines))
failed = sum(line.startswith("FAIL") for line in lines)
print(f"===RESULT: {'FAIL' if failed or not lines else 'PASS'}=== ({len(lines) - failed}/{len(lines)})")
sys.stdout.flush()
os._exit(1 if failed or not lines else 0)
