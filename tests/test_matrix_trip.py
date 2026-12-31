# coding=utf-8
"""A node a matrix places by its offset parent matrix, there and back twice: at the root, under a
moving parent and a joint, each with channels of its own, keyed or still, sent home from the
middle of its motion. The link is stated whole (record 15.48), so nothing of it is measured from
where the node happens to stand.

Bug/Fixed 2026-12-22: the link was measured from the node's place on the frame it was read at. Its
own channels came home as that place, its own keys were taken off, and a link that did not hold
its node at rest at the first frame landed with the wrong channels.

Bug/Fixed 2026-12-22: a joint's axes from its bone's were turned the wrong way in the link read
back, which shows only for a bone that runs along none of its joint's X (a turn that is not its
own inverse: `knee`, under a joint with no child down its X).

Bug/Fixed 2026-12-23: a joint standing at its parent's end, which a matrix swings about that
parent, stayed put where its rig gave way to the keys it plays: its bone was joined to its
parent's again, and a joined bone takes no move of its own.

Run: blender -b --factory-startup --python blendertk/tests/test_matrix_trip.py
"""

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


tmp = tempfile.mkdtemp(prefix="btk_matrix_trip_")
try:
    import bpy
    import pythontk as ptk

    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport
    from blendertk.rig_utils.rig_graph_build import RigGraphBuilder

    FRAMES = (1, 7, 12)
    #: Each placed node: what it hangs under, its kind, and whether it has keys of its own.
    PLACED = {"box": ("group", "transform", True), "kid": ("group", "transform", False), "knee": ("hip", "joint", False), "toe": ("hip", "joint", False), "tag": ("group", "transform", False)}
    LINK = [0.0, 1.0, 0.0, 0.0, -1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, -4.0, 2.0, 1.0, 1.0]  # no rest: a turn and a step
    #: These two have a second constant after what they follow, which no Child Of says: a node tree.
    AFTER = [0.0, 0.0, -1.0, 0.0, 0.0, 1.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 2.0, 0.0, -3.0, 1.0]
    TREES = ("toe", "tag")

    def make(path):
        text = ptk.MaText.new()

        def node(name, above=None, kind="transform", t=(0, 0, 0), r=(0, 0, 0)):
            made = text.make(kind, name, above)
            text.put(made, "t", *t, kind="double3")
            text.put(made, "r", *r, kind="double3")
            return made

        def key(made, channel, *pairs):
            curve = text.make("animCurveTA" if channel[0] == "r" else "animCurveTL", f"{made.name}_{channel}")
            text.run(curve, "ktv[]", [repr(v) for pair in pairs for v in pair], 2)
            text.wire(curve, "o", made, channel)

        lead = node("lead", t=(3, 0, 0), r=(0, 0, 30))
        key(lead, "tx", (1, 3), (12, 25))
        key(lead, "ry", (1, 0), (12, 70))
        group = node("group", t=(0, 5, 0), r=(0, 20, 0))
        key(group, "tz", (1, 0), (12, -14))
        above = {"group": group, "hip": node("hip", kind="joint", t=(0, 9, 0))}
        for name, (under, kind, keyed) in PLACED.items():
            made = node(name, above[under], kind, t=(1, 2, 3), r=(10, 0, 0))
            if keyed:
                key(made, "ty", (1, 2), (7, 6), (12, 2))
            link = text.make("multMatrix", f"{name}_link")
            text.put(link, "i[0]", *LINK, kind="matrix")
            text.wire(lead, "wm", link, "i[1]")
            text.wire(above[under], "wim", link, "i[2]")
            if name in TREES:
                text.put(link, "i[3]", *AFTER, kind="matrix")
            text.wire(link, "o", made, "opm")
        text.write(path)

    def said(path):
        """``({node: its own channels}, {node: its link's constant}, {(node, frame): its world}, keyed)``."""
        text = ptk.MaText.load(path)
        values = ptk.MaEval(text)
        found = {node.name: node for node in text.nodes.values()}
        own, links, places = {}, {}, {}
        for name, (_under, _kind, keyed) in PLACED.items():
            made = found[name]
            own[name] = [round(v, 3) + 0.0 for v in (*values.three(made, "translate"), *values.three(made, "rotate"))]
            fed = values.source(made, "offsetParentMatrix")
            at = [0, 3] if name in TREES else [0]
            links[name] = [round(v, 4) + 0.0 for i in at for v in values.get(fed[0], f"matrixIn[{i}]")] if fed and fed[0].type == "multMatrix" else fed
            if keyed:
                own[name] = values.source(made, "translateY") is not None and own[name][:1] + own[name][2:]
        for frame in FRAMES:
            values.go(frame)
            for name in PLACED:
                places[name, frame] = [round(v, 3) + 0.0 for v in values.world(found[name])]
        return own, links, places

    def apart(was, now):
        return {key: (was[key], now.get(key)) for key in was if ptk.RigVerify.worst(abs(a - b) for a, b in zip(was[key], now[key])) > 2e-3}

    path = os.path.join(tmp, "first.ma")
    make(path)
    own, links, places = said(path)
    check("the scene is the one meant", links == {name: LINK + (AFTER if name in TREES else []) for name in PLACED} and own["kid"][:3] == [1.0, 2.0, 3.0], (own, links))
    for trip in ("first", "second"):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(path)
        off = {}
        for frame in FRAMES:
            bpy.context.scene.frame_set(frame)
            for name in PLACED:
                rig = next((obj for obj in bpy.data.objects if obj.type == "ARMATURE" and name in obj.pose.bones), None)
                here = (rig.matrix_world @ rig.pose.bones[name].head if rig else bpy.data.objects[name].matrix_world.translation) * 100.0
                want = places[name, frame][12:15]
                far = ptk.RigVerify.worst(abs(a - b) for a, b in zip((here[0], here[2], -here[1]), want))
                if far > 2e-3:
                    off[name, frame] = round(far, 4)
        check(f"{trip} trip: each stands in Blender where Maya stands it", off == {}, off)
        kid = bpy.data.objects["kid"]
        check(f"{trip} trip: by channels of its own", ptk.RigVerify.worst(abs(a - b) for a, b in zip(kid.location, (1.0, 2.0, 3.0))) < 1e-4, tuple(kid.location))
        bpy.context.scene.frame_set(7)  # sent home from the middle of its motion
        path = os.path.join(tmp, f"home_{trip}.ma")
        MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
        now = said(path)
        check(f"{trip} trip: its own channels and keys are its own still", all(isinstance(now[0][name], list) for name in own) and apart(own, now[0]) == {}, (own, now[0]))
        check(f"{trip} trip: its link holds the constant it had", all(isinstance(held, list) for held in now[1].values()) and apart(links, now[1]) == {}, now[1])
        check(f"{trip} trip: and it stands where it did", apart(places, now[2]) == {}, apart(places, now[2]))

    text = ptk.MaText.new()
    turner, above = text.make("transform", "turner"), None
    curve = text.make("animCurveTA", "turner_rz")
    text.run(curve, "ktv[]", ["1", "0", "12", "75"], 2)
    text.wire(curve, "o", turner, "rz")
    for name, step in (("top", (0, 0, 0)), ("mid", (3, 0, 0)), ("end", (3, 0, 0))):
        above = text.make("joint", name, above)
        text.put(above, "t", *step, kind="double3")
        if name == "top":
            text.put(above, "jo", 0, 0, 90, kind="double3")
        if name == "mid":
            text.wire(turner, "wm", above, "opm")
    path = os.path.join(tmp, "swung.ma")
    text.write(path)
    values = ptk.MaEval(text)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    build = RigGraphBuilder._build_matrix

    def refused(*_args):
        raise ptk.RigRefusal("a rig that gives way to its keys")

    RigGraphBuilder._build_matrix = refused
    try:
        MayaSceneImport().import_scene(path)
    finally:
        RigGraphBuilder._build_matrix = build
    rig, off = next(obj for obj in bpy.data.objects if obj.type == "ARMATURE"), {}
    for frame in FRAMES:
        values.go(frame)
        bpy.context.scene.frame_set(frame)
        for name in ("mid", "end"):
            here, want = (rig.matrix_world @ rig.pose.bones[name].head) * 100.0, values.world(next(node for node in text.nodes.values() if node.name == name))[12:15]
            far = ptk.RigVerify.worst(abs(a - b) for a, b in zip((here[0], here[2], -here[1]), want))
            if far > 2e-3:
                off[name, frame] = round(far, 4)
    check("a joint its rig's keys move off its parent's end moves", off == {} and rig.animation_data and rig.animation_data.action, off)
except Exception:
    lines.append("FAIL the run -- " + traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\n".join(lines))
failed = sum(line.startswith("FAIL") for line in lines)
print(f"===RESULT: {'FAIL' if failed else 'PASS'}=== ({len(lines) - failed}/{len(lines)})")
sys.stdout.flush()
os._exit(1 if failed else 0)
