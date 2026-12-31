# coding=utf-8
"""A Maya file up along Z holds the scene its twin up along Y holds: every node stands where it
does, runs on the same kinds of nodes, and opens in Blender as the same scene.

Scenes made in Maya (most up along Y, one along Z) and one made in Blender (up along Z itself)
are each written both ways up.

Run: blender -b --factory-startup --python blendertk/tests/test_up_axis_trip.py
"""

import gzip
import json
import math
import os
import re
import shutil
import sys
import tempfile
import traceback
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
for _repo in ("pythontk", "uitk", "blendertk"):
    sys.path.insert(0, os.path.join(ROOT, _repo))
FIXTURES = os.path.join(ROOT, "pythontk", "tests", "fixtures")

lines = []


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}" + (f" -- {detail}" if detail != "" and not cond else ""))


tmp = tempfile.mkdtemp(prefix="btk_up_axis_trip_")
try:
    import bpy
    import pythontk as ptk
    from mathutils import Matrix

    from blendertk.anim_utils._anim_utils import AnimUtils
    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport

    baked, inner = [], ptk.RigTransfer.apply.__func__

    def told(cls, *args, **kwargs):
        said = inner(cls, *args, **kwargs)
        baked.extend((said or {}).get("baked") or [])
        return said

    ptk.RigTransfer.apply = classmethod(told)

    def frames():
        first, last = bpy.context.scene.frame_start, bpy.context.scene.frame_end
        return sorted({first, *(first + (last - first) * n // 4 for n in (1, 2, 3)), last})

    def written(name, up):
        """The scene that is open, written up along *up*: its path."""
        path = os.path.join(tmp, f"{name}_{up}.ma")
        MayaBridge().write_transfer(path, params={"RIG_MODE": "rig", "UP_AXIS": up})
        return path

    def filed(path, at, nodes):
        """Where each of *nodes* of the file stands at each frame, up along Z, and how many it
        holds of each kind of node a rig runs on."""
        text = ptk.MaText.load(path)
        values, stood = ptk.MaEval(text), {}
        for frame in at:
            values.go(float(frame))
            for node in text.nodes.values():
                if node.type in ("transform", "joint") and node.name in nodes:
                    x, y, z = values.world(node)[12:15]
                    stood[node.name, frame] = (x, y, z) if path.endswith("_z.ma") else (x, -z, y)
        return stood, Counter(node.type for node in text.nodes.values())

    def holders():
        for obj in bpy.data.objects:
            if obj.get("rig_root"):  # called as its file, and no node of it
                continue
            yield obj.name, obj, None
            for bone in obj.pose.bones if obj.type == "ARMATURE" else ():
                yield f"{obj.name}:{bone.name}", obj, bone

    def rounded(expression):
        """*expression* with its numbers as Blender's own single precision tells them apart. The way
        a half turn's tie goes is the file's own axis', the other way round in its twin."""
        return re.sub(r"\d+\.\d+", lambda number: f"{float(number.group()):.5g}", expression.replace("(-1e-5)", "1e-5"))

    def seen(at):
        """What the open scene is: where everything stands at each frame, the constraints, the
        drivers as they read, and the channels keyed. What stands for a joint's own frame, and what
        is worked out in one, has the file's axes: its place alone is told."""
        stood = {}
        for frame in at:
            bpy.context.scene.frame_set(frame)
            for name, obj, bone in holders():
                if not (obj.type == "ARMATURE" and bone is None):  # its own size is its file's unit
                    world = obj.matrix_world @ bone.matrix if bone else obj.matrix_world.copy()
                    stood[name, frame] = Matrix.Translation(world.translation) if name.endswith((".frame", ".rivet_solve")) else world
        held = Counter((name, c.type) for name, obj, bone in holders() for c in (bone or obj).constraints)
        animated = [obj for obj in bpy.data.objects if obj.animation_data]
        driven = {(o.name, fc.data_path, fc.array_index): rounded(fc.driver.expression) for o in animated for fc in o.animation_data.drivers}
        keys = {(o.name, fc.data_path, fc.array_index): len(fc.keyframe_points) for o in animated for fc in AnimUtils.get_fcurves(o)}
        return stood, held, driven, keys

    def opened(path, at):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        baked.clear()
        MayaSceneImport().import_scene(path)
        return seen(at), sorted(baked)

    def apart(one, other, off):
        """The names whose places part, and by how much."""
        by = {}
        for key, stood in one.items():
            gone = off(stood, other[key]) if key in other else math.inf
            if not gone <= 5e-3:
                by[key[0]] = ptk.RigVerify.worst((by.get(key[0], 0.0), round(gone, 3)))
        return dict(sorted(by.items(), key=lambda row: -row[1])[:6])

    def differ(one, other):
        return {key: (one.get(key), other.get(key)) for key in list({**one, **other}) if one.get(key) != other.get(key)}

    def points(a, b):
        return math.dist(a, b)

    def places(a, b):
        return ptk.RigVerify.worst(abs(p - q) for one, other in zip(a, b) for p, q in zip(one, other))

    #: Maths an up axis is turned by: a network stated in another world holds more of it.
    MATHS = {"multMatrix", "decomposeMatrix", "composeMatrix", "fourByFourMatrix"}

    def both_ways(name, nodes, alike=True, trades="", picks=""):
        """The open scene written both ways up and opened again: each check of the pair. One
        that runs on a network of matrices is not built *alike*: the world the network reads
        and gives is turned about it, by nodes of its own. The drivers of the object *trades*
        read a direction a node holds number by number, one of them the other way round in a
        file up another way: its own numbers, no other rig. The angles of the object *picks* are
        spelled by another rule in each: its target turns in its own order in one file only (a
        root takes in the turn it stands up by), and Maya spells a turn near its target's angles
        only then."""
        at = frames()
        paths = {}
        for up in "yz":
            baked.clear()
            paths[up] = written(name, up)
            check(f"{name}: up along {up.upper()} nothing is baked", not baked, sorted(baked)[:6])
        (stood_y, kinds_y), (stood_z, kinds_z) = (filed(paths[up], at, nodes) for up in "yz")
        off = apart(stood_y, stood_z, points)
        check(f"{name}: every node stands in the file up along Z where it does in its twin", stood_y and not off, off)
        kinds = {k: n for k, n in differ(kinds_y, kinds_z).items() if k not in MATHS}
        check(f"{name}: and runs on the same kinds of nodes", not kinds or not alike, kinds)
        (scene_y, baked_y), (scene_z, baked_z) = (opened(paths[up], at) for up in "yz")
        check(f"{name}: opened again, nothing of either is baked", not baked_y and not baked_z, (baked_y[:6], baked_z[:6]))
        held_z = scene_z[0] if alike else {**scene_y[0], **scene_z[0]}  # a network's own helpers
        off = apart(scene_y[0], held_z, places)
        check(f"{name}: both open as one scene, everything where it stands", not off, off)
        for what, one, other in zip(("constraints", "drivers", "keys"), scene_y[1:], scene_z[1:]) if alike else ():
            off = {key: pair for key, pair in differ(one, other).items() if key[0] != trades or str(pair[0]).lstrip("-") != str(pair[1]).lstrip("-")}
            off = {key: pair for key, pair in off.items() if key[0] != picks or None in pair}
            check(f"{name}: with the same {what}", not off, dict(list(off.items())[:5]))
        return scene_y

    # ---- scenes made in Maya --------------------------------------------------------------------
    # Bug, fixed 2026-12-23: nearly every constraint and IK written up along Z was refused, and
    # keyed in its place (a place, an axis or an up vector told in the scene's own axes was not
    # turned into the file's); a pivot was told in the parent's axes; a network of matrices was
    # wired in the world its scene was built in; and an average whose offsets a turned root spelled
    # a full turn apart went the long way round. A pole vector worked out number by number, in a
    # scene that itself stands up along Z, went home with each on another's axis.
    # Bug, fixed 2026-12-23: whatever rides a mesh was refused where it stands under no parent (a
    # follicle's turned axes were taken for an offset, a constraint's counted twice), and keyed.
    # A network that ends in a blend gave its name to the first node made, and came home by another.
    for fixture in ("ma_z_up_pole", "ma_shares", "ma_offsets", "ma_bound_sizes", "ma_ik_axes", "ma_anim_layers", "ma_matrix_sums", "ma_rivets", "ma_rivets_bones", "ma_rivets_under", "ma_rivets_mixed", "ma_pins", "ma_carried", "ma_matrix_nodes"):
        source = os.path.join(tmp, f"{fixture}.ma")
        with gzip.open(os.path.join(FIXTURES, f"{fixture}.ma.gz"), "rb") as packed, open(source, "wb") as out:
            out.write(packed.read())
        nodes = {node.name for node in ptk.MaText.load(source).nodes.values()}
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(source)
        for name in ("hair_off", "hair_goes") if fixture == "ma_rivets_mixed" else ():  # past its map a follicle is turned as its file's world is
            bpy.data.objects.remove(bpy.data.objects[name])
            bpy.data.objects.remove(bpy.data.objects[f"{name}.rivet_solve"])
        both_ways(fixture, nodes, alike=fixture != "ma_matrix_nodes", trades="hip.pole" if fixture == "ma_z_up_pole" else "", picks="held" if fixture == "ma_anim_layers" else "")
        if fixture == "ma_z_up_pole":
            with gzip.open(os.path.join(FIXTURES, f"{fixture}.json.gz"), "rt", encoding="utf-8") as held:
                truth = {(name, int(frame)): world[12:15] for frame, row in json.load(held).items() for name, world in row.items()}
            stood = filed(os.path.join(tmp, f"{fixture}_z.ma"), sorted({frame for _name, frame in truth}), nodes)[0]
            check(f"{fixture}: up as it was made, it is Maya's own scene", not apart(truth, stood, points), apart(truth, stood, points))

    # ---- one made in Blender --------------------------------------------------------------------
    # Bug, fixed 2026-12-23: a driver that read a root's turn about an axis the up axis change
    # turns onto the other way round (Blender's Y, which is Maya's Z) read radians for degrees.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, 25

    def empty(name, parent=None, location=(0.0, 0.0, 0.0)):
        obj = bpy.data.objects.new(name, None)
        scene.collection.objects.link(obj)
        obj.parent, obj.location = parent, location
        return obj

    dial = empty("dial", None, (0.0, 1.0, 0.5))
    for index, ends in enumerate(((0.0, 0.9), (0.1, 1.2), (-0.3, 0.7))):
        for frame, value in zip((1, 25), ends):
            dial.rotation_euler[index] = value
            dial.keyframe_insert("rotation_euler", index=index, frame=frame)
    for index, axis in enumerate("xyz"):
        for path, by in (("location", "a * 2.0"), ("rotation_euler", "a * 0.5")):
            needle = empty(f"{path[:3]}_{axis}", None, (index + 2.0, 0.0, 0.0))
            driver = needle.driver_add(path, index).driver
            driver.type, driver.expression = "SCRIPTED", by
            read = driver.variables.new()
            read.name, read.targets[0].id, read.targets[0].data_path = "a", dial, f"rotation_euler[{index}]"
    arm = empty("arm", dial, (0.0, 0.0, 2.0))
    held = empty("held", None, (4.0, 0.0, 0.0))
    held.constraints.new("COPY_TRANSFORMS").target = arm
    seer = empty("seer", None, (0.0, -3.0, 1.0))
    aim = seer.constraints.new("DAMPED_TRACK")
    aim.target, aim.track_axis = arm, "TRACK_Y"
    ground = empty("ground", None, (1.0, 1.0, 1.0))
    ground.matrix_world = Matrix.Translation((1.0, 1.0, 1.0)) @ Matrix.Rotation(0.4, 4, "Z")
    limit = ground.constraints.new("LIMIT_DISTANCE")
    limit.target, limit.distance = arm, 1.5
    nodes = {obj.name for obj in scene.objects}
    first = seen(frames())
    home = both_ways("made_in_blender", nodes)
    off = apart(first[0], home[0], places)
    check("made_in_blender: and that scene is the one it was", not off and first[1:] == home[1:], (off, [differ(a, b) for a, b in zip(first[1:], home[1:])]))
except Exception:
    lines.append("FAIL the suite ran -- " + traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\n".join(lines))
failed = sum(1 for line in lines if line.startswith("FAIL"))
print(f"===RESULT: {'FAIL' if failed or not lines else 'PASS'}===")
sys.stdout.flush()
os._exit(1 if failed else 0)
