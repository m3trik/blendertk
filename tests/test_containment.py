"""A fault nobody foresaw costs the one owner it was met at (``ptk.Containment``) -- headless test.
Run: blender --background --factory-startup --python blendertk/tests/test_containment.py

A slip of the code's own is raised for one owner: of the rig as it is read off the scene and
built in it, of the scene as it is stated in a file of Maya's, and of that as it is made here.
What the others hold arrives as it does without it.
"""

import gzip
import inspect
import os
import re
import shutil
import sys
import tempfile
import traceback
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
MONO = os.path.dirname(REPO)
for p in (REPO, os.path.join(MONO, "pythontk")):
    if p not in sys.path:
        sys.path.insert(0, p)

lines = []


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail else ''}")


class Slip(AttributeError):
    """A slip of the code's own."""


met = []  # the slips raised of the last asked for: a row whose own is never raised proves nothing


def doubled(cls):
    """The names of *cls*, a class of many parts, that two of them write: of a method the other does
    not call, a value but those *PLACING*, or what an instance holds under a method's name."""
    met, held = [], {}
    for part in cls.__mro__[:-1]:
        source = inspect.getsource(part)
        for name, value in vars(part).items():
            by = held.setdefault(name, part)
            if by is not part and not name.startswith("__") and name != "PLACING" and f"super().{name}(" not in inspect.getsource(by):
                met.append((name, by.__name__, part.__name__))
        met += [(name, part.__name__, "a method") for name in set(re.findall(r"self\.(\w+)(?:: [^=\n]+)? = ", source)) if callable(getattr(cls, name, None))]
    return met


def slipping(owner, method, hit):
    """*method* of the class *owner*, raising where ``hit(its arguments)``."""
    held = getattr(owner, method)
    met.clear()

    def run(self, *args, **kwargs):
        if hit(*args):
            met.append(method)
            raise Slip(method)
        return held(self, *args, **kwargs)

    return mock.patch.object(owner, method, run)


try:
    import bpy
    import pythontk as ptk
    from blendertk.core_utils._core_utils import CoreUtils
    from blendertk.env_utils._node_landing import _NodeLanding
    from blendertk.env_utils.ma_file.ma_making import MaMaking
    from blendertk.env_utils.ma_file.ma_stating import MaStating
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport
    from blendertk.rig_utils._rig_utils import RigUtils
    from blendertk.rig_utils.rig_graph_build import RigGraphBuilder
    from blendertk.rig_utils.rig_graph_extract import RigGraphExtractor

    check("a suite started by hand raises a fault where it is met", ptk.Containment().strict)
    ptk.Containment.strict = False

    def scene():
        """A control; three objects, each held by the one before it; a driver on each of two more."""
        bpy.ops.wm.read_factory_settings(use_empty=True)
        made = {}
        for x, name in enumerate(("ctrl", "a", "b", "c", "dial", "knob")):
            made[name] = bpy.data.objects.new(name, None)
            made[name].location = (float(x), 0.0, 0.0)
            bpy.context.scene.collection.objects.link(made[name])
        for of, into in ("ctrl", "a"), ("a", "b"), ("b", "c"):
            RigUtils.child_of(made[into], made[of])
        for name, by in ("dial", 2), ("knob", 3):
            RigUtils.add_transform_driver(made[name], "location", 1, made["ctrl"], "LOC_X", space="LOCAL_SPACE", expression=f"v * {by}.0", var_name="v")
        bpy.context.view_layer.update()
        return made

    def read(*slip):
        """The graph with that slip, or none; the parts its plan builds; its faults."""
        extractor = RigGraphExtractor()
        with slipping(*slip) if slip else mock.MagicMock():
            graph = ptk.RigGraph.from_dict(extractor.extract())
        plan = ptk.RigPlanner.plan(graph, ptk.RigCapability.from_dict(ptk.MaRigBuilder.capability()))
        return graph, {part for one in plan.build for part in graph.record(one).driven_parts()}, extractor.faults.left

    for part in RigGraphBuilder, RigGraphExtractor:
        check(f"{part.__name__}: no name of its parts is written twice", doubled(part) == [], doubled(part))

    # ---- read off the scene
    scene()
    whole = read()[1]
    check("the scene's rig is read whole", len(whole) == 5, whole)
    for name, slip, lost in (
        ("a constraint unread costs what it holds", (RigGraphExtractor, "_read_constraints", lambda owner, *_a: owner.name == "b"), {"/b"}),
        ("a driver unread costs what it moves", (RigGraphExtractor, "_over_plugs", lambda expr, _variables: "2" in expr), {"/dial"}),
        ("a slip as one's drivers are gathered costs those", (RigGraphExtractor, "_read_drivers", lambda obj: obj.name == "dial"), {"/dial"}),
        ("a slip in what may be a mechanism costs nothing", (RigGraphExtractor, "_read_skin", lambda obj: obj.name == "b"), set()),
    ):
        graph, parts, left = read(*slip)
        unread = [record for record in graph.records if record.params.get("unread")]
        check(name, whole - parts == lost, whole - parts)
        check(f"{name}: the graph says so", graph.problems() == [] and graph.coverage()["unaccounted"] == 0 and bool(unread) == bool(lost) and len(left) == 1, (graph.problems(), left))

    # Those of what an object draws and wears are left with it, each said.
    lamp = bpy.data.objects.new("lamp", bpy.data.lights.new("lamp", "POINT"))
    bpy.context.scene.collection.objects.link(lamp)
    held = lamp.data.driver_add("energy").driver
    held.type, held.expression = "SCRIPTED", "frame * 2.0"
    bpy.context.view_layer.update()
    graph, _parts, left = read(RigGraphExtractor, "_read_drivers", lambda obj: obj.name == "lamp")
    unread = [record.params.get("node") or record.target for record in graph.records if record.params.get("unread")]
    check("a slip as a light's drivers are gathered leaves its number's said", len(unread) == 1 and len(left) == 1, (unread, left))

    # ---- built in the scene
    ids = ("a", "b", "c")
    graph = {
        "version": 1,
        "source": {"app": "blender", "up_axis": "z", "linear_unit": "m"},
        "nodes": [{"id": f"/{name}", "path": name, "kind": "transform", "rest": {"origin": [0, 0, 0]}} for name in ("ctrl", *ids)],
        "records": [
            {"id": f"r_{into}", "shape": "transform", "op": "blend", "target": {"id": f"/{into}", "channels": ["translate"]}, "sources": [{"role": "space", "id": f"/{of}"}], "params": {}}
            for of, into in zip(("ctrl", *ids), ids)
        ],
    }

    def built(error):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        objects = [bpy.data.objects.new(name, None) for name in ("ctrl", *ids)]
        for obj in objects:
            bpy.context.scene.collection.objects.link(obj)
        held = RigGraphBuilder._build_blend

        def run(self, record, params):
            if record.id == "r_b":
                raise error
            return held(self, record, params)

        with mock.patch.object(RigGraphBuilder, "_build_blend", run):
            result = ptk.RigTransfer.apply({"graph": graph}, RigGraphBuilder(), objects)
        return sorted(result["built"]), {e["record"]: e["reason"] for e in result["report"] if e["kind"] == "failed"}

    for name, error, stand, why in (
        ("a slip as one record is built costs that one", Slip("no bone"), ["r_a", "r_c"], "fault"),
        ("a refusal costs its rig", ptk.RigRefusal("nothing builds it"), [], "builder_raised"),
    ):
        got = built(error)
        check(name, got == (stand, {"r_b": why}), got)

    # ---- stated in a file, and made of it
    def stage():
        """Two boxes that move, each in a material of its own, one bent by a shape key; a camera and
        a light that move and play; and one more held by the first box."""
        bpy.ops.wm.read_factory_settings(use_empty=True)
        for x, name in enumerate(("box", "ball")):
            bpy.ops.mesh.primitive_cube_add(location=(3.0 * x, 0.0, 0.0))
            obj = bpy.context.object
            obj.name = obj.data.name = name
            obj.data.materials.append(bpy.data.materials.new(f"{name}_mat"))
            obj["note"] = name
            obj.shape_key_add(name="Basis")
            obj.shape_key_add(name=f"{name}_up").data[0].co.z += 1.0
        for name, data in ("cam", bpy.data.cameras.new("cam")), ("sun", bpy.data.lights.new("sun", "SUN")), ("held", None):
            obj = bpy.data.objects.new(name, data)
            bpy.context.scene.collection.objects.link(obj)
        RigUtils.child_of(obj, bpy.data.objects["box"])
        for name, path, held in ("box", "location", None), ("ball", "location", None), ("cam", "lens", "data"), ("sun", "energy", "data"):
            owner = bpy.data.objects[name] if held is None else bpy.data.objects[name].data
            for frame, value in (1, 1.0), (20, 40.0):
                setattr(owner, path, value if held else (value, 0.0, 0.0))
                owner.keyframe_insert(path, frame=frame)
        bpy.context.scene.frame_start, bpy.context.scene.frame_end = 1, 20
        bpy.context.scene.frame_set(1)

    folder = ptk.TempArtifacts("btk_containment").dir_path()

    def state(name="whole", *slips):
        """The name of each node the file holds, less the number Maya tells its own apart by; the file."""
        path = os.path.join(folder, f"{name}.ma")
        stage()
        with slipping(*slips) if slips else mock.MagicMock():
            MaStating.save(path)
        text = ptk.MaText.load(path)
        return {node.name.rpartition("|")[2].rstrip("0123456789") for node in text.nodes.values()}, path

    whole, path = state()
    check("the scene is stated whole", {"boxShape", "ballShape", "camShape", "sunShape", "box_mat", "ball_translateX", "held_offsetMatrix"} <= whole, sorted(whole))
    for name, slips, lost in (
        ("a node", (MaStating, "_node", lambda node: node.name == "box"), set()),
        ("a node's place", (MaStating, "_channels", lambda node, _made: node.name == "box"), set()),
        ("what a node draws", (MaStating, "_draw", lambda node, _made: node.name == "box"), {"boxShapeOrig", "box_mat"}),
        ("what bends a mesh", (MaStating, "moved_by", lambda _made, _shape, _held, _last, obj, *_a: obj.name == "box"), set()),
        ("a node's motion", (MaStating, "_key_motion", lambda node, _made: node.name == "ball"), set()),  # its keys by hand are stated apart
        ("the motion another follows", (MaStating, "_key_motion", lambda node, _made: node.name == "box"), {"held_offsetMatrix"}),
        ("a material", (MaStating, "_shade", lambda mat: mat.name == "box_mat"), {"box_mat"}),
        ("a lens", (MaStating, "_lens", lambda held, _obj: held.name == "cam"), {"camShape_focalLength"}),
        ("a light's own", (MaStating, "_light_own", lambda _shape, held: held.name == "sun"), set()),
        ("a light", (ptk.MaLanding, "_light", lambda node, _said: node.name == "sun"), {"sunShape_intensity"}),
        ("the whole rig", (ptk.MaLanding, "_rig", lambda _rig: True), {"held_offsetMatrix"}),
    ):
        had = state(name.replace(" ", "_"), *slips)[0]
        gone = whole - had
        check(f"stated without {name}: the slip is met", slips[1] in met)
        check(f"stated without {name}: the rest is there", lost <= gone and all(part.startswith(("box", "cam", "sun", "held_offset", "ball_translateZ")) for part in gone), sorted(gone))
        check(f"stated without {name}: each node is", {"box", "ball", "cam", "sun", "held"} <= had, sorted(gone))
        check(f"stated without {name}: what it no longer follows it plays", ("held_offsetMatrix" in had) != ("held_translateX" in had), sorted(had - whole))

    def made(*slips):
        """What stands in the scene that file is made in: each object by its type, what it draws
        and wears, its motion, and every data-block there is."""
        bpy.ops.wm.read_factory_settings(use_empty=True)
        with slipping(*slips) if slips else mock.MagicMock():
            MaMaking.land(ptk.MaReading(path).nodes)
        out = {}
        for obj in bpy.data.objects:
            out[obj.name, "type"], out[obj.name, "note"] = obj.type, obj.get("note")
            out[obj.name, "mats"] = [slot.material.name for slot in obj.material_slots if slot.material]
            out[obj.name, "keys"] = len(obj.data.shape_keys.key_blocks) if getattr(obj.data, "shape_keys", None) else 0
            bpy.context.scene.frame_set(20)
            out[obj.name, "at"] = tuple(round(v, 3) for v in obj.matrix_world.translation)
        return out, sorted(f"{type(data).__name__} {data.name}" for data in bpy.data.user_map())

    whole, blocks = made()
    check("the file is made whole", whole["box", "keys"] == 2 and whole["box", "at"] == (40.0, 0.0, 0.0) and whole["box", "mats"] == ["box_mat"], whole)
    for name, slips, lost in (
        ("what a node draws", (MaMaking, "_data", lambda uid: at["|box"] == uid), {("box", "type"), ("box", "mats"), ("box", "keys")}),
        ("what bends it", (MaMaking, "_fit_out", lambda obj, _uid: obj.name == "box"), {("box", "keys")}),
        ("its properties", (MaMaking, "_own", lambda held, _uid, drawn=False: held.name == "box" and not drawn), {("box", "note")}),
        ("a material's values", (MaMaking, "_shade", lambda mat, _node: mat.name == "box_mat"), set()),
        ("a node's place", (_NodeLanding, "_hang", lambda _uid, obj: obj.name == "box"), set()),
        ("a node's motion", (_NodeLanding, "_play_node", lambda _bag, held, *_a: held.name == "box"), {("box", "at")}),
    ):
        at = {node.path: uid for uid, node in ptk.MaReading(path).nodes.nodes.items()}
        had, left = made(*slips)
        check(f"made without {name}: the slip is met", slips[1] in met)
        check(f"made without {name}: the rest is there", {key for key in whole if had.get(key) != whole[key]} == lost, {key: had.get(key) for key in whole if had.get(key) != whole[key]})
        check(f"made without {name}: nothing of the first pass is left", set(left) <= set(blocks), sorted(set(left) - set(blocks)))

    # ---- a file that lands, or fails to, while a person edits
    joints = os.path.join(tempfile.mkdtemp(prefix="btk_containment_"), "joints.ma")
    with gzip.open(os.path.join(MONO, "pythontk", "tests", "fixtures", "ma_on_joints.ma.gz"), "rb") as packed, open(joints, "wb") as plain:
        shutil.copyfileobj(packed, plain)

    def stands():
        """The mode a person is in, what they work on, what is selected, and what the scene holds."""
        active = bpy.context.view_layer.objects.active
        return bpy.context.mode, active.name, [obj.name for obj in bpy.context.selected_objects], len(bpy.data.objects), len(bpy.data.armatures)

    for mode in "EDIT", "POSE":
        for method in None, "rests":
            bpy.ops.wm.read_factory_settings(use_empty=True)
            arm = bpy.data.objects.new("arm", bpy.data.armatures.new("arm"))
            bpy.context.scene.collection.objects.link(arm)
            bpy.context.view_layer.objects.active = arm
            arm.select_set(True)
            bpy.ops.object.mode_set(mode="EDIT")
            arm.data.edit_bones.new("bone").tail = (0, 0, 1)
            if mode == "POSE":
                bpy.ops.object.mode_set(mode=mode)
            CoreUtils.undo_push("as it was")
            was = stands()
            try:
                with slipping(_NodeLanding, method, lambda *_args: True) if method else mock.MagicMock():
                    MayaSceneImport(log_level="ERROR").import_scene(joints, use_cache=False)
                how = "lands"
            except Slip:
                how = "fails"
            now = stands()
            check(f"in {mode} mode, a file that {how} leaves a person where they were", how == ("fails" if method else "lands") and now[:3] == was[:3], (how, was, now))
            check(f"in {mode} mode, a file that {how} {'leaves nothing' if method else 'is there'}", (now[3:] == was[3:]) == bool(method), (was, now))
            if not method:
                bpy.ops.ed.undo()
                check(f"in {mode} mode, one undo takes the file away and no more", stands() == was, (was, stands()))
    shutil.rmtree(os.path.dirname(joints), ignore_errors=True)

except Exception:
    lines.append("FAIL SETUP | " + traceback.format_exc().replace("\n", " / "))

good = sum(1 for line in lines if line.startswith("OK"))
print("\n".join(lines))
print(f"===RESULT: {'PASS' if good == len(lines) else 'FAIL'}=== ({good}/{len(lines)})")
sys.stdout.flush()
os._exit(0 if good == len(lines) else 1)
