"""blendertk.mat_utils + anim_utils + core recent-files headless test.
Run: blender --background --factory-startup --python blendertk/tests/test_mat_anim_utils.py
"""

import sys
import os
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
MONO = os.path.dirname(REPO)
for p in (REPO, os.path.join(MONO, "pythontk")):
    if p not in sys.path:
        sys.path.insert(0, p)

lines = []


def check(name, cond, detail=""):
    lines.append(
        f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail else ''}"
    )


try:
    import bpy
    import blendertk as btk
    import pythontk as ptk

    def reset():
        bpy.ops.object.select_all(action="DESELECT")
        for o in list(bpy.data.objects):
            bpy.data.objects.remove(o, do_unlink=True)
        for m in list(bpy.data.materials):
            bpy.data.materials.remove(m)

    # ---- mat_utils ----------------------------------------------------------
    reset()
    bpy.ops.mesh.primitive_cube_add()
    a = bpy.context.active_object
    bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0))
    b = bpy.context.active_object

    m1 = btk.create_mat("standard", name="M1")
    check(
        "create_mat standard",
        m1.name == "M1" and btk.MatUtils.get_node_tree(m1) is not None,
    )

    # ---- get_node_tree: the tree, never the deprecated ``use_nodes`` --------
    # Blender 5 pins Material/World/Light ``use_nodes`` True and warns on every
    # read and write; 6.0 removes it, so reading raises. The stand-in is 6.0's:
    # no ``use_nodes`` to read or (slotted) to write.
    import warnings

    class _Id60:
        __slots__ = ("node_tree",)

        def __init__(self, tree):
            self.node_tree = tree

    tree60 = object()
    id60 = _Id60(tree60)
    try:
        got60 = (
            btk.MatUtils.get_node_tree(id60),
            btk.MatUtils.get_node_tree(id60, create=True),
        )
    except AttributeError as error:
        got60 = error
    check(
        "get_node_tree (6.0, no use_nodes): the tree, read and create alike, no AttributeError",
        got60 == (tree60, tree60),
        repr(got60),
    )
    world_nt = bpy.data.worlds.new("W_node_tree")
    light_nt = bpy.data.lights.new("L_node_tree", "POINT")
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        got_live = (
            btk.MatUtils.get_node_tree(m1),
            btk.MatUtils.get_node_tree(m1, create=True),
            btk.MatUtils.get_node_tree(world_nt, create=True),
            btk.MatUtils.get_node_tree(None),
            btk.MatUtils.get_node_tree(light_nt),
        )
    use_nodes_warnings = [
        str(w.message) for w in caught if "use_nodes" in str(w.message)
    ]
    check(
        "get_node_tree (live): material, world and light trees, the deprecated flag never touched",
        got_live[0] == m1.node_tree
        and got_live[1] == m1.node_tree
        and got_live[2] == world_nt.node_tree
        and got_live[3] is None
        and got_live[4] is not None
        and got_live[4] == light_nt.node_tree
        and not use_nodes_warnings,
        f"{got_live} warnings={use_nodes_warnings}",
    )
    bpy.data.worlds.remove(world_nt)
    bpy.data.lights.remove(light_nt)

    # Drift guard: nothing reads or writes ``use_nodes``, package or tests: it warns,
    # and raises on 6.0. Sanctioned: a test line marked ``# probe: deprecated
    # use_nodes`` (a probe of the flag that runs only where it is declared).
    import io
    import tokenize

    pkg_root = os.path.join(REPO, "blendertk")
    marker = "# probe: deprecated use_nodes"
    scanned = [
        os.path.join(folder, fname)
        for folder, _dirs, files in os.walk(pkg_root)
        if "__pycache__" not in folder
        for fname in files
        if fname.endswith(".py")
    ] + [
        os.path.join(HERE, fname) for fname in os.listdir(HERE) if fname.endswith(".py")
    ]
    stray = []
    for path in scanned:
        rel = os.path.relpath(path, REPO).replace(os.sep, "/")
        with open(path, "rb") as fh:
            source = fh.read().decode("utf-8")
        toks = [
            t
            for t in tokenize.generate_tokens(io.StringIO(source).readline)
            if t.type not in (tokenize.COMMENT, tokenize.NL, tokenize.NEWLINE)
        ]
        for i, tok in enumerate(toks):
            receiver = None
            if (
                tok.type == tokenize.NAME
                and tok.string == "use_nodes"
                and i >= 2
                and toks[i - 1].string == "."
            ):
                receiver = toks[i - 2].string
            elif tok.type == tokenize.STRING and tok.string.strip("'\"") == "use_nodes":
                # getattr / setattr / hasattr(..., "use_nodes")
                window = [t.string for t in toks[max(0, i - 8) : i]]
                if not {"getattr", "setattr", "hasattr"} & set(window):
                    continue
                receiver = "<getattr>"
            else:
                continue
            if rel.startswith("tests/") and marker in tok.line:
                continue
            stray.append(f"{rel}:{tok.start[0]} {receiver}.use_nodes")
    check(
        "use_nodes: no package module or test reads or writes it",
        not stray and len(scanned) > 100,
        f"{len(scanned)} files; " + "; ".join(stray),
    )
    rnd = btk.create_mat("random")
    check("create_mat random has color name", rnd.name.startswith("mat_"))

    btk.assign_mat([a, b], m1)
    check("assign_mat -> both objects use M1", btk.get_mats([a, b]) == [m1])

    btk.assign_mat(b, rnd)
    users = btk.find_by_mat_id(m1)
    check("find_by_mat_id scoped to users", users == [a], f"{[o.name for o in users]}")

    sel = btk.select_by_material(rnd)
    check(
        "select_by_material selects + activates",
        sel == [b]
        and b.select_set is not None
        and bpy.context.view_layer.objects.active is b,
    )

    # find_unassigned: the complement of find_by_mat_id (mirror of mtk.find_unassigned)
    bpy.ops.mesh.primitive_cube_add(location=(6, 0, 0))
    bare = bpy.context.active_object
    bare.name = "Bare"
    unassigned = btk.find_unassigned()
    check(
        "find_unassigned finds the material-less object",
        unassigned == [bare],
        f"{[o.name for o in unassigned]}",
    )
    check(
        "find_unassigned excludes assigned objects",
        not ({a, b} & set(btk.find_unassigned())),
    )
    bare.data.materials.append(None)  # an EMPTY slot is still "no material"
    check(
        "find_unassigned counts an empty slot as unassigned",
        btk.find_unassigned() == [bare],
        f"{[o.name for o in btk.find_unassigned()]}",
    )
    check(
        "find_unassigned scopes to the given objects",
        btk.find_unassigned(objects=[a]) == [],
        f"{btk.find_unassigned(objects=[a])}",
    )
    bpy.ops.object.empty_add(location=(9, 0, 0))
    check(
        "find_unassigned ignores objects that can't hold materials",
        btk.find_unassigned() == [bare],
        f"{[o.name for o in btk.find_unassigned()]}",
    )
    check(
        "find_unassigned is the complement of find_by_mat_id",
        not (set(btk.find_by_mat_id(m1)) & set(btk.find_unassigned())),
    )

    # ---- mat_utils: Maya-mirror surface (scene mats / info / cleanup) -------
    # get_scene_mats: list / dict / sort / name filter
    names = {m.name for m in btk.get_scene_mats()}
    check("get_scene_mats lists scene mats", {"M1"} <= names, f"{sorted(names)}")
    d = btk.get_scene_mats(as_dict=True, sort=True)
    check("get_scene_mats as_dict sorted", list(d) == sorted(d) and d.get("M1") is m1)
    only_m1 = btk.get_scene_mats(inc="M1")
    check(
        "get_scene_mats inc name filter",
        only_m1 == [m1],
        f"{[m.name for m in only_m1]}",
    )

    # is_mat_assigned: M1 on 'a', a fresh unassigned mat is not
    orphan = btk.create_mat("standard", name="Orphan")
    check("is_mat_assigned true for assigned", btk.is_mat_assigned(m1))
    check("is_mat_assigned false for orphan", not btk.is_mat_assigned(orphan))
    # Used only by a Geometry Nodes Set Material: no object slot carries it, yet it
    # is in use -- Delete All Unused Materials deleted it and broke the node tree.
    gn_mat = btk.create_mat("standard", name="GeoNodesOnly")
    gn_tree = bpy.data.node_groups.new("SetMatTree", "GeometryNodeTree")
    gn_tree.nodes.new("GeometryNodeSetMaterial").inputs["Material"].default_value = gn_mat
    bpy.ops.mesh.primitive_cube_add(location=(30, 0, 0))
    bpy.context.active_object.modifiers.new("GN", "NODES").node_group = gn_tree
    check("is_mat_assigned true for a Geometry-Nodes-only user", btk.is_mat_assigned(gn_mat))
    kept_alone = btk.create_mat("standard", name="FakeUserAlone")
    kept_alone.use_fake_user = True
    check(
        "is_mat_assigned false for a fake user alone (kept, not used)",
        not btk.is_mat_assigned(kept_alone),
    )

    # add a TEX_IMAGE node with a generated image to M1 -> texture path/info/get_mat_info
    img = bpy.data.images.new("Tex", 64, 32)
    img.filepath = "//tex/diffuse.png"  # gives the node a resolvable name/path
    tex_node = m1.node_tree.nodes.new("ShaderNodeTexImage")
    tex_node.image = img

    paths = btk.get_texture_paths(materials=[m1])
    check(
        "get_texture_paths finds the node image",
        any("diffuse.png" in p for p in paths),
        f"{paths}",
    )
    tinfo = btk.get_texture_info(materials=[m1])
    check(
        "get_texture_info reads native size",
        tinfo
        and tinfo[0]["width"] == 64
        and tinfo[0]["height"] == 32
        and tinfo[0]["mode"] == "RGBA",
        f"{tinfo}",
    )

    recs = btk.get_mat_info(materials=[m1])
    rec = next((r for r in recs if r["material"] == "M1"), None)
    check(
        "get_mat_info record schema",
        rec is not None
        and rec["type"]
        and len(rec["textures"]) == 1
        and rec["textures"][0]["width"] == 64,
        f"{rec}",
    )
    check(
        "get_mat_info type = surface shader label",
        rec and "BSDF" in rec["type"],
        rec and rec["type"],
    )

    # exclude_unassigned drops the orphan; include_textures=False -> empty textures
    recs_assigned = btk.get_mat_info(exclude_unassigned=True)
    check(
        "get_mat_info exclude_unassigned drops orphan",
        "Orphan" not in {r["material"] for r in recs_assigned},
    )
    recs_notex = btk.get_mat_info(materials=[m1], include_textures=False)
    check("get_mat_info include_textures=False", recs_notex[0]["textures"] == [])

    # format delegates to pythontk.MatReport
    html = btk.format_mat_info_html(recs)
    check("format_mat_info_html delegates", "Material Info" in html and "M1" in html)

    # duplicate detection: two materials sharing the same texture file
    dup_mat = btk.create_mat("standard", name="M1_dup")
    dup_node = dup_mat.node_tree.nodes.new("ShaderNodeTexImage")
    dup_node.image = img  # same image datablock -> same path signature
    bpy.ops.mesh.primitive_cube_add(location=(6, 0, 0))
    c = bpy.context.active_object
    btk.assign_mat(c, dup_mat)
    groups = btk.find_materials_with_duplicate_textures()
    check(
        "find duplicate-texture materials",
        any({m1, dup_mat} <= set(g) for g in groups),
        f"{[[m.name for m in g] for g in groups]}",
    )
    reassigned = btk.reassign_duplicate_materials(groups, delete=True)
    check(
        "reassign duplicates -> c now uses the canonical mat",
        reassigned >= 1
        and c.material_slots[0].material is m1
        and "M1_dup" not in {m.name for m in bpy.data.materials},
        f"reassigned={reassigned}",
    )

    # delete_unused_materials removes the orphan (no users, no fake user)
    removed = btk.delete_unused_materials()
    check(
        "delete_unused_materials removes orphan",
        "Orphan" in removed and "Orphan" not in {m.name for m in bpy.data.materials},
        f"removed={removed}",
    )
    gn_set = [n for n in gn_tree.nodes if n.bl_idname == "GeometryNodeSetMaterial"][0]
    check(
        "delete_unused_materials keeps a Geometry-Nodes-only material in its tree",
        "GeoNodesOnly" not in removed
        and gn_set.inputs["Material"].default_value is not None
        and gn_set.inputs["Material"].default_value.name == "GeoNodesOnly",
        f"removed={removed}",
    )

    # fake-user material is protected
    keep = btk.create_mat("standard", name="KeepMe")
    keep.use_fake_user = True
    btk.delete_unused_materials()
    check(
        "delete_unused_materials respects fake user",
        "KeepMe" in {m.name for m in bpy.data.materials},
    )

    # ---- texture path management (Texture Path Editor engine) ---------------
    import tempfile
    import shutil

    tmp = tempfile.mkdtemp(prefix="btk_tex_")

    def make_png(path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        gen = bpy.data.images.new("_gen", 4, 4)
        gen.filepath_raw = path
        gen.file_format = "PNG"
        gen.save()
        bpy.data.images.remove(gen)

    def absp(img):
        return os.path.normpath(bpy.path.abspath(img.filepath))

    for im in [i for i in bpy.data.images if i.source == "FILE"]:
        bpy.data.images.remove(im)
    p_ok = os.path.join(tmp, "diffuse.png")
    make_png(p_ok)
    img_ok = bpy.data.images.load(p_ok)
    img_missing = bpy.data.images.new("missing_tex", 4, 4)
    img_missing.source = "FILE"
    img_missing.filepath = os.path.join(tmp, "nope", "normal.png")  # does not exist

    recs = {r["name"]: r for r in btk.get_image_records()}
    check(
        "get_image_records: present texture exists",
        recs[img_ok.name]["exists"] is True
        and recs[img_ok.name]["abspath"] == os.path.normpath(p_ok),
    )
    check(
        "get_image_records: missing texture flagged",
        recs["missing_tex"]["exists"] is False,
    )

    # resolve_missing_textures: a same-named file under the search dir repaths the missing one
    make_png(os.path.join(tmp, "search", "normal.png"))
    n = btk.resolve_missing_textures(tmp)
    check(
        "resolve_missing_textures repaths by basename",
        n >= 1
        and absp(img_missing)
        == os.path.normpath(os.path.join(tmp, "search", "normal.png")),
        f"n={n} -> {img_missing.filepath}",
    )

    # normalize_texture_paths copy: external textures pulled into the project folder
    proj = os.path.join(tmp, "proj_tex")
    n = btk.normalize_texture_paths("copy", project_dir=proj)
    check(
        "normalize_texture_paths copy brings externals into project",
        n >= 1
        and os.path.exists(os.path.join(proj, "diffuse.png"))
        and os.path.dirname(absp(img_ok)) == os.path.normpath(proj),
        f"n={n}",
    )

    # repath_image: point an image at a new file
    other = os.path.join(tmp, "other.png")
    make_png(other)
    check(
        "repath_image sets the path",
        btk.repath_image(img_ok, other) and absp(img_ok) == os.path.normpath(other),
    )

    html = btk.format_texture_paths_html()
    check(
        "format_texture_paths_html builds a table",
        "<table" in html and "Texture Paths" in html,
    )

    # resolve_missing 'texture' tier: restrict to the SAME map type (an _AO never grabs a _Normal),
    # even when a different-type file has the closer (exact) base name.
    for im in [i for i in bpy.data.images if i.source == "FILE"]:
        bpy.data.images.remove(im)
    rtdir = os.path.join(tmp, "rt_search")
    make_png(
        os.path.join(rtdir, "rock2_AO.png")
    )  # same map type (AO), fuzzy base "rock2"
    make_png(
        os.path.join(rtdir, "rock_Normal.png")
    )  # different map type, exact base "rock"
    miss_ao = bpy.data.images.new("miss_ao", 4, 4)
    miss_ao.source = "FILE"
    miss_ao.filepath = os.path.join(tmp, "nope", "rock_AO.png")  # missing
    n = btk.resolve_missing_textures(rtdir, stem=False, texture=True, fuzzy=False)
    check(
        "resolve_missing 'texture' tier matches same map type, not the closer wrong-type name",
        n == 1 and os.path.basename(absp(miss_ao)) == "rock2_AO.png",
        f"n={n} -> {miss_ao.filepath}",
    )
    bpy.data.images.remove(miss_ao)

    # collision guard: copy onto a DIFFERENT-size same-name file is skipped (no clobber, no rebind);
    # an IDENTICAL file already at the destination is a safe rebind.
    for im in [i for i in bpy.data.images if i.source == "FILE"]:
        bpy.data.images.remove(im)
    csrc = os.path.join(tmp, "csrc", "tile.png")
    make_png(csrc)
    cdst = os.path.join(tmp, "cdst")
    os.makedirs(cdst, exist_ok=True)
    with open(os.path.join(cdst, "tile.png"), "wb") as fh:
        fh.write(b"x" * 99999)  # different size -> a different file with the same name
    size_before = os.path.getsize(os.path.join(cdst, "tile.png"))
    cimg = bpy.data.images.load(csrc)
    n = btk.set_texture_directory([cimg], cdst, mode="copy")
    check(
        "collision guard: different-size dst not overwritten; image keeps its path",
        n == 0
        and os.path.getsize(os.path.join(cdst, "tile.png")) == size_before
        and absp(cimg) == os.path.normpath(csrc),
        f"n={n} dst={os.path.getsize(os.path.join(cdst, 'tile.png'))}/{size_before}",
    )
    # Size is not identity: two bakes of one map are the same size, and a MOVE
    # that trusted it rebound to the other file and deleted the source.
    cdst3 = os.path.join(tmp, "cdst3")
    os.makedirs(cdst3, exist_ok=True)
    with open(csrc, "rb") as fh:
        body = fh.read()
    with open(os.path.join(cdst3, "tile.png"), "wb") as fh:
        fh.write(bytes(b ^ 0xFF for b in body))  # same size, other content
    n3 = btk.set_texture_directory([cimg], cdst3, mode="move")
    check(
        "collision guard: a same-size DIFFERENT file is refused, and a move keeps its source",
        n3 == 0 and os.path.isfile(csrc) and absp(cimg) == os.path.normpath(csrc),
        f"n3={n3} src_kept={os.path.isfile(csrc)} path={absp(cimg)}",
    )
    cdst2 = os.path.join(tmp, "cdst2")
    os.makedirs(cdst2, exist_ok=True)
    shutil.copy2(
        csrc, os.path.join(cdst2, "tile.png")
    )  # identical file already present
    n2 = btk.set_texture_directory([cimg], cdst2, mode="copy")
    check(
        "collision guard: identical dst is a safe rebind (repath, no error)",
        n2 == 1 and os.path.dirname(absp(cimg)) == os.path.normpath(cdst2),
        f"n2={n2}",
    )
    bpy.data.images.remove(cimg)

    shutil.rmtree(tmp, ignore_errors=True)

    # ---- duplicate-material two-phase verification (mirror of mayatk's near-misses) ----
    # The old fingerprint was the bare SET of texture abspaths: no socket identity, no
    # shader settings, and node-group textures were invisible. Two materials merely
    # SHARING one detail/normal map merged — and reassign_duplicate_materials(delete=True)
    # (default-on exporter task) then DELETED one of them. verify=True (the default)
    # must reject every near-miss below; only true duplicates merge.
    reset()
    dv_tmp = tempfile.mkdtemp(prefix="btk_dupver_")
    dv_imgs = []

    def dv_load(path):
        im = bpy.data.images.load(path, check_existing=False)
        dv_imgs.append(im)
        return im

    def pbr_mat(name, tex_path, socket="Base Color", mapping=None, colorspace=None):
        """Fresh Principled material with tex_path wired into *socket* (optionally
        through a Mapping node with the given Scale)."""
        mat = btk.create_mat("standard", name=name)
        nt = mat.node_tree
        tex = nt.nodes.new("ShaderNodeTexImage")
        tex.image = dv_load(tex_path)
        if colorspace:
            tex.image.colorspace_settings.name = colorspace
        bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
        nt.links.new(tex.outputs["Color"], bsdf.inputs[socket])
        if mapping is not None:
            mp = nt.nodes.new("ShaderNodeMapping")
            mp.inputs["Scale"].default_value = mapping
            nt.links.new(mp.outputs["Vector"], tex.inputs["Vector"])
        return mat

    def find_pair(groups, x, y):
        return any(x in g and y in g for g in groups)

    _find = btk.find_materials_with_duplicate_textures
    shared = os.path.join(dv_tmp, "shared_Normal.png")
    make_png(shared)

    # (a) socket identity: same texture feeding DIFFERENT surface inputs != duplicates
    m_sock_a = pbr_mat("DupSockA", shared, socket="Base Color")
    m_sock_b = pbr_mat("DupSockB", shared, socket="Roughness")
    check(
        "same texture on different surface sockets -> NOT duplicates",
        not find_pair(_find(materials=[m_sock_a, m_sock_b]), m_sock_a, m_sock_b),
    )

    # (b) same texture, different tiling/mapping: fingerprints still group them
    # (the old false positive) but verification must reject the pair.
    m_flat = pbr_mat("DupMapA", shared)
    m_tiled = pbr_mat("DupMapB", shared, mapping=(4.0, 4.0, 1.0))
    check(
        "verify=False still nets the tiling near-miss (the pre-fix candidate)",
        find_pair(_find(materials=[m_flat, m_tiled], verify=False), m_flat, m_tiled),
    )
    check(
        "same texture, different tiling/mapping -> NOT duplicates (verified)",
        not find_pair(_find(materials=[m_flat, m_tiled]), m_flat, m_tiled),
    )

    # (c) same texture, different unlinked shader settings != duplicates
    m_set_a = pbr_mat("DupSetA", shared)
    m_set_b = pbr_mat("DupSetB", shared)
    next(n for n in m_set_b.node_tree.nodes if n.type == "BSDF_PRINCIPLED").inputs[
        "Metallic"
    ].default_value = 1.0
    check(
        "same texture, different unlinked shader settings -> NOT duplicates",
        not find_pair(_find(materials=[m_set_a, m_set_b]), m_set_a, m_set_b),
    )

    # (d) same texture, different color space != duplicates
    m_cs_a = pbr_mat("DupCsA", shared)
    m_cs_b = pbr_mat("DupCsB", shared, colorspace="Non-Color")
    check(
        "same texture, different color space -> NOT duplicates",
        not find_pair(_find(materials=[m_cs_a, m_cs_b]), m_cs_a, m_cs_b),
    )

    # (e) same basename, different file CONTENT: the loose stem fingerprint nets
    # them (the consolidation heuristic) but the content id must split them.
    pA = os.path.join(dv_tmp, "setA", "albedo.png")
    make_png(pA)
    pB = os.path.join(dv_tmp, "setB", "albedo.png")
    os.makedirs(os.path.dirname(pB), exist_ok=True)
    genB = bpy.data.images.new("_gen16", 16, 16)  # different pixels -> different bytes
    genB.filepath_raw = pB
    genB.file_format = "PNG"
    genB.save()
    bpy.data.images.remove(genB)
    m_cnt_a = pbr_mat("DupCntA", pA)
    m_cnt_b = pbr_mat("DupCntB", pB)
    check(
        "same-basename fingerprint groups them unverified (consolidation net)",
        find_pair(_find(materials=[m_cnt_a, m_cnt_b], verify=False), m_cnt_a, m_cnt_b),
    )
    check(
        "same basename, different file content -> NOT duplicates (verified)",
        not find_pair(_find(materials=[m_cnt_a, m_cnt_b]), m_cnt_a, m_cnt_b),
    )

    # (e2) same size, same first and last 64 KB, different between them: the quick id
    # calls the two alike, so the whole bytes settle it (a merge deletes a material).
    mids = []
    for folder, middle in (("setD", b"OLD PAINT"), ("setE", b"NEW PAINT")):
        path = os.path.join(dv_tmp, folder, "albedo.png")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(pA, "rb") as src, open(path, "wb") as dst:
            dst.write(src.read() + b"\0" * 65536 + middle + b"\0" * 65536)
        mids.append(pbr_mat(f"DupMid{folder}", path))
    check(
        "same basename, files that differ only mid-file -> NOT duplicates (verified)",
        not find_pair(_find(materials=mids), *mids),
    )
    for _m in mids:
        bpy.data.materials.remove(_m)

    # (f) same basename, IDENTICAL content in another folder -> verified duplicates
    # (the consolidation case the loose fingerprint exists for).
    pC = os.path.join(dv_tmp, "setC", "albedo.png")
    os.makedirs(os.path.dirname(pC), exist_ok=True)
    shutil.copy2(pA, pC)
    m_cnt_c = pbr_mat("DupCntC", pC)
    check(
        "same basename, identical content elsewhere -> verified duplicates",
        find_pair(_find(materials=[m_cnt_a, m_cnt_c]), m_cnt_a, m_cnt_c),
    )

    # (g) a texture nested inside a node group is SEEN (and its socket resolved
    # through the group boundary) — previously invisible to the fingerprint.
    def group_mat(name, tex_path):
        mat = btk.create_mat("standard", name=name)
        nt = mat.node_tree
        g = bpy.data.node_groups.new(f"{name}_grp", "ShaderNodeTree")
        g.interface.new_socket("Color", in_out="OUTPUT", socket_type="NodeSocketColor")
        gout = g.nodes.new("NodeGroupOutput")
        tex = g.nodes.new("ShaderNodeTexImage")
        tex.image = dv_load(tex_path)
        g.links.new(tex.outputs["Color"], gout.inputs["Color"])
        gn = nt.nodes.new("ShaderNodeGroup")
        gn.node_tree = g
        bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
        nt.links.new(gn.outputs["Color"], bsdf.inputs["Base Color"])
        return mat

    m_grp = group_mat("DupGrpA", pA)
    m_dir = pbr_mat("DupGrpB", pA)
    check(
        "texture inside a node group is seen (duplicates its direct twin)",
        find_pair(_find(materials=[m_grp, m_dir]), m_grp, m_dir),
    )

    # (h) true duplicates (same image, same settings) -> found AND merged.
    bpy.ops.mesh.primitive_cube_add(location=(20, 0, 0))
    duo = bpy.context.active_object
    m_true_a = pbr_mat("DupTrueA", pA)
    m_true_b = pbr_mat("DupTrueB", pA)
    btk.assign_mat(duo, m_true_b)
    true_groups = _find(materials=[m_true_a, m_true_b])
    check(
        "true duplicates (same image, same settings) are found",
        find_pair(true_groups, m_true_a, m_true_b),
        f"{[[m.name for m in g] for g in true_groups]}",
    )
    n_re = btk.reassign_duplicate_materials(true_groups, delete=True)
    check(
        "true duplicates merge: object reassigned to keeper, dup deleted",
        n_re >= 1
        and duo.material_slots[0].material is m_true_a
        and "DupTrueB" not in {m.name for m in bpy.data.materials},
        f"reassigned={n_re}",
    )

    # (i) reassign's own verify gate: a stale/unverified group must not merge
    # a tiling near-miss even when handed to it directly.
    stale = [[m_flat, m_tiled]]
    check(
        "reassign_duplicate_materials(verify=True) skips an unverified group",
        btk.reassign_duplicate_materials(stale, delete=True) == 0
        and m_tiled.name in {m.name for m in bpy.data.materials},
    )

    for _m in (
        m_sock_a,
        m_sock_b,
        m_flat,
        m_tiled,
        m_set_a,
        m_set_b,
        m_cs_a,
        m_cs_b,
        m_cnt_a,
        m_cnt_b,
        m_cnt_c,
        m_grp,
        m_dir,
        m_true_a,
    ):
        bpy.data.materials.remove(_m)
    for _im in dv_imgs:
        try:
            bpy.data.images.remove(_im)
        except Exception:
            pass
    shutil.rmtree(dv_tmp, ignore_errors=True)

    # ---- shader templates ---------------------------------------------------
    templates = btk.get_shader_templates()
    check(
        "get_shader_templates lists presets",
        "Metal" in templates and "Glass" in templates,
    )
    mat_metal = btk.create_shader_template("Metal", name="TmplMetal")
    bsdf = next(
        (n for n in mat_metal.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None
    )
    check(
        "create_shader_template builds a configured material",
        mat_metal.name == "TmplMetal"
        and bsdf is not None
        and abs(bsdf.inputs["Metallic"].default_value - 1.0) < 1e-6,
    )
    # apply onto an existing material (Glass -> transmission)
    plain = btk.create_mat("standard", name="TmplApply")
    applied = btk.apply_shader_template(plain, "Glass")
    gb = next((n for n in plain.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    check(
        "apply_shader_template writes Principled inputs",
        "Roughness" in applied and abs(gb.inputs["Roughness"].default_value) < 1e-6,
        f"{applied}",
    )
    check(
        "apply_shader_template unknown template -> []",
        btk.apply_shader_template(plain, "NopeTemplate") == [],
    )

    # ---- shader graph capture/restore (serialize_material / restore_material) -----------------
    st_tmp = tempfile.mkdtemp(prefix="btk_st_")

    def st_png(mapname):
        p = os.path.join(st_tmp, f"STAsset_{mapname}.png")
        make_png(p)
        return p

    # Build a real multi-node graph (base color + roughness + normal) to capture.
    src_set = [st_png(m) for m in ("BaseColor", "Roughness", "Normal")]
    import json as _json

    src_mat = btk.create_pbr_material(src_set, name="STSource")
    snap = btk.serialize_material(src_mat)
    check(
        "serialize_material captures nodes + links",
        isinstance(snap, dict) and len(snap["nodes"]) >= 4 and len(snap["links"]) >= 3,
        f"nodes={len(snap['nodes'])} links={len(snap['links'])}",
    )
    check(
        "serialize_material records image map types (not paths)",
        any((nd.get("image") or {}).get("map_type") == "Base_Color" for nd in snap["nodes"])
        and "STAsset" not in _json.dumps(snap),
    )
    # JSON round-trip (the on-disk preset form)
    snap = _json.loads(_json.dumps(snap))

    # Restore with FRESH textures (different set) -> rebound by map type, structure preserved.
    fresh = [
        os.path.join(st_tmp, "fresh", f"Brick_{m}.png")
        for m in ("BaseColor", "Roughness", "Normal")
    ]
    for f in fresh:
        make_png(f)
    restored = btk.restore_material(snap, name="STRestored", textures=fresh)
    rnt = restored.node_tree
    rb = next((n for n in rnt.nodes if n.type == "BSDF_PRINCIPLED"), None)
    check(
        "restore_material rebuilds the BSDF + link topology",
        rb is not None
        and len(rnt.links) >= 3
        and rb.inputs["Base Color"].is_linked
        and rb.inputs["Roughness"].is_linked
        and rb.inputs["Normal"].is_linked,
    )
    base_img = next(
        (
            n
            for n in rnt.nodes
            if n.type == "TEX_IMAGE"
            and "Brick_BaseColor" in (n.image.name if n.image else "")
        ),
        None,
    )
    check(
        "restore_material rebinds FRESH textures by map type",
        base_img is not None
        and any(
            n.type == "TEX_IMAGE"
            and n.image
            and "Brick_Normal" in n.image.name
            and n.image.colorspace_settings.name == "Non-Color"
            for n in rnt.nodes
        ),
    )

    # PresetStore round-trip (the panel's save→load path): save snap, reload from a FRESH store.
    pdir = os.path.join(st_tmp, "presets")
    ptk.PresetStore("st_test", package="blendertk", user_dir=pdir).save(
        "MyShader", snap
    )
    store2 = ptk.PresetStore("st_test", package="blendertk", user_dir=pdir)
    check(
        "PresetStore save/list/rename round-trips a template",
        "MyShader" in store2.list(tier="user")
        and store2.rename("MyShader", "MyShader2")
        and "MyShader2" in store2.list(tier="user"),
    )
    from_store = btk.restore_material(
        store2.load("MyShader2"), name="STFromStore", textures=fresh
    )
    check(
        "restore_material from a PresetStore-loaded preset rebuilds the graph",
        next(
            (n for n in from_store.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None
        )
        is not None
        and len(from_store.node_tree.links) >= 3,
    )

    # param-preset shorthand shares the restore path
    pm = btk.restore_material(
        {"params": {"Metallic": 1.0, "Roughness": 0.2}}, name="STParam"
    )
    pb = next((n for n in pm.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    check(
        "restore_material param shorthand builds a Principled",
        pb is not None and abs(pb.inputs["Metallic"].default_value - 1.0) < 1e-6,
    )

    # unbound image node when no matching texture is supplied (mirrors Maya's missing-texture case)
    nob = btk.restore_material(snap, name="STNoTex", textures=[])
    check(
        "restore_material leaves image nodes unbound when no textures given",
        all(n.image is None for n in nob.node_tree.nodes if n.type == "TEX_IMAGE"),
    )

    # ---- ShaderTemplates: mayatk's template API (tentacle's Shader Templates panel) ----
    import logging as _logging

    st_records = []

    class _StCapture(_logging.Handler):
        def emit(self, record):
            st_records.append(record.getMessage())

    st_log = _logging.getLogger("btk_shader_templates_check")
    st_log.setLevel(_logging.INFO)
    st_log.propagate = False
    st_log.addHandler(_StCapture())

    bpy.ops.mesh.primitive_cube_add()
    st_carrier = bpy.context.active_object
    btk.assign_mat([st_carrier], src_mat)
    check(
        "ShaderTemplates.suggested_name offers the captured material's name",
        btk.ShaderTemplates.suggested_name([st_carrier]) == "STSource"
        and btk.ShaderTemplates.suggested_name([]) == "",
    )
    st_path = os.path.join(st_tmp, "user", "Brick Template.json")
    btk.ShaderTemplates.save_template(
        [st_carrier],
        st_path,
        exclude_types=list(btk.ShaderTemplates.EXCLUDE_TYPES),
        logger=st_log,
    )
    with open(st_path, encoding="utf-8") as fh:
        st_saved = _json.load(fh)
    check(
        "save_template writes the carried material's graph",
        len(st_saved.get("nodes") or []) == len(snap["nodes"]),
        f"{len(st_saved.get('nodes') or [])} vs {len(snap['nodes'])}",
    )
    check(
        "save_template announces the save",
        any("saved to" in m for m in st_records),
        f"{st_records}",
    )
    st_empty = os.path.join(st_tmp, "user", "Nothing.json")
    btk.ShaderTemplates.save_template([], st_empty, logger=st_log)
    check("save_template without a material writes nothing", not os.path.exists(st_empty))

    bpy.ops.mesh.primitive_cube_add()
    st_target = bpy.context.active_object
    btk.CoreUtils.select([st_target])
    st_records.clear()
    st_built = btk.ShaderTemplates.restore_template(
        st_path, texture_paths=fresh, logger=st_log
    )
    st_mat = next(iter(st_built.values()), None)
    check(
        "restore_template rebuilds the template as a material named for it",
        st_mat is not None
        and st_mat.name.startswith("Brick Template")
        and len(st_mat.node_tree.links) >= 3,
        f"{st_built}",
    )
    check(
        "restore_template assigns the material to the selected meshes",
        st_mat is not None and st_target.active_material == st_mat,
    )
    check(
        "restore_template announces what it built",
        any(m.startswith("Network created") for m in st_records),
        f"{st_records}",
    )
    check(
        "restore_template of an unreadable file builds nothing",
        btk.ShaderTemplates.restore_template(
            os.path.join(st_tmp, "missing.json"), logger=st_log
        )
        == {},
    )
    st_store = btk.ShaderTemplates.store()
    check(
        "ShaderTemplates.store() is blendertk's user tier",
        (st_store.package, st_store.name) == ("blendertk", "shader_templates"),
    )
    for st_obj in (st_carrier, st_target):
        bpy.data.objects.remove(st_obj, do_unlink=True)

    shutil.rmtree(st_tmp, ignore_errors=True)

    # ---- material converter (MatConverter engine) -------------------------------
    import tempfile as _tf

    # ensure_image_deps: empty request is a clean no-op (never triggers a pip install).
    check(
        "ensure_image_deps empty request -> []",
        btk.ensure_image_deps(packages={}) == [],
    )

    mu_tmp = _tf.mkdtemp(prefix="btk_matupd_")

    def mat_with_texture(name, tex_path):
        """A node material whose Base Color is an on-disk image at ``tex_path``."""
        make_png(tex_path)
        mat = btk.create_mat("standard", name=name)
        nt = mat.node_tree
        img = bpy.data.images.load(tex_path)
        tex = nt.nodes.new("ShaderNodeTexImage")
        tex.image = img
        bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if bsdf is not None:
            nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
        return mat, img

    # A material with NO file texture -> nothing to do, returns {} (no PIL needed).
    bare = btk.create_mat("standard", name="MU_Bare")
    check(
        "convert_materials: no textures -> {}",
        btk.convert_materials(materials=[bare]) == {},
    )

    # materials_for_textures: the "Browse…" scope — find materials referencing picked files.
    mat_b, img_b = mat_with_texture(
        "MU_Browse", os.path.join(mu_tmp, "MUBrowse_Diffuse.png")
    )
    hit = btk.materials_for_textures([os.path.join(mu_tmp, "MUBrowse_Diffuse.png")])
    check(
        "materials_for_textures finds the material referencing a picked texture",
        [m.name for m in hit] == ["MU_Browse"],
        f"{[m.name for m in hit]}",
    )
    check(
        "materials_for_textures: unreferenced path -> []",
        btk.materials_for_textures([os.path.join(mu_tmp, "ghost_tex.png")]) == []
        and btk.materials_for_textures([]) == [],
    )

    # MatConverter's scope + choices: what the shared tentacle panel calls (mayatk's names).
    from blendertk.mat_utils._mat_utils import MatConverter as _MU

    hit = _MU.materials_using_textures([os.path.join(mu_tmp, "MUBrowse_Diffuse.png")])
    check(
        "MatConverter.materials_using_textures: the panel's Browse scope",
        [m.name for m in hit] == ["MU_Browse"],
        f"{[m.name for m in hit]}",
    )
    mu_obj = bpy.data.objects.new("MU_SelObj", bpy.data.meshes.new("MU_SelMesh"))
    bpy.context.scene.collection.objects.link(mu_obj)
    mu_obj.data.materials.append(mat_b)
    bpy.ops.object.select_all(action="DESELECT")
    check("MatConverter.selected_materials: nothing selected -> []", _MU.selected_materials() == [])
    mu_obj.select_set(True)
    picked = _MU.selected_materials(shader_type=None)
    check(
        "MatConverter.selected_materials: the selected object's materials",
        picked == [mat_b],
        f"{[m.name for m in picked]}",
    )
    bpy.ops.object.select_all(action="DESELECT")
    check(
        "MatConverter: nothing to retype to, no source-file transfer",
        _MU.shader_type_choices() == [] and _MU.TRANSFER_MODES == (),
    )
    check(
        "MatConverter.texture_root is the workspace",
        _MU.texture_root() == (btk.get_env_info("workspace") or ""),
        _MU.texture_root(),
    )
    refused = ""
    try:
        _MU.convert_materials(materials=[bare], shader_type="stingray")
    except ValueError as exc:
        refused = str(exc)
    check("convert_materials refuses a shader_type", "Principled" in refused, refused)
    check(
        "convert_materials(shader_type=None) runs (mayatk's signature)",
        _MU.convert_materials(materials=[bare], shader_type=None) == {},
    )

    # Dry run reports a plan and does NOT touch the image path (no PIL / no install needed).
    mat_dry, img_dry = mat_with_texture(
        "MU_Dry", os.path.join(mu_tmp, "MUDry_Diffuse.png")
    )
    before = absp(img_dry)
    res_dry = btk.convert_materials(materials=[mat_dry], config={"dry_run": True})
    check(
        "convert_materials dry_run: plan only, path unchanged",
        res_dry.get("MU_Dry", {}).get("updated") == 0 and absp(img_dry) == before,
        f"{res_dry}",
    )

    # Full reprocess once the image lib is available. ``ensure_image_deps`` provisions Pillow into
    # Blender's Python (idempotent — already-installed = fast "already satisfied" + path add) and
    # returns what's importable; when it can't (offline / no pip) the assertions skip, not fail.
    if "PIL" in btk.ensure_image_deps():
        out_dir = os.path.join(mu_tmp, "out")
        mat_run, img_run = mat_with_texture(
            "MU_Run", os.path.join(mu_tmp, "MURun_Diffuse.png")
        )
        orig = absp(img_run)
        res = btk.convert_materials(
            materials=[mat_run],
            config={"output_extension": "tga", "move_to_folder": out_dir},
        )
        new = absp(img_run)
        check(
            "convert_materials reprocess: image repathed to a real new file",
            res.get("MU_Run", {}).get("updated", 0) >= 1
            and new != orig
            and os.path.isfile(new),
            f"{res} -> {new}",
        )

        # Two materials may read different maps under one file name, from two folders, beside a
        # map they share: each is converted from its own (production, 2026-12-07).
        from PIL import Image as _Image

        mu_looks = {}
        mu_shared = os.path.join(mu_tmp, "rock_Base_Color.png")
        _Image.new("RGB", (8, 8), (90, 80, 70)).save(mu_shared)
        for mu_look, mu_folder, mu_grays in (
            ("clean", mu_tmp, {"Metallic": 10, "Roughness": 60}),
            ("worn", os.path.join(mu_tmp, "worn"), {"Metallic": 200, "Roughness": 140}),
        ):
            os.makedirs(mu_folder, exist_ok=True)
            mu_mat = btk.create_mat("standard", name=f"MU_{mu_look}")
            mu_images = {"Base_Color": bpy.data.images.load(mu_shared, check_existing=True)}
            for mu_type, mu_gray in mu_grays.items():
                mu_path = os.path.join(mu_folder, f"rock_{mu_type}.png")
                _Image.new("L", (8, 8), mu_gray).save(mu_path)
                mu_images[mu_type] = bpy.data.images.load(mu_path)
            for mu_image in mu_images.values():
                mu_mat.node_tree.nodes.new("ShaderNodeTexImage").image = mu_image
            mu_looks[mu_look] = (mu_mat, mu_images)
        btk.convert_materials(
            materials=[m for m, _images in mu_looks.values()],
            config={
                "output_extension": "tga",
                "move_to_folder": os.path.join(mu_tmp, "names"),
                "max_workers": 4,
            },
        )
        mu_read = {}
        for mu_look, (_mu_mat, mu_images) in mu_looks.items():
            for mu_type, mu_image in mu_images.items():
                with _Image.open(absp(mu_image)) as mu_open:
                    mu_read[mu_look, mu_type] = (
                        os.path.basename(absp(mu_image)),
                        mu_open.convert("RGB").getpixel((4, 4)),
                    )
        check(
            "convert_materials: two materials' maps of one name stay apart, a shared map one file",
            mu_read
            == {
                ("clean", "Base_Color"): ("rock_Base_Color.tga", (90, 80, 70)),
                ("clean", "Metallic"): ("rock_Metallic.tga", (10, 10, 10)),
                ("clean", "Roughness"): ("rock_Roughness.tga", (60, 60, 60)),
                ("worn", "Base_Color"): ("rock_Base_Color.tga", (90, 80, 70)),
                ("worn", "Metallic"): ("worn_rock_Metallic.tga", (200, 200, 200)),
                ("worn", "Roughness"): ("worn_rock_Roughness.tga", (140, 140, 140)),
            },
            f"{mu_read}",
        )

        # A material that blends two sets keeps both: read as one, its two base colors were one
        # (the review of the check above, 2026-12-07).
        mu_mat = btk.create_mat("standard", name="MU_blend")
        mu_blend = {}
        for mu_stem, mu_gray in (("stone", 20), ("moss", 220)):
            mu_path = os.path.join(mu_tmp, f"{mu_stem}_Base_Color.png")
            _Image.new("RGB", (8, 8), (mu_gray,) * 3).save(mu_path)
            mu_blend[mu_stem] = bpy.data.images.load(mu_path)
            mu_mat.node_tree.nodes.new("ShaderNodeTexImage").image = mu_blend[mu_stem]
        btk.convert_materials(
            materials=[mu_mat],
            config={"output_extension": "tga", "move_to_folder": os.path.join(mu_tmp, "blend")},
        )
        check(
            "convert_materials: a material that blends two sets keeps both",
            {k: os.path.basename(absp(i)) for k, i in mu_blend.items()}
            == {"stone": "stone_Base_Color.tga", "moss": "moss_Base_Color.tga"},
            f"{[absp(i) for i in mu_blend.values()]}",
        )
    else:
        lines.append(
            "OK   convert_materials full reprocess SKIPPED (no PIL in this Blender)"
        )

    # The run report goes out through log_box/log_group, which write via log_raw
    # and BYPASS level filtering — so a non-verbose caller (the Scene Exporter
    # runs this as its convert_textures task with the default verbose=False)
    # gets the whole banner + settings dump unless the engine gates it itself.
    import logging as _logging

    from blendertk.mat_utils._mat_utils import MatConverter as _MatConverter

    class _Collector(_logging.Handler):  # no .stream -> log_raw uses emit()
        def __init__(self):
            super().__init__()
            self.records = []

        def emit(self, record):
            self.records.append(record)

    mat_q, _img_q = mat_with_texture(
        "MU_Quiet", os.path.join(mu_tmp, "MUQuiet_Diffuse.png")
    )
    for verbose, want_banner in ((False, False), (True, True)):
        collector = _Collector()
        _MatConverter.logger.addHandler(collector)
        try:
            _MatConverter.convert_materials(
                materials=[mat_q], config={"dry_run": True}, verbose=verbose
            )
        finally:
            _MatConverter.logger.removeHandler(collector)
        emitted = "\n".join(str(r.msg) for r in collector.records)
        check(
            f"convert_materials verbose={verbose}: run banner "
            f"{'present' if want_banner else 'suppressed'}",
            ("MATERIAL UPDATE" in emitted) == want_banner,
            # ASCII-folded: the report is full of box-drawing glyphs, and a
            # detail string is printed straight to the (cp1252) console.
            emitted[:200].encode("ascii", "replace").decode("ascii"),
        )

    shutil.rmtree(mu_tmp, ignore_errors=True)

    # ---- game shader (create_pbr_material) ----------------------------------
    gs_tmp = _tf.mkdtemp(prefix="btk_gs_")

    def gs_png(mapname):
        p = os.path.join(gs_tmp, f"GSAsset_{mapname}.png")
        make_png(p)
        return p

    tex_set = [
        gs_png(m)
        for m in (
            "BaseColor",
            "Roughness",
            "Metallic",
            "Normal",
            "AmbientOcclusion",
            "Emissive",
            "Opacity",
        )
    ]
    pbr = btk.create_pbr_material(tex_set, name="GSMat")
    nt = pbr.node_tree if pbr else None
    bsdf = (
        next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None) if nt else None
    )
    check(
        "create_pbr_material builds a material with a Principled BSDF",
        pbr is not None and pbr.name == "GSMat" and bsdf is not None,
    )

    def src_node(inp):
        s = bsdf.inputs.get(inp) if bsdf else None
        return s.links[0].from_node if (s and s.is_linked) else None

    def img_cs(
        maptype,
    ):  # colorspace of the loaded image whose filename carries maptype
        node = next(
            (n for n in nt.nodes if n.type == "TEX_IMAGE" and maptype in n.image.name),
            None,
        )
        return node.image.colorspace_settings.name if node else None

    check(
        "metallic + roughness wired from images",
        getattr(src_node("Metallic"), "type", "") == "TEX_IMAGE"
        and getattr(src_node("Roughness"), "type", "") == "TEX_IMAGE",
    )
    check(
        "normal wired through a Normal Map node",
        getattr(src_node("Normal"), "type", "") == "NORMAL_MAP",
    )
    check(
        "emission + alpha wired",
        src_node("Emission Color") is not None and src_node("Alpha") is not None,
    )
    check(
        "AO multiplied into Base Color (MixRGB)",
        getattr(src_node("Base Color"), "type", "") == "MIX_RGB",
    )
    check(
        "color space: base sRGB, data Non-Color",
        img_cs("BaseColor") == "sRGB"
        and img_cs("Metallic") == "Non-Color"
        and img_cs("Normal") == "Non-Color",
    )

    # glossiness -> invert -> roughness (no Roughness map present)
    gmat = btk.create_pbr_material([gs_png("Glossiness")], name="GSGloss")
    gb = next((n for n in gmat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    rough_src = (
        gb.inputs["Roughness"].links[0].from_node
        if gb.inputs["Roughness"].is_linked
        else None
    )
    check(
        "glossiness inverted into roughness", getattr(rough_src, "type", "") == "INVERT"
    )

    # DirectX normal -> green-flip graph (SeparateColor present)
    dmat = btk.create_pbr_material([gs_png("Normal_DirectX")], name="GSDX")
    check(
        "DirectX normal builds a green-flip (SeparateColor)",
        any(n.type == "SEPARATE_COLOR" for n in dmat.node_tree.nodes),
    )

    # packed ORM -> SeparateColor feeds Roughness(G) + Metallic(B)
    omat = btk.create_pbr_material([gs_png("ORM")], name="GSORM")
    ob = next((n for n in omat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    check(
        "ORM split feeds Metallic + Roughness",
        ob.inputs["Metallic"].is_linked
        and ob.inputs["Roughness"].is_linked
        and ob.inputs["Metallic"].links[0].from_node.type == "SEPARATE_COLOR",
    )

    # Albedo+Transparency: one image node feeds Base Color (Color) AND Alpha (Alpha out)
    at_path = gs_png("AlbedoTransparency")
    check(
        "AlbedoTransparency filename classifies",
        ptk.MapFactory.resolve_map_type(at_path, key=True) == "Albedo_Transparency",
    )
    atmat = btk.create_pbr_material([at_path], name="GSAT")
    ab = next((n for n in atmat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    base_src = (
        ab.inputs["Base Color"].links[0].from_node
        if ab.inputs["Base Color"].is_linked
        else None
    )
    alpha_src = (
        ab.inputs["Alpha"].links[0].from_node if ab.inputs["Alpha"].is_linked else None
    )
    # One image node feeds both — compare by .name (bpy recreates RNA wrappers, so `is` is unreliable)
    # and confirm there's only one TEX_IMAGE in the tree.
    n_at_imgs = sum(1 for n in atmat.node_tree.nodes if n.type == "TEX_IMAGE")
    check(
        "AlbedoTransparency: one TEX_IMAGE drives both Base Color and Alpha",
        getattr(base_src, "type", "") == "TEX_IMAGE"
        and getattr(alpha_src, "type", "") == "TEX_IMAGE"
        and base_src.name == alpha_src.name
        and n_at_imgs == 1,
        f"base={getattr(base_src, 'name', None)} alpha={getattr(alpha_src, 'name', None)} imgs={n_at_imgs}",
    )

    # Metallic_Smoothness: RGB->Metallic, A->invert->Roughness (Unity packing)
    ms_path = gs_png("MetallicSmoothness")
    check(
        "MetallicSmoothness filename classifies",
        ptk.MapFactory.resolve_map_type(ms_path, key=True) == "Metallic_Smoothness",
    )
    msmat = btk.create_pbr_material([ms_path], name="GSMS")
    mb = next((n for n in msmat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    check(
        "MetallicSmoothness feeds Metallic (image) + Roughness (invert)",
        mb.inputs["Metallic"].links[0].from_node.type == "TEX_IMAGE"
        and mb.inputs["Roughness"].links[0].from_node.type == "INVERT",
    )

    # MSAO / Unity HDRP mask: R->Metallic, G->AO(multiply Base Color), A->invert->Roughness
    msao_path = gs_png("MaskMap")
    check(
        "MaskMap filename classifies as MSAO",
        ptk.MapFactory.resolve_map_type(msao_path, key=True) == "MSAO",
    )
    msaomat = btk.create_pbr_material([msao_path], name="GSMSAO")
    qb = next((n for n in msaomat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    check(
        "MSAO feeds Metallic (SeparateColor) + Roughness (invert) + AO (MixRGB into Base)",
        qb.inputs["Metallic"].links[0].from_node.type == "SEPARATE_COLOR"
        and qb.inputs["Roughness"].links[0].from_node.type == "INVERT"
        and qb.inputs["Base Color"].links[0].from_node.type == "MIX_RGB",
    )

    # Packed-map redundancy is decided by the SHARED ptk.MapFactory.filter_redundant_maps (the
    # registry's precedence rules), NOT a local priority chain — so Blender and Maya can't drift.
    # RIVAL packings collapse to ONE: ORM, MSAO and Metallic_Smoothness all drive metallic /
    # roughness / AO, so a set carrying several used to wire those inputs several times. With no
    # config there is no stated target, and ptk.MapRegistry.packed_precedence ranks by declared
    # breadth — ORM ships to UE/glTF/Godot, Metallic_Smoothness to URP/SpecGloss, MSAO only to
    # HDRP — so the ORM wins and both rivals retire (their channels are all derivable from it,
    # so nothing has to be extracted first).
    pfiles = [gs_png("ORM"), gs_png("MaskMap"), gs_png("MetallicSmoothness")]
    pplan = btk.MatUtils.resolve_pbr_plan(pfiles)
    check(
        "rival packings collapse to one: ORM supersedes MSAO + MetallicSmoothness",
        set(pplan["dropped"]) == {"MSAO", "Metallic_Smoothness"}
        and set(pplan["by_type"]) == {"ORM"}
        and pplan["extracted"] == {},
        f"kept={sorted(pplan['by_type'])} dropped={sorted(pplan['dropped'])}",
    )
    pmat = btk.create_pbr_material(pfiles, name="GSPrio")
    n_imgs = sum(1 for n in pmat.node_tree.nodes if n.type == "TEX_IMAGE")
    check(
        "rival packings: only the surviving ORM image is loaded",
        n_imgs == 1,
        f"images={n_imgs}",
    )
    # One surviving packed map -> the AO multiply appears exactly once (two chained MULTIPLY
    # nodes would darken the albedo twice).
    n_mix = sum(1 for n in pmat.node_tree.nodes if n.type == "MIX_RGB")
    check(
        "the surviving packed map applies AO exactly once (no stacked MULTIPLY)",
        n_mix == 1,
        f"mix_nodes={n_mix}",
    )
    # A path-traced bake traces the occlusion an AO map approximates: the bridge's
    # lightmap template builds without the multiply (ambient_occlusion=False), loose
    # or packed, or every bounce darkens twice (production office ceilings: 0.77x
    # Arnold with it, 0.95x without). Mirror of mayatk's ArnoldBridge(ambient_occlusion=).
    for ao_files in ([gs_png("BaseColor"), gs_png("AO")], pfiles):
        nao = btk.create_pbr_material(ao_files, name="GSNoAO", ambient_occlusion=False)
        check(
            f"ambient_occlusion=False leaves AO unwired ({len(ao_files)} maps)",
            not any(n.type == "MIX_RGB" for n in nao.node_tree.nodes)
            and not any(
                n.type == "TEX_IMAGE" and "_AO" in n.image.name
                for n in nao.node_tree.nodes
            ),
            f"{[n.bl_idname for n in nao.node_tree.nodes]}",
        )

    # Batch: a set of files spanning two texture sets -> two materials
    def gs_set_png(setname, mapname):
        p = os.path.join(gs_tmp, f"{setname}_{mapname}.png")
        make_png(p)
        return p

    batch_files = [
        gs_set_png("brick", "BaseColor"),
        gs_set_png("brick", "Normal"),
        gs_set_png("wood", "BaseColor"),
        gs_set_png("wood", "Roughness"),
    ]
    batch = btk.create_pbr_materials(batch_files)
    check(
        "create_pbr_materials groups by set -> 2 materials",
        set(batch) == {"brick", "wood"} and all(m is not None for m in batch.values()),
        f"{list(batch)}",
    )
    merged = btk.create_pbr_materials(batch_files, name="Merged")
    check(
        "create_pbr_materials explicit name -> single material",
        list(merged) == ["Merged"] and merged["Merged"] is not None,
    )
    # a prefix alone still batches (name=None) and is prepended to each set's material name
    pref = btk.create_pbr_materials(batch_files, prefix="Mat_")
    check(
        "create_pbr_materials prefix batches + prepends per set",
        set(pref) == {"Mat_brick", "Mat_wood"}
        and all(m is not None for m in pref.values()),
        f"{list(pref)}",
    )
    check(
        "create_pbr_materials nothing on disk -> {}",
        btk.create_pbr_materials([os.path.join(gs_tmp, "ghost.png")]) == {},
    )

    check(
        "create_pbr_material no classifiable textures -> None",
        btk.create_pbr_material([os.path.join(gs_tmp, "random_noise.png")]) is None,
    )

    # ---- game shader: resolve_pbr_plan (shared conflict resolution) ----------
    # The plan is the SSoT both create_pbr_material and GameShader's report read; the redundancy
    # call is ptk.MapFactory.filter_redundant_maps, not a hardcoded priority chain.
    noise = os.path.join(gs_tmp, "random_noise.png")
    make_png(noise)
    plan = btk.MatUtils.resolve_pbr_plan([gs_png("BaseColor"), gs_png("Normal"), noise])
    check(
        "resolve_pbr_plan returns the documented shape",
        set(plan)
        == {"by_type", "dropped", "extracted", "unknown", "unhandled", "wired"},
        f"{sorted(plan)}",
    )
    check(
        "resolve_pbr_plan classifies known maps + collects unclassified ones",
        set(plan["by_type"]) == {"Base_Color", "Normal"} and plan["unknown"] == [noise],
        f"{sorted(plan['by_type'])} / {plan['unknown']}",
    )

    # A classified map with no Principled input is REPORTED (mayatk's "no matching slot" row),
    # not silently dropped from the plan.
    plan_un = btk.MatUtils.resolve_pbr_plan([gs_png("BaseColor"), gs_png("Thickness")])
    check(
        "resolve_pbr_plan flags a classified-but-unwirable map as unhandled",
        set(plan_un["unhandled"]) == {"Thickness"},
        f"{plan_un['unhandled']}",
    )

    # An MRAO supersedes loose Metallic/Roughness in the shared registry's precedence rules, so
    # the wiring MUST consume it — otherwise the loose maps are dropped and nothing replaces them.
    mr_files = [
        gs_png("BaseColor"),
        gs_png("MRAO"),
        gs_png("Metallic"),
        gs_png("Roughness"),
    ]
    mr_plan = btk.MatUtils.resolve_pbr_plan(mr_files)
    check(
        "MRAO supersedes loose Metallic/Roughness (shared precedence rules)",
        set(mr_plan["dropped"]) == {"Metallic", "Roughness"}
        and "MRAO" in mr_plan["by_type"],
        f"kept={sorted(mr_plan['by_type'])} dropped={sorted(mr_plan['dropped'])}",
    )
    mrmat = btk.create_pbr_material(mr_files, name="GSMRAO")
    mrb = next(n for n in mrmat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    check(
        "MRAO is WIRED, so superseding the loose maps loses nothing",
        mrb.inputs["Metallic"].is_linked
        and mrb.inputs["Roughness"].is_linked
        and mrb.inputs["Metallic"].links[0].from_node.type == "SEPARATE_COLOR"
        and mrb.inputs["Base Color"].links[0].from_node.type == "MIX_RGB",
        f"metallic={mrb.inputs['Metallic'].is_linked} rough={mrb.inputs['Roughness'].is_linked}",
    )

    # A kept-but-shadowed map must NOT be reported as connected (the silent-drop guard):
    # Height loses Normal to the real normal map, Glossiness loses Roughness to the real one.
    sh_plan = btk.MatUtils.resolve_pbr_plan(
        [
            gs_png("BaseColor"),
            gs_png("Normal"),
            gs_png("Height"),
            gs_png("Roughness"),
            gs_png("Glossiness"),
        ]
    )
    btk.create_pbr_material([], name="GSShadow", plan=sh_plan)
    check(
        "create_pbr_material reports the map types it actually wired",
        "wired" in sh_plan
        and {"Base_Color", "Normal", "Roughness"} <= sh_plan["wired"],
        f"wired={sorted(sh_plan.get('wired', ()))}",
    )
    check(
        "shadowed maps (Height under Normal, Glossiness under Roughness) are NOT 'wired'",
        not ({"Height", "Glossiness"} & sh_plan["wired"])
        and {"Height", "Glossiness"} <= set(sh_plan["by_type"]),
        f"wired={sorted(sh_plan['wired'])}",
    )

    # An explicit direction tag in the FILENAME outranks the normal_direction argument: a
    # Normal_OpenGL map must never be green-flipped just because the caller asked for DirectX.
    def _normal_chain(mat):
        b = next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
        nm = b.inputs["Normal"].links[0].from_node
        return nm.inputs["Color"].links[0].from_node.type

    ogl = btk.create_pbr_material(
        [gs_png("Normal_OpenGL")], name="GSNrmOGL", normal_direction="DirectX"
    )
    check(
        "explicit Normal_OpenGL is NOT flipped even when DirectX is requested",
        _normal_chain(ogl) == "TEX_IMAGE",
        f"{_normal_chain(ogl)}",
    )
    dx = btk.create_pbr_material(
        [gs_png("Normal_DirectX")], name="GSNrmDX", normal_direction="OpenGL"
    )
    check(
        "explicit Normal_DirectX IS flipped even when OpenGL is requested",
        _normal_chain(dx) == "COMBINE_COLOR",
        f"{_normal_chain(dx)}",
    )
    amb = btk.create_pbr_material(
        [gs_png("Normal")], name="GSNrmAmb", normal_direction="DirectX"
    )
    check(
        "ambiguous Normal follows the requested direction",
        _normal_chain(amb) == "COMBINE_COLOR",
        f"{_normal_chain(amb)}",
    )

    # Precedence when a set carries more than one normal type: the explicit tag wins.
    # Selection used to try "Normal" first, so an ambiguous map shadowed a labeled one
    # and then followed the combo — the opposite of the rule the flip test above locks
    # in. Order comes from the shared ptk.MapRegistry.NORMAL_TYPES, so both DCCs agree.
    both = btk.create_pbr_material(
        [gs_png("Normal"), gs_png("Normal_OpenGL")],
        name="GSNrmBoth",
        normal_direction="DirectX",
    )
    check(
        "explicit Normal_OpenGL outranks an ambiguous Normal in the same set",
        _normal_chain(both) == "TEX_IMAGE",
        f"{_normal_chain(both)}",
    )
    both_dx = btk.create_pbr_material(
        [gs_png("Normal"), gs_png("Normal_DirectX")],
        name="GSNrmBothDX",
        normal_direction="OpenGL",
    )
    check(
        "explicit Normal_DirectX outranks an ambiguous Normal in the same set",
        _normal_chain(both_dx) == "COMBINE_COLOR",
        f"{_normal_chain(both_dx)}",
    )

    # config=None keeps the legacy 'packed wins' direction the old hardcoded block had.
    plan_pk = btk.MatUtils.resolve_pbr_plan(
        [gs_png("ORM"), gs_png("Metallic"), gs_png("Roughness")]
    )
    check(
        "resolve_pbr_plan config=None -> packed ORM supersedes its loose components",
        set(plan_pk["by_type"]) == {"ORM"}
        and set(plan_pk["dropped"]) == {"Metallic", "Roughness"},
        f"kept={sorted(plan_pk['by_type'])} dropped={sorted(plan_pk['dropped'])}",
    )

    # ---- game shader: GameShader.create_network (the mayatk-mirroring engine) -
    gs = btk.GameShader()
    prog = []
    gs_files = [gs_png(m) for m in ("BaseColor", "Normal", "Roughness", "Metallic")]
    gmat = gs.create_network(
        gs_files, name="GSNet", progress_callback=lambda p, m: prog.append(p)
    )
    check(
        "GameShader.create_network builds one named material",
        getattr(gmat, "name", None) == "GSNet",
    )
    check(
        "GameShader.create_network drives progress_callback to 100",
        prog and prog[-1] == 100,
        f"{prog}",
    )
    check(
        "GameShader.create_network mirrors mtk.GameShader's entry point",
        callable(getattr(btk.GameShader, "create_network", None)),
    )

    # No name -> group by set -> one material per set (mayatk: group_by_set = not bool(name))
    gs_batch = gs.create_network(
        [
            gs_set_png("stone", "BaseColor"),
            gs_set_png("stone", "Normal"),
            gs_set_png("metal", "BaseColor"),
        ]
    )
    check(
        "GameShader.create_network batches unnamed input into one material per set",
        isinstance(gs_batch, list)
        and len(gs_batch) == 2
        and {m.name for m in gs_batch if m} == {"stone", "metal"},
        f"{[getattr(m, 'name', m) for m in (gs_batch or [])]}",
    )

    check(
        "GameShader.create_network no textures -> None", gs.create_network([]) is None
    )

    # Affix is applied idempotently to the resolved set name (mayatk parity).
    gs_pre = gs.create_network([gs_set_png("slate", "BaseColor")], prefix="MAT_")
    check(
        "GameShader.create_network applies a prefix to the resolved name",
        getattr(gs_pre, "name", "") == "MAT_slate",
        f"{getattr(gs_pre, 'name', gs_pre)}",
    )

    # The map-writing pipeline (the capability the disabled Output Template / Ext combos gated):
    # a workflow profile PACKS new maps and wires the packed result. Needs an image library.
    if "PIL" in btk.ensure_image_deps():
        packed = gs.create_network(
            [
                gs_set_png("ore", m)
                for m in (
                    "BaseColor",
                    "Normal",
                    "Roughness",
                    "Metallic",
                    "AmbientOcclusion",
                )
            ],
            name="GSPacked",
            config="Unreal Engine",
        )
        loaded = (
            {n.image.name for n in packed.node_tree.nodes if n.type == "TEX_IMAGE"}
            if packed
            else set()
        )
        check(
            "GameShader.create_network workflow profile generates + wires a packed ORM",
            any("ORM" in n for n in loaded),
            f"{sorted(loaded)}",
        )
        check(
            "GameShader.create_network packed profile drops the loose components it packed",
            not any(
                ("Roughness" in n or "Metallic" in n or "Occlusion" in n)
                for n in loaded
            ),
            f"{sorted(loaded)}",
        )
    else:
        lines.append(
            "OK   GameShader workflow-profile packing SKIPPED (no PIL in this Blender)"
        )

    shutil.rmtree(gs_tmp, ignore_errors=True)

    # ---- anim_utils ---------------------------------------------------------
    def key_obj(o, frames=(1, 11)):
        for f in frames:
            o.location.x = float(f)
            o.keyframe_insert(data_path="location", index=0, frame=f)

    def key_times(o):
        return sorted(k.co.x for fc in btk.get_fcurves(o) for k in fc.keyframe_points)

    reset()
    bpy.ops.mesh.primitive_cube_add()
    a = bpy.context.active_object
    bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0))
    b = bpy.context.active_object
    key_obj(a, (1, 11))
    key_obj(b, (1, 21))

    btk.shift_keys(a, 5)
    check("shift_keys +5", key_times(a) == [6.0, 16.0], f"{key_times(a)}")

    btk.invert_keys(a)  # mirror about center (11) -> same frames swapped = same set
    check("invert_keys keeps range", key_times(a) == [6.0, 16.0])

    btk.snap_keys(a)
    check("snap_keys whole frames", all(t == int(t) for t in key_times(a)))

    btk.scale_keys(a, 2.0)  # about first key (6): 6,16 -> 6,26
    check("scale_keys x2 about first", key_times(a) == [6.0, 26.0], f"{key_times(a)}")

    # Time order, not selection order (mayatk's layout): b (1-21) starts first and
    # holds; a lands 5 after its end, at 26-46.
    btk.stagger_keys([a, b], spacing=5)
    check(
        "stagger_keys sequential",
        key_times(b) == [1.0, 21.0] and key_times(a) == [26.0, 46.0],
        f"a={key_times(a)} b={key_times(b)}",
    )

    btk.set_stepped(a)
    interps = {k.interpolation for fc in btk.get_fcurves(a) for k in fc.keyframe_points}
    check("set_stepped CONSTANT", interps == {"CONSTANT"})

    btk.set_interpolation(a, "LINEAR")
    interps = {k.interpolation for fc in btk.get_fcurves(a) for k in fc.keyframe_points}
    check("set_interpolation LINEAR", interps == {"LINEAR"})
    btk.set_interpolation(a, "BEZIER", handle="VECTOR")
    htypes = {
        k.handle_left_type for fc in btk.get_fcurves(a) for k in fc.keyframe_points
    }
    check("set_interpolation BEZIER + handle VECTOR", htypes == {"VECTOR"}, f"{htypes}")

    # scale_keys about an explicit pivot (current-frame option): pivot=0 -> times double, then
    # restore (this fixture is shared sequentially by the tests below, so leave a=[6,26] intact).
    t0 = key_times(a)
    btk.scale_keys(a, 2.0, pivot=0.0)
    check(
        "scale_keys about pivot=0 doubles times",
        key_times(a) == [t * 2 for t in t0],
        f"{t0}->{key_times(a)}",
    )
    btk.scale_keys(a, 0.5, pivot=0.0)  # restore
    check("scale_keys restore", key_times(a) == t0, f"{key_times(a)}")

    rng = btk.fit_playback_range([a, b])
    sc = bpy.context.scene
    check(
        "fit_playback_range",
        rng == (sc.frame_start, sc.frame_end) == (1, 46),
        f"{rng}",
    )

    # move_keys_to_frame: b=1-21, a=26-46 after stagger. Global (retain_spacing): earliest
    # key (1) lands on the target, a keeps its +25 offset; per-action: both start at target.
    # Start is stated: "auto" anchors the END here (the keys sit before frame 100).
    moved = btk.move_keys_to_frame(
        [a, b], frame=100, retain_spacing=True, align="start"
    )
    check(
        "move_keys_to_frame retain_spacing keeps offsets",
        moved == 2 and key_times(b)[0] == 100.0 and key_times(a)[0] == 125.0,
        f"a={key_times(a)} b={key_times(b)}",
    )
    btk.move_keys_to_frame([a, b], frame=50, retain_spacing=False)
    check(
        "move_keys_to_frame per-action aligns first keys",
        key_times(a)[0] == 50.0 and key_times(b)[0] == 50.0,
        f"a={key_times(a)} b={key_times(b)}",
    )
    check("move_keys_to_frame keyless -> 0", btk.move_keys_to_frame([], frame=1) == 0)
    sc0 = sc.frame_current
    sc.frame_set(60)
    btk.move_keys_to_frame(a)  # frame defaults to the current frame
    check(
        "move_keys_to_frame defaults to current frame",
        key_times(a)[0] == 60.0,
        f"{key_times(a)}",
    )
    sc.frame_set(sc0)

    # adjust_key_spacing: a = 60,80 -> shift keys >= 70 by +5 (only the 80 moves)
    moved = btk.adjust_key_spacing(a, spacing=5, frame=70)
    check(
        "adjust_key_spacing shifts only keys at/after the frame",
        moved == 1 and key_times(a) == [60.0, 85.0],
        f"{key_times(a)}",
    )
    check(
        "adjust_key_spacing no keys after frame -> 0",
        btk.adjust_key_spacing(a, spacing=5, frame=1000) == 0,
    )

    # align_selected_keyframes: only SELECTED keys move
    for k in [k for fc in btk.get_fcurves(a) for k in fc.keyframe_points]:
        k.select_control_point = False
    last = max(
        (k for fc in btk.get_fcurves(a) for k in fc.keyframe_points),
        key=lambda k: k.co.x,
    )
    last.select_control_point = True
    moved = btk.align_selected_keyframes(a, target_frame=70)
    check(
        "align_selected_keyframes moves only the selected key",
        moved == 1 and key_times(a) == [60.0, 70.0],
        f"{key_times(a)}",
    )
    for k in [k for fc in btk.get_fcurves(a) for k in fc.keyframe_points]:
        k.select_control_point = False
    check(
        "align_selected_keyframes none selected -> 0",
        btk.align_selected_keyframes(a) == 0,
    )

    # on_replace: the frames of the keys a moved key REPLACED, per fcurve --
    # what the shot system releases its claims on (BTK-SHOTS-3).
    bpy.ops.mesh.primitive_cube_add()
    rep = bpy.context.active_object
    key_obj(rep, (0, 3, 7, 10))
    rep_fc = btk.get_fcurves(rep)[0]

    def _select(times):
        for k in rep_fc.keyframe_points:
            k.select_control_point = any(abs(k.co.x - t) < 1e-3 for t in times)

    replaced = []

    def _on_replace(fc, frames):
        replaced.append((fc == rep_fc, list(frames)))

    _select([3])
    try:
        btk.align_selected_keyframes(rep, target_frame=7, on_replace=_on_replace)
    except TypeError as exc:  # no on_replace parameter
        replaced.append(repr(exc))
    check(
        "align_selected_keyframes on_replace names the key it landed on",
        key_times(rep) == [0.0, 7.0, 10.0] and replaced == [(True, [7.0])],
        f"{key_times(rep)} {replaced}",
    )
    replaced.clear()
    bpy.ops.mesh.primitive_cube_add()
    rep = bpy.context.active_object
    key_obj(rep, (0, 3, 7, 10))
    rep_fc = btk.get_fcurves(rep)[0]
    _select([0, 3, 10])  # mirrored over [0, 10]: 3 lands on the unselected 7
    try:
        btk.invert_keys(rep, mode="time", selected_only=True, on_replace=_on_replace)
    except TypeError as exc:  # no on_replace parameter
        replaced.append(repr(exc))
    check(
        "invert_keys(selected_only) on_replace names the key a mirrored one replaced",
        key_times(rep) == [0.0, 7.0, 10.0] and replaced == [(True, [7.0])],
        f"{key_times(rep)} {replaced}",
    )
    # The reversed COPY (start_frame) inserts, and Blender's insert overwrites
    # a key on its frame: one the edit keeps is replaced and named; a key its
    # own copy lands on is re-keyed, not replaced (mirror of mayatk's).
    replaced.clear()
    bpy.ops.mesh.primitive_cube_add()
    rep = bpy.context.active_object
    key_obj(rep, (0, 3, 10))
    rep_fc = btk.get_fcurves(rep)[0]
    # t' = 10 - t: the copies of 0 and 10 trade frames, 3's lands on the empty 7.
    btk.invert_keys(
        rep, mode="time", start_frame=0, relative=False, on_replace=_on_replace
    )
    check(
        "invert_keys reversed copy: on_replace names the kept keys a copy replaced",
        key_times(rep) == [0.0, 3.0, 7.0, 10.0] and replaced == [(True, [0.0, 10.0])],
        f"{key_times(rep)} {replaced}",
    )
    replaced.clear()
    # relative start 0: t' = 20 - t, so 10 is its own copy -- nothing replaced.
    btk.invert_keys(rep, mode="time", start_frame=0, on_replace=_on_replace)
    check(
        "invert_keys reversed copy: a key's own copy landing on it is no replacement",
        replaced == [],
        f"{key_times(rep)} {replaced}",
    )

    # on_move: the (old, new) frames of the keys an edit MOVED, per fcurve --
    # what the shot system carries its claims along on (mirror of mayatk's).
    moved = []

    def _on_move(fc, pairs):
        moved.append((fc == rep_fc, sorted(pairs)))

    def _moving(fn, *args, **kwargs):
        try:
            fn(*args, on_move=_on_move, **kwargs)
        except TypeError as exc:  # no on_move parameter: the check fails, not the run
            moved.append(repr(exc))

    def _fresh(frames):
        bpy.ops.mesh.primitive_cube_add()
        obj = bpy.context.active_object
        key_obj(obj, frames)
        return obj, btk.get_fcurves(obj)[0]

    rep, rep_fc = _fresh((0, 3, 7, 10))
    _select([3])
    _moving(btk.align_selected_keyframes, rep, target_frame=5)
    check(
        "align_selected_keyframes on_move names the key it moved",
        key_times(rep) == [0.0, 5.0, 7.0, 10.0] and moved == [(True, [(3.0, 5.0)])],
        f"{key_times(rep)} {moved}",
    )
    moved.clear()
    rep, rep_fc = _fresh((0, 3, 7, 10))
    _select([0, 3, 10])  # over [0, 10]; 7 is replaced, not moved
    _moving(btk.invert_keys, rep, mode="time", selected_only=True)
    check(
        "invert_keys(selected_only) on_move names every key it mirrored",
        moved == [(True, [(0.0, 10.0), (3.0, 7.0), (10.0, 0.0)])],
        f"{key_times(rep)} {moved}",
    )
    moved.clear()
    rep, rep_fc = _fresh((0, 3, 10))
    _moving(btk.invert_keys, rep, mode="time")  # in place over [0, 10]
    check(
        "invert_keys in place: on_move names every key (all of them move)",
        key_times(rep) == [0.0, 7.0, 10.0]
        and moved == [(True, [(0.0, 10.0), (3.0, 7.0), (10.0, 0.0)])],
        f"{key_times(rep)} {moved}",
    )
    moved.clear()
    rep, rep_fc = _fresh((0, 3, 10))
    _moving(btk.invert_keys, rep, mode="time", start_frame=20, relative=False)
    check(
        "invert_keys reversed copy that keeps its sources moves nothing",
        moved == [],
        f"{key_times(rep)} {moved}",
    )
    moved.clear()
    rep, rep_fc = _fresh((0, 3, 10))
    _moving(
        btk.invert_keys,
        rep,
        mode="time",
        start_frame=20,
        relative=False,
        delete_original=True,
    )
    check(
        "invert_keys reversed copy with delete_original moves every source",
        key_times(rep) == [20.0, 27.0, 30.0]
        and moved == [(True, [(0.0, 30.0), (3.0, 27.0), (10.0, 20.0)])],
        f"{key_times(rep)} {moved}",
    )

    # The other key edits that land a key on a keyed frame or move keys: each
    # REPLACES what it lands on -- two points never share a frame -- and reports
    # it as align / invert do (mirror of mayatk's).
    def _hooks():
        log = {"replaced": [], "moved": []}

        def on_replace(_fc, frames):
            log["replaced"].append(sorted(round(f, 3) for f in frames))

        def on_move(_fc, pairs):
            log["moved"].append(sorted((round(o, 3), round(n, 3)) for o, n in pairs))

        return log, {"on_replace": on_replace, "on_move": on_move}

    def _try(fn, *args, **kwargs):
        try:
            fn(*args, **kwargs)
            return None
        except TypeError as exc:  # no such hook parameter
            return repr(exc)

    def value_at(obj, frame):
        """The value of *obj*'s key on *frame* (``nan`` when no key is there)."""
        fc = btk.get_fcurves(obj)[0]
        return next(
            (k.co.y for k in fc.keyframe_points if abs(k.co.x - frame) < 1e-3),
            float("nan"),
        )

    rep, rep_fc = _fresh((0, 3, 7, 10))
    _select([3])
    log, hooks = _hooks()
    err = _try(btk.move_keys_to_frame, rep, frame=7, selected_keys_only=True, **hooks)
    check(
        "move_keys_to_frame(selected): a moved key replaces the key it lands on",
        err is None
        and key_times(rep) == [0.0, 7.0, 10.0]
        and log == {"replaced": [[7.0]], "moved": [[(3.0, 7.0)]]},
        f"{err} {key_times(rep)} {log}",
    )
    rep, rep_fc = _fresh((0, 10))
    log, hooks = _hooks()
    err = _try(btk.move_keys_to_frame, rep, frame=20, align="start", **hooks)
    check(
        "move_keys_to_frame(all keys): every key moves and is reported",
        err is None and log == {"replaced": [], "moved": [[(0.0, 20.0), (10.0, 30.0)]]},
        f"{err} {key_times(rep)} {log}",
    )

    rep, rep_fc = _fresh((0, 3, 7, 10))
    log, hooks = _hooks()
    err = _try(
        btk.adjust_key_spacing, rep, spacing=-4, frame=7, relative=False, **hooks
    )
    check(
        "adjust_key_spacing: a shifted key replaces the key it lands on",
        err is None
        and key_times(rep) == [0.0, 3.0, 6.0]
        and log == {"replaced": [[3.0]], "moved": [[(7.0, 3.0), (10.0, 6.0)]]},
        f"{err} {key_times(rep)} {log}",
    )
    # preserve_keys: the key at the adjustment point is keyed back there with
    # what is held on it (no move), and the moved key that re-key lands on is
    # replaced -- reported from its source frame.
    rep, rep_fc = _fresh((0, 6, 8, 10))
    log, hooks = _hooks()
    err = _try(
        btk.adjust_key_spacing,
        rep,
        spacing=-2,
        frame=6,
        relative=False,
        preserve_keys=True,
        **hooks,
    )
    check(
        "adjust_key_spacing(preserve_keys): the anchored key keeps its place",
        err is None
        and key_times(rep) == [0.0, 4.0, 6.0, 8.0]
        and abs(value_at(rep, 6) - 6.0) < 1e-4
        and log == {"replaced": [[8.0]], "moved": [[(10.0, 8.0)]]},
        f"{err} {key_times(rep)} {log}",
    )

    rep, rep_fc = _fresh((0, 3, 10))
    pts_ = rep_fc.keyframe_points
    pts_.insert(3.4, 9.0)
    pts_.insert(7.6, 9.0)
    rep_fc.update()
    log, hooks = _hooks()
    err = _try(btk.snap_keys, rep, on_move=hooks["on_move"])
    check(
        "snap_keys: a key whose frame is taken stays where it is (mayatk's contract)",
        err is None
        and [round(t, 3) for t in key_times(rep)] == [0.0, 3.0, 3.4, 8.0, 10.0]
        and abs(value_at(rep, 3) - 3.0) < 1e-4
        and log == {"replaced": [], "moved": [[(7.6, 8.0)]]},
        f"{err} {key_times(rep)} {log}",
    )
    rep, rep_fc = _fresh((0, 10))
    rep_fc.keyframe_points.insert(4.6, 1.0)
    rep_fc.keyframe_points.insert(5.3, 2.0)
    rep_fc.update()
    log, hooks = _hooks()
    err = _try(btk.snap_keys, rep, on_move=hooks["on_move"])
    check(
        "snap_keys: of two keys snapping onto one frame the later takes it, the "
        "other stays",
        err is None
        and [round(t, 3) for t in key_times(rep)] == [0.0, 4.6, 5.0, 10.0]
        and abs(value_at(rep, 5) - 2.0) < 1e-4
        and log == {"replaced": [], "moved": [[(5.3, 5.0)]]},
        f"{err} {key_times(rep)} {log}",
    )
    # A corrupt (NaN) key time is Repair's job: the whole-frame scan reads every
    # key, selected or not, and int(nan) raised there -- an unselected corrupt
    # key failed a Snap of the selected ones.
    rep, rep_fc = _fresh((0, 10))
    rep_fc.keyframe_points.insert(4.6, 1.0)
    rep_fc.update()
    rep_fc.keyframe_points[-1].co.x = float("nan")  # the key at 10
    for k in rep_fc.keyframe_points:
        k.select_control_point = abs(k.co.x - 4.6) < 1e-3
    log, hooks = _hooks()
    try:
        btk.snap_keys(rep, selected_only=True, on_move=hooks["on_move"])
        err = None
    except (OverflowError, ValueError) as exc:
        err = repr(exc)
    check(
        "snap_keys: a non-finite key time is skipped, not raised on",
        err is None and log["moved"] == [[(4.6, 5.0)]],
        f"{err} {log}",
    )
    nan_action = rep.animation_data.action
    bpy.data.objects.remove(rep, do_unlink=True)  # no corrupt curve for later scans
    bpy.data.actions.remove(nan_action)

    # scale_keys with a snap: ONE pass over the scaled keys (mayatk's), each to
    # its rounded frame.  0.7 and 1.4 both round to 1: the key that ended
    # nearest its true time (0.7, off by 0.3) is kept; the other is replaced,
    # reported at its source frame.
    rep, rep_fc = _fresh((0, 2, 4))
    log, hooks = _hooks()
    err = _try(
        btk.scale_keys,
        rep,
        factor=0.35,
        snap_mode="nearest",
        split_static=False,
        **hooks,
    )
    check(
        "scale_keys(snapped): one pass; of keys landing together the least moved is kept",
        err is None
        and key_times(rep) == [0.0, 1.0]
        and abs(value_at(rep, 1) - 2.0) < 1e-4
        and log == {"replaced": [[4.0]], "moved": [[(2.0, 1.0)]]},
        f"{err} {key_times(rep)} {log}",
    )
    # The reviewers' probe: 3 and 4 scaled x0.3 about 0 -> 0.9 and 1.2, both -> 1;
    # key 3 moved 0.1, key 4 moved 0.2, so 3 is kept (mayatk keeps the same).
    rep, rep_fc = _fresh((3, 4))
    log, hooks = _hooks()
    err = _try(
        btk.scale_keys,
        rep,
        factor=0.3,
        pivot=0,
        snap_mode="nearest",
        split_static=False,
        **hooks,
    )
    check(
        "scale_keys(snapped): 0.9 and 1.2 both round to 1 -- the nearer (key 3) stays",
        err is None
        and key_times(rep) == [1.0]
        and abs(value_at(rep, 1) - 3.0) < 1e-4
        and log == {"replaced": [[4.0]], "moved": [[(3.0, 1.0)]]},
        f"{err} {key_times(rep)} {log}",
    )

    bpy.ops.mesh.primitive_cube_add()
    vis = bpy.context.active_object
    for path in ("hide_viewport", "hide_render"):
        setattr(vis, path, False)
        vis.keyframe_insert(path, frame=1)
    log, hooks = _hooks()
    err = _try(
        btk.set_visibility_keys,
        vis,
        visible=False,
        frame=1,
        on_replace=hooks["on_replace"],
    )
    first = dict(log)
    log["replaced"] = []
    err = err or _try(
        btk.set_visibility_keys,
        vis,
        visible=False,
        frame=1,
        on_replace=hooks["on_replace"],
    )
    check(
        "set_visibility_keys: a key of the other state is replaced, the same state re-keyed",
        err is None and first["replaced"] == [[1.0], [1.0]] and log["replaced"] == [],
        f"{err} {first} {log}",
    )

    rep, rep_fc = _fresh((0, 3, 10))
    _select([10])
    buf = btk.copy_keys(rep, mode="selected")
    log, hooks = _hooks()
    err = _try(
        btk.paste_keys, [rep], buf, target_time=3, on_replace=hooks["on_replace"]
    )
    err = err or _try(
        btk.paste_keys, [rep], buf, target_time=10, on_replace=hooks["on_replace"]
    )
    check(
        "paste_keys(selected): a pasted key replaces a key of another value only",
        err is None
        and abs(value_at(rep, 3) - 10.0) < 1e-4
        and log["replaced"] == [[3.0]],
        f"{err} {key_times(rep)} {log}",
    )
    src, _src_fc = _fresh((0, 10))
    dst, _dst_fc = _fresh((0, 5))
    log, hooks = _hooks()
    err = _try(
        btk.paste_keys, [dst], btk.copy_keys(src, mode="action"), on_replace=hooks["on_replace"]
    )
    check(
        "paste_keys(action): the target's keys the new action does not hold are replaced",
        err is None and key_times(dst) == [0.0, 10.0] and log["replaced"] == [[5.0]],
        f"{err} {key_times(dst)} {log}",
    )
    src, _src_fc = _fresh((0, 10))
    dst, _dst_fc = _fresh((0, 5))
    log, hooks = _hooks()
    err = _try(btk.transfer_keyframes, [src, dst], on_replace=hooks["on_replace"])
    check(
        "transfer_keyframes: the target's keys the source's action replaces are reported",
        err is None and key_times(dst) == [0.0, 10.0] and log["replaced"] == [[5.0]],
        f"{err} {key_times(dst)} {log}",
    )
    # relative: the target ends with the source's values PLUS its own offset, so
    # a replaced key is read against those (mayatk compares the values it writes).
    # The bare source values equal the target's keys here: compared against them,
    # nothing was reported although both keys changed value.
    src, _src_fc = _fresh((0, 10))
    dst, _dst_fc = _fresh((0, 10))
    dst.location.x = 4.0  # the target's own pose: +4 over the source's first key
    log, hooks = _hooks()
    err = _try(
        btk.transfer_keyframes,
        [src, dst],
        relative=True,
        on_replace=hooks["on_replace"],
    )
    check(
        "transfer_keyframes(relative): replaced keys are read against the offset values",
        err is None
        and abs(value_at(dst, 0) - 4.0) < 1e-4
        and abs(value_at(dst, 10) - 14.0) < 1e-4
        and log["replaced"] == [[0.0, 10.0]],
        f"{err} {key_times(dst)} {value_at(dst, 0)} {log}",
    )
    src, src_fc = _fresh((0, 10, 20, 30))
    for kp, v in zip(src_fc.keyframe_points, (1.0, 1.0, 1.0, 5.0)):
        kp.co.y = v  # 0..20 a flat run: optimize drops 10
    src_fc.update()
    dst, _dst_fc = _fresh((0, 5))
    xfer_deleted = []
    err = _try(
        btk.transfer_keyframes,
        [src, dst],
        optimize=True,
        on_delete=lambda _fc, frames: xfer_deleted.append(
            None if frames is None else sorted(round(f, 3) for f in frames)
        ),
    )
    check(
        "transfer_keyframes(optimize): the source keys the optimize drops are reported",
        err is None and xfer_deleted == [[10.0]],
        f"{err} {key_times(src)} {xfer_deleted}",
    )

    # Blender's insert REPLACES a key within 0.01 of its frame: an edit that
    # inserts beside a key that close rewrote that key's value.
    rep, rep_fc = _fresh((0, 20))
    rep_fc.keyframe_points.insert(10.005, 10.005)
    rep_fc.update()
    btk.add_intermediate_keys(rep, step=1.0)
    check(
        "add_intermediate_keys leaves a key 0.005 off a sampled frame alone",
        abs(value_at(rep, 10.005) - 10.005) < 1e-4,
        f"{key_times(rep)}",
    )
    rep, rep_fc = _fresh((0, 20.005))
    rep_fc.keyframe_points[0].interpolation = "CONSTANT"  # 0 holds until 20.005
    btk.tie_keyframes(rep, frame_range=(0, 20))
    check(
        "tie_keyframes leaves a key 0.005 off the bound alone",
        abs(value_at(rep, 20.005) - 20.005) < 1e-4 and len(key_times(rep)) == 2,
        f"{key_times(rep)}",
    )

    # stagger: every key of a re-timed unit moves, and is reported (mayatk's twin).
    rep, rep_fc = _fresh((5, 15))
    log, hooks = _hooks()
    err = _try(btk.stagger_keys, [rep], start_frame=20, **hooks)  # + on_replace
    check(
        "stagger_keys reports every key it re-times",
        err is None
        and key_times(rep) == [20.0, 30.0]
        and log == {"replaced": [], "moved": [[(5.0, 20.0), (15.0, 30.0)]]},
        f"{err} {key_times(rep)} {log}",
    )

    # on_delete: the frames of the keys a delete REMOVED, per fcurve -- what the
    # shot system releases its claims on, as for a replaced key.
    deleted = []

    def _on_delete(_fc, frames):
        # None: the whole fcurve went (every claim on it with it).
        deleted.append(None if frames is None else sorted(round(f, 3) for f in frames))

    rep, rep_fc = _fresh((0, 10, 20))
    bpy.context.scene.frame_set(10)
    err = _try(btk.delete_keys, [rep], time="current", on_delete=_on_delete)
    check(
        "delete_keys reports the keys it deletes",
        err is None and key_times(rep) == [0.0, 20.0] and deleted == [[10.0]],
        f"{err} {key_times(rep)} {deleted}",
    )
    deleted.clear()
    rep, rep_fc = _fresh((0, 10, 20))
    err = _try(btk.delete_keys, [rep], on_delete=_on_delete)  # the action goes
    check(
        "delete_keys (all) reports every key of the animation it clears",
        err is None and deleted == [[0.0, 10.0, 20.0]],
        f"{err} {deleted}",
    )
    deleted.clear()
    rep, rep_fc = _fresh((0, 10, 20))
    err = _try(btk.remove_intermediate_keys, [rep], on_delete=_on_delete)
    check(
        "remove_intermediate_keys reports the keys it deletes",
        err is None and key_times(rep) == [0.0, 20.0] and deleted == [[10.0]],
        f"{err} {key_times(rep)} {deleted}",
    )
    deleted.clear()
    rep, rep_fc = _fresh((0, 10, 20))  # a straight ramp: 10 carries no shape
    err = _try(btk.simplify_curve, [rep_fc], on_delete=_on_delete)
    check(
        "simplify_curve reports the keys it deletes",
        err is None and key_times(rep) == [0.0, 20.0] and deleted == [[10.0]],
        f"{err} {key_times(rep)} {deleted}",
    )
    deleted.clear()
    rep, rep_fc = _fresh((0, 5, 10, 20))
    err = _try(
        btk.tie_keyframes, [rep], untie=True, frame_range=(0, 20), on_delete=_on_delete
    )
    check(
        "tie_keyframes(untie) reports the bookends it deletes",
        err is None and key_times(rep) == [5.0, 10.0] and deleted == [[0.0, 20.0]],
        f"{err} {key_times(rep)} {deleted}",
    )
    deleted.clear()
    rep, rep_fc = _fresh((0, 10, 20, 30))
    for kp, v in zip(rep_fc.keyframe_points, (1.0, 1.0, 1.0, 5.0)):
        kp.co.y = v  # 0..20 a flat run: 10 is its redundant interior
    rep_fc.update()
    rep.location.y = 3.0
    for f in (0, 10):
        rep.keyframe_insert(data_path="location", index=1, frame=f)  # static
    err = _try(btk.optimize_keys, [rep], on_delete=_on_delete)
    check(
        "optimize_keys reports the keys it drops and the curves it deletes (None)",
        err is None and sorted(deleted, key=str) == sorted([[10.0], None], key=str),
        f"{err} {key_times(rep)} {deleted}",
    )
    deleted.clear()
    rep, rep_fc = _fresh(tuple(range(21)))
    for kp in rep_fc.keyframe_points:
        kp.co.y = kp.co.x if kp.co.x <= 10 else 20 - kp.co.x  # a peak at 10
    rep_fc.update()
    err = _try(btk.reduce_to_extremes, [rep], on_delete=_on_delete)
    kept = key_times(rep)
    gone = [float(t) for t in range(21) if float(t) not in kept]
    check(
        "reduce_to_extremes reports the tweens it removes",
        err is None and gone and deleted == [gone],
        f"{err} {kept} {deleted}",
    )
    deleted.clear()
    rep, rep_fc = _fresh((1, 10, 20))
    rep_fc.keyframe_points[0].co.y = 1e9  # a corrupted value
    err = _try(btk.repair_corrupted_curves, [rep], on_delete=_on_delete)
    check(
        "repair_corrupted_curves reports the keys it deletes",
        err is None and key_times(rep) == [10.0, 20.0] and deleted == [[1.0]],
        f"{err} {key_times(rep)} {deleted}",
    )

    # intermediate keys: a = 60,70 -> sampled key on every frame between (61..69)
    added = btk.add_intermediate_keys(a)
    check(
        "add_intermediate_keys fills the span",
        added == 9 and len(key_times(a)) == 11,
        f"added={added} n={len(key_times(a))}",
    )
    removed = btk.remove_intermediate_keys(a)
    check(
        "remove_intermediate_keys keeps endpoints",
        removed == 9 and key_times(a) == [60.0, 70.0],
        f"{key_times(a)}",
    )

    # select_keys: range selects in-range, deselects the rest; None = all
    n = btk.select_keys(a, time=(65, 75))
    sel = [
        k.co.x
        for fc in btk.get_fcurves(a)
        for k in fc.keyframe_points
        if k.select_control_point
    ]
    check("select_keys range", n == 1 and sel == [70.0], f"n={n} sel={sel}")
    check("select_keys all", btk.select_keys(a) == 2)

    # select_keys: current-frame-relative string scopes (mirrors Maya's cmb041 time-scope list)
    frame_before = sc.frame_current

    def selected_times():
        return sorted(
            k.co.x
            for fc in btk.get_fcurves(a)
            for k in fc.keyframe_points
            if k.select_control_point
        )

    sc.frame_set(65)
    n = btk.select_keys(a, time="before")
    check(
        "select_keys before",
        n == 1 and selected_times() == [60.0],
        f"n={n} sel={selected_times()}",
    )
    n = btk.select_keys(a, time="after")
    check(
        "select_keys after",
        n == 1 and selected_times() == [70.0],
        f"n={n} sel={selected_times()}",
    )

    sc.frame_set(60)
    n = btk.select_keys(a, time="current")
    check(
        "select_keys current",
        n == 1 and selected_times() == [60.0],
        f"n={n} sel={selected_times()}",
    )
    n = btk.select_keys(a, time="before|current")
    check(
        "select_keys before|current",
        n == 1 and selected_times() == [60.0],
        f"n={n} sel={selected_times()}",
    )
    n = btk.select_keys(a, time="after|current")
    check(
        "select_keys after|current",
        n == 2 and selected_times() == [60.0, 70.0],
        f"n={n} sel={selected_times()}",
    )
    try:
        btk.select_keys(a, time="bogus")
        check("select_keys unknown scope raises", False)
    except ValueError:
        check("select_keys unknown scope raises", True)

    sc.frame_set(frame_before)

    # clear_key_selection: every key AND both handles, on every action -- a
    # data-block's too, which no object-level reader reaches (mirror of
    # mayatk's selectKey -clear); with nothing selected it is a plain no-op.
    cs_cam = bpy.data.cameras.new("ClearSelCam")
    cs_cam.keyframe_insert("lens", frame=1)
    cs_cam.lens = 70.0
    cs_cam.keyframe_insert("lens", frame=9)
    cs_curves = btk.get_fcurves([a]) + btk.get_fcurves([cs_cam])
    for fc in cs_curves:
        for k in fc.keyframe_points:
            k.select_control_point = True
            k.select_left_handle = k.select_right_handle = True

    def cs_flagged():
        return [
            (fc.data_path, k.co.x)
            for fc in cs_curves
            for k in fc.keyframe_points
            if k.select_control_point or k.select_left_handle or k.select_right_handle
        ]

    cs_before = cs_flagged()
    try:
        btk.AnimUtils.clear_key_selection()
        btk.AnimUtils.clear_key_selection()  # nothing selected: no raise
        cs_err = None
    except Exception as exc:
        cs_err = repr(exc)
    check(
        "clear_key_selection deselects every key and handle, data-block actions too",
        cs_err is None
        and {path for path, _x in cs_before} == {"location", "lens"}
        and not cs_flagged()
        and btk.get_selected_key_times() == {},
        f"{cs_err} before={cs_before} after={cs_flagged()}",
    )
    cs_act = cs_cam.animation_data.action if cs_cam.animation_data else None
    bpy.data.cameras.remove(cs_cam)
    if cs_act is not None:
        bpy.data.actions.remove(cs_act)

    # set_visibility_keys: keys hide_viewport/hide_render at the frame
    keyed = btk.set_visibility_keys(b, visible=False, frame=42)
    vis_curves = [
        fc
        for fc in btk.get_fcurves(b)
        if fc.data_path in ("hide_viewport", "hide_render")
    ]
    check(
        "set_visibility_keys keys both hide props",
        keyed == [b]
        and len(vis_curves) == 2
        and all(any(k.co.x == 42.0 for k in fc.keyframe_points) for fc in vis_curves)
        and b.hide_render,
        f"curves={[fc.data_path for fc in vis_curves]}",
    )

    action = btk.copy_keys(a, mode="action")
    btk.paste_keys(b, action)
    check(
        "copy/paste keys independent copy",
        key_times(b) == key_times(a)
        and b.animation_data.action is not a.animation_data.action,
    )

    cleared = btk.delete_keys([a, b])
    check("delete_keys clears both", len(cleared) == 2 and a.animation_data is None)

    # ---- optimize_keys ------------------------------------------------------
    reset()
    bpy.ops.mesh.primitive_cube_add()
    c = bpy.context.active_object
    for f in (1, 10, 20):  # static x = 5 (constant curve)
        c.location.x = 5.0
        c.keyframe_insert("location", index=0, frame=f)
    for f, v in ((1, 0.0), (10, 0.0), (20, 0.0), (30, 5.0)):  # flat hold then ramp on z
        c.location.z = v
        c.keyframe_insert("location", index=2, frame=f)
    stats = {}
    btk.optimize_keys(c, stats=stats)
    x_curves = [
        fc
        for fc in btk.get_fcurves(c)
        if fc.data_path == "location" and fc.array_index == 0
    ]
    check(
        "optimize_keys removes static curve (value preserved)",
        x_curves == [] and abs(c.location.x - 5.0) < 1e-6,
    )
    z = [
        fc
        for fc in btk.get_fcurves(c)
        if fc.data_path == "location" and fc.array_index == 2
    ][0]
    ztimes = sorted(k.co.x for k in z.keyframe_points)
    check(
        "optimize_keys removes interior flat key (keeps boundaries)",
        ztimes == [1.0, 20.0, 30.0],
        f"{ztimes}",
    )
    check(
        "optimize_keys stats reduced",
        stats["curves_after"] < stats["curves_before"]
        and stats["keys_after"] < stats["keys_before"],
        f"{stats}",
    )
    # An object whose every curve was static is no longer animated: the action its
    # last curve left empty goes with it, as a node's last static curve does in Maya
    # (a round trip of a real scene counted such objects as animated, one more per trip).
    reset()
    bpy.ops.mesh.primitive_cube_add()
    held = bpy.context.active_object
    for f in (1, 10, 20):
        held.location.y = 2.0
        held.keyframe_insert("location", index=1, frame=f)
    btk.optimize_keys(held)
    ad = held.animation_data
    check(
        "optimize_keys leaves no empty action on an object whose curves were all static",
        (ad is None or ad.action is None) and abs(held.location.y - 2.0) < 1e-6,
        f"action={getattr(getattr(ad, 'action', None), 'name', None)}",
    )
    # Two objects on one slot: the slot's curves go once, and neither stays animated.
    reset()
    bpy.ops.mesh.primitive_cube_add()
    first = bpy.context.active_object
    for f in (1, 10):
        first.location.x = 1.0
        first.keyframe_insert("location", index=0, frame=f)
    bpy.ops.mesh.primitive_cube_add()
    second = bpy.context.active_object
    second.animation_data_create()
    second.animation_data.action = first.animation_data.action
    second.animation_data.action_slot = first.animation_data.action_slot
    btk.optimize_keys([first, second])
    check(
        "optimize_keys releases every object of a slot it emptied",
        all(o.animation_data is None or o.animation_data.action is None for o in (first, second)),
    )
    import math

    # baked_only: what thins a bake leaves an author's keys as set, a held curve
    # and a flat run included; a bake (a key per frame, its still frames dropped
    # or not) is thinned in every pass, extremes too.
    reset()
    authored = bpy.data.objects.new("authored", None)
    baked = bpy.data.objects.new("baked", None)
    for _o in (authored, baked):
        bpy.context.scene.collection.objects.link(_o)
    for f, v in ((1, 0.0), (12, 0.0), (40, 0.0), (90, -6.5), (110, -3.0)):
        authored.location.z = v
        authored.keyframe_insert("location", index=2, frame=f)
    for f in (1, 30):
        authored.location.x = 2.0
        authored.keyframe_insert("location", index=0, frame=f)
    for f in range(1, 61):
        baked.location.x = math.sin(f * 0.1) * 3.0 if f < 40 or f > 50 else 0.5
        baked.keyframe_insert("location", index=0, frame=f)
        baked.location.y = 4.0
        baked.keyframe_insert("location", index=1, frame=f)
    before = {fc.array_index: len(fc.keyframe_points) for fc in btk.get_fcurves(authored)}
    stats = {}
    btk.optimize_keys([authored, baked], value_tolerance=-1, baked_only=True, stats=stats)
    after = {fc.array_index: len(fc.keyframe_points) for fc in btk.get_fcurves(authored)}
    baked_left = {fc.array_index: len(fc.keyframe_points) for fc in btk.get_fcurves(baked)}
    check(
        "optimize_keys baked_only: an author's keys stay as set, a bake is thinned",
        after == before == {0: 2, 2: 5}
        and 1 not in baked_left
        and 2 < baked_left.get(0, 0) < 60,
        f"authored {before} -> {after}; baked {baked_left}; {stats}",
    )

    # ---- simplify_curve -----------------------------------------------------
    reset()
    bpy.ops.mesh.primitive_cube_add()
    s = bpy.context.active_object
    for f in range(0, 21):  # straight ramps: every middle key is shape-neutral
        s.location.x = float(f)
        s.location.z = float(f)
        s.keyframe_insert("location", index=0, frame=f)
        s.keyframe_insert("location", index=2, frame=f)
    for fc in btk.get_fcurves(s):
        for k in fc.keyframe_points:
            k.interpolation = "LINEAR"

    def _fc(obj, index):
        return [
            fc
            for fc in btk.get_fcurves(obj)
            if fc.data_path == "location" and fc.array_index == index
        ][0]

    def _times(obj, index):
        return sorted(k.co.x for k in _fc(obj, index).keyframe_points)

    # an FCURVE argument is the attribute scope: the sibling channel is untouched
    btk.simplify_curve([_fc(s, 0)])
    check(
        "simplify_curve scopes to the fcurves it is given",
        _times(s, 0) == [0.0, 20.0] and len(_times(s, 2)) == 21,
        f"x={_times(s, 0)} z={len(_times(s, 2))}",
    )

    # time_range keeps the window's two ends and everything outside it
    btk.simplify_curve([_fc(s, 2)], time_range=(5, 12))
    check(
        "simplify_curve time_range keeps the window ends",
        _times(s, 2)
        == [0.0, 1.0, 2.0, 3.0, 4.0, 5.0] + [float(f) for f in range(12, 21)],
        f"{_times(s, 2)}",
    )

    # selected_only follows the Dope Sheet / Graph Editor key selection
    reset()
    bpy.ops.mesh.primitive_cube_add()
    t = bpy.context.active_object
    for f in range(0, 21):
        t.location.x = float(f)
        t.keyframe_insert("location", index=0, frame=f)
    tfc = _fc(t, 0)
    for k in tfc.keyframe_points:
        k.interpolation = "LINEAR"
        k.select_control_point = 5 <= k.co.x <= 12
    btk.simplify_curve([tfc], selected_only=True)
    check(
        "simplify_curve selected_only follows the key selection",
        _times(t, 0)
        == [0.0, 1.0, 2.0, 3.0, 4.0, 5.0] + [float(f) for f in range(12, 21)],
        f"{_times(t, 0)}",
    )

    # two disjoint selected runs keep FOUR ends -- measured against Maya's
    # keyReducer on the same ramp (3, 7, 13, 17 stand).
    reset()
    bpy.ops.mesh.primitive_cube_add()
    d = bpy.context.active_object
    for f in range(0, 21):
        d.location.x = float(f)
        d.keyframe_insert("location", index=0, frame=f)
    dfc = _fc(d, 0)
    for k in dfc.keyframe_points:
        k.interpolation = "LINEAR"
        k.select_control_point = 3 <= k.co.x <= 7 or 13 <= k.co.x <= 17
    btk.simplify_curve([dfc], selected_only=True)
    check(
        "simplify_curve keeps each selected RUN's ends",
        _times(d, 0)
        == [
            0.0,
            1.0,
            2.0,
            3.0,
            7.0,
            8.0,
            9.0,
            10.0,
            11.0,
            12.0,
            13.0,
            17.0,
            18.0,
            19.0,
            20.0,
        ],
        f"{_times(d, 0)}",
    )

    # ---- get_redundant_flat_keys --------------------------------------------
    # The pass that matters on hand-animated footage: a hold spelled with
    # CONSTANT interpolation, which the shape reducer above will not touch.
    reset()
    bpy.ops.mesh.primitive_cube_add()
    h = bpy.context.active_object
    for f in (0, 10, 20, 30, 40, 50):
        h.location.x = 1.0
        h.keyframe_insert("location", index=0, frame=f)
    hfc = _fc(h, 0)
    for k in hfc.keyframe_points:
        k.interpolation = "CONSTANT"
    btk.simplify_curve([hfc])
    check(
        "simplify_curve refuses a key reached by a step",
        len(_times(h, 0)) == 6,
        f"{_times(h, 0)}",
    )
    check(
        "get_redundant_flat_keys takes object names (an operation's arguments)",
        [t for _, t in btk.get_redundant_flat_keys([h.name], value_tolerance=1e-4)]
        == [[10.0, 20.0, 30.0, 40.0]],
    )
    btk.get_redundant_flat_keys([hfc], remove=True, value_tolerance=1e-4)
    check(
        "get_redundant_flat_keys strips a stepped hold's interiors",
        _times(h, 0) == [0.0, 50.0],
        f"{_times(h, 0)}",
    )

    reset()
    bpy.ops.mesh.primitive_cube_add()
    h2 = bpy.context.active_object
    for f in (0, 10, 20, 30, 40, 50):
        h2.location.x = 1.0
        h2.keyframe_insert("location", index=0, frame=f)
    btk.get_redundant_flat_keys(
        [_fc(h2, 0)], remove=True, time_range=(10, 30), value_tolerance=1e-4
    )
    # Every in-scope interior goes, the window's own edges included: a key
    # whose neighbors hold the same value is redundant WHEREVER it sits, and
    # removing it cannot move the curve.  Only the run's true boundaries --
    # here 0 and 50, which are outside the window -- have to stand.
    check(
        "get_redundant_flat_keys honours a time window",
        _times(h2, 0) == [0.0, 40.0, 50.0],
        f"{_times(h2, 0)}",
    )

    reset()
    bpy.ops.mesh.primitive_cube_add()
    h3 = bpy.context.active_object
    for f in (0, 10, 20, 30, 40, 50):
        h3.location.x = 1.0
        h3.keyframe_insert("location", index=0, frame=f)
    h3fc = _fc(h3, 0)
    for k in h3fc.keyframe_points:
        k.select_control_point = 20 <= k.co.x <= 40
    btk.get_redundant_flat_keys(
        [h3fc], remove=True, selected_only=True, value_tolerance=1e-4
    )
    check(
        "get_redundant_flat_keys honours the key selection",
        _times(h3, 0) == [0.0, 10.0, 50.0],
        f"{_times(h3, 0)}",
    )

    # A STAIRCASE is not a ramp: evenly spaced stepped keys read as collinear,
    # and simplifying them into a ramp would move every frame between them.
    reset()
    bpy.ops.mesh.primitive_cube_add()
    st = bpy.context.active_object
    for f, v in ((0, 0.0), (10, 5.0), (20, 10.0), (30, 15.0)):
        st.location.x = v
        st.keyframe_insert("location", index=0, frame=f)
    stfc = _fc(st, 0)
    for k in stfc.keyframe_points:
        k.interpolation = "CONSTANT"
    mid_before = stfc.evaluate(15.0)
    btk.simplify_curve([stfc])
    check(
        "simplify_curve keeps a stepped staircase",
        _times(st, 0) == [0.0, 10.0, 20.0, 30.0]
        and abs(stfc.evaluate(15.0) - mid_before) < 1e-6,
        f"{_times(st, 0)} mid={stfc.evaluate(15.0)}",
    )

    # ---- remove_intermediate_keys, scoped by fcurve --------------------------
    reset()
    bpy.ops.mesh.primitive_cube_add()
    r = bpy.context.active_object
    for f in range(0, 21):
        r.location.x = float(f)
        r.location.z = float(f)
        r.keyframe_insert("location", index=0, frame=f)
        r.keyframe_insert("location", index=2, frame=f)
    btk.remove_intermediate_keys([_fc(r, 0)])
    check(
        "remove_intermediate_keys narrows to the fcurves it is given",
        _times(r, 0) == [0.0, 20.0] and len(_times(r, 2)) == 21,
        f"x={_times(r, 0)} z={len(_times(r, 2))}",
    )
    btk.remove_intermediate_keys([r])
    check(
        "remove_intermediate_keys unscoped still strips every channel",
        _times(r, 0) == [0.0, 20.0] and _times(r, 2) == [0.0, 20.0],
        f"x={_times(r, 0)} z={_times(r, 2)}",
    )

    # ---- optimize_keys extremes mode (value_tolerance=-1) --------------------
    reset()
    import math

    bpy.ops.mesh.primitive_cube_add()
    u = bpy.context.active_object
    baked = {}
    for f in range(0, 201):  # 3 sine waves, a hold, a ramp -- per-frame bake
        if f <= 120:
            v = 10.0 * math.sin(f * (2 * math.pi / 40.0))
        elif f <= 160:
            v = 0.0
        else:
            v = 10.0 * (f - 160) / 40.0
        u.location.y = v
        u.keyframe_insert("location", index=1, frame=f)
        u.rotation_euler.x = math.radians(v * 9.0)
        u.keyframe_insert("rotation_euler", index=0, frame=f)
        baked[f] = v
    # A stepped visibility track must survive the flat pass, not the extremes.
    for f, vis in enumerate((0, 0, 0, 1, 1, 1, 0, 0, 0, 1)):
        u.hide_viewport = bool(vis)
        u.keyframe_insert("hide_viewport", frame=f)
    vis_fc = [fc for fc in btk.get_fcurves(u) if fc.data_path == "hide_viewport"][0]
    for k in vis_fc.keyframe_points:
        k.interpolation = "CONSTANT"
    stats = {}
    btk.optimize_keys(u, value_tolerance=-1, simplify_keys=True, stats=stats)
    expected = [0.0, 10.0, 30.0, 50.0, 70.0, 90.0, 110.0, 120.0, 160.0, 200.0]
    loc = [fc for fc in btk.get_fcurves(u) if fc.data_path == "location"][0]
    rot = [fc for fc in btk.get_fcurves(u) if fc.data_path == "rotation_euler"][0]
    loc_keys = [k.co.x for k in loc.keyframe_points]
    rot_keys = [k.co.x for k in rot.keyframe_points]
    # Every extremum and hold boundary survives; the residual refinement adds
    # at most a handful beside them (a sine needs ~2% -> the 1% bound).
    check(
        "extremes keeps endpoints, extrema and hold boundaries",
        set(expected) <= set(loc_keys)
        and set(expected) <= set(rot_keys)
        and len(loc_keys) <= 2 * len(expected)
        and len(rot_keys) <= 2 * len(expected),
        f"{loc_keys}",
    )
    by_frame = {k.co.x: k for k in loc.keyframe_points}
    hold_key = by_frame[120.0]
    check(
        "extremes hold faces are flat and broken",
        hold_key.handle_right_type == "FREE"
        and abs(hold_key.handle_right.y - hold_key.co.y) < 1e-9
        and by_frame[30.0].handle_left_type == "ALIGNED",
    )
    worst = max(abs(loc.evaluate(f) - v) for f, v in baked.items())
    hold = max(abs(loc.evaluate(f)) for f in range(120, 161))
    worst_rot = max(
        abs(math.degrees(rot.evaluate(f)) - v * 9.0) for f, v in baked.items()
    )
    # The refinement bound: 1% of each curve's own peak-to-peak span
    # (location spans 20, rotation 180 degrees).
    check(
        "extremes traces the bake within 1% of its span",
        worst <= 0.2 + 1e-6 and hold < 1e-6 and worst_rot <= 1.8 + 1e-6,
        f"{worst} {hold} {worst_rot}",
    )
    check(
        "extremes leaves the stepped curve to the flat pass",
        all(k.interpolation == "CONSTANT" for k in vis_fc.keyframe_points)
        and len(vis_fc.keyframe_points) < 10
        and [bool(vis_fc.evaluate(f)) for f in range(10)]
        == [False, False, False, True, True, True, False, False, False, True],
    )
    check(
        "extremes stats",
        stats["reduced"] == 2
        and stats["reduce_keys_removed"] == 2 * 201 - len(loc_keys) - len(rot_keys)
        and stats["reduce_max_error"] <= 1.8 + 1e-6
        and stats["keys_after"] < stats["keys_before"],
        f"{stats}",
    )

    # A curve an author keyed is no bake: what it plays between its keys is in the
    # handles, so refitting it from the keys alone would move it. One eased move in
    # a bake is sampled as it plays, and the rest still reduces.
    reset()
    bpy.ops.mesh.primitive_cube_add()
    au = bpy.context.active_object
    for f, v in ((0, 0.0), (40, 8.0), (50, 8.0), (90, 0.0)):
        au.location.x = v
        au.keyframe_insert("location", index=0, frame=f)
    for f in range(0, 101):
        au.location.y = 3.0 * math.sin(f / 10.0)
        au.keyframe_insert("location", index=1, frame=f)
    au.location.y = 9.0
    au.keyframe_insert("location", index=1, frame=130)
    curves = [_fc(au, 0), _fc(au, 1)]
    for fc in curves:
        for k in fc.keyframe_points:
            k.interpolation = "BEZIER"
            k.handle_left_type = k.handle_right_type = "AUTO_CLAMPED"
        fc.update()
    played = [[fc.evaluate(f) for f in range(131)] for fc in curves]
    btk.optimize_keys([au], value_tolerance=-1, max_error=1e-3)
    off = [max(abs(fc.evaluate(f) - v) for f, v in enumerate(was)) for fc, was in zip((_fc(au, 0), _fc(au, 1)), played)]
    check(
        "extremes leaves an authored curve as it plays",
        off[0] < 1e-6 and _times(au, 0) == [0.0, 40.0, 50.0, 90.0],
        f"{off} {_times(au, 0)}",
    )
    check(
        "extremes reduces a bake that holds an eased move, within its bound",
        off[1] <= 1e-3 + 1e-6 and len(_times(au, 1)) < 60,
        f"{off} {len(_times(au, 1))}",
    )

    # ---- flat-key pass: unscoped and scoped remove the same keys ----
    # Unscoped, the pass reads a curve once and rebuilds it once, because a
    # remove() per key shifts the rest of the curve (quadratic on a per-frame
    # bake). A drift run -- every step inside the tolerance, the run as a whole
    # not -- is no hold and keeps its keys: judged against its two neighbors alone, a
    # key went where another had already gone, and one could end 1.8 tolerances off.
    reset()
    bpy.ops.mesh.primitive_cube_add()
    fl = bpy.context.active_object
    drift = [0.0, 0.0, 0.6, 1.2, 1.8, 5.0, 5.0, 5.0, 9.0]
    for index in (0, 1):
        for i, v in enumerate(drift):
            fl.location[index] = v
            fl.keyframe_insert("location", index=index, frame=i * 10)
    bulk_fc, scoped_fc = _fc(fl, 0), _fc(fl, 1)
    for fc in (bulk_fc, scoped_fc):
        # Per-key data the rebuild has to carry over for the survivors.
        fc.keyframe_points[4].interpolation = "BACK"
        fc.keyframe_points[4].easing = "EASE_OUT"
        fc.keyframe_points[5].handle_left_type = "VECTOR"
        fc.keyframe_points[5].handle_right_type = "VECTOR"
        fc.update()
    btk.optimize_keys(
        [fl], value_tolerance=0.7, remove_static_curves=False, remove_flat_keys=True
    )
    btk.get_redundant_flat_keys(
        [scoped_fc], remove=True, value_tolerance=0.7, time_range=(-1e9, 1e9)
    )

    def _key_state(fc):
        return [
            (
                round(k.co.x, 6),
                round(k.co.y, 6),
                k.interpolation,
                k.easing,
                k.handle_left_type,
                k.handle_right_type,
                tuple(round(c, 6) for c in k.handle_left),
                tuple(round(c, 6) for c in k.handle_right),
            )
            for k in fc.keyframe_points
        ]

    check(
        "flat-key pass, scoped or not, keeps a drift run and drops the hold's inner key",
        [s[0] for s in _key_state(bulk_fc)] == [0.0, 10.0, 20.0, 30.0, 40.0, 50.0, 70.0, 80.0]
        and _key_state(bulk_fc) == _key_state(scoped_fc),
        f"bulk={_key_state(bulk_fc)} scoped={_key_state(scoped_fc)}",
    )

    # ---- extremes with an absolute bound (optimize_keys max_error) -------------
    # A converted scene's curves mix magnitudes: 1% of a large curve's amplitude is
    # visible, 1% of a tiny one keeps needless keys. An absolute max_error bounds
    # every curve alike, and the reported deviation must be what Blender plays --
    # the reduction measures it from its own Hermite fit, not per-sample evaluate().
    reset()
    bpy.context.scene.unit_settings.scale_length = 0.01  # a hold's tolerance is in centimeters
    bpy.ops.mesh.primitive_cube_add()
    ab = bpy.context.active_object
    wave = {}
    for f in range(0, 241):
        big = 25.0 * math.sin(f * (2 * math.pi / 60.0))
        small = 0.02 * math.sin(f * (2 * math.pi / 45.0)) + 0.01 * math.sin(f * 0.37)
        ab.location.x, ab.location.z = big, small
        ab.keyframe_insert("location", index=0, frame=f)
        ab.keyframe_insert("location", index=2, frame=f)
        wave[f] = (big, small)
    ab_stats = {}
    btk.optimize_keys(ab, value_tolerance=-1, max_error=1e-3, stats=ab_stats)
    ab_big, ab_small = _fc(ab, 0), _fc(ab, 2)
    ab_worst = max(
        max(abs(ab_big.evaluate(f) - big), abs(ab_small.evaluate(f) - small))
        for f, (big, small) in wave.items()
    )
    check(
        "optimize_keys max_error bounds every curve absolutely, whatever its amplitude",
        ab_worst <= 1e-3 + 1e-9
        and len(ab_big.keyframe_points) < 241
        and len(ab_small.keyframe_points) < 241,
        f"worst={ab_worst} keys={len(ab_big.keyframe_points)}/{len(ab_small.keyframe_points)}",
    )
    check(
        "reduce_max_error is the deviation Blender evaluates",
        abs(ab_stats.get("reduce_max_error", -1.0) - ab_worst) < 1e-6,
        f"reported={ab_stats.get('reduce_max_error')} evaluated={ab_worst}",
    )

    # ---- tie_keyframes ------------------------------------------------------
    reset()
    sc = bpy.context.scene
    sc.frame_start, sc.frame_end = 1, 30
    bpy.ops.mesh.primitive_cube_add()
    d = bpy.context.active_object
    for f in (5, 15):
        d.location.x = float(f)
        d.keyframe_insert("location", index=0, frame=f)
    changed = btk.tie_keyframes(d)
    times = sorted(k.co.x for fc in btk.get_fcurves(d) for k in fc.keyframe_points)
    check(
        "tie_keyframes adds range bookends",
        changed == 2 and times == [1.0, 5.0, 15.0, 30.0],
        f"{times}",
    )
    changed2 = btk.tie_keyframes(d, untie=True)
    times2 = sorted(k.co.x for fc in btk.get_fcurves(d) for k in fc.keyframe_points)
    check(
        "tie_keyframes untie removes only the bookends",
        changed2 == 2 and times2 == [5.0, 15.0],
        f"{times2}",
    )

    # ---- get_animation_info / formatter ------------------------------------
    recs = btk.get_animation_info([d])
    check(
        "get_animation_info record shape",
        len(recs) == 1
        and recs[0]["name"] == d.name
        and recs[0]["keys"] == 2
        and recs[0]["start"] == 5.0
        and recs[0]["end"] == 15.0,
        f"{recs}",
    )
    html = btk.format_animation_info_html(recs)
    check(
        "format_animation_info_html builds a table",
        "<table" in html and d.name in html and "Keys" in html,
    )
    check("get_animation_info empty scope -> []", btk.get_animation_info([]) == [])
    check(
        "format_animation_info_html empty -> ''",
        btk.format_animation_info_html([]) == "",
    )

    # ---- bake_keys (native nla.bake; resolves a constraint) -----------------
    reset()
    sc = bpy.context.scene
    sc.frame_start, sc.frame_end = 1, 20
    bpy.ops.mesh.primitive_cube_add()
    target = bpy.context.active_object
    target.name = "Target"
    for f in (1, 20):
        target.location.x = float(f) * 2
        target.keyframe_insert("location", index=0, frame=f)
    bpy.ops.mesh.primitive_cube_add(location=(0, 5, 0))
    follower = bpy.context.active_object
    follower.name = "Follower"
    con = follower.constraints.new("COPY_LOCATION")
    con.target = target
    try:
        baked = btk.bake_keys([follower], clear_constraints=True)
        followed = bool(follower.animation_data and follower.animation_data.action)
        check(
            "bake_keys bakes the constrained follower + clears the constraint",
            baked == [follower] and followed and len(follower.constraints) == 0,
        )
    except RuntimeError as e:  # nla.bake context wall under --background (live-only)
        check(
            "bake_keys (context-limited headless)", "context" in str(e).lower(), repr(e)
        )

    # ---- bake_blend_shapes (sample a DRIVEN shape-key value -> keyframes) ----
    reset()
    sc = bpy.context.scene
    sc.frame_start, sc.frame_end = 1, 10
    bpy.ops.mesh.primitive_cube_add()
    shp = bpy.context.active_object
    shp.name = "ShapeMesh"
    shp.shape_key_add(name="Basis")
    kb = shp.shape_key_add(name="Key1")
    # drive Key1.value from the scene's current frame so its value changes per frame (and is NOT
    # a plain fcurve -> nla.bake/keyframes wouldn't capture it without bake_blend_shapes)
    drv = kb.driver_add("value").driver
    drv.type = "SCRIPTED"
    drv.expression = "frame / 10.0"
    var = drv.variables.new()
    var.name = "frame"
    var.type = "SINGLE_PROP"
    var.targets[0].id_type = "SCENE"
    var.targets[0].id = sc
    var.targets[0].data_path = "frame_current"
    # A raise mid-walk left the scene on the frame it was sampling: the walk set the frame
    # back only when it ended.
    sc.frame_set(4)
    _own = btk.CoreUtils.__dict__.get("_evaluated_depsgraph")
    _real = btk.CoreUtils._evaluated_depsgraph
    _seen = []

    def _depsgraph_then_fail(*a, **k):
        _seen.append(sc.frame_current)
        if sc.frame_current == 3:  # the walk runs 1..10 from 4: 3 is mid-walk
            raise RuntimeError("mid-walk")
        return _real(*a, **k)

    btk.CoreUtils._evaluated_depsgraph = staticmethod(_depsgraph_then_fail)
    try:
        btk.bake_blend_shapes([shp], frame_range=(1, 10), step=1)
        _raised = False
    except RuntimeError:
        _raised = True
    finally:
        if _own is None:
            del btk.CoreUtils._evaluated_depsgraph
        else:
            btk.CoreUtils._evaluated_depsgraph = _own
    check(
        "bake_blend_shapes: a raise mid-walk puts the frame back",
        _raised and sc.frame_current == 4,
        f"raised {_raised}, frame {sc.frame_current}, walked {_seen}",
    )
    # Esc, in the scope a panel's slot arms, stops the walk at its next frame,
    # before a driver goes or a key is written.
    _scope = ptk.CancelScope("bake")
    _scope.cancel("esc")
    _stopped = False
    with _scope.activate():
        try:
            btk.bake_blend_shapes([shp], frame_range=(1, 10), step=1)
        except ptk.OperationCancelled:
            _stopped = True
    _sk = shp.data.shape_keys
    check(
        "bake_blend_shapes: Esc stops the walk, nothing written, frame put back",
        _stopped
        and sc.frame_current == 4
        and bool(_sk.animation_data and _sk.animation_data.drivers),
        f"stopped {_stopped}, frame {sc.frame_current}",
    )
    baked = btk.bake_blend_shapes([shp], frame_range=(1, 10), step=1)
    sk = shp.data.shape_keys
    has_drivers = bool(sk.animation_data and sk.animation_data.drivers)
    has_action = bool(sk.animation_data and sk.animation_data.action)
    check(
        "bake_blend_shapes baked the driven mesh",
        baked == [shp],
        f"{[o.name for o in baked]}",
    )
    check("bake_blend_shapes removed the driver", not has_drivers)
    check("bake_blend_shapes created a baked action", has_action)

    # the baked keys must follow the driver (frame/10): frame 5 -> ~0.5, frame 10 -> ~1.0.
    # Read the EVALUATED value (slot-aware, version-agnostic — no reliance on action.fcurves).
    def _eval_key1(frame):
        sc.frame_set(frame)
        dg = bpy.context.evaluated_depsgraph_get()
        return shp.evaluated_get(dg).data.shape_keys.key_blocks["Key1"].value

    v5, v10 = _eval_key1(5), _eval_key1(10)
    check(
        "bake_blend_shapes captured driver values (f5~0.5, f10~1.0)",
        abs(v5 - 0.5) < 0.05 and abs(v10 - 1.0) < 0.05,
        f"v5={v5:.3f} v10={v10:.3f}",
    )

    # no driven/animated shape keys -> no-op (empty)
    reset()
    bpy.ops.mesh.primitive_cube_add()
    plain = bpy.context.active_object
    check("bake_blend_shapes no shape keys -> []", btk.bake_blend_shapes([plain]) == [])

    # ---- core recent files --------------------------------------------------
    files = btk.get_recent_files()
    check("get_recent_files returns list", isinstance(files, list))
    autosaves = btk.get_recent_autosave(filter_time=24)
    check(
        "get_recent_autosave (path, stamp) pairs",
        isinstance(autosaves, list) and all(len(t) == 2 for t in autosaves),
    )

    # ---- the scene audit (budgeted, sectioned) ------------------------------
    reset()
    # one small cube (under budget) + one dense ico sphere (~80k tris: over the Generic 20k).
    bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=6)  # ~80k tris
    big = bpy.context.active_object
    bpy.ops.mesh.primitive_cube_add(location=(5, 0, 0))
    rep = btk.SceneAnalyzer.format_audit_html(
        scope="all", adaptive=False, sections=("summary", "pareto", "offenders", "assumptions")
    )
    check(
        "scene audit returns the header + only the requested sections",
        list(rep) == ["_header", "summary", "pareto", "offenders", "assumptions"],
        f"{list(rep)}",
    )
    check("scene audit header names the Generic profile", "Generic" in rep["_header"])
    check("scene audit pareto lists the dense mesh", big.name in rep["pareto"])
    rep_a = btk.SceneAnalyzer.format_audit_html(scope="all", adaptive=True, sections=("summary",))
    check("scene audit adaptive profile labelled", "Adaptive" in rep_a["_header"])
    # textures + pipeline: a map the dense mesh's material reads, missing on disk
    img = bpy.data.images.new("Tex4K", width=4096, height=4096)
    img.source = "FILE"
    img.filepath = "//missing_tex_4k_Base_Color.png"
    tex_mat = bpy.data.materials.new("TexMat")
    btk.MatUtils.get_node_tree(tex_mat, create=True)
    tex_node = tex_mat.node_tree.nodes.new("ShaderNodeTexImage")
    tex_node.image = img
    bsdf = next(n for n in tex_mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    tex_mat.node_tree.links.new(tex_node.outputs["Color"], bsdf.inputs["Base Color"])
    big.data.materials.append(tex_mat)
    rep_t = btk.SceneAnalyzer.format_audit_html(scope="all", sections=("textures", "pipeline"))
    check("scene audit textures section present", "Textures" in rep_t["textures"])
    check(
        "scene audit pipeline flags missing texture",
        "missing_tex_4k_Base_Color" in rep_t["pipeline"],
        rep_t["pipeline"][:300],
    )

    orphan_me = bpy.data.meshes.new("OrphanMesh")  # 0 users -> purged
    keep_me = bpy.data.meshes.new("KeepMesh")
    keep_me.use_fake_user = True  # survives
    # Scene Cleanup runs Blender's own purge (the hand-rolled cleanup_scene retired).
    removed = btk.CoreUtils.purge_unused_data()
    mesh_names = [m.name for m in bpy.data.meshes]
    check(
        "purge_unused_data purges orphans, keeps fake-user + in-use",
        "OrphanMesh" not in mesh_names
        and "KeepMesh" in mesh_names
        and big.data.name in mesh_names
        and removed >= 1,
        f"{removed}",
    )
    try:
        btk.CoreUtils.cleanup_scene
        retired = False
    except AttributeError:
        retired = True
    try:
        btk.cleanup_scene
        moved = False
    except AttributeError as e:  # MovedNameError names the one purge
        moved = "purge_unused_data" in str(e)
    check("cleanup_scene is retired for purge_unused_data", retired and moved)

    # ---- fix_color_spaces ---------------------------------------------------
    def _mk_img(name, filepath, space):
        im = bpy.data.images.new(name, 4, 4)
        im.source = "FILE"
        im.filepath = filepath
        im.colorspace_settings.name = space
        return im

    # Data maps default-wrong as sRGB; a correct color map; an unrecognized name.
    nrm = _mk_img("nrm", "//tex/rock_Normal.png", "sRGB")
    rgh = _mk_img("rgh", "//tex/rock_Roughness.png", "sRGB")
    alb = _mk_img("alb", "//tex/rock_BaseColor.png", "sRGB")
    unknown = _mk_img("unknown", "//tex/randomthing.png", "sRGB")

    changed = btk.fix_color_spaces(images=[nrm, rgh, alb, unknown])
    check(
        "fix_color_spaces sets data maps -> Non-Color",
        nrm.colorspace_settings.name == "Non-Color"
        and rgh.colorspace_settings.name == "Non-Color",
        f"{changed}",
    )
    check(
        "fix_color_spaces leaves correct color map",
        alb.colorspace_settings.name == "sRGB",
    )
    check(
        "fix_color_spaces reports only genuine changes",
        set(changed) == {nrm.name, rgh.name},
        f"{set(changed)}",
    )
    check(
        "fix_color_spaces ignores unrecognized map",
        unknown.colorspace_settings.name == "sRGB" and unknown.name not in changed,
    )

    # dry_run reports but doesn't write
    nrm2 = _mk_img("nrm2", "//tex/wall_Normal.png", "sRGB")
    dr = btk.fix_color_spaces(images=[nrm2], dry_run=True)
    check(
        "fix_color_spaces dry_run reports without writing",
        nrm2.name in dr and nrm2.colorspace_settings.name == "sRGB",
    )

    # a color map wrongly tagged Non-Color is corrected back to sRGB
    alb2 = _mk_img("alb2", "//tex/wall_Albedo.png", "Non-Color")
    btk.fix_color_spaces(images=[alb2])
    check(
        "fix_color_spaces corrects color map -> sRGB",
        alb2.colorspace_settings.name == "sRGB",
    )

    # scan-all path (images=None) covers every FILE image
    nrm3 = _mk_img("nrm3", "//tex/floor_Normal.png", "sRGB")
    allchanged = btk.fix_color_spaces()
    check(
        "fix_color_spaces scan-all path fixes new data map",
        nrm3.colorspace_settings.name == "Non-Color" and nrm3.name in allchanged,
        f"{allchanged}",
    )

    # ---- configure_render_output (rendering playblast format engine) --------
    sc = bpy.context.scene
    btk.configure_render_output(sc, file_format="PNG")
    check("configure_render_output PNG", sc.render.image_settings.file_format == "PNG")
    btk.configure_render_output(
        sc, file_format="FFMPEG", container="MPEG4", codec="H264", quality=90
    )
    check(
        "configure_render_output FFMPEG MP4/H264 + quality->CRF",
        sc.render.image_settings.file_format == "FFMPEG"
        and sc.render.ffmpeg.format == "MPEG4"
        and sc.render.ffmpeg.codec == "H264"
        and sc.render.image_settings.quality == 90
        and sc.render.ffmpeg.constant_rate_factor == "HIGH",
        f"crf={sc.render.ffmpeg.constant_rate_factor}",
    )
    btk.configure_render_output(sc, file_format="JPEG", quality=50)
    check(
        "configure_render_output JPEG + quality",
        sc.render.image_settings.file_format == "JPEG"
        and sc.render.image_settings.quality == 50,
    )

    # get_key_curves reads what Blender evaluates (mirror of mayatk's test):
    # KeyCurve.evaluate against fcurve.evaluate inside the keys, across every
    # interpolation and handle type, and out past both ends.
    def kc_curve(name, interps, handle_types=("AUTO_CLAMPED", "AUTO_CLAMPED")):
        bpy.ops.mesh.primitive_cube_add()
        ob = bpy.context.active_object
        ob.name = name
        for f, v in ((0, 0.0), (8, 6.0), (15, -2.0), (24, 3.0)):
            ob.location.x = v
            ob.keyframe_insert(data_path="location", index=0, frame=f)
        fc = btk.get_fcurves([ob])[0]
        for kp, interp in zip(fc.keyframe_points, interps):
            kp.interpolation = interp
            kp.handle_left_type, kp.handle_right_type = handle_types
        fc.update()
        return fc

    def kc_worst(fc, lo=-30.0, hi=60.0, step=0.37):
        curve = btk.AnimUtils.get_key_curves([fc])[0]
        worst, t = 0.0, lo
        while t <= hi:
            worst = max(worst, abs(curve.evaluate(t) - fc.evaluate(t)))
            t += step
        return worst, curve

    kc_cases = {
        "bezier/auto-clamped": (("BEZIER",) * 4, ("AUTO_CLAMPED",) * 2),
        "bezier/auto": (("BEZIER",) * 4, ("AUTO",) * 2),
        "bezier/vector": (("BEZIER",) * 4, ("VECTOR",) * 2),
        "mixed linear/constant/bezier": (
            ("LINEAR", "CONSTANT", "BEZIER", "BEZIER"),
            ("AUTO_CLAMPED",) * 2,
        ),
    }
    kc_errors = {}
    for kc_name, (kc_interps, kc_types) in kc_cases.items():
        kc_errors[kc_name] = round(
            kc_worst(kc_curve(kc_name, kc_interps, kc_types))[0], 6
        )
    check(
        "get_key_curves: KeyCurve.evaluate == fcurve.evaluate for every span type",
        all(e < 1e-4 for e in kc_errors.values()),
        kc_errors,
    )

    kc_free = kc_curve("kcFree", ("BEZIER",) * 4, ("FREE", "FREE"))
    kc_free.keyframe_points[1].handle_right = (14.0, 12.0)  # overreaching handle
    kc_free.keyframe_points[2].handle_left = (9.0, -9.0)
    kc_free.update()
    kc_free_err, kc_free_curve = kc_worst(kc_free, 0, 24, 0.25)
    check(
        "get_key_curves: FREE, overreaching handles evaluate as Blender corrects them",
        kc_free_err < 1e-4 and kc_free_curve.keys[1].broken,
        f"err={kc_free_err}",
    )

    kc_eased = kc_curve("kcEased", ("SINE",) * 4)
    kc_eased_err, kc_eased_curve = kc_worst(kc_eased, 0, 24, 0.25)
    check(
        "get_key_curves: an eased span is drawn through samples of the curve",
        kc_eased_err < 0.05 and kc_eased_curve.keys[0].samples,
        f"err={kc_eased_err}",
    )

    # ...as many as its shape needs, however long it is: a bounce has four arcs, an
    # elastic one swings every few frames at first and dies away.
    kc_worst_ease, kc_most = {}, 0
    for kc_ease in ("BOUNCE", "ELASTIC", "EXPO", "BACK", "SINE"):
        for kc_easing in ("EASE_IN", "EASE_OUT"):
            kc_long = kc_curve("kcLong", ("LINEAR",) * 4)
            for kp, (f, v) in zip(kc_long.keyframe_points, ((1, 0), (901, 100), (951, 100), (1000, -100))):
                kp.co_ui = (f, v)
                kp.interpolation, kp.easing = kc_ease, kc_easing
            kc_long.update()
            kc_off, kc_long_curve = kc_worst(kc_long, 0, 1001, 0.21)
            kc_worst_ease[kc_ease, kc_easing] = round(kc_off, 3)
            kc_most = max(kc_most, *(len(k.samples or ()) for k in kc_long_curve.keys))
    check(
        "get_key_curves: a long eased span is as close, within a fifth of a percent of its height",
        max(kc_worst_ease.values()) <= 0.4,
        kc_worst_ease,
    )
    check("get_key_curves: and is no key a frame", kc_most < 6000, f"{kc_most} samples")

    kc_inf = {}
    for kc_mode in ("CONSTANT", "LINEAR"):
        kc_fc = kc_curve(f"kcExt{kc_mode}", ("BEZIER",) * 4)
        kc_fc.extrapolation = kc_mode
        kc_inf[kc_mode] = round(kc_worst(kc_fc)[0], 6)
    for kc_mode in ("REPEAT", "REPEAT_OFFSET", "MIRROR"):
        kc_fc = kc_curve(f"kcCyc{kc_mode}", ("BEZIER",) * 4)
        kc_mod = kc_fc.modifiers.new("CYCLES")
        kc_mod.mode_before = kc_mod.mode_after = kc_mode
        kc_err, kc_c = kc_worst(kc_fc)
        kc_inf[kc_mode] = (round(kc_err, 6), kc_c.post_infinity)
    kc_fc = kc_curve("kcExtEased", ("SINE",) * 4, ("FREE", "FREE"))
    kc_fc.extrapolation = "LINEAR"
    kc_fc.keyframe_points[-1].handle_right = (30.0, 9.0)
    kc_fc.keyframe_points[0].handle_left = (-4.0, 2.0)
    kc_fc.update()
    kc_inf["eased"] = max(kc_worst(kc_fc, -30.0, 0.0)[0], kc_worst(kc_fc, 24.0, 60.0)[0])
    check(
        "get_key_curves: extrapolation and Cycles modes evaluate past both ends",
        all((v if isinstance(v, float) else v[0]) < 1e-4 for v in kc_inf.values())
        and kc_inf["REPEAT_OFFSET"][1] == "cycle_offset"
        and kc_inf["MIRROR"][1] == "oscillate",
        kc_inf,
    )

    # set_key_curves writes what get_key_curves reads: a curve another host
    # keyed (Maya's: slopes at the thirds, or weighted handles; steps, lines,
    # broken tangents) plays the same once it is an fcurve's keys.
    def kc_maya(weighted, pre="constant", post="constant"):
        CK = ptk.CurveKey
        keys = [
            CK(1.0, 0.0, (-1.0, 0.0), (1.0, 0.0)),
            CK(12.0, 0.0, (-1.0, 0.0), (1.0, 0.0), interpolation="step"),
            CK(90.0, -6.5, (-6.0, 1.5), (9.0, -4.0), broken=True),
            CK(110.0, -3.0, (-1.0, 0.25), (1.0, 0.25), interpolation="linear"),
            CK(118.0, 2.0, (-2.0, 0.0), (2.0, 0.0)),
        ]
        return ptk.KeyCurve(keys, weighted=weighted, pre_infinity=pre, post_infinity=post)

    def kc_blank(name):
        ob = bpy.data.objects.new(name, None)
        bpy.context.scene.collection.objects.link(ob)
        ob.keyframe_insert("location", index=0, frame=1)
        return btk.get_fcurves([ob])[0]

    kc_written = {}
    for kc_name, kc_src in (
        ("unweighted", kc_maya(False)),
        ("weighted", kc_maya(True)),
        ("linear ends", kc_maya(False, "linear", "linear")),
        ("cycled", kc_maya(True, "cycle", "oscillate")),
    ):
        kc_fc = kc_blank("kcSet_" + kc_name.replace(" ", "_"))
        kc_left = btk.AnimUtils.set_key_curves({kc_fc: kc_src})
        kc_worst_at, t = 0.0, -40.0
        while t <= 200.0:
            kc_worst_at = max(kc_worst_at, abs(kc_src.evaluate(t) - kc_fc.evaluate(t)))
            t += 0.37
        kc_written[kc_name] = (
            kc_left,
            len(kc_fc.keyframe_points),
            round(kc_worst_at, 6),
            [kp.interpolation[0] for kp in kc_fc.keyframe_points],
        )
    check(
        "set_key_curves: a curve another host keyed plays the same as an fcurve",
        all(
            left == [] and n == 5 and err < 1e-4 and modes == ["B", "C", "B", "L", "B"]
            for left, n, err, modes in kc_written.values()
        ),
        kc_written,
    )
    kc_round = kc_curve("kcRound", ("BEZIER", "CONSTANT", "LINEAR", "BEZIER"), ("FREE", "FREE"))
    kc_fc = kc_blank("kcRoundTrip")
    btk.AnimUtils.set_key_curves({kc_fc: btk.AnimUtils.get_key_curves([kc_round])[0]})
    check(
        "set_key_curves: what get_key_curves read writes back as it was",
        max(abs(kc_round.evaluate(t / 4.0) - kc_fc.evaluate(t / 4.0)) for t in range(-40, 120)) < 1e-6,
    )
    # What Blender's keys do not say alone: one end that holds beside one that goes on along
    # a line, a step to the next key's value. Each plays, and reads back as it was.
    # Bug, fixed 2026-12-24: either lost all it does past its ends.
    def kc_ends(interps, pre, post):
        CK = ptk.CurveKey
        keys = [
            CK(t, v, (-1.0, -0.4), (1.0, 0.4), interpolation=how)
            for (t, v), how in zip(((1.0, 0.0), (12.0, 3.0), (30.0, -2.0)), interps)
        ]
        return ptk.KeyCurve(keys, weighted=False, pre_infinity=pre, post_infinity=post)

    kc_off, kc_other = {}, {}
    for kc_how in (
        ("bezier",) * 3, ("linear",) * 3, ("step",) * 3, ("stepnext",) * 3,
        ("linear", "bezier", "linear"), ("bezier", "stepnext", "bezier"),
    ):
        for kc_pre in ("constant", "linear", "cycle", "cycle_offset", "oscillate"):
            for kc_post in ("constant", "linear", "cycle", "cycle_offset", "oscillate"):
                kc_name = f"{kc_how[0]} {kc_how[1]} {kc_how[2]} {kc_pre} {kc_post}"
                kc_src, kc_fc = kc_ends(kc_how, kc_pre, kc_post), kc_blank("kcE " + kc_name)
                btk.AnimUtils.land_key_curve(kc_fc, kc_src)
                kc_err = max(abs(kc_src.evaluate(t / 4.0) - kc_fc.evaluate(t / 4.0)) for t in range(-160, 281) if (t - 4) % 116)  # not where a repeat meets the next
                if kc_err > 1e-4:
                    kc_off[kc_name] = round(kc_err, 4)
                kc_back = btk.AnimUtils.get_key_curves([kc_fc])[0]._without_hairs()
                kc_said = [k.interpolation for k in kc_back.keys], kc_back.pre_infinity, kc_back.post_infinity
                # A last key's own kind plays nothing past a held end: a straight one's is told
                # by its span alone.
                kc_last_how = "step" if kc_how[2] == "stepnext" else kc_how[2]
                if (kc_pre, kc_post) == ("linear", "constant") and kc_how[1:] == ("bezier", "linear"):
                    kc_last_how = "bezier"
                if kc_said != ([kc_how[0], kc_how[1], kc_last_how], kc_pre, kc_post):
                    kc_other[kc_name] = kc_said
    check("land_key_curve: every pair of ends, over every kind of key, plays past both", not kc_off, kc_off)
    check("get_key_curves: and reads back as it was", not kc_other, kc_other)
    # The end that holds still does where its key is moved, and its span stays straight.
    kc_moved = {}
    for kc_how in ("bezier", "linear"):
        kc_fc = kc_blank("kcMoved " + kc_how)
        btk.AnimUtils.set_key_curves({kc_fc: kc_ends((kc_how,) * 3, "constant", "linear")})
        kc_first = kc_fc.keyframe_points[0]
        kc_first.co_ui = (4.0, 1.0)
        kc_fc.update()
        kc_moved[kc_how] = [round(kc_fc.evaluate(t), 3) for t in (-50.0, 3.0, 8.0)]
    check(
        "set_key_curves: an end that holds does where its key is moved to",
        all(v[:2] == [1.0, 1.0] for v in kc_moved.values()) and kc_moved["linear"][2] == 2.0,
        kc_moved,
    )
    # A shape Blender's keys cannot state is refused, the fcurve left as it was; landed, it is
    # refit, and goes on past its ends as it did.
    kc_drawn = kc_ends(("linear",) * 3, "linear", "cycle")
    kc_drawn.keys[0].samples = [(4.0, 2.0), (8.0, 1.0)]
    kc_fc = kc_blank("kcRefused")
    kc_refused = btk.AnimUtils.set_key_curves({kc_fc: kc_drawn}) == [kc_fc], len(kc_fc.keyframe_points)
    check("set_key_curves: a span drawn through samples is refused", kc_refused == (True, 1), kc_refused)
    btk.AnimUtils.land_key_curve(kc_fc, kc_drawn)
    kc_err = [round(abs(kc_drawn.evaluate(t) - kc_fc.evaluate(t)), 4) for t in (-30.0, -5.0, 4.0, 40.0, 65.0)]
    check("land_key_curve: one refit goes on past its ends as it did", max(kc_err) < 1e-3, kc_err)
    # A last key's interpolation has no span to draw: a step-next one writes.
    kc_last = kc_maya(False)
    kc_last.keys[-1].interpolation = "stepnext"
    kc_fc = kc_blank("kcLastStepNext")
    check(
        "set_key_curves: a step-next last key writes, no span to draw",
        btk.AnimUtils.set_key_curves({kc_fc: kc_last}) == []
        and len(kc_fc.keyframe_points) == len(kc_last.keys),
    )
    # A step-next span between two keys of one value holds: a step states it.
    kc_hold = ptk.KeyCurve(
        [
            ptk.CurveKey(0.0, 2.0, interpolation="stepnext"),
            ptk.CurveKey(10.0, 2.0),
            ptk.CurveKey(20.0, 5.0),
        ],
        weighted=False,
    )
    kc_fc = kc_blank("kcHeldStepNext")
    check(
        "set_key_curves: a step-next span that holds writes as a step",
        btk.AnimUtils.set_key_curves({kc_fc: kc_hold}) == []
        and kc_fc.keyframe_points[0].interpolation == "CONSTANT"
        and max(abs(kc_hold.evaluate(t / 4.0) - kc_fc.evaluate(t / 4.0)) for t in range(0, 80)) < 1e-6,
        [kp.interpolation for kp in kc_fc.keyframe_points],
    )

    kc_shift = kc_curve("kcShift", ("BEZIER",) * 4)
    kc_hr = tuple(kc_shift.keyframe_points[1].handle_right)
    kc_n = btk.AnimUtils.shift_key_values({kc_shift: [(8.0, 1.5), (24.0, -1.0)]})
    kc_vals = [round(kp.co[1], 6) for kp in kc_shift.keyframe_points]
    check(
        "shift_key_values: the named keys rise with both handles",
        kc_n == 2
        and kc_vals == [0.0, 7.5, -2.0, 2.0]
        and abs(kc_shift.keyframe_points[1].handle_right[1] - (kc_hr[1] + 1.5)) < 1e-6,
        f"n={kc_n} vals={kc_vals}",
    )

    bpy.ops.mesh.primitive_cube_add()
    eu = bpy.context.active_object
    eu.name = "eulerCube"
    for f, v in ((0, 3.0), (10, -3.0), (20, -2.6)):
        eu.rotation_euler.x = v
        eu.location.x = v
        eu.keyframe_insert(data_path="rotation_euler", index=0, frame=f)
        eu.keyframe_insert(data_path="location", index=0, frame=f)
    eu_done = btk.AnimUtils.euler_filter([eu])
    eu_rot = [fc for fc in btk.get_fcurves([eu]) if fc.data_path == "rotation_euler"][0]
    eu_loc = [fc for fc in btk.get_fcurves([eu]) if fc.data_path == "location"][0]
    eu_vals = [round(kp.co[1], 5) for kp in eu_rot.keyframe_points]
    check(
        "euler_filter: a rotation channel unwraps by whole turns, location is untouched",
        eu_done == [eu_rot]
        and eu_vals
        == [3.0, round(-3.0 + 6.283185307179586, 5), round(-2.6 + 6.283185307179586, 5)]
        and [round(kp.co[1], 5) for kp in eu_loc.keyframe_points] == [3.0, -3.0, -2.6],
        f"done={len(eu_done)} vals={eu_vals}",
    )

except Exception as e:
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())

ok = all(line.startswith("OK") for line in lines)
print("\n===MAT-ANIM-UTILS===")
print("\n".join(lines))
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
