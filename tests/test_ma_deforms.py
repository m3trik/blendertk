"""blendertk test of what bends one mesh in several steps: live targets, shapes after a skin or
between two of them, points moved by hand on a bent mesh, lattices and bends of a part, a delta mush,
a skin of an envelope (``_late_shapes.py``, ``_mushes.py``, ``_shares.py``), a number of any that a
control drives (``_deform_numbers.py``): each point where Maya has it, or the mesh told of; the same
scene at home, twice; and a modifier of Blender's after an armature.

Run: blender --background --factory-startup --python blendertk/tests/test_ma_deforms.py

Added: 2026-12-24. Maya's truth is ``pythontk/tests/fixtures/ma_deforms.json.gz``.
"""

import gzip
import json
import logging
import math
import os
import shutil
import sys
import tempfile
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
MONO = os.path.dirname(os.path.dirname(HERE))
for _repo in ("pythontk", "uitk", "blendertk"):
    sys.path.insert(0, os.path.join(MONO, _repo))

import bpy  # noqa: E402
import numpy as np  # noqa: E402
import pythontk as ptk  # noqa: E402 -- after the sibling paths above

from blendertk.anim_utils._anim_utils import AnimUtils  # noqa: E402
from blendertk.core_utils._core_utils import CoreUtils  # noqa: E402
from blendertk.env_utils.ma_file._skin_shares import SHARE  # noqa: E402
from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge  # noqa: E402
from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport  # noqa: E402
from blendertk.node_utils._node_groups import NodeInputs  # noqa: E402
from blendertk.rig_utils._deform_numbers import DeformNumbers  # noqa: E402

lines, heard = [], []
tmp = tempfile.mkdtemp(prefix="btk_ma_deforms_")


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail and not cond else ''}")


class Heard(logging.Handler):
    def emit(self, record):
        if record.levelno >= logging.WARNING:
            heard.append(record.getMessage())


def told(words):
    return any(words in line for line in heard)


def land(path):
    del heard[:]
    bpy.ops.wm.read_factory_settings(use_empty=True)
    MayaSceneImport().import_scene(path)


def home(name):
    del heard[:]
    path = os.path.join(tmp, f"{name}.ma")
    MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
    return path


def drawn(name, frame):
    """The points of *name* in its own space, as Blender works them out. Bug, fixed 2026-12-29: read by
    a bare ``frame_set``, a handle keyed beside a driver was a frame late in 1 of 80 builds."""
    CoreUtils.frame_player()(int(frame // 1), frame % 1)
    held = bpy.data.objects[name].evaluated_get(bpy.context.evaluated_depsgraph_get())
    return np.array([vertex.co[:] for vertex in held.data.vertices], "f8")


def stated(path):
    """``at(mesh, frame)``: the same as the file at *path* says them, by Maya's laws."""
    scene = ptk.MaText.load(path)
    values = ptk.MaEval(scene)

    def at(name, frame):
        values.go(frame)
        return np.array(ptk.MaDeforms.points(values, next(iter(ptk.MaMesh.under(values, scene.find(name)[0])))), "f8")

    return at


def off(at, truth):
    """How far the farthest point *at* tells is from Maya's."""
    return max(float(np.abs(at(name, float(frame)) - np.reshape(want, (-1, 3))).max()) for frame, rows in truth.items() for name, want in rows.items())


def kinds(path):
    """What the file at *path* holds of what shapes and moves a scene's meshes. A mesh's points
    before a step may be a node of their own at home, where the scene had them in the chain."""
    held = ("cluster", "ffd", "nonLinear", "deltaMush", "skinCluster", "blendShape", "transform", "joint")
    return sorted((node.type, node.name) for node in ptk.MaText.load(path).nodes.values() if node.type in held and node.name not in ("persp", "top", "front", "side"))


def plays():
    """``({modifier's number: how many keys play it}, [those a driver does])`` of the scene's meshes."""
    keyed, driven = {}, []
    for obj in bpy.data.objects:
        numbers = DeformNumbers.of(obj)
        keyed.update({f"{obj.name}.{numbers[fc.data_path][0]}": len(fc.keyframe_points) for fc in AnimUtils.get_fcurves([obj]) if fc.data_path in numbers})
        driven += [f"{obj.name}.{numbers[fc.data_path][0]}" for fc in (obj.animation_data.drivers if obj.animation_data else ()) if fc.data_path in numbers]
    return keyed, sorted(driven)


def sets(path):
    """``{a deformer's number in the file at *path*: the kinds of node what sets it is made of,
    back to what a person moves}``."""
    text = ptk.MaText.load(path)

    def back(end):
        node = text.nodes[end[0]]
        return {node.type} if node.type in ("transform", "joint") else {node.type}.union(*map(back, node.sources.values()))

    return {f"{node.name}.{plug}": back(end) for node in text.nodes.values() for plug, end in node.sources.items() if ptk.MaDeformNumbers.has(node, plug)}


def bar(turned=60.0):
    """A bar of two bones, the second turned as the scene plays."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.scene.frame_start, bpy.context.scene.frame_end = 1, 11
    rings = [(x, y, z / 8.0) for z in range(9) for x, y in ((-0.1, -0.1), (0.1, -0.1), (0.1, 0.1), (-0.1, 0.1))]
    faces = [(4 * z + a, 4 * z + (a + 1) % 4, 4 * z + 4 + (a + 1) % 4, 4 * z + 4 + a) for z in range(8) for a in range(4)]
    mesh = bpy.data.meshes.new("bar")
    mesh.from_pydata(rings, [], [(3, 2, 1, 0), *faces, (32, 33, 34, 35)])
    obj = bpy.data.objects.new("bar", mesh)
    rig = bpy.data.objects.new("rig", bpy.data.armatures.new("rig"))
    for made in (obj, rig):
        bpy.context.scene.collection.objects.link(made)
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode="EDIT")
    low, high = rig.data.edit_bones.new("low"), rig.data.edit_bones.new("high")
    low.head, low.tail, high.head, high.tail = (0, 0, 0), (0, 0, 0.5), (0, 0, 0.5), (0, 0, 1)
    high.parent = low
    bpy.ops.object.mode_set(mode="OBJECT")
    groups = [obj.vertex_groups.new(name=name) for name in ("low", "high")]
    for vertex in mesh.vertices:
        share = min(1.0, max(0.0, (vertex.co.z - 0.3) / 0.4))
        groups[0].add([vertex.index], 1.0 - share, "REPLACE")
        groups[1].add([vertex.index], share, "REPLACE")
    obj.modifiers.new("Armature", "ARMATURE").object = rig
    bone = rig.pose.bones["high"]
    bone.rotation_mode = "XYZ"
    for frame, angle in ((1, 0.0), (11, turned)):
        bone.rotation_euler = (math.radians(angle), 0.0, 0.0)
        bone.keyframe_insert("rotation_euler", frame=frame)
    return obj, bone


try:
    for logger in (MayaSceneImport().logger, MayaBridge().logger, ptk.MaReading.logger):
        logger.addHandler(Heard())
    with gzip.open(os.path.join(MONO, "pythontk", "tests", "fixtures", "ma_deforms.json.gz"), "rt", encoding="utf-8") as packed:
        scenes = json.load(packed)

    def held(name):
        path = os.path.join(tmp, f"{name}_sent.ma")
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(scenes[name]["ma"])
        return path, scenes[name]["truth"]

    # Bugs, fixed 2026-12-24: a target counted in the world, or that is a mesh another deformer moves,
    # was off by cm, unsaid; shapes after a skin, or on both its sides, bent near; a lattice or a bend
    # of a part, or painted, and a delta mush were left out; a skin's Envelope that plays, or of a mesh
    # moved since it was bound, was whole here and at home.
    exact = (
        "bs_world", "bs_live", "bs_live_front", "bs_live_after", "bs_after_skin", "lv_after_moving", "lv_chain", "lv_driven", "lv_mixed",
        "lv_world_after", "lv_world_front", "sh_after_moving", "sh_cluster", "sh_many", "sh_two_sides", "tw_node",
        "ff_painted", "ff_part", "nl_painted", "nl_part", "dm_skin", "dm_loose", "dm_odd", "dm_odd_pinned", "dm_keyed", "dm_painted", "dm_placed", "dm_shapes",
        "sk_still", "sk_still_dq", "sk_still_moved", "sk_linear_env", "sk_dq_env", "se_placed", "se_moving", "se_shapes", "se_mush", "se_before", "se_over", "s013", "s024", "s084", "s130",
    )  # fmt: skip
    for name in exact:
        sent, truth = held(name)
        land(sent)
        check(f"{name}: each point stands where Maya has it", off(drawn, truth) < 5e-4, off(drawn, truth))
        check(f"{name}: and nothing is said of how it bends", not any(told(words) for words in ("bends near", "without", "arrives as it was")), heard)
        first = home(f"{name}1")
        check(f"{name}: home, each does", off(stated(first), truth) < 1e-3, off(stated(first), truth))
        check(f"{name}: with the nodes it left with", kinds(first) == kinds(sent), set(kinds(first)) ^ set(kinds(sent)))
        # Bug, fixed 2026-12-25: each trip added this one, which the deformer's own group asks for.
        check(f"{name}: and no attribute of ours", "addRestPositionAttribute" not in open(first, encoding="utf-8").read())
        land(first)
        second = home(f"{name}2")
        check(f"{name}: and the same again", kinds(second) == kinds(first) and off(stated(second), truth) < 1e-3, set(kinds(second)) ^ set(kinds(first)))

    # ---- a number of a deformer that something drives --------------------------------------------------
    # Bug, fixed 2026-12-25: each was a key on every frame here and at home, unsaid.
    rigged = {
        "dn_skin_key": ["m.deformers:Skin_Envelope:envelope"], "dn_cluster_wire": ["m.deformers:pull:envelope"], "dn_lattice_key": ["m.deformers:cage:envelope"],
        "dn_cage_expr": ["m.deformers:cage:envelope"], "dn_mush_key": ["m.deformers:dm:envelope"],
        "dn_bend_all": [f"m.deformers:bow:{name}" for name in ("envelope", "highBound", "lowBound")],
        "dn_twist_key": [f"m.deformers:bow:{name}" for name in ("endAngle", "startAngle")], "dn_axis": [f"m.deformers:bow:{name}" for name in ("endAngle", "startAngle")],
        "dn_flare": [f"m.deformers:bow:{name}" for name in ("curve", "endFlareZ", "startFlareX")],
        "dn_two": [f"{name}:envelope" for name in ("m.deformers:Lattice", "m.deformers:Lattice_", "m.deformers:pull", "w.deformers:Lattice", "w.deformers:pull")],
        "dn_chain": ["m.deformers:pull:envelope"], "dn_reads": [f"m.deformers:bow:{name}" for name in ("curvature", "envelope")],
        "dn_joint": ["m.deformers:bow:curvature", "m.deformers:pull:envelope"], "dn_shared": ["m.deformers:pull:envelope"],
        "dn_deep": ["m.deformers:pull:envelope"],
    }  # fmt: skip
    for name, numbers in rigged.items():
        sent, truth = held(name)
        land(sent)
        keyed, driven = plays()
        check(f"{name}: a driver plays each number", driven == numbers and all(count == 2 for count in keyed.values()), (keyed, driven))
        check(f"{name}: each point stands where Maya has it", off(drawn, truth) < 5e-4, off(drawn, truth))
        first, before = home(f"{name}1"), sets(sent)
        after = sets(first)
        check(f"{name}: at home a control sets each too", len(after) == len(before) and all(("transform" in kinds or "joint" in kinds) == ("ctl" in scenes[name]["ma"] or name == "dn_joint") for kinds in after.values() if name != "dn_reads"), (before, after))
        text = ptk.MaText.load(first)
        ends = [(wire.target, wire.into) for wire in text.wires if wire.into in ("en", "envelope")]
        check(f"{name}: by one wire each", len(set(ends)) == len(ends), ends)
        check(f"{name}: and each point stands so", off(stated(first), truth) < 1e-3, off(stated(first), truth))
        land(first)
        again = plays()
        check(f"{name}: and the same again", len(again[1]) == len(driven) and off(drawn, truth) < 5e-4, (again, off(drawn, truth)))
        check(f"{name}: at home too", sets(home(f"{name}2")) == after)

    # Forty nodes more, each adding nothing, before its seventy: deeper than a network is read.
    row = "".join(f'createNode addDoubleLinear -n "z{k}";\nconnectAttr "z{k - 1}.o" "z{k}.i1";\n' for k in range(40)).replace("z-1.o", "ctl.tx")
    scenes["dn_deeper"] = {**scenes["dn_deep"], "ma": scenes["dn_deep"]["ma"].replace('connectAttr "ctl.tx" "addDoubleLinear1.i1";', row + 'connectAttr "z39.o" "addDoubleLinear1.i1";')}
    sent, truth = held("dn_deeper")
    land(sent)
    check("one no record says plays by its keys", plays()[0] == {"m.deformers:pull:envelope": 24} and off(drawn, truth) < 5e-4, (plays(), off(drawn, truth)))
    check("and is said, by its mesh", told("1 mesh (m) plays a number of what deforms it by a key on each frame"), heard)
    path = os.path.join(tmp, "unknown.ma")
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(scenes["dn_cluster_wire"]["ma"].replace('connectAttr "ctl.tx" "pull.en";', 'createNode noise -n "grain";\nconnectAttr "ctl.tx" "grain.u";\nconnectAttr "grain.oa" "pull.en";'))
    land(path)
    check("one only Maya works out is said to stand still, by its mesh", told("1 shape (m) is deformed by a number that stands still: only Maya works out what sets it (noise)"), heard)

    # A modifier of a person's own, by a driver of theirs: the angle of a Simple Deform is two settings of a twist.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.scene.frame_start, bpy.context.scene.frame_end = 1, 11
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=8, y_subdivisions=5, size=2)
    obj, control = bpy.context.object, bpy.data.objects.new("ctl", None)
    obj.name = "m"
    bpy.context.scene.collection.objects.link(control)
    for frame, along in ((1, 0.0), (11, 1.0)):
        control.location.x = along
        control.keyframe_insert("location", index=0, frame=frame)
    for kind, setting, by in (("TWIST", "angle", 1.2), ("TAPER", "factor", 0.8)):
        modifier = obj.modifiers.new(kind.title(), "SIMPLE_DEFORM")
        modifier.deform_method, modifier.deform_axis = kind, "X"
        fc = obj.driver_add(f'modifiers["{modifier.name}"].{setting}')
        variable = fc.driver.variables.new()
        variable.name, variable.targets[0].id, variable.targets[0].data_path = "a", control, "location.x"
        fc.driver.expression = f"a * {by}"
        obj.modifiers.active = modifier
        here = {frame: drawn("m", frame) for frame in (1.0, 6.0, 11.0)}
        path = home(kind)
        check(f"a {kind} a person drives is driven in Maya", sets(path) and all("transform" in kinds for kinds in sets(path).values()), (sets(path), heard))
        scene, at = ptk.MaText.load(path), stated(path)
        stands = np.reshape(ptk.MaEval(scene).world(scene.find("m")[0]), (4, 4))
        far = max(float(np.abs((at("m", frame) @ stands[:3, :3] + stands[3, :3]) / 100.0 - np.stack([rows[:, 0], rows[:, 2], -rows[:, 1]], 1)).max()) for frame, rows in here.items())
        check(f"and the mesh stands as it did by its {kind}", far < 1e-4, far)
        obj.modifiers.remove(modifier)
    modifier = obj.modifiers.new("Longer", "SIMPLE_DEFORM")  # which Maya has none of
    modifier.deform_method = "STRETCH"
    obj.driver_add('modifiers["Longer"].factor').driver.expression = "frame / 10"
    home("longer")
    check("one that lands as a mesh is said to, and no more", told("what shapes it applied (Longer)") and not told("Rig failed"), heard)

    # ---- what Blender has no such law of is told of ---------------------------------------------------
    for name, words in {
        "bs_dq_front": "Dual Quaternion of joints that are sized", "sk_blended": "Weight Blended",
        "dm_inward": "deltaMush", "dm_part": "deltaMush", "dm_long": "deltaMush",
    }.items():  # fmt: skip
        sent, truth = held(name)
        land(sent)
        check(f"{name} is told of", told(words), heard)
    # Bug, fixed 2026-12-30: how much of each method a point takes was lost on the way home, in silence.
    sent, truth = held("sk_blended")
    land(sent)
    path = home("blended")
    here, back = (next(ptk.MaSkin(ptk.MaEval(scene), node).mixed for node in scene.nodes.values() if node.type == "skinCluster") for scene in map(ptk.MaText.load, (sent, path)))
    check("a skin of two methods goes home by both", here and {at: round(share, 6) for at, share in back.items() if share} == {at: round(share, 6) for at, share in here.items() if share}, (here, back))
    check("which nothing says is left behind", not told("blendWeights"), heard)

    # ---- what a person changes here goes home ---------------------------------------------------------
    sent, truth = held("sk_still")
    land(sent)
    obj = bpy.data.objects["m"]
    (worn,) = [modifier for modifier in obj.modifiers if modifier.type == "ARMATURE"]
    obj.vertex_groups[worn.vertex_group].add(range(len(obj.data.vertices)), 0.25, "REPLACE")
    here = drawn("m", 24.0)
    path = home("envelope")
    (skin,) = [node for node in ptk.MaText.load(path).nodes.values() if node.type == "skinCluster"]
    check("a skin's envelope set here goes home", abs(ptk.MaEval(ptk.MaText.load(path)).number(skin, "envelope", 1.0) - 0.25) < 1e-6)
    check("and has each point where it is here", np.abs(stated(path)("m", 24.0) - here).max() < 1e-3)
    for carried in (False, True):
        obj, _bone = bar()
        group = obj.vertex_groups.new(name="Env")
        group.add(range(len(obj.data.vertices)), 0.4, "REPLACE")
        obj.modifiers["Armature"].vertex_group = "Env"
        rig = bpy.data.objects["rig"]
        obj.parent = rig if carried else None
        for frame, along in ((1, 0.0), (11, 0.5)):
            rig.location.x = along
            rig.keyframe_insert("location", frame=frame)
        home(f"part_{carried}")
        check(f"a skin of a part, its mesh {'' if carried else 'not '}carried along, is {'told of' if carried else 'said as it is'}", told("its skin moves all of it") == carried, heard)

    sent, truth = held("se_placed")
    land(sent)
    obj = bpy.data.objects["m"]
    path = SHARE.path(obj.modifiers["Skin Envelope"], "envelope")
    keys = [tuple(point.co) for fc in AnimUtils.get_fcurves([obj]) if fc.data_path == path for point in fc.keyframe_points]
    check("a skin's envelope is keyed where it was", np.allclose(keys, [(1, 0), (12, 1), (24, 0.3)]), keys)
    for gone, loses in (("Skin Held", True), ("Skin Envelope", False)):
        land(sent)
        obj = bpy.data.objects["m"]
        obj.modifiers.remove(obj.modifiers[gone])
        home("half")
        check(f"without its {gone} it is {'told of' if loses else 'a skin of no envelope'}", told("what shapes it after them") == loses, heard)
    # Bug, fixed 2026-12-25: a skin with an envelope that weighs nothing stopped the whole save.
    land(sent)
    obj = bpy.data.objects["m"]
    for group in [group for group in obj.vertex_groups if group.name in bpy.data.armatures[0].bones]:
        obj.vertex_groups.remove(group)
    path = home("weightless")
    check("a skin that weighs nothing is none, and that is told", told("stated with no skin") and not [node for node in ptk.MaText.load(path).nodes.values() if node.type == "skinCluster"], heard)

    # Bug, fixed 2026-12-28: what a person hid of these was left out of the file, and its settings lost.
    bends = ("cluster", "deltaMush", "ffd", "nonLinear")
    for name in ("dm_painted", "dm_shapes", "dm_odd", "ff_painted", "ff_part", "nl_part", "dn_joint", "s084", "s130"):
        sent, truth = held(name)
        land(sent)
        stands = {node for kind, node in kinds(sent) if kind in bends}
        kept = [modifier.name for modifier in bpy.data.objects["m"].modifiers if modifier.name in stands]
        for off_here in kept:
            land(sent)
            hides = bpy.data.objects["m"].modifiers[off_here]
            hides.show_viewport = hides.show_render = False
            here = drawn("m", 12.0)
            path = home("hidden")
            values = ptk.MaEval(ptk.MaText.load(path))
            idle = [node.name for node in values.scene.nodes.values() if node.type in bends and ptk.MaDeforms.off(values, node)]
            apart = float(np.abs(stated(path)("m", 12.0) - here).max())
            check(f"{name}: {off_here}, hidden here, goes home switched off", len(idle) == 1 and kinds(path) == kinds(sent) and apart < 1e-3, (idle, apart, heard))
            land(path)
            shown = [modifier.name for modifier in bpy.data.objects["m"].modifiers if modifier.name in kept and modifier.show_viewport]
            check(f"{name}: and comes back hidden", shown == [other for other in kept if other != off_here] and np.abs(drawn("m", 12.0) - here).max() < 1e-3, shown)

    # What is hidden costs nothing that shows: another mesh bent by the same, far past where a lattice reaches.
    for name, bend in (("ff_part", "cage"), ("dn_two", "Lattice"), ("nl_part", "twist1"), ("dm_odd", "pull")):
        sent, truth = held(name)
        land(sent)
        beside = bpy.data.objects["m"].copy()
        beside.data, beside.name = beside.data.copy(), "far"
        bpy.context.scene.collection.objects.link(beside)
        beside.location.x += 50.0
        beside.modifiers[bend].show_viewport = beside.modifiers[bend].show_render = False
        path = home("beside")
        values = ptk.MaEval(ptk.MaText.load(path))
        states = sorted(ptk.MaDeforms.off(values, node) for node in values.scene.nodes.values() if node.type in bends and node.name.startswith(bend[:4]))
        apart = max(off(stated(path), truth), float(np.abs(stated(path)("far", 12.0) - drawn("far", 12.0)).max()))
        live = sum(kind in bends and node.startswith(bend[:4]) for kind, node in kinds(sent))
        check(f"{name}: {bend} stays live beside a mesh that has it hidden", states == [False] * live + [True] and apart < 1e-3, (states, apart, heard))

    # ---- a target that is another mesh ----------------------------------------------------------------
    # Bug, fixed 2026-12-25: one drawn by a shape another object had already drawn stopped the save.
    sent, truth = held("bs_live")
    for twin in ("a_up", "z_up"):  # drawn before the other, and after it
        land(sent)
        up, worn = bpy.data.objects["up"], bpy.data.objects["m"].modifiers[0]
        up.modifiers.clear()
        copy = up.copy()  # the same mesh
        copy.name = twin
        bpy.context.scene.collection.objects.link(copy)
        for obj in (up, copy):
            obj.modifiers.new("Shaded", "WEIGHTED_NORMAL")
        NodeInputs(worn)["target"] = copy
        drawn("m", 11.0)  # now and then Blender's first draw after a new target is the old one's
        here = drawn("m", 12.0)
        path = home(twin)
        apart, again = np.abs(stated(path)("m", 12.0) - here).max(), np.abs(drawn("m", 12.0) - here).max()
        check(f"a target that is the copy {twin} of another goes home", apart < 1e-3, (apart, again))

    # ---- a modifier after an armature -----------------------------------------------------------------
    # Blender's Corrective Smooth bends near to Maya's delta mush, live and said; it comes back as it was.
    obj, _bone = bar()
    smooth = obj.modifiers.new("SmoothIt", "CORRECTIVE_SMOOTH")
    smooth.iterations, smooth.factor = 7, 0.45
    path = home("corrective")
    (mush,) = [node for node in ptk.MaText.load(path).nodes.values() if node.type == "deltaMush"]
    values = ptk.MaEval(ptk.MaText.load(path))
    check("a Corrective Smooth is a delta mush in Maya", (values.number(mush, "smoothingIterations"), round(values.number(mush, "smoothingStep"), 6)) == (7.0, 0.5), mush.values)
    check("told to bend near", told("SmoothIt"), heard)
    land(path)
    back = [(modifier.type, modifier.name) for modifier in bpy.data.objects["bar"].modifiers]
    check("and one again back here", back == [("ARMATURE", back[0][1]), ("CORRECTIVE_SMOOTH", "SmoothIt")], back)
    smooth = bpy.data.objects["bar"].modifiers["SmoothIt"]
    check("as it was set", (smooth.iterations, round(smooth.factor, 6)) == (7, 0.45), (smooth.iterations, smooth.factor))

    # One that leaves each point where it was is no loss (Bug, fixed 2026-12-24: it was told of as one).
    for kind, loses in {"TRIANGULATE": False, "EDGE_SPLIT": False, "WEIGHTED_NORMAL": False, "ARRAY": True, "SOLIDIFY": True}.items():
        obj, _bone = bar()
        obj.modifiers.new("After", kind)
        home(kind.lower())
        check(f"{kind} after an armature is {'told of' if loses else 'no loss'}", told("what shapes it after them") == loses, heard)

    # Preserve Volume scales about each bone, Maya's Dual Quaternion the whole.
    for sized in (False, True):
        obj, bone = bar()
        obj.modifiers["Armature"].use_deform_preserve_volume = True
        if sized:
            bone.scale = (1.5, 1.5, 1.5)
        home(f"volume_{sized}")
        check(f"Preserve Volume of bones {'that are' if sized else 'not'} sized is {'told of' if sized else 'the same'}", told("Preserve Volume") == sized, heard)

except Exception as e:
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

ok = all(line.startswith("OK") for line in lines)
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
