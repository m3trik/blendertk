# coding=utf-8
"""What a Maya joint is drawn as (*Draw Style*), there and back: a joint of the style *None*
arrived as a drawn bone, through the model its rig moves; and a bone hidden in Blender that
holds one that shows arrived in Maya shown.

Maya draws nothing of a joint of that style, picks nothing of it in a view, and shows what it
holds (measured in a window of 2025: ``MGlobal.selectFromScreen``): a hidden pose bone. The
scene is one Maya wrote (``pythontk/tests/fixtures/ma_joint_styles.ma.gz``).

Run: blender -b --factory-startup --python blendertk/tests/test_joint_draw_style.py

Added: 2026-12-30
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


tmp = tempfile.mkdtemp(prefix="btk_joint_styles_")
try:
    import bpy
    import pythontk as ptk

    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport

    BONE, BOX, NONE, JOINT = range(4)

    def land(path):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(path, rig_mode="rig", use_cache=False)

    def send(name):
        """The scene written to a file with no word of the transfer's own in it."""
        path = os.path.join(tmp, name)
        MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
        with open(path, encoding="utf-8") as held:
            kept = [line for line in held if not line.startswith("//@")]
        with open(path, "w", encoding="utf-8", newline="\n") as held:
            held.writelines(kept)
        return path

    def said(path):
        """``{a joint, or a group: (its style, its own switch, what plays that)}`` of a file."""
        text = ptk.MaText.load(path)
        values, out = ptk.MaEval(text), {}
        for node in text.nodes.values():
            if node.type in ("joint", "transform") and node.name.rstrip("0123456789") in GROUPS | CHAINS:
                out[node.name] = int(values.number(node, "drawStyle")) if node.type == "joint" else None, bool(values.number(node, "visibility")), values.source(node, "visibility") is not None
        return out

    def bones():
        return {bone.name: bone for obj in bpy.data.objects if obj.type == "ARMATURE" for bone in obj.pose.bones}

    def drawn():
        """The bones a view draws and picks."""
        return {name for name, bone in bones().items() if not bone.hide}

    GROUPS, CHAINS = {"on", "off"}, {"style", "bare", "held", "dark", "switched", "both", "blink", "drawn", "holds", "bent", "veil"}
    SHOWN = {"style0", "style1", "style3", "blink0", "blink2", "both0", "drawn0", "drawn1"}
    start = path = os.path.join(tmp, "start.ma")
    with gzip.open(os.path.join(ROOT, "pythontk", "tests", "fixtures", "ma_joint_styles.ma.gz"), "rb") as packed, open(path, "wb") as plain:
        plain.write(packed.read())
    sent = said(start)
    check("the file holds each style and switch", len(sent) == 30 and {held[0] for held in sent.values()} == {None, BONE, BOX, NONE, JOINT} and sum(held[2] for held in sent.values()) == 2, sent)
    for trip in ("once", "twice"):
        land(path)
        for frame, off in ((1, set()), (6, {"blink2"}), (9, set())):  # under a joint of the style None, switched off by keys
            bpy.context.scene.frame_set(frame)
            check(f"{trip}: a view draws what Maya's does at {frame}", drawn() & set(sent) == SHOWN - off, sorted(drawn() ^ (SHOWN - off)))
        bpy.context.scene.frame_set(1)
        path = send(f"{trip}.ma")
        back = said(path)
        check(f"{trip}: each style and switch is home", back == sent, {name: (sent[name], back.get(name)) for name in sent if back.get(name) != sent[name]})

    # What a person hides and shows in Blender is so in Maya.
    held = bones()
    held["style3"].hide = held["style0"].hide = True  # the first holds nothing that shows, the second one that does
    held["bare1"].hide = False
    land(send("by_hand.ma"))
    back = said(os.path.join(tmp, "by_hand.ma"))
    want = {**sent, "style3": (JOINT, False, False), "style0": (NONE, True, False), "bare1": (BONE, True, False)}
    check("by hand: Maya draws what was drawn", back == want, {name: (want[name], back.get(name)) for name in want if back.get(name) != want[name]})
    check("by hand: and it is home", drawn() & set(sent) == SHOWN - {"style0", "style3"} | {"bare1"}, sorted(drawn()))

    # A style that plays, by keys and by a control, beside a switch that does; and what Maya keeps locked.
    fixture = os.path.join(ROOT, "pythontk", "tests", "fixtures", "ma_joint_styles_play")
    path = os.path.join(tmp, "play.ma")
    with gzip.open(fixture + ".ma.gz", "rb") as packed, open(path, "wb") as plain:
        plain.write(packed.read())
    with gzip.open(fixture + ".json.gz", "rt", encoding="utf-8") as held:
        maya = json.load(held)

    def there(path, frame):
        """The joints Maya draws of a file: each shown with all it hangs under, in a style."""
        values = ptk.MaEval(ptk.MaText.load(path))
        values.go(float(frame))
        nodes = [node for node in values.scene.nodes.values() if node.type == "joint"]
        shown = lambda node: values.number(node, "visibility", 1.0) and all(shown(values.scene.nodes[uid]) for uid in node.parents)  # noqa: E731
        return sorted(node.name for node in nodes if shown(node) and int(values.number(node, "drawStyle")) != NONE)

    def locked(path):
        text = ptk.MaText.load(path)
        return {name: sorted({plug for plug, held in node.flags.items() if held.get("lock") and not plug.startswith("aim")} | {"aim" for plug, held in node.flags.items() if held.get("lock") and plug == "aim"}) for name in maya["locked"] for node in text.find(name)}

    check("the reading of the file is Maya's", all(there(path, frame) == names for frame, names in maya["frames"].items()), {frame: there(path, frame) for frame in maya["frames"]})
    locks = {name: [plug for plug in plugs if plug[:-1] != "aim"] for name, plugs in maya["locked"].items()}
    for trip in ("played", "played, again"):
        land(path)
        seen = {}
        for frame in maya["frames"]:
            bpy.context.scene.frame_set(int(frame))
            graph = bpy.context.evaluated_depsgraph_get()
            seen[frame] = sorted(bone.name for obj in bpy.data.objects if obj.type == "ARMATURE" for bone in obj.evaluated_get(graph).pose.bones if not bone.hide)
        bpy.context.scene.frame_set(1)
        check(f"{trip}: a view draws what Maya's does", seen == maya["frames"], {frame: (seen[frame], names) for frame, names in maya["frames"].items() if seen[frame] != names})
        path = send(f"{trip.replace(', ', '_')}.ma")
        check(f"{trip}: and Maya again", all(there(path, frame) == names for frame, names in maya["frames"].items()), {frame: there(path, frame) for frame in maya["frames"]})
        text = ptk.MaText.load(path)
        wires = {node.name: sorted(plug for plug in node.sources if plug in ("drawStyle", "visibility")) for node in text.nodes.values() if node.type == "joint" and node.sources}
        want = {"keyed0": ["drawStyle"], "twice0": ["drawStyle", "visibility"], "twice1": ["drawStyle"], "under0": ["visibility"], "under1": ["drawStyle"], "wired0": ["drawStyle"], "still0": ["drawStyle"]}
        check(f"{trip}: by the keys and the wires it has", {name: plugs for name, plugs in wires.items() if plugs} == want, wires)
        check(f"{trip}: a lock is one still", locked(path) == locks, (locked(path), locks))

    # A rig made in Blender.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    rig = bpy.data.objects.new("rig", bpy.data.armatures.new("rig"))
    bpy.context.scene.collection.objects.link(rig)
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode="EDIT")
    above = None
    for at, name in enumerate(("bare0", "bare1", "bare2", "held0", "held1", "style0")):
        bone = rig.data.edit_bones.new(name)
        bone.head, bone.tail, bone.parent = (0, 0, at), (0, 0, at + 1), above
        above = bone
    bpy.ops.object.mode_set(mode="OBJECT")
    for name in ("bare1", "held1", "style0"):
        rig.pose.bones[name].hide = True
    cube = bpy.data.objects.new("cube", bpy.data.meshes.new("cube"))
    cube.data.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
    bpy.context.scene.collection.objects.link(cube)
    cube.parent, cube.parent_type, cube.parent_bone = rig, "BONE", "held1"
    want = {"bare0": BONE, "bare1": NONE, "bare2": BONE, "held0": BONE, "held1": NONE, "style0": BONE}
    for trip in ("made in Blender", "made in Blender, again"):
        path = send("made.ma")
        back = said(path)
        check(f"{trip}: a hidden bone that holds what shows is drawn by no style, any other switched off", back == {name: (style, name != "style0", False) for name, style in want.items()}, back)
        land(path)
        check(f"{trip}: it is home", drawn() == {"bare0", "bare2", "held0"} and not bpy.data.objects["cube"].hide_viewport, drawn())
except Exception as e:  # noqa: BLE001 - the suite reports it
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

ok = all(line.startswith("OK") for line in lines)
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
