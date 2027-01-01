# coding=utf-8
"""A file landed in a scene that holds its names already goes home as it came.

Blender keeps one name for two data-blocks of a kind, and numbers the second: an object, a
material, a collection, an action of a file that lands where another has its name. Each carries the
name it was to have (``NodeUtils.keep_name``), and returns under it where nothing sent with it has
that. So a file goes home the same from an empty scene and from one that holds all its names.

Run: blender -b --factory-startup --python blendertk/tests/test_landed_names.py

Added: 2026-12-28
"""

import gzip
import json
import logging
import logging.handlers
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


tmp = tempfile.mkdtemp(prefix="btk_landed_names_")
try:
    import bpy
    import pythontk as ptk

    from blendertk.core_utils._core_utils import CoreUtils
    from blendertk.env_utils.ma_file.ma_stating import MaStating
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport
    from blendertk.node_utils._node_utils import NodeUtils

    def mesh(name):
        made = bpy.data.meshes.new(name)
        made.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
        return made

    def keyed(obj, action, path, last, slot=""):
        """*obj* keyed on *path*, over frames 1 to 11, by an action of that name."""
        obj.animation_data_create().action = made = bpy.data.actions.get(action) or bpy.data.actions.new(action)
        if slot:
            obj.animation_data.action_slot = made.slots.get(slot) or made.slots.new("OBJECT", slot[2:])
        for frame, value in ((1, 1.0), (11, last)):
            setattr(obj, path, (value, 1, 1))
            obj.keyframe_insert(path, frame=frame)
        return made

    def stage():
        """A scene of one of each kind of thing a file calls by name: objects, one with a name Maya folds,
        their materials, a material's own keys, sets that hold objects and joints, clips that wait, and tracks
        over what an action of a plain name plays."""
        bpy.ops.wm.read_factory_settings(use_empty=True)
        scene = bpy.context.scene
        scene.frame_start, scene.frame_end = 1, 24
        objs = {name: bpy.data.objects.new(name, mesh(name)) for name in ("crate", "Kiste \u00fc", "sled")}
        for name, home in (("crate", "heroes"), ("Kiste \u00fc", "heroes"), ("sled", "props 1")):
            home = bpy.data.collections.get(home) or bpy.data.collections.new(home)
            if home.name not in scene.collection.children:
                scene.collection.children.link(home)
            home.objects.link(objs[name])
        for obj, wears in zip(objs.values(), ("wood", "old wood", "wood")):
            obj.data.materials.append(bpy.data.materials.get(wears) or bpy.data.materials.new(wears))
        rough = next(node for node in bpy.data.materials["wood"].node_tree.nodes if node.type == "BSDF_PRINCIPLED").inputs["Roughness"]
        for frame, value in ((1, 0.2), (11, 0.8)):
            rough.default_value = value
            rough.keyframe_insert("default_value", frame=frame)
        arm = bpy.data.objects.new("rig", bpy.data.armatures.new("rig"))
        scene.collection.objects.link(arm)
        bpy.context.view_layer.objects.active = arm
        bpy.ops.object.mode_set(mode="EDIT")
        bone = arm.data.edit_bones.new("hip")
        bone.head, bone.tail = (0, 0, 0), (0, 0, 1)
        bpy.ops.object.mode_set(mode="OBJECT")
        arm.data.collections.new("heroes").assign(arm.data.bones["hip"])
        # An action of a plain name plays over a track of it that waits, and one of another.
        plain = keyed(objs["crate"], "crateAction", "location", 2.0)
        keyed(objs["sled"], "Walk", "location", 5.0)
        ad = objs["crate"].animation_data
        for name, action, start in (("again", plain, 30), ("sizes", keyed(objs["crate"], "Swell", "scale", 3.0), 50)):
            ad.action = action
            track = ad.nla_tracks.new()
            track.name = name
            strip = track.strips.new(f"{name} strip", start, action)
            track.mute = True
        ad.action = plain
        ad.action_slot = plain.slots[0]
        # A layer over what a plain action plays.
        base = objs["Kiste \u00fc"]
        under = keyed(base, "Base move", "location", 1.0)
        over = keyed(base, "Sway", "location", 0.5)
        base.animation_data.action = None
        for action, blend in ((under, "REPLACE"), (over, "ADD")):
            track = base.animation_data.nla_tracks.new()
            track.name = action.name
            strip = track.strips.new(action.name, 1, action)
            strip.blend_type, strip.extrapolation = blend, "HOLD"
        scene.frame_set(1)
        return [*objs.values(), arm]

    def told(path):
        """Each node the file at *path* holds, by its type, its name and the name it was given, and what it
        keeps of its tracks."""
        text = ptk.MaText.load(path)
        rows = Counter()
        for node in text.nodes.values():
            given = node.values.get(text.GIVEN_NAME) if text.GIVEN_NAME in node.added else None
            tracks = node.values.get(ptk.MaClips.TRACKS) if ptk.MaClips.TRACKS in node.added else None
            rows[f"{node.type} {node.name}" + (f" given {given}" if given else "") + (f" tracks {tracks}" if tracks else "")] += 1
        return rows

    def tracks(objects):
        """The tracks of each of *objects*: how each lies, and what its strips play, by the keys of that."""
        out = {}
        for obj in objects:
            ad = obj.animation_data
            if ad is None:
                continue

            def keys(action, slot):
                bags = [bag for layer in action.layers for strip in layer.strips for bag in strip.channelbags if bag.slot == slot] if slot is not None else ()
                return sorted((curve.data_path, curve.array_index, round(curve.keyframe_points[-1].co[1], 4)) for bag in bags for curve in bag.fcurves)

            rows = [(track.name, track.mute, [(strip.name.partition(".")[0], strip.frame_start, strip.blend_type, keys(strip.action, strip.action_slot)) for strip in track.strips]) for track in ad.nla_tracks]
            out[obj.name.partition(".")[0]] = (rows, ad.action and keys(ad.action, ad.action_slot))
        return out

    def landed(path):
        objs = MayaSceneImport().import_scene(path)
        bpy.context.view_layer.update()
        return objs

    def saved(name, objs=None):
        path = os.path.join(tmp, f"{name}.ma")
        MaStating.save(path, objs)
        return path

    # ---- from an empty scene, and from one that holds all its names
    first = saved("first", stage())
    bpy.ops.wm.read_factory_settings(use_empty=True)
    alone = landed(first)
    lie, home = tracks(alone), told(saved("alone", alone))
    check("what lies on tracks is there", any("again" in str(rows) for rows, _action in lie.values()) and any("sizes" in str(rows) for rows, _action in lie.values()), lie)
    check("a file landed in an empty scene goes home as it came", home == told(first), (home - told(first), told(first) - home))
    own = stage()
    mine = tracks(own)
    beside = [obj for obj in landed(first)]
    numbered = {type(held).__name__: held.name for held in (beside[0], *(slot.material for obj in beside for slot in obj.material_slots[:1]), *(obj.users_collection[0] for obj in beside)) if "." in held.name}
    check("in one that holds its names Blender numbers its objects, its materials and its groupings", {"Object", "Material", "Collection"} <= set(numbered), numbered)
    there = tracks(beside)
    check("its tracks lie and play there as in an empty scene", there == lie, [(name, there.get(name), lie[name]) for name in lie if there.get(name) != lie[name]])
    check("what the scene's own play stays", tracks(own) == mine)
    back = told(saved("beside", beside))
    check("sent alone it goes home as it came", back == home, (back - home, home - back))
    again = saved("again", beside)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    lies = tracks(landed(again))
    check("and lands again as it did", lies == lie, [(name, lies.get(name), lie[name]) for name in lie if lies.get(name) != lie[name]])

    # ---- sent with what has its names, each lands again under the name it has here
    own = stage()
    landed(first)
    names = {kind: sorted(held.name for held in getattr(bpy.data, kind) if held.users and not held.name.startswith("first")) for kind in ("objects", "materials", "collections")}
    whole = saved("whole")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    landed(whole)
    after = {kind: sorted(held.name for held in getattr(bpy.data, kind) if held.users and not held.name.startswith("first")) for kind in names}
    check("sent with what has its names, each keeps the one it has here", after["materials"] == names["materials"], (after, names))

    # ---- a rig of each kind, landed twice: the second alone, and both together
    # Bug/Fixed 2026-12-29: a rig was stated of the whole scene, whatever was sent, and the points of
    # two landings that no object holds shared a name: the second, sent alone, lost its rig to keys.
    def fixture(name):
        path = os.path.join(tmp, f"{name}.ma")
        with gzip.open(os.path.join(ROOT, "pythontk", "tests", "fixtures", f"{name}.ma.gz"), "rb") as packed, open(path, "wb") as plain:
            shutil.copyfileobj(packed, plain)
        return path

    def kinds(path):
        return Counter(node.type for node in ptk.MaText.load(path).nodes.values() if node.type not in ("lambert", "standardSurface", "shadingEngine", "materialInfo"))

    for name in ("ma_layers_over_networks", "ma_matrix_nodes", "ma_long_networks"):
        source = fixture(name)
        bpy.ops.wm.read_factory_settings(use_empty=True)
        one = kinds(saved(f"{name}_one", landed(source)))
        two = kinds(saved(f"{name}_two", landed(source)))
        check(f"{name}, landed twice: the second goes home a rig as the first did", two == one, (two - one, one - two))
        both = kinds(saved(f"{name}_both"))
        off = {kind: (both[kind], count) for kind, count in one.items() if kind.startswith(("animBlend", "animCurve", "pairBlend")) and both[kind] != 2 * count}
        check(f"{name}, both sent together: each is a rig", not off, off)

    # ---- duplicated in Maya: two of one given name
    # Bug/Fixed 2026-12-29: a duplicate keeps the name its original was given. What drives the second's
    # material was built on the first's, the first of two sets and of two layers was lost with its
    # members, a link to a set of a name Maya folds was none, and a keyed lattice's double was no Lattice.
    source = fixture("ma_twins_of_a_name")
    with gzip.open(os.path.join(ROOT, "pythontk", "tests", "fixtures", "ma_twins_of_a_name.json.gz"), "rt", encoding="utf-8") as packed:
        truth = json.load(packed)  # what Maya plays of each and of its double, whose drive is half as strong
    bpy.ops.wm.read_factory_settings(use_empty=True)
    came = landed(source)
    objs = {obj.name: obj for obj in came}
    glossy = lambda obj, view: next(node for node in obj.material_slots[0].material.evaluated_get(view).node_tree.nodes if node.type == "BSDF_PRINCIPLED")  # noqa: E731
    reads = {
        "wet_mat{}.metalness": ("box.a", lambda obj, view: glossy(obj, view).inputs["Metallic"].default_value),
        "lamp_a{}Shape.intensity": ("lamp.a", lambda obj, view: obj.evaluated_get(view).data.energy * 795.77471),
        "eye_a{}|eye_data_a.focalLength": ("eye.a", lambda obj, view: obj.evaluated_get(view).data.lens),
        "blendShape{}.weight[0]": ("face.a", lambda obj, view: obj.data.shape_keys.evaluated_get(view).key_blocks[1].value),
        "cage_a{}.translateZ": ("cage.a", lambda obj, view: -100 * obj.evaluated_get(view).matrix_world.translation.y),
        "led_a{}.translateX": ("led.a", lambda obj, view: 100 * obj.evaluated_get(view).matrix_world.translation.x),
    }
    off = []
    for frame, plays in truth.items():
        bpy.context.scene.frame_set(int(frame))
        view = bpy.context.evaluated_depsgraph_get()
        for plug, (name, read) in reads.items():
            for obj, nth in ((name, ""), (f"{name}.001", "1")):
                want = plays[plug.format(str(int(nth or 0) + 1) if plug.startswith("blend") else nth)]
                got = read(objs[obj], view)
                off += [(frame, obj, plug, round(got, 4), want)] if abs(got - want) > 1e-5 * max(1.0, abs(want)) else []
    check("two of one given name: each plays as Maya plays it", not off, off)
    check("and each is the kind of thing its original is", all(objs[name].type == objs[f"{name}.001"].type for name, _read in reads.values()), {name: obj.type for name, obj in objs.items()})
    holds = lambda: sorted((sorted(obj.name for obj in group.objects), group.get(NodeUtils.MAYA_NODE_TYPE_PROP, "set")) for group in bpy.data.collections if any(name in group.name for name in ("props", "drawn")))  # noqa: E731
    want = [(["box.a"], "set"), (["box.a.001"], "set"), (["lamp.a"], "displayLayer"), (["lamp.a.001"], "displayLayer")]
    check("each set and each layer holds its own", holds() == want, holds())
    kept = objs["box.a"].get("kept_in")
    check("a link to a set is one to the collection it became", kept is not None and list(kept.objects) == [objs["box.a"]], kept)
    back = saved("twins_home", came)
    keyed_there = sorted(node.name for node in ptk.MaText.load(back).nodes.values() if node.type.startswith("animCurveT"))
    check("they go home live, no key but the control's", keyed_there == ["hand_a_translateY"], keyed_there)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    landed(back)
    check("and home and back they hold the same", holds() == want, holds())

    # ---- one sent alone, beside a rig that stays
    # Bug/Fixed 2026-12-29: the driven strength of a constraint on what was not sent was stated of a
    # constraint the file does not hold, and logged as a part of the rig that failed.
    for kind in ("CHILD_OF", "COPY_TRANSFORMS", "COPY_LOCATION"):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.context.scene.frame_start, bpy.context.scene.frame_end = 1, 24
        goal, dial, stays, sent = (bpy.data.objects.new(name, mesh(name)) for name in ("goal", "dial", "stays", "sent"))
        for obj in (goal, dial, stays, sent):
            bpy.context.scene.collection.objects.link(obj)
            keyed(obj, obj.name, "location", 5.0)
        con = stays.constraints.new(kind)
        con.target = goal
        driver = con.driver_add("influence").driver
        read = driver.variables.new()
        read.name, read.targets[0].id, read.targets[0].data_path = "v", dial, "location[0]"
        driver.expression = "v * 0.1 + 0.1"
        heard = logging.Logger("heard")
        heard.addHandler(handler := logging.handlers.BufferingHandler(1000))
        MaStating.save(os.path.join(tmp, "alone.ma"), [sent], logger=heard)
        said = [record.getMessage() for record in handler.buffer]
        check(f"one sent alone says nothing of a {kind} on what stays", not [line for line in said if "stays" in line or "record" in line], said)

    # ---- of no size where it stands, as one that pops in
    # Bug/Fixed 2026-12-28: a clip that waits on such an object was refused by the numbers it is
    # measured with, and the whole save with it.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.scene.collection.objects.link(pops := bpy.data.objects.new("pops", mesh("pops")))
    waits, plays = keyed(pops, "Pop", "scale", 2.0), keyed(pops, "Grow", "location", 3.0)
    for curve in waits.layers[0].strips[0].channelbags[0].fcurves:
        curve.keyframe_points[0].co[1] = 0.0
    waits.use_fake_user = True
    pops.scale = (0, 0, 0)
    bpy.context.view_layer.update()
    kept = told(saved("pops"))
    check("a clip that waits on what has no size now is kept", any(row.startswith("timeEditorAnimSource Pop") for row in kept), kept)

    # ---- two of one name, each with an action by its own
    # Bug/Fixed 2026-12-29: both actions were to return as the one plain name, and came back traded.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.scene.frame_start, bpy.context.scene.frame_end = 1, 24
    for group, name, last in (("g1", "twin", 2.0), ("g2", "twin.001", 7.0)):
        above, held = bpy.data.objects.new(group, None), bpy.data.objects.new(name, mesh(name))
        for obj in (above, held):
            bpy.context.scene.collection.objects.link(obj)
        held.parent = above
        NodeUtils.keep_name(held, "twin")
        action = keyed(held, f"{name}Action", "location", last)
        action.use_frame_range, action.frame_start, action.frame_end = True, 1, 11
        track = held.animation_data.nla_tracks.new()
        track.strips.new("again", 30, action)
        track.mute = True

    def twins_play():
        """``{what each mesh hangs in: (its action, how far that takes it, the actions on its tracks)}``."""
        found = {}
        for obj in bpy.data.objects:
            if obj.type == "MESH":
                ad = obj.animation_data
                far = next(curve for curve in CoreUtils._slot_fcurves(ad.action, ad.action_slot) if (curve.data_path, curve.array_index) == ("location", 0))
                found[obj.parent.name] = ad.action.name, round(far.keyframe_points[-1].co.y, 3), [strip.action.name for track in ad.nla_tracks for strip in track.strips]
        return found

    had = twins_play()
    twins = saved("twins")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    landed(twins)
    check("two of one name each keep their own action, by its name", twins_play() == had and had["g1"][:2] == ("twinAction", 2.0), (twins_play(), had))

    # ---- one that plays what another's action is to be called
    # Bug/Fixed 2026-12-29: only an action the file said more of went by its own name, and one that
    # shared that name and said nothing took it: the two came back traded.
    def acts():
        """``{how far each action takes what plays it: its name}``."""
        playing = [obj.animation_data for obj in bpy.data.objects if obj.animation_data is not None and obj.animation_data.action is not None]
        return {round(next(curve for curve in CoreUtils._slot_fcurves(ad.action, ad.action_slot) if (curve.data_path, curve.array_index) == ("location", 0)).keyframe_points[-1].co.y, 3): ad.action.name for ad in playing}

    def goes_home(label, *rows, framed=""):
        """Check that the actions of *rows*, ``(what it hangs in, its name, its name in the file it came
        by, its action, how far that goes)``, come back by their names, the one *framed* with a range."""
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.context.scene.frame_start, bpy.context.scene.frame_end = 1, 24
        for group, name, home, action, last in rows:
            above, held = bpy.data.objects.new(group, None), bpy.data.objects.new(name, mesh(name))
            for obj in (above, held):
                bpy.context.scene.collection.objects.link(obj)
            held.parent = above
            NodeUtils.keep_name(held, home)
            made = keyed(held, action, "location", last)
            if action == framed:
                made.use_frame_range, made.frame_start, made.frame_end = True, 1, 11
        had, path = acts(), saved("acts")
        bpy.ops.wm.read_factory_settings(use_empty=True)
        landed(path)
        check(f"{label}: each keeps its own action, by its name", acts() == had and len(had) == len(rows), (acts(), had))

    goes_home("one beside another that plays an action of its plain name", ("g1", "a.001", "a", "a.001Action", 2.0), ("g2", "b", "b", "aAction", 7.0))
    goes_home("two of one name, the first's action with a range", ("g2", "twin", "twin", "twinAction", 2.0), ("g1", "twin.001", "twin", "twin.001Action", 7.0), framed="twinAction")
    goes_home("two of one name, the second's action with a range", ("g1", "twin", "twin", "twinAction", 2.0), ("g2", "twin.001", "twin", "twin.001Action", 7.0), framed="twin.001Action")

    def crate(last):
        """A crate alone in a scene of its own, keyed to go as far as *last*."""
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.context.scene.frame_start, bpy.context.scene.frame_end = 1, 24
        made = bpy.data.objects.new("crate", mesh("crate"))
        bpy.context.scene.collection.objects.link(made)
        keyed(made, "crateAction", "location", last)
        return made

    # One landed beside the scene's own, which is then thrown away, its action given to another.
    crate(2.0)
    came = saved("came")
    stood = crate(9.0)
    action = stood.animation_data.action
    landed(came)
    lift = bpy.data.objects.new("lift", mesh("lift"))
    bpy.context.scene.collection.objects.link(lift)
    lift.animation_data_create().action = action
    lift.animation_data.action_slot = action.slots[0]
    bpy.data.objects.remove(stood)
    had, path = acts(), saved("lift")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    landed(path)
    check("one landed beside another of its name, whose action another object then plays: each keeps its own", acts() == had and len(had) == 2, (acts(), had))

    # ---- a rename made here wins
    own = stage()
    beside = landed(first)
    worn = next(slot.material for obj in beside for slot in obj.material_slots if slot.material.name.startswith("wood"))
    worn.name = "oak"
    check("a rename made here wins over the name it came under", {"lambert oak", "standardSurface oak"} & set(told(saved("renamed", beside))) and not {"lambert wood", "standardSurface wood"} & set(told(saved("renamed", beside))), told(saved("renamed", beside)))

    # ---- undone, and done again
    # Bug/Fixed 2026-12-28: what a rig lands in was named after the step was taken, so a redo gave
    # it back as "landing", the active collection, its helpers beside it under a name of no file.
    source = os.path.join(tmp, "carried.ma")
    with gzip.open(os.path.join(ROOT, "pythontk", "tests", "fixtures", "ma_carried.ma.gz"), "rb") as packed, open(source, "wb") as plain:
        shutil.copyfileobj(packed, plain)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.preferences.edit.use_global_undo = True
    bpy.ops.ed.undo_push(message="Before")
    here = lambda: (sorted((group.name, len(group.all_objects)) for group in bpy.data.collections), bpy.context.view_layer.active_layer_collection.name)
    empty = here()
    MayaSceneImport().import_scene(source)
    stood = here()
    bpy.ops.ed.undo()
    undone = here()
    bpy.ops.ed.redo()
    check("an undo takes all that landed, and a redo gives it back by its name", undone == empty and here() == stood and stood != empty, (stood, undone, here()))
    # ---- a name Maya counted is no name a person gave, in a namespace either. Bug, fixed 2026-12-30: two nodes that ride one
    # motion path have one each at home, and the second was marked as given the first's name where that stood in a namespace.
    path = os.path.join(tmp, "one_path.ma")
    with gzip.open(os.path.join(ROOT, "pythontk", "tests", "fixtures", "ma_shared_path.ma.gz"), "rt", encoding="utf-8") as packed:
        plain = packed.read()
    names = sorted(set(re.findall(r'^createNode \w+ (?:-s )?-n "(\w+)"', plain, re.MULTILINE)), key=len, reverse=True)
    for space in ("", "one:"):
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(re.sub(rf'"(\|?)({"|".join(names)})(?=["|.])', lambda said: f'"{said[1]}{space}{said[2]}', plain))
        bpy.ops.wm.read_factory_settings(use_empty=True)
        landed(path)
        paths = sorted(row for row in told(saved("one_path_home")) if row.startswith("motionPath "))
        check(f"two that ride one path{f', in the namespace {space[:-1]}' * bool(space)}: Maya's own name for it is no name given", paths == [f"motionPath {space}motionPath{number}" for number in (1, 2)], paths)
except Exception:
    lines.append("FAIL the suite ran -- " + traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\n".join(lines))
bad = [line for line in lines if line.startswith("FAIL")]
print(f"===RESULT: {'FAIL' if bad else 'PASS'}=== ({len(lines) - len(bad)}/{len(lines)})")
sys.stdout.flush()
os._exit(1 if bad else 0)
