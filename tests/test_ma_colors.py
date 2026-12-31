# coding=utf-8
"""The color a control is told by, there and back (``env_utils/ma_file/_colors.py``): Maya's by an index,
an RGB, a group, a layer, keyed and driven; Blender's by a theme, by a bone's own, by an object's; and one
a person changes on the other side.

The scene of Maya's is one it wrote, held to what it draws each control in
(``pythontk/tests/fixtures/ma_colors.ma.gz`` and ``.json.gz``).

Run: blender -b --factory-startup --python blendertk/tests/test_ma_colors.py
"""

import ctypes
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


tmp = tempfile.mkdtemp(prefix="btk_ma_colors_")
try:
    import bpy
    import pythontk as ptk

    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport

    HEAD = '//Maya ASCII 2025 scene\nrequires maya "2025";\ncurrentUnit -l centimeter -a degree -t film;\n'
    LINE = '\tsetAttr -k off ".v";\n\tsetAttr ".cc" -type "nurbsCurve"\n\t\t1 1 0 no 3\n\t\t2 0 1\n\t\t2\n\t\t0 0 0\n\t\t1 0 0\n\t\t;\n'
    COLORED = ("override", "useObjectColor", "objectColor", "wireColor", "drawOverride", "color", "restColor")
    SELECTED, ACTIVE = (80, 200, 255), (140, 255, 255)

    def fresh():
        bpy.ops.wm.read_factory_settings(use_empty=True)

    def land(path):
        fresh()
        said = []
        importer = MayaSceneImport(log_level="WARNING")
        importer.logger.warning = lambda text, *_args, **_words: said.append(str(text))
        importer.import_scene(path, use_cache=False, reduce_keys=False, scene_settings=True)
        return said

    def write(name):
        path, said = os.path.join(tmp, f"{name}.ma"), []
        bridge = MayaBridge()
        bridge.logger.warning = lambda text, *_args, **_words: said.append(str(text))
        bridge.write_transfer(path)
        return path, said

    def text_of(name, text):
        path = os.path.join(tmp, f"{name}.ma")
        with open(path, "w", encoding="utf-8") as held:
            held.write(HEAD + text)
        return path

    def said_of(path, told=lambda value: round(value, 5) if isinstance(value, float) else value):
        """``{a node: what the file sets, or wires, of its color}``, each value as *told*."""
        text, out = ptk.MaText.load(path), {}
        for node in text.nodes.values():
            held = {name: value for name, value in {**node.values, **{name: "wired" for name in node.sources}}.items() if name.startswith(COLORED)}
            if held and node.type in ("transform", "joint", "nurbsCurve", "bezierCurve", "mesh", "locator", "displayLayer"):
                out[node.name] = {name: told(value) for name, value in held.items()}
        return out

    def maya(path, frame=None):
        """How Maya draws a node of *path*, by its name (``ptk.MaColors``, held to Maya in pythontk's tests), 0 to 255."""
        values = ptk.MaEval(ptk.MaText.load(path))
        if frame is not None:
            values.go(frame)
        colors = ptk.MaColors(values)

        def of(name):
            shown = colors.of(colors.text.find(name)[0])
            return None if shown is None else tuple(round(v * 255) for v in shown)

        return of

    def pose(name):
        return next(bone for obj in bpy.data.objects if obj.type == "ARMATURE" for bone in obj.pose.bones if bone.name == name)

    def numbers(color):
        return tuple(round(v * 255) for v in color)

    def blender(name, graph=None):
        """What Blender tells the control *name* by, 0 to 255; ``None`` for a bone of no color."""
        obj = bpy.data.objects.get(name)
        if obj is not None and obj.type != "ARMATURE":
            obj = obj.evaluated_get(graph) if graph is not None else obj
            return numbers(ptk.Color.srgb_from_linear(obj.color[:3]))
        held = pose(name).color
        return None if held.palette == "DEFAULT" else numbers(held.custom.normal) if held.palette == "CUSTOM" else held.palette

    def near(a, b, by=1):
        return a == b or None not in (a, b) and all(abs(x - y) <= by for x, y in zip(a, b))

    def add(name, data=None):
        obj = bpy.data.objects.new(name, data)
        bpy.context.scene.collection.objects.link(obj)
        return obj

    def line(name):
        curve = bpy.data.curves.new(name, "CURVE")
        curve.dimensions = "3D"
        spline = curve.splines.new("POLY")
        spline.points.add(1)
        spline.points[1].co = (1, 0, 0, 1)
        return add(name, curve)

    # ---- Maya's, here ------------------------------------------------------------------------------
    fixture = os.path.join(ROOT, "pythontk", "tests", "fixtures", "ma_colors")
    path = os.path.join(tmp, "colors.ma")
    with gzip.open(fixture + ".ma.gz", "rb") as packed, open(path, "wb") as plain:
        shutil.copyfileobj(packed, plain)
    with gzip.open(fixture + ".json.gz", "rt", encoding="utf-8") as held:
        frames = json.load(held)["frames"]
    PLAIN = (0.0, 0.016, 0.376), (0.541, 0.282, 0.2), (0.0, 0.0, 0.0)  # a curve's, a joint's, a reference's

    def as_drawn(shape, frame="1"):
        """What Maya draws *shape* in at *frame*, as Blender has it: white where it has no color of its own."""
        color = {**frames["1"], **frames[frame]}[shape]
        return (255, 255, 255) if tuple(color) in PLAIN else tuple(round(v * 255) for v in color)

    log = land(path)
    curves = [name[:-5] for name in frames["1"] if name.endswith("Shape") and name not in ("markShape", "otherShape", "hipDrawShape")]
    got = {name: (blender(name), as_drawn(f"{name}Shape")) for name in curves}
    check("each control that is an object has the color Maya draws it in", len(got) > 20 and all(near(*pair) for pair in got.values()), {k: v for k, v in got.items() if not near(*v)})
    bones = {name: blender(name) for name in ("hip", "knee", "foot", "arm", "armEnd")}
    want = {"hip": as_drawn("hipDrawShape"), **{name: as_drawn(name) for name in ("knee", "foot", "arm")}, "armEnd": None}
    check("each that is a bone, on its pose bone, what it holds as Maya has it", all(near(bones[name], want[name]) for name in want), (bones, want))
    held = pose("knee").color.custom
    check("a bone given a color is told selected as any is", (numbers(held.select), numbers(held.active)) == (SELECTED, ACTIVE), (tuple(held.select), tuple(held.active)))
    plays = {}
    for frame in frames:
        bpy.context.scene.frame_set(int(frame))
        graph = bpy.context.evaluated_depsgraph_get()
        plays.update({(name, frame): (blender(name, graph), as_drawn(f"{name}Shape", frame)) for name in ("keyed", "driven", "switched")})
    bpy.context.scene.frame_set(1)
    check("an index that is keyed or driven, and a switch, play", all(near(*pair) for pair in plays.values()), plays)
    check("with no key made of it", not any(o.animation_data and o.animation_data.action for o in bpy.data.objects if o.name in ("keyed", "driven", "switched")))
    check("an RGB that plays is told of", any("warmed" in row and "color" in row for row in log), log)
    check("the viewport is left as it was", all(space.shading.wireframe_color_type == "THEME" for screen in bpy.data.screens for area in screen.areas for space in area.spaces if space.type == "VIEW_3D"))

    was, authored = said_of(path), maya(path)
    home, log = write("home1")
    now = said_of(home)
    kept = {name: {k: v for k, v in was[name].items() if k not in ("drawOverride",) and v not in (0.0, False)} for name in was}
    missing = {name: (held, now.get(name)) for name, held in kept.items() if any(now.get(name, {}).get(k) != v for k, v in held.items())}
    check("what a person set in Maya comes home as they set it", not missing, missing)
    extra = {name: sorted(set(held) - set(was.get(name, ()))) for name, held in now.items() if set(held) - set(was.get(name, ())) - {"drawOverride", "overrideEnabled", "overrideColor"}}
    check("and nothing else is said", not extra, extra)
    of = maya(home)
    drawn = {name: (of(name), authored(name)) for name in frames["1"]}
    check("each is drawn as it was", all(near(*pair) for pair in drawn.values()), {k: v for k, v in drawn.items() if not near(*v)})
    check("nothing is told of a driver of ours", not any("driver" in row for row in log), log)
    land(home)
    again, _log = write("home2")
    check("a second lap says the same", said_of(again) == now, {k: (now.get(k), v) for k, v in said_of(again).items() if now.get(k) != v})
    for frame in ("12", "24"):
        of = maya(again, float(frame))
        drawn = {name: (of(name) or (255,) * 3, as_drawn(name, frame)) for name in ("keyedShape", "drivenShape", "switchedShape")}
        check(f"and plays the same at {frame}", all(near(*pair) for pair in drawn.values()), drawn)

    # ---- a scene that manages its colors another way ---------------------------------------------------
    with open(path, encoding="utf-8") as held:
        whole = held.read()
    head, _own, tail = whole.partition("select -ne :defaultColorMgtGlobals;\n")
    managed, rest = tail.partition("select -ne")[::2]
    RAW = {".vtn": "Raw (sRGB)", ".vn": "Raw", ".wsn": "scene-linear Rec.709-sRGB"}
    for name, change in (("unmanaged", {".cme": None}), ("raw", RAW), ("untoned", {".vtn": "Un-tone-mapped (sRGB)", ".vn": "Un-tone-mapped"})):
        own = "".join(row + "\n" for row in managed.splitlines() if row.strip() and row.split('"')[1] not in change)
        own += "".join(f'\tsetAttr "{plug}" ' + ("no;\n" if value is None else f'-type "string" "{value}";\n') for plug, value in change.items())
        theirs = os.path.join(tmp, f"{name}.ma")
        with open(theirs, "w", encoding="utf-8") as held:
            held.write(head + "select -ne :defaultColorMgtGlobals;\n" + own + "select -ne" + rest)
        land(theirs)
        got = {name: (blender(name), maya(theirs)(f"{name}Shape") or (255,) * 3) for name in ("body", "dark", "inRgb", "warmed")}
        check(f"{name}: an RGB is as that scene shows it", all(near(*pair) for pair in got.values()), got)
        there, _log = write(f"{name}1")
        check(f"{name}: and comes home as every other", said_of(there) == now, {k: (now.get(k), v) for k, v in said_of(there).items() if now.get(k) != v})
        check(f"{name}: with how the scene manages them", ptk.MaFile.clock(there)["color_management"] == ptk.MaFile.clock(theirs)["color_management"] != None, ptk.MaFile.clock(there))  # noqa: E711

    # ---- one shape at several places, and all that plays ----------------------------------------------
    held = os.path.join(ROOT, "pythontk", "tests", "fixtures", "ma_color_places")
    places = os.path.join(tmp, "places.ma")
    with gzip.open(held + ".ma.gz", "rb") as packed, open(places, "wb") as plain:
        shutil.copyfileobj(packed, plain)
    with gzip.open(held + ".json.gz", "rt", encoding="utf-8") as told:
        placed = json.load(told)["frames"]
    ASIDE = (0.47, 0.47, 0.47), (0.0, 0.0, 0.0)  # a template's, a reference's

    def as_placed(frame):
        """``{a node's place: what Maya draws it in at *frame*, as Blender has it}``, where it draws it: of a transform, what its shape is."""
        out = {}
        for way, color in {**placed["1"], **placed[frame]}.items():
            way = way.rpartition("|")[0] if way.endswith("Shape") else way
            out[way] = None if tuple(color) in (*PLAIN, *ASIDE) else tuple(round(v * 255) for v in color)
        if frame == "12":
            del out["|unseen"]  # hidden by the override that says a color
        return out

    def here(way, graph):
        name = way.rpartition("|")[2]
        name = f"{name}.001" if way.startswith("|pairB") else name
        color = blender(name, graph)
        return None if color == (255, 255, 255) else color

    def played_here(but=()):
        out = {}
        for frame in placed:
            bpy.context.scene.frame_set(int(frame))
            graph = bpy.context.evaluated_depsgraph_get()
            out.update({(way, frame): (here(way, graph), color) for way, color in as_placed(frame).items() if way not in but})
        bpy.context.scene.frame_set(1)
        return {k: v for k, v in out.items() if not near(*v)}

    BLACK = "|geo|bone"  # a bone of no color for a while is black then, as its lines are
    log = land(places)
    check("each place of a shape has the color Maya draws it in there, as it plays", not played_here((BLACK,)), played_here((BLACK,)))
    check("only what has colors to play is told of, and nothing here has any left", not any("color" in row for row in log), log)
    check("a joint of no style has its color too, for when it is shown", (blender("col0"), blender("col2"), pose("col0").hide) == ((255, 0, 0), (255, 0, 0), True), (blender("col0"), blender("col2")))

    def played_there(path):
        """``{(a place, a frame): (what Maya draws it in, what it did)}`` where those differ, by the file's own paths."""
        out = {}
        for frame in placed:
            values = ptk.MaEval(ptk.MaText.load(path))
            values.go(float(frame))
            colors = ptk.MaColors(values)
            for way, color in as_placed(frame).items():
                node = colors.text.nodes[colors.text.ways(way)[0][-1]]
                drawn = [colors.text.nodes[uid] for uid in node.children if colors.text.is_a(colors.text.nodes[uid], "shape")] or [node]
                shown = colors.of(drawn[0], [*colors.text.chains(node.id)[0], *([drawn[0].id] if drawn[0] is not node else [])])
                out[way, frame] = (None if shown is None else tuple(round(v * 255) for v in shown), color)
        return {k: v for k, v in out.items() if not near(*v)}

    first, _log = write("places1")
    check("and is drawn so in Maya again", not played_there(first), played_there(first))
    land(first)
    check("here too", not played_here((BLACK,)), played_here((BLACK,)))
    second, _log = write("places2")
    check("and no file says more of a color", said_of(second) == said_of(first), {k: (said_of(first).get(k), v) for k, v in said_of(second).items() if said_of(first).get(k) != v})

    land(places)
    objects = bpy.data.objects
    objects["ring"].color = objects["handPlain"].color = (*ptk.Color.linear_from_srgb((0.9, 0.1, 0.1)), 1.0)
    objects["pairA"]["overrideColor"] = 6
    objects["turn"].data["overrideColor"] = 6  # which its keys say again
    pose("col0")["overrideColor"] = 14
    pose("wristR").color.custom.normal = (0.9, 0.1, 0.1)
    for bone in (bone for obj in objects if obj.type == "ARMATURE" for bone in obj.pose.bones):
        bone.hide = False
    changed, log = write("placed")
    said, of, red = said_of(changed), maya(changed), (230, 26, 26)
    text = ptk.MaText.load(changed)
    under = {node.name: next((text.nodes[uid].name for uid in node.children if text.is_a(text.nodes[uid], "shape")), node.name) for node in text.nodes.values() if node.type in ("transform", "joint")}

    def at(*names):
        colors = ptk.MaColors(ptk.MaEval(text))
        out = []
        for name in names:
            node = text.find(name)[0]
            shape = next((uid for uid in node.children if text.is_a(text.nodes[uid], "shape")), None)
            shown = colors.of(text.nodes[shape or node.id], [*text.chains(node.id)[0], *([shape] if shape else [])])
            out.append(None if shown is None else tuple(round(v * 255) for v in shown))
        return out

    got = at("ring", "ringToo", "hand", "handBlue", "handPlain")
    check("one place given another color here has it there, and no other", all(near(*pair) for pair in zip(got, (red, (255, 255, 0), (255, 0, 0), (26, 77, 230), red))), got)
    check("an index of the others' stays an index", {k: v for k, v in said.get("ringToo", {}).items() if v} == {"overrideEnabled": True, "overrideColor": 17.0} and "ringShape" in said and not said["ringShape"].get("overrideEnabled"), (said.get("ringToo"), said.get("ringShape")))
    check("a property of Maya's changed here is the color of all it says", at("kidLine", "col0", "col1", "col2") == [(0, 0, 255), (0, 255, 0), (0, 255, 0), (0, 255, 0)] and "overrideColorR" not in str((said["pairA"], said["col0"], said.get("col1"), said.get("collarShape"))), (at("kidLine", "col0", "col1", "col2"), said.get("col1")))
    check("a bone's shape is its own", all(near(*pair) for pair in zip(at("wristL", "wristR"), ((255, 0, 0), red))), at("wristL", "wristR"))
    land(changed)
    got = [blender(name) for name in ("ring", "ringToo", "handPlain", "kidLine", "col0", "col1", "wristR")]
    check("and here again", all(near(*pair) for pair in zip(got, (red, (255, 255, 0), red, (0, 0, 255), (0, 255, 0), (0, 255, 0), red))), got)

    land(places)
    objects = bpy.data.objects
    world = objects["kidLine"].matrix_world.copy()
    objects["kidLine"].parent, objects["kidLine"].matrix_world = None, world  # out of the group that colored it
    layer = next(group for group in bpy.data.collections if group.name == "flash")
    bpy.context.scene.collection.objects.link(objects["inFlash"])
    layer.objects.unlink(objects["inFlash"])
    apart, log = write("apart")
    of = maya(apart)
    check("a color whose group or layer is no more over it is its own", (near(of("kidLineShape"), (0, 255, 0)), near(of("inFlashShape"), (0, 0, 255))) == (True, True), (of("kidLineShape"), of("inFlashShape")))
    check("and one a layer played, which plays there no more, is told of", any("inFlash" in row and "color" in row for row in log), log)

    # ---- display layers ------------------------------------------------------------------------------
    held = os.path.join(ROOT, "pythontk", "tests", "fixtures", "ma_color_layers")
    layered = os.path.join(tmp, "layered.ma")
    with gzip.open(held + ".ma.gz", "rb") as packed, open(layered, "wb") as plain:
        shutil.copyfileobj(packed, plain)
    with gzip.open(held + ".json.gz", "rt", encoding="utf-8") as told:
        placed = {way: tuple(round(v * 255) for v in color) for way, color in json.load(told)["frames"]["1"].items() if tuple(color) not in PLAIN}

    def members(path):
        """``{a display layer: the transforms and joints it draws}``, and the rest it says."""
        text = ptk.MaText.load(path)
        layers = [node for node in text.nodes.values() if node.type == "displayLayer" and not node.name.startswith("defaultLayer")]
        return {node.name: sorted(text.nodes[uid].name for uid, plug in node.outs.get("drawInfo", ()) if plug == "drawOverride" and text.is_a(text.nodes[uid], "transform")) for node in layers}

    def layers_here():
        """``{a node's place: (its color, what Maya draws it in)}`` where they differ."""
        drawn = {way.rpartition("|")[0] if way.endswith("Shape") else way: color for way, color in placed.items()}
        got = {way: (blender(way.rpartition("|")[2]), color) for way, color in drawn.items()}
        return {way: pair for way, pair in got.items() if not near(*pair)}

    IN = {"laid": ["partLaid"], "whole": ["both", "bothToo"], "rig": ["knee", "main"], "bones": ["foot"], "stowed": ["spareBox", "spareRing", "spareTip"], "dialed": ["dial"], "blinks": ["blink"], "wide": ["outer"], "near": ["inner"]}
    check("the layers are as the test has them", members(layered) == IN, members(layered))
    path_of = layered
    for lap in (1, 2, 3):
        log = land(path_of)
        check(f"what a layer draws has its color, and no other place of a shape it draws, lap {lap}", not layers_here() and len(placed) > 12, layers_here())
        groups = {group.name: (sorted(bone.name for bone in group.bones), group.is_visible) for obj in bpy.data.objects if obj.type == "ARMATURE" for group in obj.data.collections_all}
        want = {"rig": (["knee"], True), "bones": (["foot"], True), "stowed": (["spareTip"], False), "feet": (["foot", "toe"], True)}
        check(f"its joints are a bone collection, hidden where it is, lap {lap}", {name: groups.get(name) for name in want} == want, groups)
        check(f"one whose switch plays is told of, lap {lap}", any("(blinks)" in row and "visibility" in row for row in log), log)
        path_of, log = write(f"layered{lap}")
        check(f"each layer is home with all it draws, lap {lap}", members(path_of) == IN and not any("stay behind" in row for row in log), (members(path_of), log))
        text = ptk.MaText.load(path_of)
        feet = [sorted(text.nodes[wire.source[-1]].name for wire in text.wires if wire.target[-1] == node.id and node.type == "objectSet") for node in text.nodes.values() if node.name == "feet"]
        check(f"and is no set, lap {lap}", (feet, [node.name for node in text.nodes.values() if node.type == "objectSet" and node.name in IN]) == ([["foot", "toe"]], []), feet)
        values = ptk.MaEval(text)
        off = [(name, frame) for frame in (1, 12, 24) for name in ("stowed", "blinks") if values.go(frame) or not values.number(text.find(name)[0], "visibility")]
        check(f"its switch as it was, and as it plays, lap {lap}", off == [("stowed", 1), ("stowed", 12), ("blinks", 12), ("stowed", 24)], off)
        check(f"and its color, one a control set too, lap {lap}", {name: values.number(text.find(name)[0], "color") for name in ("laid", "bones", "dialed")} == {"laid": 20, "bones": 9, "dialed": 7})
        said = said_of(path_of)
        check(f"and nothing has a color of its own for it, lap {lap}", not [name for name in ("knee", "foot", "toe", "partLaid", "partShape", "bothShape", "innerShape") if said.get(name, {}).get("overrideEnabled")], {name: said.get(name) for name in ("knee", "foot", "toe", "partLaid", "partShape", "bothShape")})

    fresh()
    first = line("one")
    twins = [first, *(add(name, first.data) for name in ("two", "three"))]
    held = add("heldBox", bpy.data.meshes.new("heldBox"))
    held.data.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
    held.parent, line("below").parent = twins[1], twins[1]
    twins[0].color, twins[1].color = (1.0, 0.0, 0.0, 1.0), (0.0, 0.0, 1.0, 1.0)
    linked, _log = write("linked")
    text = ptk.MaText.load(linked)
    got = at("one", "two", "three", "below", "heldBox")
    check("three of one curve, made here, are three colors there, and none of what they hold", (near(got[0], (255, 0, 0), 12), near(got[1], (0, 0, 255), 40), got[2:]) == (True, True, [None] * 3), got)
    for lap in (1, 2):
        land(linked)
        check(f"and here again, lap {lap}", [blender(name) for name in ("one", "two", "three", "below", "heldBox")] == [(255, 0, 0), (0, 0, 255), *[(255,) * 3] * 3], [blender(name) for name in ("one", "two", "three", "below", "heldBox")])
        check(f"of one curve, lap {lap}", len({bpy.data.objects[name].data for name in ("one", "two", "three")}) == 1)
        linked, _log = write(f"linked{lap}")

    # ---- one a person changes here -----------------------------------------------------------------
    land(path)
    objects = bpy.data.objects
    red = tuple(ptk.Color.linear_from_srgb((0.9, 0.1, 0.1)))
    for name in ("leftHand", "onNode", "inRgb", "main", "pair"):
        objects[name].color = (*red, 1.0)
    objects["leftTip"].color = (1.0, 1.0, 1.0, 1.0)
    pose("hip").color.custom.normal, pose("knee").color.palette = (0.9, 0.1, 0.1), "THEME09"
    pose("arm").color.palette = "DEFAULT"
    changed, _log = write("changed")
    of, want = maya(changed), (230, 26, 26)
    drawn = {name: of(name) for name in ("leftHandShape", "onNodeShape", "inRgbShape", "mainShape", "pairShape", "otherShape", "hipDrawShape")}
    check("a color changed here goes home, over a group's, a node's, a layer's", all(near(color, want) for color in drawn.values()), drawn)
    check("one a person made white is white", of("leftTipShape") == (255, 255, 255), of("leftTipShape"))
    check("a joint's, and no other's", (of("knee"), of("foot"), of("arm")) == ((244, 201, 12), authored("foot"), None), (of("knee"), of("foot"), of("arm")))
    check("nor is the group's changed", (of("leftIdleShape"), of("inOffShape")) == (authored("leftIdleShape"), authored("inOffShape")), (of("leftIdleShape"), of("inOffShape")))
    land(changed)
    back = {name: blender(name) for name in ("leftHand", "leftTip", "hip", "knee", "foot", "arm")}
    want = {"leftHand": want, "leftTip": (255,) * 3, "hip": want, "knee": "THEME09", "foot": as_drawn("foot"), "arm": None}
    check("and is here again as it was set", all(near(back[k], v) if not isinstance(v, str) else back[k] == v for k, v in want.items()), (back, want))

    # ---- Blender's, in Maya --------------------------------------------------------------------------
    fresh()
    for name, color in (("tinted", (0.2, 0.5, 0.8, 1.0)), ("plain", (1.0, 1.0, 1.0, 1.0)), ("clear", (0.2, 0.5, 0.8, 0.5)), ("yellow", (1.0, 1.0, 0.0, 1.0)), ("played", (1.0, 0.0, 0.0, 1.0))):
        line(name).color = color
    bpy.data.objects["played"].keyframe_insert("color", frame=1)
    bpy.data.objects["played"].color = (0.0, 0.0, 1.0, 1.0)
    bpy.data.objects["played"].keyframe_insert("color", frame=24)
    crate = bpy.data.meshes.new("crate")
    crate.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
    add("crate", crate).color = (0.9, 0.1, 0.1, 1.0)
    arm = add("arm", bpy.data.armatures.new("arm"))
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="EDIT")
    for at, name in enumerate(("ctl", "bare", "bareEnd", "theme", "rest", "none", "own")):
        bone = arm.data.edit_bones.new(name)
        bone.head, bone.tail = (at, 0, 0), (at, 0, 1)
    arm.data.edit_bones["bareEnd"].parent = arm.data.edit_bones["bare"]
    bpy.ops.object.mode_set(mode="OBJECT")
    for name in ("ctl", "theme", "own"):
        pose(name).custom_shape = bpy.data.objects["plain"]
    for name, others in (("ctl", (SELECTED, ACTIVE)), ("bare", (SELECTED, ACTIVE)), ("own", ((255, 255, 255), (255, 255, 0)))):
        pose(name).color.palette = "CUSTOM"
        held = pose(name).color.custom
        held.normal, held.select, held.active = ([v / 255 for v in color] for color in ((230, 26, 26), *others))
    pose("theme").color.palette, arm.data.bones["rest"].color.palette = "THEME04", "THEME01"
    bpy.context.scene.frame_set(1)

    def held_here():
        out = {name: [round(v, 4) for v in bpy.data.objects[name].color] for name in ("tinted", "plain", "clear", "yellow", "crate")}
        for name in ("ctl", "bare", "bareEnd", "theme", "rest", "none", "own"):
            own, rest = pose(name).color, pose(name).bone.color
            out[name] = (own.palette, *(numbers(c) for c in (own.custom.normal, own.custom.select, own.custom.active) if own.palette == "CUSTOM"), rest.palette)
        return out

    made = held_here()
    path, log = write("made")
    of, said = maya(path), said_of(path)
    text = ptk.MaText.load(path)
    under = {node.name: [text.nodes[uid].name for uid in node.children] for node in text.nodes.values()}
    drawn = {name: of(next(kid for kid in under[name] if kid in said)) for name in ("tinted", "clear", "ctl", "theme", "own")}
    want = {"tinted": (124, 188, 231), "clear": (124, 188, 231), "ctl": (230, 26, 26), "theme": (10, 54, 148), "own": (230, 26, 26)}
    check("a color made here is the shape's override there", all(near(drawn[name], want[name]) for name in want), drawn)
    check("a bone nothing else draws, its joint's own", (near(of("bare"), (230, 26, 26)), of("bareEnd"), of("rest"), of("none")) == (True, None, (154, 0, 0), None), [of(n) for n in ("bare", "bareEnd", "rest", "none")])
    names = {name: sorted(k for k in said.get(name, ()) if k.startswith(("color", "restColor"))) for name in ("tinted", "plain", "clear", "yellow", "crate", "ctl", "bare", "theme", "rest", "none")}
    want = {**{name: [] for name in ("tinted", "plain", "ctl", "bare", "none")}, **{name: ["color"] for name in ("clear", "yellow", "crate")}, "theme": ["colorPalette"], "rest": ["restColorPalette"]}
    check("only what that does not tell rides", names == want, names)
    check("a mesh is as it was", "crateShape" not in said and not any("verride" in k for k in said["crate"]), (said.get("crate"), said.get("crateShape")))
    check("nor is anything said of one with no color", not {"plain", "none", "plainShape", "noneShape", "bareEnd"} & set(said), said)
    check("one that plays here is told of", any("played" in row and "color" in row for row in log), log)
    for lap in (1, 2):
        land(path)
        back = held_here()
        same = {name: (made[name], back[name]) for name in made if made[name] != back[name] and not (isinstance(made[name], list) and all(abs(a - b) <= 2e-4 for a, b in zip(made[name], back[name])))}
        check(f"it is all here again, lap {lap}", not same, same)
        path, _log = write(f"made{lap}")
        check(f"and the file says no more, lap {lap}", {k: sorted(v) for k, v in said_of(path).items()} == {k: sorted(v) for k, v in said.items()}, said_of(path))

    # ---- one a person changes in Maya ---------------------------------------------------------------
    text = ptk.MaText.load(path)
    for name, change in (("theme", {"overrideRGBColors": 0, "overrideColor": 13}), ("tinted", {"overrideRGBColors": 0, "overrideColor": 6}), ("own", {"overrideRGBColors": 0, "overrideColor": 14}), ("ctl", {"overrideEnabled": 0})):
        for shape in (text.nodes[uid] for uid in text.find(name)[0].children if text.is_a(text.nodes[uid], "shape")):
            for attr, value in change.items():
                text.put(shape, attr, value)
    text.write(os.path.join(tmp, "theirs.ma"))
    land(os.path.join(tmp, "theirs.ma"))
    got = {name: blender(name) for name in ("theme", "tinted", "own", "ctl", "rest")}
    check("a color changed in Maya is here", (got["theme"], got["tinted"], got["own"], got["ctl"]) == ((255, 0, 0), (0, 0, 255), (0, 255, 0), None), got)
    check("over what it is told selected by", numbers(pose("own").color.custom.select) == (255, 255, 255), tuple(pose("own").color.custom.select))

    # ---- what rides of it, and what does not ---------------------------------------------------------
    # Maya's settings, and the note of the color, only where Blender's own color would not write them again (2026-12-30).
    alone = os.path.join(tmp, "alone.ma")
    with gzip.open(os.path.join(ROOT, "pythontk", "tests", "fixtures", "ma_color_alone.ma.gz"), "rb") as packed, open(alone, "wb") as plain:
        shutil.copyfileobj(packed, plain)
    CLEAN = ("plain", "held", "both", "hip", "foot")  # an RGB of its own, under a group of none; of all its curves; a joint's own; its curve's
    HELD = {
        "digits": "digits that do not come back", "knee": "of a bone's 8 bits", "under": "a group that colors what it holds", "laid": "a layer that does",
        "wristL": "a curve others share", "wristR": "a curve others share", "onNode": "the transform's own", "numbered": "an index", "keyed": "one that plays",
        "locked": "a lock", "shaded": "another setting of the override", "mixed": "curves of two colors", "white": "white, which is no color here",
    }  # fmt: skip

    def rides(name):
        """What stands on the control *name* of its color in Maya: on it, and on what it is drawn by."""
        obj = bpy.data.objects.get(name)
        if obj is None:
            bone = pose(name)
            held = [bone, *([bone.custom_shape.data] if bone.custom_shape else [])]
        else:
            held = [obj, obj.data]
        return sorted({key.rpartition(".")[2] for one in held if one is not None for key in one.keys() if key.rpartition(".")[2].startswith(("override", "useObject", "objectColor", "wireColor", "maya_color"))})

    def digits_of(path):
        """``said_of`` *path*, to the last digit Maya holds, a flag as a number."""
        single = lambda value: tuple(map(single, value)) if isinstance(value, (tuple, list)) else value if isinstance(value, str) else ctypes.c_float(value).value  # noqa: E731
        return said_of(path, single)

    authored_so = digits_of(alone)
    for lap in (1, 2, 3):
        land(alone)
        if lap == 2:  # each joint is home with a curve of its own, in the color the one had
            del HELD["wristL"], HELD["wristR"]
            CLEAN += ("wristL", "wristR")
        check(f"what Blender's color says again does not ride, lap {lap}", not [name for name in CLEAN if rides(name)], {name: rides(name) for name in CLEAN if rides(name)})
        check(f"what it does not does, noted, lap {lap}", not [name for name in HELD if "maya_color" not in rides(name) or len(rides(name)) < 2], {f"{name} ({why})": rides(name) for name, why in HELD.items() if "maya_color" not in rides(name) or len(rides(name)) < 2})
        check(f"a joint of no color has none, lap {lap}", (blender("toe"), rides("toe")) == (None, []), (blender("toe"), rides("toe")))
        alone, log = write(f"alone{lap}")
        now = digits_of(alone)
        check(f"and the file says each as it did, lap {lap}", now == authored_so, {name: (authored_so.get(name), now.get(name)) for name in {*authored_so, *now} if authored_so.get(name) != now.get(name)})
    for name in ("plain", "both"):
        bpy.data.objects[name].color = (*red, 1.0)
    pose("hip").color.custom.normal, pose("foot").color.palette = (0.1, 0.9, 0.1), "DEFAULT"
    recolored, _log = write("recolored")
    of = maya(recolored)
    got = [of(name) for name in ("plainShape", "bothShape", "bothShape1", "hip", "footDrawShape")]
    check("one changed here goes home as changed", near(got[-1], None) and all(near(*pair) for pair in zip(got[:-1], (*[(230, 26, 26)] * 3, (26, 230, 26)))), got)

    fresh()
    COLORS = {"red": (1, 0, 0), "green": (0, 1, 0), "yellow": (1, 1, 0), "lime": (0.5, 1, 0), "tan": (0.8, 0.1, 0.05), "odd": (0.123456, 0.654321, 0.333333), "dark": (0.01, 0.002, 0.03)}
    for name, color in COLORS.items():
        line(name).color = (*color, 1.0)
    two = line("two")
    two.color = (0.1, 0.2, 0.9, 0.5)  # two lines of one curve, seen through
    spline = two.data.splines.new("POLY")
    spline.points.add(1)
    spline.points[1].co = (0, 1, 0, 1)
    arm = add("arm", bpy.data.armatures.new("arm"))
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="EDIT")
    for at, name in enumerate(("bare", "theme", "ctlL", "ctlR", "rest")):
        bone = arm.data.edit_bones.new(name)
        bone.head, bone.tail = (at, 0, 0), (at, 0, 1)
    bpy.ops.object.mode_set(mode="OBJECT")
    for name, color in (("bare", (0.9, 0.3, 0.1)), ("ctlL", (0.1, 0.3, 0.9)), ("ctlR", (1.0, 0.0, 0.0))):
        pose(name).color.palette, pose(name).color.custom.normal = "CUSTOM", color
    for name in ("ctlL", "ctlR"):
        pose(name).custom_shape = bpy.data.objects["red"]  # one widget of two bones
    pose("theme").color.palette, arm.data.bones["rest"].color.palette = "THEME04", "THEME01"
    CONTROLS = (*COLORS, "two", "bare", "theme", "ctlL", "ctlR", "rest")
    was = {name: blender(name) for name in CONTROLS}
    kept, _log = write("colored")
    said = digits_of(kept)
    for lap in (1, 2, 3):
        land(kept)
        check(f"a control colored here comes back with nothing it had not, lap {lap}", not [name for name in CONTROLS if rides(name)], {name: rides(name) for name in CONTROLS if rides(name)})
        check(f"and in its color, lap {lap}", {name: blender(name) for name in CONTROLS} == was, {name: (was[name], blender(name)) for name in CONTROLS if blender(name) != was[name]})
        kept, _log = write(f"colored{lap}")
        check(f"to the digit, lap {lap}", digits_of(kept) == said, {name: (said.get(name), digits_of(kept).get(name)) for name in said if said.get(name) != digits_of(kept).get(name)})

    # ---- what draws no line ---------------------------------------------------------------------------
    path = text_of(
        "marks",
        'createNode joint -n "hip";\ncreateNode transform -n "aim" -p "hip";\ncreateNode locator -n "aimShape" -p "aim";\n\tsetAttr ".ove" yes;\n\tsetAttr ".ovc" 13;\ncreateNode joint -n "knee" -p "aim";\n\tsetAttr ".t" -type "double3" 1 2 0 ;\n'
        'createNode transform -n "mark";\ncreateNode locator -n "markShape" -p "mark";\n\tsetAttr ".ove" yes;\n\tsetAttr ".ovc" 6;\n',
    )
    land(path)
    check("a locator that is a bone has its color, one that is an Empty has none to have", (blender("aim"), blender("mark")) == ((255, 0, 0), (255, 255, 255)), (blender("aim"), blender("mark")))
    want = {"aimShape": {"overrideEnabled": True, "overrideColor": 13.0}, "markShape": {"overrideEnabled": True, "overrideColor": 6.0}}
    path, _log = write("marks1")
    check("and each goes home with its own", said_of(path) == want, said_of(path))
except Exception as e:  # noqa: BLE001 - the suite reports it
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

ok = all(line.startswith("OK") for line in lines)
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
sys.stdout.flush()
sys.exit(0 if ok else 1)
