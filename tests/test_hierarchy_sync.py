"""blendertk Hierarchy Sync engine headless test — mirror of mayatk's ``test_hierarchy_sync``.

Covers the bpy-backed engine: path building, the pure diff-detection passes, stub creation,
quarantine (with the animation-ancestor / -descendant / -own skip guards), reparent repair (with
the keyed-transform shift guard + constraint-safe move + empty-parent reference-preservation), and
the full Pull feature (``ObjectSwapper`` — Add to Scene / Merge Hierarchies / Pull Children / dry
run), and ``HierarchySyncSession`` -- the shared panel's host half: the reference linked as a
library, the analysis, and the trees' scene edits. The panel's own side (its trees, ignored
paths, dialogs) is tentacle's ``tests/test_hierarchy_sync_panel.py``.

Run: blender --background --factory-startup --python blendertk/tests/test_hierarchy_sync.py
"""

import io
import logging
import sys
import os
import tempfile
import shutil
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
MONO = os.path.dirname(REPO)
for p in (REPO, os.path.join(MONO, "pythontk"), os.path.join(MONO, "uitk")):
    if p not in sys.path:
        sys.path.insert(0, p)

lines = []


def check(name, cond, detail=""):
    lines.append(
        f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail else ''}"
    )


tmp = tempfile.mkdtemp(prefix="hier_mgr_test_")
try:
    import bpy
    import blendertk as btk
    from blendertk.env_utils.hierarchy_sync._hierarchy_sync import (
        HierarchySync,
        ObjectSwapper,
    )

    SCOLL = lambda: bpy.context.scene.collection

    def reset():
        bpy.ops.wm.read_factory_settings(use_empty=True)

    def empty(name, parent=None, loc=(0.0, 0.0, 0.0)):
        o = bpy.data.objects.new(name, None)
        o.location = loc
        SCOLL().objects.link(o)
        if parent is not None:
            o.parent = parent
        return o

    def cube(name, parent=None):
        me = bpy.data.meshes.new(name + "Mesh")
        import bmesh

        bm = bmesh.new()
        bmesh.ops.create_cube(bm, size=1.0)
        bm.to_mesh(me)
        bm.free()
        o = bpy.data.objects.new(name, me)
        SCOLL().objects.link(o)
        if parent is not None:
            o.parent = parent
        return o

    def key_loc(o):
        o.location = (0.0, 0.0, 0.0)
        o.keyframe_insert("location", frame=1)
        o.location = (0.0, 0.0, 5.0)
        o.keyframe_insert("location", frame=10)

    def pmap(objs):
        return {HierarchySync.build_path(o): o for o in objs}

    # ------------------------------------------------------------------ build_path / filters
    reset()
    g = empty("Grp")
    c = empty("Child", parent=g)
    check(
        "build_path joins the ancestor chain",
        HierarchySync.build_path(c) == "Grp|Child",
    )
    check("build_path of a root is the bare name", HierarchySync.build_path(g) == "Grp")
    m = cube("Geo")
    check(
        "should_keep_node_by_type excludes matched type",
        HierarchySync.should_keep_node_by_type(m, ["MESH"], exclude=True) is False,
    )
    check(
        "should_keep_node_by_type keeps unmatched type",
        HierarchySync.should_keep_node_by_type(g, ["MESH"], exclude=True) is True,
    )

    # ------------------------------------------------------------------ camera/light type filters
    # Locks the engine params behind the panel's 'Filter Cameras' / 'Filter Lights'
    # diff options (mirror of mayatk's test_filter_cameras_and_lights).
    reset()
    keep = empty("KeepGrp")
    cam_o = bpy.data.objects.new("Cam", bpy.data.cameras.new("Cam"))
    SCOLL().objects.link(cam_o)
    light_o = bpy.data.objects.new("Lamp", bpy.data.lights.new("Lamp", "POINT"))
    SCOLL().objects.link(light_o)
    ref_o = empty("RefOnly")
    check(
        "should_keep_node_by_type excludes CAMERA",
        HierarchySync.should_keep_node_by_type(cam_o, ["CAMERA"], exclude=True)
        is False,
    )
    check(
        "should_keep_node_by_type excludes LIGHT",
        HierarchySync.should_keep_node_by_type(light_o, ["LIGHT"], exclude=True)
        is False,
    )

    hm = HierarchySync(fuzzy_matching=False, dry_run=True)
    d_on = hm.analyze_hierarchies(
        [keep, cam_o, light_o],
        [ref_o],
        filter_meshes=False,
        filter_cameras=True,
        filter_lights=True,
    )
    check(
        "filter_cameras/lights drop cameras+lights from extras",
        "Cam" not in d_on["extra"]
        and "Lamp" not in d_on["extra"]
        and "KeepGrp" in d_on["extra"],
        str(d_on.get("extra")),
    )
    d_off = hm.analyze_hierarchies(
        [keep, cam_o, light_o],
        [ref_o],
        filter_meshes=False,
        filter_cameras=False,
        filter_lights=False,
    )
    check(
        "filters off keep cameras+lights in extras",
        "Cam" in d_off["extra"] and "Lamp" in d_off["extra"],
        str(d_off.get("extra")),
    )

    # ------------------------------------------------------------------ what pairs off
    # The passes are ptk.HierarchyAnalyzer.pair_differences (pythontk tests them).
    # build_path reads a name and a parent, so plain stand-ins may share a leaf.
    from types import SimpleNamespace

    def named(path):
        node = None
        for name in path.split("|"):
            node = SimpleNamespace(name=name, parent=node)
        return node

    hm = HierarchySync(dry_run=True)
    paired = hm.analyze_hierarchies(
        [named(p) for p in ("Other|Leaf", "Grp|Switch", "Grp|A_Long_Console_Boost")],
        [named(p) for p in ("Grp|Leaf", "Grp|Switchh", "Grp|Boost", "Grp|Gone")],
        filter_meshes=False,
    )
    check(
        "analyze pairs a move, a rename and a flattened name; the rest is missing",
        [p["reference_path"] for p in paired["reparented"]] == ["Grp|Leaf"]
        and [p["target_name"] for p in paired["fuzzy_matches"]]
        == ["Grp|Switchh", "Grp|Boost"]
        and hm.missing_objects == ["Grp|Gone"]
        and not hm.extra_objects,
        detail=str(paired),
    )

    # ------------------------------------------------------------------ create_stubs
    reset()
    hm = HierarchySync(dry_run=False)
    created = hm.create_stubs(["A|B|Leaf"])
    a = bpy.data.objects.get("A")
    leaf = bpy.data.objects.get("Leaf")
    check(
        "create_stubs builds the full parent chain",
        a is not None
        and leaf is not None
        and HierarchySync.build_path(leaf) == "A|B|Leaf",
        str(created),
    )
    check("create_stubs tags stubs", leaf.get(HierarchySync.STUB_ATTR) is True)
    # dry-run doesn't touch the scene
    hm2 = HierarchySync(dry_run=True)
    before = len(bpy.data.objects)
    hm2.create_stubs(["X|Y"])
    check("create_stubs dry-run makes no objects", len(bpy.data.objects) == before)

    # ------------------------------------------------------------------ quarantine animation guards
    def quarantine_case(builder, path, skip):
        reset()
        hm = HierarchySync(dry_run=False)
        node, objs = builder()
        hm.current_scene_path_map = pmap(objs)
        moved = hm.quarantine_extras(paths=[path], skip_animated=skip)
        return node, moved

    # (a) node under an ANIMATED ANCESTOR is skipped (the audit's new ancestor check).
    def _b_anc():
        ap = empty("AnimParent")
        key_loc(ap)
        prop = empty("Prop", parent=ap)
        return prop, [ap, prop]

    node, moved = quarantine_case(_b_anc, "AnimParent|Prop", skip=True)
    check(
        "quarantine skips a node under an animated ancestor",
        node.parent.name == "AnimParent" and not moved,
    )
    node, moved = quarantine_case(_b_anc, "AnimParent|Prop", skip=False)
    check(
        "quarantine moves it when skip_animated off", node.parent.name == "_QUARANTINE"
    )

    # (b) node with an ANIMATED DESCENDANT is skipped.
    def _b_desc():
        grp = empty("Grp")
        kid = empty("Kid", parent=grp)
        key_loc(kid)
        return grp, [grp, kid]

    node, moved = quarantine_case(_b_desc, "Grp", skip=True)
    check(
        "quarantine skips a node with an animated descendant",
        node.parent is None and not moved,
    )

    # (c) node with its OWN animation is skipped; a plain extra moves.
    def _b_own():
        grp = empty("Grp")
        key_loc(grp)
        return grp, [grp]

    node, moved = quarantine_case(_b_own, "Grp", skip=True)
    check("quarantine skips a self-animated node", node.parent is None and not moved)

    def _b_plain():
        grp = empty("Grp")
        return grp, [grp]

    node, moved = quarantine_case(_b_plain, "Grp", skip=True)
    check(
        "quarantine moves a plain extra",
        node.parent is not None and node.parent.name == "_QUARANTINE",
    )

    # ------------------------------------------------------------------ fix_reparented guards
    def reparent_case(builder, skip):
        reset()
        hm = HierarchySync(dry_run=False)
        node, objs, item = builder()
        hm.current_scene_path_map = pmap(objs)
        fixed = hm.fix_reparented([item], skip_animated=skip)
        return node, fixed

    # (a) keyed local transform → skipped (would shift world motion).
    def _r_keyed():
        wp = empty("WrongParent")
        mv = empty("Moved", parent=wp)
        key_loc(mv)
        return (
            mv,
            [wp, mv],
            {
                "current_path": "WrongParent|Moved",
                "reference_path": "RightParent|Moved",
            },
        )

    node, fixed = reparent_case(_r_keyed, skip=True)
    check(
        "fix_reparented skips a keyed-transform node",
        node.parent.name == "WrongParent" and not fixed,
    )
    node, fixed = reparent_case(_r_keyed, skip=False)
    check(
        "fix_reparented moves the keyed node when skip off",
        node.parent.name == "RightParent",
    )

    # (b) constraint-only node still moves (constraints are parent-agnostic, like Maya).
    def _r_constraint():
        wp = empty("WrongParent")
        tgt = empty("Tgt")
        mv = empty("Moved", parent=wp)
        con = mv.constraints.new("COPY_LOCATION")
        con.target = tgt
        return (
            mv,
            [wp, tgt, mv],
            {
                "current_path": "WrongParent|Moved",
                "reference_path": "RightParent|Moved",
            },
        )

    node, fixed = reparent_case(_r_constraint, skip=True)
    check(
        "fix_reparented moves a constraint-only node",
        node.parent.name == "RightParent" and fixed,
    )

    # (c) empty source parent that exists in the reference is PRESERVED (audit fix).
    reset()
    hm = HierarchySync(dry_run=False)
    sp = empty("SrcParent")
    mv = empty("Moved", parent=sp)
    hm.current_scene_path_map = pmap([sp, mv])
    hm.reference_scene_path_map = {
        "SrcParent": sp
    }  # SrcParent is a real reference node
    hm.fix_reparented(
        [{"current_path": "SrcParent|Moved", "reference_path": "Dest|Moved"}],
        skip_animated=True,
    )
    check(
        "fix_reparented preserves an empty parent that exists in the reference",
        bpy.data.objects.get("SrcParent") is not None,
    )

    # a source parent NOT in the reference is cleaned up.
    reset()
    hm = HierarchySync(dry_run=False)
    sp = empty("StubParent")
    HierarchySync._finalize_stub_node(sp)
    mv = empty("Moved", parent=sp)
    hm.current_scene_path_map = pmap([sp, mv])
    hm.reference_scene_path_map = {}
    hm.fix_reparented(
        [{"current_path": "StubParent|Moved", "reference_path": "Dest|Moved"}],
        skip_animated=True,
    )
    check(
        "fix_reparented cleans up an orphaned empty stub parent",
        bpy.data.objects.get("StubParent") is None,
    )

    # ------------------------------------------------------------------ fix_fuzzy_renames
    reset()
    hm = HierarchySync(dry_run=False)
    grp = empty("Grp")
    bad = empty("Switchh", parent=grp)
    hm.current_scene_path_map = pmap([grp, bad])
    hm.fix_fuzzy_renames([{"current_name": "Grp|Switchh", "target_name": "Grp|Switch"}])
    check("fix_fuzzy_renames renames to the reference leaf", bad.name == "Switch")

    # ------------------------------------------------------------------ Pull (ObjectSwapper)
    # Author a reference .blend: Root(empty at 5,0,0) > Body(mesh, material + keyed location).
    src = os.path.join(tmp, "ref.blend")
    reset()
    root = empty("Root", loc=(5.0, 0.0, 0.0))
    body = cube("Body", parent=root)
    body.location = (0.0, 2.0, 0.0)
    mat = bpy.data.materials.new("BodyMat")
    body.data.materials.append(mat)
    key_loc(body)
    body.location = (0.0, 2.0, 0.0)
    bpy.ops.wm.save_as_mainfile(filepath=src)

    def link_ref():
        btk.link_blend_file(src, link=True, instance=False)
        return {
            HierarchySync.build_path(o): o
            for o in bpy.data.objects
            if o.library is not None
        }

    # (1) Add to Scene: single object appended local, grafted under a rebuilt Root stub.
    reset()
    ref_map = link_ref()
    sw = ObjectSwapper(dry_run=False, pull_mode="Add to Scene", pull_children=False)
    ok = sw.pull_objects_from_reference(["Root|Body"], src, ref_map)
    pulled = next(
        (
            o
            for o in bpy.context.scene.objects
            if o.library is None and o.name.split(".")[0] == "Body"
        ),
        None,
    )
    check("pull Add-to-Scene returns success", ok)
    check(
        "pulled object is a LOCAL copy",
        pulled is not None and pulled.library is None and pulled.data.library is None,
    )
    check(
        "pulled object carries its material",
        pulled is not None
        and any(
            ms.material and ms.material.library is None for ms in pulled.material_slots
        ),
    )
    check(
        "pulled object carries its animation",
        pulled is not None and pulled.animation_data and pulled.animation_data.action,
    )
    check(
        "pulled object grafted under a local Root",
        pulled is not None
        and pulled.parent is not None
        and pulled.parent.name.split(".")[0] == "Root"
        and pulled.parent.library is None,
    )

    # (2) dry-run pulls nothing.
    reset()
    ref_map = link_ref()
    sw = ObjectSwapper(dry_run=True, pull_mode="Add to Scene")
    ok = sw.pull_objects_from_reference(["Root|Body"], src, ref_map)
    check(
        "pull dry-run reports success but changes nothing",
        ok
        and not any(
            o.library is None and o.name.split(".")[0] == "Body"
            for o in bpy.context.scene.objects
        ),
    )

    # (3) Merge Hierarchies: replaces an existing stub at the target path (exact name, no dupe).
    reset()
    hm = HierarchySync(dry_run=False)
    hm.create_stubs(["Root|Body"])  # a stub Body under a stub Root
    ref_map = link_ref()
    sw = ObjectSwapper(
        dry_run=False, pull_mode="Merge Hierarchies", pull_children=False
    )
    sw.pull_objects_from_reference(["Root|Body"], src, ref_map)
    local_bodies = [
        o for o in bpy.context.scene.objects if o.library is None and o.name == "Body"
    ]
    check("pull Merge takes the exact clean name (no .001)", len(local_bodies) == 1)
    check(
        "pull Merge replaced the stub with real geometry",
        local_bodies and local_bodies[0].type == "MESH",
    )

    # (3b) Merge PRESERVES an existing that carries animation (no silent data loss).
    reset()
    hm = HierarchySync(dry_run=False)
    hm.create_stubs(["Root"])
    existing_body = cube("Body", parent=bpy.data.objects["Root"])
    key_loc(existing_body)  # the local Body has animation the reference lacks
    ref_map = link_ref()
    sw = ObjectSwapper(
        dry_run=False, pull_mode="Merge Hierarchies", pull_children=False
    )
    ok = sw.pull_objects_from_reference(["Root|Body"], src, ref_map)
    check(
        "pull Merge preserves an animated existing (skips, no data loss)",
        not ok
        and existing_body.name == "Body"
        and existing_body.animation_data
        and existing_body.animation_data.action is not None,
    )

    # (4) Pull Children: the whole subtree comes in under one graft.
    reset()
    ref_map = link_ref()
    sw = ObjectSwapper(dry_run=False, pull_mode="Add to Scene", pull_children=True)
    sw.pull_objects_from_reference(["Root"], src, ref_map)
    local_root = next(
        (
            o
            for o in bpy.context.scene.objects
            if o.library is None and o.name.split(".")[0] == "Root"
        ),
        None,
    )
    check(
        "pull children brings the subtree",
        local_root is not None
        and any(ch.name.split(".")[0] == "Body" for ch in local_root.children),
    )

    # ------------------------------------------------------------------ FBX reference staging
    # A .fbx reference must work exactly like a .blend one (mayatk's first-class reference format).
    # Author an FBX, then stage → temp .blend → link → pull, and verify the user's file stays clean.
    reset()
    empty("FbxGrp")
    fbody = cube("FbxBody", parent=bpy.data.objects["FbxGrp"])
    fbody.data.materials.append(bpy.data.materials.new("FbxMat"))
    key_loc(
        fbody
    )  # animation -> the FBX importer creates a fake-user "Take 001" action
    fbx_path = os.path.join(tmp, "asm.fbx")
    bpy.ops.export_scene.fbx(filepath=fbx_path, use_selection=False, bake_anim=True)

    check(
        ".blend reference passes straight through",
        HierarchySync.stage_reference_blend(os.path.join(tmp, "x.blend"))
        == (os.path.join(tmp, "x.blend"), None),
    )
    check(
        "unsupported format is rejected",
        HierarchySync.stage_reference_blend(os.path.join(tmp, "x.obj")) == (None, None),
    )
    # The staging gate and the reference browser share ONE format contract: every listed
    # extension is accepted, everything else refused -- so the dialog filter
    # built from this list can never offer a file the gate then rejects.
    formats = HierarchySync.get_supported_formats()
    check(
        "get_supported_formats lists exactly the gate's formats (.blend, .fbx, .ma, .mb)",
        set(formats) == {".blend", ".fbx", ".ma", ".mb"},
        str(formats),
    )

    reset()
    empty("UserObj")  # pre-existing user content that staging must not disturb
    before_names = {o.name for o in bpy.data.objects}
    before_actions = {a.name for a in bpy.data.actions}
    before_materials = {m.name for m in bpy.data.materials}
    blend_path, temp_blend = HierarchySync.stage_reference_blend(fbx_path)
    check(
        "stage_reference_blend converts FBX to a temp .blend",
        bool(blend_path) and blend_path == temp_blend and os.path.isfile(temp_blend),
    )
    # No leftover datablocks of ANY type — objects, materials, OR the fake-user actions the FBX
    # importer creates (which retain a user and leak unless the fake user is cleared first).
    check(
        "staging leaves the user's file clean (no leftover import datablocks)",
        {o.name for o in bpy.data.objects} == before_names
        and {m.name for m in bpy.data.materials} == before_materials
        and {a.name for a in bpy.data.actions} == before_actions,
    )

    reset()
    n = btk.link_blend_file(temp_blend, link=True, instance=False)
    fbx_ref_map = {
        HierarchySync.build_path(o): o
        for o in bpy.data.objects
        if o.library is not None
    }
    check(
        "FBX-staged reference preserves the hierarchy", "FbxGrp|FbxBody" in fbx_ref_map
    )
    sw = ObjectSwapper(dry_run=False, pull_mode="Add to Scene", pull_children=False)
    sw.pull_objects_from_reference(["FbxGrp|FbxBody"], temp_blend, fbx_ref_map)
    fpulled = next(
        (
            o
            for o in bpy.context.scene.objects
            if o.library is None and o.name.split(".")[0] == "FbxBody"
        ),
        None,
    )
    check(
        "pull from an FBX-staged reference yields a local object with its material",
        fpulled is not None
        and fpulled.library is None
        and any(ms.material for ms in fpulled.material_slots),
    )
    if os.path.isfile(temp_blend):
        os.remove(temp_blend)

    # ------------------------------------------------------------------ FBX staging: name collision
    # Regression for the .001-suffix bug: a Hierarchy Sync reference by design shares object names
    # with the current scene. The old in-process staging imported the FBX into the LIVE scene, so
    # every colliding object was suffixed .001 and that suffix was baked into the staged .blend —
    # shifting every reference path and detonating the diff into a fuzzy-match explosion. Staging in
    # a fresh headless Blender must keep the names CLEAN even under a full collision.
    reset()
    cg = empty("ColGrp")
    cube("ColBody", parent=cg)
    collide_fbx = os.path.join(tmp, "collide.fbx")
    bpy.ops.export_scene.fbx(filepath=collide_fbx, use_selection=False)

    reset()
    cg2 = empty(
        "ColGrp"
    )  # SAME names as the reference -> forces a .001 collision on any live import
    cube("ColBody", parent=cg2)
    _, collide_temp = HierarchySync.stage_reference_blend(collide_fbx)
    check(
        "collision staging produced a temp .blend",
        bool(collide_temp) and os.path.isfile(collide_temp),
    )
    if collide_temp:
        n_c = btk.link_blend_file(collide_temp, link=True, instance=False)
        collide_ref = [o for o in bpy.data.objects if o.library is not None]
        ref_paths = sorted(HierarchySync.build_path(o) for o in collide_ref)
        check(
            "staged reference names are CLEAN under collision (no .001)",
            ref_paths == ["ColGrp", "ColGrp|ColBody"],
            detail=str(ref_paths),
        )
        # The whole point: an identical hierarchy now diffs to ZERO fuzzy matches (was N pre-fix).
        current_local = [o for o in bpy.context.scene.objects if o.library is None]
        cdiff = HierarchySync(fuzzy_matching=True, dry_run=True).analyze_hierarchies(
            current_local, collide_ref, filter_meshes=False
        )
        check(
            "collision diff finds 0 fuzzy matches (was a fuzzy explosion pre-fix)",
            len(cdiff.get("fuzzy_matches", [])) == 0,
            detail=str(len(cdiff.get("fuzzy_matches", []))),
        )
        check(
            "collision diff finds 0 missing / 0 extra",
            not cdiff.get("missing") and not cdiff.get("extra"),
        )
        os.remove(collide_temp)

    # ------------------------------------------------------------------ a Maya scene as reference
    # The team's .ma is compared with the open scene: converted as the Reference Manager
    # converts one, with no Maya, and held as any other reference is.
    maya_ref = os.path.join(tmp, "master.ma")
    with open(maya_ref, "w") as fh:
        fh.write(
            '//Maya ASCII 2025 scene\nrequires maya "2025";\ncurrentUnit -l centimeter -a degree -t ntsc;\n'
            'createNode transform -n "MaGrp";\ncreateNode transform -n "MaKept" -p "MaGrp";\n'
            'createNode transform -n "MaLost" -p "MaGrp";\n\tsetAttr ".t" -type "double3" 0 100 0 ;\n'
        )
    from blendertk.env_utils.hierarchy_sync.hierarchy_sync_session import HierarchySyncSession

    reset()
    ma_grp = empty("MaGrp")
    empty("MaKept", parent=ma_grp)
    ma_session = HierarchySyncSession()
    ma_diff = ma_session.analyze(maya_ref) and ma_session.diff_result
    check(
        "a .ma reference is compared by its paths",
        bool(ma_diff) and list(ma_diff.get("missing", [])) == ["MaGrp|MaLost"] and not ma_diff.get("extra"),
        detail=str(ma_diff and {k: ma_diff.get(k) for k in ("missing", "extra")}),
    )
    staged_ma = ma_session._held.reference.temp_blend
    check("its converted file is the session's to remove", bool(staged_ma) and os.path.isfile(staged_ma))
    ma_session.release_reference()
    check("and goes with the reference", bool(staged_ma) and not os.path.exists(staged_ma))

    class _Told:
        def __init__(self):
            self.seen = []

        def __getattr__(self, level):
            return lambda msg: self.seen.append((level, msg))

    told = _Told()
    broken = os.path.join(tmp, "not_a_scene.mb")
    with open(broken, "wb") as fh:
        fh.write(b"not a Maya scene")
    check(
        "one that cannot be converted is said, and no reference",
        HierarchySync.stage_reference_blend(broken, logger=told) == (None, None)
        and any(lvl == "error" and "not_a_scene.mb" in msg for lvl, msg in told.seen),
        detail=str(told.seen),
    )

    # ------------------------------------------------------------------ FBX staging: every take
    # The worker imports through FbxUtils.import_fbx, so a split file stages ALL its animation
    # (a Pull appends the staged object WITH its action) -- and, the staged .blend being a
    # throwaway, with stash=False: nothing parked in Key Stash, the takes left out named in a
    # warning the parent relays.
    import pythontk as ptk
    from blendertk.env_utils.fbx_utils import FbxUtils

    reset()
    bpy.context.scene.frame_start, bpy.context.scene.frame_end = 1, 100
    tk = cube("TkBody")
    for f in range(1, 101):
        tk.location.x = f * 0.1
        tk.keyframe_insert("location", index=0, frame=f)
    shots_fbx = os.path.join(tmp, "shots_only.fbx")
    FbxUtils.apply_takes([("early", 1, 30), ("late", 50, 70)])
    try:
        FbxUtils.export(filepath=shots_fbx, objects=[tk], bake_anim=True)
    finally:
        FbxUtils.reset_takes()
    ptk.FbxMedia.drop_takes(shots_fbx, names=["Scene"])
    # A clip library beside it: Walk and Run key the same channel differently.
    walk = tk.animation_data.action
    run = bpy.data.actions.new("Run")
    tk.animation_data.action = run
    for f in range(1, 21):
        tk.location.x = -f
        tk.keyframe_insert("location", index=0, frame=f)
    library_fbx = os.path.join(tmp, "library.fbx")
    bpy.ops.export_scene.fbx(
        filepath=library_fbx,
        use_selection=False,
        bake_anim=True,
        bake_anim_use_all_actions=True,
        bake_anim_use_nla_strips=False,
    )
    tk.animation_data.action = walk

    class _Log:
        def __init__(self):
            self.seen = []

        def __getattr__(self, level):
            return lambda msg: self.seen.append((level, msg))

    def staged_actions(path, log=None):
        """``{action: [key frames]}`` of the .blend *path* stages to."""
        _blend, staged = HierarchySync.stage_reference_blend(path, logger=log)
        if not staged:
            return None
        with bpy.data.libraries.load(staged, link=False) as (src, dst):
            dst.actions = list(src.actions)
        found = {}
        for act in dst.actions:
            frames = []
            for layer in act.layers:
                for strip in layer.strips:
                    for bag in strip.channelbags:
                        for fc in bag.fcurves:
                            if fc.data_path == "location" and fc.array_index == 0:
                                frames = [round(k.co.x) for k in fc.keyframe_points]
            found[act.name] = frames
            bpy.data.actions.remove(act)
        os.remove(staged)
        return found

    reset()
    shots = staged_actions(shots_fbx)
    check(
        "a Shots Only FBX stages with every shot's keys on one action",
        shots is not None
        and list(shots) == ["TkBody|Take 001"]
        and shots["TkBody|Take 001"] == list(range(1, 31)) + list(range(50, 71)),
        detail=str({k: len(v) for k, v in (shots or {}).items()}),
    )
    log = _Log()
    reset()
    library = staged_actions(library_fbx, log)
    left_out = [m for lvl, m in log.seen if lvl == "warning" and "left out" in m]
    check(
        "a clip-library FBX stages with stash=False: no Key Stash action, the take left "
        "out named in a relayed warning",
        library is not None
        and not [n for n in library if n.startswith("keyStash")]
        and len(library) == 1
        and len(left_out) == 1,
        detail=f"{library} {log.seen}",
    )

    # ------------------------------------------------------------------ delete_objects: cascade
    # Maya parity (slot b018): cmds.delete removes the whole subtree, but a bare
    # bpy.data.objects.remove() re-roots the children — leaving them in the scene (and shifting
    # their world transform once the parent's transform vanishes).
    from blendertk.env_utils.hierarchy_sync._hierarchy_sync import HierarchySync

    reset()
    droot = empty("DelRoot")
    dkid = empty("DelKid", parent=droot)
    empty("DelGrand", parent=dkid)
    empty("DelSolo")
    deleted = HierarchySync.delete_objects([droot])
    check(
        "delete_objects removes the whole subtree",
        set(deleted) == {"DelRoot", "DelKid", "DelGrand"},
        detail=str(sorted(deleted)),
    )
    check(
        "subtree objects are gone from the blend data",
        all(bpy.data.objects.get(n) is None for n in ("DelRoot", "DelKid", "DelGrand")),
    )
    check("unrelated object survives", bpy.data.objects.get("DelSolo") is not None)

    # An overlapping selection (parent AND child both selected) must not double-delete.
    r2 = empty("DelRoot2")
    empty("DelKid2", parent=r2)
    deleted = HierarchySync.delete_objects([r2, bpy.data.objects["DelKid2"]])
    check(
        "delete_objects dedups an overlapping selection",
        sorted(deleted) == ["DelKid2", "DelRoot2"],
        detail=str(sorted(deleted)),
    )

    # ------------------------------------------------------------------ HierarchySyncSession
    # The shared Hierarchy Sync panel's host half (tentacle slots/tools/hierarchy_sync.py).
    from blendertk.env_utils.hierarchy_sync.hierarchy_sync_session import (
        HierarchySyncSession,
    )

    reset()
    s_root = empty("SRoot")
    empty("SKid", parent=s_root)
    empty("SOnlyRef", parent=s_root)
    s_ref = os.path.join(tmp, "session_ref.blend")
    bpy.ops.wm.save_as_mainfile(filepath=s_ref, copy=True)
    bpy.data.objects.remove(bpy.data.objects["SOnlyRef"], do_unlink=True)
    s_extra = empty("SExtra")

    session = HierarchySyncSession()
    check("session: nothing held at first", not session.is_loaded(s_ref))
    ref_objects = session.load_reference(s_ref)
    check(
        "session: load_reference links the reference's objects",
        bool(ref_objects) and all(o.library is not None for o in ref_objects),
        detail=str([o.name for o in ref_objects or []]),
    )
    check("session: the reference is held", session.is_loaded(s_ref))
    again = session.load_reference(s_ref)
    check(
        "session: a second load reuses the held link",
        len(bpy.data.libraries) == 1 and len(again or []) == len(ref_objects),
    )
    local_names = {o.name for o in session.current_scene_nodes()}
    check(
        "session: current_scene_nodes leaves the linked reference out",
        all(o.library is None for o in session.current_scene_nodes())
        and {"SRoot", "SKid", "SExtra"} <= local_names,
        detail=str(sorted(local_names)),
    )
    ok = session.analyze(s_ref, fuzzy_matching=False, dry_run=True)
    diff = session.diff_result or {}
    check(
        "session: analyze diffs the scene against the held reference",
        ok and "SRoot|SOnlyRef" in diff.get("missing", []) and "SExtra" in diff.get("extra", []),
        detail=str(diff),
    )
    session.clear_analysis()
    check(
        "session: clear_analysis drops the diff and releases the library",
        session.diff_result is None
        and not bpy.data.libraries
        and bpy.data.collections.get(HierarchySyncSession.HOST.REFERENCE_SANDBOX_COLLECTION) is None
        and not session.is_loaded(s_ref),
    )

    # The repair and the pull: each live one is one undo step, a dry one none.
    from unittest import mock

    with mock.patch.object(btk.CoreUtils, "undo_push") as pushed:
        session.analyze(s_ref, fuzzy_matching=False)
        session.repair(quarantine_extras=False, dry_run=True)
        session.pull(["SRoot|SOnlyRef"], s_ref, dry_run=True)
        check(
            "session: a dry repair and pull change nothing and take no undo step",
            bpy.data.objects.get("SOnlyRef").library is not None
            and not pushed.called
            and session.diff_result is not None,
        )
        repaired = session.repair(quarantine_extras=False, dry_run=False)
        stub = next((o for o in session.current_scene_nodes() if o.name == "SOnlyRef"), None)
        check(
            "session: a live repair stubs what is missing, in one undo step",
            repaired and stub is not None and stub.parent == s_root
            and [c.args for c in pushed.call_args_list]
            == [("Hierarchy Sync: Repair Hierarchies",)]
            and session.diff_result is None
            and session.is_loaded(s_ref),
            detail=str(pushed.call_args_list),
        )
        bpy.data.objects.remove(stub, do_unlink=True)
        pushed.reset_mock()
        pulled = session.pull(["SRoot|SOnlyRef"], s_ref, dry_run=False)
        landed = bpy.data.objects.get("SOnlyRef")
        check(
            "session: a live pull brings a local copy, in one undo step",
            pulled and landed is not None and landed.library is None
            and landed.parent == s_root
            and [c.args for c in pushed.call_args_list]
            == [("Hierarchy Sync: Pull Objects",)]
            and session.is_loaded(s_ref),
            detail=str(pushed.call_args_list),
        )
        bpy.data.objects.remove(landed, do_unlink=True)
    session.release_reference()
    check("session: a release leaves nothing linked", not bpy.data.libraries)

    s_kid = bpy.data.objects["SKid"]
    items, roots = HierarchySyncSession.hierarchy_structure([s_root, s_kid])
    check(
        "session: hierarchy_structure keys by path, parent by key",
        roots == ["SRoot"]
        and items["SRoot|SKid"]["parent"] == "SRoot"
        and items["SRoot|SKid"]["display_name"] == "SKid"
        and items["SRoot|SKid"]["node_name"] == "SKid"
        and items["SRoot|SKid"]["object"] == s_kid,
        detail=str(sorted(items)),
    )
    check(
        "session: node_path / node_name / node_alive over an object",
        HierarchySyncSession.node_path(s_kid) == "SRoot|SKid"
        and HierarchySyncSession.node_name(s_kid) == "SKid"
        and HierarchySyncSession.node_alive(s_kid)
        and not HierarchySyncSession.node_alive("open_scene_placeholder")
        and HierarchySyncSession.node_path("SRoot") == "",
    )
    check(
        "session: Blender paths are compared as they are",
        HierarchySyncSession.clean_path("Armature|mixamorig:Hips") == "Armature|mixamorig:Hips",
    )

    renamed = session.rename_nodes([(s_kid, "SKid2"), (s_extra, "SExtra"), (None, "X")])
    check(
        "session: rename_nodes renames, skipping an unchanged name or no object",
        renamed[0] == s_kid and s_kid.name == "SKid2" and renamed[1:] == [None, None],
        detail=str(renamed),
    )
    moved = session.reparent_nodes([(s_kid, None), (s_extra, s_root)])
    check(
        "session: reparent_nodes moves to the world and under an object",
        moved == 2 and s_kid.parent is None and s_extra.parent == s_root,
    )
    check(
        "session: a move already in place is skipped",
        session.reparent_nodes([(s_extra, s_root)]) == 0,
    )
    check(
        "session: select_nodes selects the objects",
        session.select_nodes([s_root, "SRoot"]) == 1 and s_root.select_get(),
    )
    deleted = session.delete_nodes([s_root, "placeholder"])
    check(
        "session: delete_nodes deletes the subtree",
        set(deleted) == {"SRoot", "SExtra"} and bpy.data.objects.get("SRoot") is None,
        detail=str(sorted(deleted)),
    )
    check(
        "session: the file types",
        {".blend", ".fbx"} <= set(HierarchySyncSession.reference_formats())
        and HierarchySyncSession.SCENE_FILE_TYPES == ("*.blend",),
    )

    # Undone for real, the reference held and asked for again as the panel's refresh does.
    sandbox = HierarchySyncSession.HOST.REFERENCE_SANDBOX_COLLECTION

    def local():
        return sorted(o.name for o in bpy.data.objects if o.library is None)

    def one_undo(edit):
        """What the scene holds after *edit* on a held session, and after one undo."""
        reset()
        empty("SKid", parent=empty("SRoot"))
        bpy.ops.ed.undo_push(message="baseline")
        empty("Mine")
        bpy.ops.ed.undo_push(message="mine")
        held = HierarchySyncSession()
        held.analyze(s_ref, fuzzy_matching=False)
        edit(held)
        held.load_reference(s_ref)
        edited = local()
        bpy.ops.ed.undo()
        undone = local()
        again = held.load_reference(s_ref)
        linked = bool(again) and all(o.library is not None for o in again)
        held.clear_analysis()
        left = [lib.name for lib in bpy.data.libraries], bpy.data.collections.get(sandbox)
        return edited, undone, linked, left

    for name, edit, brought, undone in (
        (
            "repair",
            lambda s: s.repair(quarantine_extras=False, dry_run=False),
            ["SOnlyRef"],
            ["Mine", "SKid", "SRoot"],
        ),
        (
            "pull",
            lambda s: s.pull(["SRoot|SOnlyRef"], s_ref, dry_run=False),
            ["SOnlyRef"],
            ["Mine", "SKid", "SRoot"],
        ),
        (
            "dry pull",
            lambda s: s.pull(["SRoot|SOnlyRef"], s_ref, dry_run=True),
            [],
            ["SKid", "SRoot"],
        ),
    ):
        got = one_undo(edit)
        check(
            f"session: one undo after a {name}, and the session still works",
            got == (sorted(["Mine", "SKid", "SRoot"] + brought), undone, True, ([], None)),
            detail=str(got),
        )

    if HERE not in sys.path:
        sys.path.insert(0, HERE)
    from scene_states import undone_in_sculpt_mode

    for name, edit in (
        ("repair", lambda s: s.repair(quarantine_extras=False, dry_run=False)),
        ("pull", lambda s: s.pull(["SRoot|SOnlyRef"], s_ref, dry_run=False)),
        ("delete", lambda s: s.delete_nodes([bpy.data.objects["SKid"]])),
    ):
        reset()
        empty("SKid", parent=empty("SRoot"))
        held = HierarchySyncSession()

        def run():
            if name != "delete":
                held.analyze(s_ref, fuzzy_matching=False)
            edit(held)
            held.clear_analysis()

        fault = undone_in_sculpt_mode(run)
        check(f"session: in Sculpt Mode, one undo takes a {name} back", not fault, fault)
        # the steps hold the reference the edit was made with
        held.load_reference(s_ref)
        held.clear_analysis()
        left = [o.name for o in bpy.data.objects if o.library], bpy.data.collections.get(sandbox)
        check(f"session: ... and no reference stays after a {name}", left == ([], None), left)

    # Two objects of one leaf name, told apart by Blender's suffix: a pull takes the one at the path.
    reset()
    for place, x in (("DupA", 1.0), ("DupB", 2.0)):
        empty("DupBox", loc=(x, 0.0, 0.0), parent=empty(place))
    d_ref = os.path.join(tmp, "dup_ref.blend")
    bpy.ops.wm.save_as_mainfile(filepath=d_ref, copy=True)

    def dup_boxes():
        """The scene's own boxes: ``{their group: where they stand}``."""
        return {
            o.parent.name: round(o.matrix_world.translation.x, 3)
            for o in bpy.data.objects
            if o.library is None and o.name.startswith("DupBox")
        }

    for target, got in (("DupA|DupBox", {"DupA": 1.0}), ("DupB|DupBox.001", {"DupB": 2.0})):
        for mode in ("Add to Scene", "Merge Hierarchies"):
            for children in (False, True):
                reset()
                dup = HierarchySyncSession()
                keys = [dup.node_path(o) for o in dup.load_reference(d_ref)]
                ok = dup.pull([target], d_ref, dry_run=False, pull_mode=mode, pull_children=children)
                bpy.context.view_layer.update()
                check(
                    f"session: a pull brings the one object at its path ({target}, {mode}, {children})",
                    target in keys and ok and dup_boxes() == got,
                    detail=f"{keys} {dup_boxes()}",
                )
                dup.release_reference()
    # A merge leaves another group's object of that name alone.
    reset()
    empty("DupBox", loc=(20.0, 0.0, 0.0), parent=empty("DupB"))
    dup = HierarchySyncSession()
    dup.pull(["DupA|DupBox"], d_ref, dry_run=False, pull_mode="Merge Hierarchies")
    bpy.context.view_layer.update()
    check(
        "session: a merge replaces only what stands at the target's path",
        dup_boxes() == {"DupA": 1.0, "DupB": 20.0},
        detail=str(dup_boxes()),
    )
    check(
        "session: a path the reference lacks is no match",
        not dup.pull(["DupC|DupBox"], d_ref, dry_run=True),
    )
    dup.release_reference()

    # One that cannot be linked is refused: the open file itself, no .blend at all.
    reset()
    empty("Own")
    own = os.path.join(tmp, "own.blend")
    bpy.ops.wm.save_as_mainfile(filepath=own)
    broken_blend = os.path.join(tmp, "broken.blend")
    with open(broken_blend, "w", encoding="utf-8") as file:
        file.write("no scene")
    for path in (own, broken_blend):
        loaded = HierarchySyncSession().load_reference(path)
        check(
            f"session: a reference that cannot be linked is refused ({os.path.basename(path)})",
            loaded is None and not bpy.data.collections and not bpy.data.libraries,
            detail=f"{loaded} {list(bpy.data.collections)}",
        )

    # A reference that brings no object in leaves nothing behind.
    for name, collections in (("no_objects", ()), ("empty_collection", ("Bare",))):
        reset()
        for coll in collections:
            SCOLL().children.link(bpy.data.collections.new(coll))
        bare = os.path.join(tmp, f"{name}.blend")
        bpy.ops.wm.save_as_mainfile(filepath=bare, copy=True)
        reset()
        loaded = HierarchySyncSession().load_reference(bare)
        check(
            f"session: a reference with nothing in it is refused and gone ({name})",
            loaded is None and not bpy.data.libraries and not bpy.data.collections,
            detail=f"{loaded} {list(bpy.data.libraries)} {list(bpy.data.collections)}",
        )

    # Bug: a save while a reference was held wrote it into the file, and what gathers
    # the scene to deliver it or to record it took it too. Fixed: 2026-12-24
    from blendertk.core_utils.diagnostics.scene_audit import SceneAnalyzer
    from blendertk.env_utils.handoff_export import BlenderExportMixin, BridgeHost
    from blendertk.env_utils.ma_file.ma_stating import MaStating

    def dressed(name):
        """A cube in a collection of its own, a material on it, keyed."""
        cube_ = cube(name)
        material = bpy.data.materials.new(f"{name}_MAT")
        cube_.data.materials.append(material)
        key_loc(cube_)
        collection = bpy.data.collections.new(f"{name}_COLL")
        SCOLL().children.link(collection)
        collection.objects.link(cube_)
        SCOLL().objects.unlink(cube_)
        return cube_

    def scene_record():
        """All a file holds that a person sees."""
        return {
            kind: sorted(block.name for block in getattr(bpy.data, kind))
            for kind in ("objects", "meshes", "materials", "actions", "collections", "libraries")
        }

    reset()
    dressed("REF_BOX")
    held_ref = os.path.join(tmp, "held_ref.blend")
    bpy.ops.wm.save_as_mainfile(filepath=held_ref, copy=True)
    reset()
    dressed("MINE")
    mine, audited = scene_record(), SceneAnalyzer._collect_overview()
    session = HierarchySyncSession()
    session.load_reference(held_ref)

    names = lambda objs: sorted(o.name for o in objs)
    for scope in ("selected", "visible", "all"):
        for what, taken in (
            ("exporter", btk.SceneExporter.objects_to_export(scope)),
            ("bridge", BridgeHost.resolve_scope(scope)),
            ("hand-off", BridgeHost.resolve_scope(scope, BlenderExportMixin())),
        ):
            check(
                f"held reference: no part of the {what}'s '{scope}'",
                names(taken) == ([] if scope == "selected" else ["MINE"]),
                detail=names(taken),
            )
    now = SceneAnalyzer._collect_overview()
    check(
        "held reference: no part of the scene audit",
        now == audited,
        detail={k: (audited[k], now[k]) for k in now if now[k] != audited[k]},
    )
    # Whole without it: the scene's markers cross with the whole scene alone.
    bpy.context.scene.timeline_markers.new("HELD_MARK", frame=3)
    stated = os.path.join(tmp, "stated.ma")
    for what, objects in (
        ("the scene", None),
        ("a whole-scene send", BlenderExportMixin()._scene_objects()),
    ):
        sent = names(MaStating.save(stated, objects).sent)
        with open(stated, encoding="utf-8") as file:
            marked = "HELD_MARK" in file.read()
        check(
            f"held reference: the Maya scene of {what} is whole without it",
            sent == ["MINE"] and marked,
            detail=f"{sent}, markers {marked}",
        )
    exported = os.path.join(tmp, "exported.blend")
    btk.EnvUtils.export_scene(exported, "blend")
    saved = os.path.join(tmp, "saved.blend")
    for _ in range(2):  # what the first save left costs the second nothing
        bpy.ops.wm.save_as_mainfile(filepath=saved)
    check("held reference: a save leaves it held", session.is_loaded(held_ref))
    session.pull(["REF_BOX"], held_ref, dry_run=False)
    pulled = os.path.join(tmp, "pulled.blend")
    bpy.ops.wm.save_as_mainfile(filepath=pulled)
    for path in (exported, saved):
        bpy.ops.wm.open_mainfile(filepath=path)
        check(
            f"held reference: not in {os.path.basename(path)}",
            scene_record() == mine,
            detail=scene_record(),
        )
    bpy.ops.wm.open_mainfile(filepath=pulled)
    box = bpy.data.objects.get("REF_BOX")
    check(
        "held reference: what was pulled of it is saved, with its material and keys",
        box is not None
        and box.library is None
        and box.name in bpy.context.scene.objects
        and [slot.material.name for slot in box.material_slots] == ["REF_BOX_MAT"]
        and box.animation_data.action is not None
        and not bpy.data.libraries,
        detail=scene_record(),
    )

    # Bug: a release removed a library the scene had linked itself, with what a person
    # made of it, and the held data they had taken into use. Fixed: 2026-12-24
    def held_block(kind, name):
        return next(b for b in getattr(bpy.data, kind) if b.name == name and b.library)

    def wear_it(session, path, worn):
        """Put the material that *path*'s REF_BOX has on *worn*."""
        session.load_reference(path)
        worn.data.materials[0] = held_block("materials", "REF_BOX_MAT")

    for what, instance in (("instance", True), ("link", False)):
        reset()
        dressed("MINE")
        btk.EnvUtils.link_blend_file(held_ref, link=True, instance=instance)
        before = (scene_record(), names(bpy.context.scene.objects))
        session = HierarchySyncSession()
        for _ in range(2):  # a second one finds the library still there
            session.load_reference(held_ref)
            session.release_reference()
            now = (scene_record(), names(bpy.context.scene.objects))
            check(
                f"release: a library the scene has a {what} of stays",
                now == before,
                detail=f"{before} {now}",
            )

    reset()
    worn = dressed("MINE")
    session = HierarchySyncSession()
    wear_it(session, held_ref, worn)
    session.release_reference()
    check(
        "release: a held material in use stays, and nothing else of the reference",
        worn.data.materials[0] is not None
        and scene_record()["objects"] == ["MINE"]
        and "REF_BOX_MAT" in scene_record()["materials"]
        and not [a for a in bpy.data.actions if a.library]
        and not bpy.data.collections.get("__hierarchy_sync_reference__"),
        detail=scene_record(),
    )

    # A converted reference has no file of its own to link: what is in use comes local.
    converted = os.path.join(tmp, "worn_ref.fbx")
    reset()
    made = cube("REF_BOX")
    made.data.materials.append(bpy.data.materials.new("REF_BOX_MAT"))
    bpy.ops.export_scene.fbx(filepath=converted)
    for released in (True, False):
        reset()
        worn = dressed("MINE")
        session = HierarchySyncSession()
        wear_it(session, converted, worn)
        if released:
            session.release_reference()
            check(
                "release: what is in use of a converted reference comes local",
                worn.data.materials[0] is not None
                and worn.data.materials[0].library is None
                and not bpy.data.libraries,
                detail=scene_record(),
            )
        else:
            check("a converted reference stays held in a save", session.is_loaded(converted))
        worn_file = os.path.join(tmp, "worn.blend")
        bpy.ops.wm.save_as_mainfile(filepath=worn_file)
        check("a save leaves it held", released or session.is_loaded(converted))
        session.release_reference()
        bpy.ops.wm.open_mainfile(filepath=worn_file)
        slot = bpy.data.objects["MINE"].data.materials[0]
        check(
            f"a saved file has the material of a converted reference (released: {released})",
            slot is not None
            and slot.name == "REF_BOX_MAT"
            and slot.library is None
            and not bpy.data.libraries,
            detail=f"{slot} {scene_record()}",
        )

    # Bug: objects pulled one by one lost each other: a skin its armature, a constraint its
    # target; a child pulled first left an empty in its parent's place. Fixed: 2026-12-24
    def rigged():
        root = empty("ROOT", loc=(1.0, 0.0, 0.0))
        rig = bpy.data.objects.new("ARM", bpy.data.armatures.new("ARM"))
        SCOLL().objects.link(rig)
        rig.parent, rig.location = root, (0.0, 2.0, 0.0)
        skin = cube("SKIN", parent=rig)
        skin.location = (0.0, 0.0, 3.0)
        skin.modifiers.new("Armature", "ARMATURE").object = rig
        aim = empty("AIM", parent=root)
        aim.constraints.new("COPY_LOCATION").target = rig

    reset()
    rigged()
    rig_ref = os.path.join(tmp, "rig_ref.blend")
    bpy.ops.wm.save_as_mainfile(filepath=rig_ref, copy=True)
    parts = ["ROOT|AIM", "ROOT|ARM|SKIN", "ROOT|ARM"]
    for mode in ("Add to Scene", "Merge Hierarchies"):
        for there in (False, True):
            reset()
            if there:
                empty("ARM", parent=empty("ROOT"))
            session = HierarchySyncSession()
            pulled_ok = session.pull(parts, rig_ref, dry_run=False, pull_mode=mode)
            bpy.context.view_layer.update()
            own = {o.name.split(".")[0]: o for o in bpy.context.scene.objects if not o.library}
            rig, skin, aim = (own.get(name) for name in ("ARM", "SKIN", "AIM"))
            rigs = [o.name for o in bpy.data.objects if o.name.startswith("ARM") and not o.library]
            doubled = there and mode == "Add to Scene"
            if doubled:  # beside the scene's own
                rig = bpy.data.objects.get("ARM.001")
            check(
                f"pull: a skin and a constraint keep their rig, pulled one by one ({mode}, {there})",
                pulled_ok
                and rigs == (["ARM", "ARM.001"] if doubled else ["ARM"])
                and rig.type == "ARMATURE"
                and skin.modifiers[0].object == rig
                and skin.parent == rig
                and aim.constraints[0].target == rig
                and [round(v, 3) for v in skin.matrix_world.translation] == [1.0, 2.0, 3.0],
                detail=f"{pulled_ok} {rigs} {scene_record()['objects']}",
            )
            session.release_reference()

    # Bug: a merge refused a group with anything in it. What the reference has not stays,
    # as in Maya, in its place in the world. Changed: 2026-12-24
    reset()
    ref_group = empty("GROUP")
    empty("PART", parent=ref_group)
    empty("NEW", parent=ref_group)
    group_ref = os.path.join(tmp, "group_ref.blend")
    bpy.ops.wm.save_as_mainfile(filepath=group_ref, copy=True)

    def said(call):
        """*call*'s answer, and all it had logged."""
        told = io.StringIO()
        handler = logging.StreamHandler(told)
        level = ObjectSwapper.logger.level
        ObjectSwapper.logger.addHandler(handler)
        ObjectSwapper.logger.setLevel(logging.DEBUG)
        try:
            return call(), told.getvalue()
        finally:
            ObjectSwapper.logger.setLevel(level)
            ObjectSwapper.logger.removeHandler(handler)

    for children in (False, True):
        for animated in (False, True):
            reset()
            folder = bpy.data.collections.new("FOLDER")
            SCOLL().children.link(folder)
            group = empty("GROUP", loc=(3.0, 0.0, 0.0))
            folder.objects.link(group)
            SCOLL().objects.unlink(group)
            part = empty("PART", parent=group)
            deep = empty("DEEP", parent=part, loc=(0.0, 2.0, 0.0))
            empty("MINE", parent=group, loc=(0.0, 0.0, 1.0))
            empty("FOLLOWS").constraints.new("COPY_LOCATION").target = part
            if animated:
                key_loc(deep)
            bpy.context.view_layer.update()
            place = lambda name: [
                round(v, 3) for v in bpy.data.objects[name].matrix_world.translation
            ]
            before = (scene_record(), place("MINE"), place("DEEP"))
            olds = (group.session_uid, part.session_uid)
            session = HierarchySyncSession()
            merge = lambda dry_run: said(
                lambda: session.pull(
                    ["GROUP"],
                    group_ref,
                    dry_run=dry_run,
                    pull_children=children,
                    pull_mode="Merge Hierarchies",
                )
            )
            would, plan = merge(True)
            did, told = merge(False)
            session.release_reference()
            bpy.context.view_layer.update()
            label = f"(children: {children}, animated: {animated})"
            if animated:
                check(
                    f"merge: refused over animation, and the dry run says so {label}",
                    not would
                    and not did
                    and would.left == did.left
                    and list(did.left) == ["GROUP"]
                    and "animat" in did.left["GROUP"]
                    and (scene_record(), place("MINE"), place("DEEP")) == before,
                    detail=f"{would} {did} {plan} {scene_record()}",
                )
                continue
            new = [bpy.data.objects.get(name) for name in ("GROUP", "PART", "MINE", "DEEP")]
            check(
                f"merge: what the reference has not stays in place {label}",
                would
                and did
                and new[2].parent == new[0]
                and new[3].parent == new[1]
                and new[1].parent == new[0]
                and (place("MINE"), place("DEEP")) == before[1:]
                and new[0].session_uid != olds[0]
                and (new[1].session_uid != olds[1]) == children
                and names(bpy.data.objects)
                == sorted(["GROUP", "PART", "MINE", "DEEP", "FOLLOWS"] + ["NEW"] * children),
                detail=f"{would} {did} {names(bpy.data.objects)} {place('MINE')} {place('DEEP')}",
            )
            check(
                f"merge: it says what came {label}",
                (would.pulled, would.left) == (did.pulled, did.left) == (["GROUP"], {}),
                detail=f"{would} {did}",
            )
            check(
                f"merge: the dry run names what stays {label}",
                "MINE" in plan and ("DEEP" in plan) == children,
                detail=plan,
            )
            check(
                f"merge: the new one is used where the old one was {label}",
                did
                and bpy.data.objects["FOLLOWS"].constraints[0].target == new[1]
                and [c.name for c in new[0].users_collection] == ["FOLDER"],
                detail=[c.name for c in new[0].users_collection],
            )

    # Bug: a pull that brought one of four was a plain yes, and the panel said "Pulled 4".
    # Fixed: 2026-12-24
    for dry_run in (True, False):
        reset()
        key_loc(empty("PART", parent=empty("GROUP")))
        session = HierarchySyncSession()
        report = session.pull(
            ["GROUP", "GROUP|PART", "GROUP|NEW", "GROUP|NOPE"],
            group_ref,
            dry_run=dry_run,
            pull_mode="Merge Hierarchies",
        )
        session.release_reference()
        check(
            f"pull: it says what came and why the rest did not (dry run: {dry_run})",
            report
            and report.pulled == ["GROUP|NEW"]
            and sorted(report.left) == ["GROUP", "GROUP|NOPE", "GROUP|PART"]
            and "animat" in report.left["GROUP|PART"]
            and report.left["GROUP|NOPE"] == "not in the reference",
            detail=report,
        )
    reset()
    session = HierarchySyncSession()
    report = session.pull(["GROUP|PART", "GROUP"], group_ref, dry_run=False, pull_children=True)
    session.release_reference()
    check(
        "pull: what goes with its parent is not named",
        (report.pulled, report.left) == (["GROUP"], {}),
        detail=report,
    )

    # Bug: a child asked for beside a parent that was refused was named nowhere, and a
    # target given twice both as pulled and as left out. Fixed: 2026-12-24
    for dry_run in (True, False):
        reset()
        key_loc(empty("PART", parent=empty("GROUP")))
        session = HierarchySyncSession()
        merge = dict(dry_run=dry_run, pull_mode="Merge Hierarchies")
        report = session.pull(
            ["GROUP", "GROUP|NEW"], group_ref, pull_children=True, **merge
        )
        check(
            f"pull: a child asked for with a parent that is refused (dry run: {dry_run})",
            not report.pulled
            and sorted(report.left) == ["GROUP", "GROUP|NEW"]
            and "animat" in report.left["GROUP|NEW"],
            detail=report,
        )
        report = session.pull(["GROUP|NEW"] * 2, group_ref, **merge)
        session.release_reference()
        check(
            f"pull: a target given twice is pulled once (dry run: {dry_run})",
            (report.pulled, report.left) == (["GROUP|NEW"], {}),
            detail=report,
        )

    # Bug: a merge deleted what the scene's own object had and the reference's has not, and
    # did not say so. Fixed: 2026-12-24
    reset()
    ref_part = cube("PART", parent=empty("GROUP"))
    ref_part["size"] = 9.0
    ref_part.modifiers.new("Bevel", "BEVEL")
    part_ref = os.path.join(tmp, "part_ref.blend")
    bpy.ops.wm.save_as_mainfile(filepath=part_ref, copy=True)
    for target, children in (("GROUP|PART", False), ("GROUP", True)):
        for modifier in (None, "BEVEL", "SUBSURF"):
            reset()
            part = cube("PART", parent=empty("GROUP"))
            part["size"], part["note"], part["grade"] = 2.0, "mine", 3
            part.id_properties_ui("grade").update(min=1, max=5, description="how good")
            part.data["tag"] = "mine too"
            HierarchySync._finalize_stub_node(part)
            if modifier:
                part.modifiers.new("Mine", modifier)
            session = HierarchySyncSession()
            merge = dict(pull_children=children, pull_mode="Merge Hierarchies")
            would = session.pull([target], part_ref, dry_run=True, **merge)
            did = session.pull([target], part_ref, dry_run=False, **merge)
            session.release_reference()
            label = f"({target}, modifier: {modifier})"
            now = bpy.data.objects["PART"]
            if modifier == "SUBSURF":
                check(
                    f"merge: refused over a modifier the reference has not {label}",
                    would.left == did.left
                    and not did.pulled
                    and "Mine" in did.left.get(target, "")
                    and now == part
                    and [m.name for m in now.modifiers] == ["Mine"],
                    detail=f"{would} {did}",
                )
                continue
            held = now.id_properties_ui("grade").as_dict() if "grade" in now else {}
            check(
                f"merge: the new one has the properties of the old one {label}",
                (would.pulled, would.left) == (did.pulled, did.left) == ([target], {})
                and [m.name for m in now.modifiers] == ["Bevel"]
                and {k: now.get(k) for k in ("size", "note", "grade")}
                == {"size": 9.0, "note": "mine", "grade": 3}
                and (held.get("min"), held.get("max")) == (1, 5)
                and now.data.get("tag") == "mine too",
                detail=f"{did} {dict(now.items())} {dict(now.data.items())} {held}",
            )
            check(
                f"merge: a stub's mark is not one of them {label}",
                did and HierarchySync.STUB_ATTR not in now and "notes" not in now,
                detail=dict(now.items()),
            )

except Exception as e:
    traceback.print_exc()
    check("test raised", False, repr(e))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

passed = sum(1 for line in lines if line.startswith("OK"))
for line in lines:
    print(line)
result = "PASS" if all(line.startswith("OK") for line in lines) else "FAIL"
print(f"===RESULT: {result}=== ({passed}/{len(lines)})")
