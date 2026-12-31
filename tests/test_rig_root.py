# coding=utf-8
"""The one root of a landed rig (``RigRoot``, RIG_GRAPH_SCHEMA 15.82): made only where the rig would
leave something in the world, it changes no number of what lands and no line of what goes home; all
of the rig can be picked, and is copied or moved as one; and a root that a person moved, keyed, drove
or constrained goes home as a group that moves as it does, with what they hung under it.

Run: blender -b --factory-startup --python blendertk/tests/test_rig_root.py
"""

import gzip
import os
import shutil
import sys
import tempfile
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
for _repo in ("pythontk", "uitk", "blendertk"):
    sys.path.insert(0, os.path.join(ROOT, _repo))
FIXTURES = os.path.join(ROOT, "pythontk", "tests", "fixtures")
#: Rigs of objects at the top of their file, one with a skinned limb, one with limits on its tops.
RIGS = ("ma_pistons", "ma_landed_edits", "ma_limits", "ma_hung_sizes")
#: Limbs, for the helpers no rig above has: each kind a chain's fold is told by.
LIMBS = ("ma_limb_by_hand",)
FRAMES = (1, 7, 16)
#: Rigs told every way a constraint, a path, a rivet, a node network or a driver tells one, and what
#: does not go along in Maya either with the file's tops under a group that is moved (measured there):
#: what the world turns, what a path gives twice, what a matrix read off the world sets.
GOES = {
    "ma_mirrored": {"own_pointed"},
    "ma_any_order": {"flipped", "flipped_kid", "unturned", "unturned_kid"},
    "ma_rivets": {"aside", "swung"},
    "ma_sizes": set(),
    "ma_matrix_nodes": {"apart", "mean", "no_size", "place_only", "quat", "some", "space", "spaced", "still", "swap", "turn_only", "turned"},
    # Drivers that read what a constraint holds at the top: they read its place in the world.
    "ma_read_tops": {"aims"},
}
#: What Blender's Child Of holds takes no size of a root's (it drops its target's): a known issue.
UNSIZED = {"ma_mirrored": {"twice_prop", "yz_prop"}}
lines = []


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}" + (f" -- {str(detail)[:700]}" if detail != "" and not cond else ""))


tmp = tempfile.mkdtemp(prefix="btk_rig_root_")
try:
    import bpy
    import pythontk as ptk
    from mathutils import Euler, Matrix

    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport
    from blendertk.rig_utils._rig_root import RigRoot
    from blendertk.rig_utils.rig_graph_build import RigGraphBuilder

    def unpacked(scene):
        path = os.path.join(tmp, f"{scene}.ma")
        with gzip.open(os.path.join(FIXTURES, f"{scene}.ma.gz"), "rb") as packed, open(path, "wb") as plainly:
            shutil.copyfileobj(packed, plainly)
        return path

    def land(path, beside=False):
        if not beside:
            bpy.ops.wm.read_factory_settings(use_empty=True)
        was = set(bpy.data.objects)
        MayaSceneImport().import_scene(path)
        return [obj for obj in bpy.data.objects if obj not in was]

    def helpers():
        return [obj for obj in bpy.data.objects if obj.get("rig_graph")]

    def root(objects=None):
        return next((obj for obj in (bpy.data.objects if objects is None else objects) if RigRoot.is_root(obj)), None)

    def stands(objects=None):
        """``{(frame, node): its world matrix}`` of each object and bone that is no helper and no root."""
        out = {}
        for frame in FRAMES:
            bpy.context.scene.frame_set(frame)
            graph = bpy.context.evaluated_depsgraph_get()
            for obj in bpy.data.objects if objects is None else objects:
                if obj.get("rig_graph") or RigRoot.is_root(obj) or obj.hide_viewport:
                    continue
                live = obj.evaluated_get(graph)
                out[frame, obj.name.split(".")[0]] = live.matrix_world.copy()
                for bone in live.pose.bones if obj.type == "ARMATURE" else ():
                    out[frame, bone.name] = live.matrix_world @ bone.matrix
        return out

    def off(got, meant, by=Matrix.Identity(4), unsized=False):
        """What does not stand where *meant*, moved *by*, has it: by the scene's reach, and by its axes'
        own length, or their way alone where a bone's own size is its armature's (*unsized*)."""
        reach = max(matrix.translation.length for matrix in meant.values()) or 1.0
        out = {}
        for key, held in meant.items():
            now, want = got.get(key), by @ held
            if now is None:
                out[key[1]] = "gone"
                continue
            axes = [(now.col[i].xyz, want.col[i].xyz) for i in range(3)]
            axes = [(a.normalized(), b.normalized()) for a, b in axes] if unsized else axes
            apart = max((now.translation - want.translation).length / reach, *((a - b).length / max(b.length, 1e-9) for a, b in axes))
            if apart > 2e-3:
                out[key[1]] = max(out.get(key[1], 0.0), round(apart, 4))
        return out

    def home(name):
        path = os.path.join(tmp, f"{name}.ma")
        MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
        return path

    def picked():
        bpy.ops.object.select_all(action="SELECT")
        return list(bpy.context.selected_objects)

    CHANNELS = ("location", "rotation_euler", "rotation_quaternion", "rotation_axis_angle", "scale")

    def unplayed(obj):
        """``{(channel, axis): number}`` of the channels of *obj* that no driver plays: what plays one goes on
        doing so, and says another number where it reads a control that is cleared (how far a limb reaches)."""
        played = {(fc.data_path, fc.array_index) for fc in (obj.animation_data.drivers if obj.animation_data else ())}
        return {(path, axis): value for path in CHANNELS for axis, value in enumerate(getattr(obj, path)) if (path, axis) not in played}

    def cleared(rig, base):
        """Alt+G, Alt+R and Alt+S over all of *rig*, which stands at *base*: no helper loses what holds it."""
        held, kept = {obj: unplayed(obj) for obj in bpy.data.objects}, [obj for obj in helpers() if any(obj.lock_location)]
        picked()
        for clear in (bpy.ops.object.location_clear, bpy.ops.object.rotation_clear, bpy.ops.object.scale_clear):
            clear()
        moved = [obj.name for obj in kept if unplayed(obj) != held[obj]]
        check(f"{rig}: Alt+G, Alt+R and Alt+S over all leave the helpers", kept and not moved, moved)
        for obj in {*held} - {*kept}:  # what is a person's own, as it was
            for (path, axis), value in held[obj].items():
                getattr(obj, path)[axis] = value
        wrong = off(stands(), base)
        check(f"{rig}: and with the controls put back all stands where it stood", not wrong, wrong)

    # ---- where there is one
    land(unpacked("ma_primitives"))
    check("a file with no rig gets no root, and no collection of its own", root() is None and not [held for held in bpy.data.collections if held.get(RigRoot.HOME)], (root(), [held.name for held in bpy.data.collections]))

    land(unpacked("ma_hung_follicles"))
    check("nor does one whose riders all count what their own groups do", root() is None, root())

    for rig in RIGS:
        path = unpacked(rig)
        land(path)
        base, one = stands(), root()
        check(f"{rig}: it hangs from one root, named for the file and at rest", one is not None and one.name == rig and RigRoot.at_rest(one) and sum(map(RigRoot.is_root, bpy.data.objects)) == 1, one)
        loose = [obj.name for obj in bpy.data.objects if obj.parent is None and obj != one and not (obj.get("rig_graph") and RigGraphBuilder.stands_anywhere(obj))]
        check(f"{rig}: and nothing else hangs under nothing, but what is right wherever it stands", not loose, loose)
        own = next((held for held in bpy.context.scene.collection.children if held.get(RigRoot.HOME) == RigRoot.FILE), None)
        kept = next((held for held in own.children if held.get(RigRoot.HOME) == RigRoot.HELPERS), None) if own else None
        check(f"{rig}: it lies in a collection of its own, its helpers in a child of that", own is not None and own.name == rig and not bpy.context.scene.collection.objects and (not helpers() or kept is not None and {*helpers()} == {*kept.objects}), [held.name for held in bpy.data.collections])
        check(f"{rig}: what a person makes next lies where they worked", bpy.context.view_layer.active_layer_collection.collection == bpy.context.scene.collection)
        missed = {obj.name for obj in helpers()} - {obj.name for obj in picked()}
        check(f"{rig}: Select All picks each helper", not missed, missed)
        told = home(f"{rig}_rooted")
        own.hide_render = True  # a person's own switch: the collection is theirs now
        with open(home(f"{rig}_switched"), encoding="utf-8") as file:
            text = file.read()
        own.hide_render = False
        check(f"{rig}: its collection switched by a person goes home as a set, with no mark of ours", f'createNode objectSet -n "{own.name}' in text and RigRoot.HOME not in text, [line for line in text.splitlines() if RigRoot.HOME in line or "createNode objectSet" in line][:4])

        # The same landing with no root: the numbers of it, and what goes home of it.
        hang, RigRoot.hang = RigRoot.hang, classmethod(lambda cls, *_args: None)
        try:
            land(path)
        finally:
            RigRoot.hang = hang
        apart = [key for key, held in stands().items() if held != base[key]]
        made = root()  # none, or a helper its build works something out in
        check(f"{rig}: a root moves nothing, to the last digit", (made is None or "rig_graph" in made) and not apart, (made, apart[:6]))
        a, b = (open(held, encoding="utf-8").read().splitlines() for held in (told, home(f"{rig}_bare")))
        differs = [pair for pair in zip(a, b) if pair[0] != pair[1]]
        check(f"{rig}: a root at rest changes no line of what goes home", len(a) == len(b) and not differs, (len(a), len(b), differs[:3]))

        # ---- in a person's hands
        land(path)
        cleared(rig, base)

        land(path)
        turn = Matrix.Translation((3, -1, 0.5)) @ Euler((0.4, 0.2, 0.9)).to_matrix().to_4x4()
        root().matrix_world = turn
        wrong = off(stands(), base, turn)
        check(f"{rig}: it is moved and turned by its root", not wrong, wrong)

        land(path)
        first = list(bpy.data.objects)
        picked()
        bpy.ops.object.duplicate()
        copy = [obj for obj in bpy.data.objects if obj not in first]
        root(copy).matrix_world = turn
        wrong, still = off(stands(copy), {key: at for key, at in base.items()}, turn), off(stands(first), base)
        check(f"{rig}: Select All, Shift+D: the copy goes by its own root, and the first stays", not wrong and not still, (wrong, still))

        land(path)
        other = land(path, beside=True)
        root(other).matrix_world = turn
        wrong, still = off(stands(other), base, turn), off(stands([obj for obj in bpy.data.objects if obj not in other]), base)
        check(f"{rig}: landed twice, each goes by its own root", not wrong and not still and root(other) != root([obj for obj in bpy.data.objects if obj not in other]), (wrong, still))

        land(path)
        bpy.data.objects.remove(root())
        wrong = off(stands(), base)
        check(f"{rig}: its root deleted, it stands where it stood", not wrong, wrong)

    for rig in LIMBS:
        land(unpacked(rig))
        cleared(rig, stands())

    # ---- what goes along with it is what goes along with a group in Maya
    for rig, stays in GOES.items():
        path = unpacked(rig)
        land(path)
        base = stands()
        for act, by in (("moved and turned", turn), ("sized", turn @ Matrix.Scale(1.7, 4))):
            root().matrix_world = by
            apart = {*off(stands(), base, by)}
            meant = stays | (UNSIZED.get(rig, set()) if act == "sized" else set())
            check(f"{rig}: {act} by its root, all goes along that does in Maya", apart <= meant, sorted(apart - meant))

    # ---- a constraint a person puts on a top: what the file came with goes home beside it
    land(unpacked("ma_offsets"))
    at_top = bpy.data.objects["turned1"]
    plain = home("persons_not_yet")
    probe = bpy.data.objects.new("persons_probe", None)
    bpy.context.scene.collection.objects.link(probe)
    con = at_top.constraints.new("COPY_LOCATION")
    con.target, con.owner_space, con.target_space, con.use_offset = probe, "LOCAL", "LOCAL", True
    probe.location = (0.05, 0.025, 0.0125)
    after = home("persons")
    was, now = (sorted(node.name for node in ptk.MaText.load(path).nodes.values() if node.type.endswith("Constraint")) for path in (plain, after))
    check("a person's constraint on a top costs no other its way home", was and {*was} < {*now}, (was, now))
    text = ptk.MaText.load(after)
    reads = {text.nodes[at].name for node in text.nodes.values() if node.name == f"{at_top.name}_pointConstraint1" for at, _plug in node.sources.values()}
    check("and goes home as a constraint itself", "persons_probe" in reads, reads)

    # ---- a top a person hangs in something of theirs later: what tells its turn counts in the root still
    def later(kind):
        """``(what a person made, a bone's name or none, its frame)``, turned: a posed bone, a group."""
        scene = bpy.context.scene
        if kind != "a bone":
            group = bpy.data.objects.new("persons_group", None)
            scene.collection.objects.link(group)
            group.matrix_world = Matrix.LocRotScale((0.3, 0.2, 0.1), Euler((0.4, 0.9, -0.6)), (1, 2, 0.5) if kind == "an uneven group" else (-1, 1, 1))
            return group, "", group.matrix_world.copy()
        rig = bpy.data.objects.new("persons_rig", bpy.data.armatures.new("persons_rig"))
        scene.collection.objects.link(rig)
        bpy.context.view_layer.objects.active = rig
        bpy.ops.object.mode_set(mode="EDIT")
        bone = rig.data.edit_bones.new("hand")
        bone.head, bone.tail = (0.2, 0.1, 0), (0.4, 0.9, 0.3)
        bpy.ops.object.mode_set(mode="OBJECT")
        rig.rotation_euler, rig.pose.bones["hand"].rotation_mode, rig.pose.bones["hand"].rotation_euler = (0.3, 0, 0.8), "XYZ", (0.5, 0.7, -0.3)
        bpy.context.view_layer.update()
        return rig, "hand", rig.matrix_world @ rig.pose.bones["hand"].matrix @ Matrix.Translation((0, rig.data.bones["hand"].length, 0))

    turned = unpacked("ma_angles")
    land(turned)
    tops = [obj.name for obj in bpy.data.objects if RigRoot.above(obj) is None and not RigRoot.is_root(obj) and not obj.get("rig_graph")]
    for kind in ("a bone", "an uneven group", "a mirrored group"):
        wrong = {}
        for name in tops:
            land(turned)
            base, top = stands(), bpy.data.objects[name]
            over, bone, frame = later(kind)
            stood = (top.parent.matrix_world if top.parent else Matrix.Identity(4)) @ top.matrix_parent_inverse
            top.parent, top.parent_type, top.parent_bone = over, "BONE" if bone else "OBJECT", bone
            top.matrix_parent_inverse = frame.inverted() @ stood
            wrong.update({f"{name}: {node}": far for node, far in off(stands(), base).items()})
        check(f"each top put under {kind} later stands where it stood", len(tops) > 5 and not wrong, (tops, wrong))

    # ---- the way home of a root that is not at rest
    def moved(one, _car):
        one.matrix_world = Matrix.LocRotScale((3, -1, 0.5), Euler((0.4, 0.2, 0.9)), (2.0, 2.0, 2.0))

    def keyed(one, _car):
        one.name = "car set"  # whatever a person calls it
        for frame, place, turn, size in ((1, (0, 0, 0), (0, 0, 0), (1, 1, 1)), (8, (1, 2, 0.5), (0.3, 0, 1), (1.5, 1.5, 1.5)), (16, (4, -1, 0), (0, 0.5, 2), (2, 2, 2))):
            one.location, one.rotation_euler, one.scale = place, turn, size
            for channel in ("location", "rotation_euler", "scale"):
                one.keyframe_insert(channel, frame=frame)

    def driven(one, car):
        for axis in range(2):
            driver = one.driver_add("location", axis).driver
            read = driver.variables.new()
            read.name, read.targets[0].id, read.targets[0].data_path = "a", car, f"location[{axis}]"
            driver.expression = "a * 0.5"

    def constrained(one, car):
        for kind in ("COPY_LOCATION", "COPY_ROTATION"):
            one.constraints.new(kind).target = car

    for rig in RIGS[:2]:
        path = unpacked(rig)
        for act in (moved, keyed, driven, constrained):
            land(path)
            one = root()
            car = bpy.data.objects.new("persons_car", None)
            bpy.context.scene.collection.objects.link(car)
            for frame, place, angle in ((1, (0, 0, 0), 0.0), (16, (2, 3, 1), 1.2)):
                car.location, car.rotation_euler.z = place, angle
                car.keyframe_insert("location", frame=frame)
                car.keyframe_insert("rotation_euler", index=2, frame=frame)
            bpy.ops.mesh.primitive_cube_add(size=0.2, location=(0.5, 0.2, 0.1), rotation=(0.1, 0.2, 0.3))
            prop = bpy.context.object
            prop.name = "persons_prop"
            prop.keyframe_insert("location", frame=1)
            prop.location.z += 0.5
            prop.keyframe_insert("location", frame=16)
            light = bpy.data.objects.new("persons_light", bpy.data.lights.new("persons_light", "POINT"))
            bpy.context.scene.collection.objects.link(light)
            light.location = (0.1, 0.4, 0.8)
            prop.parent = light.parent = one
            act(one, car)
            base, called = stands(), one.name
            check(f"{rig}, {act.__name__}: a root that is not at rest is a group", not RigRoot.at_rest(one))
            told = home(f"{rig}_{act.__name__}")
            if act is constrained:
                text = ptk.MaText.load(told)
                held = sorted(text.nodes[uid].type for node in text.nodes.values() if node.name == called for uid in node.children if text.nodes[uid].type.endswith("Constraint"))
                check(f"{rig}: a constraint of its root goes home as one", held == ["orientConstraint", "pointConstraint"], held)
            again = land(told)
            group = bpy.data.objects.get(called) or bpy.data.objects.get(called.replace(" ", "_"))
            wrong = off(stands(), {key: at for key, at in base.items() if not any(key[1] == obj.name and obj.type == "ARMATURE" for obj in again) and (key[1] in {k[1] for k in stands()} or key[1] not in ("Armature",))}, unsized=True)
            check(f"{rig}, {act.__name__}: home and landed again, all of it stands where it stood", not wrong, wrong)
            check(f"{rig}, {act.__name__}: under a group called as the root was", group is not None and not RigRoot.is_root(group), [obj.name for obj in bpy.data.objects if obj.parent is None])

    # A sender whose file is scratch says what the landing is called: its scene's name, not the file's.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    MayaSceneImport().import_payload(unpacked("ma_pistons"), name="hero")
    held = root().users_collection[0]
    check("a landing given a name bears it, its root and its collection", (root().name, held.name) == ("hero", "hero") and RigRoot.at_rest(root()), (root().name, held.name))

    # Its channels are told as the file tells any: along its up axis, and of no unit.
    land(path)
    root().location, root().rotation_euler, root().scale = (3, -1, 0.5), (0, 0, 0.5), (2.0, 1.5, 0.5)
    text = ptk.MaText.load(home("uneven"))
    group, values = next(node for node in text.nodes.values() if node.name == RIGS[1]), ptk.MaEval(text)
    channels = [round(values.number(group, plug), 4) for plug in [f"{family}{axis}" for family in ("translate", "rotate", "scale") for axis in "XYZ"]]
    check("a root goes home by the file's own axes and unit", channels == [300, 50, 100, 0, 0.5, 0, 2, 0.5, 1.5], channels)
    kids = {text.nodes[uid].name: [round(values.number(text.nodes[uid], plug), 4) for plug in ("scaleX", "scaleY", "scaleZ")] for uid in group.children if text.is_a(text.nodes[uid], "transform")}
    check("and what hangs from it keeps the numbers it came with", kids and all(size == [1, 1, 1] for size in kids.values()), kids)
except Exception:
    check("raised", False, traceback.format_exc().replace("\n", " | "))
finally:
    shutil.rmtree(tmp, ignore_errors=True)
print("\n".join(lines))
print("===RESULT: %s=== (%d/%d)" % ("PASS" if all(line.startswith("OK") for line in lines) else "FAIL", sum(line.startswith("OK") for line in lines), len(lines)))
