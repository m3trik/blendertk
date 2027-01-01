"""blendertk FBX landing test: every node of an FBX stands and plays where the file
says, over Blender's compiled importer, which reads that in part.

Run: blender --background --factory-startup --python blendertk/tests/test_fbx_landing.py

Added: 2026-12-15 (``import_fbx`` moved from Blender's Python importer, and the ten
corrections of it, to ``wm.fbx_import``). Each file is built by hand
(``upstream_patches._FbxSheet``): Blender's writer states no pivot, no ease and no
joint that sets its parent's scale aside. Maya's own files are the transfer matrix's
(``m3trik/tests/rig_transfer``); what a file says is ``ptk.FbxNodes``', pinned in
pythontk.
"""

import logging
import math
import os
import shutil
import sys
import tempfile
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
MONO = os.path.dirname(REPO)
for p in (REPO, os.path.join(MONO, "pythontk")):
    if p not in sys.path:
        sys.path.insert(0, p)

import bpy  # noqa: E402
import pythontk as ptk  # noqa: E402 -- after the sibling paths above

from blendertk.anim_utils._anim_utils import AnimUtils  # noqa: E402
from blendertk.env_utils import upstream_patches as fixtures  # noqa: E402
from blendertk.env_utils.fbx_utils import FbxUtils  # noqa: E402
from blendertk.mat_utils._mat_utils import MatUtils  # noqa: E402

lines = []
tmp = tempfile.mkdtemp(prefix="btk_fbx_landing_")


def check(name, cond, detail=""):
    lines.append(
        f"{'OK  ' if cond else 'FAIL'} {name}"
        f"{(' | ' + str(detail)) if detail else ''}"
    )


class Said(logging.Handler):
    """What an import logs, each line led by its level."""

    def __init__(self):
        super().__init__()
        self.lines = []

    def emit(self, record):
        self.lines.append(f"{record.levelname} {record.getMessage()}")


def imported(sheet, name, **options):
    """The objects ``import_fbx`` makes of *sheet*'s file in an empty scene, by name."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    path = sheet.write(os.path.join(tmp, f"{name}.fbx")) if not isinstance(sheet, str) else sheet
    return {o.name: o for o in FbxUtils.import_fbx(path, **options)}


def channels(*objects):
    """``{(path, index): fcurve}`` of what *objects* play."""
    return {(fc.data_path, fc.array_index): fc for fc in AnimUtils.get_fcurves(list(objects))}


def keyed_at(curve):
    return [round(t, 3) for t in AnimUtils.key_times(curve)]



def landed():
    """Every check of a file our reader reads."""
    # ---- what is drawn is where the file says, at every frame ---------------
    sheet = fixtures._played_sheet()
    made = imported(sheet, "played")
    nodes = ptk.FbxNodes.load(os.path.join(tmp, "played.fbx"))
    misses = sheet.misses(nodes, made.values(), fixtures._SHEET_FRAMES)
    for name, case in (
        ("turned", "a node turned about pivots, after a turn of its own, in an order of its own"),
        ("stepped", "steps, steps ahead, and a weighted curve that repeats past both its ends"),
        ("held", "what hangs on a frozen locator"),
        ("skin", "a skin on a chain bound before its group grew, a joint of it compensated and sliding"),
    ):
        check(f"{case} plays where the file says", misses[name] < 2e-5, f"{misses[name]:.6f} m off")

    # ---- each channel on its own keys, in the file's order and modes --------
    stepped = channels(made["stepped"])
    own = {index: keyed_at(fc) for (_path, index), fc in stepped.items()}
    check(
        "a channel keeps its own keys, not its object's",
        own[0] == [1.0, 10.0, 20.0] and own[1] == [10.0, 15.0, 20.0],
        own,
    )
    check(
        "a channel the file keys nowhere arrives with no curve",
        set(stepped) == {("location", 0), ("location", 1), ("location", 2)},
        sorted(stepped),
    )
    modes = [k.interpolation for k in stepped["location", 0].keyframe_points]
    check("a held step stays a step", modes[:2] == ["CONSTANT", "CONSTANT"], modes)

    # ---- the skeleton: lengths, glue, the scale a joint sets aside ----------
    rig = made["grown"]
    bones = {b.name: b for b in rig.data.bones}
    check("a group over joints is their armature, by its own name", rig.type == "ARMATURE" and "Armature" not in made)
    check(
        "a joint that sets its parent's scale aside is a bone that does, the rest as before",
        (bones["lower"].inherit_scale, bones["tip"].inherit_scale) == ("NONE", "FULL"),
        {name: bone.inherit_scale for name, bone in bones.items()},
    )
    check("a joint that slides is held to its parent's end by nothing", not bones["lower"].use_connect)
    check(
        "a bone is as long as its joint is from the next",
        all(abs(bones[name].length - 10.0) < 1e-4 for name in ("upper", "lower")),
        {name: bone.length for name, bone in bones.items()},
    )

    # Bug/Fixed 2026-12-14 over Blender's older importer: a group at the origin over
    # joints 7 m off was a bone 7 m long, and each childless joint under it as long.
    apart = fixtures._FbxSheet()
    drivers = apart.node("drivers", under=apart.node("base", "LimbNode", apart.node("rig"), {"Size": 50.0}))
    apart.node("driver", "LimbNode", drivers, {"Size": 50.0}, Lcl_Translation=(0.0, 0.0, 700.0))
    chain = apart.node("chain", "LimbNode", drivers, Lcl_Translation=(0.0, 0.0, 700.0))
    apart.node("chain_end", "LimbNode", chain, Lcl_Translation=(0.0, 4.0, 0.0))
    made = imported(apart, "apart")
    lengths = {b.name: round(b.length, 4) for b in made["rig"].data.bones}
    check(
        "a joint far from its group is as long as it is drawn wide, the group as its shortest, a chain as it stands",
        {name: lengths.get(name) for name in ("drivers", "driver", "chain", "chain_end")}
        == {"drivers": 3.0, "driver": 3.0, "chain": 4.0, "chain_end": 4.0},
        lengths,
    )

    # A joint with a turn past its own (Maya's *Rotate Axis* is an FBX's *PostRotation*): what the
    # landing asks of a rig there an FBX's nodes had no answer to, and no file with one came in
    # (2026-12-30).
    tilted = fixtures._FbxSheet()
    upper = tilted.node(
        "upper", "LimbNode", tilted.node("arm"), RotationActive=1, PostRotation=(20.0, 0.0, 40.0), Lcl_Rotation=(0.0, 30.0, 0.0)
    )
    tilted.node("lower", "LimbNode", upper, Lcl_Translation=(10.0, 0.0, 0.0))
    made = imported(tilted, "tilted")
    bpy.context.view_layer.update()
    stood = ptk.FbxNodes.load(os.path.join(tmp, "tilted.fbx"))
    by_name = {node.name: uid for uid, node in stood.nodes.items()}
    gap = max(
        math.dist((made["arm"].matrix_world @ made["arm"].pose.bones[name].matrix).translation, (stood.upright @ stood.world(by_name[name]))[:3, 3])
        for name in ("upper", "lower")
    )
    check("a joint its file turns about axes of its own stands where the file says, what hangs on it too", gap < 1e-6, gap)

    # A solver chain no skin reads, stretched where the file stands (a Tube Rig's
    # proxy chain, sent as a still): its stretch is its scale, not its rest length,
    # which Spline IK multiplied by it again, 9 cm off (2026-12-15).
    long = fixtures._FbxSheet()
    first = long.node("first", "LimbNode", long.node("solver"), Lcl_Scaling=(1.5, 1.0, 1.0))
    second = long.node(
        "second", "LimbNode", first, Lcl_Translation=(10.0, 0.0, 0.0), Lcl_Rotation=(0.0, 0.0, 30.0),
        Lcl_Scaling=(1.5, 1.0, 1.0), InheritType=2,
    )
    long.node("third", "LimbNode", second, Lcl_Translation=(10.0, 0.0, 0.0), InheritType=2)
    solver = imported(long, "long")["solver"]
    bpy.context.view_layer.update()
    stood = ptk.FbxNodes.load(os.path.join(tmp, "long.fbx"))
    by_name = {node.name: uid for uid, node in stood.nodes.items()}
    gap = max(
        math.dist(
            (solver.matrix_world @ solver.pose.bones[name].matrix).translation,
            (stood.upright @ stood.world(by_name[name]))[:3, 3],
        )
        for name in ("first", "second", "third")
    )
    check(
        "a stretched chain no skin reads rests as long as its joints are apart, its stretch in its scale",
        [round(solver.data.bones[n].length, 4) for n in ("first", "second")] == [10.0, 10.0]
        and [round(max(solver.pose.bones[n].scale), 4) for n in ("first", "second")] == [1.5, 1.5]
        and gap < 1e-6,
        ([solver.data.bones[n].length for n in ("first", "second")], [list(b.scale) for b in solver.pose.bones], gap),
    )

    # ---- a node's own turn order, under another (the scene's own axes are the file's turned)
    ordered = fixtures._FbxSheet()
    spun = ordered.mesh("spun", ordered.node("holder"), RotationOrder=4)
    ordered.key(spun, "Lcl Rotation", "X", ((1, 0.0), (20, 70.0), (40, 10.0)))
    ordered.key(spun, "Lcl Rotation", "Z", ((5, 0.0), (30, -720.0)), ordered.EASE)
    spun = imported(ordered, "ordered")["spun"]
    turns = {index: keyed_at(fc) for (_path, index), fc in channels(spun).items()}
    whole = channels(spun)["rotation_euler", 2].evaluate(30.0)
    check(
        "a node turns in the file's order, each axis on its own keys, whole turns whole",
        spun.rotation_mode == "ZXY" and turns == {0: [1.0, 20.0, 40.0], 2: [5.0, 30.0]}
        and abs(whole + 4.0 * math.pi) < 1e-4,
        (spun.rotation_mode, turns, whole),
    )

    # ---- a root stands up in its own slot where the file's axes are its scene's own (one
    # of Maya's): its rotation is as it was set there. Where its writer turned the scene
    # into the file's axes (Blender's), the root holds that turn, and returns as the scene
    # had it. Added: 2026-12-19 ------------------------------------------------
    stands = {}
    for original, rest in ((1, 0.0), (-1, -90.0)):
        stood = fixtures._FbxSheet(original_up=original)
        root = stood.mesh("root", Lcl_Rotation=(rest, 0.0, 0.0))
        stood.key(root, "Lcl Rotation", "Y", ((1, 0.0), (30, 720.0)), stood.EASE)
        root = imported(stood, f"stood_{original + 1}")["root"]
        stands[original] = (
            root.rotation_mode,
            [round(a, 4) for a in root.rotation_euler],
            [round(a, 4) for a in root.delta_rotation_euler],
            {index: (keyed_at(fc), round(fc.evaluate(30.0), 4)) for (path, index), fc in channels(root).items() if path == "rotation_euler"},
        )
    quarter, whole = round(math.pi / 2, 4), round(4.0 * math.pi, 4)
    check(
        "a root of a file in its scene's own axes stands up in its delta rotation, its turn as it was set",
        stands[1] == ("XYZ", [0.0, 0.0, 0.0], [quarter, 0.0, 0.0], {1: ([1.0, 30.0], whole)}),
        stands[1],
    )
    check(
        "one its writer turned into the file's axes returns as its scene had it, whole turns whole",
        stands[-1] == ("XYZ", [0.0, 0.0, 0.0], [0.0, 0.0, 0.0], {2: ([1.0, 30.0], whole)}),
        stands[-1],
    )

    # ---- takes, at the file's own rate --------------------------------------
    for rate, want in ((23.976, (24, 1.001)), (29.97, (30, 1.001)), (25.0, (25, 1.0))):
        timed = fixtures._FbxSheet(fps=rate)
        timed.key(timed.mesh("timed"), "Lcl Translation", "X", ((1, 0.0), (48, 10.0)))
        made = imported(timed, "timed")
        render = bpy.context.scene.render
        keys = keyed_at(channels(made["timed"])["location", 0])
        check(
            f"a file at {rate} frames a second plays at that rate, its keys on their frames",
            render.fps == want[0] and abs(render.fps_base - want[1]) < 1e-3 and keys == [1.0, 48.0],
            f"{render.fps} / {render.fps_base:.5f} {keys}",
        )

    # ---- a scene that holds work keeps its rate; what comes in keeps its speed
    paced = fixtures._FbxSheet(fps=30.0)
    runner = paced.mesh("runner")
    paced.key(runner, "Lcl Translation", "X", ((0, 0.0), (15, 8.0), (45, 2.0)), paced.EASE)
    paced.key(runner, "Visibility", "Visibility", ((0, 1.0), (30, 0.0)))
    path = paced.write(os.path.join(tmp, "paced.fbx"))
    for adopt, want in ((None, (24, [0.0, 12.0, 36.0], [0.0, 24.0])), (True, (30, [0.0, 15.0, 45.0], [0.0, 30.0]))):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.context.scene.render.fps = 24
        bpy.ops.mesh.primitive_cube_add()
        (made,) = [o for o in FbxUtils.import_fbx(path, adopt_rate=adopt) if o.name == "runner"]
        keys = channels(made)
        got = (bpy.context.scene.render.fps, keyed_at(keys["location", 0]), keyed_at(keys["hide_viewport", 0]))
        check(f"a file of another rate in a scene that holds work (adopt_rate={adopt})", got == want, got)

    library = fixtures._FbxSheet()
    walker = library.mesh("walker")
    library.key(walker, "Lcl Translation", "X", ((1, 0.0), (10, 10.0)), take="walk")
    library.key(walker, "Lcl Translation", "X", ((1, 50.0), (10, 90.0)), take="run")
    made = imported(library, "library")
    playing = made["walker"].animation_data.action
    check(
        "of takes that disagree one plays, and its action is named for the take",
        playing.name == "walker|walk" and abs(channels(made["walker"])["location", 0].evaluate(10) - 0.1) < 1e-6,
        playing.name,
    )

    # ---- cameras, lights, what is hidden ------------------------------------
    seen = fixtures._FbxSheet()
    seen.node("wide", "Camera", attribute={"CameraProjectionType": 1, "OrthoZoom": 5.0, "NearPlane": 10.0})
    seen.node("lamp", "Light", attribute={"LightType": 2, "CastShadows": 0, "Intensity": 100.0})
    seen.node("lit", "Light", attribute={"LightType": 2, "CastShadows": 1, "Intensity": 100.0})
    seen.node("bone", "LimbNode", seen.node("away", Visibility=0.0))
    made = imported(seen, "seen")
    wide = made["wide"].data
    check(
        "an orthographic camera is as wide as its zoom states",
        wide.type == "ORTHO" and abs(wide.ortho_scale - 1.5) < 1e-4 and abs(wide.clip_start - 0.1) < 1e-6,
        (wide.type, wide.ortho_scale, wide.clip_start),
    )
    check(
        "a light casts a shadow where the file says it does",
        (made["lamp"].data.use_shadow, made["lit"].data.use_shadow) == (False, True),
    )
    check("a hidden group of joints is a hidden armature", made["away"].type == "ARMATURE" and made["away"].hide_viewport)

    # Bug/Fixed 2026-12-16: a hose's inner joints, which hang under a group Maya hides,
    # all stood on screen, and the group between joints was drawn as a bone.
    inner = fixtures._FbxSheet()
    root = inner.node("root", "LimbNode", inner.node("hose"))
    inner.node("skin_joint", "LimbNode", root, Lcl_Translation=(10.0, 0.0, 0.0))
    inner.node("inner_joint", "LimbNode", inner.node("off", under=root, Visibility=0.0))
    inner.node("held", "LimbNode", inner.node("between", under=root))
    made = imported(inner, "inner")
    concealed = {b.name for b in made["hose"].pose.bones if (b.hide if hasattr(b, "hide") else b.bone.hide)}
    check(
        "a joint the file hides is hidden, and a group among joints is drawn as none",
        concealed == {"off", "inner_joint", "between"},
        concealed,
    )

    # ---- how clear a plain material is --------------------------------------
    made = imported(fixtures._clear_sheet(), "clear")
    alphas = {
        name: round(MatUtils._principled_node(made[name].material_slots[0].material).inputs["Alpha"].default_value, 4)
        for name in ("clear", "stated", "solid")
    }
    check("a plain material is as clear as its file says", alphas == {"clear": 0.4, "stated": 0.4, "solid": 1.0}, alphas)

    # ---- the import's own options -------------------------------------------
    made = imported(sheet, "played", use_anim=False)
    check("use_anim off plays nothing", not bpy.data.actions and not channels(*made.values()))
    made = imported(sheet, "played", anim_offset=10.0)
    check(
        "anim_offset moves every key",
        keyed_at(channels(made["stepped"])["location", 0]) == [11.0, 20.0, 30.0],
        keyed_at(channels(made["stepped"])["location", 0]),
    )
    made = imported(seen, "seen", global_scale=10.0)
    wide = made["wide"].data
    check(
        "global_scale grows a camera's view with the scene",
        abs(wide.ortho_scale - 15.0) < 1e-3 and abs(wide.clip_start - 1.0) < 1e-5,
        (wide.ortho_scale, wide.clip_start),
    )
    made = imported(sheet, "played", ignore_leaf_bones=True)
    check(
        "a last joint that deforms nothing is left out when asked, one that does is kept",
        "tip" in made["grown"].data.bones,
        [b.name for b in made["grown"].data.bones],
    )
    made = imported(sheet, "played", automatic_bone_orientation=True)
    misses = sheet.misses(nodes, made.values(), fixtures._SHEET_FRAMES)
    up = made["grown"].data.bones["upper"]
    toward = (made["grown"].data.bones["lower"].head_local - up.head_local).normalized()
    check(
        "bones pointed at their children deform the same",
        misses["skin"] < 2e-5 and (up.tail_local - up.head_local).normalized().dot(toward) > 0.9999,
        misses["skin"],
    )

    owned = fixtures._FbxSheet()
    owned.node("part")
    owned.objects.children[0].children[0].p("owner", "KString", "", "U", "a person")
    made = imported(owned, "owned")
    check("a person's property arrives, and nothing this import marked", set(made["part"].keys()) == {"owner"}, list(made["part"].keys()))
    made = imported(owned, "owned", use_custom_props=False)
    check("use_custom_props off leaves it out", not made["part"].keys(), list(made["part"].keys()))
    made = imported(owned, "owned", use_image_search=True, colors_type="SRGB")
    check("an older importer's option is still taken", "part" in made)

    # ---- nothing of the import is left behind -------------------------------
    made = imported(sheet, "played")
    left = [o.name for o in bpy.data.objects if ptk.FbxMedia.NODE_ID in o.keys()]
    left += [b.name for o in made.values() if o.type == "ARMATURE" for b in o.pose.bones if ptk.FbxMedia.NODE_ID in b.keys()]
    check("no mark of the import is left on a node or a bone", not left, left)
    turn = made["turned"].matrix_world.to_euler()
    check("the scene is upright: the file's Y is up", math.isclose(made["frozen"].location.y, -0.5, abs_tol=1e-6), turn)


try:
    landed()

    # ---- files read by Blender's importer alone -----------------------------
    text = os.path.join(tmp, "text.fbx")
    with open(text, "w", encoding="ascii") as fh:
        fh.write(
            "; FBX 7.4.0 project file\n"
            "FBXHeaderExtension:  {\n\tFBXHeaderVersion: 1003\n\tFBXVersion: 7400\n}\n"
            "Objects:  {\n"
            '\tGeometry: 2, "Geometry::plate", "Mesh" {\n'
            "\t\tVertices: *9 {\n\t\t\ta: 0,0,0,1,0,0,1,1,0\n\t\t}\n"
            "\t\tPolygonVertexIndex: *3 {\n\t\t\ta: 0,1,-3\n\t\t}\n\t}\n"
            '\tModel: 1, "Model::plate", "Mesh" {\n\t\tVersion: 232\n\t}\n}\n'
            'Connections:  {\n\tC: "OO",1,0\n\tC: "OO",2,1\n}\n'
        )
    said, told = Said(), logging.getLogger("btk_fbx_landing_text")
    told.addHandler(said)
    told.propagate = False
    made = imported(text, "text", logger=told)
    check("an ASCII file imports", [len(o.data.vertices) for o in made.values() if o.type == "MESH"] == [3], list(made))
    check(
        "and a warning says whose reading it is",
        any(line.startswith("WARNING") and "Blender's importer alone" in line for line in said.lines),
        said.lines,
    )

except Exception as e:
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

ok = all(line.startswith("OK") for line in lines)
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
