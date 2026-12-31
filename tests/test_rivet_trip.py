# coding=utf-8
"""What rides a mesh at a place of its map, as a person finds it in Blender and changes it: one
hidden helper and one hidden host each, its place keyed and driven on the host's modifier, and
what is changed there arrives in Maya. (Where each stands, both ways and twice:
``test_maya_scene_trip.py``.)

The scenes are three Maya wrote (``pythontk/tests/fixtures/ma_rivets.ma.gz``; ``ma_pins.ma.gz``:
what a ``uvPin`` places, a frame a tree of matrices goes on with; ``ma_carried.ma.gz``: what a
``proximityPin`` takes along).

Run: blender -b --factory-startup --python blendertk/tests/test_rivet_trip.py
"""

import gzip
import json
import logging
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

lines = []


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}" + (f" -- {detail}" if detail != "" and not cond else ""))


tmp = tempfile.mkdtemp(prefix="btk_rivet_trip_")
try:
    import bpy
    import numpy as np
    import pythontk as ptk
    from pythontk.file_utils.ma_file.ma_rig_reading import MaRigReading

    from blendertk.anim_utils._anim_utils import AnimUtils
    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport
    from blendertk.node_utils._node_groups import NodeGroup, NodeInputs
    from blendertk.rig_utils._rig_graph_rivets import CARRY, CORNERED, PIN, RIVET
    from blendertk.rig_utils._rig_root import RigRoot
    from blendertk.rig_utils.rig_graph_build import RigGraphBuilder

    UP = np.array([[100.0, 0, 0, 0], [0, 0, 100.0, 0], [0, -100.0, 0, 0], [0, 0, 0, 1]])  # Blender's world as Maya's
    FRAMES = (1, 6, 12, 18, 24)
    baked, heard, inner = [], [], ptk.RigTransfer.apply.__func__

    def told(cls, *args, **kwargs):
        said = inner(cls, *args, **kwargs)
        baked.extend((said or {}).get("baked") or [])
        return said

    ptk.RigTransfer.apply = classmethod(told)

    class Heard(logging.Handler):
        def emit(self, record):
            heard.append(record.getMessage())

    MayaBridge().logger.addHandler(Heard())

    def home(name):
        """The scene that is open as Maya is given it: its text, and its rivets by the node each
        moves, what each says and what it says of the mesh it is on (of the first of several, all
        as ``on``)."""
        out = os.path.join(tmp, f"{name}.ma")
        del baked[:], heard[:]
        MayaBridge().write_transfer(out, params={"RIG_MODE": "rig"})
        text = ptk.MaText.load(out)
        graph = MaRigReading(ptk.MaTextScene(text)).graph()
        return text, {record["target"]["id"].rsplit("/", 1)[-1]: {**record["sources"][0], **record["params"], "on": record["sources"]} for record in graph["records"] if record["op"] == "rivet"}

    def apart(text, names, frames=FRAMES):
        """How far each of *names* plays in *text* from where the open scene has it: ``{name: the most}``."""
        values, off = ptk.MaEval(text), {}
        for frame in frames:
            bpy.context.scene.frame_set(frame)
            values.go(float(frame))
            for name in names:
                stands = bpy.data.objects.get(f"{name}.turn") or bpy.data.objects[name]  # what turns by where it stands itself, beneath it
                here = UP @ np.array(stands.matrix_world)
                there = np.reshape(values.world(text.find(name)[0]), (4, 4)).T
                there[:3, 3] += there[:3, :3] @ values.three(text.find(name)[0], "rotatePivot")  # Blender's origin is Maya's pivot
                off[name] = ptk.RigVerify.worst((off.get(name, 0.0), float(np.abs(here - there).max())))
        return {name: round(by, 4) for name, by in off.items() if not by <= 2e-3}

    # ---- made in Maya: what a person finds -----------------------------------------------------
    asked, look = Counter(), NodeGroup.tree  # how often a scene is searched for each group: a second each, of a long one

    def looked(group):
        asked[group.name] += 1
        return look(group)

    NodeGroup.tree = looked

    def opened(name):
        """The scene *name* Maya wrote, open: its file."""
        source = os.path.join(tmp, f"{name}.ma")
        with gzip.open(os.path.join(ROOT, "pythontk", "tests", "fixtures", f"{name}.ma.gz"), "rb") as packed, open(source, "wb") as plain:
            shutil.copyfileobj(packed, plain)
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(source)
        return source

    source = opened("ma_rivets")
    was = ptk.MaText.load(source)
    rode = {record["target"]["id"].rsplit("/", 1)[-1] for record in MaRigReading(ptk.MaTextScene(was)).graph()["records"] if record["op"] == "rivet"}
    objects = bpy.data.objects

    riders, hosts = ([obj for obj in objects if obj.name.endswith(end)] for end in (".rivet", ".rivet_solve"))
    check("one host for each rivet, and no empty between", len(rode) > 50 and not riders and len(hosts) == len(rode), (len(rode), len(riders), len(hosts)))
    apart_from = [obj.name for obj in hosts if [held.get(RigRoot.HOME) for held in obj.users_collection] != [RigRoot.HELPERS] or not all(obj.lock_location)]
    drawn = [obj.name for obj in hosts if not obj.hide_render]
    check("each is among the rig's helpers, where none is moved by hand, drawn or rendered", not apart_from + drawn, (apart_from[:6], drawn[:6]))
    groups = [tree.name for tree in bpy.data.node_groups if tree.bl_idname == "GeometryNodeTree"]
    check("all by one node group, its parts out of sight and each there once", [name for name in groups if name[0] != "."] == ["Rivet"] and not any(name[-4:-3] == "." for name in groups), groups)
    check("which is looked for once, however many ride by it", asked["Rivet"] == 1, dict(asked))
    held = {name: [(con.type, *(getattr(con, f"mix_{part}", None) for part in ("loc", "rot", "scl"))) for con in objects[name].constraints] for name in rode}
    odd = {name: kinds for name, kinds in held.items() if kinds != [("GEOMETRY_ATTRIBUTE", True, name != "moved_only", False)]}
    check("each stands where its host says by one constraint, its size its own", not odd, odd)
    beneath = {name: [round(v, 6) for v in (*objects[name].location, *objects[name].rotation_euler)] for name in ("aside", "dot0")}
    check("its own place and turn stay beneath that, as in Maya", not any(map(any, beneath.values())), beneath)

    def solve(name):
        """The modifier *name* rides by."""
        return next(held for held in objects[f"{name}.rivet_solve"].modifiers if RIVET.worn(held))

    def by_path(modifier):
        """``{its path: an input's name}`` of what *modifier* is given."""
        inputs = NodeInputs(modifier)
        return {inputs.path(said): said for said in NodeGroup.sockets(modifier.node_group) if said in inputs}

    def curves(name):
        """``{input: its keys}`` of what *name* rides by."""
        modifier = solve(name)
        named = by_path(modifier)
        return {named[fc.data_path]: fc for fc in AnimUtils.get_fcurves([modifier.id_data])}

    def drivers(name):
        modifier = solve(name)
        named = by_path(modifier)
        return {named[fc.data_path]: fc.driver for fc in modifier.id_data.animation_data.drivers}

    def put(name, **said):
        modifier = solve(name)
        for word, value in said.items():
            NodeInputs(modifier)[word.replace("_", " ")] = value
        modifier.id_data.update_tag()

    keyed = {name: {word: [round(v, 5) for key in fc.keyframe_points for v in key.co] for word, fc in curves(name).items()} for name in ("hair3", "rider")}
    want = {"hair3": {"U Value": [1.0, 0.1, 12.0, 0.7, 24.0, 0.9]}, "rider": {"U Value": [1.0, 0.2, 24.0, 0.8], "V Value": [1.0, 0.4, 24.0, 0.6]}}
    check("a keyed place is keyed there, by the names Maya has", keyed == want, keyed)
    driven = {name: [(word, driver.variables[0].targets[0].id.name) for word, driver in drivers(name).items()] for name in ("wired_f", "wired_p")}
    check("a driven one is driven there, by what drives it", driven == {name: [("U Value", "slider")] for name in driven}, driven)

    # ---- changed in Blender --------------------------------------------------------------------
    key = curves("hair3")["U Value"].keyframe_points[1]
    key.co = (15.0, 0.3)
    curves("hair3")["U Value"].update()
    for frame, value in ((1, 0.2), (24, 0.8)):
        put("hair3", V_Value=value)
        objects["hair3.rivet_solve"].keyframe_insert(RIVET.path(solve("hair3"), "V Value"), frame=frame)
    for name in ("wired_f", "wired_p"):
        drivers(name)["U Value"].expression = "u * 0.5 + 0.25"
    put("hair1", V_Value=0.35)
    put("pin1", U_Value=0.15, Offset_Translate=(0.01, 0.02, 0.03), Offset_Rotate=(0.0, 0.0, math.radians(30.0)))
    put("hair2", Flip_Direction=True, Offset_Rotate=(math.radians(90.0), 0.0, 0.0))
    copied = objects["pin2"].copy()  # as Shift D makes one
    copied.name = "twice"
    objects["pin2"].users_collection[0].objects.link(copied)
    bpy.context.view_layer.update()

    text, now = home("changed")
    check("changed: nothing is baked", not baked, sorted(set(baked)))
    check("changed: each is still what it was, the copy one more", set(now) == rode | {"twice"}, sorted(set(now) ^ (rode | {"twice"})))
    told_keys = {way: [round(v, 5) for row in zip(held["times"], held["values"]) for v in row] for way in "uv" for held in [now["hair3"][way]["keys"]]}
    check("changed: its keys arrive", told_keys == {"u": [1.0, 0.1, 15.0, 0.3, 24.0, 0.9], "v": [1.0, 0.2, 24.0, 0.8]}, told_keys)
    offset = {name: {what: [round(v, 4) for v in numbers] for what, numbers in now[name]["offset"].items()} for name in ("pin1", "hair2")}
    said = {"hair1": round(now["hair1"]["v"], 5), "pin1": (round(now["pin1"]["u"], 5), offset["pin1"]), "hair2": (now["hair2"].get("flip"), offset["hair2"])}
    check("changed: so do the numbers, the offsets and the turn", said == {"hair1": 0.35, "pin1": (0.15, {"translate": [1.0, 3.0, -2.0], "rotate": [0.0, 0.0, 30.0]}), "hair2": (True, {"rotate": [90.0, 0.0, 0.0]})}, said)
    off = apart(text, sorted(set(now)))
    check("changed: all stand in Maya where they do in Blender, what drives them too", not off, off)
    here, there = ({node.name for node in held.nodes.values() if node.type in ("transform", "joint") and node.name not in ("front", "persp", "side", "top")} for held in (was, text))
    check("no helper is an object of the scene there", there - here == {"twice"} and not here - there, (sorted(there - here), sorted(here - there)))

    # ---- a map renamed, one removed ------------------------------------------------------------
    objects["patch"].data.uv_layers["second"].name = "renamed"
    lock = objects["lock"].data.uv_layers
    lock.remove(lock["map1"])
    bpy.context.view_layer.update()
    text, now = home("unmapped")
    lost = {"other_map", *(name for name in rode if name.startswith("lock_"))}
    check("a map renamed or gone: what rode by it, and that alone, is a rivet no more", rode - set(now) == lost, sorted(rode - set(now) ^ lost))
    unsaid = [name for name in lost if not any(f"The rivet of {name}" in line and "UV map" in line for line in heard)]
    check("a map renamed or gone: the log says so, by name", not unsaid, (unsaid, heard[:3]))
    off = apart(text, sorted(lost))
    check("a map renamed or gone: it stands in Maya where Blender has it", not off, off)

    # ---- one on several meshes by weight: a row of them ------------------------------------------
    source = opened("ma_rivets_mixed")
    rode = {record["target"]["id"].rsplit("/", 1)[-1] for record in MaRigReading(ptk.MaTextScene(ptk.MaText.load(source))).graph()["records"] if record["op"] == "rivet"}
    objects = bpy.data.objects

    def row(name):
        """The inputs of each mesh the rivet of *name* is on."""
        return [NodeInputs(held) for held in objects[f"{name}.rivet_solve"].modifiers if RIVET.worn(held)]

    check("several: a row of one a mesh on the one host", [len(row(name)) for name in ("both", "three", "off_map")] == [2, 3, 1], [len(row(name)) for name in ("both", "three", "off_map")])
    first, second = row("both")
    first["Weight"], second["Weight"], second["U Value"] = 0.25, 2.0, 0.3
    host = objects["shares.rivet_solve"]
    with bpy.context.temp_override(object=host, active_object=host):
        bpy.ops.object.modifier_copy(modifier=host.modifiers[-1].name)
    third = row("shares")[-1]
    third["Mesh"], third["U Value"], third["V Value"], third["Weight"] = objects["part"], 0.55, 0.6, 0.5
    host = objects["three.rivet_solve"]
    host.modifiers.remove(host.modifiers[0])
    (key,) = [key for name, fc in curves("let_go").items() if name == "Weight" for key in fc.keyframe_points if key.co.x == 24.0]
    key.co.y = 0.0
    curves("let_go")["Weight"].update()
    row("off_map")[0]["Rest Translate"], row("off_map")[0]["Rest Rotate"] = (0.02, -0.01, 0.03), (0.4, 0.0, -0.3)
    row("held_off")[0]["Weight"] = 1.0
    row("hair_off")[0]["U Value"] = 0.5
    stood = sorted(name for name in rode if name in objects)  # one is a bone
    for name in stood:
        objects[f"{name}.rivet_solve"].update_tag()
    text, now = home("several")
    check("several, changed: nothing is baked", not baked and set(now) == rode, (sorted(set(baked)), sorted(rode ^ set(now))))
    said = {name: [round(source.get("weight", 1.0), 5) for source in now[name]["on"]] for name in ("both", "shares", "three", "held_off")}
    check("several, changed: each by the weight it was given", said == {"both": [0.25, 2.0], "shares": [0.7, 0.3, 0.5], "three": [2.0, 0.5], "held_off": [1.0]}, said)
    off = apart(text, [*stood, "faces_plate"])
    check("several, changed: all stand in Maya where they do in Blender, at rest too", not off, off)
    # Its upper face of six corners, in the file's own axes and unit, flat no more: a rivet goes by Maya's
    # cut of it, and Blender turns what faces off it by its own. Then two corners change places: it crosses itself.
    corners = objects["plate"].data.vertices
    corners[6].co.y += 0.1
    for what, lost in (("is not flat", {"faces_plate"}), ("crosses itself", {"hair_plate", "faces_plate"})):
        if what != "is not flat":
            corners[6].co, corners[7].co = corners[7].co.copy(), corners[6].co.copy()
        objects["plate"].update_tag()
        bpy.context.view_layer.update()
        text, now = home("uneven")
        check(f"a face of many corners that {what}: what needs another cut of it, and that alone, is keyed", {path.rsplit("/", 1)[-1] for path in baked} == lost, sorted(set(baked)))
        check(f"a face of many corners that {what}: the log says so, by name", all(any(name in line and ("its own way" in line or "only Maya knows" in line) for line in heard) for name in lost), heard[:6])
        off = apart(text, [*stood, "faces_plate"])
        check(f"a face of many corners that {what}: all stand in Maya where Blender has them", not off, off)

    # ---- some of a row switched off, or its group changed ---------------------------------------
    # Bug, fixed 2026-12-29: one hidden in the view and in a render, which does nothing, was read as at work.
    opened("ma_rivets_mixed")
    objects = bpy.data.objects
    for name, which, shown in (("both", (0,), (False, False)), ("three", (1, 2), (False, False)), ("shares", (0, 1), (False, False)), ("swaps", (0,), (False, True))):
        works = [held for held in objects[f"{name}.rivet_solve"].modifiers if RIVET.worn(held)]
        for at in which:
            works[at].show_viewport, works[at].show_render = shown
        objects[f"{name}.rivet_solve"].update_tag()
    bpy.context.view_layer.update()
    text, now = home("hidden")
    said = {name: [round(source.get("weight", 1.0), 5) for source in now[name]["on"]] if name in now else None for name in ("both", "three", "shares", "swaps")}
    check("hidden: a row goes on without it, there as one of no weight", said == {"both": [1.0, 0.0], "three": [1.0, 0.0, 0.0], "shares": None, "swaps": None}, said)
    check("hidden in the view alone: keyed, and the log says so by name", {path.rsplit("/", 1)[-1] for path in baked} == {"swaps"} and any("rivet of swaps is hidden" in line for line in heard), (sorted(set(baked)), heard[:4]))
    off = apart(text, ["both", "three", "shares"])
    check("hidden: each stands in Maya where Blender has it, one with none at work by its own channels", not off, off)
    # Bugs, fixed 2026-12-29: one hidden beside a modifier that shows was told as changed by hand, one hidden
    # some of the time as switched off or not by the frame it was saved on, and what played the weight of one in a row went unsaid.
    opened("ma_rivets_mixed")
    objects = bpy.data.objects
    works = {name: [held for held in objects[f"{name}.rivet_solve"].modifiers if RIVET.worn(held)] for name in ("hair_goes", "held_off", "both")}
    passes = bpy.data.node_groups.new("pass", "GeometryNodeTree")
    for way in ("INPUT", "OUTPUT"):
        passes.interface.new_socket("Geometry", in_out=way, socket_type="NodeSocketGeometry")
    passes.links.new(passes.nodes.new("NodeGroupInput").outputs[0], passes.nodes.new("NodeGroupOutput").inputs[0])
    objects["hair_goes.rivet_solve"].modifiers.new("beside", "NODES").node_group = passes
    for held in (works["hair_goes"][0], works["both"][1]):
        held.show_viewport = held.show_render = False
    for frame, shown in ((1, True), (5, False), (8, True)):
        for eye in ("show_viewport", "show_render"):
            setattr(works["held_off"][0], eye, shown)
            works["held_off"][0].keyframe_insert(eye, frame=frame)
    weight = NodeInputs(works["both"][1])
    for frame, share in ((1, 0.5), (24, 2.0)):
        weight["Weight"] = share
        objects["both.rivet_solve"].keyframe_insert(weight.path("Weight"), frame=frame)
    for frame in (1, 6):
        bpy.context.scene.frame_set(frame)
        text, now = home(f"eyes{frame}")
        about = {name: [line for line in heard if re.search(rf"\b{name}\b", line)] for name in works}
        check(f"hidden, saved at {frame}: one beside a modifier that shows is switched off, and the log names it", "hair_goes" not in now and any("Rivet" in line and "switches it off" in line for line in about["hair_goes"]) and not any("Geometry Nodes" in line for line in about["hair_goes"]), about["hair_goes"][:4])
        check(f"hidden, saved at {frame}: one hidden some of the time is keyed, and the log says so", {path.rsplit("/", 1)[-1] for path in baked} == {"held_off"} and any("some of the time" in line for line in about["held_off"]), (sorted(set(baked)), about["held_off"][:4]))
        check(f"hidden, saved at {frame}: one of a row is of no weight, and the log says what played that stays", [source.get("weight", 1.0) for source in now["both"]["on"]] == [1.0, 0.0] and any("plays its Weight stays behind" in line for line in about["both"]), (now["both"]["on"], about["both"][:4]))
        off = apart(text, ["hair_goes", "held_off", "both"])
        check(f"hidden, saved at {frame}: each stands in Maya where Blender has it", not off, off)

    # Bug, fixed 2026-12-29: one whose eyes are driven was keyed though they stay on, and one that a driver
    # hides some of the time was told of as if it were keyed so. One whose driver reads what another
    # data-block plays was told to be as it is on this frame, and nothing was said.
    opened("ma_rivets_mixed")
    objects, shape = bpy.data.objects, bpy.data.meshes.new("dial")
    shape.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
    dial = bpy.data.objects.new("dial", shape)
    bpy.context.scene.collection.objects.link(dial)
    for name in ("Basis", "goes", "comes"):
        dial.shape_key_add(name=name)
    for frame, on in ((1, 1.0), (7, 1.0), (8, 0.0), (10, 0.0), (11, 1.0)):  # between the frames a rig is looked at on
        for name, share in (("goes", on), ("comes", 1.0 - on)):
            shape.shape_keys.key_blocks[name].value = share
            shape.shape_keys.key_blocks[name].keyframe_insert("value", frame=frame)
    dial["stays"] = dial["plays"] = 1
    for frame, on in ((1, 1), (5, 0), (8, 1)):
        dial["plays"] = on
        dial.keyframe_insert('["plays"]', frame=frame)
    works = {name: [held for held in objects[f"{name}.rivet_solve"].modifiers if RIVET.worn(held)] for name in ("hair_goes", "held_off", "swaps", "both")}
    key = 'data.shape_keys.key_blocks["{}"].value'.format
    for name, which, by in (("hair_goes", 0, '["stays"]'), ("held_off", 0, '["plays"]'), ("swaps", 0, key("goes")), ("both", 1, key("comes"))):
        for eye in ("show_viewport", "show_render"):
            driver = works[name][which].driver_add(eye).driver
            driver.type, end = "SUM", driver.variables.new().targets[0]
            end.id, end.data_path = dial, by
    bpy.context.scene.frame_set(1)
    text, now = home("driven_eyes")
    about = {name: [line for line in heard if re.search(rf"\b{name}\b", line)] for name in works}
    check("driven eyes: one that is always on is live, one that is not is keyed", "hair_goes" in now and {path.rsplit("/", 1)[-1] for path in baked} == {*works} - {"hair_goes"}, sorted(set(baked)))
    unsaid = {name: about[name][:2] for name in works if name != "hair_goes" and not any("by a driver" in line for line in about[name])}
    check("driven eyes: and the log says by what", not unsaid, unsaid)
    off = apart(text, [*works], (*FRAMES, 9))
    check("driven eyes: each stands in Maya where Blender has it", not off, off)
    # Bug, fixed 2026-12-29: a hidden modifier that is given the attribute's name by a link was taken for one at work.
    from blendertk.rig_utils.rig_graph_extract import RigGraphExtractor

    tree, (host, owner) = bpy.data.node_groups.new("places", "GeometryNodeTree"), (bpy.data.objects.new(name, data) for name, data in (("host", bpy.data.meshes.new("host")), ("owner", None)))
    for way, kind in (("INPUT", "Geometry"), ("INPUT", "String"), ("OUTPUT", "Geometry")):
        tree.interface.new_socket(kind, in_out=way, socket_type=f"NodeSocket{kind}")
    given, gives, store = (tree.nodes.new(kind) for kind in ("NodeGroupInput", "NodeGroupOutput", "GeometryNodeStoreNamedAttribute"))
    for start, end in ((given.outputs[0], store.inputs["Geometry"]), (given.outputs[1], store.inputs["Name"]), (store.outputs[0], gives.inputs[0])):
        tree.links.new(start, end)
    made, con = host.modifiers.new("places", "NODES"), owner.constraints.new("GEOMETRY_ATTRIBUTE")
    made.node_group, con.target, con.attribute_name = tree, host, "frame"
    idle = []
    for shown in (True, False):
        made.show_viewport = made.show_render = shown
        idle.append(RigGraphExtractor._is_idle(owner, con))
    check("hidden, its name for the attribute given by a link: switched off, and at work once shown", idle == [False, True], idle)

    # ---- a face of many corners, cut as Maya cuts it -------------------------------------------
    # Bug, fixed 2026-12-29: a corner on the side of an ear was none it holds, so an L and a notched square were cut otherwise;
    # and past the first blunt corner one beside it was cut before its turn.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    objects = bpy.data.objects
    with gzip.open(os.path.join(ROOT, "pythontk", "tests", "fixtures", "ma_cuts.json.gz"), "rb") as packed:
        cuts = json.loads(packed.read())
    probe, faces = bpy.data.node_groups.new("asks", "GeometryNodeTree"), [*cuts["sides"], *cuts["blunt"], *cuts["faces"][::9]]
    probe.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    probe.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    asks, takes, gives, joins = [], probe.nodes.new("NodeGroupInput"), probe.nodes.new("NodeGroupOutput"), probe.nodes.new("GeometryNodeJoinGeometry")
    for at in range(max(len(face["triangles"]) for face in faces)):
        ask, point = probe.nodes.new("GeometryNodeGroup"), probe.nodes.new("GeometryNodePoints")
        ask.node_tree = CORNERED.tree()
        ask.inputs["UV Map"].default_value, ask.inputs["Corner 2"].default_value, ask.inputs["Corner 3"].default_value = "map1", 1, 2
        probe.links.new(takes.outputs[0], ask.inputs["Mesh"])
        point.inputs["Count"].default_value, stands = 1, point.outputs[0]
        for said, kind, by in (("at", "INT", at), ("held", "BOOLEAN", "Held"), *((f"corner{k}", "INT", f"Corner {k}") for k in (1, 2, 3))):
            store = probe.nodes.new("GeometryNodeStoreNamedAttribute")
            store.data_type, store.domain, store.inputs["Name"].default_value = kind, "POINT", said
            if by == at:
                store.inputs["Value"].default_value = at
            else:
                probe.links.new(ask.outputs[by], store.inputs["Value"])
            probe.links.new(stands, store.inputs["Geometry"])
            stands = store.outputs[0]
        probe.links.new(stands, joins.inputs[0])
        asks.append(ask)
    probe.links.new(joins.outputs[0], gives.inputs[0])
    other, unlike = [], []
    for which, face in enumerate(faces):
        count, want = len(face["points"]), sorted(tuple(sorted(row)) for row in face["triangles"])
        turns = [2.0 * math.pi * (k + 0.35 * math.sin(1.7 * k + 0.4)) / count for k in range(count)]  # a map that lies evenly on none
        places = [(0.5 + 0.45 * math.cos(turn), 0.5 + 0.45 * math.sin(turn)) for turn in turns]
        mesh = bpy.data.meshes.new("cut")
        mesh.from_pydata(face["points"], [], [range(count)])
        mesh.uv_layers.new(name="map1").uv.foreach_set("vector", [number for place in places for number in place])
        obj = objects.new("cut", mesh)
        bpy.context.scene.collection.objects.link(obj)
        for ask, row in zip(asks, want):
            ask.inputs["Place"].default_value = (*(sum(places[k][way] for k in row) / 3.0 for way in (0, 1)), 0.0)
        obj.modifiers.new("asks", "NODES").node_group = probe
        shown = obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).evaluated_geometry()
        said = {name: [held.value for held in shown.pointcloud.attributes[name].data] for name in ("at", "held", "corner1", "corner2", "corner3")}
        got = {at: tuple(sorted(row)) if held else None for at, held, *row in zip(*said.values())}
        if [got[at] for at in range(len(want))] != want:
            other.append((which, count))
        if want != sorted(tuple(sorted(row)) for row in ptk.MaSurface.cut(face["points"]) or ()):
            unlike.append(which)
        bpy.data.objects.remove(obj)
        bpy.data.meshes.remove(mesh)
    check("a face of many corners, one on an ear's side, folded over, in a row: cut as Maya cuts it", len(faces) > 25 and not other, other[:8])
    check("and as the converter does", not unlike, unlike[:8])

    # Bug, fixed 2026-12-30: angles past a half turn that one rests at came home as others that turn it so, where nothing read its turn.
    rested = {}
    for text in (ptk.MaText.load(opened("ma_rests_alone")), home("rests")[0]):
        for node in (node for node in text.nodes.values() if node.type.endswith("Constraint")):
            rested.setdefault(text.nodes[node.parents[0]].name, []).append(node.values.get("restRotate") or (0.0, 0.0, 0.0))
    other = {name: angles for name, angles in rested.items() if len(angles) != 2 or max(abs(float(a) - float(b)) for a, b in zip(*angles)) > 1e-3}
    check("each rests at the angles it did, those past a half turn too", len(rested) == 5 and not other, other)

    opened("ma_rivets_mixed")
    objects = bpy.data.objects
    tree = NodeInputs(next(held for held in objects["both.rivet_solve"].modifiers if RIVET.worn(held))).modifier.node_group
    next(node for node in tree.nodes if node.bl_idname == "ShaderNodeVectorMath").operation = "MINIMUM"
    text, now = home("foreign")
    check("a group a person changed, or an older one: the log says why what it places is keyed", not now and any("placed by Geometry Nodes" in line and "(Rivet)" in line for line in heard), (sorted(now), heard[:4]))

    # ---- a uvPin: the same place on a mesh, as a matrix ----------------------------------------
    def on_mesh(group):
        """The nodes of *group* in the tree of each host: ``{host: [node]}``."""
        trees = {held.id_data.name: held.node_group for obj in objects for held in obj.modifiers if held.type == "NODES"}
        return {name: [node for node in tree.nodes if group.is_node(node)] for name, tree in trees.items()}

    opened("ma_pins")
    objects = bpy.data.objects
    pins = on_mesh(PIN)
    groups = [tree.name for tree in bpy.data.node_groups if PIN.is_one(tree)]
    check("pins: each is a node of its own host's tree, all of one group", groups == ["UV Pin"] and sum(map(len, pins.values())) == 20, (groups, {name: len(held) for name, held in pins.items()}))
    check("pins: which is looked for once", asked["UV Pin"] == 1, dict(asked))
    keeps = {obj.name for obj in objects if obj.type == "MESH" and obj.add_rest_position_attribute}
    check("pins: the meshes they are on keep their points as they rest, and no other", keeps == {"sheet", "sleeve"}, sorted(keeps))

    def pinned(name):
        """``(the host, its modifier, the pin)`` of what the network *name* places."""
        host = next(objects[host] for host, held in pins.items() if held and host.startswith(name))
        return host, next(held for held in host.modifiers if held.type == "NODES"), pins[host.name][0]

    pinned("plain_pin")[2].inputs["V Value"].default_value = 0.9
    pinned("button_pin")[2].inputs["U Value"].default_value = 0.1
    host, modifier, pin = pinned("slides_pin")
    fed = {way: pin.inputs[f"{way} Value"].links[0].from_socket.identifier for way in "UV"}
    by = {way: next(fc.driver for fc in host.animation_data.drivers if fc.data_path == NodeInputs(modifier).path(key)) for way, key in fed.items()}
    check("pins: a driven place is driven there, by what drives it", [driver.variables[0].targets[0].id.name for driver in by.values()] == ["slider"] * 2, by)
    by["U"].expression = f"({by['U'].expression}) * 0.5"
    host.update_tag()
    text, _none = home("pins")
    check("pins, changed: nothing is baked", not baked, sorted(set(baked)))
    names = ["plain", "button", "slides", "ways", "inside", "kid", "whole", "blended"]
    off = apart(text, names)
    check("pins, changed: each stands in Maya where it does in Blender", not off, off)
    said = {name: [round(v, 5) for v in ptk.MaEval(text).get(text.find(f"{name}_pin")[0], "coordinate[0]")] for name in ("plain", "button")}
    check("pins, changed: by the numbers it was given", said == {"plain": [0.3, 0.9], "button": [0.1, 0.3]}, said)
    objects["sheet"].data.uv_layers.remove(objects["sheet"].data.uv_layers["second"])
    bpy.context.view_layer.update()
    text, _none = home("unpinned")
    check("pins, a map gone: what stood by it alone is keyed", set(baked) <= {"/other"} and len([node for node in text.nodes.values() if node.type == "uvPin"]) == 19, (sorted(set(baked)), Counter(node.type for node in text.nodes.values())["uvPin"]))
    check("pins, a map gone: the log says so, by name", any("other" in line and "UV map" in line for line in heard), heard[:4])
    off = apart(text, ["other", *names])
    check("pins, a map gone: all stand in Maya where Blender has them", not off, off)

    # ---- a proximityPin: a thing the mesh takes along -------------------------------------------
    opened("ma_carried")
    objects = bpy.data.objects
    pins = on_mesh(CARRY)
    groups = [tree.name for tree in bpy.data.node_groups if CARRY.is_one(tree) or PIN.is_one(tree)]
    check("carried: each is a node of its own host's tree, all of one group", groups == ["Proximity Pin"] and sum(map(len, pins.values())) == 14, (groups, {name: len(held) for name, held in pins.items()}))
    check("carried: which is looked for once", asked["Proximity Pin"] == 1, dict(asked))
    objects["badge_input"].location.x += 0.013
    objects["bead_input"].rotation_euler.z += 0.6
    pinned("patch_pin")[2].inputs["Coordinate Mode"].default_value = 1
    pinned("patch_pin")[0].update_tag()
    bpy.context.view_layer.update()
    text, _none = home("carried")
    check("carried, changed: nothing is baked", not baked, sorted(set(baked)))
    check("carried, changed: each is one Maya can be given", Counter(node.type for node in text.nodes.values())["proximityPin"] == 14, Counter(node.type for node in text.nodes.values()))
    off = apart(text, ["badge", "patch", "fringe", "bead", "strap", "tab", "cone", "numbered", "slides", "one", "other", "inside", "told", "kid"])
    check("carried, changed: each stands in Maya where it does in Blender", not off, off)
    said = {name: ptk.MaEval(text).number(text.find(f"{name}_pin")[0], "coordMode") for name in ("badge", "patch", "strap")}
    check("carried, changed: by the mode it was given", said == {"badge": 0, "patch": 1, "strap": 1}, said)

    # ---- one that would read itself ------------------------------------------------------------
    # Bugs, fixed 2026-12-23: a mesh was taken to wait for every bone of the armature that bends it,
    # though Blender waits for those it has a group of, so what no loop held was refused as one; and
    # a loop took down with it what only rides the mesh, for its skin was said to be part of it.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    data = bpy.data.armatures.new("rig")
    rig = bpy.data.objects.new("rig", data)
    scene.collection.objects.link(rig)
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode="EDIT")
    for name, above, foot in (("base", None, 0.0), ("bend", "base", 1.0), ("ride", "base", 0.0), ("tip", "ride", 1.0), ("free", "base", 0.0)):
        bone = data.edit_bones.new(name)
        bone.head, bone.tail = (0.0, 0.0, foot), (0.0, 0.0, foot + 1.0)
        bone.parent = data.edit_bones[above] if above else None
    bpy.ops.object.mode_set(mode="OBJECT")
    sheet = bpy.data.meshes.new("sheet")
    sheet.from_pydata([(-1, 0, 0), (1, 0, 0), (1, 0, 2), (-1, 0, 2)], [], [(0, 1, 2, 3)])
    layer = sheet.uv_layers.new(name="map1")
    for corner, place in enumerate(((0, 0), (1, 0), (1, 1), (0, 1))):
        layer.data[corner].uv = place
    skin = bpy.data.objects.new("sheet", sheet)
    scene.collection.objects.link(skin)
    for name, points in (("base", (0, 1)), ("bend", (2,)), ("tip", (3,))):
        skin.vertex_groups.new(name=name).add(points, 1.0, "REPLACE")
    skin.modifiers.new("Armature", "ARMATURE").object = rig
    mark = bpy.data.objects.new("mark", None)
    scene.collection.objects.link(mark)
    bpy.context.view_layer.update()

    IDS = {"base": "/rig/base", "bend": "/rig/base/bend", "ride": "/rig/base/ride", "tip": "/rig/base/ride/tip", "free": "/rig/base/free", "sheet": "/sheet", "mark": "/mark"}

    def rides(name):
        return {
            "id": f"r_{name}", "shape": "transform", "op": "rivet", "target": {"id": IDS[name], "channels": ["translate", "rotate"]},
            "sources": [{"id": "/sheet", "role": "surface", "u": 0.75, "v": 0.75}], "params": {"kind": "constraint"},
        }  # fmt: skip

    binding = {
        "id": "r_skin", "shape": "points", "op": "skin", "target": {"id": "/sheet"},
        "sources": [{"id": IDS[name], "role": "influence"} for name in ("base", "bend", "tip")], "params": {"method": "classicLinear"},
    }  # fmt: skip
    graph = {
        "version": 1, "source": {"app": "maya", "linear_unit": "m", "up_axis": "z", "census": {}},
        "policy": {"fallback": "bake", "verify": {"tolerance": 0.1, "frames": [1]}},
        "nodes": [{"id": "/rig"}, *({"id": i} for i in IDS.values())], "records": [binding, *map(rides, ("ride", "free", "mark"))],
    }  # fmt: skip
    made = RigGraphBuilder().build(graph, [rig, skin, mark])
    why = {entry["record"]: str(entry["detail"]) for entry in made["report"] if entry["severity"] == "error"}
    check("a bone whose child bends the mesh it rides is refused as a loop, by its name", made["baked"] == [IDS["ride"]] and "rig:ride" in why.get("r_ride", "") and "sheet" in why["r_ride"], (made["baked"], why))
    check("and is held by nothing", not rig.pose.bones["ride"].constraints and not bpy.data.objects.get("ride.rivet"), [con.type for con in rig.pose.bones["ride"].constraints])
    check("what else rides that mesh does, a bone that does not bend it too", set(made["built"]) == {"r_skin", "r_free", "r_mark"}, made["built"])
    off = []
    for turn in (0.0, 0.7, -0.4, 0.7):
        rig.pose.bones["bend"].rotation_mode = "XYZ"
        rig.pose.bones["bend"].rotation_euler.x = turn
        bpy.context.view_layer.update()
        seen = bpy.context.evaluated_depsgraph_get()
        mesh = skin.evaluated_get(seen).data
        at = rig.matrix_world @ rig.evaluated_get(seen).pose.bones["free"].head
        p = [vertex.co for vertex in mesh.vertices]
        near = min((there - at).length for there in (p[2] * 0.75 + p[0] * 0.25, p[2] * 0.5 + p[1] * 0.25 + p[3] * 0.25))  # as the face is parted
        off.append((round(near, 6), round((at - mark.evaluated_get(seen).matrix_world.translation).length, 6)))
    check("that bone stands on the mesh as it is bent now, never a step late", ptk.RigVerify.worst(by for row in off for by in row) < 1e-5, off)

    # The same of a pin, and what it leaves when it is taken back.
    pins = [
        {
            "id": f"p_{name}", "shape": "transform", "op": "matrix", "target": {"id": IDS[name], "channels": ["offset_parent"]},
            "sources": [{"id": "/sheet", "role": "a"}, *([{"id": "/rig/base", "role": "b"}] if name != "mark" else [])],
            "params": {"expr": "pin(a, 0.75, 0.75) * a" + (" * inverse(b)" if name != "mark" else "")},
        }
        for name in ("ride", "free", "mark")
    ]  # fmt: skip
    builder = RigGraphBuilder()
    bpy.data.objects.remove(mark)
    for bone in rig.pose.bones:
        for con in list(bone.constraints):
            bone.constraints.remove(con)
    mark = bpy.data.objects.new("mark", None)
    scene.collection.objects.link(mark)
    bpy.context.view_layer.update()
    made = builder.build({**graph, "records": [binding, *pins]}, [rig, skin, mark])
    why = {entry["record"]: str(entry["detail"]) for entry in made["report"] if entry["severity"] == "error"}
    check("a pin that moves such a bone is refused so too, the others not", set(made["built"]) == {"r_skin", "p_free", "p_mark"} and "rig:ride" in why.get("p_ride", ""), (made["built"], why))
    kept = [skin.add_rest_position_attribute]
    for record in ("p_free", "p_mark"):
        builder.remove(record)
        kept.append(skin.add_rest_position_attribute)
    left = [tree.name for tree in bpy.data.node_groups if PIN.is_one(tree) or tree.name.startswith(".Pin")]
    check("the mesh keeps its rest for as long as a pin is on it", kept == [True, True, False] and not left, (kept, left))

    # ---- faces of a millimeter, far from their mesh's origin -----------------------------------
    # Bug, fixed 2026-12-23: a place counted as on a face by a share of the face, less than Blender's
    # single precision tells apart there, so no face had it and what was carried flew off.
    from mathutils import Matrix

    many, step = 20, 0.001
    fine = bpy.data.meshes.new("fine")
    rows = [(1.1 + i * step, 0.7 + j * step, 1.6 + 0.004 * math.sin(i * 0.7) * math.cos(j * 0.5)) for j in range(many + 1) for i in range(many + 1)]
    fine.from_pydata(rows, [], [(k, k + 1, k + many + 2, k + many + 1) for k in range(many * (many + 1)) if (k + 1) % (many + 1)])
    marks = [bpy.data.objects.new(f"held{k}", None) for k in range(8)]
    for obj in (bpy.data.objects.new("fine", fine), *marks):
        scene.collection.objects.link(obj)
    bpy.context.view_layer.update()
    at = {mark: Matrix.Translation((1.1037 + 0.0017 * k, 0.7123 + 0.0007 * k, 1.603)) @ Matrix.Rotation(0.3 * k, 4, (1, 2, 3)) for k, mark in enumerate(marks)}
    held = [
        {
            "id": f"c_{mark.name}", "shape": "transform", "op": "matrix", "target": {"id": f"/{mark.name}", "channels": ["offset_parent"]},
            "sources": [{"id": "/fine", "role": "a"}], "params": {"expr": "carry(k0, a) * a", "constants": [[v for row in at[mark].transposed() for v in row]]},
        }
        for mark in marks
    ]  # fmt: skip
    made = RigGraphBuilder().build({**graph, "nodes": [{"id": "/fine"}, *({"id": f"/{mark.name}"} for mark in marks)], "records": held}, [bpy.data.objects["fine"], *marks])
    bpy.data.objects["fine"].shape_key_add(name="Basis")
    lifted = bpy.data.objects["fine"].shape_key_add(name="lifted")
    for k in range(11 * (many + 1), len(rows)):  # the half all of them are over
        lifted.data[k].co.z += 0.01
    lifted.value = 1.0
    bpy.context.view_layer.update()
    want = {mark: Matrix.Translation((0.0, 0.0, 0.01)) @ held for mark, held in at.items()}
    off = {mark.name: round(ptk.RigVerify.worst(abs(a - b) for one, other in zip(mark.matrix_world, want[mark]) for a, b in zip(one, other)), 6) for mark in marks}
    check("a mesh of small faces far from its origin takes along what is over them", len(made["built"]) == 8 and ptk.RigVerify.worst(off.values()) < 1e-4, off)

    # ---- under a mirrored group, and each input of the groups ----------------------------------
    from blendertk.rig_utils._rig_graph_paths import MOTION_PATH
    from blendertk.rig_utils.rig_graph_extract import RigGraphExtractor

    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene, sheets = bpy.context.scene, []
    scene.frame_start, scene.frame_end = FRAMES[0], FRAMES[-1]
    for name in ("sheet", "other_sheet"):
        data = bpy.data.meshes.new(name)
        data.from_pydata([(-1, 0, 0), (1, 0, 0.3), (1, 0.4, 2), (-1, 0, 2)], [], [(0, 1, 2, 3)])
        for uv in ("map1", "map2"):
            layer = data.uv_layers.new(name=uv)
            for corner, place in enumerate(((0, 0), (1, 0), (1, 1), (0, 1))):
                layer.data[corner].uv = place
        sheets.append(bpy.data.objects.new(name, data))
    ways = []
    for name in ("way", "other_way"):
        data = bpy.data.curves.new(name, "CURVE")
        data.dimensions = "3D"
        line = data.splines.new("NURBS")
        line.points.add(4)
        line.order_u, line.use_endpoint_u = 4, True
        for k, point in enumerate(line.points):
            point.co = (k, k % 2, 0.3 * k, 1)
        ways.append(bpy.data.objects.new(name, data))
    plain = [bpy.data.objects.new(name, None) for name in ("mirror", "rider", "flipped", "runner", "up", "other_up")]
    for obj in (*sheets, *ways, *plain):
        scene.collection.objects.link(obj)
    mirror, rider, flipped, runner, up, other_up = plain
    flipped.parent, mirror.scale, mirror.rotation_euler, up.location = mirror, (-1.0, 1.0, 1.0), (0.3, 0.2, 1.0), (0.0, 3.0, 1.0)
    keyed = sheets[0]
    for frame in FRAMES:
        keyed.rotation_euler.x = 0.03 * frame
        keyed.keyframe_insert("rotation_euler", frame=frame)
    bpy.context.view_layer.update()
    ids = {"rider": "/rider", "flipped": "/mirror/flipped"}
    rivets = [
        {
            "id": f"r_{name}", "shape": "transform", "op": "rivet", "target": {"id": node_id, "channels": ["translate", "rotate"]},
            "sources": [{"id": "/sheet", "role": "surface", "u": 0.7, "v": 0.6}], "params": {"kind": "constraint"},
        }
        for name, node_id in ids.items()
    ]  # fmt: skip
    path = {
        "id": "r_runner", "shape": "transform", "op": "path", "target": {"id": "/runner", "channels": ["translate", "rotate"]},
        "sources": [{"id": "/way", "role": "curve"}, {"id": "/up", "role": "up"}],
        "params": {
            "u": 0.8, "follow": True, "parametric": [0.0, 1.0, 2.0], "front_axis": [1, 0, 0], "up_axis": [0, 0, 1], "bank": {"scale": 0.2, "limit": 40.0},
            "up_ref": {"kind": "object_axis", "role": "up", "axis": [0, 0, 1]}, "twist": {"front": 10.0, "up": 5.0, "side": -20.0},
        },
    }  # fmt: skip
    nodes = [{"id": node_id} for node_id in ("/sheet", "/way", "/up", "/mirror", "/runner", *ids.values())]
    made = RigGraphBuilder().build({**graph, "nodes": nodes, "records": [*rivets, path]}, [*sheets, *ways, *plain])
    text, now = home("mirrored")
    off = apart(text, list(ids))
    check("one under a mirrored group goes home live, as Maya turns it there", len(made["built"]) == 3 and set(now) == set(ids) and not baked and not off, (made["built"], sorted(now), sorted(baked), off))
    told, con = now, rider.constraints[0]
    between = bpy.data.objects.new("rider.rivet", None)  # as every scene landed before 2026-12-25 has one
    scene.collection.objects.link(between)
    between["rig_graph"] = RigGraphBuilder.HELPER
    stands = between.constraints.new("GEOMETRY_ATTRIBUTE")
    for word in ("target", "attribute_name", "domain", "data_type", "owner_space", "space_object", "mix_mode", "apply_target_transform"):
        setattr(stands, word, getattr(con, word))
    rider.constraints.remove(con)
    for kind in ("COPY_LOCATION", "COPY_ROTATION"):
        rider.constraints.new(kind).target = between
    bpy.context.view_layer.update()
    text, now = home("between")
    off = apart(text, list(ids))
    check("one that copies an empty that stands there goes home the same", now == told and not baked and not off and not text.find("rider.rivet"), (now, told, baked, off))
    cover = ptk.RigGraph.from_dict(RigGraphExtractor().extract()).coverage()
    check("and both that copy it are accounted for", cover["seen"] and not cover["unaccounted"], cover)

    other = {"UV Map": "map2", "Mesh": sheets[1], "Curve": ways[1], "World Up Object": other_up, "World Up Type": 0}

    def unread(group, name):
        """The inputs of *group* the object *name* stands by whose change no record says."""
        modifier = next(modifier for modifier in objects[name].modifiers if group.worn(modifier))
        inputs, lost = NodeInputs(modifier), []

        def told():
            objects[name].update_tag()
            bpy.context.view_layer.update()
            return [(record["params"], record["sources"]) for record in RigGraphExtractor().extract()["records"] if record["op"] in ("path", "rivet")]

        was = told()
        for what in (what for what in group.sockets(modifier.node_group) if what in inputs):
            value = inputs[what]
            value = value[:] if hasattr(value, "__len__") and not isinstance(value, str) else value
            changed = other[what] if what in other else not value if isinstance(value, bool) else value + 1 if isinstance(value, int) else value + 0.05 if isinstance(value, float) else [v + 0.5 for v in value]
            inputs[what] = changed
            lost += [what] if told() == was else []
            inputs[what] = value
        return lost

    objects = bpy.data.objects
    lost = {name: unread(group, name) for group, name in ((RIVET, "rider.rivet_solve"), (MOTION_PATH, "runner.path_solve"))}
    check("each input of a rivet's and of a motion path's group is read", not any(lost.values()), lost)
except Exception:
    lines.append("FAIL the suite ran -- " + traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\n".join(lines))
failed = [line for line in lines if line.startswith("FAIL")]
print(f"===RESULT: {'FAIL' if failed or not lines else 'PASS'}===")
sys.stdout.flush()
os._exit(1 if failed or not lines else 0)
