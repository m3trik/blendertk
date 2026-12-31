"""blendertk HeldBlocks headless test: a datablock found again by the key it was held under, what a
person does to the file between, and that holding one changes nothing they see or ship.

Run: blender --background --factory-startup --python blendertk/tests/test_held_blocks.py
"""

import json
import os
import struct
import sys
import tempfile
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
MONO = os.path.dirname(REPO)
for p in (REPO, os.path.join(MONO, "pythontk")):
    if p not in sys.path:
        sys.path.insert(0, p)

lines = []


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail else ''}")


try:
    import bpy

    from blendertk.node_utils.held_blocks import HeldBlocks

    folder = tempfile.mkdtemp(prefix="btk_held_")

    def new(name, scene=None):
        obj = bpy.data.objects.new(name, bpy.data.meshes.new(name))
        (scene or bpy.context.scene).collection.objects.link(obj)
        return obj

    def record(keys, scene=None):
        """State *keys* in a record of *scene*, as a tool that holds them does."""
        (scene or bpy.context.scene)["data_internal"] = {"some_tool": json.dumps([{"name": "x", "held": key} for key in keys])}

    def fresh():
        """A file with two objects and an action, each held."""
        bpy.ops.wm.read_factory_settings(use_empty=True)
        crate, lid, walk = new("Crate"), new("Lid"), bpy.data.actions.new("Walk")
        walk.use_fake_user = True
        return [HeldBlocks.hold(block) for block in (crate, lid, walk)]

    def names(keys):
        return [getattr(HeldBlocks.find(key), "name", None) for key in keys]

    def saved(name="held.blend", **options):
        path = os.path.join(folder, name)
        bpy.ops.wm.save_as_mainfile(filepath=path, **options)
        return path

    def reopened(**options):
        bpy.ops.wm.open_mainfile(filepath=saved(), **options)

    def person_deletes(obj):
        for other in bpy.context.view_layer.objects:
            other.select_set(other == obj)
        bpy.context.view_layer.objects.active = obj
        bpy.ops.object.delete()

    def holders():
        return [s for s in bpy.data.speakers if s.name.startswith(HeldBlocks.NAME)]

    def unknown(key):
        try:
            HeldBlocks.find(key)
        except KeyError:
            return True
        return False

    # ---- found by itself ----
    keys = fresh()
    bpy.data.objects["Crate"].name, bpy.data.actions["Walk"].name = "Box", "Run"
    bpy.data.objects["Lid"].name = "Crate"  # another takes the name
    check("a renamed object and action are found, another by the old name is not", names(keys) == ["Box", "Crate", "Run"], names(keys))
    reopened()
    check("...after a save and a reopen", names(keys) == ["Box", "Crate", "Run"], names(keys))
    reopened(use_scripts=False)
    bpy.context.scene.frame_set(5)
    bpy.context.view_layer.update()
    check("...with scripts not allowed to run, and nothing asks to", names(keys) == ["Box", "Crate", "Run"] and not bpy.app.autoexec_fail, (names(keys), bpy.app.autoexec_fail_message))
    curve = holders()[0].animation_data.drivers[0]
    check("the driver holds no expression", curve.driver.type != "SCRIPTED", curve.driver.type)
    check("a hold counts as no user", bpy.data.objects["Box"].users == 1 and bpy.data.actions["Run"].users == 1, (bpy.data.objects["Box"].users, bpy.data.actions["Run"].users))

    # ---- deleted, undone ----
    bpy.ops.ed.undo_push(message="before")
    person_deletes(bpy.data.objects["Box"])
    check("a deleted object is gone from the file", names(keys)[0] is None and "Box" not in bpy.data.objects, list(bpy.data.objects))
    check("...and its name is free", new("Box").name == "Box")
    check("...the one that took it is not taken for it", names(keys)[0] is None)
    bpy.ops.ed.undo_push(message="deleted")
    bpy.ops.ed.undo()
    check("an undo brings it back", names(keys) == ["Box", "Crate", "Run"], names(keys))
    bpy.ops.ed.redo()
    check("a redo takes it", names(keys) == [None, "Crate", "Run"], names(keys))
    loose = bpy.data.objects["Crate"]
    held_too = bpy.data.objects.new("Keeps", None)
    held_too["uses"] = loose  # a custom property keeps what is deleted in the file
    person_deletes(loose)
    # Bug: one in no collection was taken for a deleted one, and a restore passed it over. Fixed: 2026-12-27
    check("one in no collection that is in the file still is found", names(keys)[1] == "Crate" and not loose.users_collection, names(keys))
    check("every one held is read in one pass", HeldBlocks.by_key() == {key: HeldBlocks.find(key) for key in keys}, HeldBlocks.by_key())

    # ---- what a person does to the file ----
    keys = fresh()
    for _ in range(2):
        bpy.ops.outliner.orphans_purge(do_local_ids=True, do_linked_ids=True, do_recursive=True)
    check("Purge Unused leaves what is held findable", names(keys) == ["Crate", "Lid", "Walk"], names(keys))

    first = bpy.context.scene
    for kind in ("LINK_COPY", "FULL_COPY"):
        keys = fresh()
        first = bpy.context.scene
        bpy.ops.scene.new(type=kind)
        check(
            f"a scene copy ({kind}) leaves the first scene's objects held",
            bpy.context.scene != first and HeldBlocks.find(keys[0]).name in first.objects and len(holders()) == 1,
            (names(keys), len(holders())),
        )

    keys = fresh()
    other = bpy.data.scenes.new("Other")
    keys.append(HeldBlocks.hold(new("Elsewhere", other)))
    bpy.context.window.scene = other
    reopened()
    check("an object of either of two scenes is found from both", names(keys) == ["Crate", "Lid", "Walk", "Elsewhere"], names(keys))
    away = bpy.data.collections.new("Asset")
    prop = bpy.data.objects.new("Prop", None)
    away.objects.link(prop)
    check("so is one in a collection no scene shows", HeldBlocks.find(HeldBlocks.hold(prop)) == prop)

    keys = fresh()
    saved("one.blend")
    saved("two.blend")
    check("Save As leaves them held", names(keys) == ["Crate", "Lid", "Walk"])
    source = saved("copy.blend", copy=True)
    bpy.ops.wm.open_mainfile(filepath=source)
    check("...and the file a Save Copy wrote", names(keys) == ["Crate", "Lid", "Walk"], names(keys))

    # ---- what crosses to another file ----
    for link in (False, True):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        with bpy.data.libraries.load(source, link=link) as (_, into):
            into.objects = ["Crate"]
        check(
            f"{'a link' if link else 'an append'} of one held object brings it alone",
            [o.name for o in bpy.data.objects] == ["Crate"] and not holders() and not bpy.data.actions and unknown(keys[0]),
            ([o.name for o in bpy.data.objects], len(holders()), list(bpy.data.actions)),
        )
    linked = into.objects[0]
    bpy.context.scene.collection.objects.link(linked)
    key = HeldBlocks.hold(linked)
    reopened()
    found = HeldBlocks.find(key)
    check("a linked object is held", found.library is not None and found.name == "Crate", found)
    own = found.override_create(remap_local_usages=True)
    check("a library override made of it in its place is the one held", HeldBlocks.find(key) == own, HeldBlocks.find(key))
    own.name = "Own"
    reopened()
    check("...renamed, saved and reopened", HeldBlocks.find(key).name == "Own" and HeldBlocks.find(key).override_library is not None, HeldBlocks.find(key))
    bpy.ops.wm.read_factory_settings(use_empty=True)
    with bpy.data.libraries.load(source) as (theirs, into):
        into.scenes = list(theirs.scenes)
    check("an appended scene brings its objects, no holder and no action", sorted(o.name for o in bpy.data.objects) == ["Crate", "Lid"] and not holders() and not bpy.data.actions, [o.name for o in bpy.data.objects])

    # ---- what ships ----
    shipped = []
    for held in (False, True):
        keys = fresh()
        if held:
            record(keys)
        HeldBlocks.prune()
        bpy.data.meshes["Crate"].from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
        glb, fbx = (os.path.join(folder, f"{held}.{kind}") for kind in ("glb", "fbx"))
        bpy.ops.export_scene.gltf(filepath=glb, export_extras=True)
        bpy.ops.export_scene.fbx(filepath=fbx, use_custom_props=True)
        with open(glb, "rb") as fh:
            data = fh.read()
        document = json.loads(data[20 : 20 + struct.unpack("<I", data[12:16])[0]])
        with open(fbx, "rb") as fh:
            data = fh.read()
        words = [word in data for word in (HeldBlocks.NAME.encode(), b"Speaker", b"Walk")]
        for scene in document["scenes"]:
            if list(scene.get("extras", {})) == ["data_internal"]:  # the record itself, which a bare export's extras list
                del scene["extras"]
        shipped.append((document["scenes"], document["nodes"], words))
    check("a GLB with its extras and an FBX carry nothing new", shipped[0] == shipped[1], shipped)

    # ---- whose keys ----
    keys = fresh()
    crate, lid = bpy.data.objects["Crate"], bpy.data.objects["Lid"]
    got = [sorted(HeldBlocks.by_key(owner, own)) for owner, own in ((crate, keys[0]), (lid, keys[0]), (lid, "held_none"), (lid, None))]
    check("the keys of a record whose own finds its owner, and none of any other", got == [sorted(keys), [], [], []], got)

    # ---- let go ----
    keys = fresh()
    record(keys[1:])
    HeldBlocks.prune()
    check("a key no record states is let go, the others are held", unknown(keys[0]) and names(keys[1:]) == ["Lid", "Walk"])
    first = bpy.context.scene
    bpy.ops.scene.new(type="LINK_COPY")
    second = bpy.context.scene
    record([])
    HeldBlocks.prune()
    check("...nor what the record of another scene states", names(keys[1:]) == ["Lid", "Walk"])
    record(keys[2:])
    bpy.data.scenes.remove(first)
    HeldBlocks.prune()
    check("a deleted scene's go", unknown(keys[1]) and names(keys[2:]) == ["Walk"] and bpy.context.scene == second)
    key = HeldBlocks.hold(new("Shut"))
    crate = new("Crate")
    keyed = [crate, crate.shape_key_add(name="Basis").id_data]
    for kind, block in zip(("an object's", "its shape keys'"), keyed):
        block["note"] = {"of": json.dumps({"Shut": key})}
        HeldBlocks.prune()
        check(f"a key in a property of {kind} is kept", not unknown(key))
        del block["note"]
    HeldBlocks.prune()
    check("...and goes with the property", unknown(key))

    record([])
    HeldBlocks.prune()
    check("with nothing held the file holds nothing of it", not holders() and not bpy.data.speakers and HeldBlocks.by_key() == {})
    HeldBlocks.prune()
    check("...and there is nothing to let go", not holders())

    # ---- held outside an undo step ----
    bpy.ops.wm.read_factory_settings(use_empty=True)
    crate = new("Crate")
    bpy.ops.ed.undo_push(message="made")
    key = HeldBlocks.hold(crate)
    crate.location.x = 1
    bpy.ops.ed.undo_push(message="moved")
    bpy.ops.ed.undo()
    check("an undo to before a hold takes it back", unknown(key))
    key = HeldBlocks.hold(bpy.data.objects["Crate"])
    check("...and it can be held again", HeldBlocks.find(key).name == "Crate")
    check("each hold has a key of its own", len({HeldBlocks.hold(bpy.data.objects["Crate"]) for _ in range(3)}) == 3)
    import shutil

    bpy.ops.wm.read_factory_settings(use_empty=True)
    shutil.rmtree(folder, ignore_errors=True)
except Exception as e:  # noqa: BLE001 -- reported as a FAIL line
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())

ok = all(line.startswith("OK") for line in lines)
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
