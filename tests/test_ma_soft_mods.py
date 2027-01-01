"""blendertk soft modifications test (``_clusters.py``): each setup of Maya's ``softMod`` that was measured, made as a
node group, every point where Maya has it, and stated as a ``softMod`` again; what a person changes of one here with it.

Run: blender --background --factory-startup --python blendertk/tests/test_ma_soft_mods.py

Added: 2026-12-28. Maya's truth is ``pythontk/tests/fixtures/ma_soft_mods_measured.json.gz``.
"""

import gzip
import json
import logging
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

from blendertk.env_utils.ma_file._clusters import _Cluster  # noqa: E402
from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge  # noqa: E402
from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport  # noqa: E402
from blendertk.node_utils._node_groups import NodeInputs  # noqa: E402

lines, heard = [], []
tmp = tempfile.mkdtemp(prefix="btk_ma_soft_mods_")

#: Taken home twice: what is told another way there than it came, or by more than the group and its handle.
TWICE = ("all", "pivots_moved", "uni_abs", "opm", "relative", "bound", "bound_center", "mesh_after", "no_X", "mixed", "part", "part_masked_off", "on_loop", "two") + (
    "r_keyed", "en_keyed_softMod", "en_neg_cluster_painted", "cl_two_pivots", "part_unmasked", "st_softMod1", "st_softMod1_curve", "wire_off_curve")
#: What takes the world Blender draws to Maya's, in centimeters.
BACK = np.array([[100.0, 0, 0], [0, 0, 100], [0, -100, 0]])


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail and not cond else ''}")


class Heard(logging.Handler):
    #: Said of any uneven mesh a deformer moves, whichever.
    ELSE = "keeps custom normals still in Maya"

    def emit(self, record):
        if record.levelno >= logging.WARNING and self.ELSE not in record.getMessage():
            heard.append(record.getMessage())


def land(path):
    del heard[:]
    bpy.ops.wm.read_factory_settings(use_empty=True)
    MayaSceneImport().import_scene(path)


def home(name):
    path = os.path.join(tmp, f"{name}.ma")
    MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
    return path


def drawn(name, frame):
    """The points of the object *name* in Maya's world, as Blender draws them."""
    bpy.context.scene.frame_set(int(float(frame) // 1), subframe=float(frame) % 1)
    bpy.context.view_layer.update()
    held = bpy.data.objects[name].evaluated_get(bpy.context.evaluated_depsgraph_get())
    if held.type == "MESH":
        rows = [vertex.co[:] for vertex in held.data.vertices]
    else:
        given = held.evaluated_geometry()  # held on to: its curves go with it
        rows = [point.position[:] for point in given.curves.points]
    world = np.array(held.matrix_world, "f8")
    return (np.array(rows, "f8") @ world[:3, :3].T + world[:3, 3]) @ BACK.T


def stated(path, name, frame):
    """The same as the file at *path* says them, by Maya's laws."""
    values = ptk.MaEval(ptk.MaText.load(path))
    values.go(float(frame))
    nodes = values.scene.nodes
    (owner,) = values.scene.find(name)
    (shape,) = [nodes[uid] for uid in owner.children if nodes[uid].type in ("mesh", "nurbsCurve") and not values.get(nodes[uid], "intermediateObject")]
    if shape.type == "mesh":
        rows = ptk.MaDeforms.points(values, shape)
    else:
        curve = ptk.MaCurveShape.of(values, shape)
        rows = None if curve.behind else np.array(curve.points, "f8")[:, :3]
    world = np.reshape(values.world(owner), (4, 4))
    return np.full((1, 3), np.inf) if rows is None else rows @ world[:3, :3] + world[3, :3]


def off(at, truth):
    """How far the farthest point *at* tells (``at(a node, frame)``) is from Maya's."""
    far = []
    for frame, rows in truth.items():
        for name, want in rows.items():
            want = np.reshape(want, (-1, 3))
            far.append(float(np.abs(at(name, float(frame))[: len(want)] - want).max()))
    return max(far)


def worn():
    return [modifier for obj in bpy.data.objects for modifier in obj.modifiers if _Cluster.worn_by(modifier) is not None]


def bends(path):
    """Each deformer the file at *path* holds: its kind, its name, whether it is switched off, whether it masks
    and how many points its component tag names."""
    values, out = ptk.MaEval(ptk.MaText.load(path)), []
    for node in values.scene.nodes.values():
        if node.type in ("cluster", "softMod", "wire", "deltaMush"):
            tag, geometry = values.get(node, "input[0].componentTagExpression"), values.source(node, "originalGeometry[0]")
            named = {values.get(geometry[0], f"componentTags[{at}].componentTagName"): f"componentTags[{at}].componentTagContents" for at in values.indices(geometry[0], "componentTags")}
            taken = values.stored(geometry[0], named[tag])[1] if tag in named else None
            out.append((node.type, node.name, ptk.MaDeforms.off(values, node), node.type != "softMod" or ptk.MaFalloff.masks(values, node), taken))
    return sorted(out, key=str)


try:
    for logger in (MayaSceneImport().logger, MayaBridge().logger):
        logger.addHandler(Heard())
    with gzip.open(os.path.join(MONO, "pythontk", "tests", "fixtures", "ma_soft_mods_measured.json.gz"), "rt", encoding="utf-8") as packed:
        scenes = json.load(packed)

    def held(name):
        path = os.path.join(tmp, f"{name}_sent.ma")
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(scenes[name]["ma"])
        nodes = ptk.MaText.load(path)
        drawn_by = lambda shape: nodes.nodes[nodes.find(shape)[0].parents[0]].name  # noqa: E731
        return path, {frame: {drawn_by(shape): want for shape, want in rows.items()} for frame, rows in scenes[name]["truth"].items()}

    # Every one of them (Bug, fixed 2026-12-28: a softMod was left out, its shape told of as before it;
    # a handle whose pivots stand apart, or that an offset parent matrix stands, took a share of a cluster's
    # or a softMod's wrong; 2026-12-30: a share of a turn by just half a turn went the other way round, unsaid,
    # and one of a handle of no size was near alone). What only Maya has is told of by its name
    # (``test_ma_soft_mod.TestCarried``).
    for name in scenes:
        sent, truth = held(name)
        land(sent)
        if heard:
            check(f"{name}: left as it was before it, and told of", not worn() and any("without what" in line for line in heard), (heard, worn()))
            continue
        hidden = {(modifier.show_viewport, modifier.show_render) for modifier in bpy.data.objects["m"].modifiers if _Cluster.worn_by(modifier) is not None}
        check(f"{name}: hidden where it is switched off", hidden == {(not bend[2],) * 2 for bend in bends(sent) if bend[0] != "wire"}, hidden)
        far = off(drawn, truth)
        check(f"{name}: each point stands where Maya has it", worn() and far < 1e-5, far)
        for lap in (1, 2) if name in TWICE else (1,):
            first = home(f"{name}{lap}")
            far = off(lambda node, frame: stated(first, node, frame), truth)
            check(f"{name}: home {lap}, each does", far < 1e-5, far)
            check(f"{name}: home {lap}, by what it left with", bends(first) == bends(sent) and not heard, (bends(first), heard))
            if name in TWICE:
                land(first)
                far = off(drawn, truth)
                check(f"{name}: and here again", far < 1e-5, far)

    # ---- what plays: its handle, the group over it, a frame between the two, the control its center goes by ----
    keys = "".join(
        f'createNode animCurveT{kind} -n "k_{node}_{plug}";\n\tsetAttr ".tan" 18;\n\tsetAttr -s 2 ".ktv[0:1]"  1 {a} 20 {b};\nconnectAttr "k_{node}_{plug}.o" "{node}.{plug}";\n'
        for node, plug, kind, a, b in (("g", "tx", "L", 0.6, 2), ("g", "ry", "A", 25, 70), ("sHandle", "tx", "L", 0.4, -1), ("sHandle", "rz", "A", 10, 60), ("sHandle", "sx", "U", 1.3, 0.6), ("ctl", "tx", "L", 0.5, -1))
    )
    grip, framed = 'createNode transform -n "sHandle" -p "g";\n', '\tsetAttr ".opm" -type "matrix" 0.9 0.1 0 0 -0.1 0.9 0.2 0 0 -0.2 0.95 0 0.3 0.1 -0.2 1;\n\tsetAttr ".ro" 4;\n'
    for name, said in (("plays", framed), ("plays, its handle taking nothing of the group", framed + '\tsetAttr ".it" no;\n')):
        path = sent = os.path.join(tmp, f"{'free' if 'nothing' in name else 'plays'}_sent.ma")
        with open(sent, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(scenes["under"]["ma"].replace(grip, grip + said) + 'createNode transform -n "ctl";\nconnectAttr "ctl.t" "sHandleSoftMod.falloffCenter";\n' + keys)
        for lap in (1, 2):
            land(path)
            path = home(f"plays{lap}")
            wants = {frame: stated(sent, "m", frame) for frame in (1, 8, 20)}
            far = max(float(np.abs(at - wants[frame]).max()) for frame in wants for at in (drawn("m", frame), stated(path, "m", frame)))
            check(f"{name}: lap {lap}, each point where Maya has it, both ways", far < 1e-5 and bends(path) == bends(sent) and not heard, (far, bends(path), heard))

    # Bug, fixed 2026-12-29: one whose handle swings by a quarter turn was left out on its second lap, for the way
    # the few keys it came home by turn it between two frames.
    hairs = (90, 89.9999, 89.9995, 89.999, 89.995, 90, 90.001, 90.0005, -90, -89.9999, -90.0001, 90, 89.99999, 90.00001, 90, 90)
    swings = f'createNode animCurveTA -n "swings";\n\tsetAttr ".tan" 2;\n\tsetAttr -s {len(hairs)} ".ktv[0:{len(hairs) - 1}]"  ' + " ".join(f"{at} {by}" for at, by in enumerate(hairs, 1)) + ';\nconnectAttr "swings.o" "sHandle.ry";\n'
    for name in ("all", "under"):
        path = sent = os.path.join(tmp, f"swings_{name}_sent.ma")
        with open(sent, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(scenes[name]["ma"].replace('"double3" 20 35 10 ;', '"double3" 0 90 37 ;') + swings)
        for lap in (1, 2):
            land(path)
            path = home(f"swings{lap}")
            far = max(float(np.abs(at - stated(sent, "m", frame)).max()) for frame in range(1, len(hairs) + 1) for at in (drawn("m", frame), stated(path, "m", frame)))
            check(f"{name}, its handle swung a quarter turn: lap {lap}, each point where Maya has it, both ways", far < 1e-4 and bends(path) == bends(sent) and not heard, (far, bends(path), heard))

    # ---- what a person hides of one goes home switched off, and comes back hidden ----------------------
    # (Bug, fixed 2026-12-28: a hidden modifier of a curve went home live, the file's curve another than the one
    # drawn here; one of a mesh was left out; a deformer the file switched off landed live.)
    for name in ("under", "on_curve", "en_none_cluster_painted", "wire_off_curve"):
        sent, truth = held(name)
        ((frame, (shape,)),) = truth.items()
        land(sent)
        obj = bpy.data.objects[shape]
        for modifier in obj.modifiers:  # what the file has off goes on, and the other way round
            modifier.show_viewport = modifier.show_render = not modifier.show_viewport
        now, kept = drawn(shape, frame), [modifier.show_viewport for modifier in obj.modifiers]
        path = home(f"{name}_hidden")
        far = float(np.abs(stated(path, shape, frame) - now).max())
        check(f"{name}: hidden here, it goes home switched off, one shown again on", far < 1e-4 and [bend[:2] + (not bend[2],) + bend[3:] for bend in bends(path)] == bends(sent), (far, bends(path)))
        land(path)
        far = float(np.abs(drawn(shape, frame) - now).max())
        check(f"{name}: and so it comes back", far < 1e-4 and [modifier.show_viewport for modifier in bpy.data.objects[shape].modifiers] == kept and not heard, (far, heard))
    wired = os.path.join(tmp, "wired_sent.ma")
    with gzip.open(os.path.join(MONO, "pythontk", "tests", "fixtures", "ma_wired_meshes.ma.gz"), "rb") as packed, open(wired, "wb") as out:
        out.write(packed.read())
    land(wired)
    meshes = {name: drawn(name, 8) for name in ("brow", "lip", "lash")}
    for name in meshes:
        for modifier in bpy.data.objects[name].modifiers:
            if modifier.type == "NODES":
                modifier.show_viewport = modifier.show_render = False
    now = {name: drawn(name, 8) for name in meshes}
    path = home("wired_hidden")
    far = max(float(np.abs(stated(path, name, 8) - now[name]).max()) for name in now)
    check("wires of meshes, hidden here, go home switched off", far < 1e-3 and [bend[2] for bend in bends(path) if bend[0] == "wire"] == [True] * 3 and min(np.abs(now[name] - meshes[name]).max() for name in now) > 0.01, (far, bends(path)))
    sent, truth = held("on_curve")
    land(sent)
    bpy.data.objects["m"].modifiers.new("Off", "WAVE").show_viewport = False
    bpy.data.objects["m"].modifiers["Off"].show_render = False
    path = home("beside")
    check("a hidden modifier the file holds nothing for keeps nothing else from it", bends(path) == bends(sent) and off(lambda node, frame: stated(path, node, frame), truth) < 1e-5, bends(path))

    # ---- what a person sets of what it is given -------------------------------------------------------
    sent, truth = held("part_unmasked")
    land(sent)
    (modifier,) = worn()
    NodeInputs(modifier)["falloffMasking"] = True
    now, path = drawn("m", 1), home("masked")
    far = float(np.abs(stated(path, "m", 1) - now).max())
    check("Falloff Masking, set here, goes home with what it is given", far < 1e-5 and off(drawn, truth) > 0.1 and bends(path) == [(*bends(sent)[0][:3], True, bends(sent)[0][4])], (far, bends(path)))

    # ---- what is said of one that does not land -------------------------------------------------------
    ma = ptk.MaText.load(held("on_curve")[0])
    (first,), shape = ma.find("sHandleSoftMod"), ma.find("curveShape1")[0]
    handle = ma.make("transform", "otherHandle")
    other = ptk.MaCluster.make(ma, "other", handle, False, "softMod")
    ma.put(other, "fom", 1)
    ma.put(first, "wl[0].w[0]", 0.5)
    ma.wire(first, "og[0]", other, "ip[0].ig")
    ma.wire(ma.nodes[first.sources["originalGeometry[0]"][0]], "l", other, "orggeom[0]")
    ma.wire(other, "og[0]", shape, "cr")
    ma.write(os.path.join(tmp, "both.ma"))
    land(os.path.join(tmp, "both.ma"))
    check("of two on a curve, each is told of by its own reason", any("(softMod: Falloff Mode: Surface, softMod: its weights)" in line for line in heard), heard)

    # ---- what a person changes of one here goes home ---------------------------------------------------
    for name in ("under", "on_curve"):
        sent, truth = held(name)
        ((frame, (shape,)),) = truth.items()
        land(sent)
        (modifier,) = worn()
        inputs = NodeInputs(modifier)
        handle, was = inputs["handle"], drawn(shape, frame)
        check(f"{name}: its handle is an Empty", handle.type == "EMPTY")
        steps = {
            "its handle moved, turned and sized": lambda: (setattr(handle, "location", handle.location + type(handle.location)((0.3, -0.2, 0.4))), setattr(handle, "rotation_euler", (0.3, 0.2, -0.4)), setattr(handle, "scale", (1.2, 0.7, 1.1))),
            "its radius": lambda: inputs.__setitem__("falloffRadius", 4.5),
            "its envelope": lambda: inputs.__setitem__("envelope", 0.6),
            "its center": lambda: inputs.__setitem__("falloffCenter", [part + 0.004 for part in inputs["falloffCenter"]]),
            "a stop of its curve": lambda: (inputs.__setitem__("falloffCurve[0].FloatValue", 0.8), inputs.__setitem__("falloffCurve[0].Interp", ptk.MaStops.LINEAR)),
        }
        for what, change in steps.items():
            change()
            modifier.id_data.update_tag()
            now = drawn(shape, frame)
            check(f"{name}: {what}, set here, moves it", np.abs(now - was).max() > 1e-3)
            path, was = home(f"{name}_changed"), now
            far = float(np.abs(stated(path, shape, frame) - now).max())
            check(f"{name}: {what} goes home", bends(path) == bends(sent) and far < 1e-4, (far, bends(path)))
        land(path)
        far = float(np.abs(drawn(shape, frame) - was).max())
        check(f"{name}: and all of it comes back", far < 1e-4, far)
except Exception:
    lines.append(f"FAIL raised | {traceback.format_exc()}")
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\n".join(lines))
failed = sum(line.startswith("FAIL") for line in lines)
print(f"===RESULT: {'FAIL' if failed or not lines else 'PASS'}=== ({len(lines) - failed}/{len(lines)})")
sys.stdout.flush()
sys.exit(1 if failed or not lines else 0)
