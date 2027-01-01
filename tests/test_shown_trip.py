# coding=utf-8
"""What shows and hides a node, there and back (``NodeSwitches``). Of Maya: a shape's own switch
that moves, driven or keyed, on a mesh, on two curves of one node, on a joint's curve, which
hides nothing its node holds; a node's own, which hides all of it, over and under others that
move, that are off for good or off where the scene rests; one that another node reads. In a rig
and in a bake alike. Of Blender: a hide flag, which hides its object alone.

The scene is one Maya wrote, held to what Maya shows at each frame
(``pythontk/tests/fixtures/ma_shown.ma.gz`` and ``.json.gz``).

Run: blender -b --factory-startup --python blendertk/tests/test_shown_trip.py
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


tmp = tempfile.mkdtemp(prefix="btk_shown_")
try:
    import bpy
    import pythontk as ptk

    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport
    from blendertk.rig_utils._rig_utils import RigUtils

    fixture = os.path.join(ROOT, "pythontk", "tests", "fixtures", "ma_shown")
    source = os.path.join(tmp, "shown.ma")
    with gzip.open(fixture + ".ma.gz", "rb") as packed, open(source, "wb") as plain:
        shutil.copyfileobj(packed, plain)
    with gzip.open(fixture + ".json.gz", "rt", encoding="utf-8") as held:
        truth = {int(frame): said for frame, said in json.load(held).items()}

    def shows(name):
        obj = bpy.data.objects.get(name)
        if obj is not None and obj.type != "ARMATURE":
            return int(not obj.hide_render) if obj.hide_render == obj.hide_viewport else "one view alone"
        arm = next((arm for arm in bpy.data.objects if arm.pose and name in arm.pose.bones), None)
        if arm is None:
            return None
        block, path = RigUtils.bone_hide_slot(arm, name)
        return int(not block.path_resolve(path))

    def switched(file):
        """``{a node of *file* whose switch moves: what sets it}``: a rig's own source, or
        the frames it is keyed at."""
        ma = ptk.MaText.load(file)
        said, values = {}, ptk.MaEval(ma)
        for node in ma.nodes.values():
            wire = values.source(node, "visibility") if ma.is_a(node, "dagNode") else None
            if wire is not None:
                keyed = wire[0].type.startswith("animCurve")
                said[node.name] = "keys" if keyed else f"{wire[0].name}.{wire[1]}"
        return said

    sent = switched(source)
    check("the file's switches move, one on two shapes of a node", len(sent) >= 25, sent)
    for mode, home in (("rig", "rig"), ("bake", "bake"), ("rig", "bake")):  # landed so, sent home so
        path = source
        for trip in ("once", "twice"):
            bpy.ops.wm.read_factory_settings(use_empty=True)
            MayaSceneImport().import_scene(path, rig_mode=mode, use_cache=False)
            off = {}
            # A bake leaves a rig's own parts behind: its control, the joints that deform nothing.
            left = {"ctl", "hip"} if mode == "bake" else set()
            gone = {name for name in truth[1] if shows(name) is None}
            # Blender 5.1 reads freed memory, and may close, where a hidden object's mesh is animated itself.
            moved = {mesh.name for mesh in bpy.data.meshes if mesh.animation_data is not None}
            check(f"{mode}, {home}, {trip}: no mesh is animated itself, which an object it hides must not be", not moved, moved)
            check(f"{mode}, {home}, {trip}: every node is there, but those", gone == left - {"ctl"}, gone)
            for frame, said in truth.items():
                bpy.context.scene.frame_set(frame)
                for name, want in said.items():
                    got = shows(name)
                    if got != want and name not in left:
                        off[frame, name] = got, want
            check(f"{mode}, {home}, {trip}: each shows when Maya shows it, and its child is not hidden with it", not off, off)
            path = os.path.join(tmp, f"{mode}_{home}_{trip}.ma")
            MayaBridge().write_transfer(path, params={"RIG_MODE": home})
            back = switched(path)
            if home == "rig":
                check(f"{mode}, {home}, {trip}: the same things set the same switches", back == sent, sorted({*back.items()} ^ {*sent.items()}))
            else:
                check(f"{mode}, {home}, {trip}: the same switches are keyed, and no other", {name: "keys" for name in sent if name.replace("Shape", "") not in left} == back, sorted({*back} ^ {*sent}))

    # A drawing override and a level of detail that hide, still or as they play: Maya's alone, on a node, its shape, a joint.
    held = os.path.join(ROOT, "pythontk", "tests", "fixtures", "ma_shown_otherwise")
    path = os.path.join(tmp, "otherwise.ma")
    with gzip.open(held + ".ma.gz", "rb") as packed, open(path, "wb") as plain:
        shutil.copyfileobj(packed, plain)
    with gzip.open(held + ".json.gz", "rt", encoding="utf-8") as told:
        otherwise = {int(frame): said for frame, said in json.load(told).items()}

    def hidden_there(file):
        """``{(frame, a place): (whether it shows, whether Maya shows it so)}`` where those differ, and what sets those switches."""
        values = ptk.MaEval(ptk.MaText.load(file))
        text, off, wires = values.scene, {}, {}
        for frame, said in otherwise.items():
            values.go(float(frame))
            for way, want in said.items():
                nodes = [text.nodes[uid] for uid in text.ways(way)[0]]
                got = all(values.number(node, "visibility") and values.number(node, "lodVisibility") and (not values.number(node, "overrideEnabled") or values.number(node, "overrideVisibility")) for node in nodes)
                if got != bool(want):
                    off[frame, way] = got, want
        for node in text.nodes.values():
            for plug in ("overrideEnabled", "overrideVisibility", "lodVisibility", "visibility"):
                wire = values.source(node, plug) if text.is_a(node, "dagNode") else None
                if wire is not None:
                    wires[node.name, plug] = "keys" if wire[0].type.startswith("animCurve") else f"{wire[0].name}.{wire[1]}"
        return off, wires, sorted(node.name for node in text.nodes.values() if text.is_a(node, "dagNode") and not values.number(node, "visibility"))

    check("the scene is as Maya shows it", hidden_there(path)[0] == {} and len(hidden_there(path)[1]) == 9, hidden_there(path))
    sent = hidden_there(path)[1]
    for trip in ("once", "twice"):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        importer, log = MayaSceneImport(log_level="WARNING"), []
        importer.logger.warning = lambda text, *_args, **_words: log.append(str(text))
        importer.import_scene(path, rig_mode="rig", use_cache=False)
        said = [row for row in log if "beside *Visibility*" in row]
        check(f"otherwise, {trip}: those that play are told of", len(said) == 1 and said[0].startswith("9 nodes") and "lodVisibility" in said[0] and "overrideVisibility" in said[0], log)
        got = {way: shows(way.rpartition("|")[0].rpartition("|")[2] if way.endswith("Shape") else way.rpartition("|")[2]) for way in otherwise[1]}
        check(f"otherwise, {trip}: each stands as at the frame the file is open at", got == otherwise[1], {way: (got[way], want) for way, want in otherwise[1].items() if got[way] != want})
        path = os.path.join(tmp, f"otherwise_{trip}.ma")
        MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
        off, back, unseen = hidden_there(path)
        check(f"otherwise, {trip}: and shows in Maya when it did, by the same switches", (off, back, unseen) == ({}, sent, []), (off, back, unseen))

    # Blender's own: a flag hides its object and nothing under it, which Maya says of a shape.
    def keyed(obj, *rows):
        for frame, hidden in rows:
            for flag in ("hide_viewport", "hide_render"):
                setattr(obj, flag, hidden)
                obj.keyframe_insert(flag, frame=frame)

    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.scene.frame_start, bpy.context.scene.frame_end = 1, 12
    made = {}
    for name, over in (("P", None), ("P_kid", "P"), ("Q", None), ("Q_kid", "Q"), ("G", None), ("G_own", "G"), ("G_same", "G"), ("D", None), ("D_kid", "D"), ("E", None), ("ctl", None)):
        bpy.ops.mesh.primitive_cube_add(size=1)
        made[name] = bpy.context.object
        made[name].name = name
        made[name].data.name = f"{name}Shape"
        made[name].parent = made.get(over)
    keyed(made["P"], (1, False), (3, True), (6, False))
    made["Q"].hide_viewport = made["Q"].hide_render = True
    for name in ("G", "G_same"):
        keyed(made[name], (1, False), (3, True), (6, False))
    keyed(made["G_own"], (1, False), (3, True), (9, False))
    made["ctl"]["show"] = 1.0
    for frame, on in ((1, 1.0), (4, 0.0), (8, 1.0)):
        made["ctl"]["show"] = on
        made["ctl"].keyframe_insert('["show"]', frame=frame)
    for name, flags in (("D", ("hide_viewport", "hide_render")), ("E", ("hide_viewport",))):  # E: the monitor's alone
        for flag in flags:
            fc = RigUtils._driver_add(made[name], flag)
            RigUtils.add_prop_var(fc, "a", made["ctl"], '["show"]')
            fc.driver.type, fc.driver.expression = "SCRIPTED", "abs(a) < 0.5"

    def seen():
        rows = {}
        for frame in range(1, 13):
            bpy.context.scene.frame_set(frame)
            for name in rows or ("P", "P_kid", "Q", "Q_kid", "G", "G_own", "G_same", "D", "D_kid", "E"):
                rows.setdefault(name, []).append(shows(name))
        return rows

    want, native = seen(), {}
    for trip in ("once", "twice"):
        path = os.path.join(tmp, f"own_{trip}.ma")
        MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
        native[trip] = switched(path)
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(path, rig_mode="rig", use_cache=False)
        got = seen()
        check(f"Blender's own, {trip}: each shows as it did, what hangs under it too", got == want, {name: (got[name], want[name]) for name in want if got[name] != want[name]})
    path = os.path.join(tmp, "own_baked.ma")
    MayaBridge().write_transfer(path, params={"RIG_MODE": "bake"})
    baked = switched(path)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    MayaSceneImport().import_scene(path, rig_mode="rig", use_cache=False)
    got = seen()
    check("Blender's own, baked: a driven flag is keyed as it played", got == want and baked == dict.fromkeys(("PShape", "G", "G_own", "DShape", "E"), "keys"), (baked, {name: (got[name], want[name]) for name in want if got[name] != want[name]}))
    said = {"PShape": "keys", "G": "keys", "G_own": "keys", "DShape": "ctl.show", "E": "ctl.show"}
    check("a flag that hides its object alone is its shape's switch, one that hides all it holds the node's", native == {"once": said, "twice": said}, native)
    check("and lands as it left: keys and drivers on the flags, no property beside them", not any("visibility" in held for obj in bpy.data.objects for held in (obj, obj.data) if held is not None and obj.name != "G_own"), [obj.name for obj in bpy.data.objects if "visibility" in obj or obj.data and "visibility" in obj.data])

    # An armature's flags hide its bones, and nothing else that hangs under it: driven, as
    # still or keyed, they are its root joints' switches. Driven, they were left out. Fixed: 2026-12-22
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, 10
    rig = bpy.data.objects.new("rig", bpy.data.armatures.new("rig"))
    ctl = bpy.data.objects.new("ctl", None)
    box = bpy.data.objects.new("box", bpy.data.meshes.new("box"))
    box.data.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
    for obj in (rig, ctl, box):
        scene.collection.objects.link(obj)
    box.parent = rig
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode="EDIT")
    for name, at in (("r0", 0.0), ("r1", 3.0)):  # two chains: each root is one of what it draws
        root, tip = (rig.data.edit_bones.new(name + end) for end in ("", "_tip"))
        root.head, root.tail, tip.head, tip.tail = (at, 0, 0), (at, 0, 1), (at, 0, 1), (at, 0, 2)
        tip.parent = root
    bpy.ops.object.mode_set(mode="OBJECT")
    for frame, value in ((1, 1.0), (10, 0.0)):
        ctl["show"] = value
        ctl.keyframe_insert('["show"]', frame=frame)
    for flag in ("hide_viewport", "hide_render"):
        driver = RigUtils._driver_add(rig, flag).driver
        read = driver.variables.new()
        read.name, read.targets[0].id, read.targets[0].data_path = "v", ctl, '["show"]'
        driver.expression = "v < 0.5"
    path = os.path.join(tmp, "armature.ma")
    MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
    held = switched(path)
    check("an armature's driven flags are its root joints' switches", sorted(held) == ["r0", "r1"] and "keys" not in held.values(), held)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    MayaSceneImport().import_scene(path, rig_mode="rig", use_cache=False)
    got = {}
    for frame in (1, 10):
        bpy.context.scene.frame_set(frame)
        got[frame] = {name: shows(name) for name in ("r0", "r0_tip", "r1", "box")}
    check("and hide its bones alone, back in Blender too", got == {1: dict.fromkeys(got[1], 1), 10: {"r0": 0, "r0_tip": 0, "r1": 0, "box": 1}}, got)
except Exception as e:  # noqa: BLE001 - the suite reports it
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

ok = all(line.startswith("OK") for line in lines)
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
