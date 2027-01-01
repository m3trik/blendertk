# coding=utf-8
"""A mesh that a number of its modeling history plays (the height of the plane it was made as, how
far a step moves some of its points), there and back twice: a shape key a number, keyed or driven as
that was, what rides the mesh live on it, and in Maya a blend shape of the same.

The scenes are two Maya wrote (``pythontk/tests/fixtures/ma_played_steps.ma.gz``, and ``ma_played_laws.ma.gz``
of numbers that act on one another, under later steps, out of a step's law, or by hand), the ``.json`` of each
where Maya 2025 has each point of each mesh, and what rides it, at some frames.

Run: blender -b --factory-startup --python blendertk/tests/test_played_steps_trip.py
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
ROOT = os.path.dirname(os.path.dirname(HERE))
for _repo in ("pythontk", "uitk", "blendertk"):
    sys.path.insert(0, os.path.join(ROOT, _repo))

lines = []


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}" + (f" -- {detail}" if detail != "" and not cond else ""))


tmp = tempfile.mkdtemp(prefix="btk_played_steps_trip_")
try:
    import bpy
    import numpy as np
    import pythontk as ptk
    from pythontk.file_utils.ma_file.ma_deforms import MaDeforms
    from pythontk.file_utils.ma_file.ma_rig_reading import MaRigReading

    from blendertk.anim_utils._anim_utils import AnimUtils
    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport

    UP = np.array([[100.0, 0, 0, 0], [0, 0, 100.0, 0], [0, -100.0, 0, 0], [0, 0, 0, 1]])  # Blender's world as Maya's
    #: What no shape of a mesh does stands still, by the word it is told of with.
    STILL = {"counted": "stand still", "spun": "stand still", "scaled": "other moves", "counted_on": "stand still", "edges": "hard edges", "slid": "UVs"}
    NEAR = 2e-3  # cm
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
    MayaSceneImport().logger.addHandler(Heard())

    def scene(name):
        """``(the path of the fixture *name*, unpacked; what Maya has of it)``."""
        path, fixtures = os.path.join(tmp, f"{name}.ma"), os.path.join(ROOT, "pythontk", "tests", "fixtures")
        with gzip.open(os.path.join(fixtures, f"{name}.ma.gz"), "rb") as packed, open(path, "wb") as plain:
            shutil.copyfileobj(packed, plain)
        with gzip.open(os.path.join(fixtures, f"{name}.json.gz"), "rt") as held:
            return path, json.load(held)

    source, truth = scene("ma_played_steps")
    turned = truth.pop("5 turned")

    def as_keys():
        """What the log says of keys in place of what plays live."""
        return [*baked, *(line for line in heard if "Rig baked" in line)]

    def layered():
        """The frames the number a layer plays is keyed at, by each layer."""
        tracks = bpy.data.objects["layered"].data.shape_keys.animation_data.nla_tracks
        curves = {track.name: [fc for strip in track.strips for fc in strip.action.layers[0].strips[0].channelbag(strip.action_slot).fcurves] for track in tracks}
        return {name: sorted(round(key.co[0]) for fc in held for key in fc.keyframe_points) for name, held in curves.items()}

    def opened(path):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        del heard[:], baked[:]
        MayaSceneImport().import_scene(path)

    def bent(want, world):
        """The points *want* of a mesh, which stands at *world* (as Maya states a matrix), in the world."""
        return (np.c_[np.array(want), np.ones(len(want))] @ np.reshape(world, (4, 4)))[:, :3]

    def off(truth, stand):
        """How far each mesh, and what rides it, is from Maya's *truth* by *stand* (``(frame) -> (name) ->
        (its matrix, its points in the world)``): ``{its name: the most}`` of each that is."""
        out = {}
        for frame, said in truth.items():
            standing = stand(int(frame.split()[0]))
            for name, world in said["nodes"].items():
                here, points = standing(name)
                want = bent(said["points"][name], world) if name in said["points"] else None
                gaps = [np.abs(np.ravel(here) - world).max()] if want is None else [99.0 if len(points) != len(want) else np.abs(points - want).max()]
                out[name] = max(out.get(name, 0.0), float(max(gaps)))
        return {name: round(by, 4) for name, by in out.items() if by > NEAR}

    def in_blender(frame):
        bpy.context.scene.frame_set(frame)
        graph = bpy.context.evaluated_depsgraph_get()

        def standing(name):
            there = bpy.data.objects[name].evaluated_get(graph)
            world = UP @ np.array(there.matrix_world)
            mesh = np.array([vertex.co for vertex in there.data.vertices]) if there.type == "MESH" else np.zeros((0, 3))
            return world.T, (np.c_[mesh, np.ones(len(mesh))] @ world.T)[:, :3]

        return standing

    def in_maya(text):
        values = ptk.MaEval(text)

        def at(frame):
            values.go(float(frame))

            def standing(name):
                (node,) = text.find(name)
                world = values.world(node)
                shape = next((text.nodes[kid] for kid in node.children if text.nodes[kid].type == "mesh" and not values.get(text.nodes[kid], "intermediateObject")), None)
                return np.reshape(world, (4, 4)), bent(np.array(MaDeforms.points(values, shape))[:, :3], world) if shape is not None else None

            return standing

        return at

    left = {*STILL, *(f"{name}_pin" for name in STILL)}
    opened(source)
    apart = off(truth, in_blender)
    check("each mesh plays as in Maya, and what rides it with it", set(apart) <= left and set(STILL) - {"edges", "slid"} <= set(apart), {name: by for name, by in apart.items() if name not in left})
    said = {name: [line for line in heard if word in line and f"({name}" in line or word in line and f", {name}" in line] for name, word in STILL.items()}
    check("one no shape gives stands still, told of once by its step and what rides it", all(len(rows) == 1 and f"{name}_pin" in rows[0] and "poly" in rows[0] for name, rows in said.items()), said)
    check("nothing is keyed for it", not as_keys(), as_keys())
    keys = {obj.name: obj.data.shape_keys for obj in bpy.data.objects if obj.type == "MESH" and obj.data.shape_keys}
    check("a shape key a number, by its name", {name: sorted(block.name for block in held.key_blocks[1:]) for name, held in keys.items() if name in ("height", "sizes", "vertices", "wired")} == {
        "height": ["height"], "sizes": ["depth", "height", "width"], "vertices": ["translateX", "translateY"], "wired": ["height"],
    }, {name: [block.name for block in held.key_blocks] for name, held in keys.items()})  # fmt: skip
    played = {name: sorted(round(key.co[0]) for fc in AnimUtils.get_fcurves([held]) for key in fc.keyframe_points) for name, held in keys.items() if name in ("height", "steps", "points")}
    check("keyed where the number was", played == {"height": [1, 6, 12], "steps": [1, 5, 9], "points": [1, 1, 6, 6, 12, 12]}, played)
    check("a layer stays one, its own keys on it", layered() == {"BaseAnimation": [1, 12], "more": [1, 8]}, layered())
    driven = {name: sorted({target.id.name for fc in held.animation_data.drivers for variable in fc.driver.variables for target in variable.targets}) for name, held in keys.items() if held.animation_data and held.animation_data.drivers}
    check("or driven by what set it", {name: driven.get(name) for name in ("wired", "of_one_make", "math", "driven", "told", "turned", "raised")} == {**dict.fromkeys(("wired", "of_one_make", "math", "driven", "told"), ["hand"]), "turned": ["free"], "raised": ["free"]}, driven)

    for lap in (1, 2):
        path = os.path.join(tmp, f"home{lap}.ma")
        MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
        text = ptk.MaText.load(path)
        apart = off(truth, in_maya(text))
        check(f"home {lap}: each plays as it did", set(apart) <= left, {name: by for name, by in apart.items() if name not in left})
        graph = MaRigReading(ptk.MaTextScene(text)).graph()
        riding = {record["target"]["id"].rsplit("/", 1)[-1] for record in graph["records"] if record["op"] == "rivet"}
        check(f"home {lap}: what rides each is live", riding == {name for name in truth["1"]["nodes"] if name.endswith("_pin")} and not as_keys(), (sorted(riding), as_keys()))
        opened(path)
        apart = off(truth, in_blender)
        check(f"and back {lap}: each plays as it did", set(apart) <= left, {name: by for name, by in apart.items() if name not in left})
        check(f"and back {lap}: a layer stays one", layered() == {"BaseAnimation": [1, 12], "more": [1, 8]}, layered())

    # ---- a hand's move, where nothing else sets the number --------------------------------------
    opened(source)
    free = bpy.data.objects["free"]
    free["wide"], free["up"] = 3.0, -1.0
    free.update_tag()
    apart = off({"5 turned": turned}, in_blender)
    check("turned by hand, each goes as Maya takes it", set(apart) <= left, {name: by for name, by in apart.items() if name not in left})

    # ---- numbers that act on one another, stand under later steps, or leave a step's law --------
    source, laws = scene("ma_played_laws")
    by_hand, text = laws.pop("hand"), ptk.MaText.load(source)
    stands = {name: ptk.MaEval(text).world(text.find(name)[0]) for name in laws["1"]}
    laws = {frame: {"nodes": stands, "points": {name: held["points"] for name, held in said.items()}} for frame, said in laws.items()}
    ptk.MaUnread.NAMES = len(stands)  # each mesh is named
    opened(source)
    tells = [line for line in heard if "only Maya plays a step of the history" in line]
    for lap in ("there", "home and back"):
        if lap != "there":
            path = os.path.join(tmp, "laws_home.ma")
            opened(source)
            MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
            opened(path)
        apart = off(laws, in_blender)
        check(f"{lap}: each is Maya's, or the number of it that is not is named", len(apart) > 9 and all(any(name in line.split(")")[0] for line in tells) for name in apart), (apart, tells))
        check(f"{lap}: nothing is keyed for it", not as_keys(), as_keys())
        for turned, said in by_hand.items():
            for plug, number in json.loads(turned):
                name, _dot, attr = plug.partition(".")
                obj = bpy.data.objects[name]
                if attr == "ty":
                    obj.location.z = number / 100.0
                else:
                    obj[attr] = float(number)
                obj.update_tag()
            apart = off({"1": {"nodes": {name: stands[name] for name in said}, "points": {name: held["points"] for name, held in said.items()}}}, in_blender)
            check(f"{lap}: by hand each goes as far as Maya takes it", not apart, (turned, apart))
except Exception:
    lines.append("FAIL the suite ran -- " + traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\n".join(lines))
failed = [line for line in lines if line.startswith("FAIL")]
print(f"===RESULT: {'FAIL' if failed or not lines else 'PASS'}===")
sys.stdout.flush()
os._exit(1 if failed or not lines else 0)
