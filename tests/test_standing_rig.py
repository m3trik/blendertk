# coding=utf-8
"""What a rig plays lands standing, and is keyed only where the rig is not built.

A node a record of a scene of Maya's moves was worked out on every frame as it landed, for keys
the build then muted and deleted: most of the time a large rig took to read. It stands where the
file was saved now, and is worked out where its record falls (refused, failed, or built and not
standing where Maya's does): for what fell alone, each frame gone to once for all that fell
together, and before what follows it is measured again.

Where each node stands on every frame is asked of the file itself (``ptk.MaNodes``).

Run: blender -b --factory-startup --python blendertk/tests/test_standing_rig.py
"""

import math
import os
import shutil
import sys
import tempfile
import traceback
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
for _path in (HERE, *(os.path.join(ROOT, _repo) for _repo in ("pythontk", "uitk", "blendertk"))):
    sys.path.insert(0, _path)

lines = []


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}" + (f" -- {detail}" if detail != "" and not cond else ""))


#: A control that moves and turns; ``a`` held by it at an offset, ``b`` by ``a``, ``c`` by ``b``; a joint
#: turned with it, its end under it, and one under that ``c`` moves; ``apart``, held by a node of its own; a number, a switch and a size
#: the control's channels set; a light, which another step makes of what lands, and a camera, its lens
#: set too.
SCENE = """//Maya ASCII 2025 scene
requires maya "2025";
currentUnit -l centimeter -a degree -t film;
createNode transform -n "ctrl";
createNode transform -n "a";
    setAttr ".t" -type "double3" 3 1 0;
createNode transform -n "b";
createNode transform -n "c";
createNode joint -n "hip";
    setAttr ".t" -type "double3" 0 4 0;
createNode joint -n "knee" -p "hip";
    setAttr ".t" -type "double3" 0 -3 0;
createNode joint -n "shin" -p "knee";
    setAttr ".t" -type "double3" 0 -2 0;
createNode transform -n "alone";
createNode transform -n "apart";
createNode transform -n "dial";
    addAttr -ci true -k true -sn "fk" -ln "fk" -at "double";
    setAttr -k on ".fk";
createNode nurbsCurve -n "dialShape" -p "dial";
    setAttr -k off ".v";
    setAttr ".cc" -type "nurbsCurve" 1 1 0 no 3 2 0 1 2 0 0 0 1 0 0;
createNode transform -n "grown";
createNode transform -n "leaf" -p "grown";
    setAttr ".t" -type "double3" 4 0 0;
createNode parentConstraint -n "a_held" -p "a";
    setAttr ".tg[0].tot" -type "double3" 3 1 0;
createNode pointConstraint -n "b_held" -p "b";
createNode parentConstraint -n "c_held" -p "c";
createNode orientConstraint -n "hip_held" -p "hip";
createNode pointConstraint -n "shin_held" -p "shin";
    setAttr ".tg[0].tot" -type "double3" 0 -4 0;
createNode pointConstraint -n "apart_held" -p "apart";
createNode transform -n "lamp";
createNode pointLight -n "lampShape" -p "lamp";
    setAttr -k off ".v";
createNode transform -n "eye";
createNode camera -n "eyeShape" -p "eye";
    setAttr -k off ".v";
createNode pointConstraint -n "lamp_held" -p "lamp";
createNode pointConstraint -n "eye_held" -p "eye";
createNode multiplyDivide -n "half";
    setAttr ".i2" -type "float3" 0.5 10 1;
createNode multiplyDivide -n "sized";
    setAttr ".i2" -type "float3" 0.25 0.25 0.25;
createNode condition -n "shown";
    setAttr ".op" 2;
    setAttr ".st" 5;
    setAttr ".ct" -type "float3" 1 0 0;
    setAttr ".cf" -type "float3" 0 1 1;
createNode animCurveTL -n "ctrl_tx";
    setAttr -s 3 ".ktv[0:2]"  1 1 12 9 24 3;
createNode animCurveTA -n "ctrl_rz";
    setAttr -s 2 ".ktv[0:1]"  1 0 24 80;
createNode animCurveTL -n "alone_ty";
    setAttr -s 2 ".ktv[0:1]"  1 0 24 6;
createNode script -n "sceneConfigurationScriptNode";
    setAttr ".b" -type "string" "playbackOptions -min 1 -max 24 -ast 1 -aet 24 ";
connectAttr "ctrl_tx.o" "ctrl.tx";
connectAttr "ctrl_rz.o" "ctrl.rz";
connectAttr "alone_ty.o" "alone.ty";
connectAttr "ctrl.t" "a_held.tg[0].tt";
connectAttr "ctrl.r" "a_held.tg[0].tr";
connectAttr "ctrl.pm" "a_held.tg[0].tpm";
connectAttr "a_held.ct" "a.t";
connectAttr "a_held.cr" "a.r";
connectAttr "a.t" "b_held.tg[0].tt";
connectAttr "a.pm" "b_held.tg[0].tpm";
connectAttr "b_held.ct" "b.t";
connectAttr "b.t" "c_held.tg[0].tt";
connectAttr "b.r" "c_held.tg[0].tr";
connectAttr "b.pm" "c_held.tg[0].tpm";
connectAttr "c_held.ct" "c.t";
connectAttr "c_held.cr" "c.r";
connectAttr "ctrl.r" "hip_held.tg[0].tr";
connectAttr "ctrl.pm" "hip_held.tg[0].tpm";
connectAttr "hip_held.cr" "hip.r";
connectAttr "c.t" "shin_held.tg[0].tt";
connectAttr "c.pm" "shin_held.tg[0].tpm";
connectAttr "shin.pim" "shin_held.cpim";
connectAttr "shin_held.ct" "shin.t";
connectAttr "alone.t" "apart_held.tg[0].tt";
connectAttr "alone.pm" "apart_held.tg[0].tpm";
connectAttr "apart_held.ct" "apart.t";
connectAttr "a.t" "lamp_held.tg[0].tt";
connectAttr "a.pm" "lamp_held.tg[0].tpm";
connectAttr "lamp_held.ct" "lamp.t";
connectAttr "lamp.t" "eye_held.tg[0].tt";
connectAttr "lamp.pm" "eye_held.tg[0].tpm";
connectAttr "eye_held.ct" "eye.t";
connectAttr "ctrl.tx" "half.i1x";
connectAttr "half.ox" "dial.fk";
connectAttr "ctrl.tx" "half.i1y";
connectAttr "half.oy" "eyeShape.fl";
connectAttr "ctrl.tx" "shown.ft";
connectAttr "shown.ocr" "dial.v";
connectAttr "ctrl.t" "sized.i1";
connectAttr "sized.ox" "grown.sx";
""" + "".join(  # a face on what the rig carries, which a bake keeps
    f'''createNode mesh -n "{name}Shape" -p "{name}";
    setAttr -s 3 ".vt[0:2]" 0 0 0 1 0 0 0 1 0;
    setAttr -s 3 ".ed[0:2]" 0 1 0 1 2 0 2 0 0;
    setAttr -s 1 ".fc[0]" -type "polyFaces" f 3 0 1 2;
'''
    for name in ("a", "b", "c", "knee", "apart", "leaf")
)

#: A skeleton under a group the control sizes, evenly as it starts, so only its play tells whether it stays so; its second joint setting the first's size aside.
SKELETON = """createNode transform -n "wide";
createNode joint -n "stem" -p "wide";
    setAttr ".s" -type "double3" 2 1 1;
createNode joint -n "tip" -p "stem";
    setAttr ".t" -type "double3" 3 0 0;
connectAttr "sized.ox" "wide.sx";
connectAttr "sized.ox" "wide.sy";
connectAttr "sized.ox" "wide.sz";
connectAttr "stem.s" "tip.is";
"""

#: A node under the light, held by the control.
WICK = """createNode transform -n "wick" -p "lamp";
createNode pointConstraint -n "wick_held" -p "wick";
connectAttr "ctrl.t" "wick_held.tg[0].tt";
connectAttr "ctrl.pm" "wick_held.tg[0].tpm";
connectAttr "wick.pim" "wick_held.cpim";
connectAttr "wick_held.ct" "wick.t";
"""

tmp = tempfile.mkdtemp(prefix="btk_standing_rig_")
try:
    import bpy
    import pythontk as ptk
    import scene_states

    from blendertk.core_utils._core_utils import CoreUtils
    from blendertk.env_utils._node_landing import _NodeLanding
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport
    from blendertk.rig_utils.rig_graph_build import RigGraphBuilder

    ptk.Containment.strict = False
    NODES = ("ctrl", "a", "b", "c", "hip", "knee", "shin", "alone", "apart", "leaf", "lamp", "eye")
    HELD = ("a", "b", "c", "hip", "shin", "apart", "lamp", "eye")
    ALL = sorted((*HELD, "alone", "ctrl", "dial", "grown"))
    source = os.path.join(tmp, "scene.ma")
    reading = None

    def write(stood, more="", names=NODES):
        """The scene, with *more* in it, saved at the frame *stood*, and where each node of *names* stands on
        each frame."""
        with open(source, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(SCENE + more + f'select -ne :time1;\n    setAttr ".o" {stood};\n')
        scene = ptk.MaReading(source).scene
        truth = {}
        for frame in range(1, 25):
            scene.go(float(frame))
            truth[frame] = {name: [v * 0.01 for v in scene.world(scene.named(name)[0])[12:15]] for name in names}
            dial = scene.named("dial")[0]
            truth[frame]["lens"] = float(scene.values.number(scene.named("eyeShape")[0], "focalLength"))
            truth[frame]["fk"], truth[frame]["shown"] = float(scene.values.number(dial, "fk")), bool(scene.values.number(dial, "visibility"))
        return truth

    gone = []  # the frames each sweep of the reading goes to

    def land(*patches, fps=None, **options):
        """The scene landed anew, in one that plays *fps* and keeps it; the frames each sweep of
        what plays went to."""
        bpy.ops.wm.read_factory_settings(use_empty=True)
        if fps:
            bpy.context.scene.render.fps, options["scene_settings"] = fps, False
        gone.clear()
        sweep, replays = ptk.MaNodes._sweep, ptk.MaNodes.replays

        def counted(self, due):
            if due:
                gone.append(len(due))
            return sweep(self, due)

        def stated(self, rules):
            found = replays(self, rules)
            gone.extend(len(one.frames) for one in found.values())
            return found

        with mock.patch.object(ptk.MaNodes, "_sweep", counted), mock.patch.object(ptk.MaNodes, "replays", stated):
            for patch in patches:
                patch.start()
            try:
                MayaSceneImport().import_scene(source, **options)
            finally:
                for patch in patches:
                    patch.stop()

    def owner(name):
        """The object or the pose bone the node *name* is here."""
        obj = bpy.data.objects.get(name)
        if obj is not None and obj.type != "ARMATURE":
            return obj
        return next((arm.pose.bones[name] for arm in bpy.data.objects if arm.type == "ARMATURE" and name in arm.pose.bones), None)

    def place(name):
        """Where the node *name* stands here, in Maya's axes, in meters."""
        held = owner(name)
        obj = held.id_data.evaluated_get(bpy.context.evaluated_depsgraph_get())
        x, y, z = (obj.matrix_world if held.id_data == held else obj.matrix_world @ obj.pose.bones[name].matrix).translation
        return x, z, -y

    def apart(truth, names=NODES):
        """``{what: how far it plays from Maya at most}`` of all that does."""
        far = {}
        dial = bpy.data.objects.get("dial")
        for frame, said in truth.items():
            now = frame * bpy.context.scene.render.fps / 24.0  # the file plays 24 frames a second
            bpy.context.scene.frame_set(math.floor(now), subframe=now - math.floor(now))
            for name in names:
                far[name] = max(far.get(name, 0.0), max(abs(a - b) for a, b in zip(place(name), said[name])))
            if "eye" in names:
                far["lens"] = max(far.get("lens", 0.0), abs(bpy.data.objects["eye"].data.lens - said["lens"]))
            if dial is None:
                continue
            far["shown"] = max(far.get("shown", 0.0), float(dial.hide_viewport == said["shown"]))
            if said["shown"]:  # Blender works nothing out for an object it does not show
                far["fk"] = max(far.get("fk", 0.0), abs(dial["fk"] - said["fk"]))
        return {name: round(at, 5) for name, at in far.items() if at > 1e-4}

    def curves():
        """``[(what plays it, its path, whether it is muted)]`` of each curve of keys."""
        held = [(obj.name, one) for obj in bpy.data.objects for one in (obj, *([obj.data] if obj.type == "CAMERA" else ()))]
        return [(name, fc.data_path, fc.mute) for name, one in held for fc in CoreUtils.animating_fcurves(one)]

    def keyed():
        return sorted({path.split('"')[1] if path.startswith("pose") else name for name, path, _mute in curves()})

    def live(name):
        held = owner(name)
        return held is not None and any(con.enabled for con in held.constraints)

    def of(name):
        """Whether a record is the one that moves the node *name*."""
        return lambda record: any(node_id.rsplit("/", 1)[-1] == name for node_id in record.target_ids())

    def failing(method, hit, after=None, error=AttributeError("a slip")):
        """The builder's *method* raising *error* (a slip, which costs that record alone; a
        ``RigRefusal``, its rig) for each record that is *hit*, or, with *after*, that done once
        it is built."""
        held = getattr(RigGraphBuilder, method)

        def run(self, record, params):
            if hit(record) and after is None:
                raise error
            held(self, record, params)
            if hit(record):
                after(self, record)

        return mock.patch.object(RigGraphBuilder, method, run)

    def pushed(builder, record):
        """The node of *record* moved off by its own constraint: built, and not where Maya's stands."""
        held = owner(record.target_ids()[0].rsplit("/", 1)[-1])
        for con in held.constraints:
            con.influence = 0.5

    for stood in (1, 9):
        truth = write(stood)
        saved = f"saved at {stood}"
        # ---- a rig that is built
        land()
        check(f"{saved}: no frame is gone to for a rig that is built", gone == [], gone)
        check(f"{saved}: it plays as Maya's on every frame", apart(truth) == {}, apart(truth))
        check(f"{saved}: and leaves no key of its own making", keyed() == ["alone", "ctrl"] and not any(mute for *_what, mute in curves()), curves())
        check(f"{saved}: each node it moves is held", all(map(live, HELD)), [name for name in HELD if not live(name)])
        # ---- one that cannot be
        for name in ("a", "b", "hip", "shin", "apart", "lamp", "eye"):
            land(failing("_build_blend", of(name)))
            check(f"{saved}: {name} unbuilt plays as Maya's, and all that follows it", apart(truth) == {}, apart(truth))
            check(f"{saved}: {name} alone is keyed", keyed() == sorted(["alone", "ctrl", name]), keyed())
            check(f"{saved}: and what follows it stays held", [one for one in HELD if not live(one)] == [name], [one for one in HELD if not live(one)])
            check(f"{saved}: each frame gone to once", len(gone) == 1, gone)
        land(failing("_build_blend", of("a"), error=ptk.RigRefusal("nothing builds it")))
        check(f"{saved}: what falls with a refused one plays as Maya's", apart(truth) == {}, apart(truth))
        check(f"{saved}: all of its rig, worked out together", keyed() == ["a", "alone", "b", "c", "ctrl", "eye", "lamp", "shin"] and len(gone) == 1, (keyed(), gone))
        land(failing("_build_blend", of("a"), pushed))
        check(f"{saved}: one built and not where Maya's stands is taken back", not live("a") and "a" in keyed(), keyed())
        check(f"{saved}: it plays as Maya's, and all that follows it", apart(truth) == {}, apart(truth))
        check(f"{saved}: worked out together, and no other", keyed() == ["a", "alone", "b", "c", "ctrl", "eye", "lamp", "shin"] and len(gone) == 1, (keyed(), gone))
        land(failing("_build_blend", lambda record: of("a")(record) or of("hip")(record)))
        check(f"{saved}: two unbuilt are worked out together", len(gone) == 1 and apart(truth) == {}, (gone, apart(truth)))
        # Bug: a slip as one of them was keyed left each after it standing still. Fixed: 2026-12-27
        key = _NodeLanding._play_solved

        def slips(self, uid):
            if self.nodes.nodes[uid].name == "a":
                raise AttributeError("a slip")
            key(self, uid)

        land(failing("_build_blend", lambda record: of("a")(record) or of("hip")(record)), mock.patch.object(_NodeLanding, "_play_solved", slips))
        check(f"{saved}: a slip as one is keyed costs that one alone, and what follows it plays by keys", {"a", "hip"} & set(keyed()) == {"hip"} and set(apart(truth)) == {"a"}, (keyed(), apart(truth)))
        # ---- a number, a switch, a size
        for what, held in (("fk", "dial"), ("visibility", "dial"), ("scale", "grown"), ("focalLength", "eye")):
            hit = lambda record, what=what: isinstance(record.target, str) and f".{what}" in record.target  # noqa: E731
            both = [failing(method, hit) for method in ("_build_linear", "_build_expr")]
            land(*both)
            check(f"{saved}: {what} unbuilt plays as Maya's", apart(truth) == {}, apart(truth))
            check(f"{saved}: {what} is keyed", keyed() == sorted(["alone", "ctrl", held]), keyed())
        # ---- one the plan refuses
        capable = RigGraphBuilder.capability()
        less = {**capable, "builds": [key for key in capable["builds"] if key != "transform/blend"]}
        land(mock.patch.object(RigGraphBuilder, "capability", staticmethod(lambda: less)))
        check(f"{saved}: a rig the plan leaves plays as Maya's", apart(truth) == {}, apart(truth))
        check(f"{saved}: worked out in one go", len(gone) == 1 and not any(map(live, HELD)), (gone, [name for name in HELD if live(name)]))
        # ---- one stopped as what fell is worked out
        # Bug: the stop was obeyed there, after the scene had landed, and left half of it: no
        # rig, no keys in its place and none of the steps after. Fixed: 2026-12-28
        asked = []

        def stop(_done, _total, text):
            asked.append(text)
            return "Working out" not in text

        try:
            land(mock.patch.object(RigGraphBuilder, "capability", staticmethod(lambda: less)), progress=stop)
            how = "finished"
        except ptk.OperationCancelled as error:
            how = f"stopped: {error}"
        check(f"{saved}: a stop once the scene landed finishes it", how == "finished" and any("Working out" in text for text in asked), (how, asked))
        check(f"{saved}: it plays as Maya's", apart(truth) == {}, apart(truth))
        # ---- a build that cannot be finished
        for what, method in ((RigGraphBuilder, "_turn_back"), (ptk.RigVerify, "verify_plan"), (RigGraphBuilder, "settle")):
            land(mock.patch.object(what, method, mock.Mock(side_effect=RuntimeError("a fault of the build"))))
            check(f"{saved}: {method} broken: every node plays as Maya's", apart(truth) == {}, apart(truth))
            check(f"{saved}: {method} broken: by its keys, worked out in one go, the lens apart", keyed() == ALL and len(gone) == 2 and not any(map(live, HELD)), (keyed(), gone))
        # ---- in a scene of another clock, where no frame of the file is a whole one
        land(fps=30)
        check(f"{saved}: at 30 frames a second it plays as Maya's", apart(truth) == {} and gone == [], (apart(truth), gone))
        land(failing("_build_blend", of("a")), fps=30)
        whole = {frame: said for frame, said in truth.items() if not frame % 4}  # a key a frame of the scene's: exact there
        check(f"{saved}: at 30 frames a second a unbuilt plays as Maya's", apart(whole) == {} and not live("a"), apart(whole))
        # ---- a scene brought in without its motion
        land(failing("_build_blend", of("a")), include_animation=False)
        check(f"{saved}: without its motion nothing is keyed", keyed() == [] and gone == [], (keyed(), gone))
        # ---- where none is built
        for mode in ("bake", "raw"):
            land(rig_mode=mode)
            arrived = [name for name in NODES if owner(name) is not None]  # a bake leaves the apparatus out
            far = apart(truth, arrived)
            check(f"{saved}: {mode}: every node plays as Maya's by its keys", far == {} and {"a", "b", "c", "apart", "leaf"} <= set(arrived) and not any(map(live, HELD)), (far, arrived))
    # ---- what hangs under a light, which is built on the empty its node landed as
    # Bug: worked out after, it was placed as if it hung under nothing.
    truth = write(1, WICK, (*NODES, "wick"))
    land(failing("_build_blend", of("wick")))
    far = apart(truth, (*NODES, "wick"))
    check("a node under a light, unbuilt, plays as Maya's", far == {} and "wick" in keyed() and bpy.data.objects["lamp"].type == "LIGHT", (far, keyed()))
    # ---- stopped as the scene lands, which looks at the sizes a rig gives a skeleton
    # Bug: it left an empty step in the history. Fixed: 2026-12-28
    write(1, SKELETON)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bare, asked = scene_states.scene_holds(), []

    def stop(_done, _total, text):
        asked.append(text.partition(": ")[2])
        return not text.partition(": ")[2].startswith("Working out")

    with mock.patch.object(CoreUtils, "undo_push") as pushed_step:
        try:
            land(progress=stop)
            how = "finished"
        except ptk.OperationCancelled:
            how = "stopped"
    check("a stop as the scene lands is obeyed", how == "stopped" and asked[-2:] == ["Importing the scene", "Working out its motion: 0 of 9 frames"], (how, asked))
    off = scene_states.what_differs(bare, scene_states.scene_holds())
    check("and leaves nothing of it", not off and not pushed_step.called, (off[:8], pushed_step.mock_calls))
except Exception:
    lines.append("FAIL the suite ran -- " + traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\n".join(lines))
bad = [line for line in lines if line.startswith("FAIL")]
print(f"===RESULT: {'FAIL' if bad else 'PASS'}=== ({len(lines) - len(bad)}/{len(lines)})")
sys.stdout.flush()
os._exit(1 if bad else 0)
