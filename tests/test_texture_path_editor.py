"""blendertk Texture Path Editor engine headless test — verifies the bpy-side functions and
``TexturePathEditor``, the engine behind tentacle's shared Texture Path Editor panel (the panel
itself is tested with a fake toolkit in tentacle's ``tests/test_texture_path_editor_panel.py``).

Run: blender --background --factory-startup --python blendertk/tests/test_texture_path_editor.py
"""
import filecmp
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

lines = []
def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail else ''}")

tmp = tempfile.mkdtemp(prefix="tpe_test_")
try:
    import bpy
    import pythontk as ptk
    import blendertk as btk
    from blendertk.env_utils._env_utils import EnvUtils
    from blendertk.mat_utils._mat_utils import _MatUtilsInternal

    _abspath = _MatUtilsInternal._abspath  # helper moved onto the internal base

    def reset():
        for o in list(bpy.data.objects):
            bpy.data.objects.remove(o, do_unlink=True)
        for m in list(bpy.data.materials):
            bpy.data.materials.remove(m)
        for i in list(bpy.data.images):
            if i.users == 0:
                bpy.data.images.remove(i)

    def write_png(path, name="gen", size=4):
        """Write a real *size* x *size* PNG to disk and return the path (two sizes
        are two different files; one size twice is the same bytes)."""
        os.makedirs(os.path.dirname(path), exist_ok=True)
        gen = bpy.data.images.new(name, size, size)
        gen.filepath_raw = path
        gen.file_format = "PNG"
        gen.save()
        bpy.data.images.remove(gen)
        return path

    def samepath(a, b):
        return os.path.normcase(os.path.abspath(a or "")) == os.path.normcase(
            os.path.abspath(b or "")
        )

    def find_copy(images, search, dest, mode="Copy", plan=None):
        """The editor's Find & Copy over *images* (mirror of mayatk's)."""
        return btk.TexturePathEditor().find_and_copy_textures(
            [i.name for i in images],
            {"source_dir": search or "", "dest_dir": dest, "mode": mode},
            plan=plan,
        )

    def plan_find_copy(images, search, dest, choices=None):
        """The editor's plan for it -- the rows the commit acts on."""
        return btk.TexturePathEditor().plan_find_and_copy(
            [i.name for i in images],
            {"source_dir": search or "", "dest_dir": dest, "mode": "Copy"},
            choices=choices,
        )

    Collect = ptk.FileCollect

    reset()
    src_dir = os.path.join(tmp, "src")
    tex_path = write_png(os.path.join(src_dir, "wood_DIFF.png"))
    img = bpy.data.images.load(tex_path)
    mat = btk.create_mat("standard", name="WoodMat")
    texnode = mat.node_tree.nodes.new("ShaderNodeTexImage")
    texnode.image = img

    # 1. get_image_records — the FILE image is listed and exists on disk.
    records = btk.get_image_records()
    rec = next((r for r in records if r["image"] is img), None)
    check("get_image_records lists the image", rec is not None)
    check("record marks the file as existing", bool(rec and rec["exists"]))

    # 2. get_image_material_map — image -> the material referencing it.
    mp = btk.get_image_material_map()
    check("get_image_material_map links image -> material", mp.get(img.name) == ["WoodMat"], f"{mp}")

    # 2b. A texture inside a node group maps to the material using the group: the
    # map walked the top-level nodes only, so the panel showed it "(unused)" and
    # Keep Names In Sync found no material for it (review, 2026-10-05).
    grp_img = bpy.data.images.load(write_png(os.path.join(src_dir, "wood_ROUGH.png")))
    grp = bpy.data.node_groups.new("WoodDetail", "ShaderNodeTree")
    grp.nodes.new("ShaderNodeTexImage").image = grp_img
    grp_node = mat.node_tree.nodes.new("ShaderNodeGroup")
    grp_node.node_tree = grp
    mp = btk.get_image_material_map()
    check(
        "get_image_material_map maps a group-nested image to its material",
        mp.get(grp_img.name) == ["WoodMat"],
        f"{mp}",
    )
    mat.node_tree.nodes.remove(grp_node)
    bpy.data.node_groups.remove(grp)
    bpy.data.images.remove(grp_img)

    # 3. set_texture_directory(copy) — relocate the file + repath.
    dest_dir = os.path.join(tmp, "dest")
    n = btk.set_texture_directory([img], dest_dir, mode="copy")
    moved = os.path.join(dest_dir, "wood_DIFF.png")
    check("set_texture_directory copies + repaths", n == 1 and os.path.exists(moved))
    check("image now points under dest dir", os.path.normpath(_abspath(img)) == os.path.normpath(moved))

    # 4. resolve_missing_textures (exact stem) — break the path, then resolve from a folder.
    resolve_dir = os.path.join(tmp, "resolve")
    write_png(os.path.join(resolve_dir, "wood_DIFF.png"))
    img.filepath = os.path.join(tmp, "gone", "wood_DIFF.png")  # missing
    check("path is now missing", not os.path.exists(_abspath(img)))
    n = btk.resolve_missing_textures(resolve_dir)
    check("resolve_missing_textures (stem) repaths", n == 1 and os.path.exists(_abspath(img)))

    # 5. resolve_missing_textures (fuzzy) — different stem, only matched with fuzzy=True.
    fuzzy_dir = os.path.join(tmp, "fuzzy")
    write_png(os.path.join(fuzzy_dir, "wood_DIFFUSE_4k.png"))
    img.filepath = os.path.join(tmp, "gone", "wood_DIFFUSE.png")  # missing, no exact stem
    n_exact = btk.resolve_missing_textures(fuzzy_dir, fuzzy=False)
    check("fuzzy off does not over-match", n_exact == 0)
    n_fuzzy = btk.resolve_missing_textures(fuzzy_dir, fuzzy=True)
    check("fuzzy on resolves the loose name", n_fuzzy == 1 and "wood_DIFFUSE_4k" in _abspath(img))

    # 5b. stem tier — same name, different extension, only matched with stem=True.
    stem_dir = os.path.join(tmp, "stemdir")
    write_png(os.path.join(stem_dir, "rock_DIFF.png"))
    img.filepath = os.path.join(tmp, "gone", "rock_DIFF.tga")  # missing, different extension
    n_off = btk.resolve_missing_textures(stem_dir, stem=False, fuzzy=False)
    check("stem off: different-extension not matched", n_off == 0)
    n_on = btk.resolve_missing_textures(stem_dir, stem=True)
    check("stem on: same-stem different-extension resolves",
          n_on == 1 and "rock_DIFF.png" in _abspath(img))

    # 6. find_and_copy_textures — search a tree, relocate to a destination, repath.
    reset()
    search_root = os.path.join(tmp, "search", "deep", "nested")
    find_tex = write_png(os.path.join(search_root, "metal_NRM.png"))
    img2 = bpy.data.images.load(find_tex)
    mat2 = btk.create_mat("standard", name="MetalMat")
    mat2.node_tree.nodes.new("ShaderNodeTexImage").image = img2
    img2.filepath = os.path.join(tmp, "gone", "metal_NRM.png")  # break so we must find it
    find_dest = os.path.join(tmp, "find_dest")
    # 6a. plan_find_and_copy — the same decision, written nowhere. The panel's Dry Run
    # shows it, so it must name the exact source and destination the commit then
    # uses, and must not create the destination or touch the datablock.
    planned = plan_find_copy([img2], os.path.join(tmp, "search"), find_dest)
    before = img2.filepath
    check("plan_find_and_copy finds the one texture", len(planned) == 1, repr(planned))
    check("...naming the source the walk found",
          planned and samepath(planned[0]["source"], find_tex), repr(planned))
    check("...and the destination it would land at",
          planned and samepath(planned[0]["destination"], os.path.join(find_dest, "metal_NRM.png")))
    check("...keyed by the image that would repath",
          planned and planned[0]["owner"] == img2.name)
    check("...flagging that it is not already in place",
          planned and planned[0]["status"] == Collect.RELOCATE)
    check("plan writes nothing: no destination folder", not os.path.exists(find_dest))
    check("plan writes nothing: the image is untouched", img2.filepath == before)

    ok = find_copy([img2], os.path.join(tmp, "search"), find_dest)
    check("find_and_copy_textures relocates + repaths",
          ok and samepath(_abspath(img2), os.path.join(find_dest, "metal_NRM.png")))
    check("the commit landed the file the plan named",
          os.path.exists(planned[0]["destination"]) if planned else False)

    # 6b. A source already at the destination is in place: only the stored path would
    # change, and Move must not treat it as a self-copy.
    in_place_plan = plan_find_copy([img2], None, find_dest)
    check("plan flags a source already at the destination",
          len(in_place_plan) == 1 and in_place_plan[0]["status"] == Collect.IN_PLACE,
          repr(in_place_plan))

    # 7. normalize_texture_paths(absolute) — make the path absolute.
    n = btk.normalize_texture_paths("absolute")
    check("normalize_texture_paths(absolute) runs", isinstance(n, int))

    # 7b. to_project_relative is PURE given both roots — the containment test is against the
    # workspace ROOT, not the .blend's folder. In the standard layout (<root>/scenes/x.blend beside
    # <root>/sourceimages/) the old blenddir-only test refused every texture the panel manages, so
    # Normalize Paths silently did nothing and its copy/move modes left the path absolute.
    rel = btk.to_project_relative(
        os.path.join(tmp, "proj", "sourceimages", "t.png"),
        blenddir=os.path.join(tmp, "proj", "scenes"),
        project_root=os.path.join(tmp, "proj"),
    )
    check("to_project_relative relativizes across the project root", rel == "//../sourceimages/t.png", rel)
    flat = btk.to_project_relative(
        os.path.join(tmp, "proj", "sourceimages", "t.png"),
        blenddir=os.path.join(tmp, "proj"),
        project_root=os.path.join(tmp, "proj"),
    )
    check("to_project_relative still handles the flat layout", flat == "//sourceimages/t.png", flat)
    # Case-folding: os.path.commonpath compares case-sensitively, so a differently-cased blend dir
    # used to leave the path absolute on Windows. On a case-sensitive filesystem the recased dir
    # is a different folder, so the path correctly stays absolute there.
    _abs_tex = os.path.join(tmp, "proj", "sourceimages", "t.png")
    cased = btk.to_project_relative(
        _abs_tex,
        blenddir=os.path.join(tmp, "proj").upper(),
        project_root=os.path.join(tmp, "proj").upper(),
    )
    check(
        "to_project_relative folds path case exactly where the OS does",
        cased == ("//sourceimages/t.png" if os.name == "nt" else _abs_tex.replace("\\", "/")),
        cased,
    )
    outside = btk.to_project_relative(
        os.path.join(tmp, "elsewhere", "t.png"),
        blenddir=os.path.join(tmp, "proj", "scenes"),
        project_root=os.path.join(tmp, "proj"),
    )
    check("to_project_relative leaves out-of-project paths absolute", not outside.startswith("//"), outside)

    # 7c. Normalize Paths end-to-end in the layout that broke: .blend saved in <root>/scenes,
    # texture in <root>/sourceimages -> the path must come back '//'-relative.
    reset()
    proj = os.path.join(tmp, "wsproj")
    # Mark <proj> as a workspace (workspace.mel) so it — not the .blend's own scenes/ folder —
    # is the resolved project root; that marker is what makes the layout a project rather than
    # a loose folder, and it is the same marker mayatk reads.
    ptk.Workspace.create(proj)
    si_dir = os.path.join(proj, "sourceimages")
    si_tex = write_png(os.path.join(si_dir, "brick_DIFF.png"))
    os.makedirs(os.path.join(proj, "scenes"), exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=os.path.join(proj, "scenes", "shot.blend"))
    check("workspace root resolves to the project, not the .blend folder",
          EnvUtils.workspace_root() == os.path.normpath(proj),
          f"{EnvUtils.workspace_root()!r} vs {proj!r}")
    img3 = bpy.data.images.load(si_tex)
    img3.filepath = si_tex  # absolute, outside the .blend's own folder
    n = btk.normalize_texture_paths("relative", images=[img3])
    check("normalize(relative) rewrites a sourceimages path in a project layout",
          n == 1 and img3.filepath.startswith("//"), f"n={n} filepath={img3.filepath!r}")
    check("normalized path still resolves on disk", os.path.exists(_abspath(img3)), _abspath(img3))

    # 7c2. normalize(absolute) — the inverse (backs the panel's Make Paths Absolute action):
    # the //-relative path becomes absolute again, still resolves, and round-trips back.
    n = btk.normalize_texture_paths("absolute", images=[img3])
    check("normalize(absolute) rewrites // back to absolute",
          n == 1 and os.path.isabs(img3.filepath), f"n={n} filepath={img3.filepath!r}")
    check("absolutized path still resolves on disk", os.path.exists(_abspath(img3)), _abspath(img3))
    n = btk.normalize_texture_paths("relative", images=[img3])
    check("absolute -> relative round-trips",
          n == 1 and img3.filepath.startswith("//"), f"n={n} filepath={img3.filepath!r}")

    # 7d. Normalize Paths / copy — an EXTERNAL texture is brought into the project AND ends up
    # relative (it used to be copied in but left with an absolute path).
    ext_tex = write_png(os.path.join(tmp, "external", "steel_DIFF.png"))
    img4 = bpy.data.images.load(ext_tex)
    moved = btk.normalize_texture_paths("copy", project_dir=si_dir, images=[img4])
    check("normalize(copy) relocates the external texture",
          moved == 1 and os.path.exists(os.path.join(si_dir, "steel_DIFF.png")))
    check("normalize(copy) leaves the path relative, not absolute",
          img4.filepath.startswith("//"), f"{img4.filepath!r}")

    # 7d2. Normalize Paths / move with duplicated datablocks — two images (a `.001` twin)
    # storing the SAME external file: the first move stages it and removes the original, so
    # the second finds no source on disk. It must rebind to the same staged twin — before
    # the 2026-08-20 fix it read "shared" as "missing" and stayed absolute on a deleted
    # file (mirror of mayatk's moved_this_run rule).
    shared_tex = write_png(os.path.join(tmp, "external", "shared_DIFF.png"))
    img4a = bpy.data.images.load(shared_tex)
    img4b = bpy.data.images.load(shared_tex, check_existing=False)  # the .001 twin
    n_mv = btk.normalize_texture_paths("move", project_dir=si_dir, images=[img4a, img4b])
    check("normalize(move) rebinds BOTH twins sharing the external path",
          n_mv == 2
          and img4a.filepath.startswith("//")
          and img4b.filepath == img4a.filepath,
          f"n={n_mv} a={img4a.filepath!r} b={img4b.filepath!r}")
    check("and the external original was moved, not copied",
          not os.path.exists(shared_tex)
          and os.path.exists(os.path.join(si_dir, "shared_DIFF.png")))

    # 7e. Ambiguity guard — the same basename in two folders must NOT auto-resolve (mayatk skips
    # with a warning rather than binding to whichever copy the walk reached first).
    amb_dir = os.path.join(tmp, "ambiguous")
    write_png(os.path.join(amb_dir, "a", "amb_DIFF.png"), size=4)
    write_png(os.path.join(amb_dir, "b", "amb_DIFF.png"), size=8)  # a different file
    img5 = bpy.data.images.load(write_png(os.path.join(tmp, "ambsrc", "amb_DIFF.png")))
    img5.filepath = os.path.join(tmp, "gone", "amb_DIFF.png")  # missing
    n_amb = btk.resolve_missing_textures(amb_dir, stem=True, texture=True, fuzzy=True)
    check("resolve_missing_textures refuses an ambiguous multi-hit", n_amb == 0, f"n={n_amb}")

    # 7f. Find & Copy never guesses between two DIFFERENT same-named files: it took the
    # NEWEST; the row lists both now and waits for a pick (BACKLOG 2026-10-23).
    reset()
    dup_root = os.path.join(tmp, "dups")
    shallow = write_png(os.path.join(dup_root, "dup_DIFF.png"), size=4)
    deep = write_png(os.path.join(dup_root, "nested", "dup_DIFF.png"), size=8)
    os.utime(shallow, (1_000_000, 1_000_000))  # shallow = OLD
    img6 = bpy.data.images.load(shallow)
    img6.filepath = os.path.join(tmp, "gone", "dup_DIFF.png")
    dup_dest = os.path.join(tmp, "dup_dest")
    (row6,) = plan_find_copy([img6], dup_root, dup_dest)
    check("an ambiguous name is never guessed: its row lists both files",
          row6["status"] == Collect.AMBIGUOUS and len(row6["candidates"]) == 2, repr(row6))
    find_copy([img6], dup_root, dup_dest)
    picked = os.path.join(dup_dest, "dup_DIFF.png")
    check("...and a run leaves its image on its path",
          "gone" in _abspath(img6) and not os.path.exists(picked), _abspath(img6))
    find_copy([img6], dup_root, dup_dest,
              plan=plan_find_copy([img6], dup_root, dup_dest, choices={("texture", img6.name): shallow}))
    check("...until a pick names its file: that one lands",
          samepath(_abspath(img6), picked) and filecmp.cmp(picked, shallow, shallow=False),
          _abspath(img6))

    # 7f1. Same-named textures each keep their own (BACKLOG 2026-10-23, S1): keyed by
    # NAME, wood/diffuse.png and metal/diffuse.png collapsed into one copy and both
    # images repathed to it. Mirror of mayatk's.
    reset()
    wood = bpy.data.images.load(write_png(os.path.join(tmp, "s1", "wood", "diffuse.png"), size=4))
    metal = bpy.data.images.load(
        write_png(os.path.join(tmp, "s1", "metal", "diffuse.png"), size=8), check_existing=False
    )
    apart = os.path.join(tmp, "apart_dest")
    find_copy([wood, metal], None, apart)
    check("same-named textures land apart, each image on its own",
          samepath(_abspath(wood), os.path.join(apart, "wood", "diffuse.png"))
          and samepath(_abspath(metal), os.path.join(apart, "metal", "diffuse.png"))
          and not os.path.exists(os.path.join(apart, "diffuse.png")),
          f"{_abspath(wood)} {_abspath(metal)}")
    one = write_png(os.path.join(tmp, "s2", "one", "diffuse.png"), size=4)
    two = os.path.join(tmp, "s2", "two", "diffuse.png")
    os.makedirs(os.path.dirname(two), exist_ok=True)
    shutil.copy2(one, two)  # identical bytes
    pair = [bpy.data.images.load(one), bpy.data.images.load(two, check_existing=False)]
    other = bpy.data.images.load(
        write_png(os.path.join(tmp, "s2", "three", "diffuse.png"), size=8), check_existing=False
    )
    share = os.path.join(tmp, "share_dest")
    find_copy(pair + [other], None, share)
    check("an identical pair shares one copy; a different namesake is kept apart",
          samepath(_abspath(pair[0]), _abspath(pair[1]))
          and samepath(_abspath(pair[0]), os.path.join(share, "one", "diffuse.png"))
          and samepath(_abspath(other), os.path.join(share, "three", "diffuse.png")),
          f"{[_abspath(i) for i in pair]} {_abspath(other)}")

    # 7f2. Neither walk enters a folder of stale copies (ptk.FileDependencies.walk; 2026-09-27):
    # sync caches, the Recycle Bin, a _superseded folder, version control. Both walked everything,
    # so a texture whose only same-named file sat in one bound to that stale copy -- mayatk's walk
    # pruned them already.
    stale_root = os.path.join(tmp, "stale")
    for folder in (".dropbox.cache", "$Recycle.Bin", "_superseded", ".git"):
        reset()
        copy = write_png(os.path.join(stale_root, folder, "stale_DIFF.png"))
        img_s = bpy.data.images.load(write_png(os.path.join(tmp, "stalesrc", "stale_DIFF.png")))
        img_s.filepath = os.path.join(tmp, "gone", "stale_DIFF.png")  # missing
        n_stale = btk.resolve_missing_textures(stale_root, stem=True)
        planned_s = plan_find_copy([img_s], stale_root, os.path.join(tmp, "stale_dest"))
        check(
            f"a copy in {folder} is never bound by Resolve Missing",
            n_stale == 0 and "gone" in _abspath(img_s),
            f"n={n_stale} path={_abspath(img_s)}",
        )
        check(
            "...nor found by Find & Copy",
            planned_s and planned_s[0]["status"] == Collect.MISSING,
            f"{planned_s}",
        )
        os.remove(copy)

    # 7g. Find & Copy sources a VALID path directly: an image whose filepath resolves is its own
    # source, so no search dir is needed at all (the panel skips that dialog on the same rule).
    reset()
    valid_src = write_png(os.path.join(tmp, "valid_src", "keep_DIFF.png"))
    img7 = bpy.data.images.load(valid_src)
    vp_dest = os.path.join(tmp, "vp_dest")
    ok = find_copy([img7], None, vp_dest)
    check("find_and_copy_textures relocates from a valid path with no search dir",
          ok and os.path.exists(os.path.join(vp_dest, "keep_DIFF.png")), f"ok={ok}")
    check("find_and_copy_textures repaths the image to the destination",
          os.path.normcase(_abspath(img7))
          == os.path.normcase(os.path.normpath(os.path.join(vp_dest, "keep_DIFF.png"))),
          _abspath(img7))

    # 7h. A valid path outranks a NEWER same-name hit under the search tree: it is the file the
    # scene is actually rendering with, so the newest-wins walk rule must not displace it.
    reset()
    real = write_png(os.path.join(tmp, "real_src", "dup2_DIFF.png"))
    stale = write_png(os.path.join(tmp, "stale_src", "dup2_DIFF.png"))
    os.utime(stale, (3_000_000, 3_000_000))
    os.utime(real, (1_000_000, 1_000_000))
    img9 = bpy.data.images.load(real)
    rank_dest = os.path.join(tmp, "rank_dest")
    find_copy([img9], os.path.join(tmp, "stale_src"), rank_dest)
    picked9 = os.path.join(rank_dest, "dup2_DIFF.png")
    check("a valid path outranks a newer search hit of the same name",
          os.path.exists(picked9) and abs(os.path.getmtime(picked9) - 1_000_000) < 1.0,
          f"picked={os.path.getmtime(picked9) if os.path.exists(picked9) else None}")

    # 7i. Move with the source already AT the destination is a self-relocation — the file must
    # survive it (the guard that makes 'Always Relocate To The Textures Folder' safe to repeat).
    reset()
    inplace_dir = os.path.join(tmp, "inplace_dest")
    in_place = write_png(os.path.join(inplace_dir, "here_DIFF.png"))
    img10 = bpy.data.images.load(in_place)
    ok = find_copy([img10], None, inplace_dir, mode="Move")
    check("move leaves a texture already at the destination intact",
          ok and os.path.exists(in_place), f"ok={ok}")

    # 8. _abspath is LIBRARY-aware — an image linked from a library .blend stores its
    # ``//`` path relative to the LIBRARY file, not the current .blend, so resolving it
    # without ``library=img.library`` yields a wrong path (false "missing" in
    # check_valid_paths / get_image_records, wrong duplicate fingerprints).
    # Build a library .blend whose image uses a library-relative path, then link it
    # into a fresh UNSAVED main file (the worst case: '//' has nothing local to
    # resolve against). NOTE: this check re-reads factory settings, so it must stay LAST.
    lib_dir = os.path.join(tmp, "lib")
    lib_tex = write_png(os.path.join(lib_dir, "textures", "lib_tex.png"), name="libgen")
    lib_img = bpy.data.images.load(lib_tex)
    lib_img.name = "LibLinkedTex"
    lib_img.use_fake_user = True  # zero users — must survive the library save
    lib_blend = os.path.join(lib_dir, "lib.blend")
    bpy.ops.wm.save_as_mainfile(filepath=lib_blend)
    lib_img.filepath = "//textures/lib_tex.png"  # canonical library-relative form
    bpy.ops.wm.save_mainfile()

    bpy.ops.wm.read_factory_settings(use_empty=True)
    with bpy.data.libraries.load(lib_blend, link=True) as (_from, _to):
        _to.images = ["LibLinkedTex"]
    linked = next((i for i in bpy.data.images if i.library), None)
    check("image links from the library with a //-relative path",
          linked is not None and (linked.filepath or "").startswith("//"),
          f"{(linked and linked.filepath)!r}")
    resolved = _abspath(linked) if linked else ""
    check("_abspath resolves a LINKED image against its LIBRARY, not the open .blend",
          bool(resolved) and os.path.normpath(resolved) == os.path.normpath(lib_tex)
          and os.path.exists(resolved),
          f"resolved={resolved!r} expected={lib_tex!r}")
    rec = next((r for r in btk.get_image_records() if r["image"] is linked), None)
    check("get_image_records marks the linked texture as existing on disk",
          bool(rec and rec["exists"]), f"{rec}")

    # 8b. A move never takes a file from a reader outside its plan: the LINKED image
    # (left out -- its path is its library's) reads the very file a local image does.
    # Moved, the library's image read a deleted file (review, 2026-10-31). Mirror of
    # mayatk's test_a_move_leaves_a_file_a_reader_outside_the_scope_reads.
    local_twin = bpy.data.images.load(lib_tex, check_existing=False)
    keep_dest = os.path.join(tmp, "keep_dest")
    find_copy([local_twin], None, keep_dest, mode="Move")
    check("a move leaves the file a linked image reads",
          os.path.exists(lib_tex) and samepath(_abspath(linked), lib_tex),
          f"{lib_tex} {_abspath(linked)}")
    check("...and still relocates the local image",
          samepath(_abspath(local_twin), os.path.join(keep_dest, "lib_tex.png")),
          _abspath(local_twin))

    # 8c. A linked image's path is its library's: nothing here rewrites it. Written from the
    # open file's folder it is read from the library's, so the picture was lost and the path
    # grew at each pass. Fixed: 2026-12-26
    bpy.ops.wm.save_as_mainfile(filepath=os.path.join(tmp, "opener.blend"))
    stored = linked.filepath
    for mode in ("relative", "absolute", "copy", "move"):
        n_linked = btk.normalize_texture_paths(mode, project_dir=os.path.join(tmp, "brought"), images=[linked])
        check(f"normalize({mode}) leaves a linked image's path",
              n_linked == 0 and linked.filepath == stored and os.path.exists(lib_tex),
              f"n={n_linked} {linked.filepath!r}")
        linked.filepath = stored
    os.rename(lib_tex, lib_tex + ".away")
    write_png(os.path.join(tmp, "found", "lib_tex.png"))
    n_linked = btk.resolve_missing_textures(os.path.join(tmp, "found"), images=[linked])
    check("resolve_missing_textures leaves a linked image's path",
          n_linked == 0 and linked.filepath == stored, f"n={n_linked} {linked.filepath!r}")
    bpy.ops.wm.read_factory_settings(use_empty=True)

    # 13. image_texture_nodes / select_image_nodes -- the Blender answer to Maya's
    # "Select File Node". Maya's file node is ONE object; Blender splits it into the image
    # datablock (owns the path) and the ShaderNodeTexImage nodes referencing it, so a row maps
    # to 0, 1, or N nodes. Covers the multi-material and nested-in-node-group cases.
    reset()
    sel_dir = os.path.join(tmp, "selnodes")
    sel_img = bpy.data.images.load(write_png(os.path.join(sel_dir, "sel_DIFF.png")))
    other_img = bpy.data.images.load(write_png(os.path.join(sel_dir, "other_DIFF.png")))

    made_nodes = []
    for mname in ("SelMatA", "SelMatB"):
        m = btk.create_mat("standard", name=mname)
        n = m.node_tree.nodes.new("ShaderNodeTexImage")
        n.image = sel_img
        made_nodes.append(n)
    # a decoy bound to a DIFFERENT image -- must not be selected
    decoy_mat = btk.create_mat("standard", name="SelMatDecoy")
    decoy = decoy_mat.node_tree.nodes.new("ShaderNodeTexImage")
    decoy.image = other_img
    # and one nested inside a node group
    grp = bpy.data.node_groups.new("SelGrp", "ShaderNodeTree")
    nested = grp.nodes.new("ShaderNodeTexImage")
    nested.image = sel_img
    grp_host_mat = btk.create_mat("standard", name="SelMatGroup")
    grp_host_mat.node_tree.nodes.new("ShaderNodeGroup").node_tree = grp

    # a SECOND material hosting the SAME node group -- the nested node is reachable through
    # both, but it is one node: counting it twice would overstate the selection and the
    # remove-confirm's "nodes left with no texture".
    grp_host_mat2 = btk.create_mat("standard", name="SelMatGroup2")
    grp_host_mat2.node_tree.nodes.new("ShaderNodeGroup").node_tree = grp

    hits = btk.image_texture_nodes(sel_img)
    check("image_texture_nodes finds every node bound to the image (groups included)",
          len(hits) == 3, f"{[(m.name, n.name) for m, n in hits]}")
    # bpy hands back a FRESH wrapper per access, so `is` never holds -- compare by pointer.
    check("a node group shared by two materials counts its node ONCE",
          sum(1 for _m, n in hits if n.as_pointer() == nested.as_pointer()) == 1,
          f"{[(m.name, n.name) for m, n in hits]}")
    check("image_texture_nodes ignores nodes bound to another image",
          all(n.image is sel_img for _m, n in hits))
    check("image_texture_nodes on an unused image returns []",
          btk.image_texture_nodes(bpy.data.images.new("Unused", 4, 4)) == [])

    n_sel = btk.select_image_nodes(sel_img)
    check("select_image_nodes selects them all", n_sel == 3, f"n={n_sel}")
    check("every bound node is selected", all(n.select for _m, n in hits),
          f"{[(n.name, n.select) for _m, n in hits]}")
    check("two hits in one tree both survive the replace-deselect",
          all(n.select for n in made_nodes))
    check("the decoy node is NOT selected", not decoy.select)
    check("the active node is one of the hits",
          made_nodes[0].id_data.nodes.active in [n for _m, n in hits])

    # The pure query must not touch selection state -- the remove-confirm counts with it.
    for _m, n in hits:
        n.select = False
    btk.image_texture_nodes(sel_img)
    check("image_texture_nodes is side-effect free (selects nothing)",
          not any(n.select for _m, n in hits))

    # Removing the datablock strands the nodes but keeps them (and the file on disk).
    node_names = [(m.name, n.name) for m, n in hits]
    sel_path = _abspath(sel_img)
    bpy.data.images.remove(sel_img)
    survivors = []
    for mname, nname in node_names:
        tree = bpy.data.materials[mname].node_tree if mname in bpy.data.materials else grp
        node = tree.nodes.get(nname) or grp.nodes.get(nname)
        survivors.append(node)
    check("removing the texture leaves its Image Texture nodes in place",
          all(n is not None for n in survivors), f"{node_names}")
    check("...with an empty texture slot",
          all(getattr(n, "image", None) is None for n in survivors if n))
    check("...and the file on disk untouched", os.path.exists(sel_path), sel_path)

    # 12. Lightmap dependencies through the editor's engine (mirror of mayatk's
    # TestFindAndCopyLightmaps). The rows, their scope and the Find & Copy form
    # are tentacle's shared panel (its test_texture_path_editor_panel.py).
    from blendertk.mat_utils.texture_path_editor import TexturePathEditor
    from blendertk.light_utils.lightmap_baker.lightmap_baker import LightmapBaker

    bpy.ops.mesh.primitive_cube_add()
    lm_cube = bpy.context.active_object
    lm_cube.name = "lm_cube"
    lm_mat = btk.create_mat("standard", name="ROOM_ENV")
    btk.assign_mat(lm_cube, lm_mat)
    lm_dir = os.path.join(tmp, "lightmaps")
    os.makedirs(lm_dir, exist_ok=True)
    lm_map = os.path.join(lm_dir, "ROOM_ENV_LightMap.exr")
    open(lm_map, "wb").close()
    LightmapBaker().commit_lightmap({lm_cube.name: lm_map})

    editor = TexturePathEditor()
    deps = editor.lightmap_dependencies()
    dep = deps[0] if deps else None
    check("the editor lists the committed lightmap as a dependency", dep is not None, f"{deps}")
    mat_label, node_label = editor.lightmap_labels(dep) if dep else ("", "")
    check("a lightmap row is labelled by the material and the map stem, not the objects",
          mat_label == "ROOM_ENV" and node_label == "ROOM_ENV_LightMap",
          f"{mat_label!r} / {node_label!r}")

    # A lightmap row IS its file: the reflection probe's row names no object,
    # so a Find & Copy scoped by the rows' objects relocated nothing for it, and
    # a map row's objects would drag the probe along (mirror of mayatk's
    # test_a_selected_row_relocates_its_own_file_the_probe_too). Added: 2026-10-17
    from blendertk.light_utils.lightmap_baker.lightmap_records import (
        LightmapRecords as _ProbeRecords,
    )

    probe_src = os.path.join(lm_dir, "room_Probe.exr")
    open(probe_src, "wb").close()
    _ProbeRecords.commit_probe(probe_src, (0.0, 0.0, 0.0))
    probe_deps = {d["map"]: d for d in _ProbeRecords.lightmap_dependencies()}
    probe_dest = os.path.join(tmp, "probe_dest")
    os.makedirs(probe_dest, exist_ok=True)
    editor.find_and_copy_textures(
        [],
        {"source_dir": "", "dest_dir": probe_dest, "mode": "Copy"},
        lightmaps=[probe_deps["room_Probe.exr"]],
    )
    after = {d["map"]: d for d in _ProbeRecords.lightmap_dependencies()}
    check("Find & Copy of the probe's row relocates the probe",
          os.path.isfile(os.path.join(probe_dest, "room_Probe.exr"))
          and os.path.normcase(os.path.dirname(after["room_Probe.exr"]["path"] or ""))
          == os.path.normcase(probe_dest),
          after.get("room_Probe.exr"))
    check("...and never the map beside it",
          not os.path.exists(os.path.join(probe_dest, "ROOM_ENV_LightMap.exr"))
          and os.path.normcase(os.path.dirname(after["ROOM_ENV_LightMap.exr"]["path"] or ""))
          == os.path.normcase(lm_dir),
          after.get("ROOM_ENV_LightMap.exr"))
    map_dest = os.path.join(tmp, "map_dest")
    os.makedirs(map_dest, exist_ok=True)
    editor.find_and_copy_textures(
        [],
        {"source_dir": "", "dest_dir": map_dest, "mode": "Copy"},
        lightmaps=[after["ROOM_ENV_LightMap.exr"]],
    )
    check("...and a map's row never drags the probe along",
          os.path.isfile(os.path.join(map_dest, "ROOM_ENV_LightMap.exr"))
          and not os.path.exists(os.path.join(map_dest, "room_Probe.exr")),
          sorted(os.listdir(map_dest)))
    LightmapBaker().revert()

    # 14. Renaming a texture file, and Keep Names In Sync (mirror of mayatk's
    # TestRenameTextures / TestRenameFromTheEditor, 2026-10-04). A texture is
    # referenced by NAME, so a file renamed in Explorer left every image reading
    # it pointing at nothing: MatUtils.rename_texture_file renames and repoints
    # together, and sync_material_names names a material, its texture set's
    # files, their images and the set's lightmap for one base. Each case runs
    # in a fresh file with its own folder pinned as the project (sync renames
    # only the project's own files). Added: 2026-10-05
    from unittest import mock as _mock

    from blendertk.light_utils.lightmap_baker.lightmap_records import LightmapRecords
    from blendertk.mat_utils._mat_utils import MatUtils

    def _section(name, body):
        """Run one case; an error is one failed check, not the end of the run."""
        try:
            body()
        except Exception as error:  # noqa: BLE001
            traceback.print_exc()
            check(f"{name} raised", False, repr(error))

    def _listing(folder):
        return sorted(
            f for f in os.listdir(folder) if os.path.isfile(os.path.join(folder, f))
        )

    def _write(folder, name, data=b"DATA"):
        path = os.path.join(folder, name)
        with open(path, "wb") as fh:
            fh.write(data)
        return path

    def _image(name, folder, file_name):
        img = bpy.data.images.new(name, 4, 4)
        img.source = "FILE"
        img.filepath_raw = os.path.join(folder, file_name)
        return img

    def _case(label, project=True):
        """A fresh file: rock_MAT reading rock_Base_Color.<UDIM>.png (two tiles,
        image named after its stem) and rock_Normal.png (image named after its
        file, as Blender names a loaded image), beside an unrelated taken.png."""
        bpy.ops.wm.read_factory_settings(use_empty=True)
        folder = os.path.join(tmp, "rename", label)
        os.makedirs(folder, exist_ok=True)
        for name in (
            "rock_Base_Color.1001.png",
            "rock_Base_Color.1002.png",
            "rock_Normal.png",
            "taken.png",
        ):
            _write(folder, name)
        btk.EnvUtils.set_current_workspace(folder if project else None)
        color = _image("rock_Base_Color", folder, "rock_Base_Color.<UDIM>.png")
        normal = _image("rock_Normal.png", folder, "rock_Normal.png")
        mat = btk.create_mat("standard", name="rock_MAT")
        for img in (color, normal):
            mat.node_tree.nodes.new("ShaderNodeTexImage").image = img
        return folder, mat

    def _path(name):
        return _abspath(bpy.data.images[name])

    def _same(a, b):
        return os.path.normcase(os.path.normpath(a)) == os.path.normcase(
            os.path.normpath(b)
        )

    def _rename_repoints_every_reader():
        folder, _mat = _case("readers")
        twin = _image("twin", folder, "rock_Normal.png")  # another reader
        result = MatUtils.rename_texture_file(
            os.path.join(folder, "rock_Normal.png"), "stone_Normal.png"
        )
        check(
            "rename_texture_file renames the file on disk",
            "stone_Normal.png" in _listing(folder)
            and "rock_Normal.png" not in _listing(folder),
            f"{_listing(folder)}",
        )
        check(
            "...and repoints every image reading it",
            sorted(result["images"]) == sorted(["rock_Normal.png", twin.name])
            and all(
                _same(_path(n), os.path.join(folder, "stone_Normal.png"))
                for n in ("rock_Normal.png", "twin")
            ),
            f"{result}",
        )
        check(
            "...returning the files it renamed",
            [os.path.basename(new) for _old, new in result["renamed"]]
            == ["stone_Normal.png"],
            f"{result['renamed']}",
        )
        color_path = _path("rock_Base_Color")
        result = MatUtils.rename_texture_file(
            os.path.join(folder, "stone_Normal.png"),
            "slate_Normal.png",
            images=["rock_Normal.png", "rock_Base_Color"],
        )
        check(
            "given images, only those reading the file are repointed",
            result["images"] == ["rock_Normal.png"]
            and _path("rock_Base_Color") == color_path
            and _same(_path("twin"), os.path.join(folder, "stone_Normal.png")),
            f"{result['images']} {_path('rock_Base_Color')}",
        )

    def _rename_keeps_the_spelling():
        folder, _mat = _case("spelling")
        bpy.ops.wm.save_as_mainfile(filepath=os.path.join(folder, "scene.blend"))
        relative = bpy.data.images["rock_Normal.png"]
        relative.filepath_raw = "//rock_Normal.png"
        windows = _image("windows", folder, "rock_Normal.png")
        windows.filepath_raw = os.path.join(folder, "rock_Normal.png").replace("/", "\\")
        MatUtils.rename_texture_file(relative.filepath, "stone_Normal.png")
        check(
            "a // path stays //-relative, with the new name",
            relative.filepath == "//stone_Normal.png",
            relative.filepath,
        )
        check(
            "a backslash path keeps its folder and its separators",
            windows.filepath
            == os.path.join(folder, "stone_Normal.png").replace("/", "\\"),
            windows.filepath,
        )

    def _rename_a_tile_set():
        folder, _mat = _case("tiles")
        MatUtils.rename_texture_file(
            bpy.data.images["rock_Base_Color"].filepath, "stone_Base_Color.<UDIM>.png"
        )
        check(
            "a tile set renames every tile",
            {"stone_Base_Color.1001.png", "stone_Base_Color.1002.png"}
            <= set(_listing(folder)),
            f"{_listing(folder)}",
        )
        check(
            "...and its image keeps the token",
            bpy.data.images["rock_Base_Color"].filepath.endswith(
                "stone_Base_Color.<UDIM>.png"
            ),
            bpy.data.images["rock_Base_Color"].filepath,
        )

    def _rename_refuses_a_collision():
        folder, _mat = _case("collision")
        try:
            MatUtils.rename_texture_file(
                os.path.join(folder, "rock_Normal.png"), "taken.png"
            )
            raised = False
        except FileExistsError:
            raised = True
        check(
            "a rename onto another file raises and changes nothing",
            raised
            and "rock_Normal.png" in _listing(folder)
            and _same(_path("rock_Normal.png"), os.path.join(folder, "rock_Normal.png")),
            f"raised={raised} {_listing(folder)}",
        )

    def _rename_follows_undo():
        """Blender's undo restores the datablocks, never the disk: undoing a
        rename left the image naming a file that was gone."""
        folder, _mat = _case("undo")
        bpy.ops.ed.undo_push(message="before the rename")
        MatUtils.rename_texture_file(
            os.path.join(folder, "rock_Normal.png"), "stone_Normal.png"
        )
        bpy.ops.ed.undo()
        check(
            "undo puts the file back with the path that names it",
            "rock_Normal.png" in _listing(folder)
            and "stone_Normal.png" not in _listing(folder)
            and _same(_path("rock_Normal.png"), os.path.join(folder, "rock_Normal.png")),
            f"{_listing(folder)} {_path('rock_Normal.png')}",
        )
        bpy.ops.ed.redo()
        check(
            "...and redo renames it again",
            "stone_Normal.png" in _listing(folder)
            and "rock_Normal.png" not in _listing(folder)
            and _same(_path("rock_Normal.png"), os.path.join(folder, "stone_Normal.png")),
            f"{_listing(folder)} {_path('rock_Normal.png')}",
        )

    def _undone_rename_stays_undone():
        """Every undo / redo re-applied EVERY recorded rename to the side the
        serial named, whether or not that step was a rename: a rename undone
        and its redo branch discarded by a new edit stayed live, so a later
        Ctrl+Z renamed a fresh file that only shares the name (review,
        2026-10-05). A rename's files move only when its side changes."""
        folder, _mat = _case("undo_stale")
        bpy.ops.ed.undo_push(message="before the rename")
        MatUtils.rename_texture_file(
            os.path.join(folder, "rock_Normal.png"), "stone_Normal.png"
        )
        bpy.ops.ed.undo()  # the rename undone: rock_Normal.png is back
        bpy.data.objects.new("edit_a", None)
        bpy.ops.ed.undo_push(message="a new edit")  # the redo branch is gone
        os.remove(os.path.join(folder, "rock_Normal.png"))  # out of band...
        _write(folder, "stone_Normal.png", b"FRESH")  # ...and a fresh export
        bpy.data.objects.new("edit_b", None)
        bpy.ops.ed.undo_push(message="another edit")
        bpy.ops.ed.undo()
        fresh_path = os.path.join(folder, "stone_Normal.png")
        fresh = False
        if os.path.isfile(fresh_path):
            with open(fresh_path, "rb") as fh:
                fresh = fh.read() == b"FRESH"
        check(
            "a later undo leaves a fresh file that shares an undone rename's name",
            fresh and "rock_Normal.png" not in _listing(folder),
            f"{_listing(folder)}",
        )

    def _sync_names_one_base():
        folder, mat = _case("sync")
        result = MatUtils.sync_material_names(
            mat, "stone", material_affix=("", "_MAT")
        )
        check(
            "sync names the material for the base",
            result["material"] == ("rock_MAT", "stone_MAT")
            and "stone_MAT" in bpy.data.materials,
            f"{result['material']}",
        )
        check(
            "...renames its texture set on disk, every tile",
            _listing(folder)
            == [
                "stone_Base_Color.1001.png",
                "stone_Base_Color.1002.png",
                "stone_Normal.png",
                "taken.png",
            ],
            f"{_listing(folder)}",
        )
        check(
            "...and names each image after its texture, in the image's own style",
            "stone_Normal.png" in bpy.data.images
            and "stone_Base_Color" in bpy.data.images
            and bpy.data.images["stone_Normal.png"].filepath.endswith(
                "stone_Normal.png"
            ),
            f"{[i.name for i in bpy.data.images]}",
        )

    def _sync_image_affix():
        _folder, mat = _case("sync_affix")
        MatUtils.sync_material_names(mat, "stone", image_affix=("", "_img"))
        check(
            "an image suffix names every image after its texture's stem",
            {"stone_Normal_img", "stone_Base_Color_img"}
            <= {i.name for i in bpy.data.images},
            f"{[i.name for i in bpy.data.images]}",
        )

    def _sync_rolls_back_a_failure_part_way():
        """A rename failing part-way through a sync (a file held open by
        another app: WinError 32) left the files renamed before it on their
        new names while the images, material and lightmap kept the old (review,
        2026-10-05). The done renames are put back before the error is raised,
        and the message says so."""
        from blendertk.mat_utils._mat_utils import _FileRenameUndo

        folder, mat = _case("sync_part_way")
        before = _listing(folder)
        paths = {img.name: _path(img.name) for img in bpy.data.images}
        scene = bpy.context.scene
        serial = scene.get(_FileRenameUndo.SERIAL_PROP)
        recorded = list(_FileRenameUndo._renames)
        real_rename = ptk.TiledPath.rename
        calls = []

        def locked(path, new_name, dry_run=False):
            if not dry_run:
                calls.append(new_name)
                if len(calls) == 2:  # the second file is held open
                    raise PermissionError(13, "in use by another process", path)
            return real_rename(path, new_name, dry_run=dry_run)

        message = ""
        with _mock.patch.object(ptk.TiledPath, "rename", side_effect=locked):
            try:
                MatUtils.sync_material_names(mat, "stone", material_affix=("", "_MAT"))
            except (ValueError, OSError) as error:
                message = str(error)
        check(
            "a sync failing part-way puts back the files it renamed",
            _listing(folder) == before
            and all(_same(_path(name), path) for name, path in paths.items())
            and "rock_MAT" in bpy.data.materials,
            f"{_listing(folder)}",
        )
        check("...and says so", "put back" in message, message)
        # Its renames and put-backs stayed on record, the scene's serial past
        # them, so a later undo replayed both on disk (and the redo branch the
        # first one dropped was gone while Blender kept it). Added: 2026-10-10
        check(
            "...and leaves no rename on record for an undo to replay",
            scene.get(_FileRenameUndo.SERIAL_PROP) == serial
            and _FileRenameUndo._renames == recorded,
            f"serial {scene.get(_FileRenameUndo.SERIAL_PROP)} (was {serial}); "
            f"{len(_FileRenameUndo._renames)} record(s) (were {len(recorded)})",
        )

    def _sync_refuses_a_collision():
        folder, mat = _case("sync_collision")
        _write(folder, "stone_Normal.png", b"OTHER")
        try:
            MatUtils.sync_material_names(mat, "stone", material_affix=("", "_MAT"))
            raised = False
        except ValueError:
            raised = True
        check(
            "sync refuses the lot when one rename would collide",
            raised
            and "rock_MAT" in bpy.data.materials
            and "rock_Base_Color.1001.png" in _listing(folder),
            f"raised={raised} {_listing(folder)}",
        )

    def _sync_dry_run():
        folder, mat = _case("sync_dry")
        plan = MatUtils.sync_material_names(mat, "stone", dry_run=True)
        check(
            "a dry run plans and changes nothing",
            plan["material"] == ("rock_MAT", "stone")
            and len(plan["textures"]) == 2
            and "rock_MAT" in bpy.data.materials
            and "rock_Normal.png" in _listing(folder),
            f"{plan}",
        )

    def _sync_own_set_only():
        """An environment cube beside the set is another set's map."""
        folder, mat = _case("sync_foreign")
        cube = _image("env_cube.dds", folder, "env_cube.dds")
        _write(folder, "env_cube.dds", b"CUBE")
        mat.node_tree.nodes.new("ShaderNodeTexImage").image = cube
        result = MatUtils.sync_material_names(
            mat, "stone", material_affix=("", "_MAT")
        )
        check(
            "sync follows the material's own texture set only",
            "env_cube.dds" in _listing(folder)
            and "stone_Normal.png" in _listing(folder)
            and "env_cube.dds" in bpy.data.images,
            f"{_listing(folder)}",
        )
        check(
            "...and reports the other set's map once",
            len([r for r in result["skipped"] if "env_cube.dds" in r]) == 1,
            f"{result['skipped']}",
        )

    def _sync_keeps_files_outside_the_project():
        folder, mat = _case("sync_outside")
        outside = os.path.join(tmp, "rename", "sync_outside_library")
        os.makedirs(outside, exist_ok=True)
        _write(outside, "rock_Roughness.png")
        rough = _image("rough_img", outside, "rock_Roughness.png")
        mat.node_tree.nodes.new("ShaderNodeTexImage").image = rough
        result = MatUtils.sync_material_names(
            mat, "stone", material_affix=("", "_MAT")
        )
        check(
            "sync leaves a file outside the project its name",
            _listing(outside) == ["rock_Roughness.png"],
            f"{_listing(outside)}",
        )
        check(
            "...names its image after the file it still reads",
            dict(result["images"]).get("rough_img") == "rock_Roughness"
            and "rock_Roughness" in bpy.data.images,
            f"{result['images']}",
        )
        check(
            "...reports it, and renames the project's own",
            any("rock_Roughness" in r for r in result["skipped"])
            and "stone_Normal.png" in _listing(folder),
            f"{result['skipped']}",
        )

    def _baked(folder):
        """Two sets' lightmaps bound by their markers: this set's
        ``rock_Lightmap_1.exr`` and another set's ``rockery_Lightmap.exr``."""
        maps = {"rock_GEO": "rock_Lightmap_1.exr", "rockery_GEO": "rockery_Lightmap.exr"}
        for name, map_name in maps.items():
            _write(folder, map_name, b"EXR")
            obj = bpy.data.objects.new(name, bpy.data.meshes.new(name))
            bpy.context.scene.collection.objects.link(obj)
            # The layer its marker names, at the second UV map: one an object
            # lacks, or holds elsewhere, is refused (lightmaps v3, 2026-11-07).
            obj.data.uv_layers.new(name="UVMap")
            obj.data.uv_layers.new(name="Lightmap")
            LightmapRecords._write_marker(
                obj,
                {"map": map_name, "uv_set": "Lightmap", "intensity": 1.0, "mode": "separated"},
            )
        LightmapRecords._save_folder_hints({n.lower(): folder for n in maps.values()})

    def _sync_takes_the_lightmap():
        folder, mat = _case("sync_lightmap")
        _baked(folder)
        before = _listing(folder)
        bpy.ops.ed.undo_push(message="before the sync")
        result = MatUtils.sync_material_names(
            mat, "stone", material_affix=("", "_MAT"), lightmaps=LightmapRecords
        )
        check(
            "sync takes the set's lightmap along",
            [(old, new) for _p, old, new in result["lightmaps"]]
            == [("rock_Lightmap_1.exr", "stone_Lightmap_1.exr")]
            and "stone_Lightmap_1.exr" in _listing(folder),
            f"{result['lightmaps']} {_listing(folder)}",
        )
        check(
            "...re-stamping the markers that bind it, and no other set's",
            LightmapRecords.lightmap_info("rock_GEO").get("map") == "stone_Lightmap_1.exr"
            and "rockery_Lightmap.exr" in _listing(folder),
            f"{LightmapRecords.lightmap_info('rock_GEO')}",
        )
        bpy.ops.ed.undo()
        check(
            "one undo puts the whole sync back: files, marker and material",
            _listing(folder) == before
            and LightmapRecords._marker_info("rock_GEO").get("map")
            == "rock_Lightmap_1.exr"
            and "rock_MAT" in bpy.data.materials,
            f"{_listing(folder)} {LightmapRecords._marker_info('rock_GEO')}",
        )

    def _sync_without_records():
        folder, mat = _case("sync_no_records")
        _baked(folder)
        result = MatUtils.sync_material_names(mat, "stone")
        check(
            "without the lightmap records the lightmap stays",
            result["lightmaps"] == []
            and "rock_Lightmap_1.exr" in _listing(folder)
            and LightmapRecords.lightmap_info("rock_GEO").get("map")
            == "rock_Lightmap_1.exr",
            f"{result['lightmaps']}",
        )

    def _rename_lightmap_restamps():
        folder, _mat = _case("rename_lightmap")
        _baked(folder)
        os.rename(
            os.path.join(folder, "rock_Lightmap_1.exr"),
            os.path.join(folder, "pebble_Lightmap_1.exr"),
        )
        count = LightmapRecords.rename_lightmap(
            "rock_Lightmap_1.exr", "pebble_Lightmap_1.exr"
        )
        deps = {d["map"]: d for d in LightmapRecords.lightmap_dependencies(walk=False)}
        check(
            "rename_lightmap re-stamps every marker naming the map",
            count == 1 and "rock_Lightmap_1.exr" not in deps,
            f"{count} {sorted(deps)}",
        )
        check(
            "...and its folder record: the renamed file resolves",
            bool(deps.get("pebble_Lightmap_1.exr", {}).get("path")),
            f"{deps.get('pebble_Lightmap_1.exr')}",
        )
        record = LightmapRecords._record()
        check(
            "...and the manifest the deliverable ships names it",
            record is not None
            and "pebble_Lightmap_1.exr" in record.text
            and "rock_Lightmap_1.exr" not in record.text,
            record.text if record is not None else "no record",
        )
        check(
            "an unknown map re-stamps nothing",
            LightmapRecords.rename_lightmap("nothing.exr", "x.exr") == 0,
        )

    # -- the editor's engine: what the shared panel's cells and row menu call --
    #: Keep Names In Sync's affixes as the panel hands them over:
    #: (material affix, image affix).
    SYNC = (("", "_MAT"), ("", ""))

    class _Said:
        """A lent logger: what the editor reports, as (level, message)."""

        def __init__(self):
            self.lines = []

        def __getattr__(self, level):
            return lambda message, *_a, **_k: self.lines.append((level, str(message)))

        def log_group(self, title, items, level="info"):
            self.lines.append((level, "\n".join([str(title), *map(str, items)])))

    def _editor():
        editor = TexturePathEditor()
        said = _Said()
        editor.active_logger = said
        return editor, said

    def _context(image_name, material="rock_MAT"):
        return {"file_node": image_name, "shader_node": material}

    def _editor_is_file_rename():
        folder, _mat = _case("panel_is_rename")
        editor, _said = _editor()
        stored = os.path.join(folder, "rock_Normal.png")
        check(
            "a path edit to a free name in the same folder is a rename",
            editor.is_file_rename(stored, os.path.join(folder, "new.png")),
        )
        check(
            "...a path to an existing file is a repoint",
            not editor.is_file_rename(stored, os.path.join(folder, "taken.png")),
        )
        check(
            "...and so is a path into another folder",
            not editor.is_file_rename(stored, os.path.join(folder, "sub", "new.png")),
        )

    def _editor_path_edit_outside_the_project():
        """Outside the project a name-only path edit repoints: another project
        may read that file, so it keeps its name."""
        folder, _mat = _case("panel_outside", project=False)
        elsewhere = os.path.join(tmp, "rename", "panel_outside_project")
        os.makedirs(elsewhere, exist_ok=True)
        btk.EnvUtils.set_current_workspace(elsewhere)
        editor, _said = _editor()
        typed = os.path.join(folder, "stone_Normal.png")
        outcome = editor.apply_path_edit("rock_Normal.png", typed)
        check(
            "a path edit outside the project renames nothing on disk",
            outcome == "repathed"
            and "rock_Normal.png" in _listing(folder)
            and "stone_Normal.png" not in _listing(folder),
            f"{outcome} {_listing(folder)}",
        )
        check(
            "...and repoints the image",
            _same(_path("rock_Normal.png"), typed),
            _path("rock_Normal.png"),
        )

    def _editor_path_edit_renames():
        folder, _mat = _case("panel_path_rename")
        editor, _said = _editor()
        outcome = editor.apply_path_edit(
            "rock_Normal.png", os.path.join(folder, "stone_Normal.png")
        )
        check(
            "a name-only path edit inside the project renames the file",
            outcome == "renamed"
            and "stone_Normal.png" in _listing(folder)
            and "rock_Normal.png" not in _listing(folder)
            and _same(_path("rock_Normal.png"), os.path.join(folder, "stone_Normal.png")),
            f"{outcome} {_listing(folder)}",
        )

    def _editor_rename_file():
        folder, _mat = _case("panel_rename")
        editor, _said = _editor()
        ok = editor.rename_texture(_context("rock_Normal.png"), "stone_Normal.png")
        check(
            "Rename File renames on disk and repoints",
            ok
            and "stone_Normal.png" in _listing(folder)
            and _same(_path("rock_Normal.png"), os.path.join(folder, "stone_Normal.png")),
            f"{ok} {_listing(folder)}",
        )
        check("...with sync off the material stays", "rock_MAT" in bpy.data.materials)
        try:
            editor.rename_texture(_context("rock_Normal.png"), "taken.png")
            refused = ""
        except (ValueError, OSError) as error:
            refused = str(error)
        check(
            "a refused name changes nothing and says why",
            "taken.png" in refused and "stone_Normal.png" in _listing(folder),
            refused,
        )

    def _editor_browse_for_folder():
        """Browse on several rows: each repointed to its same-named file there."""
        folder, _mat = _case("panel_folder")
        moved = os.path.join(folder, "moved")
        os.makedirs(moved)
        _write(moved, "rock_Normal.png")
        editor, _said = _editor()
        editor.set_texture_directory(["rock_Normal.png", "rock_Base_Color"], moved)
        check(
            "Browse on several rows repoints each to its same-named file there",
            _same(_path("rock_Normal.png"), os.path.join(moved, "rock_Normal.png")),
            _path("rock_Normal.png"),
        )
        check(
            "...and a texture the folder does not hold keeps its path",
            _same(
                _path("rock_Base_Color"),
                os.path.join(folder, "rock_Base_Color.<UDIM>.png"),
            ),
            _path("rock_Base_Color"),
        )

    def _editor_revert_lightmap_row():
        """A lightmap row's delete reverts the objects the map binds; the map
        stays on disk."""
        folder, _mat = _case("panel_delete")
        _baked(folder)
        dep = next(
            d
            for d in LightmapRecords.lightmap_dependencies(walk=False)
            if d["map"] == "rock_Lightmap_1.exr"
        )
        editor, _said = _editor()
        objects, kept = editor.lightmap_revert_scope([dep])
        check(
            "a lightmap row's revert scope is the objects its marker binds",
            objects == ["rock_GEO"] and kept == [],
            f"{objects} {kept}",
        )
        editor.revert_lightmaps(objects)
        check(
            "...and reverting clears the marker, leaving the map on disk",
            not LightmapRecords.lightmap_info("rock_GEO")
            and "rock_Lightmap_1.exr" in _listing(folder),
            f"{LightmapRecords.lightmap_info('rock_GEO')}",
        )

    def _editor_sync_whole_material():
        folder, _mat = _case("panel_sync")
        editor, _said = _editor()
        editor.rename_texture(_context("rock_Normal.png"), "stone_Normal.png", sync=SYNC)
        check(
            "with sync on a new base renames the whole material",
            "stone_MAT" in bpy.data.materials
            and _listing(folder)
            == [
                "stone_Base_Color.1001.png",
                "stone_Base_Color.1002.png",
                "stone_Normal.png",
                "taken.png",
            ],
            f"{_listing(folder)}",
        )

    def _editor_sync_new_map_type():
        """The base is unchanged by a new map type: the file is renamed alone."""
        folder, _mat = _case("panel_sync_map_type")
        editor, said = _editor()
        ok = editor.rename_texture(_context("rock_Normal.png"), "rock_Bump.png", sync=SYNC)
        check(
            "with sync on a new map type renames that file alone",
            ok
            and "rock_Bump.png" in _listing(folder)
            and "rock_MAT" in bpy.data.materials
            and "rock_Base_Color.1001.png" in _listing(folder),
            f"{ok} {_listing(folder)}",
        )
        check(
            "...and says so",
            any("renamed alone" in message for _level, message in said.lines),
            f"{said.lines}",
        )

    def _editor_sync_other_set():
        folder, mat = _case("panel_sync_other")
        cube = _image("env_cube.dds", folder, "env_cube.dds")
        _write(folder, "env_cube.dds", b"CUBE")
        mat.node_tree.nodes.new("ShaderNodeTexImage").image = cube
        editor, _said = _editor()
        editor.rename_texture(_context("env_cube.dds"), "studio_env.dds", sync=SYNC)
        check(
            "with sync on another set's map is renamed alone",
            "studio_env.dds" in _listing(folder)
            and "rock_MAT" in bpy.data.materials
            and "rock_Normal.png" in _listing(folder),
            f"{_listing(folder)}",
        )

    def _editor_sync_image_cells():
        folder, mat = _case("panel_sync_cells")
        cube = _image("env_cube.dds", folder, "env_cube.dds")
        _write(folder, "env_cube.dds", b"CUBE")
        mat.node_tree.nodes.new("ShaderNodeTexImage").image = cube
        editor, _said = _editor()
        editor.rename_file_node("env_cube.dds", "studio_env", shader="rock_MAT", sync=SYNC)
        check(
            "another set's image renamed in its cell is renamed alone",
            "studio_env" in bpy.data.images
            and "rock_MAT" in bpy.data.materials
            and "env_cube.dds" in _listing(folder),
            f"{[i.name for i in bpy.data.images]}",
        )
        editor.rename_file_node(
            "rock_Normal.png", "stone_Normal.png", shader="rock_MAT", sync=SYNC
        )
        check(
            "an image of the set given a new base renames the whole material",
            "stone_MAT" in bpy.data.materials
            and "stone_Normal.png" in _listing(folder)
            and "stone_Base_Color.1001.png" in _listing(folder),
            f"{_listing(folder)}",
        )

    def _editor_material_cell():
        folder, _mat = _case("panel_material")
        editor, _said = _editor()
        editor.rename_shader("rock_MAT", "boulder_MAT")
        check(
            "with sync off the material cell renames the material alone",
            "boulder_MAT" in bpy.data.materials and "rock_Normal.png" in _listing(folder),
            f"{[m.name for m in bpy.data.materials]}",
        )
        editor.rename_shader("boulder_MAT", "stone_MAT", sync=SYNC)
        check(
            "with sync on it renames the material's set to the new base",
            "stone_MAT" in bpy.data.materials and "stone_Normal.png" in _listing(folder),
            f"{_listing(folder)}",
        )

    def _editor_rows():
        """A row per image: its one material is the cell that renames it; an
        image several materials read names none (the cell is locked)."""
        folder, mat = _case("panel_rows")
        shared = _image("shared.png", folder, "taken.png")
        mat.node_tree.nodes.new("ShaderNodeTexImage").image = shared
        other = btk.create_mat("standard", name="other_MAT")
        other.node_tree.nodes.new("ShaderNodeTexImage").image = shared
        editor, _said = _editor()
        rows = {row["file_node"]: row for row in editor.rows()}
        check(
            "an image of one material: that material, editable",
            rows["rock_Normal.png"]["shader_node"] == "rock_MAT"
            and rows["rock_Normal.png"]["shader_editable"]
            and rows["rock_Normal.png"]["exists"],
            f"{rows.get('rock_Normal.png')}",
        )
        check(
            "an image of two materials: both listed, none renamed by its cell",
            rows["shared.png"]["shader_node"] == ""
            and not rows["shared.png"]["shader_editable"]
            and sorted(rows["shared.png"]["materials"]) == ["other_MAT", "rock_MAT"],
            f"{rows.get('shared.png')}",
        )

    def _linked_refuses():
        """What a linked library brings is its library's: a rename here would leave
        it reading nothing (its path and marker are the library's to change)."""
        bpy.ops.wm.read_factory_settings(use_empty=True)
        lib_dir = os.path.join(tmp, "rename", "linked_library")
        os.makedirs(lib_dir, exist_ok=True)
        _write(lib_dir, "crate_Normal.png")
        _write(lib_dir, "crate_Lightmap.exr", b"EXR")
        img = _image("crate_Normal.png", lib_dir, "crate_Normal.png")
        mat = btk.create_mat("standard", name="crate_MAT")
        mat.node_tree.nodes.new("ShaderNodeTexImage").image = img
        mat.use_fake_user = True
        obj = bpy.data.objects.new("crate_GEO", bpy.data.meshes.new("crate_GEO"))
        bpy.context.scene.collection.objects.link(obj)
        LightmapRecords._write_marker(obj, {"map": "crate_Lightmap.exr"})
        lib_file = os.path.join(lib_dir, "library.blend")
        bpy.ops.wm.save_as_mainfile(filepath=lib_file)
        bpy.ops.wm.read_factory_settings(use_empty=True)
        btk.EnvUtils.set_current_workspace(lib_dir)  # its files are this project's
        with bpy.data.libraries.load(lib_file, link=True) as (_src, dst):
            dst.materials = ["crate_MAT"]
            dst.objects = ["crate_GEO"]
        linked = bpy.data.materials.get("crate_MAT")
        before = _listing(lib_dir)
        refused = []
        for name, call in (
            ("sync", lambda: MatUtils.sync_material_names(linked, "box")),
            (
                "rename",
                lambda: MatUtils.rename_texture_file(
                    os.path.join(lib_dir, "crate_Normal.png"), "box_Normal.png"
                ),
            ),
            (
                "lightmap",
                lambda: LightmapRecords.rename_lightmap(
                    "crate_Lightmap.exr", "box_Lightmap.exr"
                ),
            ),
        ):
            try:
                call()
            except ValueError:
                refused.append(name)
        check(
            "a linked material, a texture a linked image reads and a map a linked "
            "marker names each refuse",
            linked is not None
            and linked.library is not None
            and refused == ["sync", "rename", "lightmap"]
            and _listing(lib_dir) == before,
            f"{refused} {_listing(lib_dir)}",
        )
        dep = {
            "map": "crate_Lightmap.exr",
            "objects": ["crate_GEO"],
            "path": os.path.join(lib_dir, "crate_Lightmap.exr"),
        }
        editor, _said = _editor()
        try:
            editor.rename_texture({"lightmap": dep}, "box_Lightmap.exr")
            renamed = "renamed"
        except ValueError as error:
            renamed = str(error)
        objects, kept = editor.lightmap_revert_scope([dep])
        check(
            "the editor refuses to rename or revert a linked library's lightmap",
            "linked" in renamed
            and objects == []
            and kept == ["crate_GEO"]
            and _listing(lib_dir) == before
            and LightmapRecords._marker_info("crate_GEO").get("map")
            == "crate_Lightmap.exr",
            f"{renamed} {objects} {kept}",
        )

    # 15. UDIM tile sets get rows (2026-10-05). get_image_records listed FILE
    # images only, so a TILED image -- one row per set in mayatk's editor, its
    # existence judged over its tiles -- was invisible to the panel and to every
    # path command, and the commands that did meet one (an explicit selection)
    # read its <UDIM> path as missing and repathed it without moving a tile.
    def _udim_case(label):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        folder = os.path.join(tmp, "udim", label)
        os.makedirs(folder, exist_ok=True)
        btk.EnvUtils.set_current_workspace(folder)
        return folder

    def _tiled(folder, base="rock_Base_Color", name=None):
        """A TILED image over real PNG tiles 1001-1002 in *folder*: Blender
        spells its path as the <UDIM> pattern."""
        paths = [write_png(os.path.join(folder, f"{base}.{n}.png")) for n in (1001, 1002)]
        img = bpy.data.images.load(paths[0], check_existing=False)
        img.source = "TILED"
        if name:
            img.name = name
        return img

    def _udim_rows():
        folder = _udim_case("rows")
        img = _tiled(folder)
        gone_dir = os.path.join(folder, "gone_src")
        gone = _tiled(gone_dir, base="gone_Normal", name="gone_Normal")
        shutil.rmtree(gone_dir)  # every tile of this set deleted
        records = {r["name"]: r for r in btk.get_image_records()}
        check(
            "a TILED image gets one row, its path the set's pattern",
            img.name in records
            and records[img.name]["filepath"].endswith("rock_Base_Color.<UDIM>.png"),
            f"{sorted(records)}",
        )
        check(
            "...present when its tiles are on disk, missing when none is",
            records.get(img.name, {}).get("exists") is True
            and records.get(gone.name, {}).get("exists") is False,
            f"{[(n, r['exists']) for n, r in records.items()]}",
        )

    def _udim_resolve_missing_never_flattens():
        """Resolve Missing rebinds to ONE file: a set must never be flattened
        to a lone tile that matched its stem (mayatk skips token paths)."""
        folder = _udim_case("resolve")
        lost_dir = os.path.join(folder, "lost")
        img = _tiled(lost_dir, name="lost_set")
        stored = img.filepath
        shutil.rmtree(lost_dir)
        found = os.path.join(folder, "found")
        write_png(os.path.join(found, "rock_Base_Color.1001.png"))  # a lone tile
        n = btk.resolve_missing_textures(found, stem=True, texture=True, fuzzy=True)
        check(
            "Resolve Missing never rebinds a tile set to one tile",
            n == 0 and img.filepath == stored,
            f"n={n} {img.filepath}",
        )

    def _udim_set_directory():
        folder = _udim_case("set_dir")
        img = _tiled(folder)
        dest = os.path.join(folder, "dest")
        n = btk.set_texture_directory([img], dest, mode="copy")
        tiles = ["rock_Base_Color.1001.png", "rock_Base_Color.1002.png"]
        check(
            "Set Directory (copy) copies every tile of a set",
            n == 1 and os.path.isdir(dest) and _listing(dest) == tiles,
            f"n={n} {_listing(dest) if os.path.isdir(dest) else 'no folder'}",
        )
        check(
            "...and repoints the set's pattern there",
            _same(_abspath(img), os.path.join(dest, "rock_Base_Color.<UDIM>.png")),
            _abspath(img),
        )
        moved = os.path.join(folder, "moved")
        n = btk.set_texture_directory([img], moved, mode="move")
        check(
            "...and a move takes every tile along, whole",
            n == 1
            and os.path.isdir(moved)
            and _listing(moved) == tiles
            and _listing(dest) == [],
            f"n={n} {_listing(dest)}",
        )

    def _udim_set_lands_whole_or_not():
        """Tiles were copied one by one and a refused tile returned "skip",
        leaving the tiles copied before it in the destination -- foreign to the
        same-named set already there (review, 2026-10-05)."""
        folder = _udim_case("whole_or_not")
        img = _tiled(os.path.join(folder, "src"))
        pattern = os.path.join(folder, "src", "rock_Base_Color.<UDIM>.png")
        dest = os.path.join(folder, "dest")
        os.makedirs(dest)
        _write(dest, "rock_Base_Color.1002.png", b"ANOTHER SET")
        n = btk.set_texture_directory([img], dest, mode="copy")
        check(
            "a set one tile of which is refused copies none of its tiles",
            n == 0
            and _listing(dest) == ["rock_Base_Color.1002.png"]
            and _same(_abspath(img), pattern),
            f"n={n} {_listing(dest)}",
        )
        dest2 = os.path.join(folder, "dest2")
        real_copy = shutil.copy2
        calls = []

        def flaky_copy(src, dst, *args, **kwargs):
            calls.append(src)
            if len(calls) == 2:  # the second tile fails
                raise OSError("disk full")
            return real_copy(src, dst, *args, **kwargs)

        with _mock.patch("shutil.copy2", flaky_copy):
            n = btk.set_texture_directory([img], dest2, mode="copy")
        check(
            "...and a copy failing part-way takes back the tiles it wrote",
            n == 0
            and (not os.path.isdir(dest2) or _listing(dest2) == [])
            and _same(_abspath(img), pattern),
            f"n={n} {_listing(dest2) if os.path.isdir(dest2) else 'no folder'}",
        )

    def _udim_normalize():
        folder = _udim_case("normalize")
        img = _tiled(os.path.join(tmp, "udim", "normalize_external"))
        project = os.path.join(folder, "sourceimages")
        moved = btk.normalize_texture_paths("copy", project_dir=project, images=[img])
        check(
            "Normalize Paths (copy) brings every tile of an external set in",
            moved == 1
            and os.path.isdir(project)
            and len(_listing(project)) == 2
            and _same(_abspath(img), os.path.join(project, "rock_Base_Color.<UDIM>.png")),
            f"moved={moved} {_abspath(img)}",
        )

    def _udim_find_and_copy():
        folder = _udim_case("find_copy")
        img = _tiled(os.path.join(folder, "src"))
        dest = os.path.join(folder, "dest")
        n = int(bool(find_copy([img], None, dest)))
        check(
            "Find & Copy relocates a set that resolves, every tile",
            n == 1
            and os.path.isdir(dest)
            and len(_listing(dest)) == 2
            and _same(_abspath(img), os.path.join(dest, "rock_Base_Color.<UDIM>.png")),
            f"n={n} {_abspath(img)}",
        )
        lost_dir = os.path.join(folder, "lost")
        lost = _tiled(lost_dir, base="lost_Normal", name="lost_Normal")
        archive = os.path.join(folder, "archive", "deep")
        os.makedirs(archive)
        for name in os.listdir(lost_dir):
            shutil.move(os.path.join(lost_dir, name), archive)
        dest2 = os.path.join(folder, "dest2")
        n = int(bool(find_copy([lost], os.path.join(folder, "archive"), dest2)))
        check(
            "...and finds a missing set by its pattern, every tile",
            n == 1
            and os.path.isdir(dest2)
            and _listing(dest2) == ["lost_Normal.1001.png", "lost_Normal.1002.png"]
            and _same(_abspath(lost), os.path.join(dest2, "lost_Normal.<UDIM>.png")),
            f"n={n} {_abspath(lost)}",
        )

    def _udim_editor():
        folder = _udim_case("panel")
        img = _tiled(folder)
        editor, _said = _editor()
        check(
            "the editor reads a set whose tiles are there as resolving",
            editor.unresolved_file_nodes([img.name]) == [],
        )
        editor.set_texture_path(
            img.name, os.path.join(folder, "rock_Base_Color.1002.png"), relative=True
        )
        check(
            "Browse for File on a set, picking one tile, keeps the set",
            img.filepath.endswith("rock_Base_Color.<UDIM>.png"),
            img.filepath,
        )

    # 16. Set Directory's Allow Missing Targets (mayatk's, 2026-08-25): the path
    # pass repathed every image whether or not the folder held its file, which
    # only spelled a breakage differently. Without the option such an image
    # keeps its path, and the panel says why. Added: 2026-10-05
    def _set_directory_allow_missing():
        folder = _udim_case("allow_missing")
        img = bpy.data.images.load(write_png(os.path.join(folder, "wood_DIFF.png")))
        empty = os.path.join(folder, "empty")
        os.makedirs(empty)
        n = btk.set_texture_directory([img], empty)
        check(
            "Set Directory leaves an image the folder does not hold on its path",
            n == 0 and _same(_abspath(img), os.path.join(folder, "wood_DIFF.png")),
            f"n={n} {_abspath(img)}",
        )
        n = btk.set_texture_directory([img], empty, allow_missing=True)
        check(
            "...unless Allow Missing Targets asks for it",
            n == 1 and _same(_abspath(img), os.path.join(empty, "wood_DIFF.png")),
            f"n={n} {_abspath(img)}",
        )

    def _editor_allow_missing_option():
        folder = _udim_case("allow_missing_panel")
        img = bpy.data.images.load(write_png(os.path.join(folder, "wood_DIFF.png")))
        empty = os.path.join(folder, "empty")
        os.makedirs(empty)
        editor, said = _editor()
        n = editor.set_texture_directory([img.name], empty)
        check(
            "the editor's Set Directory leaves it, and says why",
            n == 0
            and _same(_abspath(img), os.path.join(folder, "wood_DIFF.png"))
            and any("Allow Missing Targets" in message for _level, message in said.lines),
            f"{said.lines}",
        )
        editor.set_texture_directory([img.name], empty, allow_missing=True)
        check(
            "...and repoints it with Allow Missing Targets on, recording the old path",
            _same(_abspath(img), os.path.join(empty, "wood_DIFF.png"))
            and bool(editor.previous_paths.get(img.name)),
            _abspath(img),
        )

    # 17. Set Directory's Move guards (BACKLOG 2026-10-23, S1; mirror of
    # mayatk's): copy / move is a flat ptk.FileCollect, so a move takes a
    # source away only once its copy compares whole. Added: 2026-10-31
    def _bytes(path):
        try:
            with open(path, "rb") as fh:
                return fh.read()
        except OSError:
            return None

    def _source(folder, sub, name, data):
        """*data* written to ``folder/sub/name`` and an image reading it."""
        os.makedirs(os.path.join(folder, sub), exist_ok=True)
        path = _write(os.path.join(folder, sub), name, data)
        return path, _image(f"{sub}_{name}", os.path.dirname(path), name)

    def _set_directory_move_same_size():
        folder = _udim_case("move_same_size")
        os.makedirs(os.path.join(folder, "dest"))
        theirs = _write(os.path.join(folder, "dest"), "wood.tga", b"THEIRS!!")
        src, img = _source(folder, "ext", "wood.tga", b"OURS!!!!")
        editor, _said = _editor()
        n = editor.set_texture_directory(
            [img.name], os.path.dirname(theirs), relocate_mode="move"
        )
        check(
            "Set Directory (move) never takes a same-size different file for its copy",
            n == 0
            and _bytes(src) == b"OURS!!!!"
            and _bytes(theirs) == b"THEIRS!!"
            and _same(_abspath(img), src),
            f"n={n} {_abspath(img)} src={_bytes(src)}",
        )

    def _set_directory_move_alias():
        folder = _udim_case("move_alias")
        src, img = _source(folder, "real", "metal.png", b"ONLY COPY")
        alias = os.path.join(folder, "alias")
        remove = ptk.TestSandbox.link_folder(alias, os.path.dirname(src))
        if remove is None:
            check("...through a link: SKIPPED, no folder link can be made here", True)
            return
        try:
            editor, _said = _editor()
            n = editor.set_texture_directory([img.name], alias, relocate_mode="move")
            check(
                "...nor deletes the only copy through an alias of its own folder",
                n == 1
                and _bytes(src) == b"ONLY COPY"
                and _same(_abspath(img), os.path.join(alias, "metal.png"))
                and _bytes(_abspath(img)) == b"ONLY COPY",
                f"n={n} {_abspath(img)} src={_bytes(src)}",
            )
        finally:
            remove()

    def _set_directory_move_shared():
        folder = _udim_case("move_shared")
        src, first = _source(folder, "ext", "stone.png", b"STONE")
        second = _image("stone_b", os.path.dirname(src), "stone.png")
        dest = os.path.join(folder, "dest")
        editor, _said = _editor()
        n = editor.set_texture_directory(
            [first.name, second.name], dest, relocate_mode="move"
        )
        check(
            "...repaths every image of the batch reading one file",
            n == 2
            and not os.path.exists(src)
            and all(
                _same(_abspath(i), os.path.join(dest, "stone.png"))
                and _bytes(_abspath(i)) == b"STONE"
                for i in (first, second)
            ),
            f"n={n} {_abspath(first)} {_abspath(second)}",
        )

    def _set_directory_move_outside_reader():
        folder = _udim_case("move_outside")
        src, moved = _source(folder, "ext", "moss.png", b"MOSS")
        outside = _image("moss_outside", os.path.dirname(src), "moss.png")
        editor, _said = _editor()
        n = editor.set_texture_directory(
            [moved.name], os.path.join(folder, "dest"), relocate_mode="move"
        )
        check(
            "...copies a file an image outside the batch still reads",
            n == 1
            and _bytes(src) == b"MOSS"
            and _same(_abspath(outside), src)
            and _bytes(_abspath(moved)) == b"MOSS",
            f"n={n} src={_bytes(src)} {_abspath(moved)}",
        )

    def _set_directory_move_namesakes():
        folder = _udim_case("move_namesakes")
        _wood_src, wood = _source(folder, "wood", "diffuse.tga", b"WOOD")
        _metal_src, metal = _source(folder, "metal", "diffuse.tga", b"METL")
        editor, _said = _editor()
        editor.set_texture_directory(
            [wood.name, metal.name], os.path.join(folder, "one"), relocate_mode="move"
        )
        check(
            "...never rebinds one namesake of the batch to another",
            _bytes(_abspath(wood)) == b"WOOD" and _bytes(_abspath(metal)) == b"METL",
            f"{_abspath(wood)} {_abspath(metal)}",
        )

    def _set_directory_brings_a_file_up():
        folder = _udim_case("move_below")
        target = os.path.join(folder, "flat")
        src, img = _source(target, "sub", "rock.png", b"ROCK")
        editor, _said = _editor()
        n = editor.set_texture_directory([img.name], target, relocate_mode="move")
        check(
            "...and brings a file in a folder below the target up to it (flat)",
            n == 1
            and not os.path.exists(src)
            and _same(_abspath(img), os.path.join(target, "rock.png"))
            and _bytes(_abspath(img)) == b"ROCK",
            f"n={n} {_abspath(img)}",
        )

    def _normalize_move_outside_reader():
        """Normalize Paths' move took the external file away as soon as the
        batch's image was staged: an image outside the batch reading it was
        left on a deleted path (mayatk's twin, BACKLOG 2026-10-31)."""
        folder = _udim_case("normalize_move_outside")
        src, moved = _source(folder, "ext", "shared_out.png", b"SHARED")
        outside = _image("shared_outside", os.path.dirname(src), "shared_out.png")
        project = os.path.join(folder, "sourceimages")
        n = btk.normalize_texture_paths("move", project_dir=project, images=[moved])
        check(
            "Normalize Paths (move) leaves a file an image outside the batch reads",
            n == 1
            and _bytes(src) == b"SHARED"
            and _same(_abspath(outside), src)
            and _same(_abspath(moved), os.path.join(project, "shared_out.png"))
            and _bytes(_abspath(moved)) == b"SHARED",
            f"n={n} src={_bytes(src)} {_abspath(moved)}",
        )
        n = btk.normalize_texture_paths("move", project_dir=project, images=[outside])
        check(
            "...and takes it once its last reader is repointed",
            n == 1
            and not os.path.exists(src)
            and _same(_abspath(outside), os.path.join(project, "shared_out.png")),
            f"n={n} {_abspath(outside)}",
        )

    def _repoint_takes_every_reader():
        """``repoint``: a texture-file tool's result takes the source's place (the Color Swap's Use the Result in the
        Scene): every image reading the source reads the result, the rest keep theirs (mayatk's twin)."""
        reset()
        source = write_png(os.path.join(tmp, "repoint", "tools_BaseColor.png"), size=4)
        result = write_png(os.path.join(tmp, "repoint", "tools_BaseColor_swapped.png"), size=6)
        other = write_png(os.path.join(tmp, "repoint", "other.png"), size=8)
        one = bpy.data.images.load(source)
        two = bpy.data.images.load(source, check_existing=False)
        keep = bpy.data.images.load(other)
        editor = btk.TexturePathEditor()
        n = editor.repoint(source, result)
        check(
            "repoint: every image that read the source reads the result",
            n == 2 and samepath(_abspath(one), result) and samepath(_abspath(two), result),
            f"n={n} {_abspath(one)} {_abspath(two)}",
        )
        check("...another image keeps its own", samepath(_abspath(keep), other), _abspath(keep))
        check("...a path nothing reads changes nothing", editor.repoint(os.path.join(tmp, "repoint", "none.png"), result) == 0)

        # All or none (mayatk's twin): an image that refuses leaves every reader on the source.
        reset()
        first = bpy.data.images.load(source)
        second = bpy.data.images.load(source, check_existing=False)
        editor = btk.TexturePathEditor()
        repath, refused = editor.set_texture_path, []

        def _refusing(node, path, relative=False):
            if not refused and samepath(path, result) and samepath(_abspath(first), result):
                refused.append(node)  # the second image, once the first has changed
                raise RuntimeError("refused")
            return repath(node, path, relative=relative)

        raised = False
        with _mock.patch.object(editor, "set_texture_path", _refusing):
            try:
                editor.repoint(source, result)
            except RuntimeError:
                raised = True
        check(
            "repoint: a refusal is raised and every reader still reads the source",
            raised and samepath(_abspath(first), source) and samepath(_abspath(second), source),
            f"raised={raised} {_abspath(first)} {_abspath(second)}",
        )

        # One undo step: each image's own repath step collapses into repoint's.
        reset()
        for name in ("undo_one", "undo_two"):
            bpy.data.images.load(source, check_existing=False).name = name
        bpy.ops.ed.undo_push(message="baseline")
        bpy.data.images["undo_one"]["prev"] = 1
        bpy.ops.ed.undo_push(message="previous op")
        btk.TexturePathEditor().repoint(source, result)

        def _reading(path):
            return all(samepath(_abspath(bpy.data.images[n]), path) for n in ("undo_one", "undo_two"))

        changed = _reading(result)
        bpy.ops.ed.undo()
        check(
            "repoint: one undo puts every reader back and keeps the edit before it",
            changed and _reading(source) and "prev" in bpy.data.images["undo_one"].keys(),
            f"changed={changed} back={_reading(source)} prev={'prev' in bpy.data.images['undo_one'].keys()}",
        )

    def _repoint_rereads_a_source_written_over():
        """``repoint`` of a file onto itself (the Color Swap's result saved over its source): nothing is repointed.
        Each image reads the file again, its stored path as written, and no undo step is pushed: undoing one would
        bring nothing back (mayatk's twin)."""
        reset()
        source = write_png(os.path.join(tmp, "reread", "tools_BaseColor.png"), size=4)
        image = bpy.data.images.load(source)
        image.name = "reread_one"
        stored, seen = image.filepath, image.size[0]
        write_png(source, size=6)
        stale = image.size[0]  # Blender reads a file once
        bpy.ops.ed.undo_push(message="baseline")
        bpy.data.images["reread_one"]["prev"] = 1
        bpy.ops.ed.undo_push(message="previous op")
        n = btk.TexturePathEditor().repoint(source, source)
        image = bpy.data.images["reread_one"]
        check(
            "repoint onto itself: the image reads the file again",
            n == 1 and (seen, stale, image.size[0]) == (4, 4, 6),
            f"n={n} seen={seen} stale={stale} now={image.size[0]}",
        )
        check("...its stored path as written", image.filepath == stored, f"{stored} -> {image.filepath}")
        bpy.ops.ed.undo()
        check(
            "...and no undo step: one undo takes back the edit before it",
            "prev" not in bpy.data.images["reread_one"].keys(),
            f"keys={list(bpy.data.images['reread_one'].keys())}",
        )

    for _name, _body in (
        ("repoint takes every reader", _repoint_takes_every_reader),
        ("repoint rereads a source written over", _repoint_rereads_a_source_written_over),
        ("rename repoints every reader", _rename_repoints_every_reader),
        ("rename keeps the spelling", _rename_keeps_the_spelling),
        ("rename a tile set", _rename_a_tile_set),
        ("rename refuses a collision", _rename_refuses_a_collision),
        ("rename follows undo", _rename_follows_undo),
        ("an undone rename stays undone", _undone_rename_stays_undone),
        ("sync rolls back a failure part-way", _sync_rolls_back_a_failure_part_way),
        ("sync names one base", _sync_names_one_base),
        ("sync image affix", _sync_image_affix),
        ("sync refuses a collision", _sync_refuses_a_collision),
        ("sync dry run", _sync_dry_run),
        ("sync own set only", _sync_own_set_only),
        ("sync outside the project", _sync_keeps_files_outside_the_project),
        ("sync takes the lightmap", _sync_takes_the_lightmap),
        ("sync without records", _sync_without_records),
        ("rename_lightmap", _rename_lightmap_restamps),
        ("editor is file rename", _editor_is_file_rename),
        ("editor path edit outside the project", _editor_path_edit_outside_the_project),
        ("editor path edit renames", _editor_path_edit_renames),
        ("editor rename file", _editor_rename_file),
        ("editor browse for folder", _editor_browse_for_folder),
        ("editor revert lightmap row", _editor_revert_lightmap_row),
        ("editor sync whole material", _editor_sync_whole_material),
        ("editor sync new map type", _editor_sync_new_map_type),
        ("editor sync other set", _editor_sync_other_set),
        ("editor sync image cells", _editor_sync_image_cells),
        ("editor material cell", _editor_material_cell),
        ("editor rows", _editor_rows),
        ("linked refuses", _linked_refuses),
        ("udim rows", _udim_rows),
        ("udim resolve missing", _udim_resolve_missing_never_flattens),
        ("udim set directory", _udim_set_directory),
        ("udim set lands whole or not", _udim_set_lands_whole_or_not),
        ("udim normalize", _udim_normalize),
        ("udim find and copy", _udim_find_and_copy),
        ("udim editor", _udim_editor),
        ("set directory allow missing", _set_directory_allow_missing),
        ("editor allow missing option", _editor_allow_missing_option),
        ("set directory move same size", _set_directory_move_same_size),
        ("set directory move alias", _set_directory_move_alias),
        ("set directory move shared", _set_directory_move_shared),
        ("set directory move outside reader", _set_directory_move_outside_reader),
        ("set directory move namesakes", _set_directory_move_namesakes),
        ("set directory brings a file up", _set_directory_brings_a_file_up),
        ("normalize move outside reader", _normalize_move_outside_reader),
    ):
        _section(_name, _body)
    btk.EnvUtils.set_current_workspace(None)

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
